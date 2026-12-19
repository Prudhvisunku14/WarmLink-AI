"""Phase 5C: events, outbox, relay, queues with a dead-letter queue, idempotent consumers.

MOCK tests. MemoryBus and MemoryQueue stand in for EventBridge and SQS; they model at-least-once delivery, visibility timeouts, receive counts and
redrive, but they are not those services. The request shapes for the real clients are checked against a fake boto3 client; nothing here touched AWS.
"""

import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

from aws import events as E  # noqa: E402
from aws.tables import MemoryTable  # noqa: E402
from tests.test_aws_approvals import race  # noqa: E402


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def ev(type_="pickup.created", n=1, **data):
    base = {"pickup.created": {"pickup": f"P{n}", "qty": 10, "revision": n}, "inventory.updated": {"hub": "H1", "qty": 5, "revision": n},
            "volunteer.withdrew": {"key": "V1", "revision": n}, "backup.required": {"pickup": "P1", "spare_backups": 0}}[type_]
    return E.make_event(type_, f"s{n}", {**base, **data}, id=E.event_id(type_, n))


class Envelope(unittest.TestCase):
    def test_every_declared_type_can_be_made_and_validated(self):
        samples = {"supplier.registered": {"account_id": "a", "decision": "auto_approved"}, "volunteer.verified": {"account_id": "a", "decision": "auto_approved"},
                   "shelter_request.verified": {"request_ref": "BR-1", "decision": "auto_approved"}, "inventory.updated": {"hub": "h", "qty": 1, "revision": 2},
                   "report.escalated": {"report_ref": "CR-1", "urgency": "urgent"}, "pickup.created": {"pickup": "p", "qty": 1, "revision": 2},
                   "volunteer.withdrew": {"key": "v", "revision": 2}, "delivery.confirmed": {"unit": "u", "stage": "receipt", "qty": 3},
                   "backup.required": {"pickup": "p", "spare_backups": 0}, "reconciliation.gap": {"expected_from": 1, "found_from": 9}}
        self.assertEqual(sorted(samples), sorted(E.SCHEMAS))
        for t, d in samples.items():
            e = E.make_event(t, "x1", d)
            self.assertEqual((e["spec"], e["version"]), (E.SPEC, 1))
            self.assertTrue(e["correlation_id"].startswith("cor-"))

    def test_refused_shapes(self):
        good = {"pickup": "p", "qty": 1, "revision": 2}
        for bad, why in ((lambda: E.make_event("nope.event", "s", {}), "unknown type"),
                         (lambda: E.make_event("pickup.created", "s", {"pickup": "p"}), "missing keys"),
                         (lambda: E.make_event("pickup.created", "s", good, version=2), "unsupported version"),
                         (lambda: E.make_event("pickup.created", "s", good, id="short"), "bad id"),
                         (lambda: E.make_event("pickup.created", "s", {**good, "x": "y" * 300}), "long string"),
                         (lambda: E.validate({"spec": "other/1"}), "wrong spec")):
            with self.assertRaises(E.EventError, msg=why):
                bad()

    def test_personal_details_and_credentials_cannot_be_put_in_an_event(self):
        good = {"pickup": "p", "qty": 1, "revision": 2}
        for key in ("email", "phone", "contact_phone", "otp", "otp_code", "token", "password", "latitude", "lat", "lon", "address", "supplier_name", "code", "cookie", "session_id"):
            with self.assertRaises(E.EventError, msg=key):
                E.make_event("pickup.created", "s", {**good, key: "v"})
        with self.assertRaises(E.EventError):
            E.make_event("pickup.created", "s", {**good, "nested": {"deep": {"er": {"and": {"deeper": {"x": 1}}}}}})
        with self.assertRaises(E.EventError, msg="a forbidden key hidden in a nested object"):
            E.make_event("pickup.created", "s", {**good, "extra": {"owner_email": "a@b"}})

    def test_event_ids_are_deterministic_and_distinguish_things(self):
        self.assertEqual(E.event_id("pickup.created", "req-1"), E.event_id("pickup.created", "req-1"))
        self.assertNotEqual(E.event_id("pickup.created", "req-1"), E.event_id("pickup.created", "req-2"))
        self.assertNotEqual(E.event_id("pickup.created", "req-1"), E.event_id("inventory.updated", "req-1"))

    def test_size_limit(self):
        big = {**ev(), "causation_id": "c" * 300_000}
        with self.assertRaises(E.EventError):
            E.validate(big)


class OutboxAndRelay(unittest.TestCase):
    def setUp(self):
        self.table, self.clock = MemoryTable(), Clock()
        self.box = E.Outbox(self.table, clock=self.clock)
        self.bus = E.MemoryBus()
        self.q = E.MemoryQueue("q", dlq=E.MemoryQueue("dlq"), clock=self.clock)
        self.bus.add_rule(None, self.q)
        self.relay = E.Relay(self.box, self.bus)

    def test_add_is_idempotent_by_event_id(self):
        e = ev()
        self.assertTrue(self.box.add(e))
        self.assertFalse(self.box.add(e))
        self.assertEqual(self.box.depth(), 1)

    def test_relay_publishes_once_and_empties_the_outbox(self):
        for i in range(25):
            self.box.add(ev(n=i))
        out = self.relay.run()
        self.assertEqual((out["sent"], out["failed"], out["pending"]), (25, 0, 0))
        self.assertEqual(len(self.bus.published), 25)
        self.assertEqual(self.relay.run()["sent"], 0)

    def test_a_failed_publish_stays_pending_and_goes_out_on_the_next_run(self):
        a, b = ev(n=1), ev(n=2)
        self.box.add(a)
        self.box.add(b)
        self.bus.fail_for.add(a["id"])
        out = self.relay.run()
        self.assertEqual((out["sent"], out["failed"], out["pending"]), (1, 1, 1))
        self.bus.fail_for.clear()
        self.assertEqual(self.relay.run()["sent"], 1)
        self.assertEqual(sorted(e["id"] for e in self.bus.published), sorted([a["id"], b["id"]]))

    def test_a_bus_exception_does_not_lose_events(self):
        self.box.add(ev())
        self.bus.publish_batch = lambda events: (_ for _ in ()).throw(ConnectionError("down"))
        out = self.relay.run()
        self.assertEqual((out["sent"], out["failed"], out["pending"]), (0, 1, 1))

    def test_a_crash_between_publish_and_mark_sent_gives_a_duplicate_not_a_loss(self):
        e = ev()
        self.box.add(e)
        real = self.box.mark_sent
        self.box.mark_sent = lambda eid: (_ for _ in ()).throw(RuntimeError("crash"))
        with self.assertRaises(RuntimeError):
            self.relay.run()
        self.box.mark_sent = real
        self.relay.run()
        self.assertEqual([x["id"] for x in self.bus.published], [e["id"], e["id"]], "delivered twice, which consumers must (and do) tolerate")

    def test_two_relays_at_once_lose_nothing(self):
        for i in range(10):
            self.box.add(ev(n=i))
        race(2, lambda i: E.Relay(self.box, self.bus).run())
        self.assertEqual({e["id"] for e in self.bus.published}, {ev(n=i)["id"] for i in range(10)})
        self.assertEqual(self.box.depth(), 0)

    def test_sent_items_get_a_ttl(self):
        e = ev()
        self.box.add(e)
        self.relay.run()
        self.assertGreater(self.table.get(f"OUTBOX#{e['id']}", "E")["ttl"], self.clock())


class Queues(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.dlq = E.MemoryQueue("dlq", clock=self.clock)
        self.q = E.MemoryQueue("q", dlq=self.dlq, max_receives=3, visibility=30, clock=self.clock)

    def test_visibility_timeout_hides_then_returns_a_message(self):
        self.q.send("a")
        first = self.q.receive()
        self.assertEqual(len(first), 1)
        self.assertEqual(self.q.receive(), [])
        self.clock.t += 31
        again = self.q.receive()
        self.assertEqual((len(again), again[0]["receiveCount"]), (1, 2))

    def test_stale_receipt_handle_cannot_delete(self):
        self.q.send("a")
        old = self.q.receive()[0]
        self.clock.t += 31
        new = self.q.receive()[0]
        self.assertFalse(self.q.delete(old["messageId"], old["receiptHandle"]))
        self.assertTrue(self.q.delete(new["messageId"], new["receiptHandle"]))
        self.assertEqual(self.q.depth(), 0)

    def test_a_message_that_keeps_failing_is_moved_to_the_dlq(self):
        self.q.send("poison")
        for _ in range(3):
            self.assertEqual(len(self.q.receive()), 1)
            self.clock.t += 31
        self.assertEqual(self.q.receive(), [])
        self.assertEqual((self.q.depth(), self.dlq.depth()), (0, 1))


class Delivery(unittest.TestCase):
    """The consumer and the queue together."""

    def setUp(self):
        self.table, self.clock = MemoryTable(), Clock()
        self.dlq = E.MemoryQueue("dlq", clock=self.clock)
        self.q = E.MemoryQueue("q", dlq=self.dlq, max_receives=3, visibility=30, clock=self.clock)
        self.seen = []
        self.logs = []

    def consumer(self, handler=None, name="c1"):
        return E.Consumer(name, self.table, {"pickup.created": handler or (lambda e: self.seen.append(e["id"]))}, clock=self.clock, log=self.logs.append)

    def test_duplicate_delivery_acts_once(self):
        c, e = self.consumer(), ev()
        self.assertEqual(c.handle(e), "done")
        self.assertEqual(c.handle(e), "duplicate")
        self.assertEqual(self.seen, [e["id"]])
        self.assertEqual((c.stats["processed"], c.stats["duplicates"]), (1, 1))

    def test_two_consumers_each_act_once_on_the_same_event(self):
        a, b, e = self.consumer(name="a"), self.consumer(name="b"), ev()
        a.handle(e)
        b.handle(e)
        a.handle(e)
        self.assertEqual(len(self.seen), 2)

    def test_same_event_delivered_at_the_same_time_acts_once(self):
        e = ev()

        def slow(event):
            time.sleep(0.05)              # long enough for the other deliveries to find the lease
            self.seen.append(event["id"])

        c = self.consumer(slow)
        out = race(6, lambda i: c.handle(e))
        done = [v for s, v in out if s == "ok" and v == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(self.seen, [e["id"]])
        for s, v in out:
            self.assertTrue(s == "ok" or isinstance(v, RuntimeError), (s, v))

    def test_a_failing_handler_releases_the_lease_so_a_retry_can_run(self):
        calls = []

        def flaky(event):
            calls.append(1)
            if len(calls) == 1:
                raise ConnectionError("transient")
            self.seen.append(event["id"])

        c, e = self.consumer(flaky), ev()
        with self.assertRaises(ConnectionError):
            c.handle(e)
        self.assertEqual(c.handle(e), "done")
        self.assertEqual(self.seen, [e["id"]])

    def test_a_crashed_run_is_taken_over_after_its_lease_expires_not_before(self):
        e = ev()
        c = self.consumer()
        self.table.put({"pk": f"IDEM#c1#{e['id']}", "sk": "S", "state": "processing", "lease": self.clock() + E.LEASE_SECONDS, "attempts": 1})
        with self.assertRaises(RuntimeError):
            c.handle(e)
        self.assertEqual(self.seen, [])
        self.clock.t += E.LEASE_SECONDS + 1
        self.assertEqual(c.handle(e), "done")

    def test_a_permanent_failure_is_recorded_and_acknowledged_not_retried(self):
        def refuse(event):
            raise E.PermanentFailure("rule says no")

        c, e = self.consumer(refuse), ev()
        self.assertEqual(c.handle(e), "failed")
        self.assertEqual(c.handle(e), "duplicate")
        self.assertEqual(self.table.get(f"IDEM#c1#{e['id']}", "S")["state"], "failed")
        self.assertEqual(c.stats["permanent_failures"], 1)
        self.assertEqual(self.logs[0]["event"], "consumer_failed_permanently")
        self.assertNotIn("rule says no", json.dumps(self.logs), "the log carries ids, not the reason text")

    def test_unknown_types_without_a_handler_are_acknowledged(self):
        c = E.Consumer("c", self.table, {}, clock=self.clock)
        self.assertEqual(c.handle(ev("inventory.updated")), "done")

    def test_drain_acknowledges_successes_and_reports_failures(self):
        good, bad = ev(n=1), ev(n=2)
        self.q.send(json.dumps(good))
        self.q.send(json.dumps(bad))

        def handler(event):
            if event["id"] == bad["id"]:
                raise ConnectionError("x")
            self.seen.append(event["id"])

        failures = self.consumer(handler).drain(self.q)
        self.assertEqual(len(failures), 1)
        self.assertEqual(self.seen, [good["id"]])
        self.assertEqual(self.q.depth(), 1)

    def test_a_poison_message_ends_in_the_dlq_and_good_ones_are_unaffected(self):
        good = ev(n=1)
        self.q.send("{not json")
        self.q.send(json.dumps({**good, "type": "unknown.type"}))
        self.q.send(json.dumps(good))
        c = self.consumer()
        for _ in range(4):
            c.drain(self.q)
            self.clock.t += 31
        self.assertEqual(self.seen, [good["id"]])
        self.assertEqual((self.q.depth(), self.dlq.depth()), (0, 2))

    def test_always_failing_consumer_sends_everything_to_the_dlq_after_the_max_receives(self):
        def broken(event):
            raise ConnectionError("db down")

        c = self.consumer(broken)
        for i in range(3):
            self.q.send(json.dumps(ev(n=i)))
        for _ in range(5):
            c.drain(self.q)
            self.clock.t += 31
        self.assertEqual((self.q.depth(), self.dlq.depth()), (0, 3))
        self.assertEqual(c.stats["retryable_failures"], 9)

    def test_recovery_after_the_dependency_returns(self):
        """Failed events stay in the DLQ until someone redrives them; a redrive then succeeds and acts once."""
        state = {"up": False}

        def handler(event):
            if not state["up"]:
                raise ConnectionError("down")
            self.seen.append(event["id"])

        c, e = self.consumer(handler), ev()
        self.q.send(json.dumps(e))
        for _ in range(4):
            c.drain(self.q)
            self.clock.t += 31
        self.assertEqual(self.dlq.depth(), 1)
        state["up"] = True
        for m in self.dlq.receive():                  # a redrive: move the message back to the source queue
            self.q.send(m["body"])
            self.dlq.delete(m["messageId"], m["receiptHandle"])
        c.drain(self.q)
        self.assertEqual((self.seen, self.q.depth(), self.dlq.depth()), ([e["id"]], 0, 0))

    def test_sqs_lambda_handler_reports_only_failed_records(self):
        good, bad = ev(n=1), ev(n=2)

        def handler(event):
            if event["id"] == bad["id"]:
                raise ConnectionError("x")

        fn = E.sqs_handler(self.consumer(handler))
        out = fn({"Records": [{"messageId": "m1", "body": json.dumps(good)}, {"messageId": "m2", "body": json.dumps(bad)}, {"messageId": "m3", "body": "garbage"}]})
        self.assertEqual(out, {"batchItemFailures": [{"itemIdentifier": "m2"}, {"itemIdentifier": "m3"}]})


    def test_an_eventbridge_wrapper_around_the_event_is_unwrapped_but_a_bare_event_is_unchanged(self):
        e = ev(n=7)
        wrapper = {"version": "0", "id": "eb-own-id-different-from-ours", "detail-type": e["type"], "source": e["source"], "account": "123456789012", "region": "ap-south-1",
                   "time": "2026-01-01T00:00:00Z", "resources": [], "detail": e}
        self.assertEqual(E.unwrap(wrapper), e)
        self.assertEqual(E.unwrap(e), e, "the rule target normally passes only $.detail, so the body is already the event")
        for odd in ({"detail": "text", "detail-type": "x"}, {"detail": e}, ["detail"], "x", None):
            self.assertEqual(E.unwrap(odd), odd, "anything else is left for validate() to refuse")
        seen = []
        fn = E.sqs_handler(self.consumer(lambda event: seen.append(event["id"])))
        out = fn({"Records": [{"messageId": "m1", "body": json.dumps(wrapper)}]})
        self.assertEqual((out, seen), ({"batchItemFailures": []}, [e["id"]]), "deduplication uses OUR event id, never the one EventBridge assigns")


class FakeClient:
    def __init__(self):
        self.calls = []
        self.fail = {}

    def put_events(self, **kw):
        self.calls.append(("put_events", kw))
        entries = [{"EventId": "x"} if i not in self.fail else {"ErrorCode": "InternalFailure"} for i in range(len(kw["Entries"]))]
        return {"FailedEntryCount": len(self.fail), "Entries": entries}

    def send_message(self, **kw):
        self.calls.append(("send_message", kw))

    def receive_message(self, **kw):
        self.calls.append(("receive_message", kw))
        return {"Messages": [{"MessageId": "m", "ReceiptHandle": "h", "Body": "{}", "Attributes": {"ApproximateReceiveCount": "2"}}]}

    def delete_message(self, **kw):
        self.calls.append(("delete_message", kw))


class AwsRequestShapes(unittest.TestCase):
    """Request building only, against a fake client. These say nothing about what AWS does."""

    def test_eventbridge_entries(self):
        c = FakeClient()
        bus = E.EventBridgeBus("wl-bus", client=c)
        e = ev()
        self.assertEqual(bus.publish_batch([e]), [])
        entry = c.calls[0][1]["Entries"][0]
        self.assertEqual((entry["EventBusName"], entry["Source"], entry["DetailType"]), ("wl-bus", "warmlink.app", "pickup.created"))
        self.assertEqual(json.loads(entry["Detail"])["id"], e["id"])

    def test_eventbridge_partial_failure_returns_the_failed_ids(self):
        c = FakeClient()
        c.fail = {1: True}
        a, b = ev(n=1), ev(n=2)
        self.assertEqual(E.EventBridgeBus("b", client=c).publish_batch([a, b]), [b["id"]])

    def test_eventbridge_batch_limit_and_validation(self):
        bus = E.EventBridgeBus("b", client=FakeClient())
        with self.assertRaises(E.EventError):
            bus.publish_batch([ev(n=i) for i in range(11)])
        with self.assertRaises(E.EventError):
            bus.publish_batch([])
        with self.assertRaises(E.EventError):
            bus.publish_batch([{**ev(), "data": {"pickup": "p", "qty": 1, "revision": 1, "email": "a@b"}}])

    def test_sqs_shapes(self):
        c = FakeClient()
        q = E.SqsQueue("https://sqs.example/queue", client=c)
        q.send("{}")
        got = q.receive()
        q.delete(got[0]["messageId"], got[0]["receiptHandle"])
        self.assertEqual([x[0] for x in c.calls], ["send_message", "receive_message", "delete_message"])
        self.assertEqual(got[0]["receiveCount"], 2)
        self.assertEqual(c.calls[1][1]["MaxNumberOfMessages"], 10)

    def test_boto3_is_not_imported_by_the_module(self):
        self.assertNotIn("boto3", sys.modules)


class FromRecords(unittest.TestCase):
    def evaluation(self, kind, decision, **kw):
        return {"id": "evaluation-0001", "kind": kind, "decision": decision, "record_id": "rec-1", "extra": {}, **kw}

    def test_mapping_and_determinism(self):
        cases = (("supplier_registration", "pending_verification", "supplier.registered"), ("volunteer_registration", "auto_approved", "volunteer.verified"),
                 ("shelter_request", "auto_approved", "shelter_request.verified"), ("citizen_report", "escalated", "report.escalated"),
                 ("delivery_confirmation", "auto_approved", "delivery.confirmed"))
        for kind, decision, type_ in cases:
            a, b = E.from_evaluation(self.evaluation(kind, decision)), E.from_evaluation(self.evaluation(kind, decision))
            self.assertEqual(a["type"], type_)
            self.assertEqual(a["id"], b["id"])
            self.assertEqual(a["correlation_id"], b["correlation_id"])
        self.assertNotEqual(E.from_evaluation(self.evaluation("supplier_registration", "flagged"))["id"],
                            E.from_evaluation({**self.evaluation("supplier_registration", "flagged"), "id": "evaluation-0002"})["id"])

    def test_decisions_that_do_not_announce_anything(self):
        for kind, decision in (("volunteer_registration", "flagged"), ("volunteer_registration", "pending_verification"), ("shelter_request", "rejected"),
                               ("citizen_report", "auto_approved"), ("delivery_confirmation", "duplicate"), ("inventory_update", "auto_approved")):
            self.assertIsNone(E.from_evaluation(self.evaluation(kind, decision)), (kind, decision))

    def test_an_untrusted_citizen_report_event_names_no_demand_and_no_person(self):
        e = E.from_evaluation(self.evaluation("citizen_report", "escalated", urgent=True))
        self.assertEqual(sorted(e["data"]), ["decision", "evaluation", "report_ref", "urgency"])

    def test_board_log_mapping_uses_the_request_id(self):
        entry = {"kind": "pickup", "pickup": "P-1", "qty": 12, "revision": 8, "request": "req-aaaa-0001", "time": "2026-12-18T11:00:00+05:30", "by": "Someone Name", "note": "a note"}
        a, b = E.from_board_log(entry), E.from_board_log(dict(entry))
        self.assertEqual((a["type"], a["id"]), ("pickup.created", b["id"]))
        self.assertNotIn("Someone Name", json.dumps(a))
        self.assertNotIn("a note", json.dumps(a))
        self.assertEqual(E.from_board_log({**entry, "request": "req-aaaa-0002"})["id"] != a["id"], True)
        self.assertIsNone(E.from_board_log({"kind": "journey_pick", "revision": 3}))
        self.assertEqual(E.from_board_log({"kind": "count", "key": "H1", "qty": 4, "revision": 3, "request": "req-aaaa-0003"})["type"], "inventory.updated")
        self.assertEqual(E.from_board_log({"kind": "withdraw", "key": "V1", "revision": 3, "request": "req-aaaa-0004"})["type"], "volunteer.withdrew")


class FakeBoard:
    def __init__(self):
        self.doc = {"version": 0, "log": []}

    def get(self):
        return self.doc

    def add(self, rev, kind="pickup", **kw):
        self.doc["version"] = rev
        self.doc["log"].insert(0, {"revision": rev, "kind": kind, "request": f"request-{rev:04d}", "time": "2026-12-18T11:00:00+05:30", "pickup": f"P{rev}", "qty": 5, "key": "K1", **kw})


class Reconciler(unittest.TestCase):
    def setUp(self):
        self.table, self.board = MemoryTable(), FakeBoard()
        self.box = E.Outbox(self.table)
        self.rec = E.BoardEventReconciler(self.board, self.box, self.table)

    def test_new_log_entries_become_events_once(self):
        for r in (1, 2, 3):
            self.board.add(r)
        self.assertEqual(self.rec.run(), {"new_events": 3, "cursor": 3, "gap": False})
        self.assertEqual(self.rec.run()["new_events"], 0)
        self.board.add(4)
        self.assertEqual(self.rec.run()["new_events"], 1)
        self.assertEqual(self.box.depth(), 4)

    def test_a_lost_cursor_does_not_duplicate_events(self):
        for r in (1, 2):
            self.board.add(r)
        self.rec.run()
        self.table.delete(*E.BoardEventReconciler.CURSOR)
        self.assertEqual(self.rec.run()["new_events"], 0, "the same entries give the same ids, which the outbox already holds")
        self.assertEqual(self.box.depth(), 2)

    def test_entries_without_an_event_are_skipped_but_the_cursor_moves(self):
        self.board.add(1, kind="journey_pick")
        self.assertEqual(self.rec.run(), {"new_events": 0, "cursor": 1, "gap": False})

    def test_a_gap_in_the_log_is_reported(self):
        self.board.add(1)
        self.rec.run()
        self.board.add(9)           # revisions 2..8 were trimmed away before the reconciler ran
        out = self.rec.run()
        self.assertTrue(out["gap"])
        self.assertIn("reconciliation.gap", [e["type"] for e in self.box.pending()])
        self.assertEqual(self.rec.run()["gap"], False)

    def test_runs_at_the_same_time_lose_and_duplicate_nothing(self):
        for r in range(1, 8):
            self.board.add(r)
        race(4, lambda i: E.BoardEventReconciler(self.board, self.box, self.table).run())
        self.assertEqual(self.box.depth(), 7)
        self.assertEqual(self.table.get(*E.BoardEventReconciler.CURSOR)["revision"], 7)


if __name__ == "__main__":
    unittest.main()
