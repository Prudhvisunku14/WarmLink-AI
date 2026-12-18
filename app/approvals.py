"""Phase 5B.2: storage for automated approval and verification.

One SQLite file, kept apart from the operational board, the accounts and the demand store:

    live mode   approvals.sqlite in the project folder (git-ignored, like the other stores)
    demo mode   demo/approvals.sqlite, inside the marked demonstration folder

Nothing here is an authority on stock, demand or identity. It records WHY a decision was made (the evaluation, every rule that passed
or failed), WHO or WHAT made it, what an officer later did about it, and the one-time codes used to confirm deliveries. The board,
the accounts and the demand records are changed only through their own commands.

Every write that must not happen twice (spending a one-time code, creating an enrolment, taking a task) is a single SQL statement whose
WHERE clause carries the condition, inside a `BEGIN IMMEDIATE` transaction, so two requests arriving together cannot both succeed.
"""

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from feeds import IST

ENROL_TTL_HOURS = 7 * 24
CONTACT_TTL_MIN = 30
CONTACT_MAX_ATTEMPTS = 5
CONTACT_SENDS_PER_HOUR = 5
OTP_TTL_HOURS = {"handover": 6, "collection": 6, "receipt": 12, "return": 12}
OTP_MAX_ATTEMPTS = 5
CLAIM_SECONDS = 60       # a one-time code claimed by a request that then died is released after this long

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS evaluations(
  id TEXT PRIMARY KEY, seq INTEGER UNIQUE, kind TEXT NOT NULL, record_id TEXT NOT NULL, subject TEXT, created TEXT NOT NULL,
  validation TEXT, eligibility TEXT, risks TEXT, rules TEXT, rule_outcome TEXT, decision TEXT NOT NULL, urgent INTEGER DEFAULT 0,
  explanation TEXT, next_action TEXT, state TEXT NOT NULL DEFAULT 'active', actor TEXT, current INTEGER NOT NULL DEFAULT 1,
  extra TEXT, review TEXT, audit INTEGER, simulated INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS evaluations_record ON evaluations(kind, record_id, current);
CREATE INDEX IF NOT EXISTS evaluations_decision ON evaluations(decision, current);
CREATE TABLE IF NOT EXISTS audit(
  n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, kind TEXT DEFAULT '',
  record_id TEXT DEFAULT '', evaluation TEXT DEFAULT '', detail TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, kind TEXT, record_id TEXT, evaluation TEXT, created TEXT, status TEXT DEFAULT 'open', priority TEXT DEFAULT 'normal',
  title TEXT, detail TEXT, next_action TEXT, route TEXT, resolved_by TEXT, resolved_at TEXT, resolution TEXT);
CREATE INDEX IF NOT EXISTS tasks_open ON tasks(status, priority);
CREATE TABLE IF NOT EXISTS orgs(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, org_type TEXT, registration_ref TEXT, evidence TEXT,
  status TEXT NOT NULL DEFAULT 'verified', verified_by TEXT, verified_at TEXT, revoked_by TEXT, revoked_at TEXT, revoke_reason TEXT, simulated INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS enrolments(
  id TEXT PRIMARY KEY, org_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, created_by TEXT, created TEXT, expires TEXT,
  used_at TEXT, used_by TEXT, note TEXT DEFAULT '', revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS org_links(account_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, enrolment TEXT, linked_at TEXT);
CREATE TABLE IF NOT EXISTS contact(
  account_id TEXT PRIMARY KEY, channel TEXT, nonce TEXT, issued TEXT, expires TEXT, attempts INTEGER DEFAULT 0, verified_at TEXT,
  sends TEXT DEFAULT '[]', simulated INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS stock_history(
  n INTEGER PRIMARY KEY AUTOINCREMENT, hub TEXT NOT NULL, qty INTEGER NOT NULL, prev INTEGER, until TEXT, time TEXT NOT NULL, by TEXT,
  provenance TEXT NOT NULL, request_id TEXT, status TEXT NOT NULL, evaluation TEXT);
CREATE INDEX IF NOT EXISTS stock_hub ON stock_history(hub, n);
CREATE TABLE IF NOT EXISTS stock_verified(hub TEXT PRIMARY KEY, qty INTEGER NOT NULL, by TEXT, time TEXT, note TEXT, reported TEXT);
CREATE TABLE IF NOT EXISTS held(
  id TEXT PRIMARY KEY, evaluation TEXT, kind TEXT, command TEXT NOT NULL, account TEXT, created TEXT, status TEXT DEFAULT 'held');
CREATE TABLE IF NOT EXISTS dispatch_log(
  id TEXT PRIMARY KEY, created TEXT, kind TEXT, pickup TEXT, hub TEXT, site TEXT, qty INTEGER, status TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS otp(
  id TEXT PRIMARY KEY, unit TEXT NOT NULL, stage TEXT NOT NULL, seq INTEGER NOT NULL, nonce TEXT NOT NULL, issued TEXT, expires TEXT,
  attempts INTEGER DEFAULT 0, locked INTEGER DEFAULT 0, claimed_at TEXT, claimed_by TEXT, used_at TEXT, used_by TEXT, qty INTEGER,
  outcome TEXT, UNIQUE(unit, stage, seq));
CREATE TABLE IF NOT EXISTS stage(
  unit TEXT NOT NULL, stage TEXT NOT NULL, party TEXT NOT NULL, qty INTEGER, by TEXT, time TEXT, result TEXT, PRIMARY KEY(unit, stage, party));
CREATE TABLE IF NOT EXISTS disputes(
  id TEXT PRIMARY KEY, unit TEXT, stage TEXT, raised_by TEXT, party TEXT, reason TEXT, created TEXT, status TEXT DEFAULT 'open',
  resolved_by TEXT, resolved_at TEXT, resolution TEXT);
CREATE TABLE IF NOT EXISTS report_tracking(ref TEXT PRIMARY KEY, tok_hash TEXT NOT NULL, created TEXT, escalated INTEGER DEFAULT 0, urgency TEXT, matched TEXT);
CREATE TABLE IF NOT EXISTS ai_advice(record_id TEXT PRIMARY KEY, provider TEXT, labels TEXT, summary TEXT, created TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit entries are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit entries are append-only'); END;
"""


def now_ist():
    return datetime.now(IST)


def iso(dt):
    return dt.isoformat(timespec="seconds")


def sha(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _j(value):
    return json.dumps(value, default=str, sort_keys=True)


class Refused(Exception):
    """A rule of the store refused an operation. `reason` is a stable machine-readable code; `status` the HTTP status."""

    def __init__(self, message, reason="invalid", status=400, retry_after=None):
        super().__init__(message)
        self.reason, self.status, self.retry_after = reason, status, retry_after


class ApprovalStore:
    name = "Local SQLite (approvals)"

    def __init__(self, path, clock=now_ist, simulated=False):
        self.path = Path(path)
        self.clock = clock
        self.simulated = simulated   # rows made in Demo Mode carry this flag, so nothing simulated can pass for a real approval
        self.lock = threading.RLock()
        with self._raw() as db:
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO meta VALUES('secret', ?)", (secrets.token_hex(32),))

    # ------------------------------------------------------------------ connections
    @contextmanager
    def _raw(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def tx(self):
        """A write transaction that takes the database write lock up front, so check-then-write sequences cannot interleave."""
        with self._raw() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                try:
                    db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    def read(self, sql, args=()):
        with self._raw() as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.read(sql, args)
        return rows[0] if rows else None

    def stamp(self):
        return iso(self.clock())

    # ------------------------------------------------------------------ meta
    def meta_get(self, key, default=None):
        r = self.one("SELECT value FROM meta WHERE key=?", (key,))
        return json.loads(r["value"]) if r and r["value"] is not None else default

    def meta_set(self, key, value):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, _j(value)))

    def secret(self):
        return self.one("SELECT value FROM meta WHERE key='secret'")["value"].encode()

    def derive(self, *parts, digits=6):
        """A short code that only this installation can compute: HMAC of the parts under the server secret. Never stored in clear."""
        mac = hmac.new(self.secret(), "|".join(str(p) for p in parts).encode(), hashlib.sha256).digest()
        return str(int.from_bytes(mac[:8], "big") % (10 ** digits)).zfill(digits)

    # ------------------------------------------------------------------ audit
    def audit(self, actor, action, kind="", record_id="", evaluation="", detail=None, db=None):
        row = (self.stamp(), str(actor)[:80], str(action)[:60], kind, str(record_id)[:80], evaluation, _j(detail or {}))
        sql = "INSERT INTO audit(time,actor,action,kind,record_id,evaluation,detail) VALUES(?,?,?,?,?,?,?)"
        if db is not None:
            return db.execute(sql, row).lastrowid
        with self.tx() as c:
            return c.execute(sql, row).lastrowid

    def audit_rows(self, limit=100, kind=None, record_id=None):
        q, a = "SELECT * FROM audit WHERE 1=1", []
        if kind:
            q, a = q + " AND kind=?", a + [kind]
        if record_id:
            q, a = q + " AND record_id=?", a + [record_id]
        rows = self.read(q + " ORDER BY n DESC LIMIT ?", (*a, limit))
        for r in rows:
            r["detail"] = json.loads(r["detail"] or "{}")
        return rows

    # ------------------------------------------------------------------ evaluations
    def record(self, verdict, actor="rule-engine", extra=None):
        """Store one evaluation (and its audit event) and make it the current one for its record. Returns the stored evaluation."""
        with self.tx() as db:
            seq = (db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM evaluations").fetchone()[0])
            eid = f"EV-{seq:06d}"
            db.execute("UPDATE evaluations SET current=0 WHERE kind=? AND record_id=? AND current=1", (verdict["kind"], verdict["record_id"]))
            audit = self.audit(actor, "evaluated", verdict["kind"], verdict["record_id"], eid,
                               {"decision": verdict["decision"], "rule_outcome": verdict["rule_outcome"]}, db)
            db.execute("INSERT INTO evaluations(id,seq,kind,record_id,subject,created,validation,eligibility,risks,rules,rule_outcome,decision,urgent,"
                       "explanation,next_action,state,actor,current,extra,audit,simulated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (eid, seq, verdict["kind"], verdict["record_id"], verdict.get("subject", ""), verdict["time"], verdict["validation"],
                        verdict["eligibility"], _j(verdict["risks"]), _j(verdict["rules"]), verdict["rule_outcome"], verdict["decision"],
                        1 if verdict.get("urgent") else 0, _j(verdict["explanation"]), verdict["next_action"], "active", actor, 1,
                        _j({**(extra or {}), **(verdict.get("extra") or {})}), audit, 1 if self.simulated else 0))
        return self.evaluation(eid)

    def _ev(self, r):
        for k in ("risks", "rules", "explanation", "extra", "review"):
            r[k] = json.loads(r[k]) if r.get(k) else ({} if k in ("extra", "review") else [])
        r["urgent"] = bool(r["urgent"])
        r["current"] = bool(r["current"])
        r["simulated"] = bool(r["simulated"])
        return r

    def evaluation(self, eid):
        r = self.one("SELECT * FROM evaluations WHERE id=?", (eid,))
        return self._ev(r) if r else None

    def current(self, kind, record_id):
        r = self.one("SELECT * FROM evaluations WHERE kind=? AND record_id=? AND current=1", (kind, record_id))
        return self._ev(r) if r else None

    def evaluations(self, decision=None, kind=None, state=None, current=True, urgent=None, limit=200, offset=0, q=None):
        sql, a = "SELECT * FROM evaluations WHERE 1=1", []
        if current:
            sql += " AND current=1"
        for col, val in (("decision", decision), ("kind", kind), ("state", state)):
            if val:
                sql, a = sql + f" AND {col}=?", a + [val]
        if urgent is not None:
            sql, a = sql + " AND urgent=?", a + [1 if urgent else 0]
        if q:
            sql, a = sql + " AND (record_id LIKE ? OR subject LIKE ?)", a + [f"%{q}%", f"%{q}%"]
        rows = self.read(sql + " ORDER BY seq DESC LIMIT ? OFFSET ?", (*a, limit, offset))
        return [self._ev(r) for r in rows]

    def history_of(self, kind, record_id):
        return [self._ev(r) for r in self.read("SELECT * FROM evaluations WHERE kind=? AND record_id=? ORDER BY seq", (kind, record_id))]

    def set_review(self, eid, state, officer, action, reason):
        """An officer's review, override or revocation of an evaluation. `reason` is required and stored with the decision."""
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Give a reason of at least 5 characters. It is recorded with the decision.", "reason")
        with self.tx() as db:
            ev = db.execute("SELECT kind, record_id, state FROM evaluations WHERE id=?", (eid,)).fetchone()
            if not ev:
                raise Refused("Evaluation not found.", "not_found", 404)
            review = {"by": officer, "action": action, "reason": reason[:300], "at": self.stamp(), "previous_state": ev["state"]}
            db.execute("UPDATE evaluations SET state=?, review=? WHERE id=?", (state, _j(review), eid))
            self.audit(officer, f"officer_{action}", ev["kind"], ev["record_id"], eid, {"reason": reason[:300], "state": state}, db)
        return self.evaluation(eid)

    def counts(self, since=None):
        """Dashboard totals from the stored evaluations. `since` is an ISO time or None."""
        where, a = "WHERE current=1", []
        if since:
            where, a = where + " AND created>=?", [since]
        by = self.read(f"SELECT decision, COUNT(*) n FROM evaluations {where} GROUP BY decision", a)
        by_kind = self.read(f"SELECT kind, decision, COUNT(*) n FROM evaluations {where} GROUP BY kind, decision", a)
        total = self.one(f"SELECT COUNT(*) n FROM evaluations {where}", a)["n"]
        overridden = self.one(f"SELECT COUNT(*) n FROM evaluations {where} AND state IN ('overridden','revoked')", a)["n"]
        urgent = self.one(f"SELECT COUNT(*) n FROM evaluations {where} AND urgent=1 AND state='active' AND decision NOT IN ('auto_approved','rejected')", a)["n"]
        return {"total": total, "by_decision": {r["decision"]: r["n"] for r in by}, "overridden": overridden, "urgent_open": urgent,
                "by_kind": {k: {r["decision"]: r["n"] for r in by_kind if r["kind"] == k} for k in {r["kind"] for r in by_kind}}}

    def run_counts(self):
        """Automation successes and failures from the audit trail."""
        r = self.read("SELECT action, COUNT(*) n FROM audit WHERE action IN ('evaluated','automation_error','dispatch_run','dispatch_error') GROUP BY action")
        d = {x["action"]: x["n"] for x in r}
        return {"evaluations": d.get("evaluated", 0), "errors": d.get("automation_error", 0) + d.get("dispatch_error", 0), "dispatch_runs": d.get("dispatch_run", 0)}

    # ------------------------------------------------------------------ tasks
    def open_task(self, kind, record_id, evaluation, title, detail, next_action, priority="normal", route=""):
        """One open task per (kind, record): a re-evaluation replaces the earlier task instead of piling up."""
        with self.tx() as db:
            db.execute("UPDATE tasks SET status='superseded', resolved_at=?, resolution='re-evaluated' WHERE kind=? AND record_id=? AND status='open'",
                       (self.stamp(), kind, record_id))
            tid = "TK-" + secrets.token_hex(4).upper()
            db.execute("INSERT INTO tasks(id,kind,record_id,evaluation,created,status,priority,title,detail,next_action,route) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (tid, kind, record_id, evaluation, self.stamp(), "open", priority, title[:140], detail[:400], next_action[:300], route))
        return tid

    def close_tasks(self, kind, record_id, by, resolution):
        with self.tx() as db:
            db.execute("UPDATE tasks SET status='done', resolved_by=?, resolved_at=?, resolution=? WHERE kind=? AND record_id=? AND status='open'",
                       (by, self.stamp(), resolution[:200], kind, record_id))

    def tasks(self, status="open", limit=200):
        rows = self.read("SELECT * FROM tasks WHERE status=? ORDER BY CASE priority WHEN 'urgent' THEN 0 ELSE 1 END, created DESC LIMIT ?", (status, limit))
        return rows

    # ------------------------------------------------------------------ verified organisations and enrolment codes
    def add_org(self, name, org_type, registration_ref, evidence, officer):
        name = " ".join(str(name or "").split())
        key = " ".join(name.casefold().split())
        if not 3 <= len(name) <= 80:
            raise Refused("Enter the organisation's registered name (3 to 80 characters).", "name")
        ref = " ".join(str(registration_ref or "").split())
        ev = " ".join(str(evidence or "").split())
        if len(ref) < 3:
            raise Refused("Enter the registration reference you checked (for example a registration number).", "registration")
        if len(ev) < 10:
            raise Refused("Describe how the organisation was verified (at least 10 characters).", "evidence")
        oid = "ORG-" + secrets.token_hex(3).upper()
        try:
            with self.tx() as db:
                db.execute("INSERT INTO orgs(id,name,name_key,org_type,registration_ref,evidence,status,verified_by,verified_at,simulated) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (oid, name, key, org_type, ref[:60], ev[:300], "verified", officer, self.stamp(), 1 if self.simulated else 0))
                self.audit(officer, "org_verified", "supplier_registration", oid, "", {"name": name}, db)
        except sqlite3.IntegrityError:
            raise Refused("An organisation with this name is already in the register.", "exists", 409)
        return self.org(oid)

    def org(self, oid):
        return self.one("SELECT * FROM orgs WHERE id=?", (oid,))

    def orgs(self):
        rows = self.read("SELECT * FROM orgs ORDER BY verified_at DESC")
        for r in rows:
            r["accounts"] = self.one("SELECT COUNT(*) n FROM org_links WHERE org_id=?", (r["id"],))["n"]
            r["open_codes"] = self.one("SELECT COUNT(*) n FROM enrolments WHERE org_id=? AND used_at IS NULL AND revoked=0 AND expires>?", (r["id"], self.stamp()))["n"]
        return rows

    def revoke_org(self, oid, officer, reason):
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Give a reason of at least 5 characters.", "reason")
        with self.tx() as db:
            n = db.execute("UPDATE orgs SET status='revoked', revoked_by=?, revoked_at=?, revoke_reason=? WHERE id=? AND status='verified'",
                           (officer, self.stamp(), reason[:200], oid)).rowcount
            if n != 1:
                raise Refused("That organisation is not in the verified register.", "not_found", 404)
            db.execute("UPDATE enrolments SET revoked=1 WHERE org_id=? AND used_at IS NULL", (oid,))
            self.audit(officer, "org_revoked", "supplier_registration", oid, "", {"reason": reason[:200]}, db)

    def create_enrolment(self, oid, officer, note="", hours=ENROL_TTL_HOURS):
        org = self.org(oid)
        if not org or org["status"] != "verified":
            raise Refused("Choose a verified organisation.", "not_found", 404)
        token = "ENR-" + secrets.token_urlsafe(12).replace("_", "").replace("-", "")[:14].upper()
        eid = "EN-" + secrets.token_hex(4).upper()
        now = self.clock()
        with self.tx() as db:
            db.execute("INSERT INTO enrolments(id,org_id,token_hash,created_by,created,expires,note) VALUES(?,?,?,?,?,?,?)",
                       (eid, oid, sha("enrol:" + token), officer, iso(now), iso(now + timedelta(hours=hours)), str(note or "")[:80]))
            self.audit(officer, "enrolment_issued", "supplier_registration", oid, "", {"enrolment": eid}, db)
        return {"id": eid, "token": token, "org": org["name"], "expires": iso(now + timedelta(hours=hours))}   # the code is shown once; only its hash is kept

    def enrolment_state(self, token):
        """(state, org_row, enrolment_row) without spending the code: valid, none, invalid, expired, used, org_revoked."""
        if not isinstance(token, str) or not token.strip():
            return "none", None, None
        row = self.one("SELECT * FROM enrolments WHERE token_hash=?", (sha("enrol:" + token.strip().upper()),))
        if not row:
            return "invalid", None, None
        org = self.org(row["org_id"])
        if row["used_at"]:
            return "used", org, row
        if row["revoked"] or not org or org["status"] != "verified":
            return "org_revoked", org, row
        if row["expires"] <= self.stamp():
            return "expired", org, row
        return "valid", org, row

    def spend_enrolment(self, token, account_id):
        """Atomically use a code for one account and link the account to the organisation. False when the code was spent first by someone else."""
        row = self.one("SELECT * FROM enrolments WHERE token_hash=?", (sha("enrol:" + str(token).strip().upper()),))
        if not row:
            return False
        with self.tx() as db:
            n = db.execute("UPDATE enrolments SET used_at=?, used_by=? WHERE id=? AND used_at IS NULL AND revoked=0 AND expires>?",
                           (self.stamp(), account_id, row["id"], self.stamp())).rowcount
            if n != 1:
                return False
            db.execute("INSERT OR REPLACE INTO org_links(account_id, org_id, enrolment, linked_at) VALUES(?,?,?,?)", (account_id, row["org_id"], row["id"], self.stamp()))
            self.audit("rule-engine", "enrolment_spent", "supplier_registration", account_id, "", {"org": row["org_id"], "enrolment": row["id"]}, db)
        return True

    def org_of(self, account_id):
        row = self.one("SELECT o.* FROM org_links l JOIN orgs o ON o.id=l.org_id WHERE l.account_id=?", (account_id,))
        return row

    def link_account_to_org(self, account_id, oid, officer):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO org_links(account_id, org_id, enrolment, linked_at) VALUES(?,?,?,?)", (account_id, oid, None, self.stamp()))
            self.audit(officer, "org_linked", "supplier_registration", account_id, "", {"org": oid}, db)

    # ------------------------------------------------------------------ contact verification (one-time code to the account's own address)
    def contact_issue(self, account_id, channel, simulated):
        """A new code. Returns (code, row). At most CONTACT_SENDS_PER_HOUR codes per account per hour."""
        now = self.clock()
        with self.tx() as db:
            row = db.execute("SELECT * FROM contact WHERE account_id=?", (account_id,)).fetchone()
            sends = json.loads(row["sends"]) if row else []
            sends = [s for s in sends if s > iso(now - timedelta(hours=1))]
            if len(sends) >= CONTACT_SENDS_PER_HOUR:
                raise Refused("Too many codes were requested. Try again later.", "rate_limited", 429, 600)
            sends.append(iso(now))
            nonce = secrets.token_hex(8)
            db.execute("INSERT OR REPLACE INTO contact(account_id,channel,nonce,issued,expires,attempts,verified_at,sends,simulated) VALUES(?,?,?,?,?,?,?,?,?)",
                       (account_id, channel, nonce, iso(now), iso(now + timedelta(minutes=CONTACT_TTL_MIN)), 0, row["verified_at"] if row else None, _j(sends), 1 if simulated else 0))
        return self.derive("contact", account_id, nonce), self.one("SELECT * FROM contact WHERE account_id=?", (account_id,))

    def contact_state(self, account_id):
        return self.one("SELECT * FROM contact WHERE account_id=?", (account_id,))

    def contact_verify(self, account_id, code):
        """True when `code` is the current code. Wrong codes count; five wrong codes lock this code (a new one must be requested)."""
        with self.tx() as db:
            row = db.execute("SELECT * FROM contact WHERE account_id=?", (account_id,)).fetchone()
            if not row or row["verified_at"]:
                raise Refused("There is no code waiting to be confirmed.", "no_code", 409)
            if row["expires"] <= self.stamp():
                raise Refused("That code has expired. Request a new one.", "expired", 410)
            if row["attempts"] >= CONTACT_MAX_ATTEMPTS:
                raise Refused("Too many wrong codes. Request a new code.", "locked", 429)
            ok = hmac.compare_digest(self.derive("contact", account_id, row["nonce"]).encode(), str(code or "").strip().encode())
            if not ok:
                db.execute("UPDATE contact SET attempts=attempts+1 WHERE account_id=?", (account_id,))
                self.audit("anonymous", "contact_code_wrong", "volunteer_registration", account_id, "", {"attempt": row["attempts"] + 1}, db)
            else:
                db.execute("UPDATE contact SET verified_at=? WHERE account_id=?", (self.stamp(), account_id))
                self.audit("rule-engine", "contact_verified", "volunteer_registration", account_id, "", {"channel": row["channel"]}, db)
        if not ok:
            raise Refused("That code is not correct.", "wrong_code", 401)
        return True

    def contact_mark_verified(self, account_id, officer, channel="manual"):
        with self.tx() as db:
            db.execute("INSERT OR IGNORE INTO contact(account_id,channel,nonce,issued,expires,attempts,sends,simulated) VALUES(?,?,?,?,?,0,'[]',0)",
                       (account_id, channel, secrets.token_hex(4), self.stamp(), self.stamp()))
            db.execute("UPDATE contact SET verified_at=? WHERE account_id=?", (self.stamp(), account_id))
            self.audit(officer, "contact_verified_by_officer", "volunteer_registration", account_id, "", {}, db)

    # ------------------------------------------------------------------ stock provenance
    def stock_add(self, hub, qty, prev, until, by, provenance, request_id, status, evaluation=""):
        with self.tx() as db:
            return db.execute("INSERT INTO stock_history(hub,qty,prev,until,time,by,provenance,request_id,status,evaluation) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (hub, qty, prev, until, self.stamp(), by, provenance, request_id, status, evaluation)).lastrowid

    def stock_history(self, hub, limit=20, published_only=True):
        q = "SELECT * FROM stock_history WHERE hub=?" + (" AND status='published'" if published_only else "") + " ORDER BY n DESC LIMIT ?"
        return self.read(q, (hub, limit))

    def stock_hubs(self):
        return [r["hub"] for r in self.read("SELECT DISTINCT hub FROM stock_history")]

    def stock_verify(self, hub, qty, officer, note, reported=None):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO stock_verified(hub,qty,by,time,note,reported) VALUES(?,?,?,?,?,?)", (hub, qty, officer, self.stamp(), str(note or "")[:200], reported))
            self.audit(officer, "stock_physically_verified", "inventory_update", hub, "", {"qty": qty}, db)

    def stock_verified_row(self, hub):
        return self.one("SELECT * FROM stock_verified WHERE hub=?", (hub,))

    def stock_clear_verified(self, hub):
        with self.tx() as db:
            db.execute("DELETE FROM stock_verified WHERE hub=?", (hub,))

    # ------------------------------------------------------------------ held commands (a count an officer must confirm before it is published)
    def hold(self, evaluation, kind, command, account):
        hid = evaluation
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO held(id,evaluation,kind,command,account,created,status) VALUES(?,?,?,?,?,?,?)",
                       (hid, evaluation, kind, _j(command), account, self.stamp(), "held"))
        return hid

    def held(self, evaluation):
        r = self.one("SELECT * FROM held WHERE id=?", (evaluation,))
        if r:
            r["command"] = json.loads(r["command"])
        return r

    def held_take(self, evaluation, status):
        """Atomically move a held command out of 'held' (so it is published or dropped once)."""
        with self.tx() as db:
            return db.execute("UPDATE held SET status=? WHERE id=? AND status='held'", (status, evaluation)).rowcount == 1

    # ------------------------------------------------------------------ dispatch log
    def dispatch_add(self, did, kind, pickup, hub, site, qty, status, detail):
        with self.tx() as db:
            try:
                db.execute("INSERT INTO dispatch_log(id,created,kind,pickup,hub,site,qty,status,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                           (did, self.stamp(), kind, pickup, hub, site, qty, status, _j(detail)))
                return True
            except sqlite3.IntegrityError:
                return False

    def dispatch_log(self, limit=50):
        rows = self.read("SELECT * FROM dispatch_log ORDER BY created DESC, id DESC LIMIT ?", (limit,))
        for r in rows:
            r["detail"] = json.loads(r["detail"] or "{}")
        return rows

    def dispatch_update(self, did, status, detail=None, pickup=None):
        with self.tx() as db:
            db.execute("UPDATE dispatch_log SET status=?, detail=COALESCE(?, detail), pickup=COALESCE(?, pickup) WHERE id=?",
                       (status, _j(detail) if detail is not None else None, pickup, did))

    # ------------------------------------------------------------------ one-time codes for delivery confirmation
    def otp_current(self, unit, stage):
        return self.one("SELECT * FROM otp WHERE unit=? AND stage=? ORDER BY seq DESC LIMIT 1", (unit, stage))

    def otp_ensure(self, unit, stage, ttl_hours=None):
        """The active code for a unit and stage (created on first use). A used or expired code is replaced only by `otp_rotate`."""
        with self.tx() as db:
            row = db.execute("SELECT * FROM otp WHERE unit=? AND stage=? ORDER BY seq DESC LIMIT 1", (unit, stage)).fetchone()
            if row is None:
                now = self.clock()
                ttl = ttl_hours or OTP_TTL_HOURS[stage]
                db.execute("INSERT INTO otp(id,unit,stage,seq,nonce,issued,expires) VALUES(?,?,?,?,?,?,?)",
                           (f"OT-{secrets.token_hex(5).upper()}", unit, stage, 1, secrets.token_hex(8), iso(now), iso(now + timedelta(hours=ttl))))
                row = db.execute("SELECT * FROM otp WHERE unit=? AND stage=? ORDER BY seq DESC LIMIT 1", (unit, stage)).fetchone()
        return dict(row)

    def otp_rotate(self, unit, stage, ttl_hours=None, reason=""):
        """Issue the next code (after a partial receipt, or when an officer reissues a locked code). The earlier code can never be used again."""
        with self.tx() as db:
            row = db.execute("SELECT seq FROM otp WHERE unit=? AND stage=? ORDER BY seq DESC LIMIT 1", (unit, stage)).fetchone()
            seq = (row["seq"] if row else 0) + 1
            now = self.clock()
            ttl = ttl_hours or OTP_TTL_HOURS[stage]
            db.execute("UPDATE otp SET locked=1 WHERE unit=? AND stage=? AND used_at IS NULL", (unit, stage))
            db.execute("INSERT INTO otp(id,unit,stage,seq,nonce,issued,expires) VALUES(?,?,?,?,?,?,?)",
                       (f"OT-{secrets.token_hex(5).upper()}", unit, stage, seq, secrets.token_hex(8), iso(now), iso(now + timedelta(hours=ttl))))
            self.audit("rule-engine", "otp_rotated", "delivery_confirmation", unit, "", {"stage": stage, "seq": seq, "reason": reason}, db)
        return self.otp_current(unit, stage)

    def otp_code(self, row):
        return self.derive("otp", row["unit"], row["stage"], row["seq"], row["nonce"])

    def otp_check(self, unit, stage, code):
        """Peek: ('ok'|'none'|'expired'|'locked'|'used'|'wrong', row). A wrong code counts as an attempt; the fifth locks the code."""
        with self.tx() as db:
            row = db.execute("SELECT * FROM otp WHERE unit=? AND stage=? ORDER BY seq DESC LIMIT 1", (unit, stage)).fetchone()
            if row is None:
                return "none", None
            row = dict(row)
            if row["used_at"]:
                return "used", row
            if row["locked"] or row["attempts"] >= OTP_MAX_ATTEMPTS:
                return "locked", row
            if row["expires"] <= self.stamp():
                return "expired", row
            if hmac.compare_digest(self.otp_code(row).encode(), str(code or "").strip().encode()):
                return "ok", row
            attempts = row["attempts"] + 1
            db.execute("UPDATE otp SET attempts=?, locked=? WHERE id=?", (attempts, 1 if attempts >= OTP_MAX_ATTEMPTS else 0, row["id"]))
            self.audit("anonymous", "otp_wrong" if attempts < OTP_MAX_ATTEMPTS else "otp_locked", "delivery_confirmation", unit, "", {"stage": stage, "attempt": attempts}, db)
            row["attempts"] = attempts
            return ("locked" if attempts >= OTP_MAX_ATTEMPTS else "wrong"), row

    def otp_claim(self, oid, actor):
        """Take the code for ONE request. Only one of two simultaneous requests gets True."""
        now = self.clock()
        stale = iso(now - timedelta(seconds=CLAIM_SECONDS))
        with self.tx() as db:
            n = db.execute("UPDATE otp SET claimed_at=?, claimed_by=? WHERE id=? AND used_at IS NULL AND locked=0 AND (claimed_at IS NULL OR claimed_at<?)",
                           (iso(now), actor, oid, stale)).rowcount
        return n == 1

    def otp_release(self, oid):
        with self.tx() as db:
            db.execute("UPDATE otp SET claimed_at=NULL, claimed_by=NULL WHERE id=? AND used_at IS NULL", (oid,))

    def otp_spend(self, oid, actor, qty, outcome):
        with self.tx() as db:
            n = db.execute("UPDATE otp SET used_at=?, used_by=?, qty=?, outcome=? WHERE id=? AND used_at IS NULL", (self.stamp(), actor, qty, _j(outcome), oid)).rowcount
        return n == 1

    def otp_replay(self, unit, stage, code, actor, qty):
        """Has this very code already been spent? ('replay', outcome) when the same actor repeats the same request (an idempotent retry:
        same answer, nothing changes), ('used', None) when the code was spent by anyone else or for anything else, (None, None) when it
        was never spent. Keyed on the code itself, so a later code for the rest of a partial delivery is never mistaken for a retry."""
        text = str(code or "").strip()
        for row in self.read("SELECT * FROM otp WHERE unit=? AND stage=? AND used_at IS NOT NULL ORDER BY seq", (unit, stage)):
            if hmac.compare_digest(self.otp_code(row).encode(), text.encode()):
                if row["used_by"] == actor and row["qty"] == qty:
                    return "replay", json.loads(row["outcome"] or "{}")
                return "used", None
        return None, None

    # ------------------------------------------------------------------ two-party stage records and disputes
    def stage_set(self, unit, stage, party, qty, by, result="confirmed"):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO stage(unit,stage,party,qty,by,time,result) VALUES(?,?,?,?,?,?,?)", (unit, stage, party, qty, by, self.stamp(), result))

    def stage_get(self, unit, stage, party):
        return self.one("SELECT * FROM stage WHERE unit=? AND stage=? AND party=?", (unit, stage, party))

    def stage_all(self, unit):
        return self.read("SELECT * FROM stage WHERE unit=? ORDER BY time", (unit,))

    def stage_clear(self, unit, stage):
        with self.tx() as db:
            db.execute("DELETE FROM stage WHERE unit=? AND stage=?", (unit, stage))

    def dispute_open(self, unit, stage, raised_by, party, reason):
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Say what is wrong (at least 5 characters).", "reason")
        did = "DS-" + secrets.token_hex(4).upper()
        with self.tx() as db:
            if db.execute("SELECT 1 FROM disputes WHERE unit=? AND status='open'", (unit,)).fetchone():
                raise Refused("A dispute is already open for this delivery.", "exists", 409)
            db.execute("INSERT INTO disputes(id,unit,stage,raised_by,party,reason,created) VALUES(?,?,?,?,?,?,?)", (did, unit, stage, raised_by, party, reason[:300], self.stamp()))
            self.audit(raised_by, "dispute_opened", "delivery_confirmation", unit, "", {"stage": stage, "party": party}, db)
        return did

    def disputes(self, status="open"):
        return self.read("SELECT * FROM disputes WHERE status=? ORDER BY created DESC", (status,))

    def dispute_for(self, unit):
        return self.one("SELECT * FROM disputes WHERE unit=? AND status='open'", (unit,))

    def dispute_resolve(self, did, officer, resolution):
        resolution = " ".join(str(resolution or "").split())
        if len(resolution) < 5:
            raise Refused("Record how the dispute was resolved (at least 5 characters).", "reason")
        with self.tx() as db:
            n = db.execute("UPDATE disputes SET status='resolved', resolved_by=?, resolved_at=?, resolution=? WHERE id=? AND status='open'",
                           (officer, self.stamp(), resolution[:300], did)).rowcount
            if n != 1:
                raise Refused("That dispute is not open.", "not_found", 404)
            self.audit(officer, "dispute_resolved", "delivery_confirmation", did, "", {"resolution": resolution[:300]}, db)

    # ------------------------------------------------------------------ citizen-report tracking and advisory text
    def report_track_set(self, ref, token, urgency, matched=None, escalated=False):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO report_tracking(ref,tok_hash,created,escalated,urgency,matched) VALUES(?,?,?,?,?,?)",
                       (ref, sha("trk:" + token), self.stamp(), 1 if escalated else 0, urgency, _j(matched or {})))

    def report_track_get(self, ref, token):
        row = self.one("SELECT * FROM report_tracking WHERE ref=?", (ref,))
        if not row or not isinstance(token, str) or not hmac.compare_digest(sha("trk:" + token).encode(), row["tok_hash"].encode()):
            return None
        return row

    def report_track_status(self, ref):
        return self.one("SELECT ref, escalated, urgency FROM report_tracking WHERE ref=?", (ref,))

    def advice_set(self, record_id, provider, labels, summary):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO ai_advice(record_id,provider,labels,summary,created) VALUES(?,?,?,?,?)", (record_id, provider, _j(labels), summary[:400], self.stamp()))

    def advice_get(self, record_id):
        r = self.one("SELECT * FROM ai_advice WHERE record_id=?", (record_id,))
        if r:
            r["labels"] = json.loads(r["labels"] or "[]")
        return r

    # ------------------------------------------------------------------ reset (Demo Mode only: the demo builder calls this on its own store)
    def wipe(self):
        if not self.simulated:   # the audit trail of a Live installation is never erased
            raise Refused("Only the demonstration store can be reset.", "live_store", 403)
        with self.tx() as db:
            db.execute("DROP TRIGGER IF EXISTS audit_no_delete")
            for t in ("evaluations", "audit", "tasks", "orgs", "enrolments", "org_links", "contact", "stock_history", "stock_verified", "held",
                      "dispatch_log", "otp", "stage", "disputes", "report_tracking", "ai_advice"):
                db.execute(f"DELETE FROM {t}")
            db.execute("DELETE FROM meta WHERE key<>'secret'")
            db.execute("CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit entries are append-only'); END")
