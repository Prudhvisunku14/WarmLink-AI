"""Accounts, ownership, invitations, verifications and the sign-in audit trail in DynamoDB: `DynamoAccountStore`.

This is `auth.LocalAuthProvider` WITHOUT passwords and sessions. With Cognito, Cognito holds the credentials and issues the tokens; this
store holds everything the application itself decides: the role, the approval status, the profile, who owns which collection point or volunteer
code, invitations, officer verifications. It has the same method names and return shapes as LocalAuthProvider for those parts, so
the rest of the application (access rules, the approval engine) is unchanged.

Invariants that SQLite gets from UNIQUE constraints and a transaction, and how they are kept here:

  one account per email, one code per role     lock items (EMAIL#..., CODE#role#...) written with attribute_not_exists in the creating transaction
  one owner per collection point / volunteer   a conditional put on OWNER#kind#key
  there is always one active Duty Officer      a counter item, decremented in the SAME transaction as the status change, with a condition n >= 2
                                               (so two officers suspending each other at the same moment cannot both succeed)
  an officer cannot change their own status    checked before the transaction (no race is possible: it concerns only the caller)
"""

import json
import secrets
import time

from auth import (INVITE_TTL, ROLES, STATUSES, AuthError, Identity, _area, _choice, _code, _key, _mail_key, _name, _now_iso, _profile, check_password_policy,
                  digest, mask_email, normalise_email)
from aws import common
from aws.audit import AuditLog
from aws.tables import ConditionFailed, Delete, Put, Update, absent

RATE_WINDOW = 15 * 60


def _exists_error():
    # One message for both collisions: it must not reveal which email is registered.
    return AuthError("Those details cannot be used. Choose a different email or code.", 409, "exists")


class DynamoAccountStore:
    name = "DynamoDB (accounts)"

    def __init__(self, table, clock=time.time, sleep=None):
        self.table, self.clock, self._sleep = table, clock, sleep
        self.log = AuditLog(table, "auth", clock=lambda: _now_iso(self.clock()))

    def _tx(self, build):
        return common.run_tx(self.table, build, **({"sleep": self._sleep} if self._sleep else {}))

    # ------------------------------------------------------------------ audit
    def audit(self, actor, action, target="", detail=""):
        self.log.append(actor, action, "auth", target, "", {"detail": str(detail)[:200]})

    def recent_audit(self, limit=100):
        return [{"time": r["time"], "actor": r["actor"], "action": r["action"], "target": r["record_id"], "detail": (r["detail"] or {}).get("detail", "")}
                for r in self.log.rows(limit)]

    def _audit_ops(self, actor, action, target="", detail=""):
        return self.log.ops(actor, action, "auth", target, "", {"detail": str(detail)[:200]})[0]

    # ------------------------------------------------------------------ helpers
    def _identity(self, item, csrf=""):
        return Identity(id=item["id"], role=item["role"], status=item["status"], display_name=item["display_name"], code=item["code"],
                        email_masked=mask_email(item["email"]), profile=json.loads(item.get("profile") or "{}"), csrf=csrf)

    def _item(self, account_id):
        return self.table.get(f"ACCT#{account_id}", "A")

    def _all(self):
        return self.table.query("ACCOUNTS", index="gsi1", forward=False, limit=5000)

    # ------------------------------------------------------------------ accounts
    def count(self, role=None, status=None):
        return sum(1 for i in self._all() if (not role or i["role"] == role) and (not status or i["status"] == status))

    def create_account(self, email, password, role, display_name, code, profile=None, status="active", decided_by=None, cognito_sub=None):
        """Validates everything (including the password policy, so a weak password is refused before Cognito sees it) and records the account.
        The password itself is NOT stored here: Cognito holds credentials."""
        if role not in ROLES or status not in STATUSES:
            raise AuthError("Unknown role.", 400, "role")
        email = normalise_email(email)
        check_password_policy(password, email)
        code, name = _code(code), _name(display_name)
        aid, now = secrets.token_hex(16), self.clock()

        def build():
            audit_ops = self._audit_ops(aid, "account_created", role, status)
            item = {"pk": f"ACCT#{aid}", "sk": "A", "id": aid, "email": email, "role": role, "status": status, "display_name": name, "code": code,
                    "code_key": code.casefold(), "profile": json.dumps(profile or {}), "created": now, "updated": now, "gsi1pk": "ACCOUNTS", "gsi1sk": f"{now:020.3f}#{aid}"}
            if decided_by:
                item.update(decided_by=decided_by, decided_at=now)
            if cognito_sub:
                item["cognito_sub"] = cognito_sub
            ops = [Put(item, absent()), Put({"pk": f"EMAIL#{digest(email)}", "sk": "L", "account": aid}, absent()),
                   Put({"pk": f"CODE#{role}#{code.casefold()}", "sk": "L", "account": aid}, absent())]
            if cognito_sub:
                ops.append(Put({"pk": f"SUB#{cognito_sub}", "sk": "L", "account": aid}, absent()))
            if role == "duty_officer" and status == "active":
                ops.append(Update("COUNTER#active_officers", "N", {"add": {"n": 1}}))
            return ops + audit_ops, aid

        # an existing email or code makes a lock item's condition fail: run the pre-check so the caller gets the "exists" answer, not a retry loop
        if self.table.get(f"EMAIL#{digest(email)}", "L") or self.table.get(f"CODE#{role}#{code.casefold()}", "L"):
            raise _exists_error()
        try:
            return self._tx(build)
        except common.Contention:
            if self.table.get(f"EMAIL#{digest(email)}", "L") or self.table.get(f"CODE#{role}#{code.casefold()}", "L"):
                raise _exists_error()
            raise

    def link_cognito(self, account_id, sub):
        """Record which Cognito user belongs to this account. A Cognito user belongs to one account only, and an account has one Cognito user."""
        def build():
            item = self._item(account_id)
            if not item:
                raise AuthError("Account not found.", 404, "not_found")
            if item.get("cognito_sub") and item["cognito_sub"] != sub:
                raise AuthError("This account is already linked to a different sign-in.", 409, "linked")
            return [Update(item["pk"], "A", {"set": {"cognito_sub": sub}}, ("exists",)), Put({"pk": f"SUB#{sub}", "sk": "L", "account": account_id}, ("or", ("absent",), ("eq", "account", account_id)))], True

        self._tx(build)

    def by_sub(self, sub):
        link = self.table.get(f"SUB#{sub}", "L")
        return self._item(link["account"]) if link else None

    def get(self, account_id):
        item = self._item(account_id)
        return self._identity(item) if item else None

    def code_taken(self, role, code):
        return self.table.get(f"CODE#{role}#{_code(code).casefold()}", "L") is not None

    def list_accounts(self, role=None, status=None):
        out = []
        for i in self._all():
            if (role and i["role"] != role) or (status and i["status"] != status):
                continue
            out.append({**self._identity(i).public(), "created": _now_iso(i["created"]), "last_login": _now_iso(i["last_login"]) if i.get("last_login") else None})
        return out[:500]

    def set_status(self, actor, account_id, status):
        """Approve, reject, suspend or reactivate. One transaction: the new status, the last-officer counter and the audit entry."""
        if status not in STATUSES:
            raise AuthError("Unknown status.", 400, "status")
        if account_id == actor and status != "active":
            raise AuthError("You cannot change your own account status.", 403, "self")

        def build():
            item = self._item(account_id)
            if not item:
                raise AuthError("Account not found.", 404, "not_found")
            ops = [Update(item["pk"], "A", {"set": {"status": status, "updated": self.clock(), "decided_by": actor, "decided_at": self.clock()}},
                          ("eq", "status", item["status"]))]
            if item["role"] == "duty_officer":
                was, will = item["status"] == "active", status == "active"
                if was and not will:
                    if (self.table.get("COUNTER#active_officers", "N") or {"n": 0})["n"] < 2:
                        raise AuthError("There must always be one active Duty Officer.", 409, "last_officer")
                    ops.append(Update("COUNTER#active_officers", "N", {"add": {"n": -1}}, ("gte", "n", 2)))      # never below one
                elif will and not was:
                    ops.append(Update("COUNTER#active_officers", "N", {"add": {"n": 1}}))
            return ops + self._audit_ops(actor, f"account_{status}", account_id), True

        self._tx(build)

    def update_profile(self, account_id, patch, display_name=None):
        def build():
            item = self._item(account_id)
            if not item:
                raise AuthError("Account not found.", 404, "not_found")
            spec = {"profile": json.dumps({**json.loads(item["profile"]), **patch}), "updated": self.clock()}
            if display_name:
                spec["display_name"] = _name(display_name)
            return [Update(item["pk"], "A", {"set": spec}, ("eq", "updated", item["updated"]))] + self._audit_ops(account_id, "profile_updated"), True

        self._tx(build)

    def discard(self, account_id):
        """Remove an account that was never used (a registration whose Cognito step failed), with its email and code locks, so the person can try
        again. Refuses if the account has ever signed in."""
        def build():
            item = self._item(account_id)
            if not item:
                return [], False
            if item.get("last_login"):
                raise AuthError("An account that has been used cannot be discarded.", 409, "used")
            ops = [Delete(item["pk"], "A", None), Delete(f"EMAIL#{digest(item['email'])}", "L", None), Delete(f"CODE#{item['role']}#{item['code_key']}", "L", None)]
            if item.get("cognito_sub"):
                ops.append(Delete(f"SUB#{item['cognito_sub']}", "L", None))
            if item["role"] == "duty_officer" and item["status"] == "active":
                ops.append(Update("COUNTER#active_officers", "N", {"add": {"n": -1}}))
            return ops + self._audit_ops("system", "account_discarded", account_id, item["role"]), True

        return self._tx(build)

    def note_login(self, account_id):
        self.table.update(f"ACCT#{account_id}", "A", {"set": {"last_login": self.clock()}}, ("exists",))

    # ------------------------------------------------------------------ lookups used by the approval engine
    def id_by_email(self, email):
        try:
            e = normalise_email(email)
        except AuthError:
            return None
        link = self.table.get(f"EMAIL#{digest(e)}", "L")
        return link["account"] if link else None

    def email_of(self, account_id):
        item = self._item(account_id)
        return item["email"] if item else None

    def similar_accounts(self, account_id):
        me = self._item(account_id)
        if not me:
            return []
        my_mail, my_name, my_code = _mail_key(me["email"]), _key(me["display_name"]), _key(me["code"])
        out = []
        for r in self._all():
            if r["id"] == account_id:
                continue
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

    def rate_limit(self, key, limit, window=RATE_WINDOW):
        """Count one attempt against `key` and raise 429 when `limit` is reached in the current window. Fixed windows (a sliding window
        needs a read-modify-write per attempt); the effect is that a burst across a window edge can briefly reach twice the limit."""
        start = int(self.clock() // window) * window
        try:
            self.table.update(f"RATE#{digest(key)}", f"W#{start}", {"add": {"n": 1}, "set": {"ttl": start + 2 * window}}, ("or", ("attr_absent", "n"), ("lt", "n", limit)))
        except ConditionFailed:
            raise AuthError("Too many attempts. Try again later.", 429, "rate_limited", retry_after=max(int(start + window - self.clock()) + 1, 1))

    # ------------------------------------------------------------------ invitations
    def create_invitation(self, officer_id, note=""):
        token, iid, now = secrets.token_urlsafe(24), secrets.token_hex(8), self.clock()
        item = {"pk": f"INVITE#{digest(token)}", "sk": "I", "id": iid, "role": "duty_officer", "created_by": officer_id, "created": now, "expires": now + INVITE_TTL,
                "note": str(note or "")[:80], "gsi1pk": "INVITES", "gsi1sk": f"{now:020.3f}#{iid}"}
        self.table.put(item, absent())
        self.audit(officer_id, "invitation_created", iid)
        return {"id": iid, "token": token, "expires": _now_iso(now + INVITE_TTL)}

    def take_invitation(self, token, account_id):
        """Use an invitation once. Of two simultaneous callers one succeeds."""
        if not isinstance(token, str) or not token:
            raise AuthError("A Duty Officer account needs an invitation from an existing Duty Officer.", 403, "invitation")
        try:
            item = self.table.update(f"INVITE#{digest(token)}", "I", {"set": {"used_at": self.clock(), "used_by": account_id}},
                                     ("and", ("exists",), ("attr_absent", "used_at"), ("gt", "expires", self.clock())))
        except ConditionFailed:
            raise AuthError("This invitation is not valid, was already used, or has expired.", 403, "invitation")
        return item

    def invitation_ok(self, token):
        """Is this invitation valid right now? (A peek: it does not use the invitation.)"""
        item = self.table.get(f"INVITE#{digest(token)}", "I") if isinstance(token, str) and token else None
        return bool(item) and not item.get("used_at") and item["expires"] > self.clock()

    def list_invitations(self):
        now = self.clock()
        return [{"id": r["id"], "created": _now_iso(r["created"]), "expires": _now_iso(r["expires"]), "note": r["note"],
                 "state": "used" if r.get("used_at") else "expired" if r["expires"] <= now else "open"} for r in self.table.query("INVITES", index="gsi1", forward=False, limit=50)]

    # ------------------------------------------------------------------ ownership
    def claim(self, kind, key, account_id, linked_by=None):
        """Record that `account_id` owns `kind`/`key` if nobody does. True if the caller owns it afterwards."""
        item = {"pk": f"OWNER#{kind}#{key}", "sk": "O", "kind": kind, "key": key, "account_id": account_id, "linked_by": linked_by, "linked_at": self.clock(),
                "gsi1pk": f"OWNED#{kind}#{account_id}", "gsi1sk": key, "gsi2pk": f"OWNEDKIND#{kind}", "gsi2sk": key}
        try:
            self.table.put(item, absent())
            return True
        except ConditionFailed:
            return self.owner_of(kind, key) == account_id

    def release(self, kind, key, account_id):
        try:
            self.table.delete(f"OWNER#{kind}#{key}", "O", ("eq", "account_id", account_id))
        except ConditionFailed:
            pass

    def owner_of(self, kind, key):
        item = self.table.get(f"OWNER#{kind}#{key}", "O")
        return item["account_id"] if item else None

    def owned(self, kind, account_id):
        return {i["key"] for i in self.table.query(f"OWNED#{kind}#{account_id}", index="gsi1")}

    def all_owned(self, kind):
        return {i["key"]: i["account_id"] for i in self.table.query(f"OWNEDKIND#{kind}", index="gsi2")}

    # ------------------------------------------------------------------ verifications
    def verify(self, kind, ref, officer_id, note=""):
        self.table.put({"pk": f"VERIF#{kind}#{ref}", "sk": "V", "kind": kind, "ref": ref, "by": officer_id, "time": self.clock(), "note": str(note or "")[:120],
                        "gsi1pk": f"VERIFS#{kind}", "gsi1sk": ref})
        self.audit(officer_id, "verified_" + kind, ref)

    def verifications(self, kind=None):
        rows = []
        for k in ([kind] if kind else ["receipt", "request"]):
            rows += self.table.query(f"VERIFS#{k}", index="gsi1")
        return {(r["kind"], r["ref"]): {"by": r["by"], "time": _now_iso(r["time"]), "note": r["note"]} for r in rows}
