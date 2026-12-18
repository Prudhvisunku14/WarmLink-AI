"""Phase 2 checks: command validation, unknown vs zero, stale revisions, legacy
boards, persistence, HTTP failures, navigation wiring and authorised-record replay.

Every test uses a temporary SQLite file. No test creates blanket stock, requests,
volunteers or deliveries: rejected commands must leave the board exactly as
initial(). Positive operational flows run only when an authorised command file
is supplied (WARMLINK_AUTHORISED_RECORDS); otherwise they are reported as pending.
"""

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import service  # noqa: E402
from feeds import IST  # noqa: E402
from operations import DELIVERY_STATES, derive  # noqa: E402
from plan import ITEMS, initial, view  # noqa: E402
from service import SQLiteStore, board_state, execute  # noqa: E402

PENDING = ("PENDING: needs authorised operational records. Set WARMLINK_AUTHORISED_RECORDS to a JSON "
           "file of team-approved commands to run this test; no records are invented.")


def later(**delta):
    return (datetime.now(IST) + timedelta(**(delta or {"days": 1}))).strftime("%Y-%m-%dT%H:%M")


def temp_store(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return SQLiteStore(Path(folder.name) / "phase2.sqlite"), Path(folder.name)


class CommandValidation(unittest.TestCase):
    """Each command has exactly one invalid field and must change nothing."""

    def setUp(self):
        self.store, _ = temp_store(self)

    def send(self, **fields):
        cmd = {"id": uuid.uuid4().hex, "version": self.store.get()["version"], "by": "T-01", "confirmed": True}
        cmd.update(fields)
        return execute(self.store, cmd)

    def rejected(self, expected_code=409, **fields):
        out = self.send(**fields)
        self.assertEqual(out["code"], expected_code, out["message"])
        self.assertEqual(self.store.get(), initial())
        return out["message"]

    def count(self, **over):
        return {"action": "count", "name": "Validation check centre", "quantity": 5, "until": later(), **over}

    def request(self, **over):
        return {"action": "request", "name": "Validation check shelter", "quantity": 5, "until": later(), **over}

    def test_quantities_must_be_whole_non_negative_numbers(self):
        for bad in (-1, "5", 5.0, True, None, 2147483648):
            with self.subTest(quantity=bad):
                self.rejected(**self.count(quantity=bad))
                self.rejected(**self.request(quantity=bad))

    def test_deadlines_must_be_in_the_future(self):
        past = (datetime.now(IST) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M")
        self.assertIn("future", self.rejected(**self.count(until=past)))
        self.assertIn("future", self.rejected(**self.request(until=past)))
        self.rejected(400, **self.count(until="not a date"))

    def test_only_enabled_items_are_recorded(self):
        disabled = [k for k, v in ITEMS.items() if not v["enabled"]]
        self.assertEqual(set(disabled), {"jackets", "sweaters", "socks", "winter_kits"})
        for item in disabled + ["", "blanket", 7]:
            with self.subTest(item=item):
                self.assertIn("Only blankets", self.rejected(**self.count(item=item)))

    def test_unknown_city_rejected(self):
        for city in ("mumbai", "Delhi", "", None):
            with self.subTest(city=city):
                self.rejected(**self.count(city=city))

    def test_contact_details_rejected_in_names_and_codes(self):
        for name in ("Call 9876543210", "centre@example.org", "x" * 121, "!!!", "<script>"):
            with self.subTest(name=name):
                self.rejected(**self.count(name=name))
        for code in ("98765 43210", "me@example.org", ""):
            with self.subTest(by=code):
                self.rejected(**{**self.count(), "by": code})
        self.rejected(**self.count(organisation="Phone 011 2345 6789"))

    def test_real_dusib_names_are_accepted_characters(self):
        # Characters found in the published shelter names must not be rejected.
        from plan import place
        for name in ("Nehru Place 1, Metro Station", "3329-30/XI., Delhi Gate", "Kalkaji (Women) & Children"):
            self.assertEqual(place(name), name)

    def test_shelter_code_must_be_an_official_numeric_code(self):
        for ref in ("12a", "1234567", "-1", 12):
            with self.subTest(ref=ref):
                self.rejected(**self.request(ref=ref))

    def test_confirmation_is_required(self):
        for value in (False, "true", 1, None):
            with self.subTest(confirmed=value):
                self.rejected(**{**self.count(), "confirmed": value})

    def test_routes_and_lifecycle_need_existing_records(self):
        self.rejected(action="ride", driver="V-1", hub="none", site="none", quantity=5,
                      depart=later(hours=1), arrival=later(hours=2))
        for action in ("reserve", "withdraw", "cancel", "pick", "receive", "return"):
            with self.subTest(action=action):
                self.rejected(action=action, driver="V-1", quantity=1)
        self.rejected(action="unknown-action", driver="V-1")

    def test_malformed_requests(self):
        self.rejected(400, **{**self.count(), "id": "short"})
        self.rejected(400, **{**self.count(), "id": "has spaces in it"})
        self.rejected(409, **{**self.count(), "version": "0"})


class Revisions(unittest.TestCase):
    """Stale revisions are rejected and the reply carries the latest state."""

    def setUp(self):
        self.store, _ = temp_store(self)

    def bump(self):
        # Simulate another writer: only the revision changes, no records are added.
        doc = self.store.get()
        self.assertTrue(self.store.save({**doc, "version": doc["version"] + 1}, doc["version"]))

    def test_stale_revision_rejected_with_latest_state(self):
        self.bump()
        out = execute(self.store, {"id": uuid.uuid4().hex, "version": 0, "action": "count", "by": "T-01",
                                   "confirmed": True, "name": "Stale form", "quantity": 1, "until": later()})
        self.assertEqual(out["code"], 409)
        self.assertIn("another action", out["message"])
        self.assertEqual(out["state"]["version"], 1)  # the client compares this with its form revision
        self.assertEqual(self.store.get()["hubs"], {})

    def test_future_revision_rejected(self):
        out = execute(self.store, {"id": uuid.uuid4().hex, "version": 9, "action": "count", "by": "T-01",
                                   "confirmed": True, "name": "Ahead", "quantity": 1, "until": later()})
        self.assertEqual(out["code"], 409)
        self.assertEqual(self.store.get(), initial())

    def test_compare_and_swap_allows_one_writer(self):
        doc = self.store.get()
        self.assertTrue(self.store.save({**doc, "version": 1}, 0))
        self.assertFalse(self.store.save({**doc, "version": 1}, 0))


class UnknownVersusZero(unittest.TestCase):
    def setUp(self):
        self.store, _ = temp_store(self)

    def test_empty_board_reports_unknown_not_zero(self):
        ops = execute(self.store, {})["state"]["ops"]
        t = ops["totals"]
        for key in ("on_hand", "available", "reserved", "in_transit", "need", "suggested"):
            with self.subTest(key=key):
                self.assertIsNone(t[key])
        # Counts of records are known: there are none.
        self.assertEqual((t["points"], t["requests"], t["routes"], t["active_deliveries"], t["delivered_count"]), (0, 0, 0, 0, 0))
        kinds = [a["kind"] for a in ops["actions"]]
        self.assertEqual(kinds, ["missing_inventory"])
        self.assertEqual(ops["actions"][0]["button"], {"label": "Record first count", "action": "count"})

    def test_actions_have_reason_and_working_target(self):
        actions = derive(view(initial()))["actions"]
        for a in actions:
            self.assertTrue(a["reason"])
            self.assertTrue(a["button"].get("action") or a["button"].get("route"))

    def test_delivery_states_map_to_backend(self):
        for key in ("open", "reserved", "in_transit", "delivered", "cancelled", "reconcile"):
            self.assertIn(key, DELIVERY_STATES)
        for v in DELIVERY_STATES.values():
            self.assertTrue(v["label"] and v["backend"] and v["meaning"])

    def test_derive_reads_no_public_data(self):
        state = board_state(initial())
        self.assertNotIn("feeds", state)
        self.assertEqual(state["ops"]["cities"][0]["id"], "delhi")
        self.assertEqual(len(state["ops"]["cities"]), 1)


class LegacyBoardAndPersistence(unittest.TestCase):
    def setUp(self):
        self.store, self.folder = temp_store(self)

    def test_legacy_board_without_history_still_reads(self):
        legacy = {k: v for k, v in initial().items() if k != "history"}
        legacy.update(version=3, feeds={"shelter": {"value": None}})
        path = self.folder / "phase2.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE liveboard SET ver=3, body=? WHERE id=1", (json.dumps(legacy),))
        out = execute(self.store, {})
        self.assertEqual(out["code"], 200)
        self.assertEqual(out["state"]["history"], [])
        self.assertIn("ops", out["state"])
        bad = execute(self.store, {"id": uuid.uuid4().hex, "version": 3, "action": "count", "by": "T-01",
                                   "confirmed": False, "name": "Legacy", "quantity": 1, "until": later()})
        self.assertEqual(bad["code"], 409)
        self.assertEqual(self.store.get(), legacy)  # a rejected command never rewrites the stored board

    def test_board_and_public_records_persist_across_reopen(self):
        doc = self.store.get()
        self.assertTrue(self.store.save({**doc, "version": 1}, 0))
        self.store.put_public("delhi:weather", {"attempt": "2026-12-17T14:00:00+05:30", "error": "OSError"})
        again = SQLiteStore(self.folder / "phase2.sqlite")
        self.assertEqual(again.get()["version"], 1)
        self.assertEqual(again.get()["hubs"], {})
        self.assertEqual(again.get_public("delhi:weather")["error"], "OSError")

    def test_lambda_rejects_unsupported_city(self):
        previous, service._store = service._store, self.store
        try:
            self.assertEqual(service.handler({"public": True, "city": "atlantis"}, None), {"error": "Unsupported city"})
            self.assertEqual(service.handler({"public": True, "city": "delhi"}, None)["city"]["id"], "delhi")
        finally:
            service._store = previous
        self.assertEqual(self.store.get(), initial())


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HttpFailures(unittest.TestCase):
    """HTTP guards on a real server. Phase 5.5A: signed in as a throwaway Duty Officer
    in a temporary authentication database (the board needs an account)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        from tests.authhelp import PASSWORD, Server
        cls.server = Server()
        cls.base = cls.server.base
        cls.officer = cls.server.client()
        assert cls.officer.login("officer-test@example.invalid", PASSWORD)[0] == 200

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def status(self, path, data=None, headers=None):
        req = Request(self.base + path, data=data, headers=headers or {})
        try:
            with urlopen(req, timeout=5) as res:
                return res.status, res.headers.get("Content-Type", ""), res.read()
        except HTTPError as e:
            return e.code, e.headers.get("Content-Type", ""), e.read()

    def signed(self, path, data, headers):
        """POST as the signed-in officer with the CSRF token."""
        h = {**headers, "Cookie": self.officer.cookie, "X-CSRF-Token": self.officer.csrf}
        return self.status(path, data, h)

    def test_every_frontend_module_is_served(self):
        files = [p.relative_to(ROOT / "web").as_posix() for p in (ROOT / "web").rglob("*.js")]
        self.assertIn("views/command.js", files)
        self.assertIn("api.js", files)  # regression: /api.js must not be routed as the API
        for f in files:
            with self.subTest(f=f):
                code, mime, _ = self.status("/" + f)
                self.assertEqual(code, 200)
                self.assertTrue(mime.startswith("text/javascript"))

    def test_unknown_paths_and_traversal_rejected(self):
        for path in ("/nope.html", "/../run.py", "/%2e%2e/run.py", "/views/../../run.py", "/.gitignore",
                     "/tools/browser_check.py", "/app/plan.py", "/api/unknown", "/web/app.js", "/views/"):
            with self.subTest(path=path):
                self.assertEqual(self.status(path)[0], 404)

    def test_public_city_parameter(self):
        code, _, body = self.status("/api/public?city=atlantis")
        self.assertEqual((code, json.loads(body)), (400, {"error": "Unsupported city"}))
        code, _, body = self.status("/api/public?city=delhi")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["city"]["id"], "delhi")

    def test_post_guards(self):
        origin = {"Origin": self.base, "Content-Type": "application/json"}
        big = json.dumps({"action": "count", "pad": "x" * 3000}).encode()
        self.assertEqual(self.signed("/api", big, origin)[0], 400)
        self.assertEqual(self.signed("/api", b"not json", origin)[0], 400)
        self.assertEqual(self.signed("/api", b'["count"]', origin)[0], 400)
        self.assertEqual(self.signed("/api", b'{"action":"count"}', {**origin, "Content-Type": "text/plain"})[0], 403)
        # Phase 5.5A: nothing is accepted without a session (401), or without the CSRF token (403).
        self.assertEqual(self.status("/api", b'{"action":"count"}', origin)[0], 401)
        no_csrf = {**origin, "Cookie": self.officer.cookie}
        self.assertEqual(self.status("/api", b'{"action":"count"}', no_csrf)[0], 403)
        code, _, body = self.signed("/api", json.dumps({"action": "count", "id": uuid.uuid4().hex, "version": 0}).encode(), origin)
        # Phase 5.5A: the acting code now comes from the session, so an unconfirmed command is the
        # first refusal (409 "unconfirmed") instead of a missing-code 400. Still refused, nothing saved.
        self.assertEqual(code, 409)
        self.assertEqual(json.loads(body)["reason"], "unconfirmed")
        self.assertEqual(json.loads(body)["state"]["version"], 0)


class NavigationWiring(unittest.TestCase):
    """Every visible navigation item has a route and a view module."""

    def test_nav_items_match_views(self):
        # Phase 5.5A: navigation is built per role in web/roles.js and portal modules.
        roles = (ROOT / "web" / "roles.js").read_text(encoding="utf-8")
        block = re.search(r"const OFFICER_NAV = \[(.*?)\n\];", roles, re.S).group(1)
        routes = re.findall(r'\{ group: "[A-Za-z ]+", route: "([a-z]+)"', block)
        # Phase 5A adds the Live Operations Map and Operations Analytics, and the Demo-Mode-only Demonstration Control.
        self.assertEqual(routes, ["command", "intelligence", "intelligence", "opsmap", "analytics", "demand", "incoming", "reports", "queue", "verified",
                                  "demandmap", "requests", "suppliers", "inventory", "volunteers",
                                  "pickups", "deliveries", "approvals", "automation", "optimisation", "routeintel", "backups", "whatif", "readiness", "imports",
                                  "activity", "demo", "settings"])
        self.assertEqual(re.findall(r'route: "demo"[^}]*demoOnly: true', block), ['route: "demo", label: "Demonstration Control", icon: "operations", demoOnly: true'])
        views = re.search(r"const OFFICER_VIEWS = \{(.*?)\};", roles, re.S).group(1)
        files = {"readiness": "readiness-page", "settings": "settings"}
        for r in set(routes):
            with self.subTest(route=r):
                self.assertRegex(views, rf"\b{r}\b")
                self.assertTrue((ROOT / "web" / "views" / f"{files.get(r, r)}.js").is_file())
        for name, count in (("supplier", 10), ("volunteer", 9)):
            text = (ROOT / "web" / "portal" / f"{name}.js").read_text(encoding="utf-8")
            nav = re.search(r"export const NAV = \[(.*?)\n\];", text, re.S).group(1)
            self.assertEqual(len(re.findall(r"\{ route:", nav)), count, name)
        shell = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("data-route", shell)  # the shell holds no fixed navigation

    def test_no_inline_script_or_handlers(self):
        for p in (ROOT / "web").rglob("*.html"):
            text = p.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\son[a-z]+=")
            self.assertNotRegex(text, r"<script(?![^>]*\bsrc=)")

    def test_no_fixed_operational_numbers_in_frontend(self):
        # Views render board and public values only; no hard-coded stock or demand figures.
        for p in [*(ROOT / "web" / "views").glob("*.js"), *(ROOT / "web" / "portal").glob("*.js")]:
            text = p.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(on_hand|available|need|quantity)\s*[:=]\s*\d+", p.name)


class AuthorisedRecords(unittest.TestCase):
    """Positive flows replay team-approved commands into a temporary copy only."""

    def setUp(self):
        src = os.environ.get("WARMLINK_AUTHORISED_RECORDS")
        if not src:
            self.skipTest(PENDING)
        self.commands = json.loads(Path(src).read_text(encoding="utf-8"))
        self.store, _ = temp_store(self)

    def replay(self):
        for cmd in self.commands:
            cmd = {**cmd, "version": self.store.get()["version"]}
            out = execute(self.store, cmd)
            self.assertEqual(out["code"], 200, out["message"])
            self.check_invariants(out["state"])
        return out

    def check_invariants(self, s):
        for key, h in s["hubs"].items():
            self.assertEqual(h.get("item", "blankets"), "blankets")
            if h["free"] is not None:
                self.assertEqual(h["free"], h["quantity"] - h["committed"])
                self.assertGreaterEqual(h["free"], 0)
        frees = [h["free"] for h in s["hubs"].values() if h["free"] is not None]
        self.assertEqual(s["supply"], sum(frees) if frees else None)
        self.assertFalse(set(s["rides"]) & set(s["trips"]))
        t = s["ops"]["totals"]
        self.assertEqual(t["active_deliveries"], len(s["trips"]))
        for r in s["rides"].values():
            self.assertLessEqual(r["load"], r["quantity"])

    def test_replay_keeps_ledger_invariants(self):
        self.replay()

    def test_duplicate_submission_applies_once(self):
        first = {**self.commands[0], "version": 0}
        execute(self.store, first)
        version = self.store.get()["version"]
        again = execute(self.store, first)
        self.assertTrue(again["message"].startswith("Already processed"))
        self.assertEqual(self.store.get()["version"], version)


class BrowserChecks(unittest.TestCase):
    """Opt-in: drives headless Chrome or Edge at 390, 768, 1024 and 1440 px."""

    def test_browser_suite(self):
        if os.environ.get("WARMLINK_BROWSER") != "1":
            self.skipTest("Opt-in: set WARMLINK_BROWSER=1, or run py -3.12 tools\\browser_check.py")
        out = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "browser_check.py")],
                             capture_output=True, text=True, encoding="utf-8", timeout=900)
        self.assertEqual(out.returncode, 0, out.stdout[-3000:])


if __name__ == "__main__":
    unittest.main()
