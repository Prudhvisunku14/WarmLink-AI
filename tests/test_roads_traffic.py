"""Phase 5B.1 tests: road-network routing and simulated traffic.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_roads_traffic

Part 1 builds a tiny SYNTHETIC city (a 4x4 street grid with a one-way row, a footway diagonal and a spur) as a real OpenStreetMap-format
file, runs it through the real graph builder and the real routing provider, and checks the answers against a brute-force enumeration of
every simple path. It says nothing about how well the Delhi extract matches the real roads: that is checked separately (tools/setup_road_network.py
prints its own coverage and cross-check, and the report states what was and was not compared with an external engine).

Part 2 checks the simulated traffic scenarios of the demonstration: they change the times (never the distances), apply to motorised
vehicles only, are always labelled simulated, are refused in Live Mode, and refuse a road closure when there is no road network to
re-route on rather than claim an alternative path that was never calculated.
"""

import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import osmpbf  # noqa: E402
import reallocation  # noqa: E402
import roadbuild  # noqa: E402
import roadgraph  # noqa: E402
import route_provider  # noqa: E402
import traffic as traffic_mod  # noqa: E402
from auth import AuthError  # noqa: E402
import route_api  # noqa: E402
from tests.test_multistop import World, api_for, setUpModule, tearDownModule  # noqa: E402,F401

LAT0, LON0, STEP = 28.6000, 77.2000, 0.002   # grid origin and spacing in degrees (about 220 m north-south, 195 m east-west)


def node(r, c):
    return 1000 + r * 10 + c


def pt(r, c, dlat=0.0, dlon=0.0):
    return {"lat": LAT0 + r * STEP + dlat, "lon": LON0 + c * STEP + dlon, "state": "recorded"}


def build_city(folder):
    """Rows 0-2 are two-way residential streets, row 3 is one-way (west to east), the columns are two-way secondary roads, and a
    footway runs along the diagonal. Nodes 9000+ form a separate island that nothing connects to the grid."""
    nodes = sorted([(node(r, c), LAT0 + r * STEP, LON0 + c * STEP) for r in range(4) for c in range(4)]
                   + [(9001, LAT0 + 0.05, LON0 + 0.05), (9002, LAT0 + 0.05, LON0 + 0.052)])
    ways, wid = [], 1
    for r in range(4):
        ways.append((wid, {"highway": "residential", **({"oneway": "yes"} if r == 3 else {})}, [node(r, c) for c in range(4)]))
        wid += 1
    for c in range(4):
        ways.append((wid, {"highway": "secondary"}, [node(r, c) for r in range(4)]))
        wid += 1
    ways.append((wid, {"highway": "footway"}, [node(i, i) for i in range(4)]))
    wid += 1
    ways.append((wid, {"highway": "residential"}, [9001, 9002]))
    pbf, out = Path(folder) / "city.pbf", Path(folder) / "city.graph"
    osmpbf.write_test_pbf(pbf, nodes, ways)
    roadbuild.build(pbf, out, log=lambda *_: None)
    return out


def shortest_by_enumeration(graph, profile, vehicle, traffic, src, dst):
    """The cheapest simple path between two graph nodes by trying every one, using the graph's own edge rules and costs.
    Independent of the Dijkstra implementation: this is the reference the routing provider is compared with."""
    cost = graph.costs(profile, traffic)
    out = {}
    for e in range(2 * graph.m):
        if cost[e] >= 0:
            a, b = graph.edge_ends(e)
            out.setdefault(a, []).append((b, e))
    best = [None, None]

    def walk(x, seen, edges):
        if x == dst:
            sec = sum(graph.seg_seconds(e >> 1, vehicle, traffic, profile) for e in edges)
            if best[0] is None or sec < best[0]:
                best[0], best[1] = sec, list(edges)
            return
        for y, e in out.get(x, ()):
            if y not in seen:
                seen.add(y)
                edges.append(e)
                walk(y, seen, edges)
                edges.pop()
                seen.discard(y)

    walk(src, {src}, [])
    return best


class RoadCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.path = build_city(cls.dir.name)
        cls.graph = roadgraph.RoadGraph.load(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def setUp(self):
        self.p = roadgraph.RoadGraphProvider(self.graph)

    def node_id(self, r, c):
        """The graph's own index of the junction at grid position (r, c)."""
        lat, lon = LAT0 + r * STEP, LON0 + c * STEP
        return min(range(self.graph.n), key=lambda i: roadgraph.equirect_m(self.graph.nlat[i], self.graph.nlon[i], lat, lon))


class TestGraphBuild(RoadCase):
    def test_the_graph_has_the_junctions_and_segments_of_the_synthetic_city(self):
        self.assertEqual(self.graph.n, 16, "the two-node island that nothing connects to is not kept")
        self.assertGreater(self.graph.m, 20)
        d = self.graph.describe()
        self.assertIn("OpenStreetMap contributors", d["licence"])
        self.assertIn("ODbL", d["licence"])

    def test_the_graph_survives_a_save_and_load_unchanged(self):
        again = roadgraph.RoadGraph.load(self.path)
        self.assertEqual((again.n, again.m, again.seg_len), (self.graph.n, self.graph.m, self.graph.seg_len))

    def test_a_corrupt_file_is_refused_and_the_application_falls_back_openly(self):
        bad = Path(self.dir.name) / "bad.graph"
        bad.write_bytes(b"WLRG1\n" + b"not a graph")
        logged = []
        self.assertIsNone(roadgraph.load_provider({"WARMLINK_ROAD_GRAPH": str(bad)}, logged.append))
        self.assertTrue(logged and "Falling back to the estimate" in logged[0])
        self.assertIsNone(roadgraph.load_provider({"WARMLINK_ROAD_GRAPH": str(Path(self.dir.name) / "missing.graph")}))


class TestRouteAnswers(RoadCase):
    def test_every_route_matches_a_brute_force_search_of_all_simple_paths(self):
        pairs = [((0, 0), (3, 3)), ((0, 0), (0, 3)), ((3, 0), (0, 3)), ((1, 2), (3, 1)), ((2, 3), (0, 0)), ((3, 3), (3, 0)), ((0, 2), (2, 0))]
        for vehicle, profile in (("car", "motor"), ("two_wheeler", "light"), ("bicycle", "bike"), ("none", "foot")):
            for a, b in pairs:
                with self.subTest(vehicle=vehicle, a=a, b=b):
                    ref, edges = shortest_by_enumeration(self.graph, profile, roadgraph.REFERENCE[profile], traffic_mod.NORMAL, self.node_id(*a), self.node_id(*b))
                    got = self.p.route(pt(*a), pt(*b), vehicle)
                    self.assertEqual(got["status"], "ok")
                    self.assertEqual(got["kind"], "road")
                    want_km = self.graph.path_metres(edges) / 1000
                    self.assertAlmostEqual(got["km"], want_km, delta=0.011)
                    want_min = self.graph.path_seconds(edges, vehicle, traffic_mod.NORMAL) / 60
                    self.assertLessEqual(abs(got["minutes"] - math.ceil(want_min)), 1, f"{got['minutes']} vs {want_min}")

    def test_the_route_is_measured_along_roads_and_longer_than_the_straight_line(self):
        r = self.p.route(pt(0, 0), pt(3, 3), "car")
        self.assertGreater(r["km"], r["straight_km"])
        self.assertEqual(r["road_km"], r["km"])
        self.assertEqual(r["connector_m"], [0, 0], "both positions sit on junctions, so no straight connector is added")
        self.assertIn("Measured along mapped roads", self.p.describe()["distance_basis"])
        self.assertIn("Estimated from road-class speeds", self.p.describe()["duration_basis"])

    def test_a_position_off_the_road_is_joined_by_a_labelled_straight_connector_that_costs_time(self):
        on, off = self.p.route(pt(0, 0), pt(0, 3), "car"), self.p.route(pt(0, 0, dlat=-0.0004), pt(0, 3), "car")
        self.assertGreater(off["connector_m"][0], 30)
        self.assertGreater(off["km"], on["km"])
        self.assertGreaterEqual(off["minutes"], on["minutes"])
        self.assertTrue(off["connectors"], "the connector is reported separately so it is never drawn as road")

    def test_walkers_may_use_the_footway_but_cars_may_not(self):
        walk, car = self.p.route(pt(0, 0), pt(3, 3), "none"), self.p.route(pt(0, 0), pt(3, 3), "car")
        manhattan = 3 * STEP * 111.195 + 3 * STEP * 111.195 * math.cos(math.radians(LAT0))
        self.assertAlmostEqual(car["km"], manhattan, delta=0.03)
        self.assertLess(walk["km"], car["km"] - 0.2, "the diagonal footway is shorter and cars cannot use it")

    def test_a_one_way_street_is_respected_in_one_direction_only(self):
        along, back = self.p.route(pt(3, 0), pt(3, 3), "car"), self.p.route(pt(3, 3), pt(3, 0), "car")
        self.assertAlmostEqual(along["km"], 3 * STEP * 111.195 * math.cos(math.radians(LAT0)), delta=0.02)
        self.assertGreater(back["km"], along["km"] + 0.3, "against the one-way row the car has to go round")

    def test_two_way_streets_give_the_same_distance_in_both_directions(self):
        for a, b in (((0, 0), (2, 3)), ((1, 0), (1, 3)), ((0, 1), (2, 1))):
            self.assertEqual(self.p.route(pt(*a), pt(*b), "car")["km"], self.p.route(pt(*b), pt(*a), "car")["km"])

    def test_a_position_outside_the_extract_is_reported_as_such(self):
        r = self.p.route(pt(0, 0), {"lat": 19.07, "lon": 72.87, "state": "recorded"}, "car")
        self.assertEqual(r["status"], "unavailable")
        self.assertIn("outside the downloaded road network", r["detail"])

    def test_an_unknown_vehicle_or_missing_position_is_unavailable_not_guessed(self):
        self.assertEqual(self.p.route(pt(0, 0), pt(1, 1), None)["status"], "unavailable")
        self.assertEqual(self.p.route(None, pt(1, 1), "car")["status"], "unavailable")

    def test_each_vehicle_profile_is_answered_and_a_van_takes_the_cars_roads(self):
        for v in ("none", "bicycle", "two_wheeler", "auto_rickshaw", "car", "van", "truck"):
            self.assertEqual(self.p.route(pt(0, 0), pt(2, 2), v)["status"], "ok", v)
        car, van = self.p.route(pt(0, 0), pt(2, 3), "car"), self.p.route(pt(0, 0), pt(2, 3), "van")
        self.assertEqual(car["km"], van["km"])

    def test_the_second_identical_request_is_answered_from_the_cache(self):
        self.p.route(pt(0, 0), pt(2, 3), "car")
        hits = self.p.stats.get("result_hits", 0)
        again = self.p.route(pt(0, 0), pt(2, 3), "car")
        self.assertEqual(self.p.stats.get("result_hits", 0), hits + 1)
        self.assertEqual(again["km"], self.p.route(pt(0, 0), pt(2, 3), "car")["km"])


class TestTrafficOnTheRoadGraph(RoadCase):
    def provider(self, key):
        return self.p.with_traffic(traffic_mod.SCENARIOS[key])

    def test_a_scenario_slows_motor_vehicles_and_never_changes_the_distance(self):
        base = self.p.route(pt(0, 0), pt(2, 3), "car")
        for key in ("morning_peak", "evening_peak", "heavy_congestion"):
            slow = self.provider(key).route(pt(0, 0), pt(2, 3), "car")
            self.assertEqual(slow["km"], base["km"], key)
            self.assertGreaterEqual(slow["minutes"], base["minutes"], key)  # a route of a few minutes is rounded up to whole minutes
            if key == "heavy_congestion":
                self.assertGreater(slow["minutes"], base["minutes"], key)
            self.assertTrue(slow["traffic"]["simulated"])
            self.assertIn("Simulated", slow["traffic"]["mode_label"])
        order = [self.provider(k).route(pt(0, 0), pt(2, 3), "car")["minutes"] for k in ("morning_peak", "evening_peak", "heavy_congestion")]
        self.assertEqual(order, sorted(order), "heavier congestion is never faster")

    def test_walking_and_cycling_are_not_slowed(self):
        for v in ("none", "bicycle"):
            self.assertEqual(self.provider("heavy_congestion").route(pt(0, 0), pt(2, 3), v)["minutes"], self.p.route(pt(0, 0), pt(2, 3), v)["minutes"], v)

    def test_a_scenario_changes_the_cache_identity_so_nothing_stale_is_reused(self):
        self.assertNotEqual(self.p.identity(), self.provider("morning_peak").identity())
        self.assertNotEqual(self.provider("morning_peak").identity(), self.provider("heavy_congestion").identity())

    def test_the_description_never_calls_a_scenario_live(self):
        text = repr(self.provider("morning_peak").describe()).lower()
        self.assertIn("simulated", text)
        self.assertNotIn("live traffic (available)", text)
        self.assertFalse(traffic_mod.LiveTrafficProvider().available)
        self.assertEqual(traffic_mod.LiveTrafficProvider().describe()["mode"], "live_traffic")


class TestRoadClosure(RoadCase):
    def close(self, ids, key="closure"):
        return self.p.with_traffic(self.graph.closure(ids, key, "Temporary road closure (simulated)"))

    def test_closing_the_roads_of_the_route_finds_a_genuinely_different_longer_route(self):
        a, b = pt(0, 0), pt(0, 3)
        base = self.p.route(a, b, "car")
        closed_ids = {base["seg_ids"][1]}
        alt = self.close(closed_ids).route(a, b, "car")
        self.assertEqual(alt["status"], "ok")
        self.assertTrue(closed_ids.isdisjoint(alt["seg_ids"]), "the closed segment is not used")
        self.assertNotEqual(alt["seg_ids"], base["seg_ids"])
        self.assertGreater(alt["km"], base["km"])
        self.assertGreaterEqual(alt["minutes"], base["minutes"])
        self.assertTrue(alt["traffic"]["simulated"])

    def test_closure_on_route_closes_real_segments_of_the_current_route(self):
        a, b = pt(0, 0), pt(0, 3)
        t, note = self.p.closure_on_route(a, b, "car")
        self.assertIsNotNone(t, note)
        self.assertTrue(t.closed)
        self.assertEqual(t.mode, "simulated")
        self.assertIn("not a report of a real closure", t.note.lower())
        alt = self.p.with_traffic(t).route(a, b, "car")
        self.assertTrue(alt["status"] != "ok" or t.closed.isdisjoint(alt["seg_ids"]))

    def test_a_closure_that_cuts_every_way_in_reports_no_route_instead_of_inventing_one(self):
        target = self.node_id(0, 3)
        touching = {i for i in range(self.graph.m) if target in (self.graph.seg_u[i], self.graph.seg_v[i])}
        self.assertGreaterEqual(len(touching), 2)
        r = self.close(touching).route(pt(0, 0), pt(0, 3), "car")
        self.assertEqual(r["status"], "unavailable")
        self.assertIsNone(r["km"])
        self.assertIsNone(r["minutes"])
        self.assertIn("No road route exists", r["detail"])
        self.assertIsNone(r["geometry"], "no straight line is drawn in place of a road that does not exist")

    def test_closures_do_not_change_other_scenarios_or_the_open_network(self):
        a, b = pt(0, 0), pt(0, 3)
        before = self.p.route(a, b, "car")
        self.close({before["seg_ids"][0]}).route(a, b, "car")
        self.assertEqual(self.p.route(a, b, "car")["seg_ids"], before["seg_ids"])


class TestTrafficOnEstimates(unittest.TestCase):
    """The estimate has no road network. A scenario scales its minutes; a closure is not modelled."""

    def setUp(self):
        self.base = route_provider.SimulatedProvider()
        self.a, self.b = {"lat": 28.60, "lon": 77.20, "state": "recorded"}, {"lat": 28.65, "lon": 77.25, "state": "recorded"}

    def test_motorised_estimates_scale_by_the_scenario_and_distances_stay(self):
        peak = route_provider.TrafficProvider(self.base, traffic_mod.SCENARIOS["morning_peak"])
        for v in route_provider.MOTORISED_VEHICLES:
            b, p = self.base.route(self.a, self.b, v), peak.route(self.a, self.b, v)
            self.assertEqual(p["km"], b["km"], v)
            self.assertGreater(p["minutes"], b["minutes"], v)
            self.assertIn("Not live traffic", p["detail"])
        for v in ("none", "bicycle"):
            self.assertEqual(peak.route(self.a, self.b, v)["minutes"], self.base.route(self.a, self.b, v)["minutes"], v)

    def test_identity_and_description_carry_the_scenario(self):
        peak = route_provider.TrafficProvider(self.base, traffic_mod.SCENARIOS["heavy_congestion"])
        self.assertNotEqual(peak.identity(), self.base.identity())
        self.assertTrue(peak.describe()["traffic"]["simulated"])
        self.assertEqual(peak.kind, self.base.kind)
        self.assertEqual(peak.min_minutes(5.0, "car"), self.base.min_minutes(5.0, "car"), "the lower bound stays valid because a factor of 1 or more only lengthens a trip")


class TestScenariosThroughTheApplication(World):
    """The demonstration's traffic controls: what they refuse, what they recalculate, and that they write nothing to the board."""

    def setUp(self):
        super().setUp()
        self.routes = api_for(self.st)
        patcher = mock.patch.object(reallocation, "DEBOUNCE_S", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def allocation(self):
        out = self.routes.allocation()
        return out["metrics"]["geographic"]

    def test_a_scenario_recalculates_the_plan_from_slower_times_and_writes_nothing_to_the_board(self):
        before_board = self.board()["version"]
        before = self.allocation()
        res = self.routes.set_traffic(self.officer, {"scenario": "heavy_congestion"})
        self.assertEqual(res["current"]["key"], "heavy_congestion")
        self.assertTrue(res["current"]["simulated"])
        self.assertEqual(self.board()["version"], before_board, "a traffic scenario writes nothing to the board")
        after = self.allocation()
        self.assertLessEqual(after["blankets"], before["blankets"], "slower roads can only deliver the same or fewer blankets")
        self.assertIn("simulated", repr(self.routes.provider.describe()).lower())

    def test_clearing_the_scenario_restores_the_original_plan_exactly(self):
        before = self.allocation()
        self.routes.set_traffic(self.officer, {"scenario": "evening_peak"})
        self.routes.set_traffic(self.officer, {"scenario": "normal"})
        self.assertEqual(self.allocation(), before)
        self.assertEqual(self.routes.traffic()["current"]["key"], "normal")

    def test_eta_of_a_planned_delivery_grows_with_congestion(self):
        row = lambda: next(r for r in self.routes.intelligence()["pickups"] if r["volunteer"])  # noqa: E731
        base_minutes = {r["id"]: r["minutes"] for r in self.routes.intelligence()["pickups"] if r["volunteer"]}
        self.routes.set_traffic(self.officer, {"scenario": "morning_peak"})
        slower = {r["id"]: r["minutes"] for r in self.routes.intelligence()["pickups"] if r["volunteer"]}
        common = set(base_minutes) & set(slower)
        self.assertTrue(common)
        self.assertTrue(all(slower[k] >= base_minutes[k] for k in common))
        self.assertTrue(any(slower[k] > base_minutes[k] for k in common))
        row()

    def test_the_reallocation_panel_reports_the_scenario_as_an_event_not_as_live_data(self):
        self.routes.reallocation()  # the reference
        self.routes.set_traffic(self.officer, {"scenario": "morning_peak"})
        events = [e for e in self.routes.reallocation()["proposal"]["events"] if e["kind"] == "traffic_changed"]
        self.assertEqual(len(events), 1)
        self.assertIn("simulated, not live", events[0]["text"])

    def test_a_road_closure_is_refused_when_there_is_no_road_network_and_no_alternative_is_claimed(self):
        with self.assertRaises(AuthError) as cm:
            self.routes.set_traffic(self.officer, {"scenario": "road_closure"})
        self.assertEqual((cm.exception.status, cm.exception.reason), (409, "closure_not_modelled"))
        self.assertIn("no alternative path", cm.exception.args[0].lower())
        self.assertEqual(self.routes.traffic()["current"]["key"], "normal", "a refused closure changes nothing")
        closure = next(s for s in self.routes.traffic()["scenarios"] if s["key"] == "road_closure")
        self.assertFalse(closure["available"])

    def test_an_unknown_scenario_is_refused(self):
        with self.assertRaises(AuthError) as cm:
            self.routes.set_traffic(self.officer, {"scenario": "meteor_strike"})
        self.assertEqual(cm.exception.status, 400)

    def test_live_traffic_is_reported_as_not_available_and_never_active(self):
        modes = {m["key"]: m for m in self.routes.traffic()["modes"]}
        self.assertFalse(modes["live_traffic"]["available"])
        self.assertFalse(modes["live_traffic"]["active"])
        self.assertIn("No authorised live-traffic provider", modes["live_traffic"]["reason"])

    def test_the_scenario_is_remembered_across_a_restart_of_the_demonstration(self):
        self.routes.set_traffic(self.officer, {"scenario": "morning_peak"})
        again = api_for(self.st)
        self.assertEqual(again.traffic()["current"]["key"], "morning_peak")
        self.routes.set_traffic(self.officer, {"scenario": "normal"})
        self.assertEqual(api_for(self.st).traffic()["current"]["key"], "normal")

    def test_the_decision_is_in_the_audit_log(self):
        self.routes.set_traffic(self.officer, {"scenario": "morning_peak"})
        self.assertTrue(any(r["action"] == "traffic_scenario" and r["target"] == "morning_peak" for r in self.st.auth.recent_audit(20)))

    def test_live_mode_refuses_every_scenario(self):
        live = route_api.Routes(self.st.store, self.st.demand, self.st.auth, demo=False)
        with self.assertRaises(AuthError) as cm:
            live.set_traffic(self.officer, {"scenario": "morning_peak"})
        self.assertEqual((cm.exception.status, cm.exception.reason), (403, "demo_only"))
        self.assertFalse(live.traffic()["editable"])
        self.assertEqual(live.traffic()["current"]["key"], "normal")

    def test_a_straight_line_provider_cannot_apply_a_scenario_because_it_has_no_travel_time(self):
        line = api_for(self.st, provider=route_provider.StraightLineProvider())
        with self.assertRaises(AuthError) as cm:
            line.set_traffic(self.officer, {"scenario": "morning_peak"})
        self.assertEqual(cm.exception.reason, "no_travel_time")


if __name__ == "__main__":
    unittest.main()
