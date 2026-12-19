"""Phase 5C: the Lambda adapter against the real request handler (run.build) over DynamoDB-shaped storage and a fake Cognito. MOCK TESTS.

What is real here: the application's own `Web` handler, its routing, role checks, CSRF check, origin check, approval engine and board rules, the Cognito token
verification code, the repositories' conditional writes. What is stand-in: DynamoDB (MemoryTable), Cognito (tests/awshelp.FakeCognito, throwaway signing key),
API Gateway (a hand-built payload-2.0 event), EventBridge/SQS (in-memory). Nothing here proves how API Gateway, CloudFront or Cognito behave.
"""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tests", "."):
    sys.path.insert(0, str(ROOT / sub))
import demo  # noqa: E402
from aws import config as cfgmod  # noqa: E402
from aws import events as E  # noqa: E402
from aws import lambda_handler as L  # noqa: E402
from aws import tables as T  # noqa: E402
from awshelp import FakeCognito, RsaKey  # noqa: E402

PW = "Test-only-Passphrase-1"
POOL, CLIENT, REGION = "ap-south-1_TestPool1", "testclientid123", "ap-south-1"
ORIGIN = "https://app.example.test"
SECRET = "origin-verify-test-value-0001"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def make_runtime(origin_secret=None, bus=None, env=None):
    clock = Clock()
    key = RsaKey.shared("a")
    config = cfgmod.load({"WARMLINK_ALLOWED_ORIGINS": ORIGIN, "WARMLINK_COGNITO_POOL_ID": POOL, "WARMLINK_COGNITO_CLIENT_ID": CLIENT, "WARMLINK_AWS_REGION": REGION, **(env or {})})
    table = T.MemoryTable()
    cognito = FakeCognito(key, POOL, CLIENT, REGION, clock=clock)
    stream = io.StringIO()
    rt = L.assemble(config, table=table, cognito_client=cognito, jwks_loader=lambda: key.jwks(), csrf_key="c" * 32, origin_secret=origin_secret, clock=clock, bus=bus, log_stream=stream)
    demo.ensure_public(rt.board, True, log=lambda *_: None)
    rt.cognito, rt.stream, rt.test_clock = cognito, stream, clock
    return rt


def event(method, path, body=None, headers=None, cookies=None, query="", ip="203.0.113.7", request_id="req-abcdef12", b64=False):
    raw = json.dumps(body) if body is not None else ""
    h = {"content-type": "application/json", "origin": ORIGIN, **{k.lower(): v for k, v in (headers or {}).items()}}
    return {"version": "2.0", "rawPath": path, "rawQueryString": query, "headers": h, "cookies": cookies or [], "body": raw, "isBase64Encoded": b64,
            "requestContext": {"requestId": request_id, "http": {"method": method, "path": path, "sourceIp": ip}}}


def quiet(test):
    """Metric lines and start-up notes go to stdout in a Lambda; keep them out of the test report. Tests that inspect them capture their own."""
    buf = io.StringIO()
    manager = contextlib.redirect_stdout(buf)
    manager.__enter__()
    test.addCleanup(manager.__exit__, None, None, None)


class Base(unittest.TestCase):
    secret = None

    def setUp(self):
        quiet(self)

    @classmethod
    def setUpClass(cls):
        cls.rt = make_runtime(cls.secret)

    _n = [0]

    def call(self, method, path, body=None, **kw):
        if "ip" not in kw:                       # each call is a different viewer unless a test says otherwise, so rate limits do not leak between tests
            self._n[0] += 1
            kw["ip"] = f"198.18.{self._n[0] // 250}.{self._n[0] % 250 + 1}"
        if self.secret:
            kw.setdefault("headers", {}).setdefault("x-origin-verify", self.secret)
        return L.invoke_web(self.rt, event(method, path, body, **kw))

    def account(self, role, n, status="active"):
        extra = {"duty_officer": ("Officer", f"OFF-{n}", {}), "supplier": ("Seva Trust", f"SEVA-{n}", {"org_type": "ngo", "collection_area": "Karol Bagh"}),
                 "volunteer": (f"Volunteer {n}", f"VOL-{n}", {"service_area": "Karol Bagh", "vehicle_type": "car", "capacity": 20, "availability": "weekday_evening"})}[role]
        email = f"{role}{n}@example.invalid"
        if self.rt.accounts.id_by_email(email):
            return email
        self.rt.auth.create_account(email, PW, role, extra[0], extra[1], extra[2], status, "bootstrap")
        return email

    def login(self, email):
        out = self.call("POST", "/api/auth/login", {"email": email, "password": PW})
        self.assertEqual(out["statusCode"], 200, out["body"])
        cookie = next(c for c in out["cookies"] if c.startswith("wl_session="))
        return out, cookie.split(";")[0], json.loads(out["body"])["csrf"]


class Contract(Base):
    def test_public_endpoint_works_without_a_session_and_says_it_is_not_demo(self):
        out = self.call("GET", "/api/public", query="city=delhi")
        self.assertEqual(out["statusCode"], 200)
        self.assertFalse(json.loads(out["body"])["mode"]["demo"])
        self.assertEqual(out["headers"]["Content-Type"].split(";")[0], "application/json")
        self.assertEqual(out["headers"]["Cache-Control"], "no-store")
        self.assertIn("max-age", out["headers"]["Strict-Transport-Security"])

    def test_only_api_paths_and_only_get_and_post(self):
        self.assertEqual(self.call("GET", "/index.html")["statusCode"], 404)
        self.assertEqual(self.call("GET", "/")["statusCode"], 404)
        for m in ("PUT", "DELETE", "PATCH", "OPTIONS"):
            out = self.call(m, "/api/public")
            self.assertEqual((out["statusCode"], out["headers"]["Allow"]), (405, "GET, POST"), m)

    def test_unknown_city_and_unknown_api_path(self):
        self.assertEqual(self.call("GET", "/api/public", query="city=atlantis")["statusCode"], 400)
        self.assertEqual(self.call("GET", "/api/nothing-here")["statusCode"], 404)

    def test_oversized_body_is_refused_before_the_application_sees_it(self):
        big = event("POST", "/api/auth/login", {"email": "a@b.co", "password": "x" * 300_000})
        self.assertEqual(L.invoke_web(self.rt, big)["statusCode"], 413)

    def test_base64_bodies_are_decoded(self):
        import base64
        e = event("POST", "/api/auth/login", None)
        e["body"], e["isBase64Encoded"] = base64.b64encode(json.dumps({"email": "nobody@example.invalid", "password": PW}).encode()).decode(), True
        out = L.invoke_web(self.rt, e)
        self.assertEqual(out["statusCode"], 401, "decoded and processed as a normal failed sign-in")

    def test_correlation_id_is_adopted_replaced_and_returned(self):
        self.assertEqual(self.call("GET", "/api/public", headers={"x-correlation-id": "client-corr-0001"})["headers"]["X-Correlation-Id"], "client-corr-0001")
        self.assertEqual(self.call("GET", "/api/public", headers={"x-correlation-id": "<script>"}, request_id="gateway-req-77")["headers"]["X-Correlation-Id"], "gateway-req-77")


class SignInAndSession(Base):
    def test_login_sets_a_hardened_cookie_and_returns_csrf_not_the_token(self):
        email = self.account("duty_officer", 1)
        out, cookie, csrf = self.login(email)
        attrs = [c for c in out["cookies"] if c.startswith("wl_session=")][0]
        for part in ("HttpOnly", "SameSite=Strict", "Secure", "Path=/"):
            self.assertIn(part, attrs)
        self.assertNotIn(cookie.split("=", 1)[1], out["body"], "the session token is never in the JSON body")
        self.assertTrue(csrf)

    def test_wrong_password_and_unknown_user_look_the_same(self):
        email = self.account("duty_officer", 50)      # its own account: five wrong attempts lock one account for 15 minutes
        a = self.call("POST", "/api/auth/login", {"email": email, "password": "wrong-password-1"})
        b = self.call("POST", "/api/auth/login", {"email": "ghost@example.invalid", "password": "wrong-password-1"})
        self.assertEqual((a["statusCode"], json.loads(a["body"])["error"]), (b["statusCode"], json.loads(b["body"])["error"]))
        self.assertNotIn("cookies", a)

    def test_session_cookie_authenticates_and_bearer_works_without_a_cookie(self):
        email = self.account("duty_officer", 1)
        _, cookie, _ = self.login(email)
        self.assertEqual(self.call("GET", "/api/account", cookies=[cookie])["statusCode"] in (200, 404), True)
        board = self.call("GET", "/api", cookies=[cookie])
        self.assertEqual(board["statusCode"], 200, board["body"])
        bearer = self.call("GET", "/api", headers={"authorization": "Bearer " + cookie.split("=", 1)[1]})
        self.assertEqual(bearer["statusCode"], 200)
        self.assertEqual(self.call("GET", "/api", headers={"authorization": "Bearer not-a-token"})["statusCode"], 401)
        self.assertEqual(self.call("GET", "/api")["statusCode"], 401)

    def test_a_tampered_or_foreign_cookie_is_refused(self):
        email = self.account("duty_officer", 1)
        _, cookie, _ = self.login(email)
        token = cookie.split("=", 1)[1]
        for bad in (token[:-4] + "AAAA", "x" + token, token + "x", token.rsplit(".", 1)[0] + ".", "a.b.c"):
            self.assertEqual(self.call("GET", "/api", cookies=["wl_session=" + bad])["statusCode"], 401)

    def test_the_demo_cookie_name_is_not_accepted(self):
        email = self.account("duty_officer", 1)
        _, cookie, _ = self.login(email)
        self.assertEqual(self.call("GET", "/api", cookies=["wl_demo_session=" + cookie.split("=", 1)[1]])["statusCode"], 401)

    def test_suspension_takes_effect_on_the_next_request(self):
        officer = self.account("duty_officer", 1)
        email = self.account("volunteer", 91)
        _, cookie, _ = self.login(email)
        self.assertEqual(self.call("GET", "/api", cookies=[cookie])["statusCode"], 200)
        oid, vid = self.rt.accounts.id_by_email(officer), self.rt.accounts.id_by_email(email)
        self.rt.auth.set_status(oid, vid, "suspended")
        self.assertEqual(self.call("GET", "/api", cookies=[cookie])["statusCode"], 401)
        self.rt.auth.set_status(oid, vid, "active")

    def test_logout_ends_the_session(self):
        email = self.account("duty_officer", 1)
        _, cookie, csrf = self.login(email)
        out = self.call("POST", "/api/auth/logout", {}, cookies=[cookie], headers={"x-csrf-token": csrf})
        self.assertEqual(out["statusCode"], 200, out["body"])
        self.assertEqual(self.call("GET", "/api", cookies=[cookie])["statusCode"], 401)


class StateChangingRequests(Base):
    def test_origin_and_csrf_are_enforced_like_the_local_server(self):
        email = self.account("duty_officer", 1)
        _, cookie, csrf = self.login(email)
        body = {"action": "count"}
        no_csrf = self.call("POST", "/api", body, cookies=[cookie])
        self.assertEqual((no_csrf["statusCode"], json.loads(no_csrf["body"])["reason"]), (403, "csrf"))
        bad_csrf = self.call("POST", "/api", body, cookies=[cookie], headers={"x-csrf-token": "x" * len(csrf)})
        self.assertEqual(bad_csrf["statusCode"], 403)
        for origin in ("https://evil.example", "http://app.example.test", "null", ""):
            out = self.call("POST", "/api", body, cookies=[cookie], headers={"x-csrf-token": csrf, "origin": origin})
            self.assertEqual(out["statusCode"], 403, origin)
        wrong_type = event("POST", "/api", body, cookies=[cookie], headers={"x-csrf-token": csrf, "content-type": "text/plain"})
        self.assertEqual(L.invoke_web(self.rt, wrong_type)["statusCode"], 403)
        ok = self.call("POST", "/api", body, cookies=[cookie], headers={"x-csrf-token": csrf})
        self.assertNotEqual(ok["statusCode"], 403, ok["body"])

    def test_with_no_configured_origin_every_post_is_refused(self):
        rt = make_runtime(env={"WARMLINK_ALLOWED_ORIGINS": ""})
        out = L.invoke_web(rt, event("POST", "/api/auth/login", {"email": "a@b.co", "password": PW}))
        self.assertEqual(out["statusCode"], 403)


class RoleIsolation(Base):
    def test_each_role_reaches_only_its_own_endpoints(self):
        sessions = {}
        for role, n in (("duty_officer", 1), ("supplier", 2), ("volunteer", 3)):
            _, cookie, csrf = self.login(self.account(role, n))
            sessions[role] = (cookie, csrf)
        officer_only = [("GET", "/api/officer/directory"), ("GET", "/api/officer/audit"), ("GET", "/api/demand/summary"), ("GET", "/api/automation/summary"), ("GET", "/api/analysis")]
        for method, path in officer_only:
            self.assertEqual(self.call(method, path, cookies=[sessions["duty_officer"][0]])["statusCode"] in (200, 501), True, path)
            for role in ("supplier", "volunteer"):
                self.assertEqual(self.call(method, path, cookies=[sessions[role][0]])["statusCode"], 403, f"{role} {path}")
            self.assertEqual(self.call(method, path)["statusCode"], 401, path)
        for role in ("supplier", "volunteer"):
            cookie, csrf = sessions[role]
            out = self.call("POST", "/api/officer/decision", {"decision": "approve", "account_id": "x"}, cookies=[cookie], headers={"x-csrf-token": csrf})
            self.assertEqual(out["statusCode"], 403, role)
            out = self.call("POST", "/api/automation/settings", {"dispatch": "post"}, cookies=[cookie], headers={"x-csrf-token": csrf})
            self.assertEqual(out["statusCode"], 403, role)

    def test_an_officers_role_cannot_be_claimed_in_a_registration(self):
        out = self.call("POST", "/api/auth/register", {"role": "duty_officer", "email": "sneaky@example.invalid", "password": PW, "display_name": "Sneaky", "invitation": "nope"})
        self.assertGreaterEqual(out["statusCode"], 400)
        self.assertIsNone(self.rt.accounts.id_by_email("sneaky@example.invalid"))

    def test_demo_endpoints_do_not_exist_in_the_cloud_application(self):
        _, cookie, csrf = self.login(self.account("duty_officer", 1))
        for path in ("/api/demo/state", "/api/demo/reset", "/api/demo/scenario"):
            for method in ("GET", "POST"):
                out = self.call(method, path, {} if method == "POST" else None, cookies=[cookie], headers={"x-csrf-token": csrf})
                self.assertIn(out["statusCode"], (403, 404, 405), (method, path, out["body"]))
        _, cookie2, _ = self.login(self.account("duty_officer", 1))
        self.assertFalse(json.loads(self.call("GET", "/api/public")["body"])["mode"]["demo"])


class RegistrationStillGoesThroughTheApprovalEngine(Base):
    def test_cognito_registration_creates_a_pending_account_not_an_active_one(self):
        for n, (role, extra) in enumerate((("supplier", {"org_name": "Seva Trust", "org_code": "SEVA-77", "org_type": "ngo", "collection_area": "Karol Bagh"}),
                                           ("volunteer", {"display_name": "Rohan Test", "service_area": "Karol Bagh", "vehicle_type": "car", "capacity": 20, "availability": "weekday_evening"}))):
            email = f"new{role}@example.invalid"
            out = self.call("POST", "/api/auth/register", {"role": role, "email": email, "password": PW, **extra}, ip=f"198.51.100.{n + 1}")
            self.assertEqual(out["statusCode"], 201, out["body"])
            aid = self.rt.accounts.id_by_email(email)
            self.assertIsNotNone(aid)
            self.assertEqual(self.rt.accounts.get(aid).status, "pending", "an unverified registration is never active")
            signed = self.call("POST", "/api/auth/login", {"email": email, "password": PW})
            self.assertGreaterEqual(signed["statusCode"], 400, "a pending account cannot sign in")
            self.assertNotIn("cookies", signed)
            ev = self.rt.approvals.current("supplier_registration" if role == "supplier" else "volunteer_registration", aid)
            self.assertIsNotNone(ev, "the rule engine evaluated the registration")
            self.assertNotEqual(ev["decision"], "auto_approved", "no enrolment code and no verified contact: the rules do not approve it")

    def test_a_pending_account_gets_no_cognito_session_even_with_the_right_password(self):
        email = "pendingperson@example.invalid"
        self.rt.auth.create_account(email, PW, "supplier", "Pending Org", "PEND-1", {"org_type": "ngo", "collection_area": "x"}, "pending", None)
        out = self.call("POST", "/api/auth/login", {"email": email, "password": PW})
        self.assertNotIn("cookies", out)
        self.assertGreaterEqual(out["statusCode"], 400)


class OriginVerificationAndClientAddress(unittest.TestCase):
    def setUp(self):
        quiet(self)

    def test_requests_without_the_cloudfront_secret_are_refused(self):
        rt = make_runtime(origin_secret=SECRET)
        for headers in ({}, {"x-origin-verify": "wrong"}, {"x-origin-verify": SECRET[:-1]}):
            self.assertEqual(L.invoke_web(rt, event("GET", "/api/public", headers=headers))["statusCode"], 403, headers)
        ok = L.invoke_web(rt, event("GET", "/api/public", headers={"x-origin-verify": SECRET}))
        self.assertEqual(ok["statusCode"], 200)
        self.assertNotIn(SECRET, json.dumps(ok), "the secret is never echoed")

    def test_client_ip_uses_the_trusted_position_from_the_right(self):
        self.assertEqual(L.client_ip({"x-forwarded-for": "198.51.100.9, 130.176.0.1"}, "130.176.0.1", 1), "198.51.100.9")
        forged = {"x-forwarded-for": "1.2.3.4, 198.51.100.9, 130.176.0.1"}
        self.assertEqual(L.client_ip(forged, "130.176.0.1", 1), "198.51.100.9", "a forged leading entry is ignored")
        self.assertEqual(L.client_ip({}, "130.176.0.1", 1), "130.176.0.1")
        self.assertEqual(L.client_ip({"x-forwarded-for": "<script>, 130.176.0.1"}, "130.176.0.1", 1), "130.176.0.1")
        self.assertEqual(L.client_ip({"x-forwarded-for": "198.51.100.9"}, "130.176.0.1", 0), "130.176.0.1", "no trusted proxy: the socket address")

    def test_viewer_address_header_is_used_only_after_the_origin_check(self):
        h = {"cloudfront-viewer-address": "198.51.100.77:46532", "x-forwarded-for": "203.0.113.5, 130.176.0.1"}
        self.assertEqual(L.client_ip(h, "130.176.0.1", 1, verified=True), "198.51.100.77")
        self.assertEqual(L.client_ip(h, "130.176.0.1", 1, verified=False), "203.0.113.5", "not verified: the header is ignored")
        v6 = {"cloudfront-viewer-address": "2001:db8::1:46532"}
        self.assertEqual(L.client_ip(v6, "130.176.0.1", 1, verified=True), "2001:db8::1")
        for bad in ("<script>:1", "", "not an address", ":::"):
            self.assertEqual(L.client_ip({"cloudfront-viewer-address": bad}, "130.176.0.1", 1, verified=True), "130.176.0.1", bad)
        self.assertEqual(L.client_ip(h, "130.176.0.1", 0, verified=True), "130.176.0.1", "no trusted proxy configured: the socket address")

    def test_rate_limits_follow_the_viewer_not_the_edge(self):
        def attempts(viewer):
            codes = []
            for i in range(30):
                e = event("POST", "/api/auth/login", {"email": f"ghost{i}{viewer(i)}@example.invalid", "password": "wrong-password-1"}, ip="130.176.0.1")
                e["headers"]["x-forwarded-for"] = f"{viewer(i)}, 130.176.0.1"
                codes.append(L.invoke_web(rt, e)["statusCode"])
            return codes
        rt = make_runtime()
        self.assertNotIn(429, attempts(lambda i: f"198.51.100.{i}"), "thirty different viewers behind one edge address are not throttled together")
        rt = make_runtime()
        self.assertIn(429, attempts(lambda i: "198.51.100.200"), "one viewer is throttled")


class LoggingAndMetrics(Base):
    def test_nothing_secret_reaches_the_log_or_the_metric_lines(self):
        email = self.account("duty_officer", 1)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out, cookie, csrf = self.login(email)
            self.call("GET", "/api", cookies=[cookie])
            self.call("POST", "/api/auth/login", {"email": email, "password": "Wrong-password-2"})
        text = buf.getvalue() + self.rt.stream.getvalue()
        token = cookie.split("=", 1)[1]
        for banned in (PW, "Wrong-password-2", token, token[:40], csrf, email, "203.0.113.7"):
            self.assertNotIn(banned, text, banned[:12])
        lines = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
        self.assertTrue(any(line.get("event") == "request" for line in lines))
        self.assertTrue(any("_aws" in line for line in lines), "metric lines were written")
        self.assertTrue(all("correlation_id" in line for line in lines if line.get("event") == "request"))
        paths = [line.get("route") for line in lines if line.get("event") == "request"]
        self.assertTrue(all(p and "?" not in p for p in paths))


class OtherEntryPoints(unittest.TestCase):
    def setUp(self):
        quiet(self)

    def test_events_handler_reports_only_failed_records_and_never_writes_the_board(self):
        rt = make_runtime()
        before = json.dumps(rt.board.get(), sort_keys=True)
        good = E.make_event("pickup.created", "p", {"pickup": "p", "qty": 3, "revision": 1}, id=E.event_id("pickup.created", "x1"))
        out = E.sqs_handler(rt.consumer)({"Records": [{"messageId": "m1", "body": json.dumps(good)}, {"messageId": "m2", "body": "garbage"}]})
        self.assertEqual(out, {"batchItemFailures": [{"itemIdentifier": "m2"}]})
        self.assertEqual(json.dumps(rt.board.get(), sort_keys=True), before)

    def test_scheduled_relay_publishes_and_reconcile_makes_events_from_the_board_log(self):
        bus = E.MemoryBus()
        rt = make_runtime(bus=bus)
        rt.outbox.add(E.make_event("backup.required", "p", {"pickup": "p", "spare_backups": 0}, id=E.event_id("backup.required", "y1")))
        out = L.run_schedule(rt, "relay")
        self.assertEqual((out["relay"]["sent"], out["relay"]["pending"]), (1, 0))
        self.assertEqual(len(bus.published), 1)
        self.assertIn("new_events", L.run_schedule(rt, "reconcile")["reconcile"])

    def test_scheduled_relay_without_a_bus_says_so_and_keeps_the_events(self):
        rt = make_runtime()
        rt.outbox.add(E.make_event("backup.required", "p", {"pickup": "p", "spare_backups": 0}, id=E.event_id("backup.required", "y2")))
        out = L.run_schedule(rt, "relay")
        self.assertEqual(out["relay"]["pending"], 1)
        self.assertIn("skipped", out["relay"])

    def test_maintenance_verifies_every_audit_chain_and_reports_a_tampered_entry(self):
        rt = make_runtime()
        for i in range(3):
            rt.approvals.audit("rule-engine", "automation_error", "x", f"r{i}", "", {"error": "boom"})
        rt.notifier.log.append("system", "sent", "n", "r1")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            clean = L.audit_health(rt)
        self.assertEqual(clean["broken"], {})
        self.assertGreaterEqual(clean["entries"]["approvals"], 3)
        self.assertIn('"AuditChainBroken":0', buf.getvalue().replace(" ", ""))
        # an administrator rewrites one entry's body directly in the table (no application path can do this)
        key = ("AUDIT#approvals", f"{2:012d}")
        item = rt.table.get(*key)
        rt.table.put({**item, "body": item["body"].replace("boom", "edited")})        # an unconditional put: what an administrator of the table could do
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            bad = L.audit_health(rt)
        self.assertEqual(list(bad["broken"]), ["approvals"])
        self.assertIn('"AuditChainBroken":1', buf.getvalue().replace(" ", ""))
        logged = rt.stream.getvalue()
        self.assertIn("audit_chain_broken", logged)
        self.assertNotIn("edited", logged + buf.getvalue(), "the log names the stream, never the entry")

    def test_health_task_publishes_the_difference_in_failure_counts_not_the_running_total(self):
        rt = make_runtime()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            first = L.run_schedule(rt, "health")["health"]
            rt.approvals.audit("rule-engine", "automation_error", "x", "r1", "", {"error": "boom"})
            rt.approvals.audit("rule-engine", "dispatch_error", "dispatch", "", "", {"error": "boom"})
            rt.approvals.audit("rule-engine", "dispatch_error", "dispatch", "", "", {"error": "boom"})
            second = L.run_schedule(rt, "health")["health"]
            third = L.run_schedule(rt, "health")["health"]
        self.assertEqual((first["automation_error"], first["dispatch_error"]), (0, 0))
        self.assertEqual((second["automation_error"], second["dispatch_error"]), (1, 2))
        self.assertEqual((third["automation_error"], third["dispatch_error"]), (0, 0), "a failure is reported once")
        emitted = [json.loads(line) for line in buf.getvalue().splitlines() if line.startswith("{")]
        self.assertEqual([e["ApprovalFailures"] for e in emitted if "ApprovalFailures" in e], [0, 1, 0])
        self.assertEqual([e["DispatchFailures"] for e in emitted if "DispatchFailures" in e], [0, 2, 0])

    def test_no_sqlite_file_is_created_and_the_demo_world_is_never_built(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            here = os.getcwd()
            os.chdir(d)
            try:
                rt = make_runtime()
                L.invoke_web(rt, event("GET", "/api/public"))
                self.assertEqual(os.listdir(d), [], "the Lambda path opened no local database")
            finally:
                os.chdir(here)
        self.assertFalse(rt.app.demo_on)
        self.assertIsNone(rt.app.stores)

    def test_maintenance_and_unknown_tasks(self):
        rt = make_runtime()
        out = L.run_schedule(rt, "maintenance")
        self.assertEqual(sorted(out), ["audit", "board_gc", "cognito_sync", "purge", "sweep", "task"])
        with self.assertRaises(ValueError):
            L.run_schedule(rt, "format-everything")

    def test_the_real_entry_points_refuse_to_start_without_aws_switched_on(self):
        for env in ({}, {"WARMLINK_BACKEND": "dynamodb", "WARMLINK_AUTH_PROVIDER": "cognito"}):
            with self.assertRaises(cfgmod.ConfigError):
                L.from_environment(env)
        self.assertNotIn("boto3", sys.modules)
        with self.assertRaises(cfgmod.ConfigError):
            L.from_environment({"WARMLINK_AWS_ENABLE": "yes"})


if __name__ == "__main__":
    unittest.main()
