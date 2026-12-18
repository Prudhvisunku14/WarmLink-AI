"""Performance evaluation of the optimiser and the map/analytics payloads on the SIMULATED demonstration data.

    py -3.12 -X utf8 -B tools\\benchmark_demo.py [--profiles 12,15,20,25] [--json out.json]

Builds a temporary demonstration for each open-pickup profile (never the repository's demo/ folder and never a live file) and times:
  seed             building the whole demonstration
  baseline         one allocation solve (optimise.solve) of the open pickups
  criticality      one more solve per assigned volunteer (what is lost if they withdraw)
  analysis         optimise.analyse, which includes baseline, criticality and backup options for every pickup
  map payload      geo.ops_map (what the map screen downloads)
  analytics        analytics.analytics
and records whether every result was PROVEN optimal or only bounded. Solver limits are the shipped defaults and are not raised.
These are measurements of an algorithm on synthetic instances. They say nothing about real shortages or real travel times.
"""

import argparse
import json
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "app"))

import analytics  # noqa: E402
import demo  # noqa: E402
import demo_seed  # noqa: E402
import geo  # noqa: E402
import optimise  # noqa: E402
import plan  # noqa: E402
from feeds import IST  # noqa: E402


def timed(fn, repeat=1):
    out, ts = None, []
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t)
    return out, round(statistics.median(ts), 3)


def one(open_pickups):
    demo_seed.Seeder.OPEN_PICKUPS = open_pickups
    with tempfile.TemporaryDirectory() as tmp:
        stores = demo.Stores(demo.prepare(Path(tmp) / "demo"))
        out, t_seed = timed(lambda: demo.build(stores, offline=True, log=lambda *_: None, accounts=False))
        doc, now, d = stores.store.get(), plan.current(), stores.demand
        P, vols, excluded = optimise.build_problem(doc, now)
        base, t_base = timed(lambda: optimise.solve(P))
        loads = {}
        for pid, v in base["assign"].items():
            loads.setdefault(v, []).append(pid)
        t0 = time.perf_counter()
        crit = [optimise.solve(P, remove=(v,)) for v in sorted(loads)]
        t_crit = round(time.perf_counter() - t0, 3)
        a, t_an = timed(lambda: optimise.analyse(doc, now))
        m, t_map = timed(lambda: geo.ops_map(d, stores.store, profile_of=demo.roster_profile(d), demo=True, now=datetime.now(IST)), 5)
        _, t_ana = timed(lambda: analytics.analytics(d, stores.store, True, datetime.now(IST), None, demo.roster_profile(d)), 5)
        status = lambda r: r["status"]  # noqa: E731
        return {
            "open_pickups_requested": open_pickups, "open_pickups_in_problem": len(P["pickups"]), "claimed_pickups": len(doc["trips"]),
            "volunteers_eligible_for_some_pickup": len({v for e in P["elig"].values() for v in e}),
            "seed_s": t_seed, "baseline_s": t_base, "baseline_status": status(base), "baseline_blankets": base["value"], "baseline_upper": base["upper"],
            "criticality_solves": len(crit), "criticality_s": t_crit, "criticality_proven": sum(1 for r in crit if r["status"] == "optimal"),
            "criticality_bounded": sum(1 for r in crit if r["status"] != "optimal"),
            "analysis_s": t_an, "analysis_exact": a["exact"], "analysis_F": a["F"], "analysis_F_upper": a["F_upper"], "analysis_solves": a["solves"]["count"],
            "analysis_budget_exhausted": a["solves"]["budget_exhausted"], "limiting": a["limiting"],
            "pickups_by_severity": {k: sum(1 for p in a["pickups"] if p["severity"] == k) for k in ("ok", "watch", "high", "critical", "unassigned")},
            "backup_status": {k: sum(1 for p in a["pickups"] if p["backup_status"] == k) for k in ("covered", "coverage_only", "none", "n/a")},
            "volunteers_exact": sum(1 for v in a["volunteers"] if v["exact"]), "volunteers_total": len(a["volunteers"]),
            "map_payload_s": t_map, "map_markers": m["counts"]["markers"], "map_payload_kb": round(len(json.dumps(m)) / 1024, 1),
            "analytics_s": t_ana,
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profiles", default="12,15,20,25")
    ap.add_argument("--json")
    args = ap.parse_args()
    keep = demo_seed.Seeder.OPEN_PICKUPS
    rows = []
    try:
        for n in [int(x) for x in args.profiles.split(",")]:
            print(f"profile: {n} open pickups ...", flush=True)
            r = one(n)
            rows.append(r)
            print(json.dumps(r, indent=1), flush=True)
    finally:
        demo_seed.Seeder.OPEN_PICKUPS = keep
    print("\nSolver defaults (unchanged):", {k: optimise.DEFAULTS[k] for k in ("node_limit", "solve_seconds", "budget_seconds")})
    print(f"{'open':>5} {'seed s':>7} {'base s':>7} {'base':>9} {'crit s':>7} {'crit proven':>12} {'analysis s':>10} {'exact':>6} {'F..F_up':>9} {'map s':>6} {'KB':>6}")
    for r in rows:
        print(f"{r['open_pickups_in_problem']:>5} {r['seed_s']:>7} {r['baseline_s']:>7} {r['baseline_status']:>9} {r['criticality_s']:>7} "
              f"{r['criticality_proven']}/{r['criticality_solves']:>10} {r['analysis_s']:>10} {str(r['analysis_exact']):>6} "
              f"{r['analysis_F']}..{r['analysis_F_upper']:>4} {r['map_payload_s']:>6} {r['map_payload_kb']:>6}")
    if args.json:
        Path(args.json).write_text(json.dumps({"solver_defaults": {k: optimise.DEFAULTS[k] for k in ("node_limit", "solve_seconds", "budget_seconds")}, "profiles": rows}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
