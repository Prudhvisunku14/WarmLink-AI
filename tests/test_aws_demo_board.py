"""The AWS demonstration board: configuration guards, honest failure handling, read-back verification, resume-after-restart, and the audit Lambda.

MOCK TESTS (MemoryTable, an in-memory stand-in) of the application's own logic. They prove the code paths; they do NOT prove how real DynamoDB behaves.
The same contract runs against the official DynamoDB Local in tests/test_aws_dynamodb_local.py (skipped, and reported as skipped, when no emulator is
listening), and against AWS itself only through tools/verify_aws_board.py after a real deployment.
"""

import io
import json
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tools", "tests", "."):
    sys.path.insert(0, str(ROOT / sub))
import access  # noqa: E402
import service  # noqa: E402
from aws import audit_lambda  # noqa: E402
from aws import config as cfgmod  # noqa: E402
from aws import demo_board as D  # noqa: E402
from aws import tables as T  # noqa: E402

ENV = {"WARMLINK_AWS_ENABLE": "yes"}
FUTURE = "2099-01-01T10:00"


def store(table=None):
    return D.AwsBoardStore(table or T.MemoryTable("warmlink-demo-data"), "ap-south-1")


def count_command(board, **fields):
    return {"id": "t" + str(board["version"]).zfill(8), "version": board["version"], "action": "count", "by": "DS-01", "confirmed": True, "item": "blankets",
            "city": "delhi", "name": "Hub A", "quantity": 40, "until": FUTURE, **fields}


class Configuration(unittest.TestCase):
    def test_aws_is_refused_unless_explicitly_switched_on(self):
        with self.assertRaises(cfgmod.ConfigError):
            D.configure({})

    def test_the_default_table_is_the_demo_table(self):
        config, table = D.configure(ENV)
        self.assertEqual((table, config.region), ("warmlink-demo-data", "ap-south-1"))

    def test_a_table_that_could_hold_real_or_development_data_is_refused(self):
        for prefix in ("warmlink-prod", "warmlink-dev", "warmlink-live", "other", "warmlink-demo/../x"):
            with self.assertRaises(cfgmod.ConfigError, msg=prefix):
                D.configure({**ENV, "WARMLINK_TABLE_PREFIX": prefix})
        self.assertEqual(D.configure({**ENV, "WARMLINK_TABLE_PREFIX": "warmlink-demo-check"})[1], "warmlink-demo-check-data")

    def test_a_hosted_endpoint_cannot_be_named_only_the_local_emulator(self):
        with self.assertRaises(cfgmod.ConfigError):
            D.configure({**ENV, "WARMLINK_DDB_ENDPOINT": "https://dynamodb.example.com"})

    def test_the_audit_function_must_be_a_bare_name(self):
        self.assertEqual(D.audit_function({}), "")
        self.assertEqual(D.audit_function({"WARMLINK_AUDIT_FUNCTION": "warmlink-demo-audit"}), "warmlink-demo-audit")
        for bad in ("arn:aws:lambda:ap-south-1:123456789012:function:x", "a b", "../x", "x" * 65):
            with self.assertRaises(cfgmod.ConfigError, msg=bad):
                D.audit_function({"WARMLINK_AUDIT_FUNCTION": bad})


class Persistence(unittest.TestCase):
    def setUp(self):
        self.table = T.MemoryTable("warmlink-demo-data")
        self.store = store(self.table)

    def test_it_names_itself_by_where_it_really_is(self):
        self.assertEqual(self.store.mode, "aws-cloud")
        self.assertIn("Amazon DynamoDB", self.store.name)
        local = D.AwsBoardStore(self.table, "ap-south-1", "http://127.0.0.1:8000")
        self.assertEqual(local.mode, "local-emulator")
        self.assertIn("emulator", local.name)

    def test_a_business_command_is_persisted_and_read_back_with_a_verified_hash(self):
        out = service.execute(self.store, count_command(self.store.get()))
        self.assertEqual((out["code"], out["reason"]), (200, "ok"))
        self.assertIn("Amazon DynamoDB", out["backend"])
        info = self.store.describe()
        self.assertTrue(info["persisted"] and info["verified"])
        self.assertEqual((info["revision"], info["data"], info["table"]), (1, "SIMULATED relief data", "warmlink-demo-data"))
        self.assertEqual(info["history"][0]["revision"], 1)
        self.assertEqual(self.table.get("BOARD#demo", "HEAD")["ver"], 1)                     # the record is really in the table, under the demo key only
        self.assertEqual({r["pk"] for r in self.table.scan_all()} - {"BOARD#demo"}, {r["pk"] for r in self.table.scan_all() if r["pk"].startswith("CONFLICT")})

    def test_an_empty_table_says_nothing_has_been_written(self):
        info = self.store.describe()
        self.assertEqual((info["persisted"], info["verified"], info["revision"]), (False, False, 0))

    def test_the_board_is_still_there_for_a_new_process(self):
        service.execute(self.store, count_command(self.store.get()))
        again = store(self.table)                                                           # a restart: a new object over the same table
        self.assertEqual(again.get()["version"], 1)
        self.assertEqual(again.get()["hubs"]["hub a"]["quantity"], 40)

    def test_a_stale_revision_is_refused_and_the_table_is_unchanged(self):
        first = self.store.get()
        service.execute(self.store, count_command(first))
        stale = service.execute(self.store, {**count_command(first), "id": "other0001", "quantity": 99})
        self.assertEqual((stale["code"], stale["reason"]), (409, "stale_revision"))                   # the rules refuse a form built on revision 0
        self.assertEqual(self.store.get()["hubs"]["hub a"]["quantity"], 40)
        self.assertFalse(self.store.save({**self.store.get(), "version": 2}, 0), "a conditional write on an old revision must be refused by DynamoDB")
        self.assertEqual(self.store.describe()["revision"], 1)

    def test_a_tampered_chunk_is_reported_unverified_and_never_served(self):
        service.execute(self.store, count_command(self.store.get()))
        chunk = self.table.query("BOARD#demo", "CHUNK#")[0]
        self.table.put({**chunk, "data": zlib.compress(b'{"version": 1, "hubs": {}}')})
        self.assertFalse(self.store.describe()["verified"])
        fresh = store(self.table)
        with self.assertRaises(D.StorageUnavailable) as caught:
            fresh.get()
        self.assertEqual(caught.exception.reason, "aws_integrity")

    def test_a_second_read_needs_only_the_head_item(self):
        service.execute(self.store, count_command(self.store.get()))
        fresh = store(self.table)
        fresh.get()
        before = self.table.calls["query"]
        fresh.get()
        self.assertEqual(self.table.calls["query"], before, "an unchanged generation is served from the verified copy; HEAD is still read each time")


class FailuresAreExplicit(unittest.TestCase):
    """AWS failures must reach the user as plain messages, and must never look like a successful write."""

    def setUp(self):
        self.table = T.MemoryTable("warmlink-demo-data")
        self.store = D.AwsBoardStore(self.table, "ap-south-1", sleep=lambda s: None)
        service.execute(self.store, count_command(self.store.get()))

    def error(self, exc, expect):
        mapped = D._aws_error(exc, "The change could not be written.")
        self.assertIsNotNone(mapped)
        self.assertEqual(mapped.reason, expect)
        text = str(mapped)
        self.assertNotRegex(text, r"\d{12}")                                                 # no account number
        self.assertNotRegex(text.lower(), r"secret|token|akia")
        return text

    def test_each_kind_of_aws_failure_becomes_one_plain_message(self):
        def client_error(code):
            err = type("ClientError", (Exception,), {})("boom")
            err.__class__.__module__ = "botocore.exceptions"
            err.response = {"Error": {"Code": code}}
            return err

        def named(name, module="botocore.exceptions"):
            err = type(name, (Exception,), {})("boom")
            err.__class__.__module__ = module
            return err

        self.assertIn("sign-in", self.error(named("NoCredentialsError"), "aws_credentials"))
        self.assertIn("denied", self.error(client_error("AccessDeniedException"), "aws_denied"))
        self.assertIn("does not exist", self.error(client_error("ResourceNotFoundException"), "aws_table_missing"))
        self.assertIn("Cannot reach", self.error(named("EndpointConnectionError"), "aws_unreachable"))
        self.assertIn("busy", self.error(T.Throttled("x"), "aws_busy"))
        self.assertIn("integrity", self.error(D.BoardCorrupt("x"), "aws_integrity"))
        self.assertIsNone(D._aws_error(ValueError("not an AWS problem"), "x"), "an unrelated bug must not be disguised as an AWS outage")

    def test_a_failed_write_is_not_reported_as_saved(self):
        board = self.store.get()
        self.table.inject("transact", T.Throttled, times=10)
        with self.assertRaises(D.StorageUnavailable) as caught:
            service.execute(self.store, count_command(board, id="fail00001", quantity=55))
        self.assertIn("could not be confirmed", str(caught.exception))
        self.table._faults.clear()
        self.assertEqual(self.store.get()["hubs"]["hub a"]["quantity"], 40, "the board must not show a value DynamoDB never confirmed")

    def test_a_read_failure_surfaces_instead_of_stale_data(self):
        self.table.inject("get", T.Transient, times=10)
        with self.assertRaises(D.StorageUnavailable):
            self.store.get()

    def test_describe_fails_loudly_when_aws_is_down(self):
        self.table.inject("get", T.Transient, times=10)
        with self.assertRaises(D.StorageUnavailable):
            self.store.describe()


class Resume(unittest.TestCase):
    """attach(): seed on the first run, resume after a restart, re-seed when the local demonstration was rebuilt."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "board.sqlite"
        self.local = service.SQLiteStore(path)
        self.meta = {"demo_info": {"built": "2026-12-20T10:00:00", "seed": 7}}
        demand = types.SimpleNamespace(meta_get=lambda key, default=None: self.meta.get(key, default))
        self.stores = types.SimpleNamespace(store=self.local, demand=demand, env=types.SimpleNamespace(paths={"board": path}))
        self.table = T.MemoryTable("warmlink-demo-data")
        self.real_open = D.open_table
        D.open_table = lambda config, name, create_local=True: self.table
        self.addCleanup(setattr, D, "open_table", self.real_open)
        self.logs = []

    def attach(self, **kw):
        self.stores.store = self.local
        return D.attach(self.stores, ENV, log=self.logs.append, **kw)

    def test_first_run_writes_the_simulated_board_to_dynamodb(self):
        service.execute(self.local, count_command(self.local.get()))
        ddb = self.attach()
        self.assertIs(self.stores.store, ddb)
        self.assertIs(self.stores.local_store, self.local)
        self.assertEqual(ddb.get()["hubs"]["hub a"]["quantity"], 40)
        self.assertIn("wrote the simulated", self.logs[-1])

    def test_a_restart_resumes_what_dynamodb_holds_not_the_stale_local_copy(self):
        self.attach()
        ddb = self.stores.store
        service.execute(ddb, count_command(ddb.get(), quantity=77))
        self.attach()
        self.assertEqual(self.stores.store.get()["hubs"]["hub a"]["quantity"], 77)
        self.assertIn("resumed revision", self.logs[-1])

    def test_a_rebuilt_local_demonstration_replaces_the_table_and_versions_only_increase(self):
        self.attach()
        ddb = self.stores.store
        for q in (10, 20, 30):
            service.execute(ddb, count_command(ddb.get(), quantity=q))
        high = ddb.get()["version"]
        self.meta["demo_info"] = {"built": "2026-12-20T12:00:00", "seed": 7}             # demo/ was rebuilt
        self.attach()
        self.assertGreater(self.stores.store.get()["version"], high)
        self.assertIn("wrote the simulated", self.logs[-1])

    def test_reseed_forces_a_rewrite(self):
        self.attach()
        self.attach(reseed=True)
        self.assertIn("wrote the simulated", self.logs[-1])


class AuditLambda(unittest.TestCase):
    def setUp(self):
        self.table = T.MemoryTable("warmlink-demo-data")
        self.store = store(self.table)
        service.execute(self.store, count_command(self.store.get()))

    def test_it_reads_the_stored_board_checks_the_inventory_rules_and_records_the_verdict(self):
        verdict = audit_lambda.audit(self.table, caller="test")
        self.assertTrue(verdict["ok"] and verdict["integrity_sha256"])
        self.assertEqual((verdict["revision"], verdict["totals"]["collection_points"], verdict["totals"]["blankets_in_stock"]), (1, 1, 40))
        recent = audit_lambda.last(self.table)
        self.assertEqual((recent[0]["revision"], recent[0]["checked_by"]), (1, "test"))
        self.assertEqual({r["pk"] for r in self.table.scan_all() if r["sk"].startswith("20")}, {"AUDIT#demo"}, "the audit writes AUDIT# records only")
        self.assertEqual(self.table.get("BOARD#demo", "HEAD")["ver"], 1, "the audit never changes the board")

    def test_it_finds_a_real_violation_in_the_stored_board(self):
        doc = self.store.get()
        doc["hubs"]["hub a"]["quantity"] = -5
        self.assertTrue(self.store.save({**doc, "version": 2}, 1))
        verdict = audit_lambda.audit(self.table, caller="test")
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("non-negative" in p for p in verdict["problems"]), verdict["problems"])

    def test_it_reports_a_failed_integrity_check_instead_of_passing(self):
        chunk = self.table.query("BOARD#demo", "CHUNK#")[0]
        self.table.put({**chunk, "data": zlib.compress(b'{"version": 1}')})
        verdict = audit_lambda.audit(self.table, caller="test")
        self.assertEqual((verdict["ok"], verdict["integrity_sha256"]), (False, False))

    def test_it_refuses_any_other_board_and_an_empty_table(self):
        with self.assertRaises(ValueError):
            audit_lambda.audit(self.table, board="live")
        with self.assertRaises(LookupError):
            audit_lambda.audit(T.MemoryTable("warmlink-demo-data"))

    def test_the_handler_builds_its_table_from_the_environment_only(self):
        import os
        old = {k: os.environ.get(k) for k in ("TABLE_NAME", "AWS_REGION")}
        os.environ.pop("TABLE_NAME", None)
        audit_lambda._TABLE = None
        try:
            with self.assertRaises(KeyError):
                audit_lambda.handler({}, None)
        finally:
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


class InvokingTheAudit(unittest.TestCase):
    def setUp(self):
        self.store = store()

    @staticmethod
    def client(payload, function_error=None, raises=None):
        class Fake:
            calls = []

            def invoke(self, **kw):
                Fake.calls.append(kw)
                if raises:
                    raise raises
                out = {"Payload": io.BytesIO(json.dumps(payload).encode())}
                if function_error:
                    out["FunctionError"] = function_error
                return out
        return Fake()

    def test_the_verdict_comes_back_and_the_call_is_synchronous_with_no_input_from_the_user(self):
        fake = self.client({"ok": True, "revision": 3})
        self.assertEqual(D.invoke_audit(self.store, "warmlink-demo-audit", fake), {"ok": True, "revision": 3})
        self.assertEqual(type(fake).calls[0]["InvocationType"], "RequestResponse")
        self.assertEqual(type(fake).calls[0]["Payload"], b"{}")

    def test_a_lambda_error_is_an_error_not_a_pass(self):
        with self.assertRaises(D.StorageUnavailable) as caught:
            D.invoke_audit(self.store, "f", self.client({"errorType": "KeyError"}, function_error="Unhandled"))
        self.assertEqual(caught.exception.reason, "aws_lambda_error")

    def test_the_emulator_cannot_pretend_to_be_lambda(self):
        local = D.AwsBoardStore(T.MemoryTable("warmlink-demo-data"), "ap-south-1", "http://127.0.0.1:8000")
        with self.assertRaises(D.StorageUnavailable) as caught:
            D.invoke_audit(local, "f")
        self.assertEqual(caught.exception.reason, "aws_lambda_unavailable")


class Permissions(unittest.TestCase):
    def test_the_persistence_panel_is_for_any_signed_in_role_and_the_audit_for_officers_only(self):
        ident = lambda role: types.SimpleNamespace(role=role)  # noqa: E731
        for role in ("duty_officer", "supplier", "volunteer"):
            self.assertTrue(access.role_allowed(ident(role), "GET /api/aws/board"))
        self.assertTrue(access.role_allowed(ident("duty_officer"), "POST /api/aws/audit"))
        for role in ("supplier", "volunteer", "citizen", ""):
            self.assertFalse(access.role_allowed(ident(role), "POST /api/aws/audit"), role)

    def test_no_aws_route_is_open_without_a_session(self):
        self.assertFalse(any("aws" in e for e in access.PUBLIC_ENDPOINTS))


if __name__ == "__main__":
    unittest.main()
