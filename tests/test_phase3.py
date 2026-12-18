"""Phase 3 checks: concurrency, idempotency, lifecycle rules and recovery.

Four tiers, reported separately and never merged:

1. STORAGE-LEVEL concurrency: real SQLite files in a temp folder, threads held
   at a barrier so they read the same revision, then race the conditional write.
2. PROTOCOL-LEVEL (execute() retries, receipts, reason codes): the business
   rules are replaced by a probe that holds one abstract token. This proves the
   write path, not the inventory rules, and creates no stock, requests,
   volunteers or deliveries.
3. RULE-LEVEL: pure functions (transition table, quantity guards, invariant
   checker) on minimal in-memory structures that never reach a store. These are
   not business verification.
4. BUSINESS-LEVEL (B, C, G, I-Q): run only against authorised records via
   WARMLINK_AUTHORISED_RECORDS and tools/verify_authorised.py. Without records
   they are SKIPPED as pending, never passed.

Every store is a temporary file. live-counts.sqlite is never opened.
"""

import json
import os
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tools"))

import plan  # noqa: E402
import service  # noqa: E402
from feeds import IST  # noqa: E402
from invariants import check  # noqa: E402
from operations import DELIVERY_STATES, derive  # noqa: E402
from plan import (ALLOWED, FINAL, STATUSES, TRANSITIONS, Conflict, allowed, expiry_report,  # noqa: E402
                  initial, move, remaining, view, whole)
from service import RECEIPT_LIMIT, SQLiteStore, execute, sync  # noqa: E402

PENDING = ("PENDING (business-level): needs authorised operational records. Set WARMLINK_AUTHORISED_RECORDS to a "
           "JSON file of team-approved commands; see tools/verify_authorised.py. No records are invented.")
FIX = ROOT / "tests" / "fixtures"


def later(**delta):
    return (datetime.now(IST) + timedelta(**(delta or {"days": 1}))).strftime("%Y-%m-%dT%H:%M")


class GateStore(SQLiteStore):
    """First read in each armed thread waits at a barrier: every writer reads the same revision."""

    def __init__(self, path):
        super().__init__(path)
        self.gate = None
        self.local = threading.local()
        self.lost = 0  # conditional writes refused because another writer committed first
        self.lock = threading.Lock()

    def get(self):
        doc = super().get()
        if self.gate and getattr(self.local, "armed", False):
            self.local.armed = False
            self.gate.wait(timeout=15)
        return doc

    def save(self, doc, expected):
        ok = super().save(doc, expected)
        if not ok:
            with self.lock:
                self.lost += 1
        return ok


def temp(test, cls=SQLiteStore):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return cls(Path(folder.name) / "phase3.sqlite"), Path(folder.name)


def race(store, commands):
    store.gate = threading.Barrier(len(commands))
    out = [None] * len(commands)

    def worker(i):
        store.local.armed = True
        out[i] = execute(store, commands[i])

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(commands))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    store.gate = None
    return out


def probe_apply(doc, req):
    """Stand-in for plan.apply: keeps the real revision rules, holds one abstract
    token instead of inventory. Exclusive like a claim, so races are observable."""
    rebase = type(req.get("pickup_rev")) is int
    if not rebase and doc["version"] != req["version"]:
        raise Conflict("Board updated by another action.", "stale_revision")
    plan.label(req["by"])
    if req.get("hold"):
        holder = doc.get("probe")
        if holder:
            raise Conflict("Another volunteer claimed this pickup first.",
                           "already_yours" if holder == req["by"] else "pickup_claimed")
        doc["probe"] = req["by"]
    doc["_event"] = {"kind": "probe"}
    return f"probe {req.get('n', '')}".strip()


def cmd(store, **fields):
    return {"id": uuid.uuid4().hex, "version": store.get()["version"], "action": "claim", "by": "T-01",
            "confirmed": True, **fields}


# =========================================================== 1. storage level
class StorageConcurrency(unittest.TestCase):
    """A. Simultaneous writes to the same revision: exactly one conditional write wins."""

    def test_A_eight_writers_one_revision(self):
        store, _ = temp(self)
        old = store.get()
        gate = threading.Barrier(8)
        results = []
        lock = threading.Lock()

        def commit():
            gate.wait(timeout=10)
            ok = store.save({**old, "version": old["version"] + 1}, old["version"])
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=commit) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(sorted(results), [False] * 7 + [True])
        self.assertEqual(store.get()["version"], 1)

    def test_conflict_log_is_separate_from_the_board(self):
        store, folder = temp(self)
        out = execute(store, cmd(store, pickup="PK-NOPE", driver="V-1"))
        self.assertEqual((out["code"], out["reason"]), (409, "not_found"))
        self.assertEqual(store.get(), initial())  # the board revision did not move
        with closing(__import__("sqlite3").connect(folder / "phase3.sqlite")) as db:
            rows = db.execute("SELECT body FROM write_conflicts").fetchall()
        self.assertEqual(json.loads(rows[0][0])["reason"], "not_found")
        self.assertEqual(execute(store, {})["state"]["conflicts"][0]["pickup"], "PK-NOPE")


# =========================================================== 2. protocol level
@mock.patch.object(service, "apply", probe_apply)
class ProtocolConcurrency(unittest.TestCase):
    """execute(): conditional write, retry and re-validation, receipts. No inventory involved."""

    def setUp(self):
        self.store, _ = temp(self, GateStore)

    def test_B_protocol_many_claims_one_token(self):
        commands = [cmd(self.store, hold=True, pickup_rev=1, by=f"V-{i}") for i in range(6)]
        out = race(self.store, commands)
        codes = sorted(r["code"] for r in out)
        self.assertEqual(codes, [200] + [409] * 5, [r["message"] for r in out])
        self.assertEqual({r["reason"] for r in out if r["code"] == 409}, {"pickup_claimed"})
        # Evidence of a real race: all six read revision 0, so five conditional writes were refused
        # and re-validated against revision 1.
        self.assertEqual(self.store.lost, 5)
        print(f"\n[evidence] B-protocol: 6 writers on revision 0 -> 1 commit, {self.store.lost} conditional writes "
              f"refused, losers' reasons {sorted(r['reason'] for r in out if r['code'] == 409)}", file=sys.stderr)
        doc = self.store.get()
        self.assertEqual(doc["version"], 1)  # applied exactly once
        self.assertEqual(len(doc["receipts"]), 1)
        # Every interface converges: each loser's reply already carries the winner's revision.
        self.assertTrue(all(r["state"]["version"] == 1 for r in out))

    def test_C_protocol_two_volunteers(self):
        out = race(self.store, [cmd(self.store, hold=True, pickup_rev=1, by="V-A"),
                                cmd(self.store, hold=True, pickup_rev=1, by="V-B")])
        self.assertEqual(sorted(r["code"] for r in out), [200, 409])
        loser = next(r for r in out if r["code"] == 409)
        self.assertEqual(loser["reason"], "pickup_claimed")
        self.assertIn("claimed this pickup first", loser["message"])

    def test_unrelated_revision_is_rebased_not_rejected(self):
        # A record-revision command survives an unrelated board change; a board-revision one does not.
        first = cmd(self.store)
        self.assertEqual(execute(self.store, first)["code"], 200)
        stale_board = {**cmd(self.store), "version": 0, "id": uuid.uuid4().hex}
        self.assertEqual(execute(self.store, stale_board)["reason"], "stale_revision")
        rebased = {**cmd(self.store, pickup_rev=3), "version": 0}
        self.assertEqual(execute(self.store, rebased)["code"], 200)

    def test_D_duplicate_request_id_applies_once(self):
        c = cmd(self.store, n=1)
        self.assertEqual(execute(self.store, c)["code"], 200)
        again = execute(self.store, c)
        self.assertEqual((again["code"], again["reason"]), (200, "duplicate"))
        self.assertTrue(again["message"].startswith("Already processed"))
        self.assertEqual(self.store.get()["version"], 1)

    def test_D_double_click_race_same_id(self):
        c = cmd(self.store, hold=True, pickup_rev=1)
        out = race(self.store, [dict(c), dict(c), dict(c)])
        self.assertTrue(all(r["code"] == 200 for r in out))
        self.assertEqual(sorted(r["reason"] for r in out), ["duplicate", "duplicate", "ok"])
        self.assertEqual(self.store.get()["version"], 1)

    def test_E_same_id_different_payload_rejected(self):
        c = cmd(self.store, n=1)
        execute(self.store, c)
        changed = {**c, "n": 2}
        out = execute(self.store, changed)
        self.assertEqual((out["code"], out["reason"]), (409, "request_id_reused"))
        self.assertEqual(self.store.get()["version"], 1)

    def test_F_lost_response_then_safe_retry(self):
        c = cmd(self.store, n=7)
        execute(self.store, c)  # committed; the reply is "lost"
        probe = execute(self.store, cmd(self.store, action="status", request=c["id"]))
        self.assertEqual(probe["reason"], "committed")
        self.assertEqual(probe["state"]["version"], 1)  # the status check wrote nothing
        retry = execute(self.store, dict(c))
        self.assertEqual(retry["reason"], "duplicate")
        self.assertEqual(self.store.get()["version"], 1)
        unknown = execute(self.store, cmd(self.store, action="status", request=uuid.uuid4().hex))
        self.assertEqual(unknown["reason"], "not_found")

    def test_F_replay_after_receipt_retention_still_rejected(self):
        c = cmd(self.store, n=0)
        execute(self.store, c)
        for i in range(RECEIPT_LIMIT + 1):
            execute(self.store, cmd(self.store, n=i + 1))
        self.assertNotIn(c["id"], [r[0] for r in self.store.get()["receipts"]])
        out = execute(self.store, c)  # receipt evicted: the old board revision still blocks it
        self.assertEqual((out["code"], out["reason"]), (409, "stale_revision"))

    def test_R_public_refresh_during_operational_write(self):
        import gzip
        now = datetime(2026, 12, 17, 14, 10, tzinfo=IST)

        def getter(key, _):
            if key == "shelter":
                with gzip.open(FIX / "dusib_2026-12-17_window.html.gz", "rt", encoding="utf-8") as fh:
                    return fh.read()
            return (FIX / "open_meteo_2026-12-17T1400.json").read_text(encoding="utf-8")

        gate = threading.Barrier(2)
        out = {}

        def public():
            gate.wait(timeout=10)
            out["sync"] = sync(self.store, getter, now)

        def write():
            gate.wait(timeout=10)
            out["cmd"] = execute(self.store, cmd(self.store, n=1))

        threads = [threading.Thread(target=public), threading.Thread(target=write)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertIn("Refreshed", out["sync"])
        self.assertEqual(out["cmd"]["code"], 200)
        doc = self.store.get()
        self.assertEqual(doc["version"], 1)  # the refresh never touches the board revision
        self.assertNotIn("feeds", doc)
        self.assertEqual(self.store.get_public("delhi:shelter")["value"]["latest_night"] is not None, True)


# =========================================================== 3. rule level
def bare(state, status, qty=4, delivered=0, returned=0):
    """Minimal lifecycle structure for pure rule checks. Never stored."""
    return {"id": "DL-RULE", "state": state, "status": status, "qty": qty, "delivered": delivered,
            "returned": returned, "rev": 0, "hub": "h", "site": "s", "events": []}


class LifecycleRules(unittest.TestCase):
    """H. Invalid transitions are rejected by the backend rules themselves."""

    def test_table_is_closed_and_final_states_are_terminal(self):
        self.assertEqual(set(TRANSITIONS), set(STATUSES))
        for frm, tos in TRANSITIONS.items():
            self.assertTrue(tos <= set(STATUSES), frm)
        for s in FINAL:
            self.assertEqual(TRANSITIONS[s], set())
        for action, phases in ALLOWED.items():
            for p in phases:
                self.assertIn(p.split("/")[0], STATUSES, action)

    def test_H_invalid_transitions(self):
        cases = [
            ("receive", bare("reserved", "RESERVED")),  # completing before pickup
            ("pick", bare("moving", "IN_TRANSIT")),  # collecting twice
            ("cancel", bare("moving", "IN_TRANSIT")),  # cancelling after pickup
            ("cancel", bare("moving", "PARTIALLY_DELIVERED", delivered=1)),
            ("return", bare("reserved", "RESERVED")),  # returning before pickup
            ("redirect", bare("reserved", "RESERVED")),
            ("receive", bare("returning", "RETURN_PENDING")),
            ("pick", bare("reserved", "RECONCILIATION_REQUIRED")),  # pickup blocked during reconciliation
            ("return_start", bare("returning", "RETURN_PENDING")),
        ]
        for action, t in cases:
            with self.subTest(action=action, status=t["status"]):
                with self.assertRaises(Conflict) as ctx:
                    allowed(action, t)
                self.assertEqual(ctx.exception.reason, "invalid_transition")
        for final in FINAL:  # cancelling or completing a closed delivery
            with self.assertRaises(Conflict):
                move(bare("moving", final), "CANCELLED", "t", "T-01", "x")

    def test_valid_steps_and_custody_preserved_on_exception(self):
        t = bare("moving", "IN_TRANSIT")
        move(t, "RECONCILIATION_REQUIRED", "t", "T-01", "demand reduced")
        self.assertEqual((t["state"], t["status"], t["rev"]), ("moving", "RECONCILIATION_REQUIRED", 1))
        allowed("receive", t)
        allowed("redirect", t)
        allowed("return_start", t)
        self.assertEqual(t["events"][-1]["from"], "IN_TRANSIT")

    def test_quantity_guards(self):
        """G/M/P guard: whole numbers only, never above what remains."""
        for bad in (-1, 0, 2.0, "2", True, None, 5):
            with self.subTest(bad=bad), self.assertRaises(Conflict):
                whole(bad, 1, 4)
        self.assertEqual(whole(4, 1, 4), 4)

    def test_Q_conservation_arithmetic(self):
        t = bare("moving", "PARTIALLY_DELIVERED", qty=10, delivered=3, returned=2)
        self.assertEqual(remaining(t), 5)
        self.assertEqual(t["qty"], t["delivered"] + remaining(t) + t["returned"])

    def test_states_documented(self):
        mapped = {v["status"] for v in DELIVERY_STATES.values()}
        self.assertTrue(set(STATUSES) <= mapped)


class InvariantChecker(unittest.TestCase):
    """Q. The pre-write checker rejects structures that break inventory rules."""

    def board(self, **trips):
        doc = initial()
        doc["trips"] = trips
        return doc

    def test_rejects_broken_structures(self):
        cases = {
            "over-delivered": self.board(v=bare("moving", "PARTIALLY_DELIVERED", qty=3, delivered=2, returned=2)),
            "float qty": self.board(v=bare("moving", "IN_TRANSIT", qty=2.0)),
            "bool qty": self.board(v=bare("moving", "IN_TRANSIT", qty=True)),
            "delivered before pickup": self.board(v=bare("reserved", "RESERVED", delivered=1)),
            "custody mismatch": self.board(v=bare("reserved", "IN_TRANSIT")),
            "final but active": self.board(v=bare("moving", "DELIVERED")),
            "duplicate delivery": self.board(a=bare("moving", "IN_TRANSIT"), b=bare("moving", "IN_TRANSIT")),
            "dangling pickup": self.board(v={**bare("reserved", "RESERVED"), "pickup": "PK-X"}),
            "nothing left but open": self.board(v=bare("moving", "PARTIALLY_DELIVERED", qty=2, delivered=2)),
        }
        neg = initial()
        neg["hubs"] = {"h": {"quantity": -1}}
        cases["negative on-hand"] = neg
        for name, doc in cases.items():
            with self.subTest(name=name):
                self.assertTrue(check(doc), name)
        self.assertEqual(check(initial()), [])


# =========================================================== empty-board rejections
class EmptyBoardRejections(unittest.TestCase):
    """New commands with missing or invalid fields change nothing and say why."""

    def setUp(self):
        self.store, _ = temp(self)

    def rejected(self, why=None, code=409, **fields):
        out = execute(self.store, cmd(self.store, **fields))
        self.assertEqual(out["code"], code, out["message"])
        if why:
            self.assertEqual(out["reason"], why, out["message"])
        self.assertEqual(self.store.get(), initial())
        return out

    def test_claim_and_pickup_need_existing_records(self):
        self.rejected("not_found", action="claim", pickup="PK-MISSING", driver="V-1", pickup_rev=1)
        self.rejected("not_found", action="pickup", hub="none", site="none", quantity=1,
                      pickup_by=later(hours=1), deliver_by=later(hours=2))
        for action in ("pickup_cancel", "reopen"):
            self.rejected("not_found", action=action, pickup="PK-MISSING", reason="x")
        self.rejected("not_found", action="unavailable", driver="V-1")

    def test_lifecycle_by_delivery_id(self):
        for action in ("cancel", "adjust", "review", "pick", "receive", "redirect", "return_start", "return"):
            with self.subTest(action=action):
                self.rejected("not_found", action=action, delivery="DL-MISSING", delivery_rev=0)
        self.rejected("not_found", action="receive", delivery="drop table", delivery_rev=0)

    def test_availability_validation(self):
        for cap in (0, -1, "5", 2.5, True, None):
            with self.subTest(capacity=cap):
                self.rejected(action="available", driver="V-1", quantity=cap, until=later())
        past = (datetime.now(IST) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
        self.rejected(action="available", driver="V-1", quantity=5, until=past)
        self.rejected(action="available", driver="98765 43210", quantity=5, until=later())

    def test_pickup_quantity_validation(self):
        for q in (0, -3, 1.5, "4", False):
            with self.subTest(quantity=q):
                self.rejected("quantity", action="pickup", hub="x", site="y", quantity=q,
                              pickup_by=later(hours=1), deliver_by=later(hours=2))

    def test_stale_board_revision_reason(self):
        self.rejected("stale_revision", **{"action": "pickup", "version": 5})

    def test_status_check_is_read_only(self):
        out = execute(self.store, cmd(self.store, action="status", request="abcdefgh12"))
        self.assertEqual((out["code"], out["reason"]), (200, "not_found"))
        self.assertEqual(self.store.get(), initial())


class LegacyAndScheduler(unittest.TestCase):
    def test_phase2_board_reads_with_new_containers(self):
        legacy = {k: v for k, v in initial().items() if k not in ("pickups", "volunteers")}
        state = service.board_state(json.loads(json.dumps(legacy)))
        self.assertEqual((state["pickups"], state["volunteers"]), ({}, {}))
        t = state["ops"]["totals"]
        for k in ("active_reservations", "expired_reservations", "partial_deliveries", "return_pending", "open_pickups"):
            self.assertEqual(t[k], 0, k)
        self.assertIsNone(t["returned_qty"])
        self.assertEqual(state["ops"]["actions"][0]["kind"], "missing_inventory")

    def test_scheduled_run_reports_and_never_writes(self):
        store, _ = temp(self)
        previous, service._store = service._store, store
        try:
            with mock.patch.object(service, "sync", return_value="Public sources already up to date"):
                out = service.handler({"scheduled": True}, None)
        finally:
            service._store = previous
        self.assertEqual(out["expiry_review"], [])
        self.assertEqual(store.get(), initial())
        self.assertEqual(expiry_report(initial()), [])

    def test_template_keeps_one_schedule(self):
        text = (ROOT / "template.yaml").read_text(encoding="utf-8")
        self.assertEqual(text.count("ScheduleV2"), 1)
        self.assertIn("dynamodb:UpdateItem", text)


class FakeDynamo:
    """In-memory stand-in honouring only the conditions DynamoStore uses. Not DynamoDB."""

    class exceptions:
        class ConditionalCheckFailedException(Exception):
            pass

    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def get_item(self, TableName, Key, ConsistentRead):
        item = self.items.get(Key["pk"]["S"])
        return {"Item": item} if item else {}

    def put_item(self, TableName, Item, ConditionExpression, ExpressionAttributeValues):
        with self.lock:
            cur = self.items.get(Item["pk"]["S"])
            if ConditionExpression.endswith("ver = :old") and cur is not None:
                if cur["ver"]["N"] != ExpressionAttributeValues[":old"]["N"]:
                    raise self.exceptions.ConditionalCheckFailedException()
            elif ConditionExpression == "ver = :old" and cur is None:
                raise self.exceptions.ConditionalCheckFailedException()
            self.items[Item["pk"]["S"]] = Item

    def update_item(self, TableName, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues):
        assert "list_append" in UpdateExpression and "size(entries)" in ConditionExpression
        with self.lock:
            cur = self.items.setdefault(Key["pk"]["S"], {"pk": Key["pk"], "entries": {"L": []}})
            if len(cur["entries"]["L"]) >= int(ExpressionAttributeValues[":cap"]["N"]):
                raise self.exceptions.ConditionalCheckFailedException()
            cur["entries"]["L"] += ExpressionAttributeValues[":new"]["L"]


class DynamoCodePath(unittest.TestCase):
    """Exercises DynamoStore's conditional-write code with an emulator. This is NOT
    a DynamoDB or DynamoDB Local verification (boto3 and DynamoDB Local are absent)."""

    def store(self):
        s = service.DynamoStore.__new__(service.DynamoStore)
        s.ddb, s.table, s.name = FakeDynamo(), "check", "emulated"
        s.key = {"pk": {"S": "WARM#live-counts-v2"}}
        return s

    def test_conditional_put_one_winner(self):
        s = self.store()
        doc = s.get()
        self.assertTrue(s.save({**doc, "version": 1}, 0))
        self.assertFalse(s.save({**doc, "version": 1}, 0))

    def test_conflict_log_appends(self):
        s = self.store()
        out = execute(s, {"id": uuid.uuid4().hex, "version": 0, "action": "claim", "pickup": "PK-NONE",
                          "driver": "V-1", "by": "T-01", "confirmed": True})
        self.assertEqual(out["reason"], "not_found")
        self.assertEqual(out["state"]["conflicts"][0]["reason"], "not_found")


# =========================================================== 4. business level
class AuthorisedBusinessScenarios(unittest.TestCase):
    """B, C, G, I-Q on a temporary copy of authorised records. Pending without them."""

    def run_scenario(self, key):
        src = os.environ.get("WARMLINK_AUTHORISED_RECORDS")
        if not src:
            self.skipTest(PENDING)
        import verify_authorised as v
        records = v.load(src)
        try:
            v.run_one(records, key)
        except v.Pending as e:
            self.skipTest(f"PENDING: {e}")

    def test_B_multiple_claims_one_pickup(self):
        self.run_scenario("B")

    def test_C_two_volunteers_compete(self):
        self.run_scenario("C")

    def test_G_insufficient_inventory(self):
        self.run_scenario("G")

    def test_I_cancellation(self):
        self.run_scenario("I")

    def test_J_expiry(self):
        self.run_scenario("J")

    def test_K_full_receipt(self):
        self.run_scenario("K")

    def test_L_partial_receipt(self):
        self.run_scenario("L")

    def test_M_repeated_partial_receipt(self):
        self.run_scenario("M")

    def test_N_demand_change_before_pickup(self):
        self.run_scenario("N")

    def test_O_demand_change_after_pickup(self):
        self.run_scenario("O")

    def test_P_return_and_recount(self):
        self.run_scenario("P")


if __name__ == "__main__":
    unittest.main()
