"""AWS Lambda: audit the persisted demonstration board (stock conservation and delivery lifecycle), and record the verdict in DynamoDB.

This is the application's own business rule, not a placeholder. `invariants.check` is the same function that refuses every write that would break
the inventory rules (quantities are whole and never negative, picked = delivered + in transit + returned, custody agrees with status, one active
delivery per volunteer, shared pickups and deliveries point at each other). Here it is run, inside AWS Lambda, over the board as DynamoDB actually
holds it (HEAD record -> chunks -> SHA-256 -> board), together with the stock ledger of `plan.numbers`. The verdict is written back to DynamoDB as
an AUDIT record, so it survives the invocation and the Duty Officer's screen can show who ran it, on which stored revision, and what it found.

Invoked by the application (`POST /api/aws/audit`, Duty Officer only) through the AWS SDK; it can also be invoked from the console or the CLI.

Safety. The function reads ONLY the board key `demo`, writes ONLY `AUDIT#demo` items, and its IAM role is limited to exactly that (see
infra/aws/demo/template.yaml). It never changes the board. It refuses any other board name, so it cannot be pointed at a live record.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
BOARD = "demo"
AUDIT_PK = "AUDIT#demo"
AUDIT_TTL_DAYS = 30
MAX_PROBLEMS = 20

_TABLE = None


def _table():
    """One DynamoTable per warm instance. TABLE_NAME comes from the template; DDB_ENDPOINT_URL exists only for `sam local invoke` against DynamoDB Local."""
    global _TABLE
    if _TABLE is None:
        from aws.tables import DynamoTable
        _TABLE = DynamoTable(os.environ["TABLE_NAME"], region=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION"),
                             endpoint=os.environ.get("DDB_ENDPOINT_URL") or None)
    return _TABLE


def audit(table, board=BOARD, now=None, clock=time.time, caller="aws-lambda"):
    """Read the stored board, check it, record the verdict. Returns the verdict (the same dict that is stored, without the key fields)."""
    if board != BOARD:
        raise ValueError(f"This function audits the demonstration board '{BOARD}' only.")
    import invariants
    import plan
    from aws import common
    from aws.board_store import BoardCorrupt, DynamoBoardStore

    store = DynamoBoardStore(table, board=board, clock=clock)
    head = store._head()
    if not head:
        raise LookupError("There is no stored board to audit yet.")
    try:
        doc = store.get()                      # verifies the SHA-256 of the stored bytes
        integrity = True
    except BoardCorrupt:
        doc, integrity = None, False
    problems = invariants.check(doc) if doc else ["the stored board failed its SHA-256 integrity check"]
    now = now or datetime.now(IST)
    hubs, sites = plan.numbers(doc, now) if doc else ({}, {})
    totals = {
        "collection_points": len(hubs), "shelters": len(sites),
        "blankets_in_stock": sum(h["quantity"] for h in hubs.values()),
        "blankets_reserved_for_pickup": sum(h["committed"] for h in hubs.values()),
        "blankets_free": sum(h["free"] for h in hubs.values() if h["free"] is not None),
        "blankets_requested": sum(s["quantity"] for s in sites.values()),
        "open_pickups": sum(1 for p in (doc or {}).get("pickups", {}).values() if p.get("status") == "open"),
        "active_deliveries": len((doc or {}).get("trips", {})),
    }
    verdict = {"ok": integrity and not problems, "revision": head["ver"], "integrity_sha256": integrity, "problems": problems[:MAX_PROBLEMS],
               "problem_count": len(problems), "totals": totals, "checked_by": caller, "checked_at": now.isoformat(timespec="seconds"),
               "data": "SIMULATED relief data"}
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock()))
    table.put({"pk": AUDIT_PK, "sk": f"{stamp}#{common.new_id('A', 3)}", "body": json.dumps(verdict), "revision": head["ver"], "ok": verdict["ok"],
               "ttl": int(clock()) + AUDIT_TTL_DAYS * 86400})
    return verdict


def last(table, count=5):
    """The most recent verdicts, newest first (what the Duty Officer's screen lists)."""
    return [json.loads(r["body"]) | {"recorded": r["sk"].split("#")[0]} for r in table.query(AUDIT_PK, forward=False, limit=count)]


def handler(event, context):
    """Lambda entry point. `event` may be empty. Returns the verdict as JSON-serialisable data."""
    return audit(_table(), BOARD, caller="aws-lambda:" + (getattr(context, "function_name", "") or "local"))
