"""The board store against the OFFICIAL DynamoDB Local (a real DynamoDB API over HTTP), not the in-memory stand-in.

    docker run -d --name warmlink-ddb-local -p 127.0.0.1:8000:8000 amazon/dynamodb-local -jar DynamoDBLocal.jar -sharedDb -inMemory
    py -3.12 -X utf8 -B -m unittest tests.test_aws_dynamodb_local

What this is: the real boto3 request building, expression syntax, transactions, conditional writes and consistent reads of `DynamoTable` and
`DynamoBoardStore`, executed by Amazon's own emulator. What it is NOT: the AWS cloud (billing, IAM, throttling, Regions and latency are not
modelled). Without an emulator listening on WARMLINK_TEST_DDB_ENDPOINT (default http://127.0.0.1:8000) every test is SKIPPED and reported as skipped.
Every test uses its own throw-away table and removes it afterwards.
"""

import json
import os
import secrets
import socket
import sys
import threading
import unittest
import zlib
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tools", "tests", "."):
    sys.path.insert(0, str(ROOT / sub))
import plan  # noqa: E402
import service  # noqa: E402
from aws import audit_lambda  # noqa: E402
from aws import board_store as B  # noqa: E402
from aws import demo_board as D  # noqa: E402
from aws import tables as T  # noqa: E402

ENDPOINT = os.environ.get("WARMLINK_TEST_DDB_ENDPOINT", "http://127.0.0.1:8000")


_SDK_BEFORE = {name for name in sys.modules if name.split(".")[0] in ("boto3", "botocore", "s3transfer", "jmespath")}


def tearDownModule():
    # Other tests assert that boto3 was never imported by the local application; this module imports it on purpose, so leave no trace.
    for name in [n for n in sys.modules if n.split(".")[0] in ("boto3", "botocore", "s3transfer", "jmespath") and n not in _SDK_BEFORE]:
        del sys.modules[name]


def reachable():
    u = urlparse(ENDPOINT)
    try:
        with socket.create_connection((u.hostname, u.port or 80), timeout=1):
            return True
    except OSError:
        return False


def boto_available():
    # find_spec, never an import: other tests assert that nothing has imported boto3 while the suite is being collected
    import importlib.util
    return importlib.util.find_spec("boto3") is not None


@unittest.skipUnless(boto_available(), "boto3 is not installed (pip install -r requirements-aws.txt)")
@unittest.skipUnless(reachable(), f"no DynamoDB Local is listening on {ENDPOINT}")
class OnRealDynamoDbLocal(unittest.TestCase):
    def setUp(self):
        import boto3
        self.name = f"warmlink-demo-test-{secrets.token_hex(4)}-data"
        self.client = boto3.client("dynamodb", region_name="ap-south-1", endpoint_url=ENDPOINT, **D.LOCAL_CREDENTIALS)
        D._create_local_table(self.client, self.name)
        self.addCleanup(lambda: self.client.delete_table(TableName=self.name))
        self.table = T.DynamoTable(self.name, client=self.client)
        self.store = B.DynamoBoardStore(self.table, board="demo", sleep=lambda s: None)

    def commit(self, store, versions):
        doc = store.get()
        for v in versions:
            doc = {**doc, "version": v, "log": doc["log"] + [{"n": v}]}
            self.assertTrue(store.save(doc, v - 1))
        return doc

    # -- DynamoTable: the request building, executed by a real server ---------------------------------------------------------------
    def test_table_operations_conditions_updates_queries_and_transactions(self):
        t = self.table
        t.put({"pk": "P", "sk": "a", "n": 1, "flag": True, "blob": b"\x00\x01", "nested": {"x": [1, 2.5, None]}}, T.absent())
        with self.assertRaises(T.ConditionFailed):
            t.put({"pk": "P", "sk": "a", "n": 2}, T.absent())
        self.assertEqual(t.get("P", "a")["nested"], {"x": [1, 2.5, None]})
        self.assertEqual(t.get("P", "a")["blob"], b"\x00\x01")
        self.assertEqual(t.update("P", "a", {"add": {"n": 5}, "set": {"s": "x"}}, ("eq", "n", 1))["n"], 6)
        with self.assertRaises(T.ConditionFailed):
            t.update("P", "a", {"add": {"n": 1}}, ("eq", "n", 1))
        for i in range(30):
            t.put({"pk": "Q", "sk": f"{i:03d}", "pad": "x" * 20000})                         # ~600 KB: forces a paged Query
        rows = t.query("Q", "0")
        self.assertEqual(len(rows), 30)
        self.assertEqual([r["sk"] for r in t.query("Q", "0", forward=False, limit=3)], ["029", "028", "027"])
        both = [T.Put({"pk": "R", "sk": "1", "v": 1}, T.absent()), T.Put({"pk": "R", "sk": "2", "v": 2}, T.absent())]
        token = secrets.token_hex(8)         # tokens are remembered by the server for ~10 minutes, so each run needs its own
        t.transact(both, token=token)
        t.transact(both, token=token)      # a retry after a lost response: the same token and request is acknowledged, not applied (or refused) twice
        self.assertEqual(t.get("R", "1")["v"], 1)
        with self.assertRaises(T.TransactionCanceled) as caught:
            t.transact([T.Put({"pk": "R", "sk": "3", "v": 3}, T.absent()), T.Put({"pk": "R", "sk": "1", "v": 7}, T.absent())])
        self.assertTrue(caught.exception.condition_failed)
        self.assertIsNone(t.get("R", "3"), "a cancelled transaction applies nothing")
        t.delete("R", "2", T.exists())
        self.assertIsNone(t.get("R", "2"))

    # -- the board ---------------------------------------------------------------------------------------------------------------------
    def test_board_round_trip_revisions_and_stale_writes(self):
        self.commit(self.store, [1, 2, 3])
        self.assertEqual(self.store.get()["version"], 3)
        self.assertFalse(self.store.save({**self.store.get(), "version": 4}, 1))
        self.assertEqual([r["ver"] for r in self.store.revisions()], [3, 2, 1])
        self.assertEqual(B.DynamoBoardStore(self.table, board="demo").get()["version"], 3)    # a new object (a restart) sees it

    def test_a_board_larger_than_one_chunk_is_stored_and_read_back_whole(self):
        doc = {**plan.initial(), "version": 1, "log": [{"blob": secrets.token_hex(50)} for _ in range(12_000)]}
        self.assertGreater(len(zlib.compress(json.dumps(doc).encode())), B.CHUNK_BYTES)
        self.assertTrue(self.store.save(doc, 0))
        self.assertGreater(self.table.get("BOARD#demo", "HEAD")["n"], 1)
        self.assertEqual(self.store.get(), doc)

    def test_eight_real_writers_one_revision_exactly_one_commit(self):
        doc = self.store.get()
        gate, results = threading.Barrier(8), []

        def write(i):
            own = B.DynamoBoardStore(self.table, board="demo", sleep=lambda s: None)
            gate.wait(10)
            results.append(own.save({**doc, "version": 1, "log": [{"writer": i}]}, 0))
        threads = [threading.Thread(target=write, args=(i,)) for i in range(8)]
        [x.start() for x in threads]
        [x.join(30) for x in threads]
        self.assertEqual(sorted(results), [False] * 7 + [True])
        self.assertEqual(self.store.get()["version"], 1)
        self.assertEqual(len(self.store.get()["log"]), 1)

    def test_garbage_collection_cannot_delete_a_generation_committed_while_it_runs(self):
        """The audited race, deterministic, against real DynamoDB: a writer commits between GC's read of HEAD and its listing of the chunks."""
        self.commit(self.store, [1, 2, 3])
        fired, real_head = [], self.store._head

        def head_then_writer_commits():
            head = real_head()
            if not fired:
                fired.append(1)
                other = B.DynamoBoardStore(self.table, board="demo", sleep=lambda s: None)
                doc = other.get()
                self.assertTrue(other.save({**doc, "version": 4, "log": doc["log"] + [{"n": 4}]}, 3))
            return head

        self.store._head = head_then_writer_commits
        self.store.collect_garbage()
        self.store._head = real_head
        self.assertEqual(fired, [1])
        board = B.DynamoBoardStore(self.table, board="demo").get()
        self.assertEqual((board["version"], [e["n"] for e in board["log"]]), (4, [1, 2, 3, 4]))

    # -- the AWS demonstration store and the audit ---------------------------------------------------------------------------------------
    def test_the_demo_store_persists_a_real_business_command_and_the_audit_reads_it_back(self):
        ddb = D.AwsBoardStore(self.table, "ap-south-1", ENDPOINT)
        out = service.execute(ddb, {"id": "t00000001", "version": 0, "action": "count", "by": "DS-01", "confirmed": True, "item": "blankets", "city": "delhi",
                                    "name": "Hub A", "quantity": 40, "until": "2099-01-01T10:00"})
        self.assertEqual((out["code"], out["reason"]), (200, "ok"))
        info = ddb.describe()
        self.assertTrue(info["persisted"] and info["verified"])
        self.assertEqual((info["revision"], info["mode"]), (1, "local-emulator"))
        verdict = audit_lambda.audit(self.table, caller="dynamodb-local-test")
        self.assertTrue(verdict["ok"])
        self.assertEqual(verdict["totals"]["blankets_in_stock"], 40)
        self.assertEqual(audit_lambda.last(self.table)[0]["revision"], 1)
        self.assertEqual(D.AwsBoardStore(self.table, "ap-south-1", ENDPOINT).get()["hubs"]["hub a"]["quantity"], 40)

    def test_a_missing_table_is_reported_in_plain_words(self):
        ghost = D.AwsBoardStore(T.DynamoTable("warmlink-demo-does-not-exist-data", client=self.client), "ap-south-1", ENDPOINT)
        with self.assertRaises(D.StorageUnavailable) as caught:
            ghost.get()
        self.assertEqual(caught.exception.reason, "aws_table_missing")


if __name__ == "__main__":
    unittest.main()
