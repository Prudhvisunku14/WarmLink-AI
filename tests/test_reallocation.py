"""Phase 5B.1 tests: dynamic reallocation.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_reallocation

The recalculated plan is a RECOMMENDATION: it never changes a reservation or custody. These tests check that, the event detection (every kind
of change the specification lists), the debounce, the officer's decision and its audit record, and the one command that can move a reserved
load (`reallocate`), which must pass the same checks as an assignment and refuse anything collected. Simulated demonstration data, frozen clock.
"""

import copy
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import geo_optimise as go  # noqa: E402
import invariants  # noqa: E402
import plan  # noqa: E402
import reallocation  # noqa: E402
import service  # noqa: E402
from tests.test_multistop import FROZEN, World, api_for, clone, setUpModule, tearDownModule  # noqa: E402,F401


def base_summary(**over):
    s = {"revision": 1, "at": "2026-12-18T11:00:00+05:30", "assign": {}, "blankets": 0, "covered": 0, "exact": True,
         "pickups": {}, "volunteers": {}, "hub_free": {}, "site_free": {}, "hub_unavailable": [], "blocked": [], "partials": []}
    s.update(over)
    return s


SNAP = {"hubs": {"h1": {"name": "Hub One"}}, "sites": {"s1": {"name": "Shelter One"}}}


class TestEventDetection(unittest.TestCase):
    """Every change in the records that can alter a plan appears as an event, and nothing else does."""

    def kinds(self, base, cur):
        return sorted(e["kind"] for e in reallocation.events_between(base, cur, SNAP))

    def vol(self, **k):
        return {"capacity": 40, "from": "2026-12-18T08:00:00+05:30", "until": "2026-12-18T20:00:00+05:30", "busy": False, **k}

    def pk(self, **k):
        return {"qty": 20, "hub": "h1", "site": "s1", "by": "2026-12-18T15:00:00+05:30", "deliver": "2026-12-18T18:00:00+05:30", "urgent": False, **k}

    def test_nothing_changed_means_no_events(self):
        a = base_summary(volunteers={"v1": self.vol()}, pickups={"p1": self.pk()}, hub_free={"h1": 50}, site_free={"s1": 30})
        self.assertEqual(self.kinds(a, copy.deepcopy(a)), [])

    def test_volunteer_events(self):
        a = base_summary(volunteers={"v1": self.vol(), "v2": self.vol()})
        self.assertEqual(self.kinds(a, base_summary(volunteers={"v1": self.vol()})), ["volunteer_withdrew"])
        self.assertEqual(self.kinds(a, base_summary(volunteers={"v1": self.vol(), "v2": self.vol(), "v3": self.vol()})), ["new_volunteer"])
        self.assertEqual(self.kinds(a, base_summary(volunteers={"v1": self.vol(capacity=10), "v2": self.vol()})), ["availability_changed"])
        self.assertEqual(self.kinds(a, base_summary(volunteers={"v1": self.vol(until="2026-12-18T12:00:00+05:30"), "v2": self.vol()})), ["availability_changed"])

    def test_stock_requirement_and_supplier_events(self):
        a = base_summary(hub_free={"h1": 50}, site_free={"s1": 30})
        self.assertEqual(self.kinds(a, base_summary(hub_free={"h1": 20}, site_free={"s1": 30})), ["stock_change"])
        self.assertEqual(self.kinds(a, base_summary(hub_free={"h1": 50}, site_free={"s1": 10})), ["requirement_change"])
        self.assertEqual(self.kinds(a, base_summary(hub_free={"h1": 50}, site_free={"s1": 30}, hub_unavailable=["h1"])), ["supplier_unavailable"])
        self.assertEqual(self.kinds(base_summary(hub_free={"h1": 50}, hub_unavailable=["h1"]), base_summary(hub_free={"h1": 50})), ["supplier_restored"])

    def test_pickup_events(self):
        a = base_summary(pickups={"p1": self.pk()})
        self.assertEqual(self.kinds(a, base_summary(pickups={"p1": self.pk(), "p2": self.pk()})), ["new_pickup"])
        self.assertEqual(self.kinds(a, base_summary(pickups={"p1": self.pk(), "p2": self.pk(urgent=True)})), ["new_urgent_requirement"])
        self.assertEqual(self.kinds(a, base_summary()), ["pickup_closed"])
        self.assertEqual(self.kinds(a, base_summary(pickups={"p1": self.pk(deliver="2026-12-18T16:00:00+05:30")})), ["deadline_change"])

    def test_route_and_partial_receipt_events(self):
        a = base_summary()
        self.assertEqual(self.kinds(a, base_summary(blocked=[["p1", "v1"]])), ["route_unavailable"])
        self.assertEqual(self.kinds(base_summary(blocked=[["p1", "v1"]]), a), ["route_restored"])
        self.assertEqual(self.kinds(a, base_summary(partials=["DL-1"])), ["partial_fulfilment"])


class TestRevisedPlan(World):
    """Against the real planner, on the frozen demonstration world."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(reallocation, "DEBOUNCE_S", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def planned(self):
        snap = self.api.snapshot(self.board())
        return sorted(self.api._analyse(snap)[1]["plan"]["assign"].items())

    def withdraw(self, code):
        doc = self.board()
        res = service.execute(self.st.store, {"action": "unavailable", "id": self.token("wd"), "version": doc["version"], "confirmed": True, "driver": code,
                                              "by": self.officer.code})
        self.assertEqual(res["code"], 200, res.get("message"))

    def test_the_first_view_is_the_reference_and_proposes_nothing(self):
        out = self.api.reallocation()
        self.assertFalse(out["has_changes"])
        self.assertEqual(out["proposal"]["changes"], [])
        self.assertIn("Nothing has changed", out["proposal"]["explanation"])
        self.assertEqual(out["analysis"]["state"], "completed")

    def test_a_withdrawal_is_detected_and_changes_nothing_on_the_board(self):
        self.api.reallocation()
        pid, code = self.planned()[0]
        self.withdraw(code)
        version = self.board()["version"]
        before = json.dumps(self.board(), sort_keys=True)
        out = self.api.reallocation()
        self.assertTrue(out["has_changes"])
        self.assertEqual([e["kind"] for e in out["proposal"]["events"]], ["volunteer_withdrew"])
        changed = {c["pickup"]: c for c in out["proposal"]["changes"]}
        self.assertIn(pid, changed)
        c = changed[pid]
        self.assertEqual(c["previous"]["volunteer"], code)
        self.assertNotEqual((c["updated"] or {}).get("volunteer"), code)
        self.assertIn("no longer available", c["reason"])
        t = out["proposal"]["totals"]
        self.assertEqual(t["net_blankets"], t["recovered_blankets"] - t["lost_blankets"])
        self.assertTrue(out["proposal"]["explanation"])
        self.assertEqual(self.board()["version"], version)
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before, "recommending a revised plan wrote nothing to the board")

    def test_replaced_changes_carry_the_previous_and_updated_volunteer_cost_and_alternatives(self):
        self.api.reallocation()
        self.withdraw(self.planned()[0][1])
        out = self.api.reallocation()
        replaced = [c for c in out["proposal"]["changes"] if c["kind"] == "replaced"]
        self.assertTrue(replaced)
        for c in replaced:
            self.assertEqual(set(c["previous"]) >= {"volunteer", "km", "minutes"}, True)
            self.assertEqual(c["extra_km"], round(c["updated"]["km"] - c["previous"]["km"], 2))
            self.assertEqual(c["extra_minutes"], int(c["updated"]["minutes"] - c["previous"]["minutes"]))
            self.assertLessEqual(len(c["alternatives"]), reallocation.MAX_ALTERNATIVES)
            self.assertTrue(c["site"])
        self.assertEqual(sorted(out["proposal"]["affected_shelters"]), sorted({c["site"] for c in out["proposal"]["changes"]}))

    def test_the_recommendation_equals_a_fresh_exact_plan_for_the_new_records(self):
        self.api.reallocation()
        self.withdraw(self.planned()[0][1])
        out = self.api.reallocation()
        snap = self.api.snapshot(self.board())
        fresh = go.analyse(snap, self.api.provider, self.api.model)["plan"]
        self.assertEqual(out["current"]["blankets"], fresh["value"], "the proposal is built on the true optimum of the new records")
        self.assertEqual(out["current"]["covered"], len(fresh["assign"]))

    def test_new_volunteer_and_stock_change_are_events(self):
        self.api.reallocation()
        doc = self.board()
        hub = next(iter(doc["hubs"]))
        res = service.execute(self.st.store, {"action": "count", "id": self.token("cnt"), "version": doc["version"], "confirmed": True, "name": hub, "quantity": doc["hubs"][hub]["quantity"] + 40,
                                              "by": self.officer.code, "item": "blankets", "city": plan.DEFAULT_CITY, "until": doc["hubs"][hub]["until"]})
        self.assertEqual(res["code"], 200, res.get("message"))
        out = self.api.reallocation()
        self.assertIn("stock_change", [e["kind"] for e in out["proposal"]["events"]])

    def test_a_burst_of_changes_is_answered_once(self):
        calls = []
        real = go.analyse

        def counted(*a, **k):
            calls.append(1)
            return real(*a, **k)
        self.api.reallocation()  # the first request is not held back
        with mock.patch.object(reallocation, "DEBOUNCE_S", 30), mock.patch.object(go, "analyse", counted):
            self.withdraw(self.planned()[0][1])
            n = len(calls)
            replies = [self.api.reallocation() for _ in range(5)]
            self.assertTrue(all(r.get("pending") and r.get("debounced") for r in replies), "still settling: no recalculation is started")
            self.assertEqual(len(calls), n, "no analysis ran while the records were still changing")
            self.assertEqual(replies[0]["analysis"]["state"], "pending")
        out = self.api.reallocation()  # the quiet period is over
        self.assertFalse(out.get("pending"))
        self.assertTrue(out["has_changes"])


class TestDecisions(World):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(reallocation, "DEBOUNCE_S", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api.reallocation()
        snap = self.api.snapshot(self.board())
        self.code = sorted(self.api._analyse(snap)[1]["plan"]["assign"].items())[0][1]
        doc = self.board()
        service.execute(self.st.store, {"action": "unavailable", "id": self.token("wd"), "version": doc["version"], "confirmed": True, "driver": self.code, "by": self.officer.code})

    def test_approving_makes_the_revised_plan_the_new_reference_and_is_audited(self):
        out = self.api.reallocation()
        self.assertTrue(out["has_changes"])
        before = json.dumps(self.board(), sort_keys=True)
        done = self.api.reallocation_decision(self.officer, {"decision": "approve", "digest": out["digest"]})
        self.assertFalse(done["has_changes"])
        self.assertEqual(done["decisions"][0]["decision"], "approve")
        self.assertEqual(done["decisions"][0]["officer"], self.officer.code)
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before, "approving moves the reference only; no reservation changes")
        self.assertTrue(any(e["action"] == "reallocation_approved" and e["actor"] == self.officer.id for e in self.st.auth.recent_audit(20)))

    def test_rejecting_hides_that_proposal_until_the_records_change(self):
        out = self.api.reallocation()
        done = self.api.reallocation_decision(self.officer, {"decision": "reject", "digest": out["digest"]})
        self.assertTrue(done["dismissed"])
        self.assertTrue(done["has_changes"], "the differences are still real; only the prompt is set aside")
        self.assertTrue(any(e["action"] == "reallocation_rejected" for e in self.st.auth.recent_audit(20)))
        doc = self.board()
        other = next(c for c in doc["volunteers"] if c != self.code and c not in plan.drivers_busy(doc["trips"]))
        service.execute(self.st.store, {"action": "unavailable", "id": self.token("wd2"), "version": doc["version"], "confirmed": True, "driver": other, "by": self.officer.code})
        again = self.api.reallocation()
        self.assertFalse(again["dismissed"], "new changes bring the proposal back")

    def test_a_decision_on_an_old_proposal_is_refused(self):
        out = self.api.reallocation()
        doc = self.board()
        other = next(c for c in doc["volunteers"] if c != self.code and c not in plan.drivers_busy(doc["trips"]))
        service.execute(self.st.store, {"action": "unavailable", "id": self.token("wd3"), "version": doc["version"], "confirmed": True, "driver": other, "by": self.officer.code})
        from auth import AuthError
        with self.assertRaises(AuthError) as ctx:
            self.api.reallocation_decision(self.officer, {"decision": "approve", "digest": out["digest"]})
        self.assertEqual(ctx.exception.reason if hasattr(ctx.exception, "reason") else ctx.exception.args[-1], "stale_proposal")
        with self.assertRaises(AuthError):
            self.api.reallocation_decision(self.officer, {"decision": "maybe", "digest": out["digest"]})


class TestConfirmedReservations(World):
    """A confirmed reservation stays locked to its volunteer until an officer approves moving it."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(reallocation, "DEBOUNCE_S", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        snap = self.api.snapshot(self.board())
        pid, code = sorted(self.api._analyse(snap)[1]["plan"]["assign"].items())[0]
        self.pid, self.holder = pid, code
        doc = self.board()
        res = service.secure_execute(self.st.store, self.st.auth, self.officer, {"action": "assign", "id": self.token("as"), "version": doc["version"], "confirmed": True,
                                                                                   "pickup": pid, "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": code,
                                                                                   "reason": "Duty Officer decision for the test"}, gate=self.api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        self.delivery = self.board()["trips"][code]["id"]

    def withdraw_holder(self):
        doc = self.board()
        res = service.execute(self.st.store, {"action": "unavailable", "id": self.token("wd"), "version": doc["version"], "confirmed": True, "driver": self.holder, "by": self.officer.code})
        self.assertEqual(res["code"], 200, res.get("message"))

    def reallocate(self, to, identity=None, delivery=None, **extra):
        doc = self.board()
        return service.secure_execute(self.st.store, self.st.auth, identity or self.officer,
                                      {"action": "reallocate", "id": self.token("re"), "version": doc["version"], "confirmed": True, "delivery": delivery or self.delivery,
                                       "driver": to, "reason": "Volunteer withdrew before collection", **extra}, gate=self.api.gate)

    def alert(self):
        return next(a for a in self.api.reallocation()["alerts"] if a["delivery"] == self.delivery)

    def test_a_withdrawn_volunteer_raises_an_alert_and_the_reservation_stays_locked(self):
        self.assertEqual(self.api.reallocation()["alerts"], [])
        self.withdraw_holder()
        before = json.dumps(self.board()["trips"], sort_keys=True)
        a = self.alert()
        self.assertTrue(a["locked"])
        self.assertEqual(a["volunteer"], self.holder)
        self.assertEqual([r["kind"] for r in a["reasons"]], ["volunteer_withdrew"])
        self.assertTrue(a["candidates"], "the volunteers who could take over are listed")
        self.assertNotIn(self.holder, [c["volunteer"] for c in a["candidates"]])
        self.assertEqual(json.dumps(self.board()["trips"], sort_keys=True), before, "the confirmed reservation was not touched")
        self.assertEqual(self.board()["trips"][self.holder]["state"], "reserved")

    def test_an_approved_reallocation_moves_the_load_in_one_write_and_is_recorded(self):
        self.withdraw_holder()
        new = self.alert()["candidates"][0]["volunteer"]
        stock = {h: d["quantity"] for h, d in self.board()["hubs"].items()}
        res = self.reallocate(new)
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = self.board()
        self.assertNotIn(self.holder, doc["trips"])
        t = doc["trips"][new]
        self.assertEqual((t["pickup"], t["state"]), (self.pid, "reserved"))
        self.assertEqual((doc["pickups"][self.pid]["status"], doc["pickups"][self.pid]["assigned"]), ("reserved", new))
        old = next(h for h in doc["history"] if h["id"] == self.delivery)
        self.assertEqual(old["status"], "CANCELLED")
        self.assertIn("Reallocated", json.dumps(old, default=str))
        self.assertEqual({h: d["quantity"] for h, d in doc["hubs"].items()}, stock, "nothing left the collection point")
        self.assertEqual(invariants.check(doc), [])
        self.assertEqual(self.alert_ids(), [], "the alert is resolved")

    def test_an_unrelated_board_change_does_not_reject_a_reallocation_that_carries_its_delivery_revision(self):
        """Like an assignment, a reallocation is checked against the record's own revision, so an unrelated change elsewhere on the
        board while the officer filled in the form does not throw the form away; every rule is re-checked on the latest board."""
        self.withdraw_holder()
        new = self.alert()["candidates"][0]["volunteer"]
        doc = self.board()
        stale_version, rev = doc["version"], doc["trips"][self.holder].get("rev", 0)
        other = next(c for c in doc["volunteers"] if c not in (self.holder, new) and c not in doc["trips"])
        res = service.execute(self.st.store, {"action": "unavailable", "id": self.token("wd9"), "version": stale_version, "confirmed": True, "driver": other, "by": self.officer.code})
        self.assertEqual(res["code"], 200, res.get("message"))
        self.assertGreater(self.board()["version"], stale_version)
        res = service.secure_execute(self.st.store, self.st.auth, self.officer,
                                     {"action": "reallocate", "id": self.token("re9"), "version": stale_version, "confirmed": True, "delivery": self.delivery, "driver": new,
                                      "delivery_rev": rev, "reason": "Volunteer withdrew before collection"}, gate=self.api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        self.assertEqual(self.board()["trips"][new]["pickup"], self.pid)

    def test_a_reallocation_built_on_an_older_version_of_the_delivery_is_refused(self):
        self.withdraw_holder()
        new = self.alert()["candidates"][0]["volunteer"]
        doc = self.board()
        res = service.secure_execute(self.st.store, self.st.auth, self.officer,
                                     {"action": "reallocate", "id": self.token("re8"), "version": doc["version"], "confirmed": True, "delivery": self.delivery, "driver": new,
                                      "delivery_rev": doc["trips"][self.holder].get("rev", 0) + 5, "reason": "Volunteer withdrew before collection"}, gate=self.api.gate)
        self.assertNotEqual(res["code"], 200)
        self.assertEqual(res.get("reason"), "delivery_changed")
        self.assertEqual(self.board()["trips"][self.holder]["state"], "reserved", "nothing was released")

    def alert_ids(self):
        return [a["delivery"] for a in self.api.reallocation()["alerts"] if a["delivery"] == self.delivery]

    def test_the_new_volunteer_must_pass_the_same_checks_as_an_assignment(self):
        self.withdraw_holder()
        snap = self.api.snapshot(self.board())
        a = self.alert()
        ok = {c["volunteer"] for c in a["candidates"]}
        bad = next(c for c, v in sorted(snap["volunteers"].items()) if c not in ok and c != self.holder and not v["busy"])
        before = json.dumps(self.board(), sort_keys=True)
        res = self.reallocate(bad)
        self.assertEqual(res["code"], 409, res.get("message"))
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before, "a refused reallocation leaves the original reservation exactly as it was")

    def test_collected_goods_are_never_reallocated(self):
        doc = self.board()
        t = doc["trips"][self.holder]
        res = service.secure_execute(self.st.store, self.st.auth, self.officer, {"action": "pick", "id": self.token("pk"), "version": doc["version"], "confirmed": True,
                                                                                   "delivery": t["id"], "driver": self.holder, "delivery_rev": t.get("rev", 0)}, gate=self.api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        before = json.dumps(self.board(), sort_keys=True)
        other = next(c for c, v in self.board()["volunteers"].items() if c != self.holder and c not in plan.drivers_busy(self.board()["trips"]))
        res = self.reallocate(other)
        self.assertEqual((res["code"], res["reason"]), (409, "invalid_transition"))
        self.assertEqual(json.dumps(self.board(), sort_keys=True), before, "custody did not move")
        self.assertEqual([a for a in self.api.reallocation()["alerts"] if a["delivery"] == self.delivery], [])

    def test_the_same_volunteer_and_a_non_officer_are_refused(self):
        self.assertEqual(self.reallocate(self.holder)["code"], 409)
        other = next(c for c, v in self.board()["volunteers"].items() if c != self.holder and c not in plan.drivers_busy(self.board()["trips"]))
        # any registered volunteer account will do; none is named, and a missing one fails the test instead of silently falling back to the officer
        accounts = self.st.auth.list_accounts(role="volunteer", status="active")
        self.assertTrue(accounts, "the demonstration has no active volunteer account to act as")
        vol = self.st.auth.get(accounts[0]["id"])
        self.assertEqual(vol.role, "volunteer")
        self.assertEqual(self.reallocate(other, identity=vol)["code"], 403)

    def test_two_officers_cannot_move_the_same_load_twice(self):
        self.withdraw_holder()
        cands = [c["volunteer"] for c in self.alert()["candidates"]][:2]
        self.assertEqual(len(cands), 2)
        results, barrier = [], threading.Barrier(2)

        def go_(to, i):
            plan.set_clock(lambda: FROZEN)
            barrier.wait(10)
            results.append(self.reallocate(to, **{}))
        # both start from the same board revision
        threads = [threading.Thread(target=go_, args=(c, i)) for i, c in enumerate(cands)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        self.assertEqual(sorted(r["code"] for r in results), [200, 409], [r.get("message") for r in results])
        doc = self.board()
        self.assertEqual(sum(1 for t in doc["trips"].values() if t.get("pickup") == self.pid), 1, "the pickup is reserved exactly once")
        self.assertEqual(invariants.check(doc), [])

    def test_one_stop_of_a_multi_stop_trip_cannot_be_moved_alone(self):
        st = clone()
        api = api_for(st)
        officer = st.auth.get(next(a["id"] for a in st.auth.list_accounts() if a["role"] == "duty_officer"))
        trip = ["PK-00216SD6", "PK-00219SD6", "PK-00212SD6"]
        doc = st.store.get()
        res = service.secure_execute(st.store, st.auth, officer, {"action": "journey_assign", "id": "jr-realloc-0001", "version": doc["version"], "confirmed": True, "pickups": trip,
                                                                    "driver": "dv-031", "reason": "Duty Officer decision for the test"}, gate=api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        doc = st.store.get()
        stop = doc["trips"]["dv-031~2"]
        other = next(c for c in doc["volunteers"] if c != "dv-031" and c not in plan.drivers_busy(doc["trips"]))
        res = service.secure_execute(st.store, st.auth, officer, {"action": "reallocate", "id": "jr-realloc-0002", "version": doc["version"], "confirmed": True,
                                                                    "delivery": stop["id"], "driver": other, "reason": "Trying to move one stop"}, gate=api.gate)
        self.assertEqual((res["code"], res["reason"]), (409, "invalid_transition"))


if __name__ == "__main__":
    unittest.main()
