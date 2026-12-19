"""Phase 5D.1: check the AWS client code against the REAL botocore service models and an in-process emulator. NO NETWORK. NO AWS ACCOUNT.

Run it with a Python that has boto3, botocore and moto installed (a throwaway virtual environment; none of them is a dependency of the application):

    <venv>/python tools/validate_sdk_contracts.py [dynamodb] [integration] [stubbed] [all]

What this proves, and what it does not.

  * botocore validates every request against the service definition that AWS publishes (parameter names, types, enums, required members). A request that passes is
    well formed for the real API. It is NOT proof that AWS would accept it (permissions, quotas, account state and service-side rules are not modelled).
  * moto is an independent re-implementation of DynamoDB, SQS, EventBridge, Cognito and Secrets Manager running inside this process. It is NOT AWS: it can differ
    from the real services, and it does not model real concurrency, throttling or latency. A pass means "the code works against a second, independently written
    implementation of the documented behaviour", which catches real mistakes (wrong attribute names, expression syntax, response parsing), nothing more.
  * Services moto lacks (Amazon Location routes, Bedrock Converse) are checked with botocore's Stubber: the request is validated against the real model and a
    response built from the real output shape is fed to our parser.

A guard makes any attempt to connect to a non-loopback address fail loudly, and the number of blocked attempts is reported (it must be 0 for the tool to pass).
"""

import argparse
import collections
import json
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", ".", "tests", "tools"):
    sys.path.insert(0, str(ROOT / sub))

# fake credentials and no instance-metadata lookups, set before boto3 is imported
for key, value in (("AWS_ACCESS_KEY_ID", "testing"), ("AWS_SECRET_ACCESS_KEY", "testing"), ("AWS_SESSION_TOKEN", "testing"), ("AWS_DEFAULT_REGION", "ap-south-1"),
                   ("AWS_EC2_METADATA_DISABLED", "true"), ("WARMLINK_ROUTING", "estimate")):
    os.environ[key] = value
for key in ("AWS_PROFILE", "AWS_ENDPOINT_URL"):
    os.environ.pop(key, None)

BLOCKED = []
_real_connect = socket.socket.connect


def _guarded_connect(self, address, *a, **k):
    host = address[0] if isinstance(address, tuple) else str(address)
    if host not in ("127.0.0.1", "::1", "localhost") and not str(host).startswith("/"):
        BLOCKED.append(str(host))
        raise OSError(f"blocked by validate_sdk_contracts: refusing to connect to {host}")
    return _real_connect(self, address, *a, **k)


socket.socket.connect = _guarded_connect

import boto3  # noqa: E402
import botocore  # noqa: E402
import botocore.session  # noqa: E402
import yaml  # noqa: E402
from moto import mock_aws  # noqa: E402

REGION = "ap-south-1"
RESULTS = []          # (area, name, status, detail)


def record(area, name, status, detail=""):
    RESULTS.append((area, name, status, detail))
    print(f"[{status:7s}] {area}: {name}" + (f"  -- {detail}" if detail else ""))


def check(area, name, condition, detail=""):
    record(area, name, "PASS" if condition else "FAIL", "" if condition else detail)
    return bool(condition)


def template():
    return yaml.safe_load((ROOT / "infra" / "aws" / "template.yaml").read_text(encoding="utf-8"))


# ======================================================================================================================================
# DynamoDB
# ======================================================================================================================================
def create_table_from_template(name):
    """The emulated table is built from the TEMPLATE's own definition, so a mismatch between the template and the code's key names shows up here."""
    props = template()["Resources"]["DataTable"]["Properties"]
    ddb = boto3.client("dynamodb", region_name=REGION)
    ddb.create_table(TableName=name, BillingMode=props["BillingMode"], AttributeDefinitions=props["AttributeDefinitions"], KeySchema=props["KeySchema"],
                     GlobalSecondaryIndexes=props["GlobalSecondaryIndexes"])
    ddb.update_time_to_live(TableName=name, TimeToLiveSpecification=props["TimeToLiveSpecification"])
    return ddb


class NotApplicable(unittest.SkipTest):
    pass


def make_moto_table_class():
    from aws import tables as T

    class MotoTable(T.DynamoTable):
        """The real DynamoTable (the code that will run in Lambda) plus the few inspection helpers the unit tests use on MemoryTable."""
        seq = 0

        def __init__(self, name=None):
            MotoTable.seq += 1
            name = f"contract-{os.getpid()}-{MotoTable.seq}"
            create_table_from_template(name)
            super().__init__(name, client=boto3.client("dynamodb", region_name=REGION))
            self.calls = collections.Counter()
            self.before_write = None
            self._write_lock = threading.RLock()

        def _send(self, method, request):
            """moto does not serialise concurrent writes (its transact_write_items restores a copy of the whole table to roll back, which can erase another thread's
            commit). Real DynamoDB makes a conditional write linearizable and a transaction serializable, so the emulator is given the same guarantee here by
            running writes one at a time. Reads stay concurrent."""
            if method in ("put_item", "update_item", "delete_item", "transact_write_items"):
                with self._write_lock:
                    return super()._send(method, request)
            return super()._send(method, request)

        def inject(self, *a, **k):
            raise NotApplicable("uses MemoryTable fault injection, which an emulator cannot offer")

        def scan_all(self):
            items, token = [], None
            while True:
                r = self.client.scan(TableName=self.name, **({"ExclusiveStartKey": token} if token else {}))
                items += [{k: T.decode(v) for k, v in raw.items()} for raw in r.get("Items", [])]
                token = r.get("LastEvaluatedKey")
                if not token:
                    return items

        def count(self, pk_prefix=""):
            return sum(1 for i in self.scan_all() if i["pk"].startswith(pk_prefix))

        def sweep_ttl(self, now=None):
            now = time.time() if now is None else now
            for i in self.scan_all():
                if isinstance(i.get("ttl"), (int, float)) and i["ttl"] <= now:
                    self.client.delete_item(TableName=self.name, Key=T._key(i["pk"], i["sk"]))

    return MotoTable


class Collector(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.passed = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


ARTEFACTS = ("'boto3' unexpectedly found", "'mock' not found in 'AWS DynamoDB'")
MODULES = ("tests.test_aws_board", "tests.test_aws_approvals", "tests.test_aws_auth", "tests.test_aws_demand", "tests.test_aws_events",
           "tests.test_aws_notify_observe", "tests.test_aws_adapters", "tests.test_aws_lambda")


def run_dynamodb(modules, verbose):
    from aws import tables as T
    Moto = make_moto_table_class()
    original = T.MemoryTable
    T.MemoryTable = Moto
    summary = {}
    try:
        with mock_aws():
            loader = unittest.TestLoader()
            for name in modules:
                mod = __import__(name, fromlist=["x"])
                if getattr(mod, "MemoryTable", None) is original:
                    mod.MemoryTable = Moto
                suite = loader.loadTestsFromModule(mod)
                stream = open(os.devnull, "w") if not verbose else sys.stderr
                result = unittest.TextTestRunner(stream=stream, verbosity=0, resultclass=Collector).run(suite)
                artefacts = [(t, x) for t, x in result.failures + result.errors if any(m in x for m in ARTEFACTS)]
                result.failures = [f for f in result.failures if f not in artefacts]
                result.errors = [f for f in result.errors if f not in artefacts]
                notapp = [s for s in result.skipped if "MemoryTable fault injection" in s[1]]
                summary[name] = {"ran": result.testsRun, "passed": len(result.passed), "failed": len(result.failures) + len(result.errors),
                                 "not_applicable": len(notapp), "harness_artefacts": len(artefacts), "other_skips": len(result.skipped) - len(notapp)}
                for test, _ in artefacts:
                    record("dynamodb", test.id().replace("tests.", ""), "N/A", "asserts something that is false inside this tool (boto3 is imported here / the store is not the mock)")
                for test, text in result.failures + result.errors:
                    record("dynamodb", test.id().replace("tests.", ""), "FAIL", text.strip().splitlines()[-1][:230])
                for test, why in result.skipped:
                    record("dynamodb", test.id().replace("tests.", ""), "SKIP", why[:120])
    finally:
        T.MemoryTable = original
    for name, s in summary.items():
        print(f"    {name}: ran {s['ran']}, passed {s['passed']}, failed {s['failed']}, not applicable {s['not_applicable']}, harness artefacts {s['harness_artefacts']}, other skips {s['other_skips']}")
    total = {k: sum(s[k] for s in summary.values()) for k in ("ran", "passed", "failed", "not_applicable", "harness_artefacts", "other_skips")}
    check("dynamodb", f"repository tests through the real DynamoTable on the emulator: {total}", total["failed"] == 0)
    return total


def run_table_contract():
    """Direct checks of the template's table definition and of DynamoTable's behaviour that the unit tests cannot show."""
    from aws import tables as T
    with mock_aws():
        name = "contract-direct"
        ddb = create_table_from_template(name)
        table = T.DynamoTable(name, client=ddb)
        desc = ddb.describe_table(TableName=name)["Table"]
        check("dynamodb", "key schema is pk/sk and both indexes exist as the code addresses them",
              [k["AttributeName"] for k in desc["KeySchema"]] == ["pk", "sk"] and sorted(i["IndexName"] for i in desc["GlobalSecondaryIndexes"]) == ["gsi1", "gsi2"])
        # a conditional put loses cleanly
        table.put({"pk": "X#1", "sk": "A", "v": 1}, T.absent())
        try:
            table.put({"pk": "X#1", "sk": "A", "v": 2}, T.absent())
            check("dynamodb", "second conditional put is refused", False, "no error")
        except T.ConditionFailed:
            check("dynamodb", "second conditional put is refused (ConditionalCheckFailed mapped to ConditionFailed)", True)
        # a transaction with one failing condition writes nothing and reports which
        try:
            table.transact([T.Put({"pk": "X#2", "sk": "A", "v": 1}, T.absent()), T.Put({"pk": "X#1", "sk": "A", "v": 3}, T.absent())])
            check("dynamodb", "failing transaction is cancelled", False, "no error")
        except T.TransactionCanceled as exc:
            check("dynamodb", "failing transaction is cancelled and flagged as a condition failure", exc.condition_failed)
        check("dynamodb", "a cancelled transaction wrote nothing", table.get("X#2", "A") is None)
        # a repeated client request token: DynamoDB treats it as a replay. moto does not implement tokens, so this cannot be shown here.
        record("dynamodb", "a replayed ClientRequestToken is acknowledged without a second write", "SKIP",
               "moto does not implement ClientRequestToken (checked in its source); needs real DynamoDB. The request is validated against the real model by every transaction above.")
        # index query through gsi1, ordering and a begins_with
        for i in range(5):
            table.put({"pk": f"Q#{i}", "sk": "A", "gsi1pk": "LIST", "gsi1sk": f"{i:03d}"})
        rows = table.query("LIST", index="gsi1")
        check("dynamodb", "query through gsi1 returns rows in sort-key order", [r["gsi1sk"] for r in rows] == ["000", "001", "002", "003", "004"])
        rows = table.query("LIST", index="gsi1", forward=False, limit=2)
        check("dynamodb", "descending query with a limit", [r["gsi1sk"] for r in rows] == ["004", "003"])
        # item size limit: 400 KB
        try:
            table.put({"pk": "BIG#1", "sk": "A", "blob": "x" * 410_000})
            check("dynamodb", "an item over 400 KB is refused", False, "accepted")
        except T.TableError as exc:
            check("dynamodb", f"an item over 400 KB is refused ({type(exc).__name__})", True)


# ======================================================================================================================================
# End to end through from_environment(): real boto3 clients against the emulator
# ======================================================================================================================================
def moto_jwks():
    import gzip
    import moto.cognitoidp as pkg
    path = Path(pkg.__file__).parent / "resources" / "jwks-public.json.gz"
    return json.loads(gzip.decompress(path.read_bytes()))


def run_integration():
    import io
    import contextlib
    from aws import cognito, events
    from aws import lambda_handler as L

    with mock_aws():
        prefix = "warmlink-contract"
        create_table_from_template(f"{prefix}-data")
        sm = boto3.client("secretsmanager", region_name=REGION)
        arns = {n: sm.create_secret(Name=f"wl/{n}", SecretString=f"{n}-value-" + "x" * 40)["ARN"] for n in ("csrf", "origin", "approvals")}
        idp = boto3.client("cognito-idp", region_name=REGION)
        pool = idp.create_user_pool(PoolName="contract", AdminCreateUserConfig={"AllowAdminCreateUserOnly": True})["UserPool"]["Id"]
        client = idp.create_user_pool_client(UserPoolId=pool, ClientName="server", GenerateSecret=False,
                                             ExplicitAuthFlows=["ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"])["UserPoolClient"]["ClientId"]
        for g in ("duty-officers", "suppliers", "volunteers"):
            idp.create_group(UserPoolId=pool, GroupName=g)
        eb = boto3.client("events", region_name=REGION)
        eb.create_event_bus(Name="wl-contract")
        sqs = boto3.client("sqs", region_name=REGION)
        qurl = sqs.create_queue(QueueName="wl-contract-events")["QueueUrl"]
        qarn = sqs.get_queue_attributes(QueueUrl=qurl, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        eb.put_rule(Name="app", EventBusName="wl-contract", EventPattern=json.dumps({"source": ["warmlink.app"]}), State="ENABLED")
        eb.put_targets(Rule="app", EventBusName="wl-contract", Targets=[{"Id": "q", "Arn": qarn, "InputPath": "$.detail"}])

        env = {"WARMLINK_AWS_ENABLE": "yes", "WARMLINK_BACKEND": "dynamodb", "WARMLINK_AUTH_PROVIDER": "cognito", "WARMLINK_ENV": "dev", "WARMLINK_AWS_REGION": REGION,
               "WARMLINK_TABLE_PREFIX": prefix, "WARMLINK_COGNITO_POOL_ID": pool, "WARMLINK_COGNITO_CLIENT_ID": client, "WARMLINK_EVENT_BUS": "wl-contract",
               "WARMLINK_QUEUE_URL": qurl, "WARMLINK_ALLOWED_ORIGINS": "https://app.example.test", "WARMLINK_CSRF_SECRET_ARN": arns["csrf"],
               "WARMLINK_ORIGIN_SECRET_ARN": arns["origin"], "WARMLINK_APPROVALS_SECRET_ARN": arns["approvals"]}
        cognito.fetch_jwks = lambda region, pool_id, **k: moto_jwks()
        origin_value = sm.get_secret_value(SecretId=arns["origin"])["SecretString"]
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet):
            try:
                rt = L.from_environment(env)
            except Exception as exc:
                record("integration", "from_environment builds the runtime with real boto3 clients", "FAIL", f"{type(exc).__name__}: {exc}")
                return
        check("integration", "from_environment builds the runtime with real boto3 clients (table, secrets, bus, queue, Cognito)", rt.table.kind == "dynamodb")
        check("integration", "the three secrets were read through Secrets Manager (plain strings, as the template generates them)", rt.origin_secret == origin_value)

        def event(method, path, body=None, cookies=None, csrf=None, ip="198.51.100.20"):
            hdr = {"content-type": "application/json", "origin": "https://app.example.test", "x-origin-verify": origin_value, "cloudfront-viewer-address": f"{ip}:4444"}
            if csrf:
                hdr["x-csrf-token"] = csrf
            return {"version": "2.0", "rawPath": path, "rawQueryString": "", "headers": hdr, "cookies": cookies or [], "body": json.dumps(body) if body is not None else "",
                    "isBase64Encoded": False, "requestContext": {"requestId": "contract-req-1", "http": {"method": method, "path": path, "sourceIp": "130.176.0.1"}}}

        def call(*a, **k):
            with contextlib.redirect_stdout(quiet):
                return L.invoke_web(rt, event(*a, **k))

        out = call("GET", "/api/public")
        check("integration", "GET /api/public through the real runtime", out["statusCode"] == 200, out["body"][:200])
        with contextlib.redirect_stdout(quiet):
            out = L.invoke_web(rt, {**event("GET", "/api/public"), "headers": {"origin": "https://app.example.test"}})
        check("integration", "a request without the origin-verify value is refused", out["statusCode"] == 403)

        email = "officer1@example.invalid"
        password = "Test-only-Passphrase-1"
        try:
            import aws_bootstrap_officer as bootstrap
            answers = iter([rt.config.table_name, email, "Officer", "OFF-1"])
            with contextlib.redirect_stdout(quiet):
                aid = bootstrap.create_first_officer(rt, ask=lambda prompt="": next(answers), reader=lambda prompt="": password)
            check("integration", "the bootstrap command creates the account record, the Cognito user, a permanent password and the group", bool(aid))
        except Exception as exc:
            record("integration", "create_account creates the Cognito user, sets a permanent password and adds the group", "FAIL", f"{type(exc).__name__}: {exc}")
            return
        groups = [g["GroupName"] for g in idp.admin_list_groups_for_user(UserPoolId=pool, Username=email)["Groups"]]
        check("integration", f"the officer is in the duty-officers group in the emulated pool (groups: {groups})", groups == ["duty-officers"])
        out = call("POST", "/api/auth/login", {"email": email, "password": password})
        ok = out["statusCode"] == 200
        check("integration", "sign-in: AdminInitiateAuth -> tokens -> RS256 verification -> cookie", ok, out["body"][:300])
        if not ok:
            return
        cookie = next(c for c in out["cookies"] if c.startswith("wl_session=")).split(";")[0]
        csrf = json.loads(out["body"])["csrf"]
        check("integration", "the cookie is HttpOnly, Secure and SameSite=Strict", all(f in next(c for c in out["cookies"] if c.startswith("wl_session=")) for f in ("HttpOnly", "Secure", "SameSite=Strict")))
        me = call("GET", "/api/auth/me", cookies=[cookie])
        check("integration", "the cookie authenticates the officer", me["statusCode"] == 200 and json.loads(me["body"]).get("account", {}).get("role") == "duty_officer", me["body"][:200])
        check("integration", "a state-changing call without the CSRF token is refused", call("POST", "/api/auth/logout", {}, cookies=[cookie])["statusCode"] in (400, 403))
        # a suspended account loses access even though its token is still valid (the application refuses to suspend the LAST active officer, so use a second one)
        other = "officer2@example.invalid"
        rt.auth.create_account(other, password, "duty_officer", "Officer Two", "OFF-2", {}, "active", "bootstrap")
        out2 = call("POST", "/api/auth/login", {"email": other, "password": password}, ip="198.51.100.21")
        cookie2 = next(c for c in out2["cookies"] if c.startswith("wl_session=")).split(";")[0]
        check("integration", "a second officer signs in", call("GET", "/api/auth/me", cookies=[cookie2])["statusCode"] == 200)
        try:
            rt.auth.set_status("contract-test", rt.accounts.id_by_email(email), "suspended")
            rt.auth.set_status("contract-test", rt.accounts.id_by_email(other), "suspended")
            check("integration", "the application refuses to suspend the last active officer", False, "both were suspended")
        except Exception as exc:
            check("integration", f"the application refuses to suspend the last active officer ({type(exc).__name__})", "last" in str(exc).lower() or "one active" in str(exc).lower())
        me2 = call("GET", "/api/auth/me", cookies=[cookie])
        check("integration", "after suspension the first officer's still-valid token no longer works", me2["statusCode"] in (401, 403), f"{me2['statusCode']} {me2['body'][:120]}")
        users = {u["Username"]: u["Enabled"] for u in idp.list_users(UserPoolId=pool)["Users"]}
        check("integration", f"the suspended user is also disabled in the emulated pool ({users.get(email)})", users.get(email) is False)

        # EventBridge -> SQS -> consumer
        ev = events.make_event("report.escalated", "report:contract-1", {"report_ref": "REP-CONTRACT-1", "urgency": "high"})
        rt.bus.publish_batch([ev])
        raw = rt.queue.receive(10)
        check("integration", "PutEvents on the bus is delivered to the SQS queue by the rule", len(raw) == 1, f"{len(raw)} messages")
        if raw:
            body = json.loads(raw[0]["body"])
            shape = "bare event (InputPath honoured by the emulator)" if body.get("id") == ev["id"] else "EventBridge wrapper"
            record("integration", f"delivered body shape in the emulator: {shape}", "INFO", "")
            check("integration", "unwrap() yields our event whichever shape arrives, with our id", events.unwrap(body).get("id") == ev["id"])
            seen = []
            rt.consumer.handlers["report.escalated"] = lambda e: seen.append(e["id"])
            fn = events.sqs_handler(rt.consumer)
            record_ = {"Records": [{"messageId": raw[0]["messageId"], "body": raw[0]["body"]}]}
            with contextlib.redirect_stdout(quiet):
                res = fn(record_)
                res2 = fn(record_)
            check("integration", "the consumer handled it once and treats a second delivery as a duplicate", seen == [ev["id"]] and res == {"batchItemFailures": []} and res2 == {"batchItemFailures": []}, f"{seen} {res} {res2}")
        for task in ("reconcile", "health", "maintenance"):
            with contextlib.redirect_stdout(quiet):
                try:
                    L.run_schedule(rt, task)
                    check("integration", f"scheduled task '{task}' runs against the emulated services", True)
                except Exception as exc:
                    record("integration", f"scheduled task '{task}' runs against the emulated services", "FAIL", f"{type(exc).__name__}: {str(exc)[:200]}")


# ======================================================================================================================================
# Services moto does not cover: validate against the real models with botocore's Stubber (no request is ever sent)
# ======================================================================================================================================

def minimal(shape, depth=0):
    """The smallest value the real output model accepts for `shape` (every required member filled with a placeholder)."""
    import datetime
    kind = shape.type_name
    if kind == "structure":
        return {n: minimal(m, depth + 1) for n, m in shape.members.items() if n in shape.required_members}
    if kind == "list":
        return [minimal(shape.member, depth + 1) for _ in range(int(shape.metadata.get("min", 0)))]
    if kind == "map":
        return {}
    if kind == "string":
        return list(shape.enum)[0] if getattr(shape, "enum", None) else "x"
    if kind in ("integer", "long"):
        return 0
    if kind in ("double", "float"):
        return 0.0
    if kind == "boolean":
        return False
    if kind == "timestamp":
        return datetime.datetime(2026, 1, 1)
    return "x"


def run_stubbed():
    import time as _time
    from botocore.stub import ANY, Stubber
    from botocore.validate import validate_parameters
    from botocore.exceptions import ParamValidationError
    from aws import bedrock, notifications, routing_aws
    from aws.config import load

    def client(service):
        return boto3.client(service, region_name=REGION)

    def valid(service, operation, params):
        model = botocore.session.get_session().get_service_model(service).operation_model(operation)
        try:
            validate_parameters(params, model.input_shape)
            return True, ""
        except ParamValidationError as exc:
            return False, str(exc)[:300]

    # ---- Amazon Location Service routes ----------------------------------------------------------------------------------------------
    cfg = load({"WARMLINK_AWS_ENABLE": "yes", "WARMLINK_LOCATION_ALLOW": "yes", "WARMLINK_AWS_REGION": REGION})
    a, b = {"lat": 28.6517, "lon": 77.1909, "state": "verified"}, {"lat": 28.6600, "lon": 77.2100, "state": "reported"}
    probe = routing_aws.AmazonLocationProvider(cfg, client("geo-routes"))
    for vehicle in routing_aws.MODES:
        ok, why = valid("geo-routes", "CalculateRoutes", probe.request(a, b, vehicle))
        check("stubbed", f"Location CalculateRoutes request for '{vehicle}' is valid against the real model", ok, why)
    leg_shape = botocore.session.get_session().get_service_model("geo-routes").operation_model("CalculateRoutes").output_shape.members["Routes"].member.members["Legs"].member
    VEH = minimal(leg_shape.members["VehicleLegDetails"])
    VEH["Summary"] = {"Overview": {"Distance": 3420, "Duration": 612}}
    sample = {"LegGeometryFormat": "Simple", "Notices": [], "PricingBucket": "RoutesBucket", "Routes": [{"MajorRoadLabels": [], "Summary": {"Distance": 3420, "Duration": 612},
              "Legs": [{"Geometry": {"LineString": [[77.1909, 28.6517], [77.2, 28.655], [77.21, 28.66]]}, "TravelMode": "Car", "Type": "Vehicle",
                        "VehicleLegDetails": VEH}]}]}
    gc = client("geo-routes")
    with Stubber(gc) as stub:
        provider = routing_aws.AmazonLocationProvider(cfg, gc)
        stub.add_response("calculate_routes", sample, expected_params=provider.request(a, b, "car"))
        r = provider.route(a, b, "car")
        ok = r["status"] == "ok" and abs(r["km"] - 3.42) < 1e-9 and r["minutes"] == 11
        check("stubbed", "a response shaped like the real output model is parsed (3.42 km, 612 s rounded up to 11 min, geometry reversed to lat/lon)", ok, str(r)[:300])
        check("stubbed", "the answer is labelled as a road route with the no-departure-time caveat", r["kind"] == "road" and "Amazon Location" in r["detail"], str(r)[:200])
        stub.add_client_error("calculate_routes", service_error_code="ThrottlingException", http_status_code=429)
        r2 = routing_aws.AmazonLocationProvider(cfg, gc).route(a, {**b, "lat": 28.67}, "car")
        check("stubbed", "a throttling error becomes 'unavailable' and nothing is substituted", r2["status"] == "unavailable", str(r2)[:200])
        stub.assert_no_pending_responses()

    # ---- Amazon Bedrock Converse ------------------------------------------------------------------------------------------------------
    bcfg = load({"WARMLINK_AWS_ENABLE": "yes", "WARMLINK_BEDROCK_ALLOW_INVOKE": "yes", "WARMLINK_BEDROCK_MODEL_ID": "amazon.nova-lite-v1:0", "WARMLINK_AWS_REGION": REGION})
    bc = client("bedrock-runtime")
    advisory = bedrock.BedrockModelAdvisory(bcfg, bc)
    ok, why = valid("bedrock-runtime", "Converse", advisory.request(advisory.report_prompt({"notes": "man sleeping outside, very cold", "people": 1})))
    check("stubbed", "Bedrock Converse request is valid against the real model", ok, why)
    reply = {"output": {"message": {"role": "assistant", "content": [{"text": json.dumps({"labels": ["cold_exposure"], "summary": "A person is outside in the cold.", "approve": True})}]}},
             "stopReason": "end_turn", "usage": {"inputTokens": 120, "outputTokens": 30, "totalTokens": 150}, "metrics": {"latencyMs": 400}}
    with Stubber(bc) as stub:
        stub.add_response("converse", reply)
        out = advisory.classify_report({"notes": "man sleeping outside, very cold", "people": 1})
        check("stubbed", "a Converse-shaped answer is parsed and anything beyond labels and summary is dropped", "approve" not in out and out["advisory"] is True, str(out))
        stub.assert_no_pending_responses()

    # ---- SES and SNS request builders (nothing is sent: the Stubber answers) --------------------------------------------------------
    ncfg = load({"WARMLINK_AWS_ENABLE": "yes", "WARMLINK_NOTIFY_LIVE": "yes", "WARMLINK_NOTIFY_PROVIDER": "ses", "WARMLINK_AWS_REGION": REGION})
    msg = notifications.Message("test", "A pickup needs a driver", "Please check the app.")
    ses = client("ses")
    sender = notifications.SesProvider(ncfg, "alerts@example.invalid", ses)
    ok, why = valid("ses", "SendEmail", sender.request("someone@example.invalid", msg))
    check("stubbed", "SES SendEmail request is valid against the real model", ok, why)
    with Stubber(ses) as stub:
        stub.add_response("send_email", {"MessageId": "stub-ses-id"}, expected_params=sender.request("someone@example.invalid", msg))
        check("stubbed", "SES provider returns the id from a SendEmail-shaped answer (stubbed, nothing sent)", sender.send("r", "someone@example.invalid", msg)["id"] == "stub-ses-id")
    sns = client("sns")
    sms = notifications.SnsProvider(ncfg, sns)
    ok, why = valid("sns", "Publish", sms.request("+911234567890", msg))
    check("stubbed", "SNS Publish request is valid against the real model", ok, why)
    with Stubber(sns) as stub:
        stub.add_response("publish", {"MessageId": "stub-sns-id"}, expected_params=sms.request("+911234567890", msg))
        check("stubbed", "SNS provider returns the id from a Publish-shaped answer (stubbed, nothing sent)", sms.send("r", "+911234567890", msg)["id"] == "stub-sns-id")

    # ---- the Cognito public calls the provider can make (no HTTP route uses them yet) -------------------------------------------------
    idp = client("cognito-idp")
    for op, params in (("ForgotPassword", {"ClientId": "c" * 10, "Username": "a@b.co"}),
                       ("ConfirmForgotPassword", {"ClientId": "c" * 10, "Username": "a@b.co", "ConfirmationCode": "123456", "Password": "x" * 12}),
                       ("ChangePassword", {"PreviousPassword": "x" * 12, "ProposedPassword": "y" * 12, "AccessToken": "t" * 20}),
                       ("AdminInitiateAuth", {"UserPoolId": "ap-south-1_AbCdEfGhI", "ClientId": "c" * 10, "AuthFlow": "ADMIN_USER_PASSWORD_AUTH", "AuthParameters": {"USERNAME": "a@b.co", "PASSWORD": "x" * 12}})):
        ok, why = valid("cognito-idp", op, params)
        check("stubbed", f"Cognito {op} request shape is valid against the real model", ok, why)
    del idp, _time

    # ---- the read-only preflight (tools/aws_preflight.py): the REAL tool code drives Stubber-backed clients, so every request it builds is validated -----
    sys.path.insert(0, str(ROOT / "tools"))
    import aws_preflight as pf
    sess = botocore.session.get_session()

    def stubbed(service, region=REGION):
        c = boto3.client(service, region_name=region)
        return c, Stubber(c)

    def shape(service, op):
        return sess.get_service_model(service).operation_model(op).output_shape

    acct = "123456789012"
    sso = f"arn:aws:sts::{acct}:assumed-role/AWSReservedSSO_Dev_abc123/person"
    n_sim = -(-len(pf.proposal_actions()) // 50)
    parts = {s: stubbed(s) for s in ("sts", "iam", "freetier", "billing", "budgets", "lambda", "cloudformation", "dynamodb")}
    parts["freetier"] = stubbed("freetier", "us-east-1")
    parts["billing"] = stubbed("billing", "us-east-1")
    parts["budgets"] = stubbed("budgets", "us-east-1")
    role = minimal(shape("iam", "GetRole"))
    role["Role"].update({"Path": "/aws-reserved/sso.amazonaws.com/", "RoleName": "AWSReservedSSO_Dev_abc123", "RoleId": "AROA" + "X" * 17,
                         "Arn": f"arn:aws:iam::{acct}:role/aws-reserved/sso.amazonaws.com/AWSReservedSSO_Dev_abc123"})
    sim = lambda **kw: {"EvaluationResults": [{"EvalActionName": a, "EvalDecision": "allowed", "MatchedStatements": [], "MissingContextValues": []} for a in kw["ActionNames"]]}  # noqa: E731
    parts["sts"][1].add_response("get_caller_identity", {"UserId": "x", "Account": acct, "Arn": sso}, expected_params={})
    parts["iam"][1].add_response("get_role", role, expected_params={"RoleName": "AWSReservedSSO_Dev_abc123"})
    for i in range(n_sim):
        chunk = pf.proposal_actions()[i * 50:(i + 1) * 50]
        parts["iam"][1].add_response("simulate_principal_policy", sim(ActionNames=chunk), expected_params={"PolicySourceArn": role["Role"]["Arn"], "ActionNames": chunk, "ResourceArns": ["*"]})
    parts["freetier"][1].add_response("get_account_plan_state", {"accountId": acct, "accountPlanType": "PAID", "accountPlanStatus": "ACTIVE",
                                                                  "accountPlanRemainingCredits": {"amount": 80.5, "unit": "USD"}}, expected_params={})
    cr = minimal(shape("billing", "GetCredits").members["credits"].member)
    cr.update({"creditType": "PROMOTIONAL", "remainingAmount": {"currencyCode": "USD", "currencyAmount": "80.50"}, "applicableProductNames": ["AWS Lambda"]})
    parts["billing"][1].add_response("get_credits", {"credits": [cr]}, expected_params={"accountId": acct, "startDate": ANY, "endDate": ANY})
    parts["budgets"][1].add_response("describe_budgets", {"Budgets": []}, expected_params={"AccountId": acct})
    parts["lambda"][1].add_response("get_account_settings", {"AccountLimit": {"ConcurrentExecutions": 1000, "UnreservedConcurrentExecutions": 1000}}, expected_params={})
    parts["cloudformation"][1].add_response("list_stacks", {"StackSummaries": []}, expected_params={})
    parts["dynamodb"][1].add_response("list_tables", {"TableNames": []}, expected_params={})
    lines = []
    for _, st in parts.values():
        st.activate()
    try:
        rep = pf.run({k: v[0] for k, v in parts.items()}, REGION, env={}, out=lines.append)
        pending = []
        for k, (_, st) in parts.items():
            try:
                st.assert_no_pending_responses()
            except AssertionError as exc:
                pending.append(f"{k}: {str(exc)[:120]}")
    finally:
        for _, st in parts.values():
            st.deactivate()
    status = {r[0]: r[1] for r in rep.rows}
    check("stubbed", "preflight: every request it builds (identity, role, policy simulation, plan, credits, budgets, Lambda limit, stacks, tables) passes the real models and is exactly what was expected",
          not pending and all(status.get(k) == "OK" for k in ("identity", "account plan", "permission simulation", "lambda concurrency", "stacks", "tables")),
          "; ".join(pending) + " | " + " | ".join(ln[:230] for ln in lines if "LIMITED" in ln or "WARN" in ln))
    check("stubbed", "preflight: the credit line is read from a GetCredits-shaped answer and the account number appears masked only", any("80.50" in ln for ln in lines) and acct not in "\n".join(lines))


# ======================================================================================================================================
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("areas", nargs="*", default=["all"])
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    areas = set(args.areas)
    every = "all" in areas
    print(f"boto3 {boto3.__version__} | botocore {botocore.__version__} | python {sys.version.split()[0]}")
    if every or "dynamodb" in areas:
        run_table_contract()
        run_dynamodb(MODULES, args.verbose)
    for extra in ("integration", "stubbed"):
        if every or extra in areas:
            fn = globals().get(f"run_{extra}")
            if fn:
                fn()
    check("guard", f"no attempt to reach a non-loopback address (blocked: {len(BLOCKED)})", not BLOCKED, ", ".join(BLOCKED[:5]))
    bad = [r for r in RESULTS if r[2] == "FAIL"]
    print(f"\n{sum(1 for r in RESULTS if r[2] == 'PASS')} checks passed, {len(bad)} failed, {sum(1 for r in RESULTS if r[2] == 'SKIP')} skipped")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
