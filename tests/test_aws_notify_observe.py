"""Phase 5C: notifications (in-app, mock email/SMS, SES/SNS adapters that refuse to send) and structured logging.

MOCK tests. No message is sent anywhere. The SES and SNS classes are exercised against a fake client for request shape only, after the live-sending
switches are set in a configuration object; nothing reaches a network.
"""

import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

from aws import config as cfg  # noqa: E402
from aws import notifications as N  # noqa: E402
from aws import observability as O  # noqa: E402
from aws.tables import MemoryTable  # noqa: E402
from tests.test_aws_approvals import race  # noqa: E402


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def message(**kw):
    return N.Message(**{"kind": "pickup.created", "title": "A pickup was posted", "body": "12 blankets are waiting.", "event_id": "ev-0001", **kw})


class Providers(unittest.TestCase):
    def setUp(self):
        self.table, self.clock = MemoryTable(), Clock()
        self.contacts = {("a1", "email"): ("person@example.org", True), ("a1", "sms"): ("+911234567890", True), ("a2", "email"): ("other@example.org", False)}
        self.config = cfg.load({"WARMLINK_NOTIFY_PROVIDER": "mock"})
        self.providers = N.providers_for(self.config, self.table, clock=self.clock)
        self.n = N.Notifier(self.table, self.providers, lambda a, c: self.contacts.get((a, c), (None, False)), clock=self.clock)

    def test_in_app_is_the_default_and_a_person_sees_it(self):
        out = self.n.notify("a1", message())
        self.assertEqual(out, {"in_app": "sent"})
        rows = self.providers["in_app"].list("a1")
        self.assertEqual((len(rows), rows[0]["title"], rows[0]["read"]), (1, "A pickup was posted", 0))
        self.assertTrue(self.providers["in_app"].mark_read("a1", rows[0]["id"]))
        self.assertEqual(self.providers["in_app"].list("a1", unread_only=True), [])
        self.assertFalse(self.providers["in_app"].mark_read("a1", "nope"))

    def test_email_and_sms_need_opt_in_and_a_verified_contact(self):
        m = message()
        self.assertEqual(self.n.notify("a1", m, ("email", "sms")), {"email": "not_opted_in", "sms": "not_opted_in"})
        self.n.set_preferences("a1", {"email": True, "sms": True})
        self.assertEqual(self.n.notify("a1", m, ("email", "sms")), {"email": "simulated", "sms": "simulated"})
        self.n.set_preferences("a2", {"email": True})
        self.assertEqual(self.n.notify("a2", message(event_id="ev-0002"), ("email",)), {"email": "no_verified_contact"})
        self.assertEqual(self.n.notify("nobody", message(event_id="ev-0003"), ("email",)), {"email": "not_opted_in"})

    def test_mock_providers_record_a_hash_of_the_address_never_the_address(self):
        self.n.set_preferences("a1", {"email": True})
        self.n.notify("a1", message(), ("email",))
        stored = json.dumps(self.table.scan_all(), default=str)
        self.assertNotIn("person@example.org", stored)
        self.assertEqual(len(self.providers["email"].outbox()), 1)
        self.assertTrue(self.providers["email"].simulated)

    def test_a_redelivered_event_does_not_notify_twice(self):
        m = message()
        self.assertEqual(self.n.notify("a1", m), {"in_app": "sent"})
        self.assertEqual(self.n.notify("a1", m), {"in_app": "duplicate"})
        self.assertEqual(len(self.providers["in_app"].list("a1")), 1)
        self.assertEqual(self.n.notify("a1", message(event_id="ev-0009")), {"in_app": "sent"})

    def test_simultaneous_duplicates_send_once(self):
        m = message(event_id="ev-race")
        out = race(8, lambda i: self.n.notify("a1", m), self.table)
        self.assertEqual(sorted(v["in_app"] for s, v in out if s == "ok").count("sent"), 1)
        self.assertEqual(len(self.providers["in_app"].list("a1")), 1)

    def test_rate_limit_then_window_reset(self):
        self.n.set_preferences("a1", {"sms": True})
        results = [self.n.notify("a1", message(event_id=f"ev-{i:04d}"), ("sms",))["sms"] for i in range(5)]
        self.assertEqual(results, ["simulated"] * 3 + ["rate_limited"] * 2)
        self.clock.t += 3601
        self.assertEqual(self.n.notify("a1", message(event_id="ev-later"), ("sms",)), {"sms": "simulated"})

    def test_a_rate_limited_message_can_be_retried_later(self):
        self.n.set_preferences("a1", {"sms": True})
        for i in range(3):
            self.n.notify("a1", message(event_id=f"ev-{i:04d}"), ("sms",))
        self.assertEqual(self.n.notify("a1", message(event_id="ev-blocked"), ("sms",)), {"sms": "rate_limited"})
        self.clock.t += 3601
        self.assertEqual(self.n.notify("a1", message(event_id="ev-blocked"), ("sms",)), {"sms": "simulated"}, "the claim was released, so the retry is not a duplicate")

    def test_audit_records_outcomes_without_addresses_or_text(self):
        self.n.set_preferences("a1", {"email": True})
        self.n.notify("a1", message(), ("email", "sms"))
        rows = self.n.log.rows(50)
        self.assertTrue(rows)
        text = json.dumps(rows, default=str)
        for banned in ("person@example.org", "+911234567890", "12 blankets", "A pickup was posted"):
            self.assertNotIn(banned, text)
        self.assertEqual(self.n.log.verify()[0], True)

    def test_message_text_is_scrubbed(self):
        m = N.Message("x", "Your code is 482913", "Use token eyJabcdefghijklmnop.qrstuvwxyz012345.abcdefghijkl or mail me@example.org or call 9876543210 password=hunter2")
        text = m.title + m.body
        for banned in ("482913", "eyJabc", "me@example.org", "9876543210", "hunter2"):
            self.assertNotIn(banned, text)

    def test_preferences_cannot_turn_off_the_in_app_list_or_set_unknown_channels(self):
        prefs = self.n.set_preferences("a1", {"in_app": False, "pigeon": True, "email": "yes"})
        self.assertEqual(prefs, {"in_app": True, "email": False, "sms": False})

    def test_no_provider_for_a_channel(self):
        plain = N.Notifier(MemoryTable(), {"in_app": N.InAppProvider(MemoryTable())})
        self.assertEqual(plain.notify("a1", message(), ("email",)), {"email": "no_provider"})


class FakeSes:
    def __init__(self):
        self.calls = []

    def send_email(self, **kw):
        self.calls.append(kw)
        return {"MessageId": "ses-1"}


class FakeSns:
    def __init__(self):
        self.calls = []

    def publish(self, **kw):
        self.calls.append(kw)
        return {"MessageId": "sns-1"}


class LiveProvidersAreFenced(unittest.TestCase):
    def test_default_and_partial_configurations_cannot_build_a_live_provider(self):
        for env in ({}, {"WARMLINK_AWS_ENABLE": "yes"}, {"WARMLINK_NOTIFY_LIVE": "yes"}):
            config = cfg.load({"WARMLINK_NOTIFY_PROVIDER": "ses", **env})
            with self.assertRaises(N.SendRefused, msg=str(env)):
                N.SesProvider(config, "alerts@example.org", FakeSes())
            with self.assertRaises(N.SendRefused):
                N.providers_for(config, MemoryTable(), sender="alerts@example.org")
            with self.assertRaises(N.SendRefused):
                N.SnsProvider(config, FakeSns())

    def test_with_both_switches_the_request_shapes_are_right_and_nothing_else_is_called(self):
        config = cfg.load({"WARMLINK_NOTIFY_PROVIDER": "ses", "WARMLINK_AWS_ENABLE": "yes", "WARMLINK_NOTIFY_LIVE": "yes"})
        ses, sns = FakeSes(), FakeSns()
        email, sms = N.SesProvider(config, "alerts@example.org", ses, configuration_set="wl"), N.SnsProvider(config, sns)
        m = message(body="Short text")
        self.assertEqual(email.send("a1", "person@example.org", m)["id"], "ses-1")
        req = ses.calls[0]
        self.assertEqual((req["Source"], req["Destination"], req["ConfigurationSetName"]), ("alerts@example.org", {"ToAddresses": ["person@example.org"]}, "wl"))
        self.assertEqual(sms.send("a1", "+911234567890", m)["id"], "sns-1")
        self.assertEqual(sns.calls[0]["MessageAttributes"]["AWS.SNS.SMS.SMSType"]["StringValue"], "Transactional")
        self.assertLessEqual(len(sns.calls[0]["Message"]), 140)
        with self.assertRaises(N.SendRefused):
            sms.send("a1", "9876543210", m)
        with self.assertRaises(N.SendRefused):
            N.SesProvider(config, "not-an-address", ses)

    def test_the_mock_and_in_app_providers_report_that_they_send_nothing(self):
        table = MemoryTable()
        self.assertFalse(N.InAppProvider(table).live)
        self.assertFalse(N.MockProvider("email", table).live)
        self.assertTrue(N.MockProvider("sms", table).simulated)

    def test_boto3_is_not_imported(self):
        self.assertNotIn("boto3", sys.modules)


class Logging(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self.log = O.Logger("INFO", self.out, clock=lambda: 1_800_000_000)

    def lines(self):
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def test_lines_are_json_with_a_correlation_id(self):
        O.set_correlation_id("req-12345678")
        self.log.info("request_done", route="GET /api/state", outcome="ok", ms=12)
        line = self.lines()[0]
        self.assertEqual((line["event"], line["correlation_id"], line["route"], line["ms"], line["level"]), ("request_done", "req-12345678", "GET /api/state", 12, "INFO"))

    def test_levels(self):
        self.log.debug("quiet")
        self.assertEqual(self.lines(), [])
        self.log.error("loud")
        self.assertEqual(len(self.lines()), 1)

    def test_sensitive_keys_and_values_never_reach_the_line(self):
        secrets_ = {"password": "Hunter2-pass", "authorization": "Bearer abcdef.ghijkl.mnopqr", "cookie": "wl_session=SESSIONVALUE123",
                    "otp": "482913", "email": "person@example.org", "phone": "9876543210", "lat": 28.613939, "csrf": "CSRFVALUE", "refresh_token": "RT1",
                    "detail": "token=SECRETTOKEN and bearer abc.def.ghi and user@example.org and 9876543210 at 28.613939, 77.209021",
                    "nested": {"access_token": "AT1", "ok": "fine", "list": [{"secret": "S1"}]}}
        self.log.info("x", **secrets_)
        text = self.out.getvalue()
        for banned in ("Hunter2", "abcdef.ghijkl", "SESSIONVALUE", "482913", "person@example.org", "9876543210", "28.613939", "77.209021", "CSRFVALUE", "RT1", "SECRETTOKEN",
                       "user@example.org", "AT1", "S1"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("fine", text)

    def test_jwt_shaped_text_is_scrubbed_wherever_it_appears(self):
        jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhYmMifQ.c2lnbmF0dXJlYnl0ZXM"
        self.log.warning("odd", message=f"failed with {jwt}")
        self.assertNotIn(jwt, self.out.getvalue())

    def test_dates_and_identifiers_survive_scrubbing(self):
        self.log.info("x", note="2026-12-18T11:00:00+05:30 pickup P-1234 revision 7", unit="DEL-TRIP-77")
        text = self.out.getvalue()
        self.assertIn("2026-12-18T11:00:00", text)
        self.assertIn("revision 7", text)

    def test_correlation_id_adoption_and_rejection(self):
        self.assertEqual(O.set_correlation_id("good-id-12345"), "good-id-12345")
        for bad in ("short", "has space in it 1234", "x" * 100, "<script>alert(1)</script>", None):
            got = O.set_correlation_id(bad, fallback="gateway-req-0001")
            self.assertEqual(got, "gateway-req-0001", bad)
        self.assertTrue(O.set_correlation_id("bad", fallback=None).startswith("cor-"))

    def test_metric_records(self):
        rec = O.emf("Requests", 1, dimensions={"Route": "GET /api/state", "Outcome": "ok"}, now=1_800_000_000)
        meta = rec["_aws"]["CloudWatchMetrics"][0]
        self.assertEqual((meta["Namespace"], meta["Metrics"][0]["Name"], sorted(meta["Dimensions"][0])), ("WarmLink", "Requests", ["Outcome", "Route"]))
        self.assertEqual(rec["Requests"], 1)
        with self.assertRaises(ValueError):
            O.emf("Whatever", 1)
        buf = io.StringIO()
        O.put_metric("LatencyMs", 31.5, "Milliseconds", stream=buf)
        self.assertEqual(json.loads(buf.getvalue())["LatencyMs"], 31.5)

    def test_route_templates_collapse_identifiers(self):
        self.assertEqual(O.route_template("GET", "/api/demand/track/BR-1A2B3C4D?x=1"), "GET /api/demand/track/{id}")
        self.assertEqual(O.route_template("POST", "/api/auth/login"), "POST /api/auth/login")
        self.assertEqual(O.route_template("GET", "/api/invite/" + "a" * 40), "GET /api/invite/{id}")


if __name__ == "__main__":
    unittest.main()
