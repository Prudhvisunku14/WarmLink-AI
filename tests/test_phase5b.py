"""Phase 5B tests: routing providers, eligibility, geographical optimisation, matching, backups and the What-If Simulator.

Every test runs on in-memory values or on TEMPORARY folders. The user's live files are never opened.

The tests are classified so that a pass is never mistaken for something it is not:

  Group 1  MATHEMATICAL           Haversine, journey timing, eligibility rules, the optimiser against an independent exhaustive search,
                                  criticality and backups on synthetic snapshots. They say nothing about real roads or real shortages.
  Group 2  SIMULATED OPERATIONS   scenarios K-R, demo accounts, claims, officer assignment and the HTTP surface on a temporary
                                  demonstration. Data and travel times are simulated by design.
  Group 3  REAL PUBLIC DATA       the recorded real DUSIB response (tests/fixtures): the shelters being routed to keep their real codes.
  Group 4  REAL OPERATIONAL       PENDING. No road-network engine and no authorised real operational record was available. These are
                                  skipped with their reason and must never be counted as passed.
"""

import copy
import itertools
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import access  # noqa: E402
import demo  # noqa: E402
import geo_optimise as go  # noqa: E402
import invariants  # noqa: E402
import operations  # noqa: E402
import optimise  # noqa: E402
import plan  # noqa: E402
import route_api  # noqa: E402
import route_provider as rp  # noqa: E402
import routing  # noqa: E402
import service  # noqa: E402
import simulation  # noqa: E402
import travel_matrix  # noqa: E402
from auth import AuthError  # noqa: E402
from tests.authhelp import Client, Server, free_port  # noqa: E402

IST = rp.IST
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=IST)
HUB = (28.6000, 77.2000)


def at(**delta):
    return (NOW + timedelta(**delta)).isoformat(timespec="seconds")


def pt(lat, lon, state="simulated"):
    return {"lat": lat, "lon": lon, "state": state}


def north(km):
    """A point `km` kilometres due north of the collection point."""
    return pt(HUB[0] + km / 111.195, HUB[1])


def volunteer(**kw):
    return {"capacity": 50, "from": at(hours=-1), "until": at(hours=12), "busy": False, "vehicle": "car", "account": "simulated",
            "loc": north(2), "loc_expired": False, "max_km": None, "area": "", **kw}


def pickup(**kw):
    return {"hub": "h1", "site": "s1", "qty": 20, "by": at(hours=6), "deliver": at(hours=10), "status": "open", "rev": 0, **kw}


def snapshot(volunteers=None, pickups=None):
    return {
        "now": at(), "revision": 1,
        "hubs": {"h1": {"name": "Hub One", "free": 500, "issue": None, "until": at(days=2), "loc": pt(*HUB), "area": "", "window": ""}},
        "sites": {"s1": {"name": "Shelter One", "code": "1", "free": 500, "issue": None, "until": at(days=2), "loc": north(-3), "area": "", "urgency": "high"}},
        "pickups": {"P1": pickup()} if pickups is None else pickups,
        "volunteers": {"v1": volunteer()} if volunteers is None else volunteers,
        "rides": {}, "trips": {}, "blocked": [],
    }


SIM = rp.SimulatedProvider()


def evaluate(snap, provider=SIM, pid="P1", code="v1"):
    return routing.evaluate(snap, pid, code, provider)


# ====================================================================== Group 1: mathematical
class TestHaversine(unittest.TestCase):
    def test_one_degree_of_latitude(self):
        self.assertAlmostEqual(rp.haversine_km((28.0, 77.0), (29.0, 77.0)), 111.195, places=2)

    def test_identical_points(self):
        self.assertEqual(rp.haversine_km(HUB, HUB), 0)

    def test_symmetric(self):
        a, b = (28.6315, 77.2167), (28.5355, 77.3910)
        self.assertAlmostEqual(rp.haversine_km(a, b), rp.haversine_km(b, a), places=12)

    def test_longitude_shrinks_with_latitude(self):
        self.assertAlmostEqual(rp.haversine_km((60, 10), (60, 11)), rp.haversine_km((0, 10), (0, 11)) / 2, delta=0.02)

    def test_antipodal_points_do_not_overflow(self):
        self.assertAlmostEqual(rp.haversine_km((0, 0), (0, 180)), math.pi * 6371.0088, places=3)


class TestTravelTimeModel(unittest.TestCase):
    def test_specified_defaults(self):
        m = rp.TravelModel()
        self.assertEqual(m.detour, 1.35)
        self.assertEqual(m.speeds, {"none": 4, "bicycle": 12, "two_wheeler": 25, "auto_rickshaw": 20, "car": 22, "van": 18, "truck": 16})
        self.assertEqual((m.loading_min, m.handover_min), (10, 5))

    def test_distance_is_haversine_times_the_detour_factor(self):
        leg = SIM.route(pt(*HUB), north(10), "car")
        self.assertAlmostEqual(leg["km"], 13.5, delta=0.02)

    def test_minutes_follow_the_configured_speed(self):
        for v, speed in rp.TravelModel().speeds.items():
            leg = SIM.route(pt(*HUB), north(10), v)
            self.assertEqual(leg["minutes"], math.ceil(rp.haversine_km(HUB, (north(10)["lat"], HUB[1])) * 1.35 / speed * 60 - 1e-9), v)

    def test_model_is_configurable(self):
        m = rp.TravelModel.from_dict({"detour": 2, "speeds_kmh": {"car": 30}, "loading_min": 7, "handover_min": 2})
        self.assertEqual((m.detour, m.speeds["car"], m.speeds["van"], m.loading_min, m.handover_min), (2.0, 30.0, 18.0, 7, 2))

    def test_invalid_configuration_is_refused(self):
        for raw in ({"detour": 0.5}, {"detour": "fast"}, {"loading_min": -1}, {"handover_min": 2.5}, {"speeds_kmh": {"car": 0}}, {"speeds_kmh": {"rocket": 900}}):
            with self.assertRaises(ValueError, msg=raw):
                rp.TravelModel.from_dict(raw)

    def test_model_loads_from_the_environment_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "model.json"
            p.write_text(json.dumps({"loading_min": 20}), encoding="utf-8")
            self.assertEqual(rp.TravelModel.load({"WARMLINK_TRAVEL_MODEL": str(p)}).loading_min, 20)
        self.assertEqual(rp.TravelModel.load({}).loading_min, 10)


class TestProviders(unittest.TestCase):
    def test_result_carries_every_required_field(self):
        leg = SIM.route(pt(*HUB), north(3), "van")
        for key in ("start", "destination", "km", "minutes", "mode", "geometry", "provider", "kind", "label", "computed_at", "accuracy", "status"):
            self.assertIn(key, leg)

    def test_simulation_is_labelled_as_simulation(self):
        leg = SIM.route(pt(*HUB), north(3), "van")
        self.assertEqual((leg["kind"], leg["label"]), ("simulated_road", "Estimated travel time — simulation model"))
        self.assertFalse(SIM.describe()["road_network"])

    def test_straight_line_has_no_duration_and_is_not_a_road_route(self):
        leg = rp.StraightLineProvider().route(pt(*HUB), north(10), "car")
        self.assertEqual(leg["kind"], "straight_line")
        self.assertIsNone(leg["minutes"])
        self.assertAlmostEqual(leg["km"], 10, delta=0.02)
        self.assertNotIn("Road-network", leg["label"])

    def test_missing_coordinates(self):
        for provider in (SIM, rp.StraightLineProvider(), rp.OsrmProvider("http://127.0.0.1:5999", opener=None)):
            for a, b in ((None, north(1)), (north(1), None), (None, None)):
                leg = provider.route(a, b, "car")
                self.assertEqual((leg["status"], leg["km"], leg["minutes"]), ("unavailable", None, None))

    def test_unsupported_transport_mode(self):
        for mode in ("helicopter", None, ""):
            self.assertEqual(SIM.route(pt(*HUB), north(1), mode)["status"], "unavailable")

    def test_accuracy_is_the_weaker_endpoint(self):
        self.assertEqual(SIM.route(pt(*HUB, "verified"), pt(28.7, 77.2, "approximate"), "car")["accuracy"], "approximate")

    def test_osrm_accepts_only_loopback_addresses(self):
        for url in ("http://router.project-osrm.org", "https://127.0.0.1:5000", "http://10.0.0.5:5000", "http://user:pw@127.0.0.1:5000", "http://127.0.0.1.evil.example:5000", "file:///etc/passwd"):
            with self.assertRaises(ValueError, msg=url):
                rp.OsrmProvider(url)
        rp.OsrmProvider("http://localhost:5000")

    def test_osrm_answer_is_parsed_as_a_road_route(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, _n): return json.dumps({"routes": [{"distance": 4200, "duration": 660, "geometry": {"coordinates": [[77.2, 28.6], [77.21, 28.62]]}}]}).encode()

        class Opener:
            def open(self, url, timeout):
                self.url = url
                return Response()
        o = Opener()
        leg = rp.OsrmProvider("http://127.0.0.1:5000", opener=o).route(pt(*HUB), north(3), "car")
        self.assertEqual((leg["kind"], leg["km"], leg["minutes"]), ("road", 4.2, 11))
        self.assertEqual(leg["geometry"][0], [28.6, 77.2])
        self.assertTrue(o.url.startswith("http://127.0.0.1:5000/route/v1/driving/"))

    def test_provider_failure_substitutes_nothing(self):
        for failure in (OSError("refused"), TimeoutError(), ValueError("bad json")):
            class Opener:
                def open(self, url, timeout, _f=failure):
                    raise _f
            leg = rp.OsrmProvider("http://127.0.0.1:5000", opener=Opener()).route(pt(*HUB), north(3), "car")
            self.assertEqual((leg["status"], leg["kind"], leg["km"], leg["minutes"]), ("unavailable", "unavailable", None, None))

    def test_amazon_location_is_inert(self):
        self.assertEqual(rp.AmazonLocationProvider().route(pt(*HUB), north(3), "car")["status"], "unavailable")

    def test_provider_selection(self):
        self.assertIsInstance(rp.choose(True, env={}), rp.SimulatedProvider)
        self.assertIsInstance(rp.choose(False, env={}), rp.StraightLineProvider)
        self.assertIsInstance(rp.choose(False, env={"WARMLINK_OSRM_URL": "http://127.0.0.1:5000"}), rp.OsrmProvider)


class TestOpeningTimesAndMidnight(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(routing.parse_window("Open 10:00 to 18:00 daily"), (600, 1080))
        self.assertEqual(routing.parse_window("20:00-06:00"), (1200, 360))
        self.assertIsNone(routing.parse_window("by appointment"))
        self.assertIsNone(routing.parse_window(None))

    def test_no_window_means_no_waiting(self):
        self.assertEqual(routing.collection_start(NOW, None, 10), NOW)

    def test_arrival_before_opening_waits(self):
        arrival = NOW.replace(hour=8, minute=15)
        self.assertEqual(routing.collection_start(arrival, (600, 1080), 10), NOW.replace(hour=10, minute=0))

    def test_arrival_too_close_to_closing_waits_for_the_next_day(self):
        arrival = NOW.replace(hour=17, minute=55)
        self.assertEqual(routing.collection_start(arrival, (600, 1080), 10), NOW.replace(hour=10, minute=0) + timedelta(days=1))

    def test_window_crossing_midnight(self):
        late = NOW.replace(hour=23, minute=30)
        early = NOW.replace(hour=2, minute=0)
        self.assertEqual(routing.collection_start(late, (1200, 360), 10), late)
        self.assertEqual(routing.collection_start(early, (1200, 360), 10), early)
        self.assertEqual(routing.collection_start(NOW.replace(hour=7), (1200, 360), 10), NOW.replace(hour=20, minute=0))

    def test_window_shorter_than_loading(self):
        self.assertIsNone(routing.collection_start(NOW, (600, 605), 10))

    def test_journey_crossing_midnight_keeps_the_right_date(self):
        ready = NOW.replace(hour=23, minute=40)
        leg = {"minutes": 30}
        j = routing.journey(ready, leg, leg, None, rp.TravelModel())
        self.assertEqual(routing.parse_time(j["delivery_complete"]), datetime(2026, 12, 19, 0, 55, tzinfo=IST))

    def test_times_given_in_utc_are_read_as_ist(self):
        self.assertEqual(routing.parse_time("2026-12-18T04:30:00+00:00"), NOW)


class TestJourney(unittest.TestCase):
    def test_t1_to_t5_add_up(self):
        j = routing.journey(NOW, {"minutes": 17}, {"minutes": 23}, None, rp.TravelModel())
        self.assertEqual((j["t1_to_supplier"], j["t2_wait"], j["t3_loading"], j["t4_to_shelter"], j["t5_handover"]), (17, 0, 10, 23, 5))
        self.assertEqual(j["total_min"], 55)

    def test_waiting_time_is_counted(self):
        j = routing.journey(NOW.replace(hour=9), {"minutes": 15}, {"minutes": 10}, (600, 1080), rp.TravelModel())
        self.assertEqual(j["t2_wait"], 45)
        self.assertEqual(j["total_min"], 15 + 45 + 10 + 10 + 5)

    def test_no_journey_without_durations(self):
        self.assertIsNone(routing.journey(NOW, {"minutes": None}, {"minutes": 5}, None, rp.TravelModel()))

    def test_arrival_times_are_ordered(self):
        j = routing.journey(NOW, {"minutes": 9}, {"minutes": 4}, None, rp.TravelModel())
        keys = ("departure", "supplier_arrival", "collection_start", "pickup_complete", "shelter_arrival", "delivery_complete")
        times = [routing.parse_time(j[k]) for k in keys]
        self.assertEqual(times, sorted(times))


class TestEligibility(unittest.TestCase):
    def codes(self, snap, provider=SIM):
        e = evaluate(snap, provider)
        return e["status"], {r["code"] for r in e["reasons"]}, {r["code"] for r in e["verify"]}

    def test_feasible_baseline(self):
        e = evaluate(snapshot())
        self.assertEqual(e["status"], routing.FEASIBLE)
        self.assertGreater(e["margin_min"], 0)

    def test_insufficient_capacity(self):
        self.assertIn("insufficient_capacity", self.codes(snapshot({"v1": volunteer(capacity=19)}))[1])

    def test_exact_capacity_is_enough(self):
        self.assertEqual(self.codes(snapshot({"v1": volunteer(capacity=20)}))[0], routing.FEASIBLE)

    def test_vehicle_cannot_carry_the_load(self):
        self.assertIn("vehicle_unsuitable", self.codes(snapshot({"v1": volunteer(vehicle="bicycle")}))[1])

    def test_shift_already_ended(self):
        self.assertIn("shift_ended", self.codes(snapshot({"v1": volunteer(until=at(minutes=-1))}))[1])

    def test_shift_starts_after_the_collection_deadline(self):
        self.assertIn("shift_starts_late", self.codes(snapshot({"v1": volunteer(**{"from": at(hours=7)})}))[1])

    def test_journey_longer_than_the_shift(self):
        self.assertIn("shift_too_short", self.codes(snapshot({"v1": volunteer(until=at(minutes=20))}))[1])

    def test_no_availability(self):
        self.assertIn("no_availability", self.codes(snapshot({"v1": volunteer(until=None)}))[1])

    def test_existing_assignment(self):
        self.assertIn("existing_assignment", self.codes(snapshot({"v1": volunteer(busy=True)}))[1])

    def test_inactive_account(self):
        for state in ("suspended", "pending", "rejected"):
            self.assertIn("account_inactive", self.codes(snapshot({"v1": volunteer(account=state)}))[1])

    def test_unlinked_account_needs_verification(self):
        self.assertIn("account_unlinked", self.codes(snapshot({"v1": volunteer(account="unlinked")}))[2])

    def test_distance_restriction(self):
        self.assertIn("distance_exceeds", self.codes(snapshot({"v1": volunteer(max_km=3)}))[1])
        self.assertEqual(self.codes(snapshot({"v1": volunteer(max_km=30)}))[0], routing.FEASIBLE)

    def test_collection_deadline(self):
        snap = snapshot(pickups={"P1": pickup(by=at(minutes=12))})
        self.assertIn("collection_deadline", self.codes(snap)[1])

    def test_delivery_deadline(self):
        snap = snapshot(pickups={"P1": pickup(deliver=at(minutes=30))})
        self.assertIn("delivery_deadline", self.codes(snap)[1])

    def test_waiting_for_opening_can_break_the_deadline(self):
        snap = snapshot(pickups={"P1": pickup(by=at(hours=3), deliver=at(hours=12))})
        snap["hubs"]["h1"]["window"] = "15:00 to 18:00"
        e = evaluate(snap)
        self.assertIn("collection_deadline", {r["code"] for r in e["reasons"]})
        self.assertGreater(e["journey"]["t2_wait"], 200)

    def test_expired_inventory(self):
        snap = snapshot()
        snap["hubs"]["h1"]["issue"] = "The physical count has expired"
        self.assertIn("inventory_expired", self.codes(snap)[1])

    def test_count_expiring_before_collection(self):
        snap = snapshot()
        snap["hubs"]["h1"]["until"] = at(hours=2)
        self.assertIn("inventory_expired", self.codes(snap)[1])

    def test_insufficient_stock(self):
        snap = snapshot()
        snap["hubs"]["h1"]["free"] = 5
        self.assertIn("insufficient_stock", self.codes(snap)[1])

    def test_requirement_already_allocated(self):
        snap = snapshot()
        snap["sites"]["s1"]["free"] = 0
        self.assertIn("requirement_allocated", self.codes(snap)[1])

    def test_pickup_already_closed(self):
        self.assertIn("pickup_not_open", self.codes(snapshot(pickups={"P1": pickup(status="reserved")}))[1])

    def test_route_marked_unavailable(self):
        snap = snapshot()
        snap["blocked"] = [["P1", 2]]
        self.assertIn("route_blocked", self.codes(snap)[1])

    def test_missing_pickup_coordinates_need_verification(self):
        snap = snapshot()
        snap["hubs"]["h1"]["loc"] = None
        status, hard, ask = self.codes(snap)
        self.assertEqual((status, hard), (routing.VERIFY, set()))
        self.assertIn("pickup_location_unavailable", ask)

    def test_missing_shelter_coordinates_need_verification(self):
        snap = snapshot()
        snap["sites"]["s1"]["loc"] = None
        self.assertIn("shelter_location_unavailable", self.codes(snap)[2])

    def test_missing_volunteer_location(self):
        self.assertIn("volunteer_location_missing", self.codes(snapshot({"v1": volunteer(loc=None)}))[2])

    def test_expired_volunteer_location_is_not_used(self):
        e = evaluate(snapshot({"v1": volunteer(loc_expired=True)}))
        self.assertEqual(e["status"], routing.VERIFY)
        self.assertIsNone(e["km_to_supplier"])
        self.assertIn("volunteer_location_expired", {r["code"] for r in e["verify"]})

    def test_approximate_position_is_not_treated_as_proved(self):
        self.assertIn("location_unverified", self.codes(snapshot({"v1": volunteer(loc=pt(28.62, 77.2, "approximate"))}))[2])

    def test_unknown_vehicle(self):
        self.assertIn("vehicle_unknown", self.codes(snapshot({"v1": volunteer(vehicle="")}))[2])

    def test_live_provider_leaves_travel_time_unverified(self):
        status, hard, ask = self.codes(snapshot(), rp.StraightLineProvider())
        self.assertEqual((status, hard), (routing.VERIFY, set()))
        self.assertIn("travel_time_unverified", ask)

    def test_straight_line_distance_can_still_prove_a_limit_is_broken(self):
        status, hard, _ = self.codes(snapshot({"v1": volunteer(max_km=4)}), rp.StraightLineProvider())
        self.assertEqual(status, routing.REJECTED)
        self.assertIn("distance_exceeds", hard)

    def test_straight_line_distance_cannot_prove_a_limit_is_respected(self):
        self.assertIn("distance_limit_unverified", self.codes(snapshot({"v1": volunteer(max_km=40)}), rp.StraightLineProvider())[2])

    def test_provider_failure_needs_verification(self):
        status, _, ask = self.codes(snapshot(), rp.UnavailableProvider())
        self.assertEqual(status, routing.VERIFY)
        self.assertIn("route_unavailable", ask)

    def test_every_broken_rule_is_listed(self):
        _, hard, _ = self.codes(snapshot({"v1": volunteer(capacity=2, busy=True, max_km=1)}))
        self.assertTrue({"insufficient_capacity", "existing_assignment", "distance_exceeds"} <= hard)

    def test_reasons_are_structured(self):
        for r in evaluate(snapshot({"v1": volunteer(capacity=2)}))["reasons"]:
            self.assertEqual(set(r), {"code", "label", "detail"})


# ------------------------------------------------------------------ the optimiser against an independent exhaustive search
def random_problem(rng):
    hubs = [f"h{i}" for i in range(rng.randint(1, 3))]
    sites = [f"s{i}" for i in range(rng.randint(1, 3))]
    pickups = {f"P{i}": {"hub": rng.choice(hubs), "site": rng.choice(sites), "qty": rng.randint(1, 30), "urgent": rng.random() < .4} for i in range(rng.randint(1, 6))}
    codes = [f"v{i}" for i in range(rng.randint(1, 5))]
    pairs, costs = {}, {}
    for p in pickups:
        pairs[p] = [c for c in codes if rng.random() < .65]
        for c in pairs[p]:
            costs[p, c] = (rng.randint(15, 120), rng.randint(500, 25000))
    return {"pickups": pickups, "pairs": pairs, "costs": costs,
            "stock": {h: rng.randint(10, 70) for h in hubs}, "need": {s: rng.randint(10, 70) for s in sites}}


def exhaustive(G, without=()):
    """Every assignment there is, scored directly from the definition. Shares no code with app/geo_optimise.py."""
    pids = sorted(G["pickups"])
    best = (0, 0, 0, 0)
    choices = [[None] + [c for c in G["pairs"][p] if c not in without] for p in pids]
    for combo in itertools.product(*choices):
        used = [c for c in combo if c is not None]
        if len(used) != len(set(used)):
            continue
        hub, site = {}, {}
        q = u = minutes = metres = 0
        for p, c in zip(pids, combo):
            if c is None:
                continue
            d = G["pickups"][p]
            hub[d["hub"]] = hub.get(d["hub"], 0) + d["qty"]
            site[d["site"]] = site.get(d["site"], 0) + d["qty"]
            q += d["qty"]
            u += d["qty"] if d["urgent"] else 0
            minutes += G["costs"][p, c][0]
            metres += G["costs"][p, c][1]
        if any(x > G["stock"][k] for k, x in hub.items()) or any(x > G["need"][k] for k, x in site.items()):
            continue
        best = max(best, (q, u, -minutes, -metres))
    return best


def score(res):
    return (res["value"], res["urgent"], -res["minutes"], -res["metres"])


def contested():
    """Two pickups drawing on stock that only covers one of them: the matching alone oversubscribes, so the search must branch."""
    return {"pickups": {"P1": {"hub": "h", "site": "s", "qty": 30, "urgent": False}, "P2": {"hub": "h", "site": "s", "qty": 20, "urgent": True}},
            "pairs": {"P1": ["a"], "P2": ["b"]}, "costs": {("P1", "a"): (30, 3000), ("P2", "b"): (20, 2000)}, "stock": {"h": 35}, "need": {"s": 500}}


class TestOptimiser(unittest.TestCase):
    def test_matches_exhaustive_search_on_every_objective(self):
        rng = random.Random(20261218)
        for i in range(700):
            G = random_problem(rng)
            res = go.solve(G, time_limit=10)
            self.assertTrue(res["exact"], i)
            self.assertEqual(score(res), exhaustive(G), i)

    def test_plan_respects_every_constraint(self):
        rng = random.Random(7)
        for _ in range(300):
            G = random_problem(rng)
            a = go.solve(G)["assign"]
            self.assertEqual(len(set(a.values())), len(a))
            self.assertTrue(all(c in G["pairs"][p] for p, c in a.items()))
            for h, cap in G["stock"].items():
                self.assertLessEqual(sum(G["pickups"][p]["qty"] for p in a if G["pickups"][p]["hub"] == h), cap)
            for s, cap in G["need"].items():
                self.assertLessEqual(sum(G["pickups"][p]["qty"] for p in a if G["pickups"][p]["site"] == s), cap)

    def test_deterministic(self):
        rng = random.Random(11)
        for _ in range(100):
            G = random_problem(rng)
            self.assertEqual(go.solve(G)["assign"], go.solve(copy.deepcopy(G))["assign"])

    def test_blankets_beat_urgency(self):
        G = contested()
        self.assertEqual(go.solve(G)["assign"], {"P1": "a"})

    def test_urgency_beats_time(self):
        G = {"pickups": {"P1": {"hub": "h", "site": "s", "qty": 10, "urgent": False}, "P2": {"hub": "h", "site": "s", "qty": 10, "urgent": True}},
             "pairs": {"P1": ["a"], "P2": ["a"]}, "costs": {("P1", "a"): (10, 1000), ("P2", "a"): (90, 9000)}, "stock": {"h": 99}, "need": {"s": 99}}
        self.assertEqual(go.solve(G)["assign"], {"P2": "a"})

    def test_time_beats_distance(self):
        G = {"pickups": {"P1": {"hub": "h", "site": "s", "qty": 10, "urgent": False}}, "pairs": {"P1": ["a", "b"]},
             "costs": {("P1", "a"): (40, 1000), ("P1", "b"): (30, 9000)}, "stock": {"h": 99}, "need": {"s": 99}}
        self.assertEqual(go.solve(G)["assign"], {"P1": "b"})

    def test_distance_breaks_a_time_tie(self):
        G = {"pickups": {"P1": {"hub": "h", "site": "s", "qty": 10, "urgent": False}}, "pairs": {"P1": ["a", "b"]},
             "costs": {("P1", "a"): (30, 9000), ("P1", "b"): (30, 1000)}, "stock": {"h": 99}, "need": {"s": 99}}
        self.assertEqual(go.solve(G)["assign"], {"P1": "b"})

    def test_versatile_volunteer_is_kept_free_on_a_full_tie(self):
        d = {"hub": "h", "site": "s", "qty": 10, "urgent": False}
        G = {"pickups": {"P1": dict(d), "P2": {**d, "qty": 0}}, "pairs": {"P1": ["a", "b"], "P2": ["a"]},
             "costs": {("P1", "a"): (30, 1000), ("P1", "b"): (30, 1000), ("P2", "a"): (30, 1000)}, "stock": {"h": 99}, "need": {"s": 99}}
        self.assertEqual(go.solve(G)["assign"].get("P1"), "b")

    def test_forced_pair(self):
        rng = random.Random(3)
        G = random_problem(rng)
        G["pairs"]["P0"] = ["v0"]
        G["costs"]["P0", "v0"] = (50, 5000)
        G["stock"] = {k: 999 for k in G["stock"]}
        G["need"] = {k: 999 for k in G["need"]}
        self.assertEqual(go.solve(G, force={"P0": "v0"})["assign"]["P0"], "v0")

    def test_impossible_forced_pair_is_infeasible(self):
        G = contested()
        self.assertEqual(go.solve(G, force={"P1": "b"})["status"], "infeasible")
        G["stock"]["h"] = 10
        self.assertEqual(go.solve(G, force={"P1": "a"})["status"], "infeasible")

    def test_removed_volunteer_is_never_used(self):
        res = go.solve(contested(), remove={"a"})
        self.assertEqual(res["assign"], {"P2": "b"})

    def test_interrupted_search_reports_a_valid_bound_and_no_proof(self):
        G = contested()
        res = go.solve(G, node_limit=1)
        self.assertFalse(res["exact"])
        self.assertEqual(res["status"], "feasible")
        self.assertLessEqual(res["value"], exhaustive(G)[0])
        self.assertGreaterEqual(res["upper"], exhaustive(G)[0])

    def test_time_limit_is_reported_as_unfinished(self):
        res = go.solve(contested(), time_limit=-1)
        self.assertFalse(res["exact"])


class TestSolverStages(unittest.TestCase):
    M = {}

    def statuses(self, res, G, M=None):
        return [s["status"] for s in go.stage_report(res, G, self.M if M is None else M)]

    def test_finished_search_is_proven_at_every_stage(self):
        G = contested()
        self.assertEqual(self.statuses(go.solve(G), G), ["Optimality proven"] * 5)

    def test_interrupted_search_is_never_called_proven(self):
        G = contested()
        s = self.statuses(go.solve(G, node_limit=1), G)
        self.assertEqual(s[0], "Bounded result")
        self.assertEqual(s[1], "Feasible solution found")
        self.assertEqual(s[2:], ["Timed out"] * 3)

    def test_first_stage_is_proven_when_the_plan_reaches_the_bound(self):
        G = contested()
        s = self.statuses({"exact": False, "value": 50, "upper": 50}, G)
        self.assertEqual(s[0], "Optimality proven")
        self.assertNotIn("Optimality proven", s[1:])

    def test_no_feasible_pair_is_infeasible(self):
        G = contested()
        G["pairs"] = {"P1": [], "P2": []}
        self.assertEqual(set(self.statuses(go.solve(G), G)), {"Infeasible"})

    def test_missing_information_is_not_called_infeasible(self):
        G = contested()
        G["pairs"] = {"P1": [], "P2": []}
        M = {"P1": {"a": {"status": routing.VERIFY}}}
        self.assertEqual(set(self.statuses(go.solve(G), G, M)), {"Insufficient information"})


class TestCriticalityAndBackups(unittest.TestCase):
    def test_criticality_equals_exhaustive_f_minus_f_without_v(self):
        rng = random.Random(99)
        checked = 0
        while checked < 120:
            G = random_problem(rng)
            codes = sorted({c for x in G["pairs"].values() for c in x})
            if not codes:
                continue
            base = go.solve(G, time_limit=10)
            snap = {"sites": {s: {"name": s} for s in G["need"]}, "volunteers": {c: {"capacity": 50} for c in codes}}
            M = {p: {c: {"km_total": G["costs"][p, c][1] / 1000, "minutes_total": G["costs"][p, c][0], "margin_min": 60} for c in cs} for p, cs in G["pairs"].items()}
            out = go.criticality(snap, G, M, base)
            F = exhaustive(G)[0]
            for r in out["rows"]:
                self.assertTrue(r["exact"])
                self.assertEqual(r["criticality"], F - exhaustive(G, without={r["code"]})[0])
            checked += 1

    def test_ties_share_a_rank(self):
        d = {"hub": "h", "site": "s", "urgent": False}
        G = {"pickups": {"P1": {**d, "qty": 20}, "P2": {**d, "qty": 20}, "P3": {**d, "qty": 5}}, "pairs": {"P1": ["a"], "P2": ["b"], "P3": ["c"]},
             "costs": {("P1", "a"): (30, 1), ("P2", "b"): (30, 1), ("P3", "c"): (30, 1)}, "stock": {"h": 999}, "need": {"s": 999}}
        M = {p: {c: {"km_total": 1.0, "minutes_total": 30, "margin_min": 60} for c in cs} for p, cs in G["pairs"].items()}
        snap = {"sites": {"s": {"name": "S"}}, "volunteers": {c: {"capacity": 50} for c in "abc"}}
        rows = go.criticality(snap, G, M, go.solve(G))["rows"]
        self.assertEqual([(r["code"], r["rank"], r["tied_with"]) for r in rows], [("a", 1, ["b"]), ("b", 1, ["a"]), ("c", 3, [])])

    def test_exhausted_budget_gives_no_value(self):
        G = contested()
        base = go.solve(G)
        M = {p: {c: {"km_total": 1.0, "minutes_total": 30, "margin_min": 60} for c in cs} for p, cs in G["pairs"].items()}
        snap = {"sites": {"s": {"name": "S"}}, "volunteers": {c: {"capacity": 50} for c in "ab"}}
        out = go.criticality(snap, G, M, base, budget_seconds=-1)
        used = [r for r in out["rows"] if not r["inferred"]]
        self.assertTrue(used and all(r["criticality"] is None and not r["exact"] for r in used))
        self.assertFalse(out["exact"])

    def analysed(self, **others):
        snap = snapshot({"v1": volunteer(), **others})
        A = go.analyse(snap, SIM)
        return snap, A["problem"], A["matrix"], A["plan"]

    def backup(self, budget=4.0, **others):
        snap, G, M, res = self.analysed(**others)
        return go.backups(snap, G, M, res, "P1", budget_seconds=budget)

    def test_feasible_backup(self):
        b = self.backup(v2=volunteer(loc=north(4)))
        self.assertEqual(b["status"], "covered")
        self.assertEqual(b["options"][0]["label"], "Feasible backup")

    def test_infeasible_backup_states_the_actual_reason(self):
        b = self.backup(v2=volunteer(capacity=3))
        self.assertEqual(b["status"], "none")
        self.assertEqual(b["options"][0]["label"], "Infeasible backup")
        self.assertIn("Carries 3 blankets", b["options"][0]["explanation"])

    def test_unverified_backup_is_not_reported_as_none(self):
        b = self.backup(v2=volunteer(loc=None))
        self.assertEqual(b["status"], "unverified")
        self.assertEqual(b["options"][0]["label"], "Unverified backup")
        self.assertIn("not a finding that no backup exists", b["summary"])

    def test_timeout_is_not_reported_as_none(self):
        b = self.backup(budget=-1, v2=volunteer(loc=north(4)))
        self.assertEqual(b["options"][0]["label"], "Solver timeout")
        self.assertEqual(b["status"], "unverified")

    def test_backup_with_capacity_loss(self):
        snap = snapshot({"v1": volunteer(capacity=20), "v2": volunteer(loc=north(4))}, {"P1": pickup(), "P2": pickup(qty=35)})
        A = go.analyse(snap, SIM)
        self.assertEqual(A["plan"]["assign"], {"P1": "v1", "P2": "v2"})
        b = go.backups(snap, A["problem"], A["matrix"], A["plan"], "P1")
        o = next(o for o in b["options"] if o["volunteer"] == "v2")
        self.assertEqual(o["label"], "Feasible backup with capacity loss")
        self.assertEqual(b["status"], "coverage_only")

    def test_unassigned_pickup_has_nothing_to_back_up(self):
        snap = snapshot({"v1": volunteer(capacity=2)})
        A = go.analyse(snap, SIM)
        self.assertEqual(go.backups(snap, A["problem"], A["matrix"], A["plan"], "P1")["status"], "not_assigned")


class TestRecommendations(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot({"v1": volunteer(loc=north(6)), "v2": volunteer(loc=north(1), capacity=10), "v3": volunteer(loc=north(12)), "v4": volunteer(loc=None)})
        A = go.analyse(self.snap, SIM)
        self.out = go.recommend(self.snap, A["problem"], A["matrix"], A["plan"], "P1")

    def test_recommended_first_then_eligible_then_unverified_then_rejected(self):
        self.assertEqual([r["code"] for r in self.out["candidates"]], ["v1", "v3", "v4", "v2"])

    def test_explains_why_the_closer_volunteer_was_rejected(self):
        self.assertEqual(self.out["closer"]["code"], "v2")
        self.assertIn("cannot be split", self.out["closer"]["why"])

    def test_no_confidence_percentage(self):
        self.assertNotRegex(json.dumps(self.out).lower(), r"confidence|probability|\d+\s?%")

    def test_individually_eligible_is_distinct_from_assignable(self):
        snap = snapshot({"v1": volunteer(), "v2": volunteer(loc=north(20))}, {"P1": pickup(), "P2": pickup(qty=30)})
        A = go.analyse(snap, SIM)
        taken = A["plan"]["assign"]
        rec = go.recommend(snap, A["problem"], A["matrix"], A["plan"], "P1")
        other = next(r for r in rec["candidates"] if r["code"] == taken["P2"])
        self.assertEqual(other["status"], routing.FEASIBLE)
        self.assertFalse(other["assignable"])
        self.assertIn("Individually eligible", other["reason"])


class TestVolunteerWording(unittest.TestCase):
    """Text shown to a volunteer about a pickup they do not hold must not help locate the collection point."""

    def text(self, snap):
        return route_api.volunteer_reasons(evaluate(snap)["reasons"])

    def test_distance_refusal_gives_no_distance(self):
        out = self.text(snapshot({"v1": volunteer(max_km=3)}))
        self.assertIn("longer than the travel distance you set", out)
        self.assertNotRegex(out, r"\d")

    def test_deadline_refusal_gives_no_times_or_opening_hours(self):
        snap = snapshot(pickups={"P1": pickup(by=at(hours=3), deliver=at(hours=12))})
        snap["hubs"]["h1"]["window"] = "15:00 to 18:00"
        out = self.text(snap)
        self.assertIn("before the collection deadline", out)
        self.assertNotRegex(out, r"\d")

    def test_stock_refusal_gives_no_stock_figure(self):
        snap = snapshot()
        snap["hubs"]["h1"]["free"] = 7
        self.assertNotRegex(self.text(snap), r"\d")


class TestComparison(unittest.TestCase):
    def test_warmlink_never_assigns_fewer_blankets_than_either_baseline(self):
        rng = random.Random(5)
        for _ in range(250):
            G = random_problem(rng)
            M = {p: {c: {"km_to_supplier": G["costs"][p, c][1] / 2000} for c in cs} for p, cs in G["pairs"].items()}
            total = lambda a: sum(G["pickups"][p]["qty"] for p in a)  # noqa: E731
            best = go.solve(G, time_limit=10)["value"]
            self.assertGreaterEqual(best, total(go.first_eligible(G, M)))
            self.assertGreaterEqual(best, total(go.nearest_feasible(G, M)))

    def test_three_rows_on_identical_inputs(self):
        snap = snapshot({"v1": volunteer(), "v2": volunteer(loc=north(5))}, {"P1": pickup(), "P2": pickup(qty=30)})
        A = go.analyse(snap, SIM)
        rows = go.compare(snap, A["problem"], A["matrix"])
        self.assertEqual([r["key"] for r in rows], ["first", "nearest", "warmlink"])
        self.assertEqual({r["pickups"] for r in rows}, {2})


class TestAuditFixes(unittest.TestCase):
    def test_demand_ledger_identity_holds_with_returns_pending(self):
        sites = {"a": {"issue": None, "quantity": 100, "committed": 30, "free": 70}, "b": {"issue": None, "quantity": 60, "committed": 10, "free": 50},
                 "c": {"issue": "expired", "quantity": 999, "committed": 0, "free": None}}
        trips = {"x": {"state": "reserved", "qty": 30}, "y": {"state": "moving", "qty": 10, "delivered": 0, "returned": 0}, "z": {"state": "returning", "qty": 25, "delivered": 5, "returned": 0}}
        d = operations.demand_ledger(sites, trips)
        self.assertEqual(d["total_outstanding"], d["committed"] + d["unallocated"])
        self.assertEqual((d["total_outstanding"], d["committed"], d["unallocated"], d["needs_reconfirmation"]), (160, 40, 120, 1))
        self.assertEqual(d["physically_with_volunteers"], d["moving_to_shelters"] + d["returning_to_suppliers"])

    def test_no_current_requirement_is_unknown_not_zero(self):
        self.assertIsNone(operations.demand_ledger({}, {})["total_outstanding"])

    def test_volunteer_counts_partition_the_register(self):
        v = {"free": {"from": at(hours=-1), "until": at(hours=5)}, "busy": {"from": at(hours=-1), "until": at(hours=5)},
             "later": {"from": at(hours=2), "until": at(hours=9)}, "ended": {"from": at(hours=-9), "until": at(hours=-1)}}
        c = operations.volunteer_counts(v, {"busy": {}}, at())
        self.assertEqual(c["registered"], c["free_now"] + c["assigned"] + c["starts_later"] + c["shift_ended"])
        self.assertEqual((c["free_now"], c["assigned"], c["starts_later"], c["shift_ended"], c["active_shift"]), (1, 1, 1, 1, 3))

    def classify(self, option, keeps=None, checks=(True, True, True)):
        rows = [(label, ok) for label, ok in zip(("capacity", "collection", "delivery"), checks)]
        a = {"capacity": 9, "from": at(hours=-1), "until": at(hours=2)}
        p = {"qty": 20, "by": at(hours=6), "deliver": at(hours=10)}
        return optimise._backup_class({"volunteer": "dv-1", **option}, rows, True, keeps, p, a, 100)

    def test_unfinished_backup_search_is_a_timeout_never_infeasible(self):
        for status in ("not_run", "timeout", "bounded"):
            self.assertEqual(self.classify({"covers": False, "status": status})[0], "timeout", status)

    def test_only_a_proof_or_a_broken_rule_makes_a_backup_infeasible(self):
        self.assertEqual(self.classify({"covers": False, "status": "infeasible"})[0], "infeasible")
        kind, why = self.classify({"covers": False, "status": "not_run"}, checks=(False, True, True))
        self.assertEqual(kind, "infeasible")
        self.assertIn("carries 9 blankets", why)

    def test_backup_capacity_effect_is_three_valued(self):
        self.assertEqual(self.classify({"covers": True, "after": 100}, keeps=True)[0], "feasible")
        self.assertEqual(self.classify({"covers": True, "after": 80}, keeps=False)[0], "feasible_capacity_loss")
        self.assertEqual(self.classify({"covers": True, "after": 80}, keeps=None)[0], "unverified")

    def test_officers_cannot_claim_and_volunteers_cannot_assign(self):
        self.assertNotIn("claim", access.COMMANDS["duty_officer"])
        self.assertIn("assign", access.COMMANDS["duty_officer"])
        self.assertNotIn("assign", access.COMMANDS["volunteer"])
        self.assertNotIn("assign", access.COMMANDS["supplier"])


# ------------------------------------------------------------------ the simulator, in memory
class TestSimulation(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot({"v1": volunteer(), "v2": volunteer(loc=north(6), capacity=25)}, {"P1": pickup(), "P2": pickup(qty=30)})
        self.frozen = copy.deepcopy(self.snap)

    def run_sim(self, **sc):
        out = simulation.run(self.snap, sc, SIM)
        self.assertEqual(self.snap, self.frozen, "a simulation changed its input")
        self.assertTrue(out["hypothetical"])
        return out

    def test_withdrawal(self):
        out = self.run_sim(type="volunteer_unavailable", volunteer="v1")
        self.assertLess(out["after"]["metrics"]["blankets"], out["before"]["metrics"]["blankets"])
        self.assertTrue(out["changes"])

    def test_supplier_stock_reduced(self):
        out = self.run_sim(type="supplier_stock", hub="h1", quantity=30)
        self.assertLessEqual(out["after"]["metrics"]["blankets"], 30)

    def test_demand_increased(self):
        out = self.run_sim(type="demand_increase", site="s1", quantity=40)
        self.assertEqual(out["after"]["metrics"]["unmet_demand"] - out["before"]["metrics"]["unmet_demand"], 40)

    def test_deadline_shorter(self):
        out = self.run_sim(type="deadline_shorter", pickup="P1", minutes=10)
        self.assertNotIn("P1", [a["pickup"] for a in out["after"]["assignments"]])

    def test_supplier_unavailable(self):
        out = self.run_sim(type="supplier_unavailable", hub="h1")
        self.assertEqual(out["after"]["metrics"]["blankets"], 0)
        self.assertTrue(out["broken"])

    def test_route_unavailable(self):
        out = self.run_sim(type="route_unavailable", pickup="P1", leg=2)
        self.assertNotIn("P1", [a["pickup"] for a in out["after"]["assignments"]])
        self.assertIn("route_blocked", {r["code"] for b in out["broken"] for r in b["reasons"]})

    def test_backup_becomes_available(self):
        out = self.run_sim(type="backup_available", area="connaught-place", vehicle="truck", capacity=100)
        self.assertGreaterEqual(out["after"]["metrics"]["blankets"], out["before"]["metrics"]["blankets"])

    def test_all_required_metrics_are_reported(self):
        out = self.run_sim(type="volunteer_unavailable", volunteer="v2")
        for side in ("before", "after"):
            for k in ("blankets", "covered", "unassigned", "km", "minutes", "critical_volunteers", "backup_covered", "deadline_violations"):
                self.assertIn(k, out[side]["metrics"])

    def test_invalid_scenarios_are_refused(self):
        for sc in (None, {}, {"type": "earthquake"}, {"type": "volunteer_unavailable", "volunteer": "nobody"}, {"type": "supplier_stock", "hub": "h1", "quantity": -1},
                   {"type": "supplier_stock", "hub": "h1", "quantity": 99999}, {"type": "demand_increase", "site": "s1", "quantity": "many"},
                   {"type": "deadline_shorter", "pickup": "P1", "minutes": 100000}, {"type": "route_unavailable", "pickup": "P1", "leg": 3},
                   {"type": "backup_available", "area": "atlantis", "vehicle": "car", "capacity": 5}, {"type": "supplier_unavailable", "hub": ["h1"]}):
            with self.assertRaises(simulation.Invalid, msg=sc):
                simulation.run(self.snap, sc, SIM)
            self.assertEqual(self.snap, self.frozen)


class TestMatrixCache(unittest.TestCase):
    def test_same_snapshot_is_computed_once(self):
        travel_matrix.clear()
        s = snapshot()
        self.assertIs(travel_matrix.matrix(s, SIM), travel_matrix.matrix(copy.deepcopy(s), SIM))

    def test_changed_snapshot_is_recomputed(self):
        a, b = snapshot(), snapshot({"v1": volunteer(capacity=3)})
        self.assertNotEqual(travel_matrix.matrix(a, SIM)["P1"]["v1"]["status"], travel_matrix.matrix(b, SIM)["P1"]["v1"]["status"])

    def test_engine_outage_is_not_cached(self):
        class Down:
            def open(self, url, timeout):
                raise OSError
        p = rp.OsrmProvider("http://127.0.0.1:5000", opener=Down())
        travel_matrix.clear()
        self.assertIsNot(travel_matrix.matrix(snapshot(), p), travel_matrix.matrix(snapshot(), p))


# ====================================================================== Group 2: simulated operations on a temporary demonstration
_TMP = None
MASTER = None
_COUNTER = [0]


def master():
    global _TMP, MASTER
    if MASTER is None:
        _TMP = tempfile.TemporaryDirectory()
        MASTER = Path(_TMP.name) / "master"
        env = demo.prepare(MASTER)
        stores = demo.Stores(env)
        out = demo.build(stores, offline=True, log=lambda *_: None)
        demo.write_credentials(env, out["credentials"])
    return MASTER


def tearDownModule():
    global _TMP, MASTER
    if _TMP is not None:
        _TMP.cleanup()
    _TMP = MASTER = None  # a later module that borrows clone() (tests.test_phase5b1) must rebuild, not copy a deleted folder


def clone():
    src = master()
    _COUNTER[0] += 1
    target = Path(_TMP.name) / f"copy{_COUNTER[0]}"
    shutil.copytree(src, target)
    return demo.Stores(demo.prepare(target)), target


def api_for(st):
    roster = lambda: demo.roster_profile(st.demand)  # noqa: E731
    return route_api.Routes(st.store, st.demand, st.auth, demo=True, roster=roster)


class TestScenariosKtoR(unittest.TestCase):
    """Each scenario posts simulated records through the ordinary commands; the outcome asserted here is computed by the real engine."""

    def run_scenario(self, key):
        st, _ = clone()
        e = demo.apply_scenario(st, key)
        self.assertEqual(invariants.check(st.store.get()), [], key)
        return e["extra"]

    def test_k_nearest_volunteer_lacks_capacity(self):
        x = self.run_scenario("K")
        self.assertEqual((x["near_status"], x["far_status"]), ("rejected", "feasible"))

    def test_l_farther_volunteer_meets_the_deadline(self):
        x = self.run_scenario("L")
        self.assertEqual((x["near_status"], x["far_status"]), ("rejected", "feasible"))

    def test_m_route_closure(self):
        x = self.run_scenario("M")
        self.assertEqual((x["before"], x["after"]), ("feasible", "rejected"))

    def test_n_withdrawal_reduces_deliverable_blankets(self):
        x = self.run_scenario("N")
        self.assertGreater(x["criticality"], 0)
        if x["proven"]:
            self.assertEqual(x["planned_before"] - x["planned_after"], x["criticality"])

    def test_o_another_volunteer_prevents_the_loss(self):
        x = self.run_scenario("O")
        self.assertGreaterEqual(x["planned_after"], x["planned_before"])
        self.assertTrue(x["replacement"])

    def test_p_geography_leaves_the_pickup_unassigned(self):
        x = self.run_scenario("P")
        self.assertEqual((x["status"], x["eligible"]), ("rejected", 0))
        self.assertIn("distance_exceeds", x["codes"])

    def test_q_new_supplier_shortens_the_journey(self):
        x = self.run_scenario("Q")
        self.assertLess(x["near_km"], x["far_km"])

    def test_r_deadline_cannot_be_met(self):
        x = self.run_scenario("R")
        self.assertEqual(x["eligible"], 0)
        self.assertGreater(x["late"], 0)


class TestDemoOperations(unittest.TestCase):
    def setUp(self):
        self.st, self.folder = clone()
        self.api = api_for(self.st)

    def identity(self, code):
        return self.st.auth.get(self.st.auth.owner_of("volunteer", code))

    def test_showcase_volunteers_cover_the_five_states(self):
        rows = {r["state"]: r for r in demo.showcase(self.st)} if isinstance(demo.showcase(self.st), list) else demo.showcase(self.st)
        stored = self.st.demand.meta_get("demo_showcase", [])
        self.assertEqual(len(stored), 5)
        self.assertEqual(len({r["state"] for r in stored}), 5)
        self.assertTrue(all(r["code"] and r["account"] for r in stored), stored)
        self.assertTrue(rows)

    def test_analysis_is_read_only(self):
        before_doc = json.dumps(self.st.store.get(), sort_keys=True)
        out = self.api.intelligence()
        pid = out["pickups"][0]["id"]
        self.api.pickup(pid)
        self.api.criticality()
        self.api.compare()
        self.assertEqual(json.dumps(self.st.store.get(), sort_keys=True), before_doc)

    def test_every_simulation_type_leaves_the_stored_records_untouched(self):
        before_doc = json.dumps(self.st.store.get(), sort_keys=True)
        o = self.api.options()
        hub = next(h for h in o["hubs"] if h["free"] > 0)
        bodies = [{"type": "volunteer_unavailable", "volunteer": o["volunteers"][0]["code"]}, {"type": "supplier_stock", "hub": hub["key"], "quantity": 0},
                  {"type": "demand_increase", "site": o["sites"][0]["key"], "quantity": 25, "hub": hub["key"]}, {"type": "deadline_shorter", "pickup": o["pickups"][0]["id"], "minutes": 15},
                  {"type": "supplier_unavailable", "hub": hub["key"]}, {"type": "route_unavailable", "pickup": o["pickups"][0]["id"], "leg": 1},
                  {"type": "backup_available", "area": o["areas"][0]["id"], "vehicle": "van", "capacity": 70}]
        for body in bodies:
            self.assertTrue(self.api.simulate(body)["hypothetical"], body)
        self.assertEqual(json.dumps(self.st.store.get(), sort_keys=True), before_doc)

    def test_invalid_simulation_is_a_400(self):
        with self.assertRaises(AuthError) as cm:
            self.api.simulate({"type": "earthquake"})
        self.assertEqual(cm.exception.status, 400)

    def test_result_is_marked_stale_by_the_next_board_change(self):
        first = self.api.intelligence()
        demo.apply_scenario(self.st, "K")
        self.assertGreater(self.st.store.get()["version"], first["revision"])
        self.assertNotEqual(self.api.intelligence()["digest"], first["digest"])

    def test_inventory_is_conserved_across_the_analysis(self):
        stock = lambda: {k: h["quantity"] for k, h in self.st.store.get()["hubs"].items()}  # noqa: E731
        a = stock()
        self.api.intelligence()
        self.assertEqual(stock(), a)
        self.assertEqual(invariants.check(self.st.store.get()), [])

    # ---- claims
    def claimable(self):
        out = self.api.intelligence()
        for row in out["pickups"]:
            if row["state"] != "planned":
                continue
            ident = self.identity(row["volunteer"]) if self.st.auth.owner_of("volunteer", row["volunteer"]) else None
            if ident:
                return row["id"], ident
        self.skip_reason = "no planned pickup has a volunteer with an account"
        return None, None

    def claim_request(self, pid, ident, token):
        doc = self.st.store.get()
        return {"action": "claim", "id": token, "version": doc["version"], "confirmed": True, "pickup": pid, "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": ident.code}

    def officer(self):
        row = next(a for a in self.st.auth.list_accounts() if a["role"] == "duty_officer")
        return self.st.auth.get(row["id"])

    def open_pair(self):
        """An open pickup and a free volunteer code the board itself would accept for it."""
        state = service.board_state(self.st.store.get())
        for p in state["ops"]["pickups"]:
            if p.get("claimable") and p["eligible"]:
                return p["id"], p["eligible"][0]
        self.fail("the demonstration has no claimable pickup")

    def test_officer_cannot_claim(self):
        pid, code = self.open_pair()
        doc = self.st.store.get()
        req = {"action": "claim", "id": "officer-claim-01", "version": doc["version"], "confirmed": True, "pickup": pid, "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": code}
        self.assertEqual(service.secure_execute(self.st.store, self.st.auth, self.officer(), req)["code"], 403)

    def test_officer_assignment_needs_a_reason(self):
        pid, code = self.open_pair()
        doc = self.st.store.get()
        req = {"action": "assign", "id": "officer-assign-01", "version": doc["version"], "confirmed": True, "pickup": pid, "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": code}
        res = service.secure_execute(self.st.store, self.st.auth, self.officer(), req)
        self.assertNotEqual(res["code"], 200)
        self.assertNotIn(code.casefold(), self.st.store.get()["trips"])

    def test_officer_assignment_is_recorded_with_the_officer_and_the_reason(self):
        pid, code = self.open_pair()
        doc = self.st.store.get()
        who = self.officer()
        req = {"action": "assign", "id": "officer-assign-02", "version": doc["version"], "confirmed": True, "pickup": pid, "pickup_rev": doc["pickups"][pid].get("rev", 0),
               "driver": code, "reason": "Volunteer asked by telephone to be assigned"}
        res = service.secure_execute(self.st.store, self.st.auth, who, req)
        self.assertEqual(res["code"], 200, res.get("message"))
        after = self.st.store.get()
        trip = after["trips"][code.casefold()]
        self.assertEqual(trip["assigned_by"], who.code)
        self.assertIn("Volunteer asked by telephone", json.dumps(after["log"][-5:]) + json.dumps(after["log"][:5]))
        self.assertEqual(invariants.check(after), [])

    def test_a_volunteer_cannot_assign(self):
        pid, code = self.open_pair()
        row = next(a for a in self.st.auth.list_accounts() if a["role"] == "volunteer" and a["status"] == "active")
        req = {"action": "assign", "id": "volunteer-assign-1", "version": self.st.store.get()["version"], "confirmed": True, "pickup": pid, "driver": code, "reason": "x"}
        self.assertEqual(service.secure_execute(self.st.store, self.st.auth, self.st.auth.get(row["id"]), req)["code"], 403)

    def test_claim_gate_refuses_a_journey_that_cannot_meet_the_deadline(self):
        e = demo.apply_scenario(self.st, "R")
        pid = e["extra"]["pickup"]
        snap = self.api.snapshot()
        ident = None
        for code, v in snap["volunteers"].items():
            owner = self.st.auth.owner_of("volunteer", code)
            who = self.st.auth.get(owner) if owner else None
            if who and who.status == "active" and not v["busy"] and v["capacity"] >= snap["pickups"][pid]["qty"] and v["loc"] and not v["loc_expired"]:
                ev = routing.evaluate(snap, pid, code, self.api.provider, self.api.model)
                if any(r["code"] in route_api.GATE_CODES for r in ev["reasons"]):
                    ident = who
                    break
        self.assertIsNotNone(ident, "no linked volunteer to test with")
        before = self.st.store.get()
        res = service.secure_execute(self.st.store, self.st.auth, ident, self.claim_request(pid, ident, "gated-claim-0001"), gate=self.api.claim_gate)
        self.assertEqual((res["code"], res["reason"]), (409, "journey_infeasible"))
        self.assertIn("Nothing was reserved", res["message"])
        self.assertEqual(self.st.store.get(), before)

    def test_gate_runs_before_the_board_transaction(self):
        calls = []

        class Watching:
            def __init__(self, inner):
                self.inner = inner

            def __getattr__(self, name):
                if name in ("save", "put", "replace", "update"):
                    calls.append("write")
                return getattr(self.inner, name)

        def gate(_cmd):
            calls.append("gate")
            return "refused for the test"
        pid, _ = self.open_pair()
        row = next(a for a in self.st.auth.list_accounts() if a["role"] == "volunteer" and a["status"] == "active")
        ident = self.st.auth.get(row["id"])
        res = service.secure_execute(Watching(self.st.store), self.st.auth, ident, self.claim_request(pid, ident, "gate-order-00001"), gate=gate)
        self.assertEqual(res["reason"], "journey_infeasible")
        self.assertEqual(calls, ["gate"])

    def test_duplicate_claims_only_one_wins(self):
        pid, _ = self.open_pair()
        state = service.board_state(self.st.store.get())
        p = next(x for x in state["ops"]["pickups"] if x["id"] == pid)
        linked = [self.identity(c.casefold()) for c in p["eligible"] if self.st.auth.owner_of("volunteer", c.casefold())]
        if not linked:
            self.skipTest("no eligible volunteer with an account")
        first = self.claim_request(pid, linked[0], "first-claim-0001")
        self.assertEqual(service.secure_execute(self.st.store, self.st.auth, linked[0], first)["code"], 200)
        other = linked[1] if len(linked) > 1 else linked[0]
        second = {**first, "id": "second-claim-001", "driver": other.code}
        self.assertEqual(service.secure_execute(self.st.store, self.st.auth, other, second)["code"], 409)
        self.assertEqual(sum(1 for t in self.st.store.get()["trips"].values() if t.get("pickup") == pid), 1)

    def test_replaying_the_same_request_is_idempotent(self):
        pid, _ = self.open_pair()
        state = service.board_state(self.st.store.get())
        p = next(x for x in state["ops"]["pickups"] if x["id"] == pid)
        linked = [self.identity(c.casefold()) for c in p["eligible"] if self.st.auth.owner_of("volunteer", c.casefold())]
        if not linked:
            self.skipTest("no eligible volunteer with an account")
        req = self.claim_request(pid, linked[0], "replayed-claim-01")
        self.assertEqual(service.secure_execute(self.st.store, self.st.auth, linked[0], req)["code"], 200)
        v = self.st.store.get()["version"]
        again = service.secure_execute(self.st.store, self.st.auth, linked[0], req)
        self.assertEqual((again["code"], again["reason"]), (200, "duplicate"))
        self.assertEqual(self.st.store.get()["version"], v)


class TestRoutesOverHttp(unittest.TestCase):
    OFFICER_GET = ("/api/routes/intelligence", "/api/routes/criticality", "/api/routes/compare", "/api/routes/options")

    @classmethod
    def setUpClass(cls):
        cls.stores, cls.folder = clone()
        cls.creds = {}
        for line in (cls.folder / "credentials.txt").read_text(encoding="utf-8").splitlines():
            m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
            if m and m.group(2) == "active":
                cls.creds.setdefault(m.group(1), []).append({"email": m.group(3), "password": m.group(4), "code": m.group(5)})
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--demo-dir", str(cls.folder), "--offline", "--map-tiles", "none",
                                     "--port", str(cls.port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.base = f"http://127.0.0.1:{cls.port}"
        for _ in range(200):
            try:
                urlopen(cls.base + "/api/public", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        cls.clients = {}

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)

    def client(self, role, code=None):
        key = (role, code)
        if key not in self.clients:
            a = next(x for x in self.creds[role] if code is None or x["code"].casefold() == code.casefold())
            c = Client(self.base)
            status, _, body = c.login(a["email"], a["password"])
            self.assertEqual(status, 200, body)
            self.clients[key] = c
        return self.clients[key]

    def showcase(self, state):
        return next(r["code"] for r in self.stores.demand.meta_get("demo_showcase", []) if r["state"] == state)

    def test_anonymous_is_refused(self):
        c = Client(self.base)
        for path in (*self.OFFICER_GET, "/api/routes/pickup?id=x", "/api/routes/mine"):
            self.assertEqual(c.get(path)[0], 401, path)

    def test_officer_reads_every_page_endpoint(self):
        c = self.client("duty_officer")
        for path in self.OFFICER_GET:
            s, _, body = c.get(path)
            self.assertEqual(s, 200, (path, body))
        s, _, d = c.get("/api/routes/intelligence")
        s, _, p = c.get("/api/routes/pickup?id=" + d["pickups"][0]["id"])
        self.assertEqual(s, 200)
        self.assertIn("candidates", p)

    def test_unknown_pickup_is_404(self):
        self.assertEqual(self.client("duty_officer").get("/api/routes/pickup?id=nope")[0], 404)

    def test_no_road_network_claim(self):
        _, _, d = self.client("duty_officer").get("/api/routes/intelligence")
        self.assertFalse(d["provider"]["road_network"])
        self.assertEqual(d["provider"]["label"], "Estimated travel time — simulation model")

    def test_supplier_and_volunteer_cannot_read_officer_routes(self):
        for role in ("supplier", "volunteer"):
            c = self.client(role)
            for path in (*self.OFFICER_GET, "/api/routes/pickup?id=x"):
                self.assertEqual(c.get(path)[0], 403, (role, path))
            self.assertEqual(c.post("/api/routes/simulate", {"type": "supplier_unavailable"})[0], 403, role)

    def test_officer_and_supplier_cannot_read_a_volunteers_route(self):
        for role in ("duty_officer", "supplier"):
            self.assertEqual(self.client(role).get("/api/routes/mine")[0], 403, role)

    def test_simulate_needs_csrf(self):
        self.assertEqual(self.client("duty_officer").post("/api/routes/simulate", {"type": "volunteer_unavailable"}, csrf=False)[0], 403)

    def test_simulate_over_http_changes_nothing(self):
        c = self.client("duty_officer")
        before = self.stores.store.get()
        _, _, o = c.get("/api/routes/options")
        s, _, out = c.post("/api/routes/simulate", {"type": "volunteer_unavailable", "volunteer": o["volunteers"][0]["code"]})
        self.assertEqual(s, 200, out)
        self.assertEqual(self.stores.store.get(), before)

    def test_bad_scenario_over_http_is_400(self):
        self.assertEqual(self.client("duty_officer").post("/api/routes/simulate", {"type": "earthquake"})[0], 400)

    def test_open_pickups_reveal_no_collection_point_or_position(self):
        code = self.showcase("eligible")
        c = self.client("volunteer", code)
        s, _, mine = c.get("/api/routes/mine")
        self.assertEqual(s, 200)
        self.assertTrue(mine["pickups"])
        text = json.dumps(mine["pickups"], ensure_ascii=False).casefold()
        for h in self.stores.store.get()["hubs"].values():
            self.assertNotIn(h["name"].casefold(), text)
        for banned in ('"lat"', '"lon"', '"legs"', '"geometry"', '"km_to_supplier"'):
            self.assertNotIn(banned, text)
        for row in mine["pickups"].values():
            self.assertTrue(row["km"] is None or isinstance(row["km"], int))

    def test_route_is_shown_only_to_the_volunteer_holding_the_delivery(self):
        holder = self.showcase("active")
        s, _, mine = self.client("volunteer", holder).get("/api/routes/mine")
        self.assertEqual(s, 200)
        self.assertEqual([x["label"] for x in mine["active"]["timeline"]],
                         ["Assignment confirmed", "Awaiting collection", "Collected", "In transit", "Delivery reported", "Receipt verified"])
        self.assertTrue(mine["active"]["hub"]["name"])
        _, _, other = self.client("volunteer", self.showcase("none")).get("/api/routes/mine")
        self.assertIsNone(other["active"])
        self.assertNotIn(mine["active"]["id"], json.dumps(other))

    def test_public_endpoint_exposes_no_volunteer_position(self):
        _, _, body = Client(self.base).get("/api/public")
        text = json.dumps(body)
        for key, row in self.stores.demand.locations().items():
            if key.startswith("volunteer:"):
                self.assertNotIn(f'{row["lat"]}', text)


class TestLiveDemoIsolation(unittest.TestCase):
    """A live server on temporary storage: straight-line distances only, no travel times, no demonstration records."""

    @classmethod
    def setUpClass(cls):
        cls.server = Server()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def test_live_mode_claims_no_travel_time(self):
        c = self.server.client()
        self.assertEqual(c.login("officer-test@example.invalid")[0], 200)
        s, _, d = c.get("/api/routes/intelligence")
        self.assertEqual(s, 200, d)
        self.assertFalse(d["demo"])
        self.assertEqual(d["provider"]["kind"], "straight_line")
        self.assertFalse(d["provider"]["has_duration"])
        self.assertEqual(d["pickups"], [])

    def test_live_mode_has_no_simulated_volunteers(self):
        c = self.server.client()
        self.assertEqual(c.login("officer-test@example.invalid")[0], 200)
        _, _, o = c.get("/api/routes/options")
        self.assertEqual(o["volunteers"], [])

    def test_demonstration_credentials_do_not_sign_in_to_live(self):
        master()
        line = next(x for x in (MASTER / "credentials.txt").read_text(encoding="utf-8").splitlines() if x.startswith("duty_officer"))
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)", line)
        self.assertNotEqual(Client(self.server.base).login(m.group(3), m.group(4))[0], 200)


# ====================================================================== Group 3: real public data
class TestRealPublicData(unittest.TestCase):
    def test_routed_shelters_keep_their_real_dusib_codes(self):
        st, _ = clone()
        import demand as dm
        official = dm.official_shelters(st.store)
        snap = api_for(st).snapshot()
        coded = [s for s in snap["sites"].values() if s["code"]]
        self.assertTrue(coded)
        for s in coded:
            self.assertIn(s["code"], official)


# ====================================================================== Group 4: real operational verification (pending)
class TestRealOperationalPending(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("WARMLINK_OSRM_URL"), "PENDING: no locally hosted road-network engine is configured, so road routing has not been verified")
    def test_road_network_route_from_a_real_engine(self):
        leg = rp.OsrmProvider(os.environ["WARMLINK_OSRM_URL"]).route(pt(28.6315, 77.2167), pt(28.6129, 77.2295), "car")
        self.assertEqual(leg["kind"], "road")

    @unittest.skip("PENDING: estimated journey times have not been compared with timed real deliveries; no authorised field data exists")
    def test_estimated_times_against_timed_deliveries(self):
        pass

    @unittest.skip("PENDING: no authorised real supplier, volunteer or delivery has been routed through WarmLink")
    def test_an_authorised_real_delivery_end_to_end(self):
        pass


if __name__ == "__main__":
    unittest.main()
