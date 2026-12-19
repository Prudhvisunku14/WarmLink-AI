"""Incoming shelter requests and citizen reports in DynamoDB: `DynamoDemandStore`, with the method names and return shapes of `demand.DemandStore`.

The rules that decide what a request or a report MEANS (validation, duplicate detection logic, verification, who may see a contact) are the
module-level functions in `demand.py`, which are unchanged and call this class exactly as they call the SQLite one. This class only stores.

What SQLite gets from UNIQUE columns and one lock, and how it is kept here:

  one request per submission id (a retry is answered from the first)   a lock item SUBREQ#<hash> written with attribute_not_exists, in the creating transaction
  one open request per identical fingerprint within the window          a lock item FP#<fingerprint> holding the reference, replaced only if it is unchanged since read
  references never repeat                                               REQ#<ref> / REP#<ref> written with attribute_not_exists; a clash picks another reference
  contacts are removed on a schedule                                    a `ttl` attribute AND an explicit check on read (DynamoDB deletes expired items late, up to days)
  sliding-window rate limits                                            FIXED windows (n hits per window), cheaper and atomic; a burst across a window edge can reach twice the limit

Private contact details (a phone number or email a requester chose to leave) are stored in their own item with a retention `ttl`, never in the request
item, so listing requests never reads them.
"""

import hashlib
import hmac
import itertools
import json
import secrets
from datetime import timedelta

from auth import AuthError
from aws import common
from aws.tables import ConditionFailed, Put, Update, absent
from demand import LIMITS, RETENTION, TERMINAL, iso, norm, now_ist, sha

PORTED = ("track_token hit check_free event events create_request by_sub request requests update_request contact create_report report reports set_report "
          "create_invite invite_by_token invites revoke_invite mark_pair pairs set_coord del_coord coords loc_set loc_del locations loc_set_many sweep purge "
          "meta_get meta_set wipe").split()

_REQ_FIELDS = ("id", "ref", "created", "updated", "status", "source", "org_type", "name", "code", "area", "urgency", "needed_by", "requested", "people", "tok_hash", "body", "verification")
_REP_FIELDS = ("id", "ref", "created", "updated", "status", "assistance", "area", "body", "purged")
_INV_FIELDS = ("id", "code", "created", "expires", "created_by", "status", "used_ref", "note")
_order = itertools.count()


class DynamoDemandStore:
    name = "DynamoDB (demand)"

    def __init__(self, table, clock=now_ist, limits=None, secret=None, sleep=None):
        self.table, self.clock, self._sleep = table, clock, sleep
        self.rand = secrets.token_hex
        self.limits = {**LIMITS, **(limits or {})}
        self._secret_value = secret.encode() if isinstance(secret, str) else secret

    def _tx(self, build):
        return common.run_tx(self.table, build, **({"sleep": self._sleep} if self._sleep else {}))

    def _secret(self):
        if self._secret_value is None:
            item = self.table.get("DEMAND#secret", "S")
            if item is None:
                try:
                    self.table.put({"pk": "DEMAND#secret", "sk": "S", "value": secrets.token_hex(32)}, absent())
                except ConditionFailed:
                    pass
                item = self.table.get("DEMAND#secret", "S")
            self._secret_value = item["value"].encode()
        return self._secret_value

    def track_token(self, submission_id):
        """Deterministic for one submission, so a lost reply can be repeated and gets the same token."""
        return hmac.new(self._secret(), b"track:" + submission_id.encode(), hashlib.sha256).hexdigest()[:36]

    # ---- small key/value store
    def meta_get(self, key, default=None):
        item = self.table.get(f"DMETA#{key}", "V")
        return json.loads(item["value"]) if item else default

    def meta_set(self, key, value):
        if key == "secret":
            raise ValueError("reserved")
        self.table.put({"pk": f"DMETA#{key}", "sk": "V", "value": json.dumps(value)})

    # ---- limits
    def hit(self, key, kind, who=None):
        n, window = self.limits[kind]
        t = self.clock().timestamp()
        start = int(t // window) * window
        try:
            self.table.update(f"LIMIT#{sha(key)}", f"W#{start}", {"add": {"n": 1}, "set": {"ttl": start + 2 * window}}, ("or", ("attr_absent", "n"), ("lt", "n", n)))
        except ConditionFailed:
            raise AuthError("Too many submissions. Please try again later.", 429, "rate_limited", retry_after=window // 2)

    def check_free(self, key, kind):
        n, window = self.limits[kind]
        start = int(self.clock().timestamp() // window) * window
        item = self.table.get(f"LIMIT#{sha(key)}", f"W#{start}")
        return (item["n"] if item else 0) < n

    # ---- events
    def _event_item(self, subject, actor, kind, body, public):
        t = self.clock()
        return {"pk": f"EVT#{subject}", "sk": f"{int(t.timestamp() * 1000):015d}-{next(_order):08d}-{secrets.token_hex(2)}", "time": iso(t), "actor": actor, "kind": kind,
                "body": json.dumps(body or {}), "public": 1 if public else 0}

    def event(self, subject, actor, kind, body=None, public=False, db=None):
        self.table.put(self._event_item(subject, actor, kind, body, public))

    def events(self, subject, public_only=False):
        return [{"time": r["time"], "actor": r["actor"], "kind": r["kind"], **json.loads(r["body"])} for r in self.table.query(f"EVT#{subject}")
                if not public_only or r["public"]]

    # ---- requests
    def _req(self, item):
        d = {k: item.get(k) for k in _REQ_FIELDS}
        d["body"] = json.loads(d["body"])
        d["verification"] = json.loads(d["verification"]) if d["verification"] else None
        return d

    def create_request(self, clean, contact, submission_id, source, ip, invite_id=None, dup_window_hours=24):
        """Store a pending request. Returns (record, token, created). An exact retry returns the original."""
        sub = sha("req:" + submission_id)
        fp = sha(json.dumps([clean["org_type"], norm(clean["name"]), clean["code"], norm(clean["area"]), clean["requested"], clean["people"], clean["needed_by"][:13]]))
        token = self.track_token(submission_id)

        def build():
            lock = self.table.get(f"SUBREQ#{sub}", "L")
            if lock:
                row = self.table.get(f"REQ#{lock['ref']}", "R")
                return [], ({"ref": row["ref"], "status": row["status"]}, token, False)
            since = iso(self.clock() - timedelta(hours=dup_window_hours))
            fp_item = self.table.get(f"FP#{fp}", "F")
            if fp_item and fp_item["created"] > since:
                twin = self.table.get(f"REQ#{fp_item['ref']}", "R")
                if twin and twin["status"] in ("pending", "under_verification", "verified"):
                    return [], ({"ref": twin["ref"], "status": twin["status"]}, None, False)
            now, ref, rid = iso(self.clock()), None, self.rand(12)
            for _ in range(20):
                ref = "BR-" + self.rand(4).upper()
                if not self.table.get(f"REQ#{ref}", "R"):
                    break
            item = {"pk": f"REQ#{ref}", "sk": "R", "id": rid, "ref": ref, "created": now, "updated": now, "status": "pending", "source": source,
                    "org_type": clean["org_type"], "name": clean["name"], "code": clean["code"], "area": clean["area"], "urgency": clean["urgency"],
                    "needed_by": clean["needed_by"], "requested": clean["requested"], "people": clean["people"], "tok_hash": sha(token), "body": json.dumps(clean),
                    "gsi1pk": "REQUESTS", "gsi1sk": f"{now}#{rid}"}
            ops = [Put(item, absent()), Put({"pk": f"SUBREQ#{sub}", "sk": "L", "ref": ref}, absent()),
                   Put({"pk": f"FP#{fp}", "sk": "F", "ref": ref, "created": now}, ("absent",) if not fp_item else ("eq", "ref", fp_item["ref"])),
                   Put({"pk": f"RID#{rid}", "sk": "I", "ref": ref}, absent()),
                   Put(self._event_item(ref, "requester", "submitted", {"source": source}, True), None)]
            if contact and contact["value"]:
                purge = self.clock() + timedelta(days=RETENTION["contact_max_days"])
                ops.append(Put({"pk": f"CONTACT#{rid}", "sk": "C", "kind": "request", "body": json.dumps(contact), "created": now, "purge_after": iso(purge),
                                "ttl": int(purge.timestamp())}, None))
            if invite_id:
                ops.append(Update(f"INVITE#{invite_id}", "I", {"set": {"status": "used", "used_ref": ref}}, ("exists",)))
            return ops, ({"ref": ref, "status": "pending"}, token, True)

        return self._tx(build)

    def by_sub(self, submission_id):
        lock = self.table.get(f"SUBREQ#{sha('req:' + submission_id)}", "L")
        return self.request(lock["ref"]) if lock else None

    def request(self, ref):
        item = self.table.get(f"REQ#{ref}", "R")
        return self._req(item) if item else None

    def requests(self, statuses=None):
        rows = [self._req(i) for i in self.table.query("REQUESTS", index="gsi1", forward=False)]
        return [r for r in rows if not statuses or r["status"] in statuses]

    def update_request(self, ref, status=None, verification=None, urgency=None, requested=None, needed_by=None):
        spec = {"updated": iso(self.clock())}
        if status:
            spec["status"] = status
        if verification is not None:
            spec["verification"] = json.dumps(verification)
        if urgency:
            spec["urgency"] = urgency
        if requested is not None:
            spec["requested"] = requested
        if needed_by:
            spec["needed_by"] = needed_by
        item = self.table.update(f"REQ#{ref}", "R", {"set": spec}, ("exists",)) if self.table.get(f"REQ#{ref}", "R") else None
        if item and status in TERMINAL:     # the private contact is no longer needed: schedule its removal sooner
            purge = self.clock() + timedelta(days=RETENTION["contact_after_close_days"])
            c = self.table.get(f"CONTACT#{item['id']}", "C")
            if c and c["purge_after"] > iso(purge):
                self.table.update(c["pk"], "C", {"set": {"purge_after": iso(purge), "ttl": int(purge.timestamp())}}, ("exists",))

    def contact(self, subject_id):
        item = self.table.get(f"CONTACT#{subject_id}", "C")
        if not item or item["purge_after"] <= iso(self.clock()):      # the table deletes expired items late; an expired contact is never returned
            return None
        return json.loads(item["body"])

    # ---- reports
    def _rep(self, item):
        d = {k: item.get(k) for k in _REP_FIELDS}
        d["body"], d["purged"] = json.loads(d["body"]), d["purged"] or 0
        return d

    def create_report(self, clean, contact, submission_id):
        sub = sha("rep:" + submission_id)

        def build():
            lock = self.table.get(f"SUBREP#{sub}", "L")
            if lock:
                return [], (lock["ref"], False)
            now, rid = iso(self.clock()), self.rand(12)
            for _ in range(20):
                ref = "CR-" + self.rand(4).upper()
                if not self.table.get(f"REP#{ref}", "R"):
                    break
            item = {"pk": f"REP#{ref}", "sk": "R", "id": rid, "ref": ref, "created": now, "updated": now, "status": "new", "assistance": clean["assistance"],
                    "area": clean["area"], "body": json.dumps(clean), "purged": 0, "gsi1pk": "REPORTS", "gsi1sk": f"{now}#{rid}"}
            ops = [Put(item, absent()), Put({"pk": f"SUBREP#{sub}", "sk": "L", "ref": ref}, absent()), Put({"pk": f"RID#{rid}", "sk": "I", "ref": ref}, absent()),
                   Put(self._event_item(ref, "citizen", "submitted", {}, False), None)]
            if contact and contact["value"]:
                purge = self.clock() + timedelta(days=RETENTION["report_max_days"])
                ops.append(Put({"pk": f"CONTACT#{rid}", "sk": "C", "kind": "report", "body": json.dumps(contact), "created": now, "purge_after": iso(purge),
                                "ttl": int(purge.timestamp())}, None))
            return ops, (ref, True)

        return self._tx(build)

    def report(self, ref):
        item = self.table.get(f"REP#{ref}", "R")
        return self._rep(item) if item else None

    def reports(self):
        return [self._rep(i) for i in self.table.query("REPORTS", index="gsi1", forward=False)]

    def set_report(self, ref, status):
        if not self.table.get(f"REP#{ref}", "R"):
            return
        item = self.table.update(f"REP#{ref}", "R", {"set": {"status": status, "updated": iso(self.clock())}}, ("exists",))
        if status in ("dismissed", "reviewed"):
            purge = self.clock() + timedelta(days=RETENTION["report_closed_days"])
            c = self.table.get(f"CONTACT#{item['id']}", "C")
            if c and c["purge_after"] > iso(purge):
                self.table.update(c["pk"], "C", {"set": {"purge_after": iso(purge), "ttl": int(purge.timestamp())}}, ("exists",))

    # ---- invitations
    def create_invite(self, code, officer, hours, note):
        token, now, iid = secrets.token_urlsafe(32), self.clock(), secrets.token_hex(6)
        self.table.put({"pk": f"INVITE#{iid}", "sk": "I", "id": iid, "tok_hash": sha(token), "code": code, "created": iso(now), "expires": iso(now + timedelta(hours=hours)),
                        "created_by": officer, "status": "active", "used_ref": None, "note": note, "gsi1pk": "INVITES", "gsi1sk": f"{iso(now)}#{iid}"}, absent())
        self.table.put({"pk": f"INVTOK#{sha(token)}", "sk": "T", "id": iid}, absent())
        return iid, token

    def invite_by_token(self, token):
        link = self.table.get(f"INVTOK#{sha(token)}", "T")
        item = self.table.get(f"INVITE#{link['id']}", "I") if link else None
        return {k: item.get(k) for k in _INV_FIELDS} if item else None

    def invites(self):
        out = [{k: i.get(k) for k in _INV_FIELDS} for i in self.table.query("INVITES", index="gsi1", forward=False, limit=100)]
        now = iso(self.clock())
        for r in out:
            if r["status"] == "active" and r["expires"] <= now:
                r["status"] = "expired"
        return out

    def revoke_invite(self, iid):
        try:
            self.table.update(f"INVITE#{iid}", "I", {"set": {"status": "revoked"}}, ("and", ("exists",), ("eq", "status", "active")))
            return True
        except ConditionFailed:
            return False

    # ---- duplicates
    def mark_pair(self, a, b, state, reason, by):
        a, b = sorted((a, b)) if state == "separate" else (a, b)
        self.table.put({"pk": f"DUP#{a}", "sk": b, "a": a, "b": b, "state": state, "reason": reason, "by": by, "time": iso(self.clock()), "gsi1pk": "DUPS", "gsi1sk": f"{a}#{b}"})

    def pairs(self):
        return [{k: r[k] for k in ("a", "b", "state", "reason", "by", "time")} for r in self.table.query("DUPS", index="gsi1")]

    # ---- coordinates
    def set_coord(self, key, lat, lon, source, note, by):
        self.table.put({"pk": f"COORD#{key}", "sk": "C", "key": key, "lat": lat, "lon": lon, "source": source, "note": note, "by": by, "time": iso(self.clock()), "gsi1pk": "COORDS", "gsi1sk": key})

    def del_coord(self, key):
        found = self.table.get(f"COORD#{key}", "C") is not None
        self.table.delete(f"COORD#{key}", "C")
        return 1 if found else 0

    def coords(self):
        return {r["key"]: {k: r[k] for k in ("lat", "lon", "source", "note", "by", "time")} for r in self.table.query("COORDS", index="gsi1")}

    # ---- locations
    def _loc_item(self, key, lat, lon, state, source, method, note, by, extra, stamp):
        return {"pk": f"LOC#{key}", "sk": "L", "key": key, "lat": lat, "lon": lon, "state": state, "source": source, "method": method, "note": note, "by": by, "time": stamp,
                "extra": json.dumps(extra or {}), "gsi1pk": "LOCS", "gsi1sk": key}

    def loc_set(self, key, lat, lon, state, source, method="", note="", by="", extra=None):
        self.table.put(self._loc_item(key, lat, lon, state, source, method, note, by, extra, iso(self.clock())))

    def loc_set_many(self, rows):
        stamp = iso(self.clock())
        for k, la, lo, st, so, me, no, by, ex in rows:      # not one transaction: a location is a derived hint, and each row stands alone
            self.table.put(self._loc_item(k, la, lo, st, so, me, no, by, ex, stamp))

    def loc_del(self, key):
        found = self.table.get(f"LOC#{key}", "L") is not None
        self.table.delete(f"LOC#{key}", "L")
        return 1 if found else 0

    def locations(self, prefix=""):
        return {r["key"]: {**{k: r[k] for k in ("lat", "lon", "state", "source", "method", "note", "by", "time")}, "extra": json.loads(r.get("extra") or "{}")}
                for r in self.table.query("LOCS", prefix or None, index="gsi1")}

    # ---- maintenance
    def sweep(self):
        now, changed = iso(self.clock()), []
        for r in self.requests(("pending", "under_verification", "verified")):
            v = r["verification"] or {}
            limit = v.get("valid_until") if r["status"] == "verified" else r["needed_by"]
            if limit and limit <= now:
                self.update_request(r["ref"], status="expired")
                self.event(r["ref"], "system", "expired", {"reason": "validity ended" if r["status"] == "verified" else "required time passed before verification"}, public=True)
                changed.append(r["ref"])
        return changed

    def purge_shift_locations(self, now=None):
        stamp, gone = iso(now or self.clock()), 0
        for key, loc in self.locations("volunteer:").items():
            until = (loc.get("extra") or {}).get("until")
            if loc["state"] == "reported" and until and until <= stamp:
                gone += self.loc_del(key)
        return gone

    def purge(self):
        """Apply the retention rules. Old reports lose their details here. Contacts are removed by the table's TTL (`contact()` already refuses an expired one),
        so `removed["contacts"]` is not counted."""
        now = self.clock()
        removed = {"contacts": 0, "reports": 0, "locations": self.purge_shift_locations(now)}
        old, closed = iso(now - timedelta(days=RETENTION["report_max_days"])), iso(now - timedelta(days=RETENTION["report_closed_days"]))
        for rep in self.reports():
            if rep["purged"]:
                continue
            if rep["created"] <= old or (rep["status"] in ("reviewed", "dismissed") and rep["updated"] <= closed):
                b = rep["body"]
                keep = {k: b.get(k) for k in ("location_type", "assistance", "people")}
                keep["area"] = b.get("area")
                self.table.update(f"REP#{rep['ref']}", "R", {"set": {"body": json.dumps(keep), "purged": 1, "area": ""}}, ("exists",))
                self.table.delete(f"CONTACT#{rep['id']}", "C")
                self.event(rep["ref"], "system", "details_removed", {"reason": "retention period ended"})
                removed["reports"] += 1
        return removed

    def wipe(self):
        raise RuntimeError("A DynamoDB-backed demand store is never wiped by the application.")
