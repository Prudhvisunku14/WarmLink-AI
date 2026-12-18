"""Phase 5B.1 demonstration scenarios S to Z.

Each scenario posts simulated records through the ordinary commands, and every outcome asserted here is computed by the real engine
(routing, eligibility, the optimiser, the trip planner, the reallocation summary). Nothing is looked up from a table of expected answers.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_scenarios_s_to_z
Everything runs on TEMPORARY copies of a freshly built demonstration. The user's own folders are never opened.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import demo  # noqa: E402
import invariants  # noqa: E402
import reallocation  # noqa: E402
import traffic as traffic_mod  # noqa: E402
from tests.test_phase5b import api_for, clone  # noqa: E402


def board_snapshot(st):
    return json.dumps(st.store.get(), sort_keys=True)


class TestScenariosStoZ(unittest.TestCase):
    def play(self, key):
        st, _ = clone()
        entry = demo.apply_scenario(st, key)
        self.assertEqual(invariants.check(st.store.get()), [], f"scenario {key} left an inconsistent board")
        return st, entry

    def test_the_registry_lists_twenty_six_scenarios_and_every_new_one_is_described(self):
        keys = [s["key"] for s in demo.scenario_list()]
        self.assertEqual(keys, list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        for s in demo.scenario_list()[18:]:
            self.assertTrue(s["title"] and len(s["summary"]) > 30, s)

    def test_s_one_volunteer_serves_several_shelters_in_one_trip(self):
        st, e = self.play("S")
        x = e["extra"]
        self.assertTrue(x["multi_stop"], e["result"])
        self.assertGreaterEqual(len(x["trip"]), 2)
        self.assertLess(x["trips_after"], x["trips_before"], "combining deliveries must reduce the number of trips, or it is not worth showing")
        self.assertEqual(e.get("traffic"), None)
        # Nothing was reserved: the planner only offers the trip.
        for pid in x["pickups"]:
            self.assertNotIn(pid, {t.get("pickup") for t in st.store.get()["trips"].values()})

    def test_t_withdrawal_after_confirmation_is_proposed_not_applied(self):
        st, e = self.play("T")
        x = e["extra"]
        self.assertIn("volunteer_withdrew", x["events"])
        self.assertTrue(x["locked"], "the confirmed reservation is shown as locked to the withdrawn volunteer")
        doc = st.store.get()
        mine = [key for key, t in doc["trips"].items() if t.get("pickup") == x["pickup"]]
        self.assertTrue(mine, "the reservation is still on the board: the scenario never reassigns it")
        self.assertEqual({key.split("~")[0].casefold() for key in mine}, {x["withdrawn"].casefold()})

    def test_u_congestion_makes_a_feasible_delivery_infeasible(self):
        st, e = self.play("U")
        x = e["extra"]
        self.assertEqual(x["normal"], "feasible")
        self.assertIn(x["congested"], ("rejected", "needs_verification"))
        self.assertGreater(x["congested_minutes"], x["normal_minutes"])
        self.assertEqual(e["traffic"], {"scenario": "heavy_congestion"})
        self.assertIn("not live", e["result"].lower())

    def test_u_the_server_applies_the_requested_scenario_and_the_officer_plan_follows(self):
        st, e = self.play("U")
        api = api_for(st)
        with mock.patch.object(reallocation, "DEBOUNCE_S", 0):
            officer = _officer(st)
            before = api.pickup(e["extra"]["pickup"])
            api.set_traffic(officer, e["traffic"])
            after = api.pickup(e["extra"]["pickup"])
        self.assertGreaterEqual(before["counts"]["feasible"], after["counts"]["feasible"])
        self.assertEqual(api.traffic()["current"]["key"], "heavy_congestion")
        self.assertTrue(api.traffic()["current"]["simulated"])

    def test_v_a_stock_reduction_lowers_the_planned_blankets_by_what_was_lost(self):
        st, e = self.play("V")
        x = e["extra"]
        self.assertLess(x["on_hand_after"], x["on_hand_before"])
        self.assertLess(x["planned_after"], x["planned_before"])
        self.assertIn("stock_change", x["events"])
        self.assertGreater(x["lost"], 0)

    def test_w_a_vehicle_takes_loads_up_to_its_capacity_and_no_more(self):
        st, e = self.play("W")
        x = e["extra"]
        self.assertGreater(x["total"], x["capacity"], "the loads are posted so they cannot all ride together")
        self.assertTrue(x["trip"], e["result"])
        self.assertLessEqual(x["load"], x["capacity"])
        self.assertTrue(x["left"], "a load that does not fit is left to be planned on its own")

    def test_x_the_nearest_volunteer_misses_the_deadline_and_a_farther_one_does_not(self):
        st, e = self.play("X")
        x = e["extra"]
        self.assertEqual(x["nearest"].casefold(), x["near"].casefold(), "the cyclist really is the nearest volunteer")
        self.assertEqual((x["near_status"], x["far_status"]), ("rejected", "feasible"))
        self.assertNotEqual((x["recommended"] or "").casefold(), x["near"].casefold())

    def test_y_the_backup_named_before_the_withdrawal_matches_what_happens_after(self):
        st, e = self.play("Y")
        x = e["extra"]
        self.assertTrue(x["backup"], "the backup analysis names a substitute before anything goes wrong")
        self.assertTrue(x["replacement"])
        self.assertNotEqual(x["replacement"].casefold(), x["planned"].casefold())
        self.assertGreaterEqual(x["planned_after"], x["planned_before"])

    def test_z_without_a_road_network_no_alternative_route_is_claimed(self):
        st, e = self.play("Z")
        x = e["extra"]
        if x["provider"] == "road_network":
            self.skipTest("a road network is installed: the road-graph branch is covered by tests.test_roads_traffic")
        self.assertFalse(x["alternative_calculated"])
        self.assertFalse(x["different_route"])
        self.assertIn("no alternative path", e["result"].lower())
        self.assertIsNone(e.get("traffic"), "nothing is switched on the server when no closure could be modelled")
        self.assertNotIn("km longer", e["result"])

    def test_z_on_a_road_graph_the_scenario_asks_for_a_closure_on_that_pickup(self):
        class FakeGraph:
            kind = "road_network"
            seen = None

            def route(self, a, b, vehicle):
                return {"status": "ok", "km": 4.0, "minutes": 12, "seg_ids": [1, 2], "detail": ""}

            def closure_on_route(self, a, b, vehicle, key=None):
                self.seen = (vehicle, key)
                return traffic_mod.Traffic("road_closure", "Closure", "simulated", closed=frozenset({2})), "Segment closed."

            def with_traffic(self, t):
                class After:
                    def route(self, a, b, vehicle):
                        return {"status": "ok", "km": 5.5, "minutes": 17, "seg_ids": [1, 3, 4], "detail": ""}
                return After()

            def describe(self):
                return {"label": "fake road network"}

        st, _ = clone()
        fake = FakeGraph()
        c = demo.Ctx(st)
        with mock.patch.object(demo, "_routes", lambda ctx: type("R", (), {"provider": fake, "pickup": lambda self, pid: {"candidates": []}})()):
            try:
                text = demo.sc_z(c)
            except Exception as exc:  # the stub is intentionally minimal; the closure request is what matters here
                text = str(exc)
        self.assertEqual(fake.seen[0], "car")
        self.assertEqual(c.traffic, "road_closure")
        self.assertTrue(c.traffic_pickup)
        self.assertEqual(c.extra["provider"], "road_network")
        self.assertTrue(c.extra["different_route"])
        self.assertIn("5.5", text)


def _officer(st):
    row = next(a for a in st.auth.list_accounts() if a["role"] == "duty_officer")
    return st.auth.get(row["id"])


if __name__ == "__main__":
    unittest.main()
