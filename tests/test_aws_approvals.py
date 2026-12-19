"""Phase 5C: DynamoApprovalStore. MOCK TESTS (MemoryTable stand-in; nothing here touches AWS).

Parity: the same operations run against the SQLite ApprovalStore and the DynamoDB one and the results are compared. Concurrency: simultaneous
callers race for one-time resources (enrolment code, one-time code, organisation name, open dispute) and exactly one may win.
"""

import inspect
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import approvals as A  # noqa: E402
from aws import approvals_repo as R  # noqa: E402
from aws import tables as T  # noqa: E402
from aws.audit import AuditLog  # noqa: E402
from feeds import IST  # noqa: E402

START = datetime(2026, 12, 18, 11, 0, tzinfo=IST)


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


def verdict(kind="supplier_registration", rid="ACC-1", decision="auto_approved", urgent=False):
    return {"kind": kind, "record_id": rid, "subject": "Test subject", "time": "2026-12-18T11:00:00+05:30", "validation": "valid", "eligibility": "eligible",
            "risks": [], "rules": [{"id": "S1", "passed": True}], "rule_outcome": "all_passed", "decision": decision, "urgent": urgent,
            "explanation": ["ok"], "next_action": "none"}


def race(n, fn, table=None):
    """Run fn(i) in n threads at once. With `table`, every thread's FIRST write waits until all n have reached it, so all n have read the same
    state and then try to write: the lost-update interleaving, forced instead of hoped for. Retries after that first write are not held."""
    gate, out = threading.Barrier(n), [None] * n
    seen = threading.local()
    if table is not None:
        def hold(op):
            if not getattr(seen, "held", False):
                seen.held = True
                try:
                    forced.wait(5)
                except threading.BrokenBarrierError:
                    pass
        forced = threading.Barrier(n)
        table.before_write = hold

    def go(i):
        gate.wait(10)
        try:
            out[i] = ("ok", fn(i))
        except Exception as exc:
            out[i] = ("err", exc)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    if table is not None:
        table.before_write = None
    return out


class Both(unittest.TestCase):
    """Every test starts with the same two stores: SQLite and DynamoDB mock, one clock, one secret."""

    def setUp(self):
        self.clock = Clock()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.sql = A.ApprovalStore(Path(self.dir.name) / "approvals.sqlite", clock=self.clock)
        with self.sql.tx() as db:
            db.execute("UPDATE meta SET value=? WHERE key='secret'", ("f" * 64,))
        self.table = T.MemoryTable()
        self.ddb = R.DynamoApprovalStore(self.table, clock=self.clock, secret="f" * 64)
        self.stores = (self.sql, self.ddb)


class Coverage(unittest.TestCase):
    def test_every_sqlite_method_is_ported_or_explicitly_listed_as_not(self):
        public = {n for n, f in inspect.getmembers(A.ApprovalStore, inspect.isfunction) if not n.startswith("_")}
        plumbing = {"tx", "read", "one", "wipe", "stock_hubs"}
        not_ported = public - set(R.PORTED) - plumbing
        self.assertEqual(not_ported, set(), "ApprovalStore methods that are neither ported nor listed as plumbing")
        ported = {n for n, f in inspect.getmembers(R.DynamoApprovalStore, inspect.isfunction) if not n.startswith("_")}
        self.assertEqual(set(R.PORTED) - ported, set())

    def test_ported_methods_have_the_same_parameters(self):
        for name in R.PORTED:
            a = [p for p in inspect.signature(getattr(A.ApprovalStore, name)).parameters if p != "db"]
            b = [p for p in inspect.signature(getattr(R.DynamoApprovalStore, name)).parameters if p != "db"]
            self.assertEqual(a, b, name)


class Parity(Both):
    def both(self, fn):
        return [fn(s) for s in self.stores]

    def test_one_time_codes_behave_identically(self):
        rows = self.both(lambda s: s.otp_ensure("T-1", "handover"))
        self.assertEqual(self.sql.otp_code(rows[0]).__len__(), 6)
        # same secret, but nonces are random, so compare behaviour rather than the code text
        for s in self.stores:
            row = s.otp_current("T-1", "handover")
            code = s.otp_code(row)
            self.assertEqual(s.otp_check("T-1", "handover", "x")[0], "wrong")
            self.assertEqual(s.otp_check("T-1", "handover", code)[0], "ok")
            for _ in range(3):
                s.otp_check("T-1", "handover", "000000x")
            self.assertEqual(s.otp_check("T-1", "handover", "bad")[0], "locked")          # the fifth wrong code locks it
            self.assertEqual(s.otp_check("T-1", "handover", code)[0], "locked")           # even the right code is refused afterwards
            fresh = s.otp_rotate("T-1", "handover", reason="officer reissue")
            self.assertEqual(fresh["seq"], 2)
            self.assertEqual(s.otp_check("T-1", "handover", code)[0], "wrong", "the superseded code never works again")
            new_code = s.otp_code(fresh)
            self.assertTrue(s.otp_claim(fresh["id"], "A"))
            self.assertFalse(s.otp_claim(fresh["id"], "B"), "a code is taken by one request at a time")
            s.otp_release(fresh["id"])
            self.assertTrue(s.otp_claim(fresh["id"], "B"))
            self.assertTrue(s.otp_spend(fresh["id"], "B", 12, {"done": True}))
            self.assertFalse(s.otp_spend(fresh["id"], "B", 12, {"done": True}), "spent once")
            self.assertEqual(s.otp_replay("T-1", "handover", new_code, "B", 12), ("replay", {"done": True}))
            self.assertEqual(s.otp_replay("T-1", "handover", new_code, "C", 12)[0], "used")
            self.assertEqual(s.otp_replay("T-1", "handover", new_code, "B", 13)[0], "used")
            self.assertEqual(s.otp_replay("T-1", "handover", "123456", "B", 12), (None, None))
            self.assertEqual(s.otp_check("T-1", "handover", new_code)[0], "used")

    def test_an_expired_claim_can_be_taken_over_and_an_expired_code_is_refused(self):
        for s in self.stores:
            row = s.otp_ensure("T-2", "receipt")
            self.assertTrue(s.otp_claim(row["id"], "A"))
            self.clock.advance(seconds=A.CLAIM_SECONDS + 1)
            self.assertTrue(s.otp_claim(row["id"], "B"), "a claim left by a dead request is released after the claim window")
            self.clock.advance(hours=13)
            self.assertEqual(s.otp_check("T-2", "receipt", s.otp_code(row))[0], "expired")
            self.clock.now = START

    def test_evaluations_current_pointer_history_and_review(self):
        for s in self.stores:
            first = s.record(verdict(), extra={"x": 1})
            second = s.record(verdict(decision="needs_review"))
            self.assertEqual((first["id"], second["id"]), ("EV-000001", "EV-000002"))
            self.assertEqual(s.current("supplier_registration", "ACC-1")["id"], "EV-000002")
            self.assertFalse(s.evaluation("EV-000001")["current"])
            self.assertEqual([e["id"] for e in s.history_of("supplier_registration", "ACC-1")], ["EV-000001", "EV-000002"])
            self.assertEqual(s.evaluation("EV-000001")["extra"], {"x": 1})
            with self.assertRaises(A.Refused):
                s.set_review("EV-000002", "overridden", "OFF-1", "override", "no")
            r = s.set_review("EV-000002", "overridden", "OFF-1", "override", "Checked the paperwork by hand")
            self.assertEqual((r["state"], r["review"]["previous_state"]), ("overridden", "active"))
            s.record(verdict(rid="ACC-2", urgent=True, decision="needs_review"))
            self.assertEqual([e["id"] for e in s.evaluations(urgent=True)], ["EV-000003"])
            self.assertEqual(s.counts()["by_decision"], {"needs_review": 2})
            self.assertEqual(s.counts()["overridden"], 1)
            self.assertEqual(s.run_counts()["evaluations"], 3)

    def test_the_audit_trail_has_the_same_events_in_the_same_order(self):
        for s in self.stores:
            s.record(verdict())
            s.audit("OFF-1", "something", "kind", "R-1", "", {"a": 1})
        sql = [(r["actor"], r["action"], r["kind"], r["record_id"]) for r in reversed(self.sql.audit_rows())]
        ddb = [(r["actor"], r["action"], r["kind"], r["record_id"]) for r in reversed(self.ddb.audit_rows())]
        self.assertEqual(sql, ddb)

    def test_organisations_and_enrolment_codes(self):
        for s in self.stores:
            org = s.add_org("Weavers Trust", "ngo", "REG-123", "Checked the registry entry in person", "OFF-1")
            with self.assertRaises(A.Refused) as dup:
                s.add_org("  weavers   TRUST ", "ngo", "REG-123", "Checked the registry entry in person", "OFF-1")
            self.assertEqual((dup.exception.reason, dup.exception.status), ("exists", 409))
            enrol = s.create_enrolment(org["id"], "OFF-1")
            self.assertEqual(s.enrolment_state(enrol["token"])[0], "valid")
            self.assertEqual(s.enrolment_state("ENR-NOPE")[0], "invalid")
            self.assertTrue(s.spend_enrolment(enrol["token"], "ACC-9"))
            self.assertFalse(s.spend_enrolment(enrol["token"], "ACC-10"))
            self.assertEqual(s.enrolment_state(enrol["token"])[0], "used")
            self.assertEqual(s.org_of("ACC-9")["id"], org["id"])
            self.assertEqual(s.orgs()[0]["accounts"], 1)
            second = s.create_enrolment(org["id"], "OFF-1")
            s.revoke_org(org["id"], "OFF-1", "No longer verified")
            self.assertEqual(s.enrolment_state(second["token"])[0], "org_revoked")
            self.assertFalse(s.spend_enrolment(second["token"], "ACC-11"))
            with self.assertRaises(A.Refused):
                s.create_enrolment(org["id"], "OFF-1")

    def test_disputes_one_open_per_delivery(self):
        for s in self.stores:
            did = s.dispute_open("T-9", "receipt", "ACC-1", "shelter", "Only half the blankets arrived")
            with self.assertRaises(A.Refused):
                s.dispute_open("T-9", "receipt", "ACC-2", "supplier", "Different complaint here")
            self.assertEqual(s.dispute_for("T-9")["id"], did)
            s.dispute_resolve(did, "OFF-1", "Recounted and corrected the figures")
            self.assertIsNone(s.dispute_for("T-9"))
            self.assertEqual(s.disputes(), [])
            s.dispute_open("T-9", "receipt", "ACC-2", "supplier", "A new problem after the first was closed")

    def test_contact_codes_rate_limit_and_lock(self):
        for s in self.stores:
            code, row = s.contact_issue("ACC-3", "email", True)
            self.assertEqual(len(code), 6)
            for i in range(4):
                with self.assertRaises(A.Refused) as e:
                    s.contact_verify("ACC-3", "bad")
                self.assertEqual(e.exception.reason, "wrong_code")
            self.assertTrue(s.contact_verify("ACC-3", code))
            with self.assertRaises(A.Refused) as e:
                s.contact_verify("ACC-3", code)
            self.assertEqual(e.exception.reason, "no_code")
            for _ in range(A.CONTACT_SENDS_PER_HOUR - 1):
                s.contact_issue("ACC-3", "email", True)
            with self.assertRaises(A.Refused) as e:
                s.contact_issue("ACC-3", "email", True)
            self.assertEqual(e.exception.reason, "rate_limited")

    def test_small_records(self):
        for s in self.stores:
            s.hold("EV-1", "inventory_update", {"action": "count"}, "ACC-1")
            self.assertEqual(s.held("EV-1")["command"], {"action": "count"})
            self.assertTrue(s.held_take("EV-1", "published"))
            self.assertFalse(s.held_take("EV-1", "dropped"))
            self.assertTrue(s.dispatch_add("D-1", "pickup", "PK-1", "hub", "site", 10, "posted", {"a": 1}))
            self.assertFalse(s.dispatch_add("D-1", "pickup", "PK-1", "hub", "site", 10, "posted", {"a": 1}))
            s.dispatch_update("D-1", "claimed", {"b": 2})
            self.assertEqual(s.dispatch_log()[0]["status"], "claimed")
            s.report_track_set("R-1", "tok", "high")
            self.assertIsNone(s.report_track_get("R-1", "wrong"))
            self.assertEqual(s.report_track_get("R-1", "tok")["urgency"], "high")
            s.advice_set("R-1", "keyword-rules", ["children"], "summary text")
            self.assertEqual(s.advice_get("R-1")["labels"], ["children"])
            s.stage_set("T-1", "receipt", "shelter", 5, "ACC-1")
            self.assertEqual(s.stage_get("T-1", "receipt", "shelter")["qty"], 5)
            s.stage_clear("T-1", "receipt")
            self.assertEqual(s.stage_all("T-1"), [])
            s.stock_add("hub-1", 40, 30, None, "ACC-1", "reported", "REQ-1", "published")
            s.stock_add("hub-1", 50, 40, None, "ACC-1", "reported", "REQ-2", "held")
            self.assertEqual([r["qty"] for r in s.stock_history("hub-1")], [40])
            task = s.open_task("inventory_update", "hub-1", "EV-1", "Check stock", "detail", "Call", "urgent")
            again = s.open_task("inventory_update", "hub-1", "EV-1", "Check stock again", "detail", "Call", "urgent")
            self.assertEqual([t["id"] for t in s.tasks()], [again])
            s.close_tasks("inventory_update", "hub-1", "OFF-1", "done")
            self.assertEqual(s.tasks(), [])
            self.assertNotEqual(task, again)


class Concurrency(Both):
    def test_an_enrolment_code_is_spent_by_exactly_one_of_ten_simultaneous_callers(self):
        org = self.ddb.add_org("Weavers Trust", "ngo", "REG-123", "Checked the registry entry in person", "OFF-1")
        token = self.ddb.create_enrolment(org["id"], "OFF-1")["token"]
        out = race(10, lambda i: self.ddb.spend_enrolment(token, f"ACC-{i}"), self.table)
        self.assertEqual([o for o in out if o[0] == "err"], [])
        self.assertEqual(sum(1 for o in out if o[1] is True), 1)
        self.assertEqual(self.ddb.orgs()[0]["accounts"], 1, "only the winner is linked to the organisation")
        self.assertEqual(sum(1 for r in self.ddb.audit_rows(500) if r["action"] == "enrolment_spent"), 1)

    def test_a_one_time_code_is_claimed_and_spent_by_exactly_one_of_ten_callers(self):
        row = self.ddb.otp_ensure("T-5", "handover")
        out = race(10, lambda i: self.ddb.otp_claim(row["id"], f"A-{i}"), self.table)
        self.assertEqual(sum(1 for o in out if o == ("ok", True)), 1)
        out = race(10, lambda i: self.ddb.otp_spend(row["id"], f"A-{i}", 7, {"by": i}), self.table)
        self.assertEqual(sum(1 for o in out if o == ("ok", True)), 1, "a code is spent once")

    def test_simultaneous_first_requests_create_one_code(self):
        out = race(10, lambda i: self.ddb.otp_ensure("T-6", "receipt")["id"], self.table)
        self.assertEqual([o for o in out if o[0] == "err"], [])
        self.assertEqual(len({o[1] for o in out}), 1)
        self.assertEqual(len(self.table.query("OTP#T-6#receipt")), 1)

    def test_guessing_cannot_exceed_five_attempts_even_in_parallel(self):
        row = self.ddb.otp_ensure("T-7", "handover")
        out = race(8, lambda i: self.ddb.otp_check("T-7", "handover", "000000")[0], self.table)
        results = [o[1] for o in out if o[0] == "ok"]
        stored = self.ddb.otp_current("T-7", "handover")
        self.assertLessEqual(stored["attempts"], A.OTP_MAX_ATTEMPTS)
        counted = [r for r in self.ddb.audit_rows(500) if r["action"] in ("otp_wrong", "otp_locked")]
        self.assertEqual(len(counted), stored["attempts"], "every counted attempt has exactly one audit entry and no attempt is lost")
        self.assertEqual(self.ddb.otp_check("T-7", "handover", self.ddb.otp_code(row))[0], "locked" if stored["attempts"] >= 5 else "ok")
        self.assertTrue(set(results) <= {"wrong", "locked"})

    def test_parallel_evaluations_of_one_record_leave_one_current_and_a_clean_chain(self):
        out = race(8, lambda i: self.ddb.record(verdict(decision="needs_review" if i % 2 else "auto_approved"))["id"], self.table)
        errors = [o for o in out if o[0] == "err"]
        done = [o[1] for o in out if o[0] == "ok"]
        self.assertEqual(len(set(done)), len(done), "no two evaluations share an id")
        hist = self.ddb.history_of("supplier_registration", "ACC-1")
        self.assertEqual(len(hist), len(done))
        self.assertEqual(sum(1 for e in hist if e["current"]), 1)
        self.assertEqual([e["seq"] for e in hist], sorted(e["seq"] for e in hist))
        self.assertEqual(self.ddb.log.verify(), (True, len(done)))
        self.assertTrue(all(isinstance(e[1], A.Refused) or isinstance(e[1], __import__("aws.common", fromlist=["x"]).Contention) for e in errors), errors)

    def test_organisation_names_are_unique_under_concurrency(self):
        out = race(6, lambda i: self.ddb.add_org("Weavers Trust", "ngo", "REG-1", "Checked the registry entry in person", f"OFF-{i}")["id"], self.table)
        self.assertEqual(sum(1 for o in out if o[0] == "ok"), 1)
        self.assertTrue(all(isinstance(o[1], A.Refused) and o[1].reason == "exists" for o in out if o[0] == "err"))
        self.assertEqual(len(self.ddb.orgs()), 1)

    def test_only_one_dispute_can_be_open_per_delivery(self):
        out = race(6, lambda i: self.ddb.dispute_open("T-8", "receipt", f"ACC-{i}", "shelter", "Quantity was wrong on arrival"), self.table)
        self.assertEqual(sum(1 for o in out if o[0] == "ok"), 1)
        self.assertEqual(len(self.ddb.disputes()), 1)

    def test_held_command_is_taken_once(self):
        self.ddb.hold("EV-7", "inventory_update", {"action": "count"}, "ACC-1")
        out = race(10, lambda i: self.ddb.held_take("EV-7", "published"), self.table)
        self.assertEqual(sum(1 for o in out if o == ("ok", True)), 1)


class FailureModes(Both):
    def test_a_failed_transaction_leaves_nothing_behind(self):
        self.table.inject("transact", T.Throttled, times=20)
        store = R.DynamoApprovalStore(self.table, clock=self.clock, secret="f" * 64, sleep=lambda s: None)
        with self.assertRaises(T.Throttled):
            store.record(verdict())
        self.assertEqual(self.table.count("EVAL#"), 0)
        self.assertEqual(self.table.count("AUDIT"), 0)
        self.assertIsNone(self.table.get("COUNTER#evaluation", "N"))

    def test_a_lost_response_after_commit_does_not_create_a_second_evaluation(self):
        store = R.DynamoApprovalStore(self.table, clock=self.clock, secret="f" * 64, sleep=lambda s: None)
        self.table.inject("transact", T.Transient, times=1, after_commit=True)
        ev = store.record(verdict())
        self.assertEqual(ev["id"], "EV-000001")
        self.assertEqual(len(store.history_of("supplier_registration", "ACC-1")), 1)
        self.assertEqual(store.log.verify(), (True, 1))

    def test_throttling_during_a_spend_is_retried_to_a_single_spend(self):
        store = R.DynamoApprovalStore(self.table, clock=self.clock, secret="f" * 64, sleep=lambda s: None)
        org = store.add_org("Weavers Trust", "ngo", "REG-1", "Checked the registry entry in person", "OFF-1")
        token = store.create_enrolment(org["id"], "OFF-1")["token"]
        self.table.inject("transact", T.Throttled, times=2)
        self.assertTrue(store.spend_enrolment(token, "ACC-1"))
        self.assertFalse(store.spend_enrolment(token, "ACC-2"))

    def test_contention_gives_up_cleanly(self):
        calls = []

        class Hostile(T.MemoryTable):
            def transact(self, ops, token=None):
                calls.append(1)
                raise T.TransactionCanceled("lost the race", ["ConditionalCheckFailed"])

        store = R.DynamoApprovalStore(Hostile(), clock=self.clock, secret="f" * 64, sleep=lambda s: None)
        from aws.common import Contention
        with self.assertRaises(Contention):
            store.record(verdict())
        self.assertEqual(len(calls), 6)


class AuditChain(Both):
    def test_chain_verifies_and_detects_edits_removals_and_insertions(self):
        log = AuditLog(self.table, "t", clock=lambda: "now")
        for i in range(5):
            log.append("a", f"act{i}", detail={"i": i})
        self.assertEqual(log.verify(), (True, 5))
        item = self.table.get("AUDIT#t", f"{3:012d}")
        # an edit
        self.table.put({**item, "body": item["body"].replace("act2", "actX")})
        self.assertEqual(log.verify()[0], False)
        self.table.put(item)
        self.assertEqual(log.verify(), (True, 5))
        # removing the newest entry
        last = self.table.get("AUDIT#t", f"{5:012d}")
        self.table.delete(last["pk"], last["sk"])
        self.assertFalse(log.verify()[0])
        self.table.put(last)
        # removing one in the middle
        mid = self.table.get("AUDIT#t", f"{2:012d}")
        self.table.delete(mid["pk"], mid["sk"])
        self.assertFalse(log.verify()[0])

    def test_two_writers_never_take_the_same_position(self):
        log = AuditLog(self.table, "t2", clock=lambda: "now")
        out = race(8, lambda i: log.append(f"w{i}", "x")["n"], self.table)
        done = sorted(o[1] for o in out if o[0] == "ok")
        self.assertEqual(done, list(range(1, len(done) + 1)))
        self.assertEqual(log.verify(), (True, len(done)))


if __name__ == "__main__":
    unittest.main()
