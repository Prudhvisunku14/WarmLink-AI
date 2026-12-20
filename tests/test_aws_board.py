"""Phase 5C: the DynamoDB board store against the real business rules. MOCK TESTS (MemoryTable, an in-memory stand-in).

The Phase 3 concurrency and protocol tests are re-run unchanged against DynamoBoardStore, then the Phase 5B.2 demonstration world is moved
into it and a real pickup is posted, claimed by competing volunteers, collected and received. The same scenario is run on SQLite and the two
boards are compared, so any difference between the stores shows up as a failing assertion rather than a claim in a document.
"""

import json
import sys
import tempfile
import threading
import types
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tools", "tests", "."):
    sys.path.insert(0, str(ROOT / sub))
import demo  # noqa: E402
import plan  # noqa: E402
import service  # noqa: E402
from aws import board_store as B  # noqa: E402
from aws import tables as T  # noqa: E402
from feeds import IST  # noqa: E402
from invariants import check  # noqa: E402
from datetime import datetime  # noqa: E402
import test_phase3 as p3  # noqa: E402

FROZEN = datetime(2026, 12, 18, 11, 0, tzinfo=IST)
_TMP, MASTER = None, None


def setUpModule():
    global _TMP, MASTER
    _TMP = tempfile.TemporaryDirectory()
    MASTER = Path(_TMP.name) / "master"
    plan.set_clock(lambda: FROZEN)
    stores = demo.Stores(demo.prepare(MASTER))
    demo.build(stores, now=FROZEN, offline=True, log=lambda *_: None)
    plan.set_clock(None)


def tearDownModule():
    if _TMP is not None:
        _TMP.cleanup()


class GateDynamo(B.DynamoBoardStore):
    """Same device as test_phase3.GateStore: the first read in each armed thread waits at a barrier, so every writer sees one revision."""

    def __init__(self, table):
        super().__init__(table)
        self.gate, self.local, self.lost, self.lock = None, threading.local(), 0, threading.Lock()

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


def dynamo_temp(test, cls=None):
    return (cls or B.DynamoBoardStore)(T.MemoryTable()) if cls is None else GateDynamo(T.MemoryTable()), None


class UsesDynamo:
    def setUp(self):
        patch = mock.patch.object(p3, "temp", dynamo_temp)
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()


class Phase3StorageOnDynamo(UsesDynamo, p3.StorageConcurrency):
    """test_A: eight writers on one revision, exactly one wins - now through DynamoDB-style transactions."""

    def test_conflict_log_is_separate_from_the_board(self):
        store, _ = dynamo_temp(self)
        out = service.execute(store, p3.cmd(store, pickup="PK-NOPE", driver="V-1"))
        self.assertEqual((out["code"], out["reason"]), (409, "not_found"))
        self.assertEqual(store.get(), plan.initial())
        self.assertEqual(service.execute(store, {})["state"]["conflicts"][0]["pickup"], "PK-NOPE")


@mock.patch.object(service, "apply", p3.probe_apply)
class Phase3ProtocolOnDynamo(UsesDynamo, p3.ProtocolConcurrency):
    """Six writers, one token; duplicate request ids; lost responses; stale revisions: all through DynamoBoardStore."""

    def setUp(self):
        patch = mock.patch.object(p3, "temp", dynamo_temp)
        patch.start()
        self.addCleanup(patch.stop)
        self.store, _ = dynamo_temp(self, GateDynamo)

    def test_R_public_refresh_during_operational_write(self):
        store = self.store
        store.put_public("delhi:shelter", {"attempt": "2026-12-17T14:10", "x": 1})
        store.put_public("delhi:shelter", {"attempt": "2026-12-17T14:00", "x": 0})          # an older attempt never replaces a newer one
        self.assertEqual(store.get_public("delhi:shelter")["x"], 1)
        before = store.get()["version"]
        service.execute(store, p3.cmd(store, n=1))
        store.put_public("delhi:shelter", {"attempt": "2026-12-17T14:20", "x": 2})
        self.assertEqual((store.get_public("delhi:shelter")["x"], store.get()["version"]), (2, before + 1))


class BoardStorage(unittest.TestCase):
    def setUp(self):
        self.table = T.MemoryTable()
        self.store = B.DynamoBoardStore(self.table)

    def test_an_empty_store_reads_as_the_initial_board_and_names_itself_a_mock(self):
        self.assertEqual(self.store.get(), plan.initial())
        self.assertIn("mock", self.store.name)

    def test_round_trip_and_revision_history(self):
        doc = self.store.get()
        for i in range(3):
            doc = {**doc, "version": doc["version"] + 1, "log": doc["log"] + [{"n": i}]}
            self.assertTrue(self.store.save(doc, doc["version"] - 1))
        self.assertEqual(self.store.get(), doc)
        self.assertEqual([r["ver"] for r in self.store.revisions()], [3, 2, 1])

    def test_a_large_board_is_split_into_chunks_and_read_back_whole(self):
        import secrets
        doc = {**plan.initial(), "version": 1, "log": [{"blob": secrets.token_hex(50)} for _ in range(20_000)]}     # incompressible, ~2 MB
        self.assertGreater(len(zlib.compress(json.dumps(doc).encode())), 2 * B.CHUNK_BYTES)
        self.assertTrue(self.store.save(doc, 0))
        head = self.table.get("BOARD#live", "HEAD")
        self.assertGreater(head["n"], 2)
        self.assertTrue(all(len(r["data"]) <= B.CHUNK_BYTES for r in self.table.query("BOARD#live", "CHUNK#")))
        self.assertEqual(self.store.get(), doc)

    def test_a_board_beyond_one_transaction_is_refused_cleanly(self):
        import secrets
        doc = {**plan.initial(), "version": 1, "log": [{"blob": secrets.token_hex(60)} for _ in range(100_000)]}
        with self.assertRaises(B.BoardTooLarge):
            self.store.save(doc, 0)
        self.assertEqual(self.store.get(), plan.initial(), "a refused save must leave the board untouched")

    def test_a_stale_save_is_refused_and_writes_nothing(self):
        d1 = {**plan.initial(), "version": 1}
        self.assertTrue(self.store.save(d1, 0))
        before = self.table.count("BOARD#live")
        self.assertFalse(self.store.save({**plan.initial(), "version": 2}, 0))
        self.assertEqual(self.table.count("BOARD#live"), before)
        self.assertEqual(self.store.get()["version"], 1)

    def test_old_generations_are_retired_but_one_previous_generation_is_kept_for_readers(self):
        doc = plan.initial()
        for v in range(1, 6):
            doc = {**doc, "version": v}
            self.store.save(doc, v - 1)
        gens = {r["sk"].split("#")[1] for r in self.table.query("BOARD#live", "CHUNK#")}
        self.assertLessEqual(len(gens), 2)
        head = self.table.get("BOARD#live", "HEAD")
        self.table.put({"pk": "BOARD#live", "sk": "CHUNK#0000000001-STRAY#000", "data": b"x"})
        self.assertGreaterEqual(self.store.collect_garbage(), 1)
        self.assertIsNone(self.table.get("BOARD#live", "CHUNK#0000000001-STRAY#000"))
        self.assertEqual(self.store.get()["version"], 5)
        self.assertEqual(self.table.get("BOARD#live", "HEAD")["gen"], head["gen"])

    # -- garbage collection racing a writer (audit finding: DynamoBoardStore.collect_garbage deleted a newly committed generation) -----------
    def _commit(self, store, versions):
        doc = store.get()
        for v in versions:
            doc = {**doc, "version": v, "log": doc["log"] + [{"n": v}]}
            self.assertTrue(store.save(doc, v - 1))
        return doc

    def test_gc_never_deletes_a_generation_committed_after_it_read_head(self):
        """Deterministic interleaving: GC reads HEAD (v3), a writer commits v4 BEFORE GC lists the chunks, GC continues. v4 and v3 must stay readable."""
        self._commit(self.store, [1, 2, 3])
        table, store, fired = self.table, self.store, []
        real_head = store._head

        def head_then_writer_commits():
            head = real_head()
            if not fired:                      # the first HEAD read after this point belongs to collect_garbage; a concurrent writer commits right after it
                fired.append(1)
                other = B.DynamoBoardStore(table)
                doc = other.get()
                self.assertTrue(other.save({**doc, "version": 4, "log": doc["log"] + [{"n": 4}]}, 3))
            return head

        store._head = head_then_writer_commits
        store.collect_garbage()
        store._head = real_head
        self.assertEqual(fired, [1], "the interleaving did not happen")
        board = store.get()                    # BoardCorrupt before the fix
        self.assertEqual(board["version"], 4)
        self.assertEqual([e["n"] for e in board["log"]], [1, 2, 3, 4])
        self.assertEqual(table.get("BOARD#live", "HEAD")["ver"], 4)
        self.assertEqual(B.DynamoBoardStore(table).get()["version"], 4)

    def test_gc_keeps_current_and_previous_generation_and_removes_only_older_ones(self):
        self._commit(self.store, [1, 2, 3, 4, 5])
        for ver in (1, 2):
            self.table.put({"pk": "BOARD#live", "sk": f"CHUNK#{ver:010d}-STRAY#000", "data": b"x"})
        head = self.table.get("BOARD#live", "HEAD")
        self.assertEqual(self.store.collect_garbage(), 2)
        gens = {r["sk"].split("#")[1] for r in self.table.query("BOARD#live", "CHUNK#")}
        self.assertIn(head["gen"], gens)
        self.assertIn(head["prev_gen"], gens, "the previous generation must stay for a reader that raced the last writer")
        self.assertEqual(len(gens), 2)
        self.assertEqual(self.store.collect_garbage(), 0)

    def test_gc_ignores_chunks_newer_than_its_snapshot_even_if_not_yet_head(self):
        """A chunk set whose version is above the HEAD GC saw can only belong to a later commit, never to garbage."""
        self._commit(self.store, [1, 2, 3])
        self.table.put({"pk": "BOARD#live", "sk": "CHUNK#0000000009-FUTURE#000", "data": b"x"})
        self.assertEqual(self.store.collect_garbage(), 0)
        self.assertIsNotNone(self.table.get("BOARD#live", "CHUNK#0000000009-FUTURE#000"))

    def test_gc_then_normal_updates_conditional_writes_and_revisions_still_work(self):
        self._commit(self.store, [1, 2, 3])
        self.store.collect_garbage()
        doc = self.store.get()
        self.assertFalse(self.store.save({**doc, "version": 4}, 1), "a stale expected revision is still refused")
        self.assertTrue(self.store.save({**doc, "version": 4}, 3))
        self.store.collect_garbage()
        self.assertEqual(self.store.get()["version"], 4)
        self.assertEqual([r["ver"] for r in self.store.revisions()], [4, 3, 2, 1])

    def test_gc_on_an_empty_board_is_a_no_op(self):
        self.assertEqual(self.store.collect_garbage(), 0)

    def test_a_lost_response_after_commit_is_not_reported_as_a_conflict(self):
        """The commit lands, the answer is lost, the retry carries the same token: the save is reported as success and applied once."""
        self.table.inject("transact", T.Transient, times=1, after_commit=True)
        slept = []
        store = B.DynamoBoardStore(self.table, sleep=slept.append)
        self.assertTrue(store.save({**plan.initial(), "version": 1}, 0))
        self.assertEqual(store.get()["version"], 1)
        self.assertEqual(len(store.revisions()), 1)

    def test_throttling_is_retried_and_a_persistent_failure_surfaces(self):
        store = B.DynamoBoardStore(self.table, sleep=lambda s: None)
        self.table.inject("transact", T.Throttled, times=2)
        self.assertTrue(store.save({**plan.initial(), "version": 1}, 0))
        self.table.inject("transact", T.Throttled, times=10)
        with self.assertRaises(T.Throttled):
            store.save({**plan.initial(), "version": 2}, 1)
        self.assertEqual(store.get()["version"], 1)

    def test_corruption_is_detected_not_served(self):
        self.store.save({**plan.initial(), "version": 1, "log": [{"n": 1}]}, 0)
        chunk = self.table.query("BOARD#live", "CHUNK#")[0]
        self.table.put({**chunk, "data": zlib.compress(b'{"version": 99}')})
        with self.assertRaises(B.BoardCorrupt):
            self.store.get()

    def test_missing_chunks_are_never_returned_as_a_board(self):
        self.store.save({**plan.initial(), "version": 1}, 0)
        for r in self.table.query("BOARD#live", "CHUNK#"):
            self.table.delete(r["pk"], r["sk"])
        with self.assertRaises(B.BoardCorrupt):
            self.store.get()

    def test_conflict_and_import_ledgers(self):
        for i in range(3):
            self.store.note_conflict({"time": f"2026-12-18T10:0{i}:00+05:30", "reason": "x", "i": i})
        got = self.store.conflicts("2026-12-18T00:00:00")
        self.assertEqual([c["i"] for c in got], [2, 1, 0])
        self.store.note_import({"time": "2026-12-18T10:00:00", "rows": 3})
        self.assertEqual(self.store.imports()[0]["rows"], 3)


def seeded_dynamo_world():
    """The demonstration world, moved into a DynamoBoardStore. Returns (Ctx-like stores namespace, dynamo store)."""
    import shutil
    target = Path(_TMP.name) / f"w{len(list(Path(_TMP.name).iterdir()))}"
    shutil.copytree(MASTER, target)
    st = demo.Stores(demo.prepare(target))
    dyn = B.DynamoBoardStore(T.MemoryTable())
    doc = st.store.get()
    assert dyn.save(doc, 0)
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(target / "board.sqlite")) as db:
        for key, body in db.execute("SELECT key, body FROM public_feed").fetchall():
            dyn.put_public(key, json.loads(body))
    return st, dyn


class BusinessRulesOnDynamo(unittest.TestCase):
    """MOCK TESTS of the real business rules through DynamoBoardStore (plan.apply, invariants.check, service.execute: unchanged)."""

    def setUp(self):
        plan.set_clock(lambda: FROZEN)
        self.addCleanup(plan.set_clock, None)
        self.st, self.dyn = seeded_dynamo_world()
        self.ctx = demo.Ctx(types.SimpleNamespace(store=self.dyn, demand=self.st.demand), now=FROZEN)

    def post_pickup(self, qty=12):
        c = self.ctx
        hub = c.best_hub(qty)
        code = c.spare_shelters(near=c.location("hub:" + hub))[0]
        c.requirement(code, qty, "high")
        return c, hub, c.pickup(hub, code, qty)

    def test_the_demonstration_board_survives_the_move_unchanged(self):
        self.assertEqual(self.dyn.get(), self.st.store.get())
        self.assertEqual(check(self.dyn.get()), [])
        self.assertEqual(self.dyn.get_public("delhi:shelter"), self.st.store.get_public("delhi:shelter"))

    def test_full_lifecycle_matches_sqlite(self):
        """Post, claim, collect, receive on DynamoBoardStore and on SQLite: the resulting boards are identical."""
        outcomes = []
        for store in (self.dyn, self.st.store):
            ctx = demo.Ctx(types.SimpleNamespace(store=store, demand=self.st.demand), now=FROZEN)
            hub = ctx.best_hub(12)
            code = ctx.spare_shelters(near=ctx.location("hub:" + hub))[0]
            ctx.requirement(code, 12, "high")
            pid = ctx.pickup(hub, code, 12)
            vol = ctx.eligible(pid)[0]
            for act in (("claim", dict(driver=vol, pickup=pid)), ("pick", dict(driver=vol)), ("receive", dict(driver=vol, quantity=12))):
                ctx.run(act[0], vol, act[0], **act[1])
            doc = store.get()
            self.assertEqual(check(doc), [])
            nums = plan.numbers(doc, plan.current())[0][hub]
            outcomes.append((doc["pickups"][pid]["status"], nums["free"], nums["committed"], len(doc["pickups"]), len(doc["receipts"])))
        self.assertEqual(outcomes[0], outcomes[1])

    def test_competing_volunteers_claim_one_pickup_exactly_once_and_inventory_is_conserved(self):
        c, hub, pid = self.post_pickup(15)
        volunteers = c.eligible(pid)[:6]
        self.assertGreaterEqual(len(volunteers), 3, "the demonstration world should offer several eligible volunteers")
        before = plan.numbers(self.dyn.get(), plan.current())[0][hub]
        gate, out = threading.Barrier(len(volunteers)), [None] * len(volunteers)

        def worker(i):
            plan.set_clock(lambda: FROZEN)
            req = {"action": "claim", "id": f"race-claim-{i}", "version": self.dyn.get()["version"], "by": volunteers[i], "confirmed": True, "driver": volunteers[i], "pickup": pid}
            gate.wait(10)
            out[i] = service.execute(self.dyn, req)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(volunteers))]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        codes = sorted(r["code"] for r in out)
        self.assertEqual(codes.count(200), 1, [(r["code"], r["reason"]) for r in out])
        doc = self.dyn.get()
        self.assertEqual(check(doc), [])
        after = plan.numbers(doc, plan.current())[0][hub]
        # Conservation: the claim moved the quantity from "free" to "committed", never created or destroyed any.
        self.assertEqual(after["free"] + after["committed"], before["free"] + before["committed"])
        self.assertEqual(after["committed"] - before["committed"], 15, "exactly one claim's quantity is committed")
        self.assertTrue(all(r["code"] == 409 for r in out if r["code"] != 200), [(r["code"], r["reason"]) for r in out])

    def test_a_conflicting_second_claim_changes_nothing(self):
        c, hub, pid = self.post_pickup(10)
        a, b = c.eligible(pid)[:2]
        c.run("claim", a, "claim", driver=a, pickup=pid)
        snapshot = json.dumps(self.dyn.get(), sort_keys=True)
        res = service.execute(self.dyn, {"action": "claim", "id": "late-claim-1", "version": self.dyn.get()["version"], "by": b, "confirmed": True, "driver": b, "pickup": pid})
        self.assertEqual(res["code"], 409)
        self.assertEqual(json.dumps(self.dyn.get(), sort_keys=True), snapshot)


class EventsAndConsumersOnRealBoard(unittest.TestCase):
    """MOCK TESTS: events derived from the real board log, and consumers run against the demonstration world.
    Demo Mode normally POSTS dispatch results; the consumers must still only recommend."""

    def setUp(self):
        import automation as am
        import contact
        import route_api
        from aws import consumers as C
        from aws import events as E
        from aws import notifications as N
        plan.set_clock(lambda: FROZEN)
        self.addCleanup(plan.set_clock, None)
        self.st, self.dyn = seeded_dynamo_world()
        self.routes = route_api.Routes(self.dyn, self.st.demand, self.st.auth, demo=True, roster=lambda: demo.roster_profile(self.st.demand))
        self.A = am.Automation(self.dyn, self.st.auth, self.st.demand, self.st.approvals, self.routes, demo=True, contact=contact.SimulatedOutbox(), background=False, env={})
        self.table = T.MemoryTable()
        self.officers = [a["id"] for a in self.st.auth.list_accounts() if a["role"] == "duty_officer"]
        self.notifier = N.Notifier(self.table, {"in_app": N.InAppProvider(self.table)})
        self.E, self.C, self.N = E, C, N
        self.handlers = C.Handlers(self.A, self.notifier, lambda: [o for o in self.officers if self.st.auth.get(o).status == "active"])
        self.consumer = E.Consumer("main", self.table, self.handlers.table())

    def snapshot(self):
        return json.dumps(self.dyn.get(), sort_keys=True)

    def sample_events(self):
        E = self.E
        data = {"supplier.registered": {"account_id": "a1", "decision": "flagged"}, "volunteer.verified": {"account_id": "a2", "decision": "auto_approved"},
                "shelter_request.verified": {"request_ref": "BR-1", "decision": "auto_approved"}, "inventory.updated": {"hub": "h", "qty": 3, "revision": 1},
                "report.escalated": {"report_ref": "CR-1", "urgency": "urgent"}, "pickup.created": {"pickup": "p", "qty": 3, "revision": 1},
                "volunteer.withdrew": {"key": "v", "revision": 1}, "delivery.confirmed": {"unit": "u", "stage": "receipt", "qty": 3},
                "backup.required": {"pickup": "p", "spare_backups": 0}, "reconciliation.gap": {"expected_from": 1, "found_from": 9}}
        return [E.make_event(t, "s", d, id=E.event_id(t, "sample")) for t, d in data.items()]

    def test_the_demo_setting_would_post_but_consumers_only_recommend(self):
        self.assertEqual(self.A.settings()["dispatch"], "post", "precondition: Demo Mode's own setting posts")
        before, pickups = self.snapshot(), len(self.dyn.get()["pickups"])
        events = self.sample_events()
        self.assertEqual(sorted(e["type"] for e in events), sorted(self.E.SCHEMAS), "every event type is exercised")
        for e in events:
            self.assertEqual(self.consumer.handle(e), "done", e["type"])
        self.assertEqual(self.snapshot(), before, "no event type wrote anything to the board")
        self.assertEqual(len(self.dyn.get()["pickups"]), pickups)
        self.assertEqual([r for r in self.st.approvals.dispatch_log(200) if r["status"] == "posted"], [])

    def test_the_guarded_board_refuses_writes(self):
        board = self.C.GuardedBoard(self.dyn)
        self.assertEqual(board.get()["version"], self.dyn.get()["version"])
        for call in (lambda: board.save({}, 0), lambda: board.put_public("k", {}), lambda: board.note_conflict({}), lambda: board.note_import({})):
            with self.assertRaises(self.C.BoardWriteRefused):
                call()

    def test_recommendations_are_recorded_and_the_run_is_audited(self):
        e = self.E.make_event("inventory.updated", "h", {"hub": "h", "qty": 3, "revision": 1}, id=self.E.event_id("inventory.updated", "x"))
        self.consumer.handle(e)
        self.assertTrue(any(r["action"] == "event_dispatch_recommended" for r in self.st.approvals.audit_rows(50)))
        self.assertTrue(any(r["action"] == "dispatch_run" for r in self.st.approvals.audit_rows(50)))

    def test_escalated_report_alerts_active_officers_only_and_creates_no_demand(self):
        demand_before = len(self.st.demand.requests())
        officer = self.officers[0]
        e = self.E.make_event("report.escalated", "CR-1", {"report_ref": "CR-1", "urgency": "urgent"}, id=self.E.event_id("report.escalated", "z"))
        self.consumer.handle(e)
        self.assertEqual(len(self.st.demand.requests()), demand_before)
        mine = self.notifier.providers["in_app"].list(officer)
        self.assertTrue(any(n["kind"] == "report.escalated" and n["severity"] == "critical" for n in mine))
        self.assertNotIn("CR-1 ", " ".join(n["body"] for n in mine))

    def test_board_log_from_a_real_lifecycle_gives_stable_events_without_personal_details(self):
        E = self.E
        ctx = demo.Ctx(types.SimpleNamespace(store=self.dyn, demand=self.st.demand), now=FROZEN)
        hub = ctx.best_hub(12)
        code = ctx.spare_shelters(near=ctx.location("hub:" + hub))[0]
        ctx.requirement(code, 12, "high")
        pid = ctx.pickup(hub, code, 12)
        vol = ctx.eligible(pid)[0]
        ctx.run("claim", vol, "claim", driver=vol, pickup=pid)
        box = E.Outbox(self.table)
        rec = E.BoardEventReconciler(self.dyn, box, self.table)
        first = rec.run()
        self.assertGreaterEqual(first["new_events"], 1)
        pending = box.pending(100)
        self.assertIn("pickup.created", [e["type"] for e in pending])
        text = json.dumps(pending)
        for banned in ("@", "password", "token", "latitude", "phone"):
            self.assertNotIn(banned, text)
        self.assertEqual(rec.run()["new_events"], 0)
        self.table.delete(*E.BoardEventReconciler.CURSOR)                  # lose the cursor: the same ids come out, the outbox refuses duplicates
        self.assertEqual(rec.run()["new_events"], 0)
        self.assertEqual(len(box.pending(100)), len(pending))
        bus, q = E.MemoryBus(), E.MemoryQueue("q", dlq=E.MemoryQueue("dlq"))
        bus.add_rule(None, q)
        E.Relay(box, bus).run()
        self.assertEqual(box.depth(), 0)
        before = self.snapshot()
        self.assertEqual(self.consumer.drain(q, 50), [])
        self.assertEqual(self.snapshot(), before, "processing the events of a real lifecycle did not change the board")


if __name__ == "__main__":
    unittest.main()
