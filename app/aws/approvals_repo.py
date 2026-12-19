"""The approval engine's records in DynamoDB: `DynamoApprovalStore`, with the same method names, arguments and return shapes as
`approvals.ApprovalStore` for the part of it that is ported (see PORTED and docs/aws-architecture.md for what is not).

It is a re-expression of the storage only. The decisions are still made by `verification_rules` and `automation`, which are unchanged and
which do not know which store they are talking to; nothing here decides whether anything is approved.

How SQLite's guarantees are re-created, one by one (none is "the same thing"; each is a different mechanism with its own limits):

  SQLite (BEGIN IMMEDIATE, one writer)           DynamoDB (this module)
  ------------------------------------           ------------------------------------------------------------------------------------
  evaluation + audit row in one transaction       one TransactWriteItems: new evaluation, current-pointer, superseded evaluation, audit entry
  UNIQUE(name_key) on organisations               a lock item ORGNAME#<key> written with attribute_not_exists in the same transaction
  UPDATE ... WHERE used_at IS NULL (spend once)   a conditional update inside a transaction; the loser's transaction is cancelled
  OTP attempt counting                            optimistic: the attempt counter is incremented under a condition on its previous value
  audit triggers (reject UPDATE and DELETE)       NOT AVAILABLE. Append-only by convention, IAM and a hash chain: see aws/audit.py
  BEGIN IMMEDIATE serialising everything          NOT AVAILABLE. Each operation is its own conditional transaction; there is no global lock

Every multi-record change goes through `common.run_tx`, which re-reads and retries when a condition fails because someone else won the race.
"""

import hashlib
import hmac
import json
import secrets
from datetime import timedelta

from approvals import (CLAIM_SECONDS, CONTACT_MAX_ATTEMPTS, CONTACT_SENDS_PER_HOUR, CONTACT_TTL_MIN, ENROL_TTL_HOURS, OTP_MAX_ATTEMPTS, OTP_TTL_HOURS,
                       Refused, iso, now_ist, sha)
from aws import common
from aws.audit import AuditLog
from aws.tables import ConditionFailed, Delete, Put, Update, absent

PORTED = (
    "meta_get meta_set secret derive stamp audit audit_rows record evaluation current evaluations history_of set_review counts run_counts "
    "open_task close_tasks tasks add_org org orgs revoke_org create_enrolment enrolment_state spend_enrolment org_of link_account_to_org "
    "contact_issue contact_state contact_verify contact_mark_verified stock_add stock_history stock_verify stock_verified_row "
    "stock_clear_verified hold held held_take dispatch_add dispatch_log dispatch_update otp_current otp_ensure otp_rotate otp_code otp_check "
    "otp_claim otp_release otp_spend otp_replay stage_set stage_get stage_all stage_clear dispute_open disputes dispute_for dispute_resolve "
    "report_track_set report_track_get report_track_status advice_set advice_get"
).split()
# Deliberately not ported: stock_hubs (needs an index of every hub), wipe (a DynamoDB store is never wiped by the application),
# and the SQLite plumbing (tx, read, one, _raw). Methods that SQLite answers with a table scan raise NotImplementedError rather than scan.


def _j(value):
    return json.dumps(value, default=str, sort_keys=True)


def _clean(item, drop=("pk", "sk", "gsi1pk", "gsi1sk", "gsi2pk", "gsi2sk")):
    return {k: v for k, v in item.items() if k not in drop}


def _row(item, fields):
    """An item as the SQLite row it replaces: every column present, missing ones None."""
    return {f: item.get(f) for f in fields}


EV_FIELDS = ("id", "seq", "kind", "record_id", "subject", "created", "validation", "eligibility", "risks", "rules", "rule_outcome", "decision", "urgent",
             "explanation", "next_action", "state", "actor", "current", "extra", "review", "audit", "simulated")
OTP_FIELDS = ("id", "unit", "stage", "seq", "nonce", "issued", "expires", "attempts", "locked", "claimed_at", "claimed_by", "used_at", "used_by", "qty", "outcome")
ORG_FIELDS = ("id", "name", "name_key", "org_type", "registration_ref", "evidence", "status", "verified_by", "verified_at", "revoked_by", "revoked_at",
              "revoke_reason", "simulated")
ENR_FIELDS = ("id", "org_id", "token_hash", "created_by", "created", "expires", "used_at", "used_by", "note", "revoked")
TASK_FIELDS = ("id", "kind", "record_id", "evaluation", "created", "status", "priority", "title", "detail", "next_action", "route", "resolved_by", "resolved_at", "resolution")
STAGE_FIELDS = ("unit", "stage", "party", "qty", "by", "time", "result")
DISPUTE_FIELDS = ("id", "unit", "stage", "raised_by", "party", "reason", "created", "status", "resolved_by", "resolved_at", "resolution")


class DynamoApprovalStore:
    name = "DynamoDB (approvals)"

    def __init__(self, table, clock=now_ist, simulated=False, secret=None, sleep=None):
        self.table, self.clock, self.simulated = table, clock, simulated
        self._secret = secret.encode() if isinstance(secret, str) else secret
        self.log = AuditLog(table, "approvals", clock=self.stamp)
        self._sleep = sleep

    def _tx(self, build):
        return common.run_tx(self.table, build, **({"sleep": self._sleep} if self._sleep else {}))

    # ------------------------------------------------------------------ small things
    def stamp(self):
        return iso(self.clock())

    def meta_get(self, key, default=None):
        item = self.table.get(f"META#{key}", "V")
        return json.loads(item["value"]) if item and item.get("value") is not None else default

    def meta_set(self, key, value):
        self.table.put({"pk": f"META#{key}", "sk": "V", "value": _j(value)})

    def secret(self):
        """The server secret that codes are derived from. In AWS it should be supplied from Secrets Manager (the `secret` argument), so that
        reading this table does not reveal how to compute a code. Without one, a random secret is created once and kept in the table."""
        if self._secret is None:
            item = self.table.get("META#secret", "V")
            if item is None:
                try:
                    self.table.put({"pk": "META#secret", "sk": "V", "value": secrets.token_hex(32)}, absent())
                except ConditionFailed:
                    pass
                item = self.table.get("META#secret", "V")
            self._secret = item["value"].encode()
        return self._secret

    def derive(self, *parts, digits=6):
        mac = hmac.new(self.secret(), "|".join(str(p) for p in parts).encode(), hashlib.sha256).digest()
        return str(int.from_bytes(mac[:8], "big") % (10 ** digits)).zfill(digits)

    # ------------------------------------------------------------------ audit
    def audit(self, actor, action, kind="", record_id="", evaluation="", detail=None, db=None):
        return self.log.append(actor, action, kind, record_id, evaluation, detail)["n"]

    def audit_rows(self, limit=100, kind=None, record_id=None):
        return self.log.rows(limit, kind, record_id)

    def _audit_ops(self, actor, action, kind="", record_id="", evaluation="", detail=None):
        return self.log.ops(actor, action, kind, record_id, evaluation, detail)

    # ------------------------------------------------------------------ evaluations
    def _ev(self, item):
        if item is None:
            return None
        r = _row(item, EV_FIELDS)
        for k in ("risks", "rules", "explanation", "extra", "review"):
            r[k] = json.loads(r[k]) if r.get(k) else ({} if k in ("extra", "review") else [])
        r["urgent"], r["current"], r["simulated"] = bool(r["urgent"]), bool(r["current"]), bool(r["simulated"])
        return r

    def record(self, verdict, actor="rule-engine", extra=None):
        """Store one evaluation and its audit entry and make it the current one for its record, in ONE transaction. Returns the stored evaluation."""
        kind, rid = verdict["kind"], verdict["record_id"]

        def build():
            counter = self.table.get("COUNTER#evaluation", "N") or {"n": 0}
            seq = counter["n"] + 1
            eid = f"EV-{seq:06d}"
            pointer = self.table.get(f"EVCUR#{kind}#{rid}", "P")
            audit_ops, entry = self._audit_ops(actor, "evaluated", kind, rid, eid, {"decision": verdict["decision"], "rule_outcome": verdict["rule_outcome"]})
            item = {"pk": f"EVAL#{eid}", "sk": "V", "id": eid, "seq": seq, "kind": kind, "record_id": rid, "subject": verdict.get("subject", ""),
                    "created": verdict["time"], "validation": verdict["validation"], "eligibility": verdict["eligibility"], "risks": _j(verdict["risks"]),
                    "rules": _j(verdict["rules"]), "rule_outcome": verdict["rule_outcome"], "decision": verdict["decision"],
                    "urgent": 1 if verdict.get("urgent") else 0, "explanation": _j(verdict["explanation"]), "next_action": verdict["next_action"],
                    "state": "active", "actor": actor, "current": 1, "extra": _j({**(extra or {}), **(verdict.get("extra") or {})}), "audit": entry["n"],
                    "simulated": 1 if self.simulated else 0, "gsi1pk": f"EVREC#{kind}#{rid}", "gsi1sk": f"{seq:012d}", "gsi2pk": "EVCUR", "gsi2sk": f"{seq:012d}"}
            ops = [Update("COUNTER#evaluation", "N", {"set": {"n": seq}}, ("absent",) if not counter["n"] else ("eq", "n", counter["n"])),
                   Put(item, absent()),
                   Put({"pk": f"EVCUR#{kind}#{rid}", "sk": "P", "eid": eid}, ("absent",) if not pointer else ("eq", "eid", pointer["eid"]))]
            if pointer:
                ops.append(Update(f"EVAL#{pointer['eid']}", "V", {"set": {"current": 0}, "remove": ["gsi2pk", "gsi2sk"]}, ("exists",)))
            return ops + audit_ops, eid

        return self.evaluation(self._tx(build))

    def evaluation(self, eid):
        return self._ev(self.table.get(f"EVAL#{eid}", "V"))

    def current(self, kind, record_id):
        pointer = self.table.get(f"EVCUR#{kind}#{record_id}", "P")
        return self.evaluation(pointer["eid"]) if pointer else None

    def evaluations(self, decision=None, kind=None, state=None, current=True, urgent=None, limit=200, offset=0, q=None):
        if not current:
            raise NotImplementedError("Listing superseded evaluations needs a scan; use history_of(kind, record_id).")
        rows = [self._ev(i) for i in self.table.query("EVCUR", index="gsi2", forward=False)]     # a sparse index holding only current evaluations
        out = []
        for r in rows:
            if (decision and r["decision"] != decision) or (kind and r["kind"] != kind) or (state and r["state"] != state):
                continue
            if urgent is not None and r["urgent"] != bool(urgent):
                continue
            if q and q.casefold() not in (r["record_id"] or "").casefold() and q.casefold() not in (r["subject"] or "").casefold():
                continue
            out.append(r)
        return out[offset:offset + limit]

    def history_of(self, kind, record_id):
        return [self._ev(i) for i in self.table.query(f"EVREC#{kind}#{record_id}", index="gsi1")]

    def set_review(self, eid, state, officer, action, reason):
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Give a reason of at least 5 characters. It is recorded with the decision.", "reason")

        def build():
            ev = self.table.get(f"EVAL#{eid}", "V")
            if not ev:
                raise Refused("Evaluation not found.", "not_found", 404)
            review = {"by": officer, "action": action, "reason": reason[:300], "at": self.stamp(), "previous_state": ev["state"]}
            audit_ops, _ = self._audit_ops(officer, f"officer_{action}", ev["kind"], ev["record_id"], eid, {"reason": reason[:300], "state": state})
            return [Update(f"EVAL#{eid}", "V", {"set": {"state": state, "review": _j(review)}}, ("eq", "state", ev["state"]))] + audit_ops, True

        self._tx(build)
        return self.evaluation(eid)

    def counts(self, since=None):
        rows = [r for r in (self._ev(i) for i in self.table.query("EVCUR", index="gsi2")) if not since or r["created"] >= since]
        by, by_kind = {}, {}
        for r in rows:
            by[r["decision"]] = by.get(r["decision"], 0) + 1
            by_kind.setdefault(r["kind"], {})
            by_kind[r["kind"]][r["decision"]] = by_kind[r["kind"]].get(r["decision"], 0) + 1
        return {"total": len(rows), "by_decision": by, "overridden": sum(r["state"] in ("overridden", "revoked") for r in rows),
                "urgent_open": sum(r["urgent"] and r["state"] == "active" and r["decision"] not in ("auto_approved", "rejected") for r in rows), "by_kind": by_kind}

    def run_counts(self):
        n = self.log.count_of
        return {"evaluations": n("evaluated"), "errors": n("automation_error") + n("dispatch_error"), "dispatch_runs": n("dispatch_run")}

    # ------------------------------------------------------------------ tasks
    def open_task(self, kind, record_id, evaluation, title, detail, next_action, priority="normal", route=""):
        """One open task per (kind, record): a re-evaluation replaces the earlier task instead of piling up."""
        tid = "TK-" + secrets.token_hex(4).upper()

        def build():
            ops = [Update(old["pk"], old["sk"], {"set": {"status": "superseded", "resolved_at": self.stamp(), "resolution": "re-evaluated"},
                                                  "remove": ["gsi1pk", "gsi1sk", "gsi2pk", "gsi2sk"]}, ("eq", "status", "open"))
                   for old in self.table.query(f"TASKS#open#{kind}#{record_id}", index="gsi1")]
            ops.append(Put({"pk": f"TASK#{tid}", "sk": "T", "id": tid, "kind": kind, "record_id": record_id, "evaluation": evaluation, "created": self.stamp(),
                            "status": "open", "priority": priority, "title": title[:140], "detail": detail[:400], "next_action": next_action[:300], "route": route,
                            "gsi1pk": f"TASKS#open#{kind}#{record_id}", "gsi1sk": tid, "gsi2pk": "TASKOPEN", "gsi2sk": f"{self.stamp()}#{tid}"}, absent()))
            return ops, tid

        return self._tx(build)

    def close_tasks(self, kind, record_id, by, resolution):
        def build():
            return [Update(t["pk"], t["sk"], {"set": {"status": "done", "resolved_by": by, "resolved_at": self.stamp(), "resolution": resolution[:200]},
                                              "remove": ["gsi1pk", "gsi1sk", "gsi2pk", "gsi2sk"]}, ("eq", "status", "open"))
                    for t in self.table.query(f"TASKS#open#{kind}#{record_id}", index="gsi1")], True

        self._tx(build)

    def tasks(self, status="open", limit=200):
        if status != "open":
            raise NotImplementedError("Only open tasks are indexed; closed tasks are read through the audit trail.")
        rows = [_row(i, TASK_FIELDS) for i in self.table.query("TASKOPEN", index="gsi2", forward=False)]
        rows.sort(key=lambda r: r["created"], reverse=True)
        rows.sort(key=lambda r: 0 if r["priority"] == "urgent" else 1)
        return rows[:limit]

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
        lock = f"ORGNAME#{sha(key)}"

        def build():
            if self.table.get(lock, "L"):
                raise Refused("An organisation with this name is already in the register.", "exists", 409)
            audit_ops, _ = self._audit_ops(officer, "org_verified", "supplier_registration", oid, "", {"name": name})
            org = {"pk": f"ORG#{oid}", "sk": "O", "id": oid, "name": name, "name_key": key, "org_type": org_type, "registration_ref": ref[:60], "evidence": ev[:300],
                   "status": "verified", "verified_by": officer, "verified_at": self.stamp(), "simulated": 1 if self.simulated else 0, "gsi1pk": "ORGS", "gsi1sk": f"{self.stamp()}#{oid}"}
            return [Put(org, absent()), Put({"pk": lock, "sk": "L", "org": oid}, absent())] + audit_ops, True

        self._tx(build)
        return self.org(oid)

    def org(self, oid):
        item = self.table.get(f"ORG#{oid}", "O")
        return _row(item, ORG_FIELDS) if item else None

    def orgs(self):
        rows = [_row(i, ORG_FIELDS) for i in self.table.query("ORGS", index="gsi1", forward=False)]
        now = self.stamp()
        for r in rows:
            r["accounts"] = len(self.table.query(f"ORGACC#{r['id']}", index="gsi1"))
            r["open_codes"] = sum(1 for e in self.table.query(f"ORGENR#{r['id']}", index="gsi1") if not e.get("used_at") and not e.get("revoked") and e["expires"] > now)
        return rows

    def revoke_org(self, oid, officer, reason):
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Give a reason of at least 5 characters.", "reason")

        def build():
            org = self.table.get(f"ORG#{oid}", "O")
            if not org or org["status"] != "verified":
                raise Refused("That organisation is not in the verified register.", "not_found", 404)
            ops = [Update(f"ORG#{oid}", "O", {"set": {"status": "revoked", "revoked_by": officer, "revoked_at": self.stamp(), "revoke_reason": reason[:200]}}, ("eq", "status", "verified"))]
            for e in self.table.query(f"ORGENR#{oid}", index="gsi1"):
                if not e.get("used_at"):
                    ops.append(Update(e["pk"], e["sk"], {"set": {"revoked": 1}}, ("attr_absent", "used_at")))
            audit_ops, _ = self._audit_ops(officer, "org_revoked", "supplier_registration", oid, "", {"reason": reason[:200]})
            return ops + audit_ops, True

        self._tx(build)

    def create_enrolment(self, oid, officer, note="", hours=ENROL_TTL_HOURS):
        org = self.org(oid)
        if not org or org["status"] != "verified":
            raise Refused("Choose a verified organisation.", "not_found", 404)
        token = "ENR-" + secrets.token_urlsafe(12).replace("_", "").replace("-", "")[:14].upper()
        eid = "EN-" + secrets.token_hex(4).upper()
        now = self.clock()
        digest = sha("enrol:" + token)

        def build():
            audit_ops, _ = self._audit_ops(officer, "enrolment_issued", "supplier_registration", oid, "", {"enrolment": eid})
            item = {"pk": f"ENROL#{digest}", "sk": "E", "id": eid, "org_id": oid, "token_hash": digest, "created_by": officer, "created": iso(now),
                    "expires": iso(now + timedelta(hours=hours)), "note": str(note or "")[:80], "revoked": 0, "gsi1pk": f"ORGENR#{oid}", "gsi1sk": eid}
            return [Put(item, absent())] + audit_ops, True

        self._tx(build)
        return {"id": eid, "token": token, "org": org["name"], "expires": iso(now + timedelta(hours=hours))}     # shown once; only its hash is kept

    def _enrolment_row(self, token):
        item = self.table.get(f"ENROL#{sha('enrol:' + str(token).strip().upper())}", "E")
        return _row(item, ENR_FIELDS) if item else None

    def enrolment_state(self, token):
        if not isinstance(token, str) or not token.strip():
            return "none", None, None
        row = self._enrolment_row(token)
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
        """Use a code for one account and link the account to the organisation, in one transaction. Of any number of simultaneous callers, one gets True."""
        def build():
            row = self._enrolment_row(token)
            if not row or row["used_at"] or row["revoked"] or row["expires"] <= self.stamp():
                return [], False
            now = self.stamp()
            audit_ops, _ = self._audit_ops("rule-engine", "enrolment_spent", "supplier_registration", account_id, "", {"org": row["org_id"], "enrolment": row["id"]})
            ops = [Update(f"ENROL#{row['token_hash']}", "E", {"set": {"used_at": now, "used_by": account_id}},
                          ("and", ("attr_absent", "used_at"), ("eq", "revoked", 0), ("gt", "expires", now))),
                   Put({"pk": f"ORGLINK#{account_id}", "sk": "L", "account_id": account_id, "org_id": row["org_id"], "enrolment": row["id"], "linked_at": now,
                        "gsi1pk": f"ORGACC#{row['org_id']}", "gsi1sk": account_id})]
            return ops + audit_ops, True

        return self._tx(build)

    def org_of(self, account_id):
        link = self.table.get(f"ORGLINK#{account_id}", "L")
        return self.org(link["org_id"]) if link else None

    def link_account_to_org(self, account_id, oid, officer):
        def build():
            audit_ops, _ = self._audit_ops(officer, "org_linked", "supplier_registration", account_id, "", {"org": oid})
            return [Put({"pk": f"ORGLINK#{account_id}", "sk": "L", "account_id": account_id, "org_id": oid, "linked_at": self.stamp(),
                         "gsi1pk": f"ORGACC#{oid}", "gsi1sk": account_id})] + audit_ops, True

        self._tx(build)

    # ------------------------------------------------------------------ contact verification
    def contact_state(self, account_id):
        item = self.table.get(f"CONTACT#{account_id}", "C")
        return _row(item, ("account_id", "channel", "nonce", "issued", "expires", "attempts", "verified_at", "sends", "simulated")) if item else None

    def contact_issue(self, account_id, channel, simulated):
        """A new code. Returns (code, row). At most CONTACT_SENDS_PER_HOUR codes per account per hour."""
        now = self.clock()

        def build():
            row = self.table.get(f"CONTACT#{account_id}", "C")
            sends = [s for s in (json.loads(row["sends"]) if row else []) if s > iso(now - timedelta(hours=1))]
            if len(sends) >= CONTACT_SENDS_PER_HOUR:
                raise Refused("Too many codes were requested. Try again later.", "rate_limited", 429, 600)
            sends.append(iso(now))
            nonce = secrets.token_hex(8)
            item = {"pk": f"CONTACT#{account_id}", "sk": "C", "account_id": account_id, "channel": channel, "nonce": nonce, "issued": iso(now),
                    "expires": iso(now + timedelta(minutes=CONTACT_TTL_MIN)), "attempts": 0, "sends": _j(sends), "simulated": 1 if simulated else 0}
            if row and row.get("verified_at"):
                item["verified_at"] = row["verified_at"]
            return [Put(item, ("absent",) if not row else ("eq", "nonce", row["nonce"]))], nonce

        nonce = self._tx(build)
        return self.derive("contact", account_id, nonce), self.contact_state(account_id)

    def contact_verify(self, account_id, code):
        """True when `code` is the current code. Wrong codes count; five wrong codes lock this code (a new one must be requested)."""
        outcome = {}

        def build():
            row = self.table.get(f"CONTACT#{account_id}", "C")
            if not row or row.get("verified_at"):
                raise Refused("There is no code waiting to be confirmed.", "no_code", 409)
            if row["expires"] <= self.stamp():
                raise Refused("That code has expired. Request a new one.", "expired", 410)
            if row["attempts"] >= CONTACT_MAX_ATTEMPTS:
                raise Refused("Too many wrong codes. Request a new code.", "locked", 429)
            ok = hmac.compare_digest(self.derive("contact", account_id, row["nonce"]).encode(), str(code or "").strip().encode())
            outcome["ok"] = ok
            if ok:
                audit_ops, _ = self._audit_ops("rule-engine", "contact_verified", "volunteer_registration", account_id, "", {"channel": row["channel"]})
                return [Update(row["pk"], "C", {"set": {"verified_at": self.stamp()}}, ("and", ("eq", "attempts", row["attempts"]), ("attr_absent", "verified_at")))] + audit_ops, True
            audit_ops, _ = self._audit_ops("anonymous", "contact_code_wrong", "volunteer_registration", account_id, "", {"attempt": row["attempts"] + 1})
            return [Update(row["pk"], "C", {"add": {"attempts": 1}}, ("eq", "attempts", row["attempts"]))] + audit_ops, False

        self._tx(build)
        if not outcome["ok"]:
            raise Refused("That code is not correct.", "wrong_code", 401)
        return True

    def contact_mark_verified(self, account_id, officer, channel="manual"):
        def build():
            audit_ops, _ = self._audit_ops(officer, "contact_verified_by_officer", "volunteer_registration", account_id, "", {})
            return [Update(f"CONTACT#{account_id}", "C", {"if_absent": {"account_id": account_id, "channel": channel, "nonce": secrets.token_hex(4), "issued": self.stamp(),
                                                                       "expires": self.stamp(), "attempts": 0, "sends": "[]", "simulated": 0},
                                                         "set": {"verified_at": self.stamp()}})] + audit_ops, True

        self._tx(build)

    # ------------------------------------------------------------------ stock provenance
    def stock_add(self, hub, qty, prev, until, by, provenance, request_id, status, evaluation=""):
        def build():
            counter = self.table.get(f"STOCK#{hub}", "N") or {"n": 0}
            n = counter["n"] + 1
            item = {"pk": f"STOCKH#{hub}", "sk": f"{n:012d}", "n": n, "hub": hub, "qty": qty, "prev": prev, "until": until, "time": self.stamp(), "by": by,
                    "provenance": provenance, "request_id": request_id, "status": status, "evaluation": evaluation}
            return [Update(f"STOCK#{hub}", "N", {"set": {"n": n}}, ("absent",) if not counter["n"] else ("eq", "n", counter["n"])), Put(item, absent())], n

        return self._tx(build)

    def stock_history(self, hub, limit=20, published_only=True):
        rows = [_clean(r) for r in self.table.query(f"STOCKH#{hub}", forward=False) if not published_only or r["status"] == "published"]
        return rows[:limit]

    def stock_verify(self, hub, qty, officer, note, reported=None):
        def build():
            audit_ops, _ = self._audit_ops(officer, "stock_physically_verified", "inventory_update", hub, "", {"qty": qty})
            return [Put({"pk": f"STOCKV#{hub}", "sk": "V", "hub": hub, "qty": qty, "by": officer, "time": self.stamp(), "note": str(note or "")[:200], "reported": reported})] + audit_ops, True

        self._tx(build)

    def stock_verified_row(self, hub):
        item = self.table.get(f"STOCKV#{hub}", "V")
        return _row(item, ("hub", "qty", "by", "time", "note", "reported")) if item else None

    def stock_clear_verified(self, hub):
        self.table.delete(f"STOCKV#{hub}", "V")

    # ------------------------------------------------------------------ held commands
    def hold(self, evaluation, kind, command, account):
        self.table.put({"pk": f"HELD#{evaluation}", "sk": "H", "id": evaluation, "evaluation": evaluation, "kind": kind, "command": _j(command), "account": account,
                        "created": self.stamp(), "status": "held"})
        return evaluation

    def held(self, evaluation):
        item = self.table.get(f"HELD#{evaluation}", "H")
        if not item:
            return None
        r = _row(item, ("id", "evaluation", "kind", "command", "account", "created", "status"))
        r["command"] = json.loads(r["command"])
        return r

    def held_take(self, evaluation, status):
        """Move a held command out of 'held' exactly once: of two simultaneous callers one gets True."""
        try:
            self.table.update(f"HELD#{evaluation}", "H", {"set": {"status": status}}, ("and", ("exists",), ("eq", "status", "held")))
            return True
        except ConditionFailed:
            return False

    # ------------------------------------------------------------------ dispatch log
    def dispatch_add(self, did, kind, pickup, hub, site, qty, status, detail):
        try:
            self.table.put({"pk": f"DISPATCH#{did}", "sk": "D", "id": did, "created": self.stamp(), "kind": kind, "pickup": pickup, "hub": hub, "site": site, "qty": qty,
                            "status": status, "detail": _j(detail), "gsi1pk": "DISPATCHLOG", "gsi1sk": f"{self.stamp()}#{did}"}, absent())
            return True
        except ConditionFailed:
            return False

    def dispatch_log(self, limit=50):
        out = []
        for r in self.table.query("DISPATCHLOG", index="gsi1", forward=False, limit=limit):
            row = _row(r, ("id", "created", "kind", "pickup", "hub", "site", "qty", "status", "detail"))
            row["detail"] = json.loads(row["detail"] or "{}")
            out.append(row)
        return out

    def dispatch_update(self, did, status, detail=None, pickup=None):
        spec = {"status": status}
        if detail is not None:
            spec["detail"] = _j(detail)
        if pickup is not None:
            spec["pickup"] = pickup
        self.table.update(f"DISPATCH#{did}", "D", {"set": spec}, ("exists",))

    # ------------------------------------------------------------------ one-time codes for delivery confirmation
    def _otp_rows(self, unit, stage):
        return self.table.query(f"OTP#{unit}#{stage}", "S#")

    def otp_current(self, unit, stage):
        rows = self.table.query(f"OTP#{unit}#{stage}", "S#", forward=False, limit=1)
        return _row(rows[0], OTP_FIELDS) if rows else None

    def _new_otp(self, unit, stage, seq, ttl_hours):
        """(row item, id lookup item). The lookup item lets a caller that holds only the code's id find the row."""
        now = self.clock()
        ttl = ttl_hours or OTP_TTL_HOURS[stage]
        oid = f"OT-{secrets.token_hex(5).upper()}"
        row = {"pk": f"OTP#{unit}#{stage}", "sk": f"S#{seq:06d}", "id": oid, "unit": unit, "stage": stage, "seq": seq, "nonce": secrets.token_hex(8),
               "issued": iso(now), "expires": iso(now + timedelta(hours=ttl)), "attempts": 0, "locked": 0}
        return row, {"pk": f"OTPID#{oid}", "sk": "I", "unit": unit, "stage": stage, "seq": seq}

    def otp_ensure(self, unit, stage, ttl_hours=None):
        """The active code for a unit and stage, created on first use. Of two simultaneous first calls one creates it and both get the same row."""
        def build():
            if self.otp_current(unit, stage):
                return [], None
            row, ident = self._new_otp(unit, stage, 1, ttl_hours)
            return [Put(row, absent()), Put(ident, absent())], None

        self._tx(build)
        return self.otp_current(unit, stage)

    def otp_rotate(self, unit, stage, ttl_hours=None, reason=""):
        """Issue the next code. Every earlier unused code is locked in the same transaction, so it can never be used again."""
        def build():
            rows = self._otp_rows(unit, stage)
            seq = (rows[-1]["seq"] if rows else 0) + 1
            ops = [Update(r["pk"], r["sk"], {"set": {"locked": 1}}, ("attr_absent", "used_at")) for r in rows if not r.get("used_at")]
            row, ident = self._new_otp(unit, stage, seq, ttl_hours)
            audit_ops, _ = self._audit_ops("rule-engine", "otp_rotated", "delivery_confirmation", unit, "", {"stage": stage, "seq": seq, "reason": reason})
            return ops + [Put(row, absent()), Put(ident, absent())] + audit_ops, True

        self._tx(build)
        return self.otp_current(unit, stage)

    def otp_code(self, row):
        return self.derive("otp", row["unit"], row["stage"], row["seq"], row["nonce"])

    def otp_check(self, unit, stage, code):
        """('ok'|'none'|'expired'|'locked'|'used'|'wrong', row). A wrong code counts as an attempt, atomically; the fifth locks the code."""
        result = {}

        def build():
            raw = self.table.query(f"OTP#{unit}#{stage}", "S#", forward=False, limit=1)
            if not raw:
                result["r"] = ("none", None)
                return [], None
            item = raw[0]
            row = _row(item, OTP_FIELDS)
            if row["used_at"]:
                result["r"] = ("used", row)
                return [], None
            if row["locked"] or row["attempts"] >= OTP_MAX_ATTEMPTS:
                result["r"] = ("locked", row)
                return [], None
            if row["expires"] <= self.stamp():
                result["r"] = ("expired", row)
                return [], None
            if hmac.compare_digest(self.otp_code(row).encode(), str(code or "").strip().encode()):
                result["r"] = ("ok", row)
                return [], None
            attempts = row["attempts"] + 1
            audit_ops, _ = self._audit_ops("anonymous", "otp_wrong" if attempts < OTP_MAX_ATTEMPTS else "otp_locked", "delivery_confirmation", unit, "",
                                           {"stage": stage, "attempt": attempts})
            ops = [Update(item["pk"], item["sk"], {"set": {"attempts": attempts, "locked": 1 if attempts >= OTP_MAX_ATTEMPTS else 0}},
                          ("and", ("eq", "attempts", row["attempts"]), ("attr_absent", "used_at")))] + audit_ops
            row["attempts"] = attempts
            result["r"] = (("locked" if attempts >= OTP_MAX_ATTEMPTS else "wrong"), row)
            return ops, None

        self._tx(build)
        return result["r"]

    def _locate(self, oid):
        item = self.table.get(f"OTPID#{oid}", "I")
        if not item:
            raise Refused("Unknown code.", "not_found", 404)
        return f"OTP#{item['unit']}#{item['stage']}", f"S#{item['seq']:06d}"

    def otp_claim(self, oid, actor):
        """Take the code for ONE request. Only one of two simultaneous requests gets True. A claim older than CLAIM_SECONDS may be taken over."""
        pk, sk = self._locate(oid)
        stale = iso(self.clock() - timedelta(seconds=CLAIM_SECONDS))
        try:
            self.table.update(pk, sk, {"set": {"claimed_at": self.stamp(), "claimed_by": actor}},
                              ("and", ("exists",), ("attr_absent", "used_at"), ("eq", "locked", 0), ("or", ("attr_absent", "claimed_at"), ("lt", "claimed_at", stale))))
            return True
        except ConditionFailed:
            return False

    def otp_release(self, oid):
        pk, sk = self._locate(oid)
        try:
            self.table.update(pk, sk, {"remove": ["claimed_at", "claimed_by"]}, ("and", ("exists",), ("attr_absent", "used_at")))
        except ConditionFailed:
            pass

    def otp_spend(self, oid, actor, qty, outcome):
        """Mark the code used. A code is spent once: of two simultaneous callers one gets True."""
        pk, sk = self._locate(oid)
        try:
            self.table.update(pk, sk, {"set": {"used_at": self.stamp(), "used_by": actor, "qty": qty, "outcome": _j(outcome)}}, ("and", ("exists",), ("attr_absent", "used_at")))
            return True
        except ConditionFailed:
            return False

    def otp_replay(self, unit, stage, code, actor, qty):
        """('replay', outcome) for the same actor repeating the same spent request, ('used', None) for any other use of a spent code, (None, None) if never spent."""
        text = str(code or "").strip()
        for item in self._otp_rows(unit, stage):
            if not item.get("used_at"):
                continue
            row = _row(item, OTP_FIELDS)
            if hmac.compare_digest(self.otp_code(row).encode(), text.encode()):
                if row["used_by"] == actor and row["qty"] == qty:
                    return "replay", json.loads(row["outcome"] or "{}")
                return "used", None
        return None, None

    # ------------------------------------------------------------------ two-party stage records and disputes
    def stage_set(self, unit, stage, party, qty, by, result="confirmed"):
        self.table.put({"pk": f"STAGE#{unit}", "sk": f"{stage}#{party}", "unit": unit, "stage": stage, "party": party, "qty": qty, "by": by, "time": self.stamp(), "result": result})

    def stage_get(self, unit, stage, party):
        item = self.table.get(f"STAGE#{unit}", f"{stage}#{party}")
        return _row(item, STAGE_FIELDS) if item else None

    def stage_all(self, unit):
        return sorted((_row(i, STAGE_FIELDS) for i in self.table.query(f"STAGE#{unit}")), key=lambda r: r["time"])

    def stage_clear(self, unit, stage):
        for i in self.table.query(f"STAGE#{unit}", f"{stage}#"):
            self.table.delete(i["pk"], i["sk"])

    def dispute_open(self, unit, stage, raised_by, party, reason):
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Say what is wrong (at least 5 characters).", "reason")
        did = "DS-" + secrets.token_hex(4).upper()

        def build():
            if self.table.get(f"DISPUTEOPEN#{unit}", "D"):
                raise Refused("A dispute is already open for this delivery.", "exists", 409)
            audit_ops, _ = self._audit_ops(raised_by, "dispute_opened", "delivery_confirmation", unit, "", {"stage": stage, "party": party})
            item = {"pk": f"DISPUTE#{did}", "sk": "D", "id": did, "unit": unit, "stage": stage, "raised_by": raised_by, "party": party, "reason": reason[:300],
                    "created": self.stamp(), "status": "open", "gsi1pk": "DISPUTES#open", "gsi1sk": f"{self.stamp()}#{did}"}
            # the marker item is what makes "one open dispute per delivery" hold under concurrency
            return [Put(item, absent()), Put({"pk": f"DISPUTEOPEN#{unit}", "sk": "D", "id": did}, absent())] + audit_ops, did

        return self._tx(build)

    def disputes(self, status="open"):
        if status != "open":
            raise NotImplementedError("Only open disputes are indexed.")
        return [_row(i, DISPUTE_FIELDS) for i in self.table.query("DISPUTES#open", index="gsi1", forward=False)]

    def dispute_for(self, unit):
        marker = self.table.get(f"DISPUTEOPEN#{unit}", "D")
        item = self.table.get(f"DISPUTE#{marker['id']}", "D") if marker else None
        return _row(item, DISPUTE_FIELDS) if item else None

    def dispute_resolve(self, did, officer, resolution):
        resolution = " ".join(str(resolution or "").split())
        if len(resolution) < 5:
            raise Refused("Record how the dispute was resolved (at least 5 characters).", "reason")

        def build():
            item = self.table.get(f"DISPUTE#{did}", "D")
            if not item or item["status"] != "open":
                raise Refused("That dispute is not open.", "not_found", 404)
            audit_ops, _ = self._audit_ops(officer, "dispute_resolved", "delivery_confirmation", did, "", {"resolution": resolution[:300]})
            return [Update(item["pk"], "D", {"set": {"status": "resolved", "resolved_by": officer, "resolved_at": self.stamp(), "resolution": resolution[:300]},
                                             "remove": ["gsi1pk", "gsi1sk"]}, ("eq", "status", "open")),
                    Delete(f"DISPUTEOPEN#{item['unit']}", "D", None)] + audit_ops, True

        self._tx(build)

    # ------------------------------------------------------------------ citizen-report tracking and advisory text
    def report_track_set(self, ref, token, urgency, matched=None, escalated=False):
        self.table.put({"pk": f"TRACK#{ref}", "sk": "T", "ref": ref, "tok_hash": sha("trk:" + token), "created": self.stamp(), "escalated": 1 if escalated else 0,
                        "urgency": urgency, "matched": _j(matched or {})})

    def report_track_get(self, ref, token):
        item = self.table.get(f"TRACK#{ref}", "T")
        if not item or not isinstance(token, str) or not hmac.compare_digest(sha("trk:" + token).encode(), item["tok_hash"].encode()):
            return None
        return _row(item, ("ref", "tok_hash", "created", "escalated", "urgency", "matched"))

    def report_track_status(self, ref):
        item = self.table.get(f"TRACK#{ref}", "T")
        return _row(item, ("ref", "escalated", "urgency")) if item else None

    def advice_set(self, record_id, provider, labels, summary):
        self.table.put({"pk": f"ADVICE#{record_id}", "sk": "A", "record_id": record_id, "provider": provider, "labels": _j(labels), "summary": summary[:400], "created": self.stamp()})

    def advice_get(self, record_id):
        item = self.table.get(f"ADVICE#{record_id}", "A")
        if not item:
            return None
        r = _row(item, ("record_id", "provider", "labels", "summary", "created"))
        r["labels"] = json.loads(r["labels"] or "[]")
        return r

    def wipe(self):
        raise Refused("A DynamoDB-backed store is never wiped by the application.", "live_store", 403)
