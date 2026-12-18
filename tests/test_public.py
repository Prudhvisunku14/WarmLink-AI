"""Public context: adapters, monitoring rules, freshness and isolation from the board.

Adapter checks use minimised real snapshots retrieved on 17 December 2026
(tests/fixtures). Mutations only break structure to prove validation; no
operational record (stock, request, volunteer, route, delivery) is created.
"""

import gzip
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import service  # noqa: E402
from feeds import IST, SourceError, _Rows, freshness, night_window, parse_dusib, parse_open_meteo, refresh  # noqa: E402
from monitoring import RULES, analyse  # noqa: E402
from plan import initial, view  # noqa: E402
from service import SQLiteStore, public_view, sync  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
POINT = {"label": "Central Delhi", "lat": 28.66, "lon": 77.22}
NOW = datetime(2026, 12, 17, 14, 10, tzinfo=IST)


def dusib(name="dusib_2026-12-17_window.html.gz"):
    with gzip.open(FIX / name, "rt", encoding="utf-8") as fh:
        return fh.read()


def meteo():
    return (FIX / "open_meteo_2026-12-17T1400.json").read_text(encoding="utf-8")


class DusibAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = dusib()
        cls.snap = parse_dusib(cls.raw, NOW)
        cls.by = {s["code"]: s for s in cls.snap["shelters"]}

    def test_window_and_latest_night(self):
        s = self.snap
        self.assertEqual(len(s["nights"]), 14)
        self.assertEqual(s["nights"][0], "2026-12-03")
        self.assertEqual(s["latest_night"], "2026-12-16")
        self.assertEqual(len(s["shelters"]), 382)
        self.assertEqual(s["page_generated"][:10], "2026-12-17")

    def test_cross_checks_against_report_totals(self):
        for check in self.snap["checks"]:
            self.assertTrue(check["ok"], check)

    def test_night_columns_only(self):
        # NS 002 published Day/Night pairs 14/37, 13/37, ... ; only Night values are kept.
        n = self.by["002"]["nights"]
        self.assertEqual(n[-8:], [37, 35, 35, 35, 35, 36, 39, 37])
        self.assertEqual(self.by["002"]["capacity"], 310)

    def test_missing_stays_unknown_and_zero_stays_zero(self):
        cells = [v for s in self.snap["shelters"] for v in s["nights"]]
        self.assertTrue(all(v is None or (isinstance(v, int) and v >= 0) for v in cells))
        # Recount the raw Night cells independently of the adapter.
        table = _Rows()
        table.feed(self.raw)
        n = len(self.snap["nights"])
        raw_nights = [r[6 + 2 * j] for r in table.rows if len(r) > 5 and r[1].isdigit() for j in range(n)]
        self.assertEqual(sum(c == "NA" for c in raw_nights), cells.count(None))
        self.assertGreater(cells.count(None), 0)
        self.assertEqual(sum(c == "0" for c in raw_nights), sum(v == 0 for v in cells))

    def test_only_retained_fields(self):
        self.assertEqual(set(self.snap["shelters"][0]), {"code", "name", "type", "capacity", "nights"})
        self.assertNotIn("agency", json.dumps(self.snap).lower())

    def test_cross_month_window(self):
        snap = parse_dusib(dusib("dusib_2026-12-17_nov25-dec02.html.gz"), NOW)
        self.assertEqual(snap["nights"][0], "2026-11-25")
        self.assertEqual(snap["nights"][-1], "2026-12-02")
        self.assertTrue(all(c["ok"] for c in snap["checks"]))

    def test_rejects_changed_structure(self):
        broken = {
            "header": self.raw.replace("<td>Night Shelter</td>", "<td>Shelter</td>", 1),
            "shift": self.raw.replace("<td>Day</td><td>Night</td>", "<td>Night</td><td>Day</td>", 1),
            # NS 002's latest Night cell (37) followed by its Average pair (14, 36).
            "value": self.raw.replace("<td>37</td><td>14</td><td>36</td></tr>", "<td>3 7</td><td>14</td><td>36</td></tr>", 1),
            "average": self.raw.replace("<td>Average</td>", "<td>Mean</td>", 1),
        }
        for name, raw in broken.items():
            with self.subTest(name), self.assertRaises(SourceError):
                parse_dusib(raw, NOW)

    def test_rejects_future_dates(self):
        with self.assertRaises(SourceError):
            parse_dusib(self.raw, datetime(2026, 12, 15, 12, 0, tzinfo=IST))

    def test_rejects_duplicate_codes(self):
        i = self.raw.index("<tr><td>2</td><td>002</td>")
        j = self.raw.index("</tr>", i) + 5
        with self.assertRaises(SourceError):
            parse_dusib(self.raw[:j] + self.raw[i:j] + self.raw[j:], NOW)


class FollowUpRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = parse_dusib(dusib(), NOW)
        cls.a = analyse(cls.snap)
        cls.rows = {r["code"]: r for r in cls.a["rows"]}

    def test_reference_case_from_guide(self):
        # Retrieved 17 Dec 2026: NS 002 reported 37 on 16 Dec against a median of 35 for 9-15 Dec.
        r = self.rows["002"]
        self.assertEqual((r["latest"], r["median"], r["change"], r["valid_prior"]), (37, 35, 2, 7))
        self.assertEqual(r["baseline_dates"], ["2026-12-09", "2026-12-15"])
        self.assertEqual(r["tier"], 2)
        rise = next(s for s in r["signals"] if s["code"] == "rise")
        self.assertIn("rose by 2", rise["text"])
        self.assertIn("seven-night median of 35", rise["text"])

    def test_over_capacity(self):
        r = self.rows["054"]
        self.assertGreater(r["latest"], r["capacity"])
        self.assertEqual(r["tier"], 1)
        self.assertTrue(any(s["code"] == "over_capacity" for s in r["signals"]))

    def test_change_is_latest_minus_median_of_valid_prior_nights(self):
        for r in self.a["rows"]:
            if r["median"] is not None:
                self.assertGreaterEqual(r["valid_prior"], RULES["min_valid_nights"])
                self.assertEqual(r["change"], r["latest"] - r["median"])
            if r["latest"] is not None and r["valid_prior"] < RULES["min_valid_nights"]:
                self.assertIsNone(r["change"])

    def test_missing_reports_are_grouped_separately(self):
        self.assertTrue(self.a["missing"])
        for code in self.a["missing"]:
            r = self.rows[code]
            self.assertIsNone(r["latest"])
            self.assertEqual(r["status"], "missing")
            self.assertNotIn(code, self.a["follow_up"])
        self.assertTrue(all(self.rows[c]["status"] == "reported" for c in self.a["follow_up"]))

    def test_ranking_is_ordered_by_tier(self):
        tiers = [self.rows[c]["tier"] for c in self.a["follow_up"]]
        self.assertEqual(tiers, sorted(tiers))
        self.assertEqual([self.rows[c]["rank"] for c in self.a["follow_up"]], list(range(1, len(tiers) + 1)))

    def test_insufficient_history(self):
        # Same real values, restricted to the last three nights: at most 2 prior nights exist.
        short = {**self.snap, "nights": self.snap["nights"][-3:],
                 "shelters": [{**s, "nights": s["nights"][-3:]} for s in self.snap["shelters"]],
                 "per_night": {k: v[-3:] for k, v in self.snap["per_night"].items()}}
        a = analyse(short)
        for r in a["rows"]:
            self.assertIsNone(r["median"])
            if r["status"] == "reported":
                codes = {s["code"] for s in r["signals"]}
                self.assertIn("insufficient_history", codes)
                self.assertFalse(codes & {"rise", "sharp_rise", "fall", "steady"})
                capacity_signal = bool(codes & {"over_capacity", "near_capacity"})
                self.assertEqual(r["tier"] is not None, capacity_signal)

    def test_no_blanket_quantities_in_output(self):
        text = json.dumps(self.a).lower()
        for word in ("blankets needed", "shortage", "deficit", "demand"):
            self.assertNotIn(word, text)
        self.assertIn("not a blanket count", self.a["action"])


class Weather(unittest.TestCase):
    def test_tonight_window(self):
        w = parse_open_meteo(meteo(), NOW, POINT)
        n = w["night"]
        self.assertEqual((n["start"], n["end"]), ("2026-12-17T19:00", "2026-12-18T06:00"))
        self.assertEqual(len(n["hours"]), 12)
        self.assertEqual((n["min_apparent_c"], n["min_apparent_time"]), (7.8, "2026-12-18T06:00"))
        self.assertEqual(n["min_temperature_c"], 9.4)
        self.assertEqual(w["current"], {"time": "2026-12-17T14:00", "temperature_c": 18.5, "apparent_c": 17.2})

    def test_after_midnight_uses_current_night(self):
        early = datetime(2026, 12, 18, 3, 0, tzinfo=IST)
        self.assertEqual(night_window(early)[0].isoformat(), "2026-12-17T19:00:00")
        w = parse_open_meteo(meteo(), early, POINT)
        self.assertEqual(w["night"]["start"], "2026-12-17T19:00")
        self.assertIsNone(w["current"])  # the stored 14:00 value is too old for 03:00

    def test_rejects_bad_responses(self):
        obj = json.loads(meteo())
        cases = {
            "units": {**obj, "hourly_units": {**obj["hourly_units"], "apparent_temperature": "°F"}},
            "timezone": {**obj, "utc_offset_seconds": 0},
        }
        for name, bad in cases.items():
            with self.subTest(name), self.assertRaises(SourceError):
                parse_open_meteo(json.dumps(bad), NOW, POINT)
        with self.assertRaises(SourceError):  # the forecast does not reach the night of 19 Dec
            parse_open_meteo(meteo(), datetime(2026, 12, 19, 14, 0, tzinfo=IST), POINT)


class Freshness(unittest.TestCase):
    snap = parse_dusib(dusib(), NOW)

    def item(self, fetched):
        return {"fetched": fetched.isoformat(), "attempt": fetched.isoformat(), "value": self.snap}

    def test_shelter_levels(self):
        self.assertEqual(freshness("shelter", self.item(NOW), NOW)["level"], "current")
        later = NOW + timedelta(days=1)  # the next night should be out by then
        self.assertEqual(freshness("shelter", self.item(later), later)["level"], "delayed")
        much_later = NOW + timedelta(days=3)
        self.assertEqual(freshness("shelter", self.item(much_later), much_later)["level"], "outdated")
        self.assertEqual(freshness("shelter", {}, NOW)["level"], "unavailable")

    def test_weather_expires_after_the_night(self):
        w = {"fetched": NOW.isoformat(), "value": parse_open_meteo(meteo(), NOW, POINT)}
        self.assertEqual(freshness("weather", w, NOW)["level"], "current")
        self.assertEqual(freshness("weather", w, NOW + timedelta(hours=3))["level"], "delayed")
        self.assertEqual(freshness("weather", w, datetime(2026, 12, 18, 8, 0, tzinfo=IST))["level"], "unavailable")


class Isolation(unittest.TestCase):
    """Loading public data never creates or changes operational records."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SQLiteStore(Path(folder.name) / "isolated.sqlite")
        self.calls = []

    def getter(self, key, now):
        self.calls.append(key)
        return dusib() if key == "shelter" else meteo()

    def failing(self, key, now):
        self.calls.append(key)
        raise OSError("network down")

    def test_refresh_stores_context_and_leaves_board_empty(self):
        msg = sync(self.store, self.getter, NOW)
        self.assertIn("Refreshed", msg)
        self.assertEqual(self.store.get(), initial())
        state = view(self.store.get())
        self.assertIsNone(state["supply"])
        self.assertIsNone(state["need"])
        self.assertIsNone(state["suggested"])
        for key in ("hubs", "sites", "rides", "trips"):
            self.assertEqual(state[key], {})
        self.assertNotIn("feeds", self.store.get())
        p = public_view(self.store, NOW)
        self.assertEqual(p["shelters"]["counts"]["shelters"], 382)
        self.assertEqual(p["sources"]["shelter"]["freshness"]["level"], "current")
        self.assertEqual(p["weather"]["night"]["min_apparent_c"], 7.8)

    def test_cadence_is_respected(self):
        sync(self.store, self.getter, NOW)
        self.assertEqual(sorted(self.calls), ["shelter", "weather"])
        self.assertIn("already up to date", sync(self.store, self.getter, NOW + timedelta(minutes=30)))
        sync(self.store, self.getter, NOW + timedelta(hours=1, minutes=1))
        self.assertEqual(self.calls.count("weather"), 2)
        self.assertEqual(self.calls.count("shelter"), 1)

    def test_failure_keeps_last_good_value_and_board(self):
        sync(self.store, self.getter, NOW)
        later = NOW + timedelta(hours=7)
        sync(self.store, self.failing, later)
        p = public_view(self.store, later)
        self.assertEqual(p["sources"]["shelter"]["error"], "OSError")
        self.assertEqual(p["shelters"]["latest_night"], "2026-12-16")  # last good report kept, labelled
        self.assertEqual(self.store.get(), initial())

    def test_nothing_retrieved_is_unavailable(self):
        sync(self.store, self.failing, NOW)
        p = public_view(self.store, NOW)
        self.assertIsNone(p["shelters"])
        self.assertIsNone(p["weather"])
        self.assertEqual(p["sources"]["shelter"]["freshness"]["level"], "unavailable")
        self.assertEqual(self.store.get(), initial())

    def test_older_attempt_cannot_overwrite_newer(self):
        new = refresh({}, self.getter, NOW)
        self.store.put_public("delhi:weather", new["weather"])
        old = {**new["weather"], "attempt": (NOW - timedelta(hours=2)).isoformat(timespec="seconds"), "value": None}
        self.store.put_public("delhi:weather", old)
        self.assertEqual(self.store.get_public("delhi:weather")["attempt"], new["weather"]["attempt"])

    def test_lambda_public_event(self):
        sync(self.store, self.getter, NOW)
        previous, service._store = service._store, self.store
        try:
            out = service.handler({"public": True}, None)
        finally:
            service._store = previous
        self.assertIn("sources", out)
        self.assertEqual(self.store.get(), initial())


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HttpSmoke(unittest.TestCase):
    """Starts run.py on temporary board and auth databases with public refresh disabled.

    Phase 5.5A: the board needs a signed-in account, so these tests sign in with a
    throwaway Duty Officer that exists only in the temporary authentication database.
    """

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        from tests.authhelp import PASSWORD, Server
        cls.server = Server()
        cls.base = cls.server.base
        cls.officer = cls.server.client()
        status, _, _ = cls.officer.login("officer-test@example.invalid", PASSWORD)
        assert status == 200

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def get(self, path, headers=None):
        return urlopen(Request(self.base + path, headers=headers or {}), timeout=5)

    def test_static_files(self):
        # ops.js was split into forms.js and views/ in Phase 2.
        for path in ("/", "/style.css", "/app.js", "/forms.js", "/charts.js", "/util.js", "/site.js", "/roles.js", "/auth.js"):
            with self.subTest(path), self.get(path) as res:
                self.assertEqual(res.status, 200)
                self.assertIn("default-src 'self'", res.headers["Content-Security-Policy"])

    def test_board_and_public_endpoints(self):
        # Intentional Phase 5.5A change: the board now requires a signed-in account.
        with self.assertRaises(HTTPError) as ctx:
            self.get("/api")
        self.assertEqual(ctx.exception.code, 401)
        status, _, board = self.officer.get("/api")
        self.assertEqual(status, 200)
        self.assertEqual(board["backend"], "Local SQLite")
        self.assertIsNone(board["state"]["supply"])
        self.assertNotIn("feeds", board["state"])
        pub = json.load(self.get("/api/public"))
        self.assertEqual(pub["sources"]["shelter"]["freshness"]["level"], "unavailable")
        self.assertIsNone(pub["shelters"])

    def test_foreign_host_and_origin_rejected(self):
        with self.assertRaises(HTTPError) as ctx:
            self.get("/api/public", {"Host": "example.com"})
        self.assertEqual(ctx.exception.code, 403)
        # A signed-in caller still needs a same-origin request.
        status, _, _ = self.officer.call("POST", "/api", {"action": "count"}, origin=False)
        self.assertEqual(status, 403)
        status, _, _ = self.officer.call("POST", "/api", {"action": "count"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
