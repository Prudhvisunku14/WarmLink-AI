"""Demand intelligence (Phase 5.5B): public blanket requests, citizen reports, officer
verification, shelter invitation links, duplicate review and verified coordinates.

Storage is a separate SQLite file (`demand.sqlite`), never the operational board and never
`auth.sqlite`. High-volume, unverified submissions live here. Only a Duty Officer's
verification writes to the board, through the ordinary `request` command, so the board stays
the single authoritative ledger of confirmed demand.

Data classes kept apart:
- public request / report fields   -> `requests.body`, `reports.body` (officers only)
- private contact details          -> `contacts` table, read only through an audited officer call
- tracking tokens and invitation tokens -> only SHA-256 hashes are stored
- verification history             -> `events` (append-only)

The interface is a small set of methods on `DemandStore`, so a DynamoDB implementation can
replace it later. Nothing here talks to AWS or sends messages.
"""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta

from auth import AuthError
from plan import IST, MAX_QTY, Conflict, place

ORG_TYPES = {
    "government_shelter": "Government night shelter (DUSIB)",
    "ngo_shelter": "NGO-operated shelter",
    "community_centre": "Community relief centre",
    "other_authorised": "Other authorised relief organisation",
}
URGENCY = ("low", "normal", "high", "critical")
CONTACT_METHODS = {"phone": "Telephone", "email": "Email", "official_channel": "Through the shelter's official channel (store nothing)"}
LOCATION_TYPES = {"pavement": "Pavement or roadside", "transport": "Bus stand, metro or railway area", "bridge": "Under a bridge or flyover",
                  "market": "Market or commercial area", "park": "Park or open ground", "building": "Outside a building", "other": "Somewhere else"}
ASSISTANCE = {"blankets": "Blankets", "shelter": "Shelter assistance", "both": "Both blankets and shelter assistance",
              "other": "Other assistance (needs officer review)"}
VERIFY_METHODS = {"telephone": "Confirmed telephone communication", "organisation": "Authorised organisation confirmation",
                  "field_visit": "Physical field verification", "representative": "Official shelter representative confirmation",
                  "automated_channel": "Verified channel (officer-issued shelter link), checked by the automated rules"}
AUTOMATED_METHODS = {"automated_channel"}  # only the rule engine may use these; an officer's own verification never can
COORD_SOURCES = {"official_publication": "Official publication", "field_survey": "Field survey by the team",
                 "organisation_confirmed": "Confirmed by the organisation", "other_documented": "Other documented source"}
STATUSES = ("pending", "under_verification", "verified", "rejected", "duplicate", "expired")
OPEN = ("pending", "under_verification")
TRANSITIONS = {
    "pending": {"under_verification", "rejected", "duplicate", "expired"},
    "under_verification": {"verified", "rejected", "duplicate", "expired", "under_verification"},
    "verified": {"verified", "under_verification", "expired"},
    "rejected": set(), "duplicate": set(), "expired": set(),
}
TERMINAL = {"rejected", "duplicate", "expired"}
REPORT_STATUSES = ("new", "reviewed", "follow_up", "dismissed")

# Retention. Sensitive citizen-report details and private contacts are removed on these schedules.
RETENTION = {"report_closed_days": 30, "report_max_days": 60, "contact_after_close_days": 30, "contact_max_days": 180}
# Rate limits: (hits, window seconds). Per client address unless noted.
LIMITS = {"request": (5, 3600), "report": (10, 3600), "track": (20, 600), "invite": (20, 600), "day_requests": (300, 86400), "day_reports": (300, 86400)}
MIN_FILL_SECONDS = 3
MAX_VALIDITY_DAYS = 30
DELHI_BOX = (28.3, 29.0, 76.7, 77.5)  # south, north, west, east: a generous box around NCT Delhi
PROXIMITY_M = 150

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, ref TEXT UNIQUE, created TEXT, updated TEXT, status TEXT, source TEXT,
  org_type TEXT, name TEXT, code TEXT, area TEXT, urgency TEXT, needed_by TEXT, requested INTEGER, people INTEGER,
  tok_hash TEXT, sub_hash TEXT UNIQUE, fp TEXT, body TEXT, verification TEXT);
CREATE INDEX IF NOT EXISTS requests_status ON requests(status, created);
CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, ref TEXT UNIQUE, created TEXT, updated TEXT, status TEXT, assistance TEXT,
  area TEXT, sub_hash TEXT UNIQUE, body TEXT, purged INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS contacts(subject TEXT PRIMARY KEY, kind TEXT, body TEXT, created TEXT, purge_after TEXT);
CREATE TABLE IF NOT EXISTS events(n INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT, time TEXT, actor TEXT, kind TEXT, body TEXT, public INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS events_subject ON events(subject, n);
CREATE TABLE IF NOT EXISTS invites(id TEXT PRIMARY KEY, tok_hash TEXT UNIQUE, code TEXT, created TEXT, expires TEXT, created_by TEXT,
  status TEXT, used_ref TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS dups(a TEXT, b TEXT, state TEXT, reason TEXT, by TEXT, time TEXT, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS coords(key TEXT PRIMARY KEY, lat REAL, lon REAL, source TEXT, note TEXT, by TEXT, time TEXT);
CREATE TABLE IF NOT EXISTS locations(key TEXT PRIMARY KEY, lat REAL, lon REAL, state TEXT, source TEXT, method TEXT, note TEXT, by TEXT, time TEXT, extra TEXT);
CREATE TABLE IF NOT EXISTS limits(n INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, time REAL);
CREATE INDEX IF NOT EXISTS limits_key ON limits(key, time);
"""


class Invalid(Exception):
    """A refused submission. `fields` maps field names to messages written for the person typing."""

    def __init__(self, fields, message="Check the highlighted fields."):
        super().__init__(message)
        self.fields = fields


def now_ist():
    return datetime.now(IST)


def iso(dt):
    return dt.isoformat(timespec="seconds")


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def norm(text):
    return re.sub(r"[^a-z0-9 ]", "", " ".join(str(text or "").lower().split()))


def words(text):
    return {w for w in norm(text).split() if len(w) > 2}


def jaccard(a, b):
    a, b = words(a), words(b)
    return len(a & b) / len(a | b) if a and b else 0.0


def metres(a, b):
    import math
    (la1, lo1), (la2, lo2) = a, b
    dy = (la2 - la1) * 111_320
    dx = (lo2 - lo1) * 111_320 * math.cos(math.radians((la1 + la2) / 2))
    return math.hypot(dx, dy)


# ------------------------------------------------------------------ validation
_CONTACT = re.compile(r"@|\d{7,}|https?:|www\.", re.I)


def _int(body, field, low, high, errors, label, required=True):
    v = body.get(field)
    if v in (None, ""):
        if required:
            errors[field] = f"Enter {label}."
        return None
    if type(v) is not int or not low <= v <= high:
        errors[field] = f"{label[0].upper() + label[1:]} must be a whole number from {low} to {high}."
        return None
    return v


def _text(body, field, low, high, errors, label, required=True, contact_ok=False):
    v = body.get(field)
    if v in (None, ""):
        if required:
            errors[field] = f"Enter {label}."
        return ""
    if not isinstance(v, str):
        errors[field] = f"Enter {label}."
        return ""
    v = " ".join(v.split())
    if not low <= len(v) <= high:
        errors[field] = f"{label[0].upper() + label[1:]} must be {low} to {high} characters."
        return ""
    if not contact_ok and _CONTACT.search(v.replace(" ", "")) :
        errors[field] = f"Remove phone numbers, emails and web links from {label}. Private contact details have their own field."
        return ""
    if any(ord(c) < 32 for c in v):
        errors[field] = f"{label[0].upper() + label[1:]} has characters that are not allowed."
        return ""
    return v


def _label(body, field, low, high, errors, label, required=True):
    """Names and places: same character rules as the operational board."""
    v = body.get(field)
    if v in (None, "") and not required:
        return ""
    try:
        v = place(v, high)
    except Conflict:
        errors[field] = f"Enter {label} using letters, numbers and ordinary punctuation, without phone numbers or emails."
        return ""
    if len(v) < low:
        errors[field] = f"Enter {label}."
        return ""
    return v


def _when(body, field, now, errors, label, past_ok=False, max_days=60):
    v = body.get(field)
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", v):
        errors[field] = f"Enter {label}."
        return None
    try:
        t = datetime.fromisoformat(v).replace(tzinfo=IST)
    except ValueError:
        errors[field] = f"Enter {label}."
        return None
    if past_ok:
        if t > now + timedelta(minutes=5):
            errors[field] = f"{label[0].upper() + label[1:]} cannot be in the future."
        elif t < now - timedelta(days=max_days):
            errors[field] = f"{label[0].upper() + label[1:]} is too long ago to be useful. Report something recent."
        return iso(t)
    if t <= now:
        errors[field] = f"{label[0].upper() + label[1:]} must be in the future."
    elif t > now + timedelta(days=max_days):
        errors[field] = f"{label[0].upper() + label[1:]} must be within {max_days} days."
    return iso(t)


def _contact(body, errors):
    """Private contact: method plus value. 'official_channel' stores nothing."""
    method = body.get("contact_method")
    if method not in CONTACT_METHODS:
        errors["contact_method"] = "Choose how an officer may reach you."
        return None
    if method == "official_channel":
        return {"method": method, "value": ""}
    v = body.get("contact")
    v = " ".join(v.split()) if isinstance(v, str) else ""
    if method == "phone":
        digits = re.sub(r"\D", "", v)
        if not re.fullmatch(r"[0-9+\-() ]{8,20}", v) or not 8 <= len(digits) <= 15:
            errors["contact"] = "Enter a telephone number with 8 to 15 digits."
    elif not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,120}\.[A-Za-z]{2,}", v) or len(v) > 160:
        errors["contact"] = "Enter a valid email address."
    return {"method": method, "value": v}


def _guards(body, now):
    """Automated-spam checks shared by public forms. Messages stay generic."""
    if body.get("website"):  # honeypot field, hidden from people
        raise AuthError("Submission could not be accepted.", 400, "rejected")
    opened = body.get("opened")
    if type(opened) is int:
        if (now.timestamp() * 1000 - opened) < MIN_FILL_SECONDS * 1000:
            raise AuthError("Please take a moment to review the form, then submit again.", 400, "too_fast")
    sid = body.get("submission_id")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", sid):
        raise AuthError("Reload the page and try again.", 400, "invalid")
    return sid


def validate_request(body, official, now, invited_code=None):
    """Return the cleaned request fields or raise Invalid. `official` maps DUSIB code -> row (may be empty)."""
    errors = {}
    org = body.get("org_type")
    if invited_code:
        org = "government_shelter"
    if org not in ORG_TYPES:
        errors["org_type"] = "Choose the type of organisation."
    code = invited_code or str(body.get("code") or "").strip()
    name = ""
    code_checked = False
    if org == "government_shelter" or (org and code):
        if code:
            if not code.isdigit() or not 1 <= len(code) <= 6:
                errors["code"] = "The official shelter code is the number from the DUSIB list, for example 128."
            elif official:
                row = official.get(code)
                if not row:
                    errors["code"] = "That code is not in the DUSIB shelter list. Search by name, or submit as another organisation."
                else:
                    name, code_checked = row["name"], True
        elif org == "government_shelter":
            errors["code"] = "Choose your shelter from the DUSIB list."
    if not name:
        name = _label(body, "name", 2, 120, errors, "the shelter or organisation name")
    area = _label(body, "area", 2, 80, errors, "the area or locality")
    city = body.get("city", "delhi")
    if city != "delhi":
        errors["city"] = "Only Delhi is covered at present."
    people = _int(body, "people", 1, 100000, errors, "the number of people needing blanket assistance")
    usable = _int(body, "usable", 0, 100000, errors, "the number of usable blankets you have")
    requested = _int(body, "requested", 1, 100000, errors, "the number of additional blankets requested")
    incoming = _int(body, "incoming", 0, 100000, errors, "confirmed incoming donations", required=False)
    if people and requested and requested > people * 10:
        errors["requested"] = "That is more than ten blankets per person. Check the figures."
    reason = _text(body, "reason", 5, 300, errors, "the reason for the requirement")
    needed_by = _when(body, "needed_by", now, errors, "the required delivery date and time")
    urgency = body.get("urgency")
    if urgency not in URGENCY:
        errors["urgency"] = "Choose an urgency level."
    designation = _text(body, "designation", 2, 60, errors, "your designation")
    contact = _contact(body, errors)
    if body.get("accurate") is not True:
        errors["accurate"] = "Confirm that the information is accurate."
    if body.get("consent") is not True:
        errors["consent"] = "Agree to authorised follow-up so a Duty Officer can verify the request."
    if errors:
        raise Invalid(errors)
    return {"org_type": org, "name": name, "code": code or "", "code_checked": code_checked, "area": area, "city": "delhi",
            "people": people, "usable": usable, "requested": requested, "incoming": incoming, "reason": reason,
            "needed_by": needed_by, "urgency": urgency, "designation": designation}, contact


def validate_report(body, now):
    errors = {}
    loc = body.get("location_type")
    if loc not in LOCATION_TYPES:
        errors["location_type"] = "Choose the type of location."
    area = _label(body, "area", 2, 80, errors, "the area or locality")
    landmark = _label(body, "landmark", 2, 100, errors, "a nearby public landmark")
    people = _int(body, "people", 1, 500, errors, "the approximate number of people")
    assistance = body.get("assistance")
    if assistance not in ASSISTANCE:
        errors["assistance"] = "Choose the kind of help that seems needed."
    observed = _when(body, "observed_at", now, errors, "when you saw this", past_ok=True, max_days=7)
    notes = _text(body, "notes", 0, 300, errors, "your observations", required=False)
    contact = None
    if body.get("follow_up") is True:
        if body.get("consent") is not True:
            errors["consent"] = "Agree to follow-up contact, or untick the follow-up option."
        contact = _contact(body, errors)
        if contact and contact["method"] == "official_channel":
            errors["contact_method"] = "Choose telephone or email for follow-up, or untick the follow-up option."
    geo = None
    g = body.get("geo")
    if g is not None:
        ok = isinstance(g, dict) and all(isinstance(g.get(k), (int, float)) and not isinstance(g.get(k), bool) for k in ("lat", "lon"))
        if not ok or not (DELHI_BOX[0] <= g["lat"] <= DELHI_BOX[1] and DELHI_BOX[2] <= g["lon"] <= DELHI_BOX[3]):
            errors["geo"] = "The shared location is outside Delhi. Enter the area by hand instead."
        else:  # coarse on purpose: about one kilometre, so a person's position cannot be recovered
            geo = {"lat": round(float(g["lat"]), 2), "lon": round(float(g["lon"]), 2), "precision": "about 1 km"}
    if errors:
        raise Invalid(errors)
    return {"location_type": loc, "area": area, "landmark": landmark, "people": people, "assistance": assistance,
            "observed_at": observed, "notes": notes, "geo": geo}, contact


# ------------------------------------------------------------------ store
class DemandStore:
    """SQLite implementation of the demand storage interface."""

    name = "Local SQLite (demand)"

    def __init__(self, path, clock=now_ist, limits=None):
        self.path = path
        self.clock = clock
        self.rand = secrets.token_hex  # tools/seed_demo.py swaps in a seeded source so demonstration references repeat
        self.limits = {**LIMITS, **(limits or {})}
        self.lock = threading.RLock()
        with self._db() as db, db:
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO meta VALUES('secret', ?)", (secrets.token_hex(32),))

    def _db(self):
        return closing(sqlite3.connect(self.path, timeout=10))

    def _secret(self):
        with self._db() as db:
            return db.execute("SELECT value FROM meta WHERE key='secret'").fetchone()[0].encode()

    def track_token(self, submission_id):
        """Deterministic for one submission, so a lost reply can be repeated and gets the same token.
        Unforgeable without the server secret."""
        mac = hmac.new(self._secret(), b"track:" + submission_id.encode(), hashlib.sha256).hexdigest()
        return mac[:36]

    # ---- limits
    def hit(self, key, kind, who=None):
        n, window = self.limits[kind]
        t = self.clock().timestamp()
        with self._db() as db, db:
            used = db.execute("SELECT COUNT(*) FROM limits WHERE key=? AND time>?", (key, t - window)).fetchone()[0]
            if used >= n:
                raise AuthError("Too many submissions. Please try again later.", 429, "rate_limited", retry_after=window // 2)
            db.execute("INSERT INTO limits(key, time) VALUES(?,?)", (key, t))
            db.execute("DELETE FROM limits WHERE time<?", (t - 2 * 86400,))

    def check_free(self, key, kind):
        n, window = self.limits[kind]
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM limits WHERE key=? AND time>?", (key, self.clock().timestamp() - window)).fetchone()[0] < n

    # ---- events
    def event(self, subject, actor, kind, body=None, public=False, db=None):
        row = (subject, iso(self.clock()), actor, kind, json.dumps(body or {}), 1 if public else 0)
        sql = "INSERT INTO events(subject,time,actor,kind,body,public) VALUES(?,?,?,?,?,?)"
        if db is not None:
            db.execute(sql, row)
        else:
            with self._db() as c, c:
                c.execute(sql, row)

    def events(self, subject, public_only=False):
        with self._db() as db:
            rows = db.execute("SELECT time, actor, kind, body, public FROM events WHERE subject=? " + ("AND public=1 " if public_only else "")
                              + "ORDER BY n", (subject,)).fetchall()
        return [{"time": t, "actor": a, "kind": k, **json.loads(b)} for t, a, k, b, p in rows]

    # ---- requests
    def _ref(self, db, prefix):
        table = "requests" if prefix == "BR" else "reports"
        for _ in range(20):
            ref = prefix + "-" + self.rand(4).upper()
            if not db.execute(f"SELECT 1 FROM {table} WHERE ref=?", (ref,)).fetchone():
                return ref
        raise RuntimeError("reference space exhausted")

    def create_request(self, clean, contact, submission_id, source, ip, invite_id=None, dup_window_hours=24):
        """Store a pending request. Returns (record, token, created). An exact retry returns the original."""
        sub = sha("req:" + submission_id)
        fp = sha(json.dumps([clean["org_type"], norm(clean["name"]), clean["code"], norm(clean["area"]), clean["requested"],
                             clean["people"], clean["needed_by"][:13]]))
        token = self.track_token(submission_id)
        with self.lock, self._db() as db, db:
            row = db.execute("SELECT ref, status FROM requests WHERE sub_hash=?", (sub,)).fetchone()
            if row:
                return {"ref": row[0], "status": row[1]}, token, False
            since = iso(self.clock() - timedelta(hours=dup_window_hours))
            twin = db.execute("SELECT ref, status FROM requests WHERE fp=? AND created>? AND status IN ('pending','under_verification','verified')",
                              (fp, since)).fetchone()
            if twin:
                return {"ref": twin[0], "status": twin[1]}, None, False
            now = iso(self.clock())
            ref = self._ref(db, "BR")
            rid = self.rand(12)
            db.execute("INSERT INTO requests(id,ref,created,updated,status,source,org_type,name,code,area,urgency,needed_by,requested,people,"
                       "tok_hash,sub_hash,fp,body,verification) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                       (rid, ref, now, now, "pending", source, clean["org_type"], clean["name"], clean["code"], clean["area"], clean["urgency"],
                        clean["needed_by"], clean["requested"], clean["people"], sha(token), sub, fp, json.dumps(clean)))
            if contact and contact["value"]:
                purge = iso(self.clock() + timedelta(days=RETENTION["contact_max_days"]))
                db.execute("INSERT INTO contacts VALUES(?,?,?,?,?)", (rid, "request", json.dumps(contact), now, purge))
            self.event(ref, "requester", "submitted", {"source": source}, public=True, db=db)
            if invite_id:
                db.execute("UPDATE invites SET status='used', used_ref=? WHERE id=?", (ref, invite_id))
        return {"ref": ref, "status": "pending"}, token, True

    def by_sub(self, submission_id):
        with self._db() as db:
            row = db.execute(f"SELECT {self._COLS} FROM requests WHERE sub_hash=?", (sha("req:" + submission_id),)).fetchone()
        return self._req(row) if row else None

    def _req(self, row):
        keys = ("id", "ref", "created", "updated", "status", "source", "org_type", "name", "code", "area", "urgency", "needed_by",
                "requested", "people", "tok_hash", "body", "verification")
        d = dict(zip(keys, row))
        d["body"] = json.loads(d["body"])
        d["verification"] = json.loads(d["verification"]) if d["verification"] else None
        return d

    _COLS = "id,ref,created,updated,status,source,org_type,name,code,area,urgency,needed_by,requested,people,tok_hash,body,verification"

    def request(self, ref):
        with self._db() as db:
            row = db.execute(f"SELECT {self._COLS} FROM requests WHERE ref=?", (ref,)).fetchone()
        return self._req(row) if row else None

    def requests(self, statuses=None):
        sql = f"SELECT {self._COLS} FROM requests"
        args = []
        if statuses:
            sql += " WHERE status IN (%s)" % ",".join("?" * len(statuses))
            args = list(statuses)
        with self._db() as db:
            rows = db.execute(sql + " ORDER BY created DESC", args).fetchall()
        return [self._req(r) for r in rows]

    def update_request(self, ref, status=None, verification=None, urgency=None, requested=None, needed_by=None):
        sets, args = ["updated=?"], [iso(self.clock())]
        if status:
            sets.append("status=?"); args.append(status)
        if verification is not None:
            sets.append("verification=?"); args.append(json.dumps(verification))
        if urgency:
            sets.append("urgency=?"); args.append(urgency)
        if requested is not None:
            sets.append("requested=?"); args.append(requested)
        if needed_by:
            sets.append("needed_by=?"); args.append(needed_by)
        with self._db() as db, db:
            db.execute(f"UPDATE requests SET {', '.join(sets)} WHERE ref=?", [*args, ref])
            if status in TERMINAL:  # the private contact is no longer needed: schedule removal
                purge = iso(self.clock() + timedelta(days=RETENTION["contact_after_close_days"]))
                db.execute("UPDATE contacts SET purge_after=? WHERE subject=(SELECT id FROM requests WHERE ref=?) AND purge_after>?",
                           (purge, ref, purge))

    def contact(self, subject_id):
        with self._db() as db:
            row = db.execute("SELECT body FROM contacts WHERE subject=?", (subject_id,)).fetchone()
        return json.loads(row[0]) if row else None

    # ---- reports
    def create_report(self, clean, contact, submission_id):
        sub = sha("rep:" + submission_id)
        with self.lock, self._db() as db, db:
            row = db.execute("SELECT ref FROM reports WHERE sub_hash=?", (sub,)).fetchone()
            if row:
                return row[0], False
            now = iso(self.clock())
            ref = self._ref(db, "CR")
            rid = self.rand(12)
            db.execute("INSERT INTO reports(id,ref,created,updated,status,assistance,area,sub_hash,body) VALUES(?,?,?,?,?,?,?,?,?)",
                       (rid, ref, now, now, "new", clean["assistance"], clean["area"], sub, json.dumps(clean)))
            if contact and contact["value"]:
                db.execute("INSERT INTO contacts VALUES(?,?,?,?,?)", (rid, "report", json.dumps(contact), now,
                                                                      iso(self.clock() + timedelta(days=RETENTION["report_max_days"]))))
            self.event(ref, "citizen", "submitted", {}, db=db)
        return ref, True

    def _rep(self, row):
        keys = ("id", "ref", "created", "updated", "status", "assistance", "area", "body", "purged")
        d = dict(zip(keys, row))
        d["body"] = json.loads(d["body"])
        return d

    def report(self, ref):
        with self._db() as db:
            row = db.execute("SELECT id,ref,created,updated,status,assistance,area,body,purged FROM reports WHERE ref=?", (ref,)).fetchone()
        return self._rep(row) if row else None

    def reports(self):
        with self._db() as db:
            rows = db.execute("SELECT id,ref,created,updated,status,assistance,area,body,purged FROM reports ORDER BY created DESC").fetchall()
        return [self._rep(r) for r in rows]

    def set_report(self, ref, status):
        with self._db() as db, db:
            db.execute("UPDATE reports SET status=?, updated=? WHERE ref=?", (status, iso(self.clock()), ref))
            if status == "dismissed" or status == "reviewed":
                purge = iso(self.clock() + timedelta(days=RETENTION["report_closed_days"]))
                db.execute("UPDATE contacts SET purge_after=? WHERE subject=(SELECT id FROM reports WHERE ref=?) AND purge_after>?", (purge, ref, purge))

    # ---- invitations
    def create_invite(self, code, officer, hours, note):
        token = secrets.token_urlsafe(32)
        now = self.clock()
        iid = secrets.token_hex(6)
        with self._db() as db, db:
            db.execute("INSERT INTO invites VALUES(?,?,?,?,?,?,?,?,?)",
                       (iid, sha(token), code, iso(now), iso(now + timedelta(hours=hours)), officer, "active", None, note))
        return iid, token

    def invite_by_token(self, token):
        with self._db() as db:
            row = db.execute("SELECT id,code,created,expires,created_by,status,used_ref,note FROM invites WHERE tok_hash=?", (sha(token),)).fetchone()
        if not row:
            return None
        return dict(zip(("id", "code", "created", "expires", "created_by", "status", "used_ref", "note"), row))

    def invites(self):
        with self._db() as db:
            rows = db.execute("SELECT id,code,created,expires,created_by,status,used_ref,note FROM invites ORDER BY created DESC LIMIT 100").fetchall()
        out = [dict(zip(("id", "code", "created", "expires", "created_by", "status", "used_ref", "note"), r)) for r in rows]
        now = iso(self.clock())
        for r in out:
            if r["status"] == "active" and r["expires"] <= now:
                r["status"] = "expired"
        return out

    def revoke_invite(self, iid):
        with self._db() as db, db:
            return db.execute("UPDATE invites SET status='revoked' WHERE id=? AND status='active'", (iid,)).rowcount == 1

    # ---- duplicates
    def mark_pair(self, a, b, state, reason, by):
        a, b = sorted((a, b)) if state == "separate" else (a, b)
        with self._db() as db, db:
            db.execute("INSERT OR REPLACE INTO dups VALUES(?,?,?,?,?,?)", (a, b, state, reason, by, iso(self.clock())))

    def pairs(self):
        with self._db() as db:
            return [dict(zip(("a", "b", "state", "reason", "by", "time"), r)) for r in db.execute("SELECT a,b,state,reason,by,time FROM dups")]

    # ---- coordinates
    def set_coord(self, key, lat, lon, source, note, by):
        with self._db() as db, db:
            db.execute("INSERT OR REPLACE INTO coords VALUES(?,?,?,?,?,?,?)", (key, lat, lon, source, note, by, iso(self.clock())))

    def del_coord(self, key):
        with self._db() as db, db:
            return db.execute("DELETE FROM coords WHERE key=?", (key,)).rowcount

    def coords(self):
        with self._db() as db:
            rows = db.execute("SELECT key,lat,lon,source,note,by,time FROM coords").fetchall()
        return {r[0]: dict(zip(("lat", "lon", "source", "note", "by", "time"), r[1:])) for r in rows}

    # ---- locations (Phase 5A): every state except officer-verified coordinates, which stay in `coords`
    def loc_set(self, key, lat, lon, state, source, method="", note="", by="", extra=None):
        with self._db() as db, db:
            db.execute("INSERT OR REPLACE INTO locations VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (key, lat, lon, state, source, method, note, by, iso(self.clock()), json.dumps(extra or {})))

    def loc_del(self, key):
        with self._db() as db, db:
            return db.execute("DELETE FROM locations WHERE key=?", (key,)).rowcount

    def locations(self, prefix=""):
        with self._db() as db:
            rows = db.execute("SELECT key,lat,lon,state,source,method,note,by,time,extra FROM locations WHERE key LIKE ?", (prefix + "%",)).fetchall()
        return {r[0]: {**dict(zip(("lat", "lon", "state", "source", "method", "note", "by", "time"), r[1:9])), "extra": json.loads(r[9] or "{}")} for r in rows}

    # ---- maintenance
    def sweep(self):
        """Expire unverified requests whose delivery time has passed and verified ones past their validity."""
        now = iso(self.clock())
        changed = []
        for r in self.requests(("pending", "under_verification", "verified")):
            v = r["verification"] or {}
            limit = v.get("valid_until") if r["status"] == "verified" else r["needed_by"]
            if limit and limit <= now:
                self.update_request(r["ref"], status="expired")
                self.event(r["ref"], "system", "expired", {"reason": "validity ended" if r["status"] == "verified" else "required time passed before verification"}, public=True)
                changed.append(r["ref"])
        return changed

    def purge_shift_locations(self, now=None):
        """Remove volunteer shift locations whose shift has ended. Only positions the volunteer confirmed themselves (state `reported`) are touched;
        simulated demonstration starting points are not personal data and are left to the demonstration build."""
        stamp = iso(now or self.clock())
        gone = 0
        for key, loc in self.locations("volunteer:").items():
            until = (loc.get("extra") or {}).get("until")
            if loc["state"] == "reported" and until and until <= stamp:
                gone += self.loc_del(key)
        return gone

    def purge(self):
        """Apply the retention rules. Returns counts of removed items."""
        now = self.clock()
        removed = {"contacts": 0, "reports": 0, "locations": self.purge_shift_locations(now)}
        with self.lock, self._db() as db, db:
            removed["contacts"] = db.execute("DELETE FROM contacts WHERE purge_after<=?", (iso(now),)).rowcount
            old = iso(now - timedelta(days=RETENTION["report_max_days"]))
            closed = iso(now - timedelta(days=RETENTION["report_closed_days"]))
            rows = db.execute("SELECT ref, body FROM reports WHERE purged=0 AND (created<=? OR (status IN ('reviewed','dismissed') AND updated<=?))",
                              (old, closed)).fetchall()
            for ref, body in rows:
                b = json.loads(body)
                keep = {k: b.get(k) for k in ("location_type", "assistance", "people")}
                keep["area"] = b.get("area")
                db.execute("UPDATE reports SET body=?, purged=1, area='' WHERE ref=?", (json.dumps(keep), ref))
                db.execute("DELETE FROM contacts WHERE subject=(SELECT id FROM reports WHERE ref=?)", (ref,))
                self.event(ref, "system", "details_removed", {"reason": "retention period ended"}, db=db)
            removed["reports"] = len(rows)
        return removed


# ------------------------------------------------------------------ official shelter directory
def official_shelters(store, city="delhi"):
    """DUSIB code -> row for the stored public report, or {} when it is unavailable."""
    from service import public_view
    try:
        rows = (public_view(store, city=city).get("shelters") or {}).get("rows", [])
    except Exception:
        return {}
    return {str(r["code"]): r for r in rows}


# ------------------------------------------------------------------ public submissions
def submit_request(d, store, body, ip, source="public_form", invite=None):
    now = d.clock()
    sid = _guards(body, now)
    d.hit(f"req:{ip}", "request")
    d.hit("req:all", "day_requests")
    clean, contact = validate_request(body, official_shelters(store), now, invited_code=invite["code"] if invite else None)
    rec, token, created = d.create_request(clean, contact, sid, source, ip, invite["id"] if invite else None)
    return {"reference": rec["ref"], "token": token, "created": created,
            "message": ("Your requirement was received and is awaiting verification. Submission does not guarantee delivery."
                        if created else "This requirement was already received. Use the tracking details from your first submission.")}


def submit_report(d, body, ip):
    now = d.clock()
    sid = _guards(body, now)
    d.hit(f"rep:{ip}", "report")
    d.hit("rep:all", "day_reports")
    clean, contact = validate_report(body, now)
    ref, created = d.create_report(clean, contact, sid)
    return {"reference": ref, "created": created,
            "message": "Thank you. A Duty Officer will review this as an unverified lead. Nothing is dispatched automatically."}


def invite_info(d, token, ip, store):
    if not d.check_free(f"inv:{ip}", "invite"):
        raise AuthError("Too many attempts. Try again later.", 429, "rate_limited", retry_after=300)
    inv = d.invite_by_token(token) if isinstance(token, str) and 20 <= len(token) <= 80 else None
    if not inv or inv["status"] != "active" or inv["expires"] <= iso(d.clock()):
        d.hit(f"inv:{ip}", "invite")
        raise AuthError("This link is no longer valid. Ask the Duty Officer for a new one.", 404, "invalid_link")
    row = official_shelters(store).get(inv["code"])
    return inv, {"code": inv["code"], "name": row["name"] if row else f"Shelter {inv['code']}", "expires": inv["expires"]}


def invite_submit(d, store, body, ip):
    sid = body.get("submission_id")
    if isinstance(sid, str) and d.by_sub(sid):  # a repeated send after a lost reply returns the same reference and token
        again = d.by_sub(sid)
        return {"reference": again["ref"], "token": d.track_token(sid), "created": False,
                "message": "This requirement was already received. Keep your tracking details."}
    inv, _ = invite_info(d, body.get("token"), ip, store)
    with d.lock:
        inv = d.invite_by_token(body["token"])  # re-read under the lock: replay protection
        if inv["status"] != "active":
            raise AuthError("This link is no longer valid. Ask the Duty Officer for a new one.", 404, "invalid_link")
        out = submit_request(d, store, {**body, "org_type": "government_shelter", "city": "delhi"}, ip, "shelter_link", inv)
    return out


# ------------------------------------------------------------------ operational status (derived)
PUBLIC_STATUS = {"pending": "Submitted", "under_verification": "Under verification", "verified": "Verified", "rejected": "Rejected",
                 "duplicate": "Closed as a duplicate", "expired": "Expired",
                 "partially_allocated": "Partially allocated", "allocated": "Allocated", "in_transit": "In transit",
                 "partially_fulfilled": "Partially fulfilled", "fulfilled": "Fulfilled"}


def site_key(req):
    v = req["verification"] or {}
    return v.get("site_key")


def fulfilment(req, state):
    """Operational progress of a verified requirement, derived from the board ledger. Never stored,
    never settable by a requester. Public users cannot mark anything allocated or fulfilled."""
    v = req["verification"]
    if req["status"] != "verified" or not v:
        return {"state": req["status"]}
    key = v.get("site_key")
    site = state["sites"].get(key) if state else None
    ops = state["ops"]["requests"].get(key) if state and site else None
    confirmed = v["confirmed_qty"]
    if not site or not ops:
        return {"state": "verified", "confirmed": confirmed, "outstanding": None, "reserved": None, "in_transit": None, "delivered": None}
    outstanding = site["quantity"]
    reserved, transit = ops["reserved"], ops["in_transit"]
    delivered = max(0, ops["received_qty"] - v.get("baseline_received", 0))
    if site["issue"] == "Confirmation expired":
        st = "expired"
    elif delivered and outstanding == 0 and not reserved and not transit:
        st = "fulfilled"
    elif transit:
        st = "in_transit"
    elif delivered:
        st = "partially_fulfilled"
    elif reserved and reserved >= outstanding > 0:
        st = "allocated"
    elif reserved:
        st = "partially_allocated"
    else:
        st = "verified"
    return {"state": st, "confirmed": confirmed, "outstanding": outstanding, "reserved": reserved, "in_transit": transit, "delivered": delivered}


def track(d, store, ref, token, ip):
    """What a requester may see. Wrong reference and wrong token give the same answer."""
    if not d.check_free(f"trk:{ip}", "track"):
        raise AuthError("Too many attempts. Try again later.", 429, "rate_limited", retry_after=300)
    d.sweep()
    req = d.request(ref) if isinstance(ref, str) and re.fullmatch(r"BR-[0-9A-F]{8}", ref) else None
    ok = bool(req) and isinstance(token, str) and hmac.compare_digest(sha(token), req["tok_hash"])
    if not ok:
        d.hit(f"trk:{ip}", "track")
        raise AuthError("We could not find a request with those details.", 404, "not_found")
    from service import board_state
    st = fulfilment(req, board_state(store.get()) if req["status"] == "verified" else None)
    b = req["body"]
    steps = [{"time": e["time"], "label": {"submitted": "Request submitted", "started": "Verification started", "verified": "Requirement verified",
                                            "rejected": "Request closed without verification", "expired": "Request expired",
                                            "duplicate": "Closed as a duplicate of an earlier request", "reconfirm": "Reconfirmation requested"}.get(e["kind"], e["kind"]),
              "note": e.get("public_note", "")} for e in d.events(req["ref"], public_only=True)]
    out = {"reference": req["ref"], "status": st["state"], "status_label": PUBLIC_STATUS.get(st["state"], st["state"]),
           "organisation": req["name"], "area": req["area"], "official_code": req["code"] or None, "submitted": req["created"],
           "requested": req["requested"], "needed_by": req["needed_by"], "timeline": steps,
           "note": "Verification does not guarantee delivery. Delivery depends on verified stock and volunteers."}
    if req["status"] == "verified":
        out["progress"] = {k: st[k] for k in ("confirmed", "outstanding", "reserved", "in_transit", "delivered")}
        out["valid_until"] = (req["verification"] or {}).get("valid_until")
    return out


# ------------------------------------------------------------------ duplicate review
def related(d, req, coords=None, pairs=None, others=None):
    """Potential duplicates and related requests. Flags only: nothing is ever discarded automatically."""
    coords = coords if coords is not None else d.coords()
    pairs = pairs if pairs is not None else d.pairs()
    others = others if others is not None else d.requests()
    decided = {tuple(sorted((p["a"], p["b"]))) for p in pairs if p["state"] == "separate"}
    out = []
    here = (req["body"].get("needed_by") or req["needed_by"])
    for o in others:
        if o["ref"] == req["ref"] or o["status"] in ("rejected",) or tuple(sorted((o["ref"], req["ref"]))) in decided:
            continue
        rel = []
        if req["code"] and o["code"] == req["code"]:
            rel.append("Same official shelter code")
        if norm(o["name"]) == norm(req["name"]) and norm(o["area"]) == norm(req["area"]):
            rel.append("Same organisation name and area")
        elif jaccard(o["body"].get("reason", ""), req["body"].get("reason", "")) >= 0.6 and norm(o["area"]) == norm(req["area"]):
            rel.append("Similar description in the same area")
        a, b = coords.get("shelter:" + req["code"]), coords.get("shelter:" + o["code"]) if o["code"] else None
        if a and b and req["code"] != o["code"] and metres((a["lat"], a["lon"]), (b["lat"], b["lon"])) <= PROXIMITY_M:
            rel.append("Verified locations within %d m" % PROXIMITY_M)
        if not rel:
            continue
        gap = abs((datetime.fromisoformat(o["needed_by"]) - datetime.fromisoformat(here)).total_seconds()) / 3600
        exact = bool(req["code"] and o["code"] == req["code"] and o["requested"] == req["requested"] and gap < 12)
        out.append({"ref": o["ref"], "status": o["status"], "name": o["name"], "area": o["area"], "requested": o["requested"],
                    "needed_by": o["needed_by"], "created": o["created"], "reasons": rel,
                    "kind": "likely duplicate" if exact else "possibly related", "overlap": gap < 72,
                    "marked": next((p["state"] for p in pairs if {p["a"], p["b"]} == {o["ref"], req["ref"]}), None)})
    return out


# ------------------------------------------------------------------ officer views
def _row(r, rel=0, fulfil=None):
    v = r["verification"] or {}
    return {"ref": r["ref"], "created": r["created"], "updated": r["updated"], "status": r["status"], "name": r["name"], "code": r["code"] or None,
            "area": r["area"], "org_type": r["org_type"], "urgency": v.get("urgency") or r["urgency"], "needed_by": r["needed_by"],
            "requested": r["requested"], "people": r["people"], "source": r["source"], "flags": rel,
            "confirmed": v.get("confirmed_qty"), "valid_until": v.get("valid_until"), "operational": (fulfil or {}).get("state"),
            "code_checked": r["body"].get("code_checked")}


def list_requests(d, query, store=None):
    d.sweep()
    rows = d.requests()
    state = None
    if store is not None and any(r["status"] == "verified" for r in rows):
        from service import board_state
        state = board_state(store.get())
    coords, pairs = d.coords(), d.pairs()
    open_rows = [r for r in rows if r["status"] in OPEN]
    flagged = {r["ref"]: len(related(d, r, coords, pairs, rows)) for r in open_rows}
    q = norm(query.get("q", ""))
    out = []
    for r in rows:
        if query.get("status") not in (None, "", "all") and r["status"] != query["status"]:
            continue
        if query.get("urgency") not in (None, "", "all") and ((r["verification"] or {}).get("urgency") or r["urgency"]) != query["urgency"]:
            continue
        if query.get("org_type") not in (None, "", "all") and r["org_type"] != query["org_type"]:
            continue
        if query.get("source") not in (None, "", "all") and r["source"] != query["source"]:
            continue
        if query.get("area") and norm(query["area"]) not in norm(r["area"]):
            continue
        if q and q not in norm(" ".join((r["name"], r["code"], r["ref"], r["area"]))):
            continue
        if query.get("from") and r["created"][:10] < query["from"]:
            continue
        if query.get("to") and r["created"][:10] > query["to"]:
            continue
        if query.get("due_before") and r["needed_by"][:16] > query["due_before"]:
            continue
        f = fulfilment(r, state) if r["status"] == "verified" else None
        row = _row(r, flagged.get(r["ref"], 0), f)
        if f:
            row["progress"] = {k: f.get(k) for k in ("confirmed", "outstanding", "reserved", "in_transit", "delivered")}
        out.append(row)
    key = {"newest": (lambda x: x["created"], True), "oldest": (lambda x: x["created"], False), "deadline": (lambda x: x["needed_by"], False),
           "urgency": (lambda x: URGENCY.index(x["urgency"]), True), "quantity": (lambda x: x["requested"], True)}.get(query.get("sort"), (lambda x: x["created"], True))
    out.sort(key=key[0], reverse=key[1])
    size = 25
    try:
        page = max(1, int(query.get("page", 1)))
    except ValueError:
        page = 1
    return {"total": len(out), "page": page, "pages": max(1, -(-len(out) // size)), "items": out[(page - 1) * size: page * size]}


def request_detail(d, store, ref):
    from service import board_state
    d.sweep()
    r = d.request(ref)
    if not r:
        raise AuthError("Request not found.", 404, "not_found")
    official = official_shelters(store).get(r["code"]) if r["code"] else None
    state = board_state(store.get())
    key = (r["verification"] or {}).get("site_key") or _site_key(r, official)
    site = state["sites"].get(key)
    rel = related(d, r)
    history = [x for x in d.requests() if x["ref"] != ref and ((r["code"] and x["code"] == r["code"]) or (norm(x["name"]) == norm(r["name"])))]
    return {"request": {**_row(r, len(rel)), "body": r["body"], "verification": r["verification"]},
            "events": d.events(ref), "related": rel, "has_contact": d.contact(r["id"]) is not None,
            "history": [_row(x) for x in history[:10]],
            "dusib": None if not official else {k: official.get(k) for k in ("code", "name", "type", "capacity", "latest", "median", "change", "tier", "status")},
            "board": None if not site else {"key": key, "outstanding": site["quantity"], "committed": site["committed"], "until": site["until"],
                                          "issue": site["issue"], "by": site.get("by")},
            "fulfilment": fulfilment(r, state), "allowed": sorted(TRANSITIONS[r["status"]])}


def _site_key(r, official):
    if r["code"] and official:
        return f"ns-{r['code']}"
    return r["name"].casefold()


# ------------------------------------------------------------------ officer actions
def _need(ok, message, reason="invalid", status=400):
    if not ok:
        raise AuthError(message, status, reason)


def _move(r, to):
    if to not in TRANSITIONS[r["status"]]:
        raise AuthError(f"A request that is {r['status'].replace('_', ' ')} cannot become {to.replace('_', ' ')}.", 409, "transition")


def act(d, store, op, body, officer):
    """Duty Officer actions on requests. Server-enforced lifecycle; every action is recorded."""
    ref = body.get("ref")
    r = d.request(ref) if isinstance(ref, str) else None
    _need(r, "Request not found.", "not_found", 404)
    who = officer.code
    note = " ".join(str(body.get("note") or "").split())[:300]
    pub_note = " ".join(str(body.get("public_note") or "").split())[:200]
    with d.lock:
        r = d.request(ref)
        if op == "start":
            _move(r, "under_verification")
            if r["status"] == "under_verification":
                raise AuthError("Verification has already started.", 409, "transition")
            d.update_request(ref, status="under_verification")
            d.event(ref, who, "started", {}, public=True)
            return {"status": "under_verification"}
        if op == "attempt":
            _need(r["status"] in ("under_verification", "verified"), "Start verification before recording an attempt.", "transition", 409)
            method = body.get("method")
            _need(method in VERIFY_METHODS, "Choose how contact was attempted.")
            outcome = body.get("outcome")
            _need(outcome in ("reached", "not_reached", "called_back_later"), "Choose the outcome.")
            _need(body.get("attested") is True, "Confirm that you made this attempt yourself.")
            d.event(ref, who, "attempt", {"method": method, "outcome": outcome, "note": note})
            return {"recorded": True}
        if op == "verify":
            return _verify(d, store, r, body, officer, note)
        if op == "reject":
            _move(r, "rejected")
            _need(note, "Give a reason for rejecting this request.")
            d.update_request(ref, status="rejected")
            d.event(ref, who, "rejected", {"reason": note, "public_note": pub_note}, public=True)
            return {"status": "rejected"}
        if op == "reconfirm":
            _move(r, "under_verification")
            d.update_request(ref, status="under_verification")
            d.event(ref, who, "reconfirm", {"reason": note, "public_note": pub_note}, public=True)
            return {"status": "under_verification"}
        if op == "expire":
            _move(r, "expired")
            d.update_request(ref, status="expired")
            d.event(ref, who, "expired", {"reason": note or "closed by officer"}, public=True)
            return {"status": "expired"}
        if op in ("duplicate", "separate"):
            other = d.request(body.get("other"))
            _need(other and other["ref"] != ref, "Choose the other request.")
            _need(note, "Give a reason.")
            if op == "duplicate":
                _move(r, "duplicate")
                d.update_request(ref, status="duplicate")
                d.mark_pair(ref, other["ref"], "duplicate", note, who)
                d.event(ref, who, "duplicate", {"of": other["ref"], "reason": note}, public=True)
                d.event(other["ref"], who, "duplicate_linked", {"duplicate": ref})
            else:
                d.mark_pair(ref, other["ref"], "separate", note, who)
                d.event(ref, who, "kept_separate", {"from": other["ref"], "reason": note})
                d.event(other["ref"], who, "kept_separate", {"from": ref, "reason": note})
            return {"recorded": True}
    raise AuthError("Unsupported operation.", 400, "invalid")


def verify_command_id(ref, n):
    return f"dv-{ref}-{n}"


def _verify(d, store, r, body, officer, note):
    """Confirm demand. Writes the operational requirement through the ordinary `request` command.

    Safe to repeat: the board command ID is fixed per verification attempt, and if the board already
    holds that command the board is not written twice. The board sets the outstanding quantity to the
    confirmed figure (an absolute value, not an addition), so repeating or re-verifying can never double
    count, and reservations already made stay in force (the planner flags any that exceed the new figure)."""
    from service import execute, board_state
    from service import find_request
    ref = r["ref"]
    _need(r["status"] in ("under_verification", "verified"), "Start verification first.", "transition", 409)
    _need(body.get("attested") is True, "Confirm that you completed this verification yourself.")
    method = body.get("method")
    _need(method in VERIFY_METHODS, "Choose the verification method.")
    automated = bool(getattr(officer, "automated", False))
    _need(automated or method not in AUTOMATED_METHODS, "That method is used by the automated rules only. Choose how you verified the request yourself.")
    _need(not automated or method in AUTOMATED_METHODS, "The automated rules can only verify through a verified channel.")
    qty = body.get("confirmed_qty")
    _need(type(qty) is int and 1 <= qty <= 100000, "Enter the confirmed number of blankets still needed (1 or more).")
    urgency = body.get("urgency", r["urgency"])
    _need(urgency in URGENCY, "Choose an urgency level.")
    now = d.clock()
    valid = body.get("valid_until")
    _need(isinstance(valid, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", valid), "Set how long this requirement stays valid.")
    valid_iso = iso(datetime.fromisoformat(valid).replace(tzinfo=IST))
    _need(now < datetime.fromisoformat(valid_iso) <= now + timedelta(days=MAX_VALIDITY_DAYS),
          f"The validity period must end in the future, within {MAX_VALIDITY_DAYS} days.")
    if qty != r["requested"]:
        _need(note, "Give a reason for adjusting the quantity.")
    official = official_shelters(store).get(r["code"]) if r["code"] else None
    key = _site_key(r, official)
    name = official["name"] if official else r["name"]
    doc = store.get()
    from plan import upgrade
    upgrade(doc)
    existing = doc["sites"].get(key)
    claimed = [x for x in d.requests(("verified",)) if x["ref"] != ref and (x["verification"] or {}).get("site_key") == key]
    if existing and not (r["verification"] or {}).get("site_key") == key and body.get("replace_existing") is not True:
        raise AuthError(f"The board already records an outstanding requirement of {existing['quantity']} for this shelter"
                        f"{' from another verified request' if claimed else ''}. Confirm that the new figure replaces it, "
                        "not adds to it.", 409, "existing_requirement")
    n = ((r["verification"] or {}).get("count") or 0) + 1
    cid = verify_command_id(ref, n)
    ops = board_state(doc)["ops"]["requests"].get(key) or {}
    baseline = (r["verification"] or {}).get("baseline_received", ops.get("received_qty", 0))
    pending = {"count": n, "command": cid}
    d.event(ref, officer.code, "verify_started", {"command": cid, "qty": qty})
    cmd = {"action": "request", "name": name, "quantity": qty, "until": valid, "confirmed": True, "item": "blankets", "city": "delhi",
           "by": officer.code, "reason": "Verified demand " + ref[:7] + "-" + ref[7:]}  # grouped so the board never mistakes the reference for a phone number
    if official:
        cmd["ref"] = r["code"]
    committed_already = find_request(doc, cid)
    if committed_already is None:
        res = None
        for _ in range(3):
            res = execute(store, {**cmd, "id": cid, "version": store.get()["version"]})
            if res["code"] == 200:
                break
            if res["reason"] not in ("stale_revision", "contention"):
                break
        if res["code"] != 200 and res["reason"] != "duplicate":
            d.event(ref, officer.code, "verify_failed", {"command": cid, "reason": res["reason"]})
            raise AuthError(res["message"] or "The board did not accept this requirement.", 409, res["reason"])
    verification = {**(r["verification"] or {}), **pending, "method": method, "officer": officer.code, "verified_at": iso(now),
                    "confirmed_qty": qty, "valid_until": valid_iso, "urgency": urgency, "adjust_reason": note if qty != r["requested"] else "",
                    "site_key": key, "baseline_received": baseline, "attestation": "automated rules" if automated else "officer attested"}
    verification["verified_at_first"] = (r["verification"] or {}).get("verified_at_first") or iso(now)
    d.update_request(ref, status="verified", verification=verification, urgency=urgency)
    d.event(ref, officer.code, "verified", {"method": method, "qty": qty, "valid_until": valid_iso, "adjust_reason": verification["adjust_reason"],
                                            "note": note, "command": cid}, public=True)
    return {"status": "verified", "site_key": key, "command": cid}


def contact_for(d, ref, officer):
    r = d.request(ref)
    _need(r, "Request not found.", "not_found", 404)
    c = d.contact(r["id"])
    d.event(ref, officer.code, "contact_viewed", {})
    return {"contact": None if not c else {"method": CONTACT_METHODS.get(c["method"], c["method"]), "value": c["value"]}}


def act_report(d, op, body, officer):
    r = d.report(body.get("ref"))
    _need(r, "Report not found.", "not_found", 404)
    status = {"review": "reviewed", "follow_up": "follow_up", "dismiss": "dismissed"}.get(op)
    _need(status, "Unsupported operation.")
    note = " ".join(str(body.get("note") or "").split())[:300]
    if status == "dismissed":
        _need(note, "Give a reason for dismissing the report.")
    d.set_report(r["ref"], status)
    d.event(r["ref"], officer.code, status, {"note": note})
    return {"status": status}


def list_reports(d, query):
    d.purge()
    q = norm(query.get("q", ""))
    out = []
    for r in d.reports():
        b = r["body"]
        if query.get("status") not in (None, "", "all") and r["status"] != query["status"]:
            continue
        if query.get("assistance") not in (None, "", "all") and r["assistance"] != query["assistance"]:
            continue
        if q and q not in norm(" ".join((r["ref"], b.get("area") or "", b.get("landmark") or ""))):
            continue
        out.append({"ref": r["ref"], "created": r["created"], "status": r["status"], "assistance": r["assistance"], "area": b.get("area") or "Removed after retention",
                    "location_type": b.get("location_type"), "landmark": b.get("landmark"), "people": b.get("people"), "observed_at": b.get("observed_at"),
                    "notes": b.get("notes"), "geo": b.get("geo"), "purged": bool(r["purged"]), "has_contact": d.contact(r["id"]) is not None})
    _flag_reports(out)
    size = 25
    page = max(1, int(query.get("page", 1) or 1)) if str(query.get("page", 1)).isdigit() else 1
    return {"total": len(out), "page": page, "pages": max(1, -(-len(out) // size)), "items": out[(page - 1) * size: page * size]}


def _flag_reports(rows):
    """Overlapping or duplicate citizen reports: same locality and landmark, observed within 48 hours.
    Flags only. Both reports stay as submitted; an officer decides what they mean."""
    live = [r for r in rows if r["status"] != "dismissed" and not r["purged"]]
    for r in rows:
        r["related"] = []
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            if norm(a["area"]) != norm(b["area"]):
                continue
            try:
                gap = abs((datetime.fromisoformat(a["observed_at"]) - datetime.fromisoformat(b["observed_at"])).total_seconds()) / 3600
            except (TypeError, ValueError):
                continue
            same_spot = norm(a["landmark"] or "") == norm(b["landmark"] or "") or jaccard(a["landmark"] or "", b["landmark"] or "") >= 0.6
            if same_spot and gap <= 48:
                a["related"].append({"ref": b["ref"], "reason": "Same area and landmark, seen within 48 hours"})
                b["related"].append({"ref": a["ref"], "reason": "Same area and landmark, seen within 48 hours"})


def report_contact(d, ref, officer):
    r = d.report(ref)
    _need(r, "Report not found.", "not_found", 404)
    c = d.contact(r["id"])
    d.event(ref, officer.code, "contact_viewed", {})
    return {"contact": None if not c else {"method": CONTACT_METHODS.get(c["method"], c["method"]), "value": c["value"]}}


# ------------------------------------------------------------------ invitations (officer)
def make_invite(d, store, body, officer):
    code = str(body.get("code") or "")
    official = official_shelters(store)
    _need(code in official, "Choose a shelter from the DUSIB list.")
    hours = body.get("hours", 72)
    _need(type(hours) is int and 1 <= hours <= 336, "Choose a validity of 1 to 336 hours.")
    note = " ".join(str(body.get("note") or "").split())[:120]
    iid, token = d.create_invite(code, officer.code, hours, note)
    d.event("invite:" + iid, officer.code, "invite_created", {"code": code, "hours": hours})
    # The raw token is returned once, to be copied by the officer. Only its hash is stored.
    return {"id": iid, "token": token, "path": "#confirm/" + token, "code": code, "shelter": official[code]["name"], "hours": hours}


def revoke_invite(d, body, officer):
    ok = d.revoke_invite(str(body.get("id") or ""))
    _need(ok, "That link is not active.", "not_found", 404)
    d.event("invite:" + body["id"], officer.code, "invite_revoked", {})
    return {"revoked": True}


# ------------------------------------------------------------------ coordinates (officer)
def set_coordinates(d, store, body, officer):
    kind = body.get("kind")
    _need(kind in ("shelter", "hub"), "Choose a shelter or a collection point.")
    key = str(body.get("key") or "")
    if kind == "shelter":
        _need(key in official_shelters(store), "Choose a shelter from the DUSIB list.")
    else:
        from plan import upgrade
        doc = store.get(); upgrade(doc)
        _need(key in doc["hubs"], "Choose a registered collection point.")
    lat, lon = body.get("lat"), body.get("lon")
    for v in (lat, lon):
        _need(isinstance(v, (int, float)) and not isinstance(v, bool), "Enter latitude and longitude as numbers.")
    _need(DELHI_BOX[0] <= lat <= DELHI_BOX[1] and DELHI_BOX[2] <= lon <= DELHI_BOX[3],
          "These coordinates are outside Delhi. Latitude should be about 28.4 to 28.9 and longitude 76.8 to 77.4.")
    source = body.get("source")
    _need(source in COORD_SOURCES, "Choose where these coordinates came from.")
    _need(body.get("attested") is True, "Confirm that you have checked this location.")
    note = " ".join(str(body.get("note") or "").split())[:160]
    _need(note, "Describe how the location was checked.")
    d.set_coord(f"{kind}:{key}", round(float(lat), 6), round(float(lon), 6), source, note, officer.code)
    d.event(f"coord:{kind}:{key}", officer.code, "coordinates_set", {"source": source})
    return {"key": f"{kind}:{key}"}


def remove_coordinates(d, body, officer):
    key = str(body.get("key") or "")
    _need(d.del_coord(key), "No coordinates are recorded for that location.", "not_found", 404)
    d.event("coord:" + key, officer.code, "coordinates_removed", {})
    return {"removed": True}


# ------------------------------------------------------------------ summary, priority, map, notifications
def _verified_items(d, state, now):
    items = []
    for r in d.requests(("verified",)):
        v = r["verification"]
        f = fulfilment(r, state)
        if f.get("outstanding") is None:
            continue
        site = state["sites"].get(v["site_key"]) or {}
        shortage = None if site.get("issue") else site.get("free")
        items.append({"ref": r["ref"], "name": r["name"], "urgency": v.get("urgency") or r["urgency"], "shortage": shortage,
                      "needed_by": r["needed_by"], "verified_at": v.get("verified_at_first") or v["verified_at"], "received": f.get("delivered") or 0,
                      "code": r["code"] or None})
    return items


def summary(d, store, now=None):
    from service import board_state
    d.sweep()
    d.purge()
    now = now or d.clock()
    reqs = d.requests()
    state = board_state(store.get())
    coords, pairs = d.coords(), d.pairs()
    open_rows = [r for r in reqs if r["status"] in OPEN]
    dups = sum(1 for r in open_rows if related(d, r, coords, pairs, reqs))
    verified = [r for r in reqs if r["status"] == "verified"]
    fl = {r["ref"]: fulfilment(r, state) for r in verified}
    keys = {r["verification"]["site_key"] for r in verified}
    sites = {k: state["sites"][k] for k in keys if k in state["sites"]}
    ledger = state["ops"]["totals"]["demand"]
    urgent = [r for r in verified if (r["verification"].get("urgency") in ("high", "critical")) and (fl[r["ref"]].get("outstanding") or 0) > 0]
    reports = d.reports()
    return {
        "now": iso(now),
        "counts": {
            "pending": sum(1 for r in reqs if r["status"] == "pending"),
            "reports_new": sum(1 for r in reports if r["status"] == "new"),
            "under_verification": sum(1 for r in reqs if r["status"] == "under_verification"),
            "verified": len(verified),
            "outstanding_blankets": ledger["total_outstanding"], "allocated_blankets": ledger["committed"],
            "unallocated_blankets": ledger["unallocated"], "demand_ledger": ledger,
            "fulfilled": sum(1 for f in fl.values() if f["state"] == "fulfilled"),
            "expired": sum(1 for r in reqs if r["status"] == "expired"),
            "duplicates": dups, "urgent_verified": len(urgent),
            "total_requests": len(reqs), "total_reports": len(reports),
        },
        "notifications": notifications(d, reqs, reports, dups, urgent, fl, state, now),
        "invites": d.invites()[:20],
    }


def notifications(d, reqs, reports, dups, urgent, fl, state, now):
    out = []
    pending = [r for r in reqs if r["status"] == "pending"]
    if pending:
        out.append({"severity": "info", "title": f"{len(pending)} new blanket request{'s' if len(pending) != 1 else ''}", "detail": "Waiting for a Duty Officer to start verification.", "route": "incoming"})
    new_reports = [r for r in reports if r["status"] == "new"]
    if new_reports:
        out.append({"severity": "info", "title": f"{len(new_reports)} new citizen report{'s' if len(new_reports) != 1 else ''}", "detail": "Unverified leads awaiting review.", "route": "reports"})
    if dups:
        out.append({"severity": "warning", "title": f"{dups} request{'s' if dups != 1 else ''} may be duplicates", "detail": "Compare them before verifying.", "route": "queue"})
    ver = [r for r in reqs if r["status"] == "under_verification"]
    if ver:
        out.append({"severity": "info", "title": f"{len(ver)} verification{'s' if len(ver) != 1 else ''} in progress", "detail": "Record the outcome once you have confirmed with the shelter.", "route": "queue"})
    soon = iso(now + timedelta(hours=24))
    for r in reqs:
        if r["status"] == "verified" and (r["verification"] or {}).get("valid_until", "9") <= soon:
            out.append({"severity": "warning", "title": f"Requirement for {r['name']} expires within 24 hours", "detail": "Reconfirm it or let it lapse.", "route": "verified"})
    for r in urgent:
        out.append({"severity": "critical", "title": f"Urgent verified shortage: {r['name']}", "detail": f"{fl[r['ref']]['outstanding']} blankets still outstanding.", "route": "verified"})
    for r in reqs:
        f = fl.get(r["ref"])
        if f and f["state"] == "partially_fulfilled":
            out.append({"severity": "info", "title": f"Partly fulfilled: {r['name']}", "detail": f"{f['delivered']} received, {f['outstanding']} outstanding.", "route": "verified"})
    waiting = state["ops"]["totals"]["awaiting_receipt"]
    if waiting:
        out.append({"severity": "warning", "title": f"{waiting} delivery receipt{'s' if waiting != 1 else ''} awaiting confirmation", "detail": "Record what the shelter received.", "route": "deliveries"})
    return out


def priority(d, store, now=None):
    from prioritise import potential_need, verified_demand
    from service import board_state, public_view
    now = now or d.clock()
    state = board_state(store.get())
    pub = public_view(store)
    pending = {}
    for r in d.requests(OPEN):
        if r["code"]:
            pending[r["code"]] = pending.get(r["code"], 0) + 1
    handled = {r["code"] for r in d.requests(("verified",)) if r["code"]}  # already in the verified list below
    rows = [r for r in (pub.get("shelters") or {}).get("rows", []) if str(r["code"]) not in handled]
    a = potential_need(rows, pending, pub.get("weather"), now) if rows else {"items": [], "context": None, "method": "", "unavailable": True}
    items = _verified_items(d, state, now)
    supply = state["supply"]
    b = verified_demand(items, now, supply)
    return {"potential": {**a, "items": a["items"][:50]}, "verified": b, "supply": supply}


def demand_map(d, store, now=None):
    """Markers from officer-verified coordinates only. Citizen reports are never plotted."""
    from service import board_state
    now = now or d.clock()
    coords = d.coords()
    official = official_shelters(store)
    state = board_state(store.get())
    reqs = d.requests(("pending", "under_verification", "verified"))
    markers, missing = [], []

    def at(key):
        return coords.get(key)

    def add(kind, key, label, detail, extra=None):
        c = at(key)
        if not c:
            return False
        markers.append({"kind": kind, "key": key, "lat": c["lat"], "lon": c["lon"], "label": label, "detail": detail,
                        "source": COORD_SOURCES.get(c["source"], c["source"]), "verified_by": c["by"], "verified_at": c["time"], **(extra or {})})
        return True

    fl = {r["ref"]: fulfilment(r, state) for r in reqs if r["status"] == "verified"}
    planned = set()
    for r in reqs:
        key = f"shelter:{r['code']}" if r["code"] else None
        if r["status"] == "verified":
            f = fl[r["ref"]]
            urgent = (r["verification"].get("urgency") in ("high", "critical")) and (f.get("outstanding") or 0) > 0
            ok = key and add("urgent" if urgent else "verified_need", key, r["name"], f"{f.get('outstanding')} blankets outstanding · {r['ref']}") if key else False
        else:
            ok = key and add("pending", key, r["name"], f"{r['requested']} requested, awaiting verification · {r['ref']}") if key else False
        if not ok:
            missing.append({"ref": r["ref"], "name": r["name"], "code": r["code"] or None, "status": r["status"],
                            "reason": "Location not verified" if r["code"] else "No official shelter code, so no location can be shown"})
        elif key:
            planned.add(key)
    for code, row in official.items():
        if f"shelter:{code}" not in planned:
            add("shelter", f"shelter:{code}", row["name"], f"NS {code} · {row.get('type') or 'shelter'}")
    for key, h in state["hubs"].items():
        if not h["issue"] and (h["free"] or 0) > 0:
            add("stock", f"hub:{key}", h["name"], f"{h['free']} blankets available", {"private": True})
    for t in state["trips"].values():
        if t["state"] == "moving":
            s = state["sites"].get(t["site"])
            if s:
                key = f"shelter:{s['ref']['code']}" if s.get("ref") else None
                if key:
                    add("delivery", key, s["name"], f"{t['qty'] - t.get('delivered', 0)} blankets in transit")
    return {"now": iso(now), "markers": markers, "unlocated": missing, "coords": [{"key": k, **v} for k, v in coords.items()],
            "box": DELHI_BOX, "counts": {"markers": len(markers), "recorded_locations": len(coords), "shelters": len(official)}}


# ---- small key/value store. Demonstration tooling uses it freely; the live application writes only the reallocation reference plan and
# the officer decisions on it (Phase 5B.1), and only when an officer decides.
def _meta_get(self, key, default=None):
    with self._db() as db:
        row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def _meta_set(self, key, value):
    if key == "secret":
        raise ValueError("reserved")
    with self._db() as db, db:
        db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, json.dumps(value)))


DemandStore.meta_get, DemandStore.meta_set = _meta_get, _meta_set


def _loc_set_many(self, rows):
    """Write many `locations` rows in one transaction. rows: (key, lat, lon, state, source, method, note, by, extra)."""
    stamp = iso(self.clock())
    with self._db() as db, db:
        db.executemany("INSERT OR REPLACE INTO locations VALUES(?,?,?,?,?,?,?,?,?,?)",
                       [(k, la, lo, st, so, me, no, by, stamp, json.dumps(ex or {})) for k, la, lo, st, so, me, no, by, ex in rows])


def _wipe(self):
    """Remove every request, report, event, location and coordinate (demonstration reset). Keeps the signing secret."""
    with self.lock, self._db() as db, db:
        for table in ("requests", "reports", "contacts", "events", "invites", "dups", "coords", "locations", "limits"):
            db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM meta WHERE key<>'secret'")


DemandStore.loc_set_many, DemandStore.wipe = _loc_set_many, _wipe
