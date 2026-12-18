"""Phase 4 tests: volunteer criticality and backup analysis.

Tiers (reported separately, see docs/phase4-report.md):
  solver-level   abstract instances (labels A, B, p1 ...) built in memory to prove
                 the mathematics against brute force. They are NOT operational
                 data, are never stored, and prove nothing about real stock.
  record-level   empty boards, read-only behaviour, cache invalidation.
  business-level populated boards from AUTHORISED records only. PENDING (skipped)
                 until WARMLINK_AUTHORISED_RECORDS is supplied.
"""

import json
import os
import random
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import optimise  # noqa: E402
import service  # noqa: E402
from plan import IST, allocation, initial  # noqa: E402
from service import SQLiteStore, analysis_view, execute  # noqa: E402

T0 = datetime(2026, 12, 17, 18, 0, tzinfo=IST)


def iso(h):
    return (T0 + timedelta(hours=h)).isoformat(timespec="seconds")


def problem(hubs, sites, pickups, elig, rides=None):
    return {"hubs": dict(hubs), "sites": dict(sites),
            "pickups": {k: {"hub": h, "site": s, "qty": q, "by": iso(b), "deliver": iso(b + 4)}
                        for k, (h, s, q, b) in pickups.items()},
            "elig": {k: sorted(v) for k, v in elig.items()},
            "rides": {c: {"hub": h, "site": s, "cap": cap, "depart": iso(d)} for c, (h, s, cap, d) in (rides or {}).items()}}


def fake_view(P, caps=None):
    """Abstract view for analyse(): names, windows, capacities. Test fixture only."""
    cap = caps or {}
    codes = {c for v in P["elig"].values() for c in v} | set(P["rides"])
    return {"version": 7, "trips": {}, "hubs": {k: {"name": k.upper(), "free": n, "reported": iso(-2), "until": iso(20)}
                                                for k, n in P["hubs"].items()},
            "sites": {k: {"name": k.upper(), "free": n, "reported": iso(-1), "until": iso(30)}
                      for k, n in P["sites"].items()},
            "volunteers": {c: {"capacity": cap.get(c, 100), "from": iso(0), "until": iso(40)} for c in codes}}


def brute(P, remove=(), force=None):
    """Independent exhaustive optimum (no pruning, no symmetry breaking)."""
    pids = sorted(P["pickups"])
    elig = {p: [c for c in P["elig"][p] if c not in set(remove)] for p in pids}
    rides = {c: r for c, r in P["rides"].items() if c not in set(remove)}
    best = [-1]

    def rec(i, used, hrem, srem, val, assign):
        if i == len(pids):
            if force and any(assign.get(p) != w for p, w in force.items()):
                return
            free = {c: {"issue": "", "hub": r["hub"], "site": r["site"], "quantity": r["cap"], "depart": r["depart"]}
                    for c, r in rides.items() if c not in used}
            flow = sum(allocation({k: {"free": v} for k, v in hrem.items()},
                                  {k: {"free": v} for k, v in srem.items()}, free).values()) if free else 0
            best[0] = max(best[0], val + flow)
            return
        p = pids[i]
        q, h, s = P["pickups"][p]["qty"], P["pickups"][p]["hub"], P["pickups"][p]["site"]
        rec(i + 1, used, hrem, srem, val, assign)
        if hrem[h] >= q and srem[s] >= q:
            for c in elig[p]:
                if c not in used:
                    hrem[h] -= q
                    srem[s] -= q
                    rec(i + 1, used | {c}, hrem, srem, val + q, {**assign, p: c})
                    hrem[h] += q
                    srem[s] += q

    rec(0, frozenset(), dict(P["hubs"]), dict(P["sites"]), 0, {})
    return best[0] if best[0] >= 0 else None


def random_problem(rng):
    hubs = {f"h{i}": rng.randint(0, 20) for i in range(rng.randint(1, 2))}
    sites = {f"s{i}": rng.randint(0, 20) for i in range(rng.randint(1, 2))}
    vols = "ABCD"[: rng.randint(2, 4)]
    pk, elig = {}, {}
    for i in range(rng.randint(1, 5)):
        pk[f"p{i}"] = (rng.choice(sorted(hubs)), rng.choice(sorted(sites)), rng.randint(1, 10), rng.randint(1, 6))
        elig[f"p{i}"] = [c for c in vols if rng.random() < 0.6]
    rides = {c: (rng.choice(sorted(hubs)), rng.choice(sorted(sites)), rng.randint(1, 12), rng.randint(1, 6))
             for c in vols if rng.random() < 0.3}
    return problem(hubs, sites, pk, elig, rides)


def check_solution(tc, P, sol):
    """Hard constraints of docs/optimisation-model.md."""
    used = list(sol["assign"].values())
    tc.assertEqual(len(used), len(set(used)), "one volunteer, one pickup")
    tc.assertFalse(set(used) & set(sol["loads"]), "a volunteer cannot carry a pickup and a route load")
    hub, site = dict.fromkeys(P["hubs"], 0), dict.fromkeys(P["sites"], 0)
    for p, c in sol["assign"].items():
        tc.assertIn(c, P["elig"][p])  # eligible = capacity, window, no active delivery
        hub[P["pickups"][p]["hub"]] += P["pickups"][p]["qty"]  # whole quantity, never split
        site[P["pickups"][p]["site"]] += P["pickups"][p]["qty"]
    for c, n in sol["loads"].items():
        tc.assertTrue(0 < n <= P["rides"][c]["cap"])
        hub[P["rides"][c]["hub"]] += n
        site[P["rides"][c]["site"]] += n
    for k, n in hub.items():
        tc.assertLessEqual(n, P["hubs"][k], f"inventory over-allocated at {k}")
    for k, n in site.items():
        tc.assertLessEqual(n, P["sites"][k], f"demand over-allocated at {k}")
    tc.assertEqual(sol["value"], sum(P["pickups"][p]["qty"] for p in sol["assign"]) + sum(sol["loads"].values()))


class SolverLevel(unittest.TestCase):
    """Abstract instances against exhaustive search. Not operational data."""

    def test_matches_brute_force_and_respects_every_constraint(self):
        rng = random.Random(4)
        for n in range(150):
            P = random_problem(rng)
            sol = optimise.solve(P)
            self.assertEqual(sol["status"], "optimal", n)
            self.assertEqual(sol["value"], brute(P), f"instance {n}: {P}")
            check_solution(self, P, sol)

    def test_withdrawal_never_increases_the_optimum_and_criticality_is_bounded(self):
        rng = random.Random(9)
        checked = 0
        for _ in range(80):
            P = random_problem(rng)
            optimise.clear_cache()
            core, _ = optimise._core(P, optimise.DEFAULTS)
            F = core["F"]
            for c, s in core["without"].items():
                self.assertLessEqual(s["value"], F)
                self.assertEqual(s["value"], brute(P, remove={c}))
                check_solution(self, P, s)
                self.assertTrue(0 <= core["crit"][c]["value"] <= F)
                checked += 1
        self.assertGreater(checked, 100)

    def test_forced_cover_matches_brute_force(self):
        rng = random.Random(21)
        done = 0
        for _ in range(120):
            P = random_problem(rng)
            base = optimise.solve(P)
            for p, v in base["assign"].items():
                for alt in [c for c in P["elig"][p] if c != v]:
                    sol = optimise.solve(P, remove={v}, force={p: alt})
                    want = brute(P, remove={v}, force={p: alt})
                    self.assertEqual(sol["value"], want)
                    if sol["value"] is not None:
                        self.assertEqual(sol["assign"][p], alt)
                        self.assertNotIn(v, list(sol["assign"].values()))
                        check_solution(self, P, sol)
                    done += 1
        self.assertGreater(done, 20)

    def test_deterministic(self):
        rng = random.Random(5)
        for _ in range(30):
            P = random_problem(rng)
            a, b = optimise.solve(P), optimise.solve(P)
            self.assertEqual((a["value"], a["assign"], a["loads"]), (b["value"], b["assign"], b["loads"]))

    def test_an_indivisible_pickup_is_never_split(self):
        # 10 blankets of stock, one pickup of 8 and one of 6: only one fits whole.
        P = problem({"h": 10}, {"s": 20}, {"p1": ("h", "s", 8, 1), "p2": ("h", "s", 6, 2)},
                    {"p1": ["A"], "p2": ["B"]})
        sol = optimise.solve(P)
        self.assertEqual(sol["value"], 8)
        self.assertEqual(list(sol["assign"]), ["p1"])

    def test_legacy_route_and_pickup_never_count_the_same_stock_twice(self):
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1)}, {"p1": ["A"]},
                    rides={"B": ("h", "s", 10, 1)})
        sol = optimise.solve(P)
        self.assertEqual(sol["value"], 10)  # not 20
        check_solution(self, P, sol)

    def test_node_limit_is_reported_honestly(self):
        rng = random.Random(2)
        P = random_problem(rng)
        while len(P["pickups"]) < 4:
            P = random_problem(rng)
        sol = optimise.solve(P, node_limit=1)
        self.assertFalse(sol["exact"])
        self.assertNotEqual(sol["status"], "optimal")
        core, _ = optimise._core(P, {**optimise.DEFAULTS, "node_limit": 1})
        self.assertFalse(core["exact"])
        self.assertTrue(all(not c["exact"] for c in core["crit"].values()))
        for c in core["crit"].values():
            if c["value"] is not None:
                self.assertTrue(0 <= c["value"] <= core["F"])

    def test_time_limit_is_reported_honestly(self):
        rng = random.Random(8)
        P = random_problem(rng)
        sol = optimise.solve(P, time_limit=-1)  # deadline already passed
        # Either it finished inside 64 nodes or it says it did not prove the optimum.
        self.assertIn(sol["status"], ("optimal", "feasible", "limit_no_solution"))
        if sol["status"] != "optimal":
            self.assertFalse(sol["exact"])


class AnalysisExplanations(unittest.TestCase):
    """analyse() on abstract views: ranking, backups, wording."""

    def run_analysis(self, P, caps=None):
        optimise.clear_cache()
        with mock.patch.object(optimise, "build_problem", return_value=(P, fake_view(P, caps), [])):
            return optimise.analyse({}, T0)

    def test_sole_volunteer_is_critical_with_no_backup(self):
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1)}, {"p1": ["A"]})
        out = self.run_analysis(P)
        self.assertEqual((out["status"], out["F"], out["worst_remaining"], out["at_risk"]), ("ok", 10, 0, 10))
        row = out["pickups"][0]
        self.assertEqual((row["severity"], row["backup_status"], out["top"]), ("critical", "none", ["p1"]))
        self.assertTrue(out["derived"] and "what-if" in out["label"])
        self.assertTrue(out["exact"])
        self.assertIn("Nothing is assigned automatically", row["action"])

    def test_a_full_backup_preserves_total_capacity(self):
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1)}, {"p1": ["A", "B"]})
        out = self.run_analysis(P)
        row = out["pickups"][0]
        self.assertEqual((row["backup_status"], row["severity"], out["at_risk"]), ("covered", "ok", 0))
        self.assertEqual(row["options"][0]["volunteer"], "B")
        self.assertTrue(row["options"][0]["verified"] and row["options"][0]["preserves_total"])
        self.assertEqual(out["top"], [])

    def test_a_replacement_that_displaces_another_pickup_is_coverage_only(self):
        P = problem({"h": 20}, {"s": 20}, {"p1": ("h", "s", 10, 1), "p2": ("h", "s", 10, 2)},
                    {"p1": ["A", "B"], "p2": ["B"]})
        out = self.run_analysis(P)
        self.assertEqual(out["F"], 20)
        row = next(r for r in out["pickups"] if r["id"] == "p1")
        self.assertEqual((row["assigned"], row["backup_status"], row["severity"]), ("A", "coverage_only", "high"))
        opt = row["options"][0]
        self.assertEqual((opt["volunteer"], opt["after"], opt["preserves_total"]), ("B", 10, False))
        self.assertEqual(opt["uncovered"], ["p2"])
        self.assertTrue(any("p2" in line for line in row["reasons"]))

    def test_capacity_preserved_but_the_same_pickup_uncovered_is_distinguished(self):
        # Stock for one 10-blanket pickup only: if A leaves, B's pickup keeps the total, but p1 is lost.
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1), "p2": ("h", "s", 10, 2)},
                    {"p1": ["A"], "p2": ["B"]})
        out = self.run_analysis(P)
        row = next(r for r in out["pickups"] if r["id"] == "p1")
        self.assertEqual((out["F"], row["criticality"], row["backup_status"], row["severity"]), (10, 0, "none", "watch"))
        self.assertTrue(row["capacity_preserved"])
        p2 = next(r for r in out["pickups"] if r["id"] == "p2")
        self.assertEqual(p2["severity"], "unassigned")

    def test_ranking_capacity_loss_then_earliest_departure_then_code(self):
        P = problem({"h": 40}, {"s": 40},
                    {"p1": ("h", "s", 10, 3), "p2": ("h", "s", 10, 1), "p3": ("h", "s", 5, 2)},
                    {"p1": ["Z"], "p2": ["Y"], "p3": ["X"]})
        out = self.run_analysis(P)
        self.assertEqual([r["code"] for r in out["volunteers"]], ["Y", "Z", "X"])  # 10 (dep 1h), 10 (dep 3h), 5
        self.assertEqual([r["rank"] for r in out["volunteers"]], [1, 1, 3])  # Y and Z both cost 10: a tie, not a winner
        same = problem({"h": 40}, {"s": 40}, {"p1": ("h", "s", 5, 1), "p2": ("h", "s", 5, 1)},
                       {"p1": ["B"], "p2": ["A"]})
        self.assertEqual([r["code"] for r in self.run_analysis(same)["volunteers"]], ["A", "B"])

    def test_unverified_when_availability_ends_before_the_delivery_deadline(self):
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1)}, {"p1": ["A", "B"]})
        view = fake_view(P)
        view["volunteers"]["B"]["until"] = iso(2)  # ends before p1's delivery deadline (5h)
        optimise.clear_cache()
        with mock.patch.object(optimise, "build_problem", return_value=(P, view, [])):
            out = optimise.analyse({}, T0)
        o = out["pickups"][0]["options"][0]
        self.assertFalse(o["verified"])
        self.assertEqual(out["pickups"][0]["backup_status"], "none")

    def test_capacity_too_small_is_not_a_backup(self):
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1)}, {"p1": ["A"]})
        out = self.run_analysis(P, caps={"A": 10})
        self.assertEqual(out["pickups"][0]["options"], [])  # nobody else is even eligible

    def test_cache_hits_and_is_invalidated_by_relevant_changes(self):
        P = problem({"h": 10}, {"s": 10}, {"p1": ("h", "s", 10, 1)}, {"p1": ["A", "B"]})
        optimise.clear_cache()
        a = optimise._core(P, optimise.DEFAULTS)
        b = optimise._core(P, optimise.DEFAULTS)
        self.assertEqual((a[1], b[1]), (False, True))
        for change in (lambda q: q["pickups"]["p1"].update(qty=9),
                       lambda q: q["pickups"]["p1"].update(by=iso(2)),  # a deadline moved
                       lambda q: q["elig"].update(p1=["A"]),  # an offer expired
                       lambda q: q["hubs"].update(h=9)):
            Q = json.loads(json.dumps(P))
            change(Q)
            self.assertFalse(optimise._core(Q, optimise.DEFAULTS)[1])

    def test_expired_offers_cannot_reappear(self):
        """build_problem drops lapsed pickups and expired availability, at the frozen time."""
        later = T0 + timedelta(hours=10)
        base = {"hubs": {"h": {"free": 10, "name": "H", "issue": "", "reported": iso(0), "until": iso(30)}},
                "sites": {"s": {"free": 10, "name": "S", "issue": "", "reported": iso(0), "until": iso(30)}},
                "trips": {}, "rides": {"R": {"hub": "h", "site": "s", "quantity": 4, "depart": iso(1), "issue": "Departure passed"}},
                "pickups": {"p1": {"status": "open", "lapsed": False, "hub": "h", "site": "s", "quantity": 5,
                                   "pickup_by": iso(20), "deliver_by": iso(24)},
                            "p2": {"status": "open", "lapsed": True, "hub": "h", "site": "s", "quantity": 5,
                                   "pickup_by": iso(1), "deliver_by": iso(3)}},
                "volunteers": {"A": {"capacity": 9, "from": iso(0), "until": iso(5)},
                               "B": {"capacity": 9, "from": iso(0), "until": iso(30)}}, "version": 3}
        with mock.patch.object(optimise, "view", return_value=base):
            P, _, excluded = optimise.build_problem({}, later)
        self.assertEqual(list(P["pickups"]), ["p1"])
        self.assertEqual(P["elig"]["p1"], ["B"])  # A's availability ended
        self.assertEqual(P["rides"], {})  # the ride with an issue is excluded
        self.assertEqual([e["pickup"] for e in excluded], ["p2"])  # the lapsed pickup is reported, never analysed


class RecordLevel(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.store = SQLiteStore(self.folder / "p4.sqlite")

    def test_empty_board_shows_a_checklist_and_never_zero(self):
        optimise.clear_cache()
        out = optimise.analyse(initial(), T0)
        self.assertEqual(out["status"], "no_data")
        for key in ("F", "worst_remaining", "at_risk"):
            self.assertIsNone(out[key])
        self.assertEqual(out["volunteers"], [])
        self.assertEqual([c["key"] for c in out["checklist"]], ["hub", "site", "pickup", "volunteer"])
        self.assertTrue(all(not c["have"] and c["action"] for c in out["checklist"]))
        self.assertIn("unknown, not zero", out["message"])
        self.assertTrue(out["derived"])

    def test_public_shelter_data_is_never_a_record(self):
        # The analysis reads only the board document; there is no path from public records into it.
        src = (ROOT / "app" / "optimise.py").read_text(encoding="utf-8")
        for word in ("get_public", "public_feed", "per_night", "dusib", "latest_night"):
            self.assertNotIn(word, src.lower())

    def test_analysis_is_read_only(self):
        before_doc = self.store.get()
        with closing(__import__("sqlite3").connect(self.folder / "p4.sqlite")) as db:
            before = (db.execute("SELECT ver, body FROM liveboard").fetchall(),
                      db.execute("SELECT COUNT(*) FROM write_conflicts").fetchone())
        out = analysis_view(self.store)
        self.assertEqual(out["code"], 200)
        self.assertEqual(out["analysis"]["status"], "no_data")
        self.assertEqual(self.store.get(), before_doc)
        with closing(__import__("sqlite3").connect(self.folder / "p4.sqlite")) as db:
            after = (db.execute("SELECT ver, body FROM liveboard").fetchall(),
                     db.execute("SELECT COUNT(*) FROM write_conflicts").fetchone())
        self.assertEqual(before, after)
        self.assertEqual(self.store.get()["version"], 0)

    def test_analysis_never_calls_a_store_write(self):
        class Spy(SQLiteStore):
            writes = 0

            def save(self, *a, **k):
                Spy.writes += 1
                return super().save(*a, **k)

            def note_conflict(self, *a, **k):
                Spy.writes += 1

        spy = Spy(self.folder / "spy.sqlite")
        analysis_view(spy)
        self.assertEqual(Spy.writes, 0)

    def test_analysis_does_not_mutate_the_document_it_reads(self):
        legacy = {k: v for k, v in initial().items() if k not in ("pickups", "volunteers")}
        snapshot = json.loads(json.dumps(legacy))
        optimise.analyse(legacy, T0)
        self.assertEqual(legacy, snapshot)  # view() would have added containers to the original

    def test_lambda_event_and_template_are_unchanged_in_shape(self):
        src = (ROOT / "run.py").read_text(encoding="utf-8")
        # Phase 5.5A: routing is declared in access.ENDPOINTS; analysis is GET-only and Duty Officer-only.
        perms = (ROOT / "app" / "access.py").read_text(encoding="utf-8")
        self.assertIn('"GET /api/analysis"', perms)
        self.assertNotIn('"POST /api/analysis"', perms)
        self.assertIn('endpoint == "GET /api/analysis"', src)
        self.assertNotIn('"analysis" in req', src)  # no POST route to analysis
        self.assertEqual((ROOT / "template.yaml").read_text(encoding="utf-8").count("ScheduleV2"), 1)

    def test_existing_commitments_are_not_part_of_the_pool(self):
        """Active deliveries are excluded from volunteers and already subtracted from free stock."""
        v = {"hubs": {"h": {"free": 5, "name": "H", "issue": "", "reported": iso(0), "until": iso(30)}},
             "sites": {"s": {"free": 5, "name": "S", "issue": "", "reported": iso(0), "until": iso(30)}},
             "trips": {"A": {"id": "DL-1"}}, "rides": {},
             "pickups": {"p1": {"status": "open", "lapsed": False, "hub": "h", "site": "s", "quantity": 5,
                                "pickup_by": iso(5), "deliver_by": iso(9)}},
             "volunteers": {"A": {"capacity": 9, "from": iso(0), "until": iso(30)},
                            "B": {"capacity": 9, "from": iso(0), "until": iso(30)}}, "version": 1}
        with mock.patch.object(optimise, "view", return_value=v):
            P, _, _ = optimise.build_problem({}, T0)
        self.assertEqual(P["elig"]["p1"], ["B"])  # A already has an active delivery
        self.assertEqual(P["hubs"], {"h": 5})  # free stock, with reservations already taken off


@unittest.skipUnless(os.environ.get("WARMLINK_AUTHORISED_RECORDS"), "PENDING (business-level): needs authorised operational records")
class AuthorisedBusinessScenarios(unittest.TestCase):
    """Run `py -3.12 -X utf8 tools\\verify_authorised.py --records PATH --only S`.
    They replay authorised commands into a temporary copy and run the analysis audit."""

    def test_S_analysis_on_authorised_records(self):
        import subprocess
        out = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "verify_authorised.py"), "--records",
                              os.environ["WARMLINK_AUTHORISED_RECORDS"], "--only", "S"], capture_output=True, text=True)
        self.assertNotIn("FAIL", out.stdout, out.stdout)
        if "PENDING" in out.stdout:
            self.skipTest("PENDING: " + out.stdout.strip().splitlines()[0])


if __name__ == "__main__":
    unittest.main()
