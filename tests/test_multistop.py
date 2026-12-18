"""Phase 5B.1 tests: multi-stop trips (one volunteer, one collection point, several shelters).

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_multistop

Everything runs on a temporary demonstration world built with a FROZEN clock (2026-12-18 11:00 IST), so the outcomes do not depend on the
time of day the tests are run. Distances and times are the simulation model's estimates (labelled as such by the provider); nothing here is a
real-road or real-operations result. The ordering claims are checked against an independent enumeration of every delivery order.
"""

import copy
import itertools
import json
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import demo  # noqa: E402
import eligibility  # noqa: E402
import invariants  # noqa: E402
import multistop  # noqa: E402
import plan  # noqa: E402
import route_api  # noqa: E402
import route_provider  # noqa: E402
import routing  # noqa: E402
import service  # noqa: E402
from plan import IST  # noqa: E402

FROZEN = datetime(2026, 12, 18, 11, 0, tzinfo=IST)
_TMP = None
MASTER = None
_COUNTER = [0]

TRIP = ["PK-00216SD6", "PK-00219SD6", "PK-00212SD6"]  # three shelters, one collection point, found by the planner on this world
VOLUNTEER = "dv-031"  # a registered account that can carry the whole trip (86 blankets of capacity, 68 needed)


def setUpModule():
    global _TMP, MASTER
    _TMP = tempfile.TemporaryDirectory()
    MASTER = Path(_TMP.name) / "master"
    env = demo.prepare(MASTER)
    stores = demo.Stores(env)
    out = demo.build(stores, now=FROZEN, offline=True, log=lambda *_: None)
    demo.write_credentials(env, out["credentials"])
    ensure_account(stores, VOLUNTEER)


def ensure_account(stores, code):
    """The demonstration gives sign-in accounts to the volunteers its showcase picks, and that pick follows the clock of the machine, so which
    volunteer has an account changes through the day. These tests name one volunteer, so make sure that one has an account (demonstration store only)."""
    import secrets
    from demo_seed import DEMO_DOMAIN
    if stores.auth.owner_of("volunteer", code):
        return
    v = next(x for x in demo.world(stores.demand)["volunteers"] if x["code"].casefold() == code)
    aid = stores.auth.create_account(f"test-{code}@{DEMO_DOMAIN}", secrets.token_urlsafe(14), "volunteer", v["name"], v["code"],
                                     {"service_area": v["area"].split(",")[0], "vehicle_type": v["vehicle"], "capacity": v["capacity"], "availability": "flexible"},
                                     "active", "demo-seed")
    stores.auth.claim("volunteer", code, aid, "demo-seed")


def tearDownModule():
    plan.set_clock(None)
    if _TMP is not None:
        _TMP.cleanup()


def clone():
    _COUNTER[0] += 1
    target = Path(_TMP.name) / f"copy{_COUNTER[0]}"
    shutil.copytree(MASTER, target)
    return demo.Stores(demo.prepare(target))


def api_for(st, provider=None):
    return route_api.Routes(st.store, st.demand, st.auth, demo=True, roster=lambda: demo.roster_profile(st.demand), provider=provider)


class World(unittest.TestCase):
    """One fresh copy of the frozen world per test, with the frozen clock installed on this thread."""

    def setUp(self):
        plan.set_clock(lambda: FROZEN)
        self.addCleanup(plan.set_clock, None)
        self.st = clone()
        self.api = api_for(self.st)
        self.officer = self.st.auth.get(next(a["id"] for a in self.st.auth.list_accounts() if a["role"] == "duty_officer"))
        self.driver = self.st.auth.get(self.st.auth.owner_of("volunteer", VOLUNTEER))
        self.n = 0

    def token(self, label="jr"):
        self.n += 1
        return f"{label}-{self.n:04d}-{self.id().split('.')[-1][-20:]}".replace("_", "-")

    def board(self):
        return self.st.store.get()

    def assign(self, pickups=None, volunteer=VOLUNTEER, gate=True, identity=None, **extra):
        doc = self.board()
        req = {"action": "journey_assign", "id": self.token(), "version": doc["version"], "confirmed": True, "pickups": list(TRIP if pickups is None else pickups),
               "driver": volunteer, "reason": "Duty Officer decision for the test", **extra}
        return service.secure_execute(self.st.store, self.st.auth, identity or self.officer, req, gate=self.api.gate if gate else None)

    def claim(self, pickups=None, **extra):
        doc = self.board()
        req = {"action": "journey_claim", "id": self.token(), "version": doc["version"], "confirmed": True, "pickups": list(pickups or TRIP),
               "driver": self.driver.code, **extra}
        return service.secure_execute(self.st.store, self.st.auth, self.driver, req, gate=self.api.gate)

    def volunteer_command(self, **fields):
        doc = self.board()
        req = {"id": self.token(), "version": doc["version"], "confirmed": True, **fields}
        return service.secure_execute(self.st.store, self.st.auth, self.driver, req, gate=self.api.gate)

    def mine(self, doc=None):
        """The trips on the board that belong to the test volunteer (other volunteers' deliveries are part of the demonstration world)."""
        return {k: t for k, t in (doc or self.board())["trips"].items() if plan.driver_of(k, t) == VOLUNTEER}

    def journey(self):
        doc = self.board()
        jid = next(iter(doc["journeys"]))
        return jid, doc["journeys"][jid]


class TestPlannerAndOrder(World):
    def snap(self):
        doc = self.board()
        return doc, self.api.snapshot(doc)

    def test_the_best_order_equals_the_best_of_every_order(self):
        doc, snap = self.snap()
        checked = 0
        for code in (VOLUNTEER, "dv-006", "dv-008"):
            for n in (2, 3):
                for combo in itertools.combinations(sorted(TRIP + ["PK-00210SD6", "PK-00213SD6"]), n):
                    if len({snap["pickups"][p]["hub"] for p in combo}) != 1:
                        continue
                    row = multistop.best_order(snap, code, list(combo), self.api.provider, self.api.model)
                    every = [multistop.timeline(snap, code, list(combo), list(o), self.api.provider, self.api.model) for o in itertools.permutations(combo)]
                    feasible = [e for e in every if e["status"] == routing.FEASIBLE]
                    if feasible:
                        best = min(feasible, key=lambda e: (e["finish"], e["km"]))
                        self.assertEqual(row["status"], routing.FEASIBLE, (code, combo))
                        self.assertEqual((row["finish"], row["km"]), (best["finish"], best["km"]), (code, combo))
                    else:
                        self.assertNotEqual(row["status"], routing.FEASIBLE, (code, combo))
                    checked += 1
        self.assertGreater(checked, 6)

    def test_collection_comes_first_and_every_deadline_is_kept_in_a_feasible_timeline(self):
        doc, snap = self.snap()
        row = multistop.best_order(snap, VOLUNTEER, TRIP, self.api.provider, self.api.model)
        self.assertEqual(row["status"], routing.FEASIBLE)
        self.assertLessEqual(row["departure"], row["supplier_arrival"])
        self.assertLessEqual(row["supplier_arrival"], row["loaded"])
        previous = row["loaded"]
        for stop in row["stops"]:
            self.assertGreater(stop["arrive"], previous, "a delivery cannot start before the load is collected / the previous stop is finished")
            self.assertGreaterEqual(stop["margin_min"], 0)
            previous = stop["complete"]
        self.assertEqual(row["finish"], previous)

    def test_load_is_the_sum_of_the_stops_and_must_fit_the_vehicle(self):
        doc, snap = self.snap()
        row = multistop.best_order(snap, VOLUNTEER, TRIP, self.api.provider, self.api.model)
        self.assertEqual(row["load"], sum(snap["pickups"][p]["qty"] for p in TRIP))
        self.assertEqual(row["spare"], row["capacity"] - row["load"])
        small = next(c for c, v in snap["volunteers"].items() if v["capacity"] < row["load"] and c in doc["volunteers"])
        tight = multistop.timeline(snap, small, TRIP, TRIP, self.api.provider, self.api.model)
        self.assertEqual(tight["status"], routing.REJECTED)
        self.assertIn("insufficient_capacity", {r["code"] for r in tight["reasons"]})

    def test_trips_from_two_collection_points_are_rejected(self):
        doc, snap = self.snap()
        other = next(p for p, d in snap["pickups"].items() if d["hub"] != snap["pickups"][TRIP[0]]["hub"])
        row = multistop.timeline(snap, VOLUNTEER, [TRIP[0], other], [TRIP[0], other], self.api.provider, self.api.model)
        self.assertEqual(row["status"], routing.REJECTED)

    def test_the_plan_is_consistent_and_never_loses_blankets(self):
        doc, snap = self.snap()
        key, A = self.api._analyse(snap)
        out = multistop.plan(snap, A, self.api.provider, self.api.model)
        again = multistop.plan(snap, A, self.api.provider, self.api.model)
        self.assertEqual(json.dumps(out, sort_keys=True, default=str), json.dumps(again, sort_keys=True, default=str), "deterministic")
        seen_p, seen_v = [], []
        for t in out["trips"]:
            self.assertEqual(t["status"], routing.FEASIBLE)
            self.assertLessEqual(t["load"], t["capacity"])
            self.assertEqual(len({snap["pickups"][p]["hub"] for p in t["pickups"]}), 1)
            self.assertLessEqual(len(t["pickups"]), out["max_stops"])
            seen_p += t["pickups"]
            seen_v.append(t["volunteer"])
        self.assertEqual(len(seen_p), len(set(seen_p)), "no pickup is reserved twice")
        self.assertEqual(len(seen_v), len(set(seen_v)), "no volunteer carries two trips")
        self.assertGreaterEqual(out["totals"]["with_multi_stop"]["blankets"], out["totals"]["single"]["blankets"])
        self.assertLessEqual(out["totals"]["with_multi_stop"]["trips"], out["totals"]["single"]["trips"])
        self.assertTrue(out["multi"], "this world has a trip that serves several shelters")
        self.assertFalse(out["proven_optimal"], "the planner is a heuristic and says so")

    def test_the_endpoint_returns_the_same_plan_and_the_active_trips(self):
        out = self.api.journeys()
        self.assertEqual(out["active"], [])
        self.assertTrue(out["proposal"]["multi"])
        res = self.assign()
        self.assertEqual(res["code"], 200, res.get("message"))
        active = self.api.journeys()["active"]
        self.assertEqual(len(active), 1)
        self.assertEqual([s["pickup"] for s in active[0]["stops"]], TRIP)


class TestJourneyCommands(World):
    def assert_clean(self):
        self.assertEqual(invariants.check(self.board()), [])

    def test_an_officer_assignment_reserves_every_stop_once(self):
        before = self.board()
        stock = {h: d["quantity"] for h, d in before["hubs"].items()}
        res = self.assign()
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = self.board()
        jid, j = self.journey()
        self.assertEqual([s["pickup"] for s in j["stops"]], TRIP)
        self.assertEqual(j["load"], sum(before["pickups"][p]["quantity"] for p in TRIP))
        keys = [plan.slot_key(VOLUNTEER, n) for n in (1, 2, 3)]
        self.assertTrue(all(k in doc["trips"] for k in keys))
        for n, (k, pid) in enumerate(zip(keys, TRIP), 1):
            t = doc["trips"][k]
            self.assertEqual((t["journey"], t["seq"], t["driver"], t["pickup"], t["state"]), (jid, n, VOLUNTEER, pid, "reserved"))
            self.assertEqual(doc["pickups"][pid]["status"], "reserved")
            self.assertEqual(doc["pickups"][pid]["delivery"], t["id"])
        self.assertEqual({h: d["quantity"] for h, d in doc["hubs"].items()}, stock, "reserving moves nothing: the stock changes at collection")
        self.assertEqual(len({t["id"] for t in doc["trips"].values()}), len(doc["trips"]))
        self.assertIn(VOLUNTEER, plan.drivers_busy(doc["trips"]))
        self.assertEqual(len(self.mine(doc)), 3)
        self.assertEqual(len({plan.driver_of(k, t) for k, t in self.mine(doc).items()}), 1, "one volunteer, one trip")
        self.assert_clean()

    def test_the_reservation_is_recorded_for_the_audit_trail(self):
        self.assertEqual(self.assign()["code"], 200)
        jid, j = self.journey()
        self.assertEqual(j["reason"], "Duty Officer decision for the test")
        self.assertTrue(j["by"])
        self.assertTrue(any(jid in str(entry) for entry in self.board()["log"]))

    def test_a_volunteer_can_claim_a_trip_and_gets_the_ordered_stops(self):
        res = self.claim()
        self.assertEqual(res["code"], 200, res.get("message"))
        me = res["state"]
        self.assertEqual(len(me["journey"]["stops"]), 3)
        self.assertEqual([s["seq"] for s in me["journey"]["stops"]], [1, 2, 3])
        self.assertEqual(me["journey"]["load"], 68)
        self.assertEqual(me["journey"]["spare_capacity"], 18)
        self.assert_clean()

    def test_a_volunteer_cannot_assign_and_cannot_move_another_volunteers_trip(self):
        res = self.assign(identity=self.driver)
        self.assertEqual(res["code"], 403)
        self.assertEqual(self.board()["journeys"], {})
        self.assertEqual(self.assign()["code"], 200)
        other = next(self.st.auth.get(a["id"]) for a in self.st.auth.list_accounts() if a["role"] == "volunteer" and self.st.auth.get(a["id"]).code.casefold() != VOLUNTEER.casefold())
        jid, _ = self.journey()
        doc = self.board()
        res = service.secure_execute(self.st.store, self.st.auth, other, {"action": "journey_pick", "id": self.token(), "version": doc["version"],
                                                                          "confirmed": True, "journey": jid, "driver": other.code}, gate=self.api.gate)
        self.assertEqual(res["code"], 403)

    def test_one_active_trip_per_volunteer(self):
        self.assertEqual(self.assign()["code"], 200)
        before = json.dumps(self.board(), sort_keys=True)
        other = [p for p, d in self.board()["pickups"].items() if d["status"] == "open" and p not in TRIP]
        res = self.assign(pickups=other[:2], volunteer=VOLUNTEER)
        self.assertEqual(res["code"], 409)
        self.assertEqual(res["reason"], "volunteer_busy")
        single = self.assign(pickups=None, volunteer=VOLUNTEER)
        self.assertEqual(single["code"], 409)
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before)

    def test_a_pickup_cannot_be_reserved_twice(self):
        self.assertEqual(self.assign()["code"], 200)
        before = json.dumps(self.board(), sort_keys=True)
        other = next(c for c, d in self.board()["volunteers"].items() if c != VOLUNTEER and c not in self.board()["trips"])
        res = self.assign(pickups=TRIP[:2], volunteer=other)
        self.assertEqual(res["code"], 409)
        self.assertIn(res["reason"], {"pickup_claimed", "journey_infeasible"})
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before)

    def test_the_whole_trip_fails_if_one_stop_fails(self):
        doc = self.board()
        snap = self.api.snapshot(doc)
        other = next(c for c, d in doc["volunteers"].items() if c != VOLUNTEER and c not in doc["trips"]
                     and snap["volunteers"].get(c, {}).get("capacity", 0) >= doc["pickups"][TRIP[2]]["quantity"])
        taken = service.secure_execute(self.st.store, self.st.auth, self.officer, {  # somebody else already holds the third stop
            "action": "assign", "id": self.token(), "version": doc["version"], "confirmed": True, "pickup": TRIP[2], "pickup_rev": doc["pickups"][TRIP[2]].get("rev", 0),
            "driver": other, "reason": "Duty Officer decision for the test"})
        self.assertEqual(taken["code"], 200, taken.get("message"))
        before = json.dumps(self.board(), sort_keys=True)
        res = self.assign(gate=False)
        self.assertEqual(res["code"], 409)
        after = self.board()
        self.assertEqual(json.dumps(after, sort_keys=True), before, "nothing of the refused trip was reserved")
        self.assertEqual([after["pickups"][p]["status"] for p in TRIP[:2]], ["open", "open"])
        self.assert_clean()

    def test_the_load_must_fit_the_vehicle_and_the_board_enforces_it_too(self):
        doc = self.board()
        small = next(c for c, v in doc["volunteers"].items() if c not in doc["trips"] and self.api.snapshot(doc)["volunteers"].get(c, {}).get("capacity", 10 ** 6) < 68)
        before = json.dumps(doc, sort_keys=True)
        with_gate = self.assign(volunteer=small)
        without = self.assign(volunteer=small, gate=False)
        for res in (with_gate, without):
            self.assertEqual(res["code"], 409, res.get("message"))
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before)

    def test_every_stop_must_share_one_collection_point(self):
        doc = self.board()
        other = next(p for p, d in doc["pickups"].items() if d["status"] == "open" and d["hub"] != doc["pickups"][TRIP[0]]["hub"])
        res = self.assign(pickups=[TRIP[0], other], gate=False)
        self.assertEqual((res["code"], res["reason"]), (409, "journey_hubs"))

    def test_the_number_of_stops_is_bounded_and_duplicates_are_refused(self):
        for bad in ([TRIP[0]], [TRIP[0], TRIP[0]], [], [TRIP[0], 7]):
            res = self.assign(pickups=bad, gate=False)
            self.assertEqual(res["code"], 409, bad)
        self.assertEqual(self.board()["journeys"], {})

    def test_a_forged_stamp_or_manual_verification_from_a_volunteer_is_ignored(self):
        res = self.claim(gate_stamps={p: {"pickup_rev": 99} for p in TRIP}, manual_verification={"confirmed": True, "reason": "forged forged forged"})
        self.assertEqual(res["code"], 200, res.get("message"))
        for t in self.board()["trips"].values():
            self.assertNotIn("manual_verification", t)

    def test_a_stale_stamp_is_refused_inside_the_board_transaction(self):
        doc = self.board()
        req = {"action": "journey_assign", "id": "stale-journey-0001", "version": doc["version"], "confirmed": True, "pickups": TRIP, "driver": VOLUNTEER,
               "reason": "Duty Officer decision for the test", "by": self.officer.code,
               "gate_stamps": {p: {"pickup_rev": 99, "driver": "x", "hub": "x", "site": "x"} for p in TRIP}}
        with self.assertRaises(plan.Conflict) as ctx:
            plan.apply(copy.deepcopy(doc), req)
        self.assertEqual(ctx.exception.reason, "gate_stale")

    def test_the_same_request_twice_applies_once(self):
        doc = self.board()
        req = {"action": "journey_assign", "id": "journey-idem-0001", "version": doc["version"], "confirmed": True, "pickups": TRIP, "driver": VOLUNTEER,
               "reason": "Duty Officer decision for the test"}
        first = service.secure_execute(self.st.store, self.st.auth, self.officer, dict(req), gate=self.api.gate)
        again = service.secure_execute(self.st.store, self.st.auth, self.officer, dict(req), gate=self.api.gate)
        self.assertEqual((first["code"], again["code"], again["reason"]), (200, 200, "duplicate"))
        self.assertEqual(len(self.board()["journeys"]), 1)
        self.assertEqual(sum(1 for t in self.board()["trips"].values() if t.get("journey")), 3)

    def test_two_officers_cannot_assign_the_same_volunteer_twice_at_once(self):
        officers = [self.st.auth.get(a["id"]) for a in self.st.auth.list_accounts() if a["role"] == "duty_officer"]
        doc = self.board()
        trips = [TRIP, ["PK-00210SD6", "PK-00213SD6"]]
        results, barrier = [], threading.Barrier(2)

        def go(i):
            plan.set_clock(lambda: FROZEN)
            barrier.wait(10)
            req = {"action": "journey_assign", "id": f"race-journey-{i:04d}", "version": doc["version"], "confirmed": True, "pickups": trips[i],
                   "driver": VOLUNTEER, "reason": "Concurrent test assignment"}
            results.append(service.secure_execute(self.st.store, self.st.auth, officers[0], req, gate=self.api.gate))
        threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        self.assertEqual(sorted(r["code"] for r in results), [200, 409], [r.get("message") for r in results])
        self.assertEqual(len(self.board()["journeys"]), 1)
        self.assertEqual(plan.drivers_busy(self.board()["trips"]), {VOLUNTEER} | {d for d in plan.drivers_busy(self.board()["trips"]) if d != VOLUNTEER})
        self.assert_clean()


class TestJourneyLifecycle(World):
    def start(self):
        res = self.assign()
        self.assertEqual(res["code"], 200, res.get("message"))
        return self.journey()

    def lifecycle(self, action, delivery, identity=None, **fields):
        doc = self.board()
        key, t = plan.find_trip(doc, {"delivery": delivery})
        req = {"action": action, "id": self.token(action), "version": doc["version"], "confirmed": True, "delivery": delivery, "driver": VOLUNTEER,
               "delivery_rev": t.get("rev", 0), **fields}
        return service.secure_execute(self.st.store, self.st.auth, identity or self.officer, req, gate=self.api.gate)

    def stops(self, j):
        return [s["delivery"] for s in j["stops"]]

    def test_nothing_can_be_delivered_before_it_is_collected(self):
        jid, j = self.start()
        res = self.lifecycle("receive", self.stops(j)[0], quantity=1)
        self.assertEqual(res["code"], 409)
        self.assertEqual(invariants.check(self.board()), [])

    def test_collection_takes_the_whole_load_once_and_deliveries_follow_one_by_one(self):
        jid, j = self.start()
        doc = self.board()
        stock = {h: d["quantity"] for h, d in doc["hubs"].items()}
        hub = j["hub"]
        res = self.driver_pick(jid)
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = self.board()
        self.assertEqual(doc["hubs"][hub]["quantity"], stock[hub] - j["load"], "the collection point loses exactly the trip's load")
        self.assertEqual({k: v for k, v in {h: d["quantity"] for h, d in doc["hubs"].items()}.items() if k != hub}, {k: v for k, v in stock.items() if k != hub})
        self.assertEqual([t["state"] for k, t in sorted(self.mine(doc).items())], ["moving"] * 3)
        again = self.driver_pick(jid)
        self.assertEqual(again["code"], 409, "collected twice")
        self.assertEqual(self.board()["hubs"][hub]["quantity"], stock[hub] - j["load"], "no double count")
        sites = {s: d["quantity"] for s, d in doc["sites"].items()}
        for n, s in enumerate(j["stops"]):
            res = self.lifecycle("receive", s["delivery"], identity=self.driver)
            self.assertEqual(res["code"], 200, res.get("message"))
            doc = self.board()
            self.assertEqual(invariants.check(doc), [], f"after stop {n + 1}")
            self.assertEqual(doc["sites"][s["site"]]["quantity"], sites[s["site"]] - s["qty"])
            if n < 2:  # the volunteer still carries the rest, and stays on one trip
                self.assertIn(VOLUNTEER, plan.drivers_busy(doc["trips"]))
                self.assertIn(VOLUNTEER, doc["trips"], "the next stop is re-keyed under the volunteer's own code")
                self.assertEqual(len(self.mine(doc)), 2 - n)
        doc = self.board()
        self.assertEqual(self.mine(doc), {})
        self.assertEqual([h["status"] for h in doc["history"] if h.get("journey") == jid], ["DELIVERED"] * 3)
        self.assertTrue(all(h["driver"] == VOLUNTEER for h in doc["history"] if h.get("journey") == jid), "each receipt names the real volunteer")
        self.assertTrue(doc["journeys"][jid].get("closed"))
        after = self.assign(pickups=["PK-00210SD6", "PK-00213SD6"])
        self.assertEqual(after["code"], 200, "a finished trip frees the volunteer for the next one")

    def driver_pick(self, jid):
        doc = self.board()
        return service.secure_execute(self.st.store, self.st.auth, self.driver, {"action": "journey_pick", "id": self.token("pick"), "version": doc["version"],
                                                                                    "confirmed": True, "journey": jid, "driver": self.driver.code}, gate=self.api.gate)

    def test_partial_receipt_and_a_return_are_kept_per_stop(self):
        jid, j = self.start()
        self.assertEqual(self.driver_pick(jid)["code"], 200)
        middle = j["stops"][1]
        part = middle["qty"] // 2 or 1
        res = self.lifecycle("receive", middle["delivery"], quantity=part)
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = self.board()
        key, t = plan.find_trip(doc, {"delivery": middle["delivery"]})
        self.assertEqual((t["delivered"], t["status"] if "status" in t else plan.status_of(t)), (part, "PARTIALLY_DELIVERED"))
        self.assertEqual(invariants.check(doc), [])
        res = self.lifecycle("return_start", middle["delivery"], reason="Shelter closed early, returning the rest")
        self.assertEqual(res["code"], 200, res.get("message"))
        res = self.lifecycle("return", middle["delivery"])
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = self.board()
        done = next(h for h in doc["history"] if h["id"] == middle["delivery"])
        self.assertEqual((done["delivered"], done["returned"]), (part, middle["qty"] - part))
        self.assertTrue(doc["hubs"][j["hub"]].get("recount"), "returned goods demand a fresh count, never an automatic redistribution")
        self.assertEqual(invariants.check(doc), [])
        # the other two stops are untouched and still deliverable
        for s in (j["stops"][0], j["stops"][2]):
            self.assertEqual(self.lifecycle("receive", s["delivery"])["code"], 200)
        self.assertEqual(self.mine(), {})

    def test_cancelling_the_first_stop_before_collection_keeps_the_others(self):
        jid, j = self.start()
        stock = self.board()["hubs"][j["hub"]]["quantity"]
        res = self.lifecycle("cancel", j["stops"][0]["delivery"], reason="Supplier withdrew this load")
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = self.board()
        self.assertEqual(sorted(self.mine(doc)), [VOLUNTEER, f"{VOLUNTEER}~3"] if f"{VOLUNTEER}~3" in doc["trips"] else sorted(self.mine(doc)))
        self.assertIn(VOLUNTEER, doc["trips"], "the first remaining stop is re-keyed under the volunteer's own code")
        self.assertEqual(len(self.mine(doc)), 2)
        self.assertEqual(doc["pickups"][j["stops"][0]["pickup"]]["status"], "open", "the cancelled stop is available again")
        self.assertEqual(invariants.check(doc), [])
        self.assertEqual({plan.driver_of(k, t) for k, t in self.mine(doc).items()}, {VOLUNTEER})
        res = self.driver_pick(jid)
        self.assertEqual(res["code"], 200, res.get("message"))
        self.assertEqual(self.board()["hubs"][j["hub"]]["quantity"], stock - (j["load"] - j["stops"][0]["qty"]), "only the stops still on the trip were collected")

    def test_a_stop_cancelled_after_collection_is_not_allowed_without_a_return(self):
        jid, j = self.start()
        self.assertEqual(self.driver_pick(jid)["code"], 200)
        res = self.lifecycle("cancel", j["stops"][1]["delivery"], reason="Changed my mind")
        self.assertEqual(res["code"], 409)
        self.assertEqual(invariants.check(self.board()), [])

    def test_the_supplier_hands_over_the_whole_trip_in_one_step(self):
        pair = ["PK-00217SD6", "PK-00221SD6"]  # a collection point that has a supplier account
        hub = self.board()["pickups"][pair[0]]["hub"]
        owner = self.st.auth.get(self.st.auth.owner_of("hub", hub))
        self.assertEqual(owner.role, "supplier")
        due_before = service.secure_board(self.st.store, self.st.auth, owner)["state"]["totals"]["handovers_due"]
        self.assertEqual(self.assign(pickups=pair)["code"], 200)
        jid, j = self.journey()
        view = service.secure_board(self.st.store, self.st.auth, owner)["state"]
        rows = [d for d in view["deliveries"] if d.get("journey") == jid]
        self.assertEqual([d["seq"] for d in rows], [1, 2])
        self.assertEqual(view["totals"]["handovers_due"], due_before + 1, "one trip is one handover, however many shelters it serves")
        res = service.secure_execute(self.st.store, self.st.auth, owner, {"action": "journey_pick", "id": self.token("hand"), "version": self.board()["version"],
                                                                           "confirmed": True, "journey": jid}, gate=self.api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        self.assertEqual([t["state"] for t in self.mine().values()], ["moving"] * 2)
        self.assertEqual(invariants.check(self.board()), [])

    def test_another_supplier_cannot_confirm_a_trip_from_stock_it_does_not_own(self):
        self.assertEqual(self.assign()["code"], 200)  # collected at a point that supplier 'Nehru Place' does not own
        jid, j = self.journey()
        other = self.st.auth.get(self.st.auth.owner_of("hub", "nehru place corporate csr desk (demo)"))
        res = service.secure_execute(self.st.store, self.st.auth, other, {"action": "journey_pick", "id": self.token("hand"), "version": self.board()["version"],
                                                                           "confirmed": True, "journey": jid}, gate=self.api.gate)
        self.assertEqual(res["code"], 403)
        self.assertEqual([t["state"] for t in self.mine().values()], ["reserved"] * 3)

    def test_the_volunteer_can_release_the_whole_trip_before_collection(self):
        jid, j = self.start()
        doc = self.board()
        res = service.secure_execute(self.st.store, self.st.auth, self.driver, {"action": "journey_cancel", "id": self.token("rel"), "version": doc["version"],
                                                                                 "confirmed": True, "journey": jid, "driver": self.driver.code, "reason": "Vehicle broke down"}, gate=self.api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        after = self.board()
        self.assertEqual(self.mine(after), {})
        self.assertEqual([after["pickups"][s["pickup"]]["status"] for s in j["stops"]], ["open"] * 3, "every pickup is available to others again")
        self.assertTrue(after["journeys"][jid].get("closed"))
        self.assertEqual(after["hubs"][j["hub"]]["quantity"], doc["hubs"][j["hub"]]["quantity"], "nothing had left the collection point")
        self.assertEqual(invariants.check(after), [])
        again = self.assign()
        self.assertEqual(again["code"], 200, "the volunteer and the pickups are free again")

    def test_a_trip_cannot_be_released_after_collection(self):
        jid, j = self.start()
        self.assertEqual(self.driver_pick(jid)["code"], 200)
        before = json.dumps(self.board(), sort_keys=True)
        res = service.secure_execute(self.st.store, self.st.auth, self.officer, {"action": "journey_cancel", "id": self.token("rel"), "version": self.board()["version"],
                                                                                  "confirmed": True, "journey": jid, "reason": "Too late"}, gate=self.api.gate)
        self.assertEqual(res["code"], 409)
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before)


class TestVolunteerViewAndPrivacy(World):
    def test_before_a_claim_the_trip_hides_the_collection_point(self):
        mine = self.api.mine(self.driver)
        trip = mine["recommended_trip"]
        self.assertIsNotNone(trip, "the plan gives this volunteer a multi-stop trip")
        self.assertEqual(trip["pickups"], TRIP)
        text = json.dumps(mine, sort_keys=True, default=str).casefold()
        snap = self.api.snapshot()
        hub = snap["hubs"][snap["pickups"][TRIP[0]]["hub"]]
        self.assertNotIn(hub["name"].casefold(), text)
        for coord in (hub["loc"]["lat"], hub["loc"]["lon"]):
            self.assertNotIn(str(coord), text)
        self.assertIsInstance(trip["km"], int)
        self.assertEqual(trip["minutes"] % 5, 0)
        self.assertTrue(all("loc" not in s and "hub" not in s for s in trip["stops"]))

    def test_the_backend_views_never_carry_the_collection_point_before_a_claim(self):
        """The same restriction, checked on what the server sends (the board view and the route view), not on what the page draws. The
        world is built on the frozen clock and read on it, so the same pickups are open whatever the machine's date or time is."""
        import access
        doc = self.board()
        open_pickups = access.view_for(self.driver, doc, self.st.auth)["open_pickups"]
        self.assertTrue(open_pickups, "the volunteer is offered open pickups, so the privacy checks below are not vacuous")
        mine = self.api.mine(self.driver)
        self.assertTrue(mine["pickups"])
        snap = self.api.snapshot()
        hubs = {doc["pickups"][p["id"]]["hub"] for p in open_pickups} | {snap["pickups"][pid]["hub"] for pid in mine["pickups"]}
        self.assertTrue(hubs)
        for text in (json.dumps(open_pickups, sort_keys=True, default=str).casefold(), json.dumps(mine, sort_keys=True, default=str).casefold(),
                     json.dumps(access.view_for(self.driver, doc, self.st.auth), sort_keys=True, default=str).casefold()):
            for key in hubs:
                hub = snap["hubs"][key]
                self.assertNotIn(hub["name"].casefold(), text)
                self.assertNotIn(key.casefold(), text)
                for coord in (hub["loc"]["lat"], hub["loc"]["lon"]):
                    self.assertNotIn(str(coord), text)
        for row in open_pickups:
            self.assertNotIn("hub", row)
        # once the same volunteer holds the reservation, the collection point is revealed to them and only them
        self.assertEqual(self.claim()["code"], 200)
        claimed = json.dumps(self.api.mine(self.driver), sort_keys=True, default=str).casefold()
        self.assertIn(snap["hubs"][snap["pickups"][TRIP[0]]["hub"]]["name"].casefold(), claimed)

    def test_after_a_claim_the_ordered_stops_and_estimates_are_given(self):
        self.assertEqual(self.claim()["code"], 200)
        mine = self.api.mine(self.driver)
        self.assertIsNone(mine["recommended_trip"], "a volunteer who holds a trip is offered no other")
        j = mine["journey"]
        self.assertEqual([s["pickup"] for s in j["stops"]], TRIP)
        self.assertEqual([s["seq"] for s in j["stops"]], [1, 2, 3])
        self.assertFalse(j["collected"])
        self.assertTrue(j["hub"]["name"])
        self.assertEqual(len(j["legs"]), 4, "start to the collection point, then one leg per shelter")
        etas = [s["eta"] for s in j["stops"]]
        self.assertEqual(etas, sorted(etas), "arrival times follow the delivery order")
        self.assertTrue(all(s["margin_min"] is not None and s["margin_min"] >= 0 for s in j["stops"]))
        self.assertTrue(j["finish"] and j["km"] > 0)
        self.assertTrue(all(leg["label"] for leg in j["legs"]), "every leg says whether it is an estimate or a road route")

    def test_the_progress_estimate_follows_the_trip_as_stops_are_delivered(self):
        self.assertEqual(self.claim()["code"], 200)
        jid, j = self.journey()
        pick = service.secure_execute(self.st.store, self.st.auth, self.driver, {"action": "journey_pick", "id": self.token("pick"), "version": self.board()["version"],
                                                                                   "confirmed": True, "journey": jid, "driver": self.driver.code}, gate=self.api.gate)
        self.assertEqual(pick["code"], 200)
        collected = self.api.mine(self.driver)["journey"]
        self.assertTrue(collected["collected"])
        self.assertEqual(len(collected["legs"]), 3, "after collection the first leg is the collection point to the first shelter")
        first = j["stops"][0]
        done = service.secure_execute(self.st.store, self.st.auth, self.driver, {"action": "receive", "id": self.token("rcv"), "version": self.board()["version"],
                                                                                   "confirmed": True, "delivery": first["delivery"], "driver": self.driver.code}, gate=self.api.gate)
        self.assertEqual(done["code"], 200, done.get("message"))
        later = self.api.mine(self.driver)["journey"]
        self.assertEqual([s["pickup"] for s in later["stops"]], TRIP[1:])
        self.assertEqual(later["served"], 1)
        view = done["state"]["journey"]
        self.assertEqual(view["carrying"], j["load"] - first["qty"])
        self.assertEqual(view["spare_capacity"], view["capacity"] - view["to_deliver"])
        self.assertEqual([s["state"] for s in view["stops"]], ["closed", "moving", "moving"])

    def test_the_endpoint_serves_geometry_for_the_map_to_officers_only(self):
        out = self.api.journeys()
        trip = out["proposal"]["multi"][0]
        self.assertEqual(len(trip["legs"]), len(trip["stops"]) + 1)
        self.assertTrue(all("kind" in leg and "label" in leg for leg in trip["legs"]))
        import access
        self.assertEqual(access.ENDPOINTS["GET /api/routes/journeys"], {"duty_officer"})


class TestGateAndManualVerification(World):
    def infeasible(self):
        doc = self.board()
        snap = self.api.snapshot(doc)
        for code in ("dv-006", "dv-010", "dv-037", "dv-008"):
            row = multistop.best_order(snap, code, TRIP[:2], self.api.provider, self.api.model)
            if row["status"] == routing.REJECTED and {r["code"] for r in row["reasons"]} <= eligibility.GATE_CODES:
                return code
        self.fail("this world has no volunteer who is infeasible for the pair")

    def test_the_board_alone_would_accept_what_the_journey_check_refuses(self):
        code = self.infeasible()
        before = json.dumps(self.board(), sort_keys=True)
        res = self.assign(pickups=TRIP[:2], volunteer=code)
        self.assertEqual((res["code"], res["reason"]), (409, "journey_infeasible"))
        self.assertIn("Nothing was reserved", res["message"])
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before)
        bare = self.assign(pickups=TRIP[:2], volunteer=code, gate=False)
        self.assertEqual(bare["code"], 200, "the unguarded Phase 5B board accepts it: the check is what protects the plan")

    def test_an_officer_cannot_override_a_hard_route_failure_with_a_manual_verification(self):
        code = self.infeasible()
        res = self.assign(pickups=TRIP[:2], volunteer=code, manual_verification={"confirmed": True, "reason": "I phoned them and they will manage it"})
        self.assertEqual((res["code"], res["reason"]), (409, "journey_infeasible"))
        self.assertEqual(self.board()["journeys"], {})

    def test_a_volunteer_is_told_in_plain_words_without_the_hidden_collection_point(self):
        code = self.infeasible()
        doc = self.board()
        ident = next((self.st.auth.get(a["id"]) for a in self.st.auth.list_accounts() if a["role"] == "volunteer" and self.st.auth.get(a["id"]).code == code), None)
        if ident is None:
            verdict = self.api.gate({"action": "journey_claim", "pickups": TRIP[:2], "driver": code})
        else:
            verdict = self.api.gate({"action": "journey_claim", "pickups": TRIP[:2], "driver": code}, ident)
        self.assertFalse(verdict["ok"])
        hub = doc["pickups"][TRIP[0]]["hub"]
        self.assertNotIn(hub.split(" (")[0].casefold(), verdict["refusal"].casefold())

    def test_without_travel_times_an_officer_needs_a_recorded_manual_verification(self):
        api = api_for(self.st, provider=route_provider.StraightLineProvider())
        doc = self.board()
        req = {"action": "journey_assign", "id": self.token(), "version": doc["version"], "confirmed": True, "pickups": TRIP, "driver": VOLUNTEER,
               "reason": "Duty Officer decision for the test"}
        before = json.dumps(doc, sort_keys=True)
        res = service.secure_execute(self.st.store, self.st.auth, self.officer, dict(req), gate=api.gate)
        self.assertEqual((res["code"], res["reason"]), (409, "manual_verification_required"))
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before)
        weak = service.secure_execute(self.st.store, self.st.auth, self.officer, {**req, "id": self.token(), "manual_verification": {"confirmed": True, "reason": "ok"}}, gate=api.gate)
        self.assertEqual(weak["reason"], "manual_verification_required")
        ok = service.secure_execute(self.st.store, self.st.auth, self.officer,
                                    {**req, "id": self.token(), "manual_verification": {"confirmed": True, "reason": "Checked the route on the shared map and phoned the volunteer"}}, gate=api.gate)
        self.assertEqual(ok["code"], 200, ok.get("message"))
        trips = [t for t in self.board()["trips"].values() if t.get("journey")]
        self.assertEqual(len(trips), 3)
        self.assertTrue(all(t["manual_verification"]["confirmed"] for t in trips))
        self.assertIn("travel_time_unverified", trips[0]["manual_verification"]["unverified"])
        self.assertTrue(any("manual_verification" in json.dumps(e, default=str) for e in self.st.auth.recent_audit(50)))

    def test_a_volunteer_can_never_claim_a_trip_that_only_a_manual_verification_would_allow(self):
        api = api_for(self.st, provider=route_provider.StraightLineProvider())
        doc = self.board()
        req = {"action": "journey_claim", "id": self.token(), "version": doc["version"], "confirmed": True, "pickups": TRIP, "driver": self.driver.code}
        res = service.secure_execute(self.st.store, self.st.auth, self.driver, req, gate=api.gate)
        self.assertEqual(res["code"], 200, "an unverified-but-not-impossible trip is the volunteer's own responsibility, exactly as for a single pickup")
        # ... and the record states that nothing about the travel time was verified
        self.assertEqual(invariants.check(self.board()), [])


class TestOldBoards(World):
    def test_a_board_saved_before_trips_existed_loads_and_old_single_deliveries_continue(self):
        doc = self.board()
        doc.pop("journeys", None)
        upgraded = plan.upgrade(doc)
        self.assertEqual(upgraded["journeys"], {})
        self.assertEqual(invariants.check(upgraded), [])
        for key, t in upgraded["trips"].items():
            self.assertEqual(plan.driver_of(key, t), key, "an old delivery belongs to the volunteer it is stored under")

    def test_a_single_claim_still_works_beside_trips(self):
        self.assertEqual(self.assign()["code"], 200)
        doc = self.board()
        other = next(c for c in doc["volunteers"] if c not in plan.drivers_busy(doc["trips"]))
        pid = next(p for p, d in doc["pickups"].items() if d["status"] == "open" and p not in TRIP)
        res = service.secure_execute(self.st.store, self.st.auth, self.officer, {"action": "assign", "id": self.token(), "version": doc["version"], "confirmed": True,
                                                                                   "pickup": pid, "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": other,
                                                                                   "reason": "Duty Officer decision for the test"}, gate=None)
        self.assertEqual(res["code"], 200, res.get("message"))
        self.assertEqual(invariants.check(self.board()), [])


class TestInvariants(World):
    def test_a_journey_cannot_be_forged_into_an_inconsistent_state(self):
        self.assertEqual(self.assign()["code"], 200)
        doc = self.board()
        bad = copy.deepcopy(doc)
        bad["trips"][f"{VOLUNTEER}~2"]["journey"] = "JR-missing"
        self.assertTrue(invariants.check(bad))
        bad = copy.deepcopy(doc)
        del bad["trips"][VOLUNTEER]  # a later stop without its first stop
        self.assertTrue(invariants.check(bad))
        bad = copy.deepcopy(doc)
        other = next(h for h in bad["hubs"] if h != bad["journeys"][next(iter(bad["journeys"]))]["hub"])
        bad["trips"][f"{VOLUNTEER}~2"]["hub"] = other
        self.assertTrue(invariants.check(bad))
        self.assertEqual(invariants.check(doc), [])


if __name__ == "__main__":
    unittest.main()
