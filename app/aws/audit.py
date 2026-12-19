"""An append-only, hash-chained audit log in DynamoDB.

What this gives, and what it does not.

  Gives: entries are only ever PUT with a condition that the entry does not exist; the application's IAM role may not UpdateItem or
  DeleteItem entries (infra/aws/template.yaml). Each entry carries the hash of the one before it, so a change, a removal or an insertion
  anywhere in the stream is detected by `verify`.

  Does NOT give: the equivalent of the SQLite triggers in the local database, which make the database itself reject an UPDATE or DELETE.
  DynamoDB has no triggers. A principal with full table permissions (an administrator) can still rewrite history; the chain makes that
  detectable, not impossible. Streaming the entries to an S3 bucket with Object Lock would make it impossible to hide; that is a
  hardening step listed in docs/aws-security.md, not something this code provides.

Entries are appended inside the caller's transaction (`ops`), so an audit entry and the change it describes commit together or not at all.
"""

import json

from aws.common import canon, run_tx, sha
from aws.tables import Put, Update

COUNTED = ("evaluated", "automation_error", "dispatch_error", "dispatch_run")      # actions the dashboard counts; kept as counters, not by scanning


def _head_key(stream):
    return f"AUDITHEAD#{stream}", "HEAD"


def _entry_key(stream, seq):
    return f"AUDIT#{stream}", f"{seq:012d}"


class AuditLog:
    def __init__(self, table, stream="approvals", clock=None):
        self.table, self.stream = table, stream
        self.clock = clock or (lambda: "")

    def head(self):
        return self.table.get(*_head_key(self.stream)) or {"seq": 0, "hash": ""}

    def ops(self, actor, action, kind="", record_id="", evaluation="", detail=None, head=None):
        """(operations, entry). Add the operations to the transaction of the change being recorded. `head` is the head as the caller read it;
        the head update carries a condition on it, so two writers can never both append at the same position."""
        head = head or self.head()
        seq = head["seq"] + 1
        body = {"time": self.clock(), "actor": str(actor)[:80], "action": str(action)[:60], "kind": kind, "record_id": str(record_id)[:80],
                "evaluation": evaluation, "detail": detail or {}}
        digest = sha(head["hash"], canon(body))
        pk, sk = _entry_key(self.stream, seq)
        entry = {"pk": pk, "sk": sk, "seq": seq, "prev": head["hash"], "hash": digest, "body": canon(body)}
        cond = ("absent",) if head["seq"] == 0 and not head["hash"] else ("eq", "seq", head["seq"])
        hpk, hsk = _head_key(self.stream)
        # a missing head (the first entry) is created by the update; an existing head must still be at the position the caller read
        ops = [Update(hpk, hsk, {"set": {"seq": seq, "hash": digest}}, cond), Put(entry, ("absent",))]
        if body["action"] in COUNTED:
            ops.append(Update(f"ACOUNT#{self.stream}", body["action"], {"add": {"n": 1}}))
        return ops, {"n": seq, **body, "hash": digest}

    def count_of(self, action):
        item = self.table.get(f"ACOUNT#{self.stream}", action)
        return item["n"] if item else 0

    def append(self, actor, action, kind="", record_id="", evaluation="", detail=None):
        """Append on its own (no other change in the same transaction). Returns the entry."""
        return run_tx(self.table, lambda: self.ops(actor, action, kind, record_id, evaluation, detail))

    def rows(self, limit=100, kind=None, record_id=None):
        """Newest first, like ApprovalStore.audit_rows."""
        out = []
        for item in self.table.query(f"AUDIT#{self.stream}", forward=False):
            body = json.loads(item["body"])
            if kind and body["kind"] != kind or record_id and body["record_id"] != record_id:
                continue
            out.append({"n": item["seq"], **body, "hash": item["hash"]})
            if len(out) >= limit:
                break
        return out

    def verify(self):
        """(True, count) when every entry's hash matches its content and its predecessor, else (False, first_bad_seq)."""
        prev, count = "", 0
        for item in self.table.query(f"AUDIT#{self.stream}", forward=True):
            count += 1
            if item["seq"] != count or item["prev"] != prev or item["hash"] != sha(prev, item["body"]):
                return False, count
            prev = item["hash"]
        head = self.head()
        if head["seq"] != count or head["hash"] != prev:
            return False, count + 1       # entries were removed from the end (or the head was altered)
        return True, count
