"""Authentication, accounts, sessions and ownership (Phase 5.5A).

Everything here lives in its own SQLite file (default `auth.sqlite`), never in
the operational board and never in the public-data tables. The role of a caller
is read from the account row on every request; nothing the browser sends can
change it.

`AuthProvider` is the seam for Amazon Cognito later: a provider turns
credentials or a token into an `Identity` (id, role, status, codes). Everything
else in the application (permissions, scoping, role views) consumes only the
`Identity`. `LocalAuthProvider` is the SQLite implementation.

Passwords: scrypt (RFC 7914) from Python's standard library `hashlib`, which is
maintained with the interpreter and OpenSSL; per-password random salt;
constant-time comparison. Session tokens and invitation tokens are random,
stored only as SHA-256 digests. No token is ever placed in browser storage: the
session travels in an HttpOnly cookie.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from abc import ABC, abstractmethod
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

ROLES = ("duty_officer", "supplier", "volunteer")
ROLE_LABEL = {"duty_officer": "Duty Officer", "supplier": "Supplier", "volunteer": "Volunteer"}
STATUSES = ("pending", "active", "rejected", "suspended")

SESSION_IDLE = 30 * 60        # seconds without a request before a session ends
SESSION_ABSOLUTE = 12 * 3600  # a session never lives longer than this
INVITE_TTL = 72 * 3600
LOGIN_WINDOW = 15 * 60
LOGIN_MAX_ACCOUNT = 5         # failures per account key per window
LOGIN_MAX_IP = 20             # failures per client address per window
REGISTER_MAX_IP = int(os.environ.get("WARMLINK_REGISTER_LIMIT", "10"))  # registrations per client address per window
MIN_PASSWORD = 10
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32, "maxmem": 2 ** 26}

COMMON_PASSWORDS = {
    "password", "password1", "password123", "passw0rd123", "1234567890", "12345678910", "qwertyuiop",
    "iloveyou123", "welcome123", "admin12345", "letmein1234", "warmlink123", "warmlink1234",
}
EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


class AuthError(Exception):
    """A refused authentication or account operation. `status` is the HTTP status."""

    def __init__(self, message, status=400, reason="invalid", retry_after=None):
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.retry_after = retry_after


@dataclass
class Identity:
    """What the rest of the application knows about a caller. No secrets."""

    id: str
    role: str
    status: str
    display_name: str
    code: str            # organisation code, volunteer code or officer code; used as `by`
    email_masked: str
    profile: dict = field(default_factory=dict)
    csrf: str = ""

    def public(self):
        return {"id": self.id, "role": self.role, "role_label": ROLE_LABEL[self.role], "status": self.status,
                "display_name": self.display_name, "code": self.code, "email": self.email_masked,
                "profile": self.profile}


class AuthProvider(ABC):
    """Contract for an identity provider. A Cognito provider would implement the
    same methods: `login` exchanges credentials for a token (Cognito InitiateAuth),
    `identify` verifies a token and maps the user and its group to an Identity,
    `register` creates the user (SignUp plus admin approval for suppliers).
    Ownership, audit and invitations stay in the application database."""

    @abstractmethod
    def login(self, email, password, client): ...

    @abstractmethod
    def identify(self, token): ...

    @abstractmethod
    def logout(self, token): ...

    @abstractmethod
    def register(self, role, fields, client, invitation=None, initial_status=None): ...


# ------------------------------------------------------------------ hashing
def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT)
    return "scrypt${n}${r}${p}${}${}".format(base64.b64encode(salt).decode(), base64.b64encode(digest).decode(), **SCRYPT)


def verify_password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        want = base64.b64decode(digest)
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(want), maxmem=SCRYPT["maxmem"])
        return hmac.compare_digest(got, want)
    except (ValueError, TypeError):
        return False


_DUMMY = None


def _dummy_verify(password):
    """Spend the same time on an unknown email as on a known one."""
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password("not-a-real-password")
    verify_password(password, _DUMMY)


def check_password_policy(password, email=""):
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= 128:
        raise AuthError(f"Use a password of {MIN_PASSWORD} to 128 characters.", 400, "password")
    if password.lower() in COMMON_PASSWORDS or (email and password.lower() == email.lower()) or len(set(password)) < 4:
        raise AuthError("That password is too easy to guess. Choose another.", 400, "password")


def normalise_email(email):
    if not isinstance(email, str):
        raise AuthError("Enter a valid email address.", 400, "email")
    e = email.strip().lower()
    if len(e) > 254 or not EMAIL.match(e):
        raise AuthError("Enter a valid email address.", 400, "email")
    return e


def mask_email(email):
    user, _, domain = email.partition("@")
    return f"{user[:1]}{'*' * max(2, min(len(user) - 1, 6))}@{domain}"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now_iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + "Z"


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, role TEXT NOT NULL, status TEXT NOT NULL,
  pw TEXT NOT NULL, display_name TEXT NOT NULL, code TEXT NOT NULL, code_key TEXT NOT NULL,
  profile TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, updated REAL NOT NULL, last_login REAL,
  decided_by TEXT, decided_at REAL, UNIQUE(role, code_key));
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, csrf TEXT NOT NULL, created REAL NOT NULL,
  last_seen REAL NOT NULL, expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_account ON sessions(account_id);
CREATE TABLE IF NOT EXISTS attempts(n INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, time REAL NOT NULL);
CREATE INDEX IF NOT EXISTS attempts_key ON attempts(key, time);
CREATE TABLE IF NOT EXISTS invitations(
  id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, role TEXT NOT NULL, created_by TEXT NOT NULL,
  created REAL NOT NULL, expires REAL NOT NULL, used_at REAL, used_by TEXT, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS owners(
  kind TEXT NOT NULL, key TEXT NOT NULL, account_id TEXT NOT NULL, linked_by TEXT, linked_at REAL NOT NULL,
  PRIMARY KEY(kind, key));
CREATE TABLE IF NOT EXISTS audit(
  n INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS verifications(
  kind TEXT NOT NULL, ref TEXT NOT NULL, by TEXT NOT NULL, time REAL NOT NULL, note TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(kind, ref));
"""


class LocalAuthProvider(AuthProvider):
    def __init__(self, path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        with self._db() as db, db:
            db.executescript(SCHEMA)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return closing(db)

    # ------------------------------------------------------------ helpers
    def _identity(self, row, csrf=""):
        return Identity(id=row["id"], role=row["role"], status=row["status"], display_name=row["display_name"],
                        code=row["code"], email_masked=mask_email(row["email"]), profile=json.loads(row["profile"]),
                        csrf=csrf)

    def audit(self, actor, action, target="", detail=""):
        with self._db() as db, db:
            db.execute("INSERT INTO audit(time, actor, action, target, detail) VALUES(?,?,?,?,?)",
                       (self.clock(), actor, action, target, detail[:200]))

    def recent_audit(self, limit=100):
        with self._db() as db:
            rows = db.execute("SELECT time, actor, action, target, detail FROM audit ORDER BY n DESC LIMIT ?",
                              (limit,)).fetchall()
        return [{"time": _now_iso(r["time"]), "actor": r["actor"], "action": r["action"], "target": r["target"],
                 "detail": r["detail"]} for r in rows]

    # ------------------------------------------------------------ rate limits
    def _failures(self, db, key):
        since = self.clock() - LOGIN_WINDOW
        rows = db.execute("SELECT time FROM attempts WHERE key=? AND time>? ORDER BY time", (key, since)).fetchall()
        return [r["time"] for r in rows]

    def _check_limit(self, db, key, limit):
        times = self._failures(db, key)
        if len(times) >= limit:
            wait = int(times[len(times) - limit] + LOGIN_WINDOW - self.clock()) + 1
            raise AuthError("Too many attempts. Try again later.", 429, "rate_limited", retry_after=max(wait, 1))

    def _note(self, db, key):
        db.execute("INSERT INTO attempts(key, time) VALUES(?,?)", (key, self.clock()))
        db.execute("DELETE FROM attempts WHERE time<?", (self.clock() - 2 * 3600,))

    # ------------------------------------------------------------ accounts
    def count(self, role=None, status=None):
        q, a = "SELECT COUNT(*) FROM accounts WHERE 1=1", []
        if role:
            q, a = q + " AND role=?", a + [role]
        if status:
            q, a = q + " AND status=?", a + [status]
        with self._db() as db:
            return db.execute(q, a).fetchone()[0]

    def create_account(self, email, password, role, display_name, code, profile=None, status="active", decided_by=None):
        """Low-level creation, used by the CLI, invitations and registration. Validates everything."""
        if role not in ROLES or status not in STATUSES:
            raise AuthError("Unknown role.", 400, "role")
        email = normalise_email(email)
        check_password_policy(password, email)
        code = _code(code)
        name = _name(display_name)
        now = self.clock()
        aid = secrets.token_hex(16)
        try:
            with self._db() as db, db:
                db.execute("INSERT INTO accounts(id,email,role,status,pw,display_name,code,code_key,profile,created,updated,"
                           "decided_by,decided_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (aid, email, role, status, hash_password(password), name, code, code.casefold(),
                            json.dumps(profile or {}), now, now, decided_by, now if decided_by else None))
        except sqlite3.IntegrityError:
            # One message for both collisions: it must not reveal which email is registered.
            raise AuthError("Those details cannot be used. Choose a different email or code.", 409, "exists")
        self.audit(aid, "account_created", role, status)
        return aid

    def get(self, account_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        return self._identity(row) if row else None

    def code_taken(self, role, code):
        with self._db() as db:
            return db.execute("SELECT 1 FROM accounts WHERE role=? AND code_key=?", (role, _code(code).casefold())).fetchone() is not None

    def list_accounts(self, role=None, status=None):
        q, a = "SELECT * FROM accounts WHERE 1=1", []
        if role:
            q, a = q + " AND role=?", a + [role]
        if status:
            q, a = q + " AND status=?", a + [status]
        with self._db() as db:
            rows = db.execute(q + " ORDER BY created DESC LIMIT 500", a).fetchall()
        return [{**self._identity(r).public(), "created": _now_iso(r["created"]),
                 "last_login": _now_iso(r["last_login"]) if r["last_login"] else None} for r in rows]

    def set_status(self, actor, account_id, status):
        """Approve, reject, suspend or reactivate. Always ends the account's sessions."""
        if status not in STATUSES:
            raise AuthError("Unknown status.", 400, "status")
        with self._db() as db, db:
            row = db.execute("SELECT role, status FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                raise AuthError("Account not found.", 404, "not_found")
            if account_id == actor and status != "active":
                raise AuthError("You cannot change your own account status.", 403, "self")
            if row["role"] == "duty_officer" and status in ("suspended", "rejected"):
                active = db.execute("SELECT COUNT(*) FROM accounts WHERE role='duty_officer' AND status='active' AND id<>?",
                                    (account_id,)).fetchone()[0]
                if not active:
                    raise AuthError("There must always be one active Duty Officer.", 409, "last_officer")
            db.execute("UPDATE accounts SET status=?, updated=?, decided_by=?, decided_at=? WHERE id=?",
                       (status, self.clock(), actor, self.clock(), account_id))
            if status != "active":
                db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
        self.audit(actor, f"account_{status}", account_id)

    def update_profile(self, account_id, patch, display_name=None):
        with self._db() as db, db:
            row = db.execute("SELECT profile FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                raise AuthError("Account not found.", 404, "not_found")
            profile = {**json.loads(row["profile"]), **patch}
            if display_name:
                db.execute("UPDATE accounts SET display_name=? WHERE id=?", (_name(display_name), account_id))
            db.execute("UPDATE accounts SET profile=?, updated=? WHERE id=?", (json.dumps(profile), self.clock(), account_id))
        self.audit(account_id, "profile_updated")

    def change_password(self, account_id, current, new, keep_token=None):
        with self._db() as db, db:
            row = db.execute("SELECT pw, email FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row or not verify_password(current if isinstance(current, str) else "", row["pw"]):
                raise AuthError("The current password is not correct.", 403, "password")
            check_password_policy(new, row["email"])
            db.execute("UPDATE accounts SET pw=?, updated=? WHERE id=?", (hash_password(new), self.clock(), account_id))
            # Every other session ends; the one that changed the password stays.
            db.execute("DELETE FROM sessions WHERE account_id=? AND token_hash<>?", (account_id, digest(keep_token or "")))
        self.audit(account_id, "password_changed")

    def reset_password(self, email, new):
        """CLI only: set a new password for an account and end its sessions."""
        email = normalise_email(email)
        check_password_policy(new, email)
        with self._db() as db, db:
            row = db.execute("SELECT id FROM accounts WHERE email=?", (email,)).fetchone()
            if not row:
                raise AuthError("No such account.", 404, "not_found")
            db.execute("UPDATE accounts SET pw=?, updated=? WHERE id=?", (hash_password(new), self.clock(), row["id"]))
            db.execute("DELETE FROM sessions WHERE account_id=?", (row["id"],))
        self.audit("cli", "password_reset", row["id"])

    # ------------------------------------------------------------ login / session
    def login(self, email, password, client):
        """Returns (token, Identity). Wrong email and wrong password look identical."""
        ip = digest("ip:" + str(client))
        try:
            email = normalise_email(email)
        except AuthError:
            email = ""
        acct_key = "acct:" + digest(email)
        with self._db() as db, db:
            self._check_limit(db, acct_key, LOGIN_MAX_ACCOUNT)
            self._check_limit(db, "ip:" + ip, LOGIN_MAX_IP)
            row = db.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone() if email else None
            ok = bool(row) and verify_password(password if isinstance(password, str) else "", row["pw"])
            if not row:
                _dummy_verify(password if isinstance(password, str) else "")
            if not ok:
                self._note(db, acct_key)
                self._note(db, "ip:" + ip)
        if not ok:
            self.audit("anonymous", "login_failed", acct_key[:13])
            raise AuthError("Email or password is not correct.", 401, "credentials")
        if row["status"] != "active":
            self.audit(row["id"], "login_blocked", row["status"])
            msg = {"pending": "Your account is waiting for approval by a Duty Officer.",
                   "rejected": "This account application was not approved.",
                   "suspended": "This account is suspended. Contact a Duty Officer."}[row["status"]]
            raise AuthError(msg, 403, row["status"])
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        now = self.clock()
        with self._db() as db, db:
            db.execute("DELETE FROM attempts WHERE key=?", (acct_key,))
            db.execute("INSERT INTO sessions(token_hash, account_id, csrf, created, last_seen, expires) VALUES(?,?,?,?,?,?)",
                       (digest(token), row["id"], csrf, now, now, now + SESSION_ABSOLUTE))
            db.execute("UPDATE accounts SET last_login=? WHERE id=?", (now, row["id"]))
            # Housekeeping: dead sessions are removed whenever someone logs in.
            db.execute("DELETE FROM sessions WHERE expires<? OR last_seen<?", (now, now - SESSION_IDLE))
        self.audit(row["id"], "login", row["role"])
        return token, self._identity(row, csrf)

    def identify(self, token):
        """Identity for a live session cookie, else None. Re-reads the account every time, so a
        suspension or a status change takes effect on the next request."""
        if not token or not isinstance(token, str) or len(token) > 200:
            return None
        now = self.clock()
        with self._db() as db, db:
            s = db.execute("SELECT * FROM sessions WHERE token_hash=?", (digest(token),)).fetchone()
            if not s:
                return None
            if s["expires"] <= now or s["last_seen"] + SESSION_IDLE <= now:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (s["token_hash"],))
                return None
            row = db.execute("SELECT * FROM accounts WHERE id=?", (s["account_id"],)).fetchone()
            if not row or row["status"] != "active":
                db.execute("DELETE FROM sessions WHERE token_hash=?", (s["token_hash"],))
                return None
            db.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, s["token_hash"]))
        return self._identity(row, s["csrf"])

    def logout(self, token):
        if token:
            with self._db() as db, db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(token),))

    def session_count(self, account_id):
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM sessions WHERE account_id=?", (account_id,)).fetchone()[0]

    # ------------------------------------------------------------ registration
    def register(self, role, fields, client, invitation=None, initial_status=None):
        """Self-registration. Suppliers wait for approval, volunteers are active at once, Duty Officers need a valid single-use
        invitation. Returns {id, status}.

        `initial_status="pending"` (Phase 5B.2) starts a volunteer account as pending instead of active. The automated approval engine
        passes it and then decides through `set_status`; without it the Phase 5.5A behaviour above is unchanged. Nothing can start an
        account as active this way, and a Duty Officer account always needs an invitation."""
        if role not in ROLES:
            raise AuthError("Choose a role.", 400, "role")
        if initial_status not in (None, "pending"):
            raise AuthError("Unknown status.", 400, "status")
        ip = "reg:" + digest(str(client))
        with self._db() as db, db:
            self._check_limit(db, ip, REGISTER_MAX_IP)
            self._note(db, ip)
        f = fields if isinstance(fields, dict) else {}
        email, password = f.get("email"), f.get("password")
        if role == "duty_officer":
            inv = self._take_invitation(invitation)
            aid = self.create_account(email, password, role, f.get("display_name"), f.get("code"), {}, "active", inv["created_by"])
            with self._db() as db, db:
                db.execute("UPDATE invitations SET used_at=?, used_by=? WHERE id=?", (self.clock(), aid, inv["id"]))
            self.audit(aid, "officer_registered", inv["id"])
            return {"id": aid, "status": "active"}
        profile = _profile(role, f)
        status = initial_status or ("pending" if role == "supplier" else "active")
        name = f.get("org_name") if role == "supplier" else f.get("display_name")
        code = f.get("org_code") if role == "supplier" else f.get("display_name")
        aid = self.create_account(email, password, role, name, code, profile, status)
        return {"id": aid, "status": status}

    # ------------------------------------------------------------ lookups used by the approval engine (Phase 5B.2)
    def id_by_email(self, email):
        try:
            e = normalise_email(email)
        except AuthError:
            return None
        with self._db() as db:
            row = db.execute("SELECT id FROM accounts WHERE email=?", (e,)).fetchone()
        return row["id"] if row else None

    def email_of(self, account_id):
        with self._db() as db:
            row = db.execute("SELECT email FROM accounts WHERE id=?", (account_id,)).fetchone()
        return row["email"] if row else None

    def similar_accounts(self, account_id):
        """Other accounts that look like the same person or organisation: the same normalised email (dots and "+tags" ignored), the same
        name or code once case, spacing and punctuation are ignored. Each match carries its status and a sentence for the officer. Emails
        are never returned."""
        with self._db() as db:
            me = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not me:
                return []
            rows = db.execute("SELECT id, email, role, status, display_name, code FROM accounts WHERE id<>? LIMIT 5000", (account_id,)).fetchall()
        my_mail, my_name, my_code = _mail_key(me["email"]), _key(me["display_name"]), _key(me["code"])
        out = []
        for r in rows:
            why = []
            if _mail_key(r["email"]) == my_mail:
                why.append("the same email address (ignoring dots and +tags)")
            if r["role"] == me["role"] and _key(r["display_name"]) == my_name:
                why.append("the same name")
            if r["role"] == me["role"] and _key(r["code"]) == my_code:
                why.append("the same code")
            if why:
                out.append({"id": r["id"], "status": r["status"], "role": r["role"], "why": f"An existing {r['role']} account ({r['status']}) has " + " and ".join(why) + "."})
        return out

    def rate_limit(self, key, limit):
        """Count one attempt against `key` (for example a client address) and raise 429 when the limit for the window is reached."""
        with self._db() as db, db:
            self._check_limit(db, key, limit)
            self._note(db, key)

    # ------------------------------------------------------------ invitations
    def create_invitation(self, officer_id, note=""):
        token = secrets.token_urlsafe(24)
        iid = secrets.token_hex(8)
        now = self.clock()
        with self._db() as db, db:
            db.execute("INSERT INTO invitations(id, token_hash, role, created_by, created, expires, note) VALUES(?,?,?,?,?,?,?)",
                       (iid, digest(token), "duty_officer", officer_id, now, now + INVITE_TTL, str(note or "")[:80]))
        self.audit(officer_id, "invitation_created", iid)
        return {"id": iid, "token": token, "expires": _now_iso(now + INVITE_TTL)}

    def _take_invitation(self, token):
        if not isinstance(token, str) or not token:
            raise AuthError("A Duty Officer account needs an invitation from an existing Duty Officer.", 403, "invitation")
        with self._db() as db:
            row = db.execute("SELECT * FROM invitations WHERE token_hash=?", (digest(token),)).fetchone()
        if not row or row["used_at"] or row["expires"] <= self.clock():
            raise AuthError("This invitation is not valid, was already used, or has expired.", 403, "invitation")
        return dict(row)

    def list_invitations(self):
        with self._db() as db:
            rows = db.execute("SELECT id, created_by, created, expires, used_at, note FROM invitations ORDER BY created DESC LIMIT 50").fetchall()
        now = self.clock()
        return [{"id": r["id"], "created": _now_iso(r["created"]), "expires": _now_iso(r["expires"]), "note": r["note"],
                 "state": "used" if r["used_at"] else "expired" if r["expires"] <= now else "open"} for r in rows]

    # ------------------------------------------------------------ ownership
    def claim(self, kind, key, account_id, linked_by=None):
        """Record that `account_id` owns `kind`/`key` if nobody does. True if the caller owns it afterwards."""
        with self._db() as db, db:
            db.execute("INSERT OR IGNORE INTO owners(kind, key, account_id, linked_by, linked_at) VALUES(?,?,?,?,?)",
                       (kind, key, account_id, linked_by, self.clock()))
            row = db.execute("SELECT account_id FROM owners WHERE kind=? AND key=?", (kind, key)).fetchone()
        return row["account_id"] == account_id

    def release(self, kind, key, account_id):
        with self._db() as db, db:
            db.execute("DELETE FROM owners WHERE kind=? AND key=? AND account_id=?", (kind, key, account_id))

    def owner_of(self, kind, key):
        with self._db() as db:
            row = db.execute("SELECT account_id FROM owners WHERE kind=? AND key=?", (kind, key)).fetchone()
        return row["account_id"] if row else None

    def owned(self, kind, account_id):
        with self._db() as db:
            rows = db.execute("SELECT key FROM owners WHERE kind=? AND account_id=?", (kind, account_id)).fetchall()
        return {r["key"] for r in rows}

    def all_owned(self, kind):
        with self._db() as db:
            rows = db.execute("SELECT key, account_id FROM owners WHERE kind=?", (kind,)).fetchall()
        return {r["key"]: r["account_id"] for r in rows}

    # ------------------------------------------------------------ verifications
    def verify(self, kind, ref, officer_id, note=""):
        with self._db() as db, db:
            db.execute("INSERT OR REPLACE INTO verifications(kind, ref, by, time, note) VALUES(?,?,?,?,?)",
                       (kind, ref, officer_id, self.clock(), str(note or "")[:120]))
        self.audit(officer_id, "verified_" + kind, ref)

    def verifications(self, kind=None):
        with self._db() as db:
            rows = db.execute("SELECT kind, ref, by, time, note FROM verifications" + (" WHERE kind=?" if kind else ""),
                              (kind,) if kind else ()).fetchall()
        return {(r["kind"], r["ref"]): {"by": r["by"], "time": _now_iso(r["time"]), "note": r["note"]} for r in rows}


def _key(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").casefold())


def _mail_key(email):
    user, _, domain = str(email or "").casefold().partition("@")
    return user.split("+", 1)[0].replace(".", "") + "@" + domain


# ------------------------------------------------------------------ field validation
def _name(value):
    if not isinstance(value, str):
        raise AuthError("Enter a name.", 400, "name")
    v = " ".join(value.split())
    if not 2 <= len(v) <= 80 or not any(c.isalnum() for c in v) or not all(c.isalnum() or c in " ._()-/&'" for c in v) \
            or re.search(r"\d{7,}", v.replace(" ", "")) or "@" in v:
        raise AuthError("Use 2 to 80 letters, numbers or . _ ( ) - / & and no email address or phone number.", 400, "name")
    return v


def _code(value):
    if not isinstance(value, str):
        raise AuthError("Enter a code.", 400, "code")
    v = " ".join(value.split())
    if not 2 <= len(v) <= 50 or not all(c.isalnum() or c in " ._()-/" for c in v) or re.search(r"\d{7,}", v.replace(" ", "")):
        raise AuthError("Codes use 2 to 50 letters, numbers or . _ ( ) - / and never a phone number or email.", 400, "code")
    return v


def _choice(value, allowed, label):
    if value not in allowed:
        raise AuthError(f"Choose a valid {label}.", 400, "field")
    return value


def _area(value, label):
    if not isinstance(value, str):
        raise AuthError(f"Enter a {label}.", 400, "field")
    v = " ".join(value.split())
    if not 2 <= len(v) <= 80 or "@" in v or re.search(r"\d{7,}", v.replace(" ", "")) or not all(
            c.isalnum() or c in " .,()-/&':\u2013" for c in v):
        raise AuthError(f"Enter a {label} of 2 to 80 characters, without contact details.", 400, "field")
    return v


ORG_TYPES = ("ngo", "company", "community_group", "religious_body", "school_or_college", "individual", "other")
VEHICLES = ("none", "bicycle", "two_wheeler", "auto_rickshaw", "car", "van", "truck")
# Display names. Stored keys are kept (older accounts use them); only the wording is current.
VEHICLE_LABEL = {"none": "Walking (no vehicle)", "bicycle": "Bicycle", "two_wheeler": "Motorcycle or scooter",
                 "auto_rickshaw": "Auto-rickshaw", "car": "Car", "van": "Van", "truck": "Small goods vehicle"}
# Typical blanket-carrying ranges used to sanity-check and to generate demonstration volunteers. These are
# planning assumptions for the demonstration, not measured capacities; a volunteer's own stated capacity is what counts.
VEHICLE_CAPACITY = {"none": (1, 3), "bicycle": (2, 5), "two_wheeler": (3, 8), "auto_rickshaw": (10, 25), "car": (15, 40),
                    "van": (40, 100), "truck": (80, 200)}
AVAILABILITY = ("weekday_daytime", "weekday_evening", "night", "weekends", "flexible")


def _profile(role, f):
    if role == "supplier":
        return {"org_type": _choice(f.get("org_type"), ORG_TYPES, "organisation type"),
                "collection_area": _area(f.get("collection_area"), "collection area")}
    if role == "volunteer":
        cap = f.get("capacity")
        if type(cap) is not int or not 1 <= cap <= 100000:
            raise AuthError("Enter a carrying capacity of at least 1 blanket.", 400, "capacity")
        return {"service_area": _area(f.get("service_area"), "service area"),
                "vehicle_type": _choice(f.get("vehicle_type"), VEHICLES, "vehicle type"),
                "capacity": cap, "availability": _choice(f.get("availability"), AVAILABILITY, "availability")}
    return {}
