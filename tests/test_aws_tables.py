"""Phase 5C: the table abstraction. MOCK TESTS: they exercise MemoryTable (an in-memory stand-in) and the request-building half of
DynamoTable. None of this talks to AWS, and a pass here is not evidence that a real DynamoDB table behaves the same."""

import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from aws import tables as T  # noqa: E402


def item(pk, sk, **kw):
    return {"pk": pk, "sk": sk, **kw}


class MemoryTableRules(unittest.TestCase):
    def setUp(self):
        self.t = T.MemoryTable()

    def test_conditional_put_has_one_winner_among_many_threads(self):
        gate, wins, lock = threading.Barrier(12), [], threading.Lock()

        def go(i):
            gate.wait(5)
            try:
                self.t.put(item("A", "1", who=i), T.absent())
                with lock:
                    wins.append(i)
            except T.ConditionFailed:
                pass

        threads = [threading.Thread(target=go, args=(i,)) for i in range(12)]
        [x.start() for x in threads]
        [x.join(10) for x in threads]
        self.assertEqual(len(wins), 1)
        self.assertEqual(self.t.get("A", "1")["who"], wins[0])

    def test_update_is_an_upsert_with_add_and_if_absent(self):
        out = self.t.update("C", "n", {"add": {"count": 1}, "if_absent": {"made": "first"}})
        self.assertEqual((out["count"], out["made"]), (1, "first"))
        out = self.t.update("C", "n", {"add": {"count": 2}, "if_absent": {"made": "second"}, "remove": ["gone"]})
        self.assertEqual((out["count"], out["made"]), (3, "first"))

    def test_conditions_with_missing_attributes_never_match_comparisons(self):
        self.t.put(item("A", "1"))
        for op in ("eq", "lt", "lte", "gt", "gte"):
            with self.assertRaises(T.ConditionFailed):
                self.t.update("A", "1", {"set": {"x": 1}}, (op, "missing", 1))
        self.t.update("A", "1", {"set": {"x": 1}}, ("attr_absent", "missing"))
        self.t.update("A", "1", {"set": {"y": 1}}, ("or", ("eq", "x", 99), ("eq", "x", 1)))
        with self.assertRaises(T.ConditionFailed):
            self.t.update("A", "1", {"set": {"z": 1}}, ("and", ("eq", "x", 1), ("eq", "y", 2)))

    def test_item_size_limit_is_enforced(self):
        with self.assertRaises(T.ItemTooLarge):
            self.t.put(item("A", "big", data=b"x" * (T.MAX_ITEM_BYTES + 1)))
        self.t.put(item("A", "ok", data=b"x" * 300_000))

    def test_keys_must_be_non_empty_strings(self):
        for bad in ({"pk": "", "sk": "x"}, {"pk": "x"}, {"pk": 1, "sk": "x"}):
            with self.assertRaises(T.TableError):
                self.t.put(bad)

    def test_transaction_is_all_or_nothing(self):
        self.t.put(item("A", "1", ver=1))
        with self.assertRaises(T.TransactionCanceled) as ctx:
            self.t.transact([T.Put(item("B", "1")), T.Update("A", "1", {"set": {"ver": 2}}, ("eq", "ver", 99)), T.Put(item("C", "1"))])
        self.assertEqual(ctx.exception.reasons, [None, "ConditionalCheckFailed", None])
        self.assertIsNone(self.t.get("B", "1"))
        self.assertEqual(self.t.get("A", "1")["ver"], 1)
        self.t.transact([T.Put(item("B", "1")), T.Update("A", "1", {"set": {"ver": 2}}, ("eq", "ver", 1)), T.Put(item("C", "1"))])
        self.assertEqual((self.t.get("A", "1")["ver"], self.t.get("B", "1") is not None, self.t.get("C", "1") is not None), (2, True, True))

    def test_transaction_limits(self):
        with self.assertRaises(T.TableError):
            self.t.transact([T.Put(item("A", str(i))) for i in range(T.MAX_TX_ITEMS + 1)])
        with self.assertRaises(T.TableError):
            self.t.transact([T.Put(item("A", "same")), T.Put(item("A", "same"))])
        with self.assertRaises(T.TableError):
            self.t.transact([T.Put(item("A", str(i), data=b"x" * 390_000)) for i in range(11)])   # each fits an item; together over 4 MB
        self.assertEqual(self.t.count("A"), 0)

    def test_repeated_transaction_token_is_applied_once(self):
        ops = [T.Update("N", "x", {"add": {"n": 1}})]
        self.t.transact(ops, token="tok-1")
        self.t.transact(ops, token="tok-1")
        self.assertEqual(self.t.get("N", "x")["n"], 1)
        self.t.transact(ops, token="tok-2")
        self.assertEqual(self.t.get("N", "x")["n"], 2)

    def test_query_orders_by_sort_key_and_supports_indexes(self):
        for i in (3, 1, 2):
            self.t.put(item("P", f"E#{i}", gsi1pk="G", gsi1sk=f"{10 - i:02d}"))
        self.t.put(item("P", "OTHER"))
        self.assertEqual([r["sk"] for r in self.t.query("P", "E#")], ["E#1", "E#2", "E#3"])
        self.assertEqual([r["sk"] for r in self.t.query("P", "E#", forward=False, limit=2)], ["E#3", "E#2"])
        self.assertEqual([r["sk"] for r in self.t.query("G", index="gsi1")], ["E#3", "E#2", "E#1"])      # sparse: OTHER has no gsi1 keys

    def test_returned_items_are_copies(self):
        self.t.put(item("A", "1", box={"n": 1}))
        got = self.t.get("A", "1")
        got["box"]["n"] = 99
        self.assertEqual(self.t.get("A", "1")["box"]["n"], 1)

    def test_ttl_items_survive_until_swept(self):
        self.t.put(item("A", "1", ttl=100))
        self.assertIsNotNone(self.t.get("A", "1"), "an expired item is still returned until DynamoDB deletes it; code must check expiry itself")
        self.t.sweep_ttl(now=200)
        self.assertIsNone(self.t.get("A", "1"))

    def test_fault_injection_and_retries(self):
        self.t.inject("get", T.Throttled, times=2)
        sleeps = []
        self.assertIsNone(T.with_retries(lambda: self.t.get("A", "1"), attempts=4, sleep=sleeps.append))
        self.assertEqual(sleeps, [0.05, 0.1])
        self.t.inject("get", T.Throttled, times=5)
        with self.assertRaises(T.Throttled):
            T.with_retries(lambda: self.t.get("A", "1"), attempts=3, sleep=lambda s: None)
        self.t.inject("put", T.ConditionFailed, times=1)
        calls = []
        with self.assertRaises(T.ConditionFailed):
            T.with_retries(lambda: calls.append(1) or self.t.put(item("A", "z")), sleep=lambda s: None)
        self.assertEqual(len(calls), 1, "a failed condition is an answer, not an error to retry")


class DynamoRequestBuilding(unittest.TestCase):
    """The request half of DynamoTable, checked against the expressions DynamoDB documents. Nothing is sent."""

    def setUp(self):
        self.d = T.DynamoTable("warmlink-dev-data", client=object())

    def test_conditional_put(self):
        r = self.d.build_put(item("A", "1", n=3, ok=True, tags=["x"]), ("or", ("absent",), ("eq", "ver", 4)))
        self.assertEqual(r["ConditionExpression"], "(attribute_not_exists(#n0) OR #n1 = :v0)")
        self.assertEqual(r["ExpressionAttributeNames"], {"#n0": "pk", "#n1": "ver"})
        self.assertEqual(r["ExpressionAttributeValues"], {":v0": {"N": "4"}})
        self.assertEqual(r["Item"]["n"], {"N": "3"})
        self.assertEqual(r["Item"]["ok"], {"BOOL": True})
        self.assertEqual(r["Item"]["tags"], {"L": [{"S": "x"}]})

    def test_update_expression(self):
        r = self.d.build_update("A", "1", {"set": {"a": 1}, "add": {"n": 2}, "remove": ["gone"], "if_absent": {"first": "x"}}, ("eq", "ver", 1))
        self.assertEqual(r["UpdateExpression"], "SET #n0 = if_not_exists(#n0, :v0), #n1 = :v1 ADD #n2 :v2 REMOVE #n3")
        self.assertEqual(r["ConditionExpression"], "#n4 = :v3")
        self.assertEqual(r["ReturnValues"], "ALL_NEW")

    def test_reserved_words_are_always_aliased(self):
        r = self.d.build_update("A", "1", {"set": {"status": "x", "name": "y"}})
        self.assertNotIn("status", r["UpdateExpression"])
        self.assertIn("status", r["ExpressionAttributeNames"].values())

    def test_query_uses_consistent_reads_on_the_table_but_not_on_an_index(self):
        base = self.d.build_query("P", "E#", forward=False, limit=5)
        self.assertTrue(base["ConsistentRead"] and base["Limit"] == 5 and base["ScanIndexForward"] is False)
        self.assertIn("begins_with", base["KeyConditionExpression"])
        gsi = self.d.build_query("G", index="gsi1")
        self.assertEqual(gsi["IndexName"], "gsi1")
        self.assertNotIn("ConsistentRead", gsi, "a global secondary index cannot be read with strong consistency")

    def test_transaction_request_and_token(self):
        r = self.d.build_transact([T.Put(item("A", "1")), T.Update("A", "2", {"add": {"n": 1}}, ("eq", "n", 0)), T.Delete("A", "3", ("exists",)), T.Check("A", "4", ("attr_exists", "x"))], token="t" * 36)
        kinds = [next(iter(i)) for i in r["TransactItems"]]
        self.assertEqual(kinds, ["Put", "Update", "Delete", "ConditionCheck"])
        self.assertNotIn("ReturnValues", r["TransactItems"][1]["Update"])
        self.assertEqual(r["ClientRequestToken"], "t" * 36)
        with self.assertRaises(T.TableError):
            self.d.build_transact([T.Put(item("A", "1"))], token="t" * 37)
        with self.assertRaises(T.TableError):
            self.d.build_transact([])

    def test_attribute_round_trip(self):
        value = {"s": "text", "i": 7, "f": 1.5, "b": False, "none": None, "bytes": b"\x00\x01", "list": [1, "a", {"k": 2}]}
        self.assertEqual(T.decode(T.encode(value)), value)
        self.assertEqual(T.decode({"N": "3"}), 3)
        self.assertEqual(T.decode({"N": "3.0"}), 3.0)
        with self.assertRaises(TypeError):
            T.encode({1, 2})

    def test_error_mapping(self):
        def err(code, **extra):
            e = Exception(code)
            e.response = {"Error": {"Code": code}, **extra}
            return e

        self.assertIsInstance(T.map_error(err("ConditionalCheckFailedException")), T.ConditionFailed)
        self.assertIsInstance(T.map_error(err("ProvisionedThroughputExceededException")), T.Throttled)
        self.assertIsInstance(T.map_error(err("InternalServerError")), T.Transient)
        cancelled = T.map_error(err("TransactionCanceledException", CancellationReasons=[{"Code": "None"}, {"Code": "ConditionalCheckFailed"}]))
        self.assertTrue(cancelled.condition_failed)
        self.assertEqual(cancelled.reasons, [None, "ConditionalCheckFailed"])
        self.assertIsNone(T.map_error(Exception("plain")))

    def test_sending_goes_through_the_client_and_maps_errors(self):
        class Client:
            def __init__(self):
                self.sent = []

            def get_item(self, **kw):
                self.sent.append(("get_item", kw))
                return {"Item": {"pk": {"S": "A"}, "sk": {"S": "1"}, "n": {"N": "5"}}}

            def put_item(self, **kw):
                e = Exception("x")
                e.response = {"Error": {"Code": "ConditionalCheckFailedException"}}
                raise e

        client = Client()
        d = T.DynamoTable("t", client=client)
        self.assertEqual(d.get("A", "1"), {"pk": "A", "sk": "1", "n": 5})
        self.assertEqual(client.sent[0][1]["TableName"], "t")
        with self.assertRaises(T.ConditionFailed):
            d.put(item("A", "1"), T.absent())

    def test_boto3_is_not_imported_by_importing_the_package(self):
        self.assertNotIn("boto3", sys.modules, "importing app/aws must never pull in the AWS SDK")


if __name__ == "__main__":
    unittest.main()
