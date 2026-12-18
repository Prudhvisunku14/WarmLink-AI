"""Phase 5B.1 privacy and compatibility tests.

  * a volunteer's shift location: rounded, limited to a few updates an hour, removed when the shift ends, revocable, never a history;
  * distances shown to a volunteer before claiming are coarse bands, never a precise figure that could locate a hidden collection point;
  * a board written before this phase (no journeys) and a demand database with none of the new meta rows both keep working;
  * the demonstration cannot be used to change Live Mode.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_privacy_5b1
Everything runs on TEMPORARY copies of a freshly built demonstration. The user's own folders are never opened.
"""

import copy
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import access  # noqa: E402
import geo  # noqa: E402
import invariants  # noqa: E402
import plan  # noqa: E402
import route_api  # noqa: E402
import service  # noqa: E402
from auth import AuthError  # noqa: E402
from feeds import IST  # noqa: E402
from tests.test_phase5b import api_for, clone  # noqa: E402


def body(**kw):
    out = dict(lat=28.6139, lon=77.2090, how="manual", confirm=True, max_km=10, shift_hours=4, area="Connaught Place")
    out.update(kw)
    return out


class TestShiftLocation(unittest.TestCase):
    def setUp(self):
        self.st, _ = clone()
        self.d = self.st.demand
        self.now = datetime.now(IST)
        self.acct = SimpleNamespace(code="DV-901", id="x")
        self.key = "volunteer:dv-901"

    def put(self, at=None, **kw):
        return geo.set_volunteer_location(self.d, "DV-901", body(**kw), self.acct, at or self.now)

    def test_a_location_is_rounded_to_about_100_metres(self):
        self.put(lat=28.613987, lon=77.209012)
        loc = geo.own_location(self.d, self.key, self.now)
        self.assertEqual((loc["lat"], loc["lon"]), (28.614, 77.209))

    def test_updates_are_limited_per_hour_and_the_last_confirmed_position_stays_in_use(self):
        for i in range(geo.LOCATION_UPDATES_PER_HOUR):
            self.put(lat=28.60 + i / 1000)
        with self.assertRaises(AuthError) as cm:
            self.put(lat=28.70)
        self.assertEqual((cm.exception.status, cm.exception.reason), (429, "location_rate"))
        self.assertTrue(cm.exception.retry_after and cm.exception.retry_after >= 60)
        loc = geo.own_location(self.d, self.key, self.now)
        self.assertAlmostEqual(loc["lat"], 28.60 + (geo.LOCATION_UPDATES_PER_HOUR - 1) / 1000, places=3, msg="a refused update changes nothing")

    def test_a_refused_request_does_not_use_up_the_allowance(self):
        for _ in range(20):
            with self.assertRaises(AuthError):
                self.put(max_km=0)          # fails validation
            with self.assertRaises(AuthError):
                self.put(confirm=False)     # not confirmed
        for _ in range(geo.LOCATION_UPDATES_PER_HOUR):
            self.put()                      # all of them still succeed

    def test_removing_the_location_does_not_reset_the_limit(self):
        for _ in range(geo.LOCATION_UPDATES_PER_HOUR):
            self.put()
            geo.set_volunteer_location(self.d, "DV-901", {"clear": True}, self.acct, self.now)   # revoking is never limited
        with self.assertRaises(AuthError) as cm:
            self.put()
        self.assertEqual(cm.exception.reason, "location_rate")

    def test_the_allowance_returns_after_an_hour(self):
        for _ in range(geo.LOCATION_UPDATES_PER_HOUR):
            self.put()
        with self.assertRaises(AuthError):
            self.put()
        self.put(at=self.now + timedelta(hours=1, minutes=1))

    def test_the_counter_holds_no_position(self):
        self.put(lat=28.6139, lon=77.2090)
        meta = self.d.meta_get("loc_rate:" + self.key)
        self.assertEqual(set(meta), {"start", "n"})
        self.assertNotIn("28.6", json.dumps(meta))

    def test_the_position_is_removed_when_the_shift_ends(self):
        self.put(shift_hours=2)
        after = self.now + timedelta(hours=3)
        loc = geo.own_location(self.d, self.key, after)
        self.assertTrue(loc["expired"])
        self.assertIsNone(loc["lat"])
        self.assertIsNone(loc["lon"])
        self.assertNotIn(self.key, self.d.locations(), "the row itself is gone, not merely flagged")

    def test_the_purge_removes_ended_shift_locations_and_keeps_current_ones(self):
        self.put(shift_hours=1)
        geo.set_volunteer_location(self.d, "DV-902", body(shift_hours=8), SimpleNamespace(code="DV-902", id="y"), self.now)
        self.assertEqual(self.d.purge_shift_locations(self.now + timedelta(hours=2)), 1)
        locs = self.d.locations("volunteer:")
        self.assertNotIn(self.key, locs)
        self.assertIn("volunteer:dv-902", locs)

    def test_the_purge_leaves_simulated_demonstration_positions_alone(self):
        before = {k for k, v in self.d.locations("volunteer:").items() if v["state"] == "simulated"}
        self.d.purge_shift_locations(self.now + timedelta(days=30))
        self.assertEqual({k for k, v in self.d.locations("volunteer:").items() if v["state"] == "simulated"}, before)

    def test_revoking_a_location_removes_it_and_the_plan_no_longer_uses_it(self):
        api = api_for(self.st)
        code = next(c for c, v in api.snapshot()["volunteers"].items() if v["loc"] and not v["loc_expired"])
        loc = self.d.locations().get("volunteer:" + code)
        self.assertIsNotNone(loc)
        geo.set_volunteer_location(self.d, code.upper(), {"clear": True}, SimpleNamespace(code=code.upper(), id="z"), self.now)
        self.assertNotIn("volunteer:" + code, self.d.locations())
        v = api.snapshot()["volunteers"][code]
        self.assertIsNone(v["loc"])

    def test_no_location_history_is_kept(self):
        marks = [(28.5551, 77.2345), (28.5662, 77.2456), (28.5773, 77.2567)]
        for lat, lon in marks:
            self.put(lat=lat, lon=lon)
        rows = [k for k in self.d.locations() if k == self.key]
        self.assertEqual(len(rows), 1, "one current row per volunteer, replaced on each update")
        geo.set_volunteer_location(self.d, "DV-901", {"clear": True}, self.acct, self.now)
        with self.d._db() as db:
            dump = "\n".join(db.iterdump())
        named = [line for line in dump.splitlines() if "dv-901" in line.casefold()]
        self.assertTrue(all(line.startswith('INSERT INTO "meta"') and "loc_rate" in line for line in named),
                        "only the allowance counter (a count and a start time, no position) may mention this volunteer once the location is removed")
        for line in dump.splitlines():            # a shelter or supplier elsewhere may share a digit string, but no row may hold a removed PAIR
            for lat, lon in marks:
                self.assertFalse(f"{lat:.3f}" in line and f"{lon:.3f}" in line, line[:160])

    def test_a_volunteer_location_writes_no_event(self):
        count = lambda: self._events()  # noqa: E731
        events_before = count()
        self.put()
        geo.set_volunteer_location(self.d, "DV-901", {"clear": True}, self.acct, self.now)
        self.assertEqual(count(), events_before)

    def _events(self):
        with self.d._db() as db:
            return db.execute("SELECT COUNT(*) FROM events").fetchone()[0]


class TestDistanceBands(unittest.TestCase):
    def test_edges_and_labels(self):
        cases = {0.0: (2, "up to 2 km"), 2.0: (2, "up to 2 km"), 2.01: (5, "2 to 5 km"), 5.0: (5, "2 to 5 km"), 7.4: (10, "5 to 10 km"), 10.0: (10, "5 to 10 km"),
                 12.0: (15, "10 to 15 km"), 18.3: (20, "15 to 20 km"), 29.9: (30, "20 to 30 km"), 55.0: (31, "more than 30 km")}
        for km, want in cases.items():
            self.assertEqual(route_api.distance_band(km), want, km)
        self.assertEqual(route_api.distance_band(None), (None, None))

    def test_different_distances_in_one_band_look_the_same(self):
        self.assertEqual(route_api.distance_band(5.2), route_api.distance_band(9.9))


class TestWhatAVolunteerSeesBeforeClaiming(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.st, _ = clone()
        cls.api = api_for(cls.st)

    def volunteer(self):
        doc = self.st.store.get()
        snap = self.api.snapshot(doc)
        for code, v in snap["volunteers"].items():
            if v["loc"] and not v["loc_expired"] and code not in doc["trips"] and (self.st.auth.owner_of("volunteer", code) or None):
                return self.st.auth.get(self.st.auth.owner_of("volunteer", code))
        self.skipTest("the demonstration has no volunteer with a confirmed location and an account")

    def test_only_a_band_and_a_five_minute_time_are_given(self):
        mine = self.api.mine(self.volunteer())
        self.assertTrue(mine["pickups"])
        edges = {edge for edge, _ in route_api.BANDS} | {31}
        for pid, row in mine["pickups"].items():
            self.assertTrue(row["km"] is None or row["km"] in edges, (pid, row["km"]))
            self.assertTrue(row["km_band"] is None or row["km_band"] in {label for _, label in route_api.BANDS} | {"more than 30 km"}, row)
            self.assertTrue(row["minutes"] is None or row["minutes"] % 5 == 0, row)

    def test_nothing_that_locates_the_collection_point_is_returned(self):
        mine = self.api.mine(self.volunteer())
        text = json.dumps(mine["pickups"], ensure_ascii=False).casefold()
        doc = self.st.store.get()
        for h in doc["hubs"].values():
            self.assertNotIn(h["name"].casefold(), text)
        for banned in ('"lat"', '"lon"', '"legs"', '"geometry"', '"km_to_supplier"', '"km_total"', '"hub"'):
            self.assertNotIn(banned, text)

    def test_the_hidden_collection_point_cannot_be_recovered_by_comparing_two_volunteers(self):
        """The same pickup, asked about by two volunteers in different places, gives answers from the same short list of bands."""
        snap = self.api.snapshot()
        edges = {edge for edge, _ in route_api.BANDS} | {31}
        seen = set()
        for code in list(snap["volunteers"])[:30]:
            ident = self.st.auth.owner_of("volunteer", code)
            if not ident:
                continue
            for row in self.api.mine(self.st.auth.get(ident))["pickups"].values():
                if row["km"] is not None:
                    seen.add(row["km"])
        self.assertTrue(seen)
        self.assertLessEqual(seen, edges)


class TestOlderRecordsKeepWorking(unittest.TestCase):
    def test_a_board_without_journeys_upgrades_and_passes_every_invariant(self):
        st, _ = clone()
        doc = copy.deepcopy(st.store.get())
        doc.pop("journeys", None)
        plan.upgrade(doc)
        self.assertEqual(doc["journeys"], {})
        self.assertEqual(invariants.check(doc), [])
        self.assertIsInstance(service.board_state(doc), dict)

    def test_a_demand_database_with_no_new_meta_rows_is_usable(self):
        st, _ = clone()
        d = st.demand
        self.assertIsNone(d.meta_get("loc_rate:volunteer:never-seen"))
        self.assertEqual(d.purge_shift_locations(), d.purge_shift_locations(), "idempotent")
        api = api_for(st)
        self.assertEqual(api.traffic()["current"]["key"], "normal", "no stored traffic scenario means normal conditions")


class TestDemonstrationCannotChangeLiveMode(unittest.TestCase):
    def test_live_mode_refuses_traffic_scenarios_and_offers_none(self):
        st, _ = clone()
        live = route_api.Routes(st.store, st.demand, st.auth, demo=False)
        officer = st.auth.get(next(a for a in st.auth.list_accounts() if a["role"] == "duty_officer")["id"])
        with self.assertRaises(AuthError) as cm:
            live.set_traffic(officer, {"scenario": "heavy_congestion"})
        self.assertEqual((cm.exception.status, cm.exception.reason), (403, "demo_only"))
        t = live.traffic()
        self.assertFalse(t["editable"])
        self.assertEqual(t["current"]["key"], "normal")

    def test_the_traffic_and_reallocation_endpoints_belong_to_the_officer_only(self):
        for endpoint in ("GET /api/routes/traffic", "POST /api/routes/traffic", "GET /api/routes/reallocation", "POST /api/routes/reallocation"):
            self.assertEqual(access.ENDPOINTS[endpoint], {"duty_officer"}, endpoint)

    def test_scenario_s_to_z_exist_only_behind_the_demonstration_endpoint(self):
        self.assertEqual(access.ENDPOINTS["POST /api/demo/scenario"], {"duty_officer"})


if __name__ == "__main__":
    unittest.main()
