"""Phase 5B.1 tests: faster exact analysis, background analyses, one eligibility check, and the other additions of this phase.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_phase5b1
Every optimiser claim is checked against an independent exhaustive search that shares no code with app/.
"""

import copy
import itertools
import json
import random
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import analysis  # noqa: E402
import eligibility  # noqa: E402
import geo_optimise as go  # noqa: E402
import invariants  # noqa: E402
import routing  # noqa: E402
import sensitivity  # noqa: E402
import service  # noqa: E402
from tests.test_phase5b import api_for, clone, exhaustive, random_problem  # noqa: E402

try:
    from legacy_5b import geo_optimise_5b as old  # noqa: E402  (the frozen Phase 5B solver, kept for before/after comparison)
except ImportError:  # pragma: no cover
    old = None


def roomy_problem(rng, pickups=(2, 7), volunteers=(2, 7)):
    """Posted within stock and demand, as on the real board: the case the exact shortcut applies to."""
    hubs = [f"h{i}" for i in range(rng.randint(1, 3))]
    sites = [f"s{i}" for i in range(rng.randint(1, 3))]
    pk = {f"P{i}": {"hub": rng.choice(hubs), "site": rng.choice(sites), "qty": rng.randint(1, 30), "urgent": rng.random() < .4}
          for i in range(rng.randint(*pickups))}
    codes = [f"v{i}" for i in range(rng.randint(*volunteers))]
    pairs, costs = {}, {}
    for p in pk:
        pairs[p] = [c for c in codes if rng.random() < .5]
        for c in pairs[p]:
            costs[p, c] = (rng.randint(15, 120), rng.randint(500, 25000))
    stock = {h: sum(d["qty"] for d in pk.values() if d["hub"] == h) + rng.randint(0, 5) for h in hubs}
    need = {s: sum(d["qty"] for d in pk.values() if d["site"] == s) + rng.randint(0, 5) for s in sites}
    return go.Problem({"pickups": pk, "pairs": pairs, "costs": costs, "stock": stock, "need": need})


def forced_exhaustive(G, w, pid, c):
    """Value with volunteer w withdrawn and `pid` forced onto c: the forced load plus the best of everything else."""
    d = G["pickups"][pid]
    G2 = {**G, "pickups": {p: v for p, v in G["pickups"].items() if p != pid},
          "pairs": {p: [x for x in v if x not in (w, c)] for p, v in G["pairs"].items() if p != pid},
          "stock": {**G["stock"], d["hub"]: G["stock"][d["hub"]] - d["qty"]}, "need": {**G["need"], d["site"]: G["need"][d["site"]] - d["qty"]}}
    return d["qty"] + exhaustive(G2)[0]


class TestExactSensitivity(unittest.TestCase):
    """Withdrawals and forced backups answered by one alternating-path search must equal the exhaustive answer."""

    def test_withdrawal_loss_equals_exhaustive(self):
        rng = random.Random(51)
        for i in range(400):
            G = roomy_problem(rng)
            base = go.solve(G, time_limit=10)
            S = go.sensitivity_for(G, base)
            self.assertIsNotNone(S, i)
            for w in sorted(set(base["assign"].values())):
                r = S.remove_volunteer(w)
                self.assertEqual(base["value"] - r["loss"], exhaustive(G, without={w})[0], (i, w))

    def test_forced_backup_loss_equals_exhaustive(self):
        rng = random.Random(52)
        checked = 0
        for i in range(300):
            G = roomy_problem(rng, pickups=(2, 6), volunteers=(2, 6))
            base = go.solve(G, time_limit=10)
            S = go.sensitivity_for(G, base)
            for pid, w in base["assign"].items():
                for c in G["pairs"][pid]:
                    if c != w:
                        self.assertEqual(base["value"] - S.force_backup(pid, w, c)["loss"], forced_exhaustive(G, w, pid, c), (i, pid, w, c))
                        checked += 1
        self.assertGreater(checked, 300)

    def test_replacement_plan_is_a_valid_matching_with_the_claimed_value(self):
        rng = random.Random(53)
        for _ in range(200):
            G = roomy_problem(rng)
            base = go.solve(G, time_limit=10)
            S = go.sensitivity_for(G, base)
            for w in sorted(set(base["assign"].values())):
                r = S.remove_volunteer(w)
                a = r["assign"]
                self.assertNotIn(w, a.values())
                self.assertEqual(len(set(a.values())), len(a))
                self.assertTrue(all(c in G["pairs"][p] for p, c in a.items()))
                self.assertEqual(sum(G["pickups"][p]["qty"] for p in a), base["value"] - r["loss"])

    def test_not_applied_when_stock_or_demand_could_bind(self):
        G = go.Problem({"pickups": {"P1": {"hub": "h", "site": "s", "qty": 30, "urgent": False}, "P2": {"hub": "h", "site": "s", "qty": 20, "urgent": True}},
                        "pairs": {"P1": ["a"], "P2": ["b"]}, "costs": {("P1", "a"): (30, 3000), ("P2", "b"): (20, 2000)}, "stock": {"h": 35}, "need": {"s": 500}})
        base = go.solve(G)
        ok, why = sensitivity.applicable(G, base)
        self.assertFalse(ok)
        self.assertIn("stock", why)
        self.assertIsNone(go.sensitivity_for(G, base))

    def test_not_applied_when_the_base_plan_is_not_proven(self):
        rng = random.Random(54)
        G = roomy_problem(rng)
        base = dict(go.solve(G), exact=False)
        self.assertFalse(sensitivity.applicable(G, base)[0])


class TestWarmStart(unittest.TestCase):
    def test_withdrawal_from_the_stored_state_equals_a_fresh_solve(self):
        rng = random.Random(61)
        n = 0
        for _ in range(500):
            G = go.Problem(random_problem(rng))
            go.solve(G, time_limit=10)
            for c in sorted({c for x in G["pairs"].values() for c in x}):
                warm = go.solve(G, remove={c})
                fresh = go.solve(copy.deepcopy(dict(G)), remove={c})  # a plain dict has no stored state: a cold solve
                self.assertEqual((warm["value"], warm["urgent"], warm["minutes"], warm["metres"]),
                                 (fresh["value"], fresh["urgent"], fresh["minutes"], fresh["metres"]), c)
                self.assertEqual(warm["value"], exhaustive(G, without={c})[0])
                n += 1
        self.assertGreater(n, 500)

    @unittest.skipIf(old is None, "frozen Phase 5B solver not present")
    def test_matches_the_frozen_phase_5b_solver_on_every_objective(self):
        rng = random.Random(62)
        for i in range(300):
            G = random_problem(rng)
            new, was = go.solve(G, time_limit=10), old.solve(G, time_limit=10)
            self.assertEqual(score(new), score(was), i)

    def test_two_withdrawals_at_once(self):
        rng = random.Random(63)
        for _ in range(200):
            G = roomy_problem(rng, volunteers=(3, 7))
            go.solve(G, time_limit=10)
            codes = sorted({c for x in G["pairs"].values() for c in x})
            if len(codes) < 2:
                continue
            a, b = codes[0], codes[-1]
            self.assertEqual(go.solve(G, remove={a, b})["value"], exhaustive(G, without={a, b})[0])

    def test_the_stored_state_is_not_changed_by_a_what_if(self):
        rng = random.Random(64)
        G = roomy_problem(rng, pickups=(5, 7), volunteers=(5, 7))
        base = go.solve(G)
        for c in sorted(set(base["assign"].values())):
            go.solve(G, remove={c})
        self.assertEqual(go.solve(G)["assign"], base["assign"])


def score(res):
    return (res["value"], res["urgent"], -res["minutes"], -res["metres"])


class TestComponents(unittest.TestCase):
    def test_independent_groups_are_solved_separately_and_agree_with_exhaustive(self):
        rng = random.Random(71)
        for i in range(300):
            G = random_problem(rng)
            res = go.solve(G, time_limit=10)
            self.assertEqual(score(res), exhaustive(G), i)

    def test_pickups_sharing_a_binding_stock_limit_stay_together(self):
        G = go.Problem({"pickups": {"P1": {"hub": "h", "site": "s1", "qty": 30, "urgent": False}, "P2": {"hub": "h", "site": "s2", "qty": 20, "urgent": False}},
                        "pairs": {"P1": ["a"], "P2": ["b"]}, "costs": {("P1", "a"): (30, 3000), ("P2", "b"): (20, 2000)}, "stock": {"h": 35}, "need": {"s1": 99, "s2": 99}})
        pids, codes, W = go._weights(G)
        self.assertEqual(go._components(G, pids, W, G["stock"], G["need"]), [["P1", "P2"]])
        roomy = {**G, "stock": {"h": 60}}
        self.assertEqual(go._components(roomy, pids, W, roomy["stock"], roomy["need"]), [["P1"], ["P2"]])


class TestBackgroundAnalyses(unittest.TestCase):
    def test_states_and_labels(self):
        jobs = analysis.Analyses()
        rec = jobs.request("k", "a" * 16, (1, "t1"), lambda b: ({"x": 1}, analysis.COMPLETED, ""), wait=5)
        self.assertEqual((rec["state"], rec["label"], rec["payload"]), ("completed", "Completed", {"x": 1}))
        rec = jobs.request("k2", "b" * 16, (1, "t1"), lambda b: ({"x": 1}, analysis.PARTIAL, "2 of 5 not reached"), wait=5)
        self.assertEqual((rec["state"], rec["label"]), ("partial", "Partially completed"))
        rec = jobs.request("k3", "c" * 16, (1, "t1"), lambda b: (None, analysis.TIMED_OUT, "budget"), wait=5)
        self.assertEqual((rec["state"], rec["label"]), ("timed_out", "Timed out"))

    def test_a_failure_is_reported_not_hidden(self):
        jobs = analysis.Analyses()

        def boom(_b):
            raise ValueError("bad input")
        rec = jobs.request("k", "d" * 16, (1, "t"), boom, wait=5)
        self.assertEqual(rec["state"], "failed")
        self.assertIn("ValueError", rec["message"])

    def test_pending_then_calculating_then_completed(self):
        jobs = analysis.Analyses(workers=1)
        gate = threading.Event()

        def slow(_b):
            gate.wait(10)
            return {"done": True}, analysis.COMPLETED, ""
        first = jobs.request("k", "e" * 16, (1, "t"), slow, wait=0)
        second = jobs.request("k", "f" * 16, (1, "t"), lambda b: ({"n": 2}, analysis.COMPLETED, ""), wait=0)
        time.sleep(0.2)
        self.assertEqual(jobs.record(jobs._jobs[("k", "e" * 16)])["state"], "calculating")
        self.assertEqual(jobs.record(jobs._jobs[("k", "f" * 16)])["state"], "pending")
        gate.set()
        self.assertEqual(jobs.request("k", "f" * 16, (1, "t"), None, wait=5)["state"], "completed")
        self.assertIn(first["state"], ("calculating", "pending"))
        self.assertIn(second["state"], ("pending", "calculating"))

    def test_an_old_snapshot_never_overwrites_a_newer_one_and_is_marked_stale(self):
        jobs = analysis.Analyses(workers=2)
        gate = threading.Event()
        old_rec = jobs.request("k", "1" * 16, (1, "t1"), lambda b: (gate.wait(10) and ({"v": "old"}, analysis.COMPLETED, "")) or ({"v": "old"}, analysis.COMPLETED, ""), wait=0)
        new_rec = jobs.request("k", "2" * 16, (2, "t2"), lambda b: ({"v": "new"}, analysis.COMPLETED, ""), wait=5)
        self.assertEqual(new_rec["payload"], {"v": "new"})
        gate.set()
        time.sleep(0.2)
        again_old = jobs.request("k", "1" * 16, (1, "t1"), None, wait=5)
        self.assertEqual(again_old["state"], "stale")
        self.assertTrue(again_old["stale"])
        self.assertFalse(again_old["current"])
        self.assertEqual(jobs.current("k"), ((2, "t2"), "2" * 16))
        self.assertEqual(jobs.request("k", "2" * 16, (2, "t2"), None, wait=5)["payload"], {"v": "new"})
        self.assertEqual(old_rec["state"] in ("calculating", "pending", "completed"), True)


class AssignmentGate(unittest.TestCase):
    """The officer's assignment goes through the same journey check as a volunteer's claim."""

    @classmethod
    def setUpClass(cls):
        cls.st, _ = clone()
        cls.api = api_for(cls.st)

    def officer(self):
        row = next(a for a in self.st.auth.list_accounts() if a["role"] == "duty_officer")
        return self.st.auth.get(row["id"])

    def infeasible_pair(self):
        """A (pickup, volunteer) the board itself would accept but the journey makes impossible."""
        doc = self.st.store.get()
        snap = self.api.snapshot(doc)
        for pid, p in sorted(snap["pickups"].items()):
            for code, v in sorted(snap["volunteers"].items()):
                if code in doc["trips"] or code not in doc["volunteers"] or v["capacity"] < p["qty"]:
                    continue
                e = routing.evaluate(snap, pid, code, self.api.provider, self.api.model)
                board_ok = (doc["volunteers"][code]["until"] > snap["now"] and doc["volunteers"][code]["from"] <= doc["pickups"][pid]["pickup_by"]
                            and snap["hubs"][p["hub"]]["free"] >= p["qty"] and snap["sites"][p["site"]]["free"] >= p["qty"])
                if board_ok and any(r["code"] in eligibility.GATE_CODES for r in e["reasons"]):
                    return pid, code, e
        return None

    def request(self, pid, code, token, **extra):
        doc = self.st.store.get()
        return {"action": "assign", "id": token, "version": doc["version"], "confirmed": True, "pickup": pid,
                "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": code, "reason": "Duty Officer decision for the test", **extra}

    def test_the_board_alone_accepts_an_infeasible_assignment_and_the_gate_refuses_it(self):
        found = self.infeasible_pair()
        self.assertIsNotNone(found, "the demonstration has no infeasible pair that the board would accept")
        pid, code, _ = found
        before = json.dumps(self.st.store.get(), sort_keys=True)
        res = service.secure_execute(self.st.store, self.st.auth, self.officer(), self.request(pid, code, "gate-assign-0001"), gate=self.api.gate)
        self.assertEqual((res["code"], res["reason"]), (409, "journey_infeasible"))
        self.assertIn("Nothing was reserved", res["message"])
        self.assertEqual(json.dumps(self.st.store.get(), sort_keys=True), before)

    def test_without_the_gate_the_board_would_have_accepted_it(self):
        st, _ = clone()
        api = api_for(st)
        doc = st.store.get()
        snap = api.snapshot(doc)
        found = None
        for pid, p in sorted(snap["pickups"].items()):
            for code, v in sorted(snap["volunteers"].items()):
                if code in doc["trips"] or code not in doc["volunteers"] or v["capacity"] < p["qty"]:
                    continue
                e = routing.evaluate(snap, pid, code, api.provider, api.model)
                if e["status"] == routing.REJECTED and all(r["code"] in eligibility.GATE_CODES for r in e["reasons"]):
                    found = (pid, code)
                    break
            if found:
                break
        self.assertIsNotNone(found)
        pid, code = found
        row = next(a for a in st.auth.list_accounts() if a["role"] == "duty_officer")
        req = {"action": "assign", "id": "no-gate-assign-1", "version": st.store.get()["version"], "confirmed": True, "pickup": pid,
               "pickup_rev": st.store.get()["pickups"][pid].get("rev", 0), "driver": code, "reason": "Duty Officer decision for the test"}
        res = service.secure_execute(st.store, st.auth, st.auth.get(row["id"]), req)  # no gate: the Phase 5B behaviour
        self.assertEqual(res["code"], 200, res.get("message"))

    def test_a_feasible_assignment_passes_and_carries_a_stamp(self):
        st, _ = clone()
        api = api_for(st)
        out = api.intelligence()
        row = next(r for r in out["pickups"] if r["state"] == "planned")
        row_o = next(a for a in st.auth.list_accounts() if a["role"] == "duty_officer")
        ident = st.auth.get(row_o["id"])
        doc = st.store.get()
        req = {"action": "assign", "id": "ok-assign-000001", "version": doc["version"], "confirmed": True, "pickup": row["id"],
               "pickup_rev": doc["pickups"][row["id"]].get("rev", 0), "driver": row["volunteer"], "reason": "Recommended by the plan"}
        verdict = api.gate({**req, "by": ident.code}, ident)
        self.assertTrue(verdict["ok"], verdict.get("refusal"))
        self.assertEqual(set(verdict["stamp"]), {"pickup_rev", "driver", "hub", "site"})
        res = service.secure_execute(st.store, st.auth, ident, req, gate=api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        self.assertEqual(invariants.check(st.store.get()), [])

    def test_a_stale_stamp_is_refused_inside_the_transaction(self):
        st, _ = clone()
        api = api_for(st)
        row = next(r for r in api.intelligence()["pickups"] if r["state"] == "planned")
        doc = st.store.get()
        ident = st.auth.get(next(a for a in st.auth.list_accounts() if a["role"] == "duty_officer")["id"])
        req = {"action": "assign", "id": "stale-stamp-0001", "version": doc["version"], "confirmed": True, "pickup": row["id"],
               "pickup_rev": doc["pickups"][row["id"]].get("rev", 0), "driver": row["volunteer"], "reason": "Recommended by the plan", "by": ident.code,
               "gate_stamp": {"pickup_rev": 99, "driver": "x", "hub": "x", "site": "x"}}
        import plan
        with self.assertRaises(plan.Conflict) as ctx:
            plan.apply(copy.deepcopy(doc), req)
        self.assertEqual(ctx.exception.reason, "gate_stale")

    def test_client_cannot_supply_its_own_stamp_or_manual_verification_as_a_volunteer(self):
        st, _ = clone()
        api = api_for(st)
        row = next(r for r in api.intelligence()["pickups"] if r["state"] == "planned" and st.auth.owner_of("volunteer", r["volunteer"]))
        ident = st.auth.get(st.auth.owner_of("volunteer", row["volunteer"]))
        doc = st.store.get()
        req = {"action": "claim", "id": "forged-stamp-001", "version": doc["version"], "confirmed": True, "pickup": row["id"], "pickup_rev": doc["pickups"][row["id"]].get("rev", 0),
               "driver": ident.code, "gate_stamp": {"pickup_rev": 99}, "manual_verification": {"confirmed": True, "reason": "forged forged forged"}}
        res = service.secure_execute(st.store, st.auth, ident, req, gate=api.gate)
        self.assertEqual(res["code"], 200, res.get("message"))
        trip = st.store.get()["trips"][ident.code.casefold()]
        self.assertNotIn("manual_verification", trip)

    def test_concurrent_officer_assignments_reserve_a_pickup_once(self):
        st, _ = clone()
        api = api_for(st)
        snap = api.snapshot()
        A = go.analyse(snap, api.provider, api.model)
        pid = next(p for p, cs in A["problem"]["pairs"].items() if len(cs) >= 2)
        codes = A["problem"]["pairs"][pid][:2]
        officers = [st.auth.get(a["id"]) for a in st.auth.list_accounts() if a["role"] == "duty_officer"]
        ident = officers[0]
        doc = st.store.get()
        results, barrier = [], threading.Barrier(2)

        def go_assign(code, token):
            barrier.wait(10)
            results.append(service.secure_execute(st.store, st.auth, ident, {
                "action": "assign", "id": token, "version": doc["version"], "confirmed": True, "pickup": pid,
                "pickup_rev": doc["pickups"][pid].get("rev", 0), "driver": code, "reason": "Concurrent test assignment"}, gate=api.gate))
        threads = [threading.Thread(target=go_assign, args=(c, f"race-assign-{i:04d}")) for i, c in enumerate(codes)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        self.assertEqual(sorted(r["code"] for r in results), [200, 409], [r.get("message") for r in results])
        after = st.store.get()
        self.assertEqual(sum(1 for t in after["trips"].values() if t.get("pickup") == pid), 1)
        self.assertEqual(invariants.check(after), [])


class TestManualVerification(unittest.TestCase):
    def test_reason_must_be_given_and_confirmed(self):
        self.assertIsNone(eligibility.manual_check(None)[0])
        self.assertIsNone(eligibility.manual_check({"confirmed": False, "reason": "I phoned the volunteer today"})[0])
        self.assertIsNone(eligibility.manual_check({"confirmed": True, "reason": "ok"})[0])
        rec, err = eligibility.manual_check({"confirmed": True, "reason": "  I phoned   the volunteer and confirmed the route  "})
        self.assertIsNone(err)
        self.assertEqual(rec["reason"], "I phoned the volunteer and confirmed the route")


def tearDownModule():
    import tests.test_phase5b as base  # the demonstration world this module borrows is deleted when this module finishes
    base.tearDownModule()


if __name__ == "__main__":
    unittest.main()
