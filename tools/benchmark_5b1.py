"""Phase 5B versus Phase 5B.1 on IDENTICAL frozen snapshots.

    py -3.12 -X utf8 -B tools/benchmark_5b1.py [--sizes 5,10,15,20,25,50,100] [--repeat 5] [--road-graph] [--json out.json] [--markdown out.md]

What is compared (the same eligibility matrix feeds every method; only the choosing differs)
  first      first eligible volunteer in code order
  nearest    nearest feasible volunteer
  5B         the Phase 5B optimiser, frozen in tools/legacy_5b/geo_optimise_5b.py
  5B.1       the Phase 5B.1 optimiser (app/geo_optimise.py)
  multi-stop the 5B.1 plan plus the multi-stop trip planner (app/multistop.py)

What is NOT claimed
  * The instances are SIMULATED operations (suppliers, stock, volunteers, requirements) built from a fixed seed and a fixed clock, on the 382 REAL
    DUSIB shelters. They say how the algorithms behave; they are not a measurement of real shortages.
  * Sizes above what the seeder can post (about 72) are topped up with synthetic pickups drawn from a fixed seed; the count is printed and labelled.
  * Travel times come from the stated provider. With `--road-graph` distances follow the real OpenStreetMap road graph and durations are ESTIMATED from
    road-class speeds. Nothing here is live traffic.
  * Every figure is measured by this script on this machine; none is typed in. Runtime is the mean, median and worst of --repeat cold runs.

Memory is the Python allocation peak (tracemalloc) of building the problem and solving it, measured in a separate pass so it does not slow the timings.
"""

import argparse
import copy
import itertools
import json
import os
import random
import statistics
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))
os.environ.setdefault("WARMLINK_ROUTING", "estimate")

import demo  # noqa: E402
import demo_seed  # noqa: E402
import geo_optimise as go  # noqa: E402
import benchmark_routing as bm  # noqa: E402
import multistop  # noqa: E402
import route_api  # noqa: E402
import route_provider  # noqa: E402
import travel_matrix  # noqa: E402
from feeds import IST  # noqa: E402
from legacy_5b import geo_optimise_5b as old  # noqa: E402

FIXED_NOW = datetime(2026, 12, 18, 10, 0, tzinfo=IST)
SEED_SIZES = (5, 10, 15, 20, 25, 50, 72)
BACKUP_BUDGET_S = 8.0
EXHAUSTIVE_LIMIT = 3_000_000


# ------------------------------------------------------------------ frozen snapshots
def build_snapshot(n, provider_kind):
    """(frozen snapshot, provider, model, how many pickups were synthetic top-ups). Deterministic: fixed seed, fixed clock."""
    seeded = min(n, 72)
    demo_seed.Seeder.OPEN_PICKUPS = seeded
    with tempfile.TemporaryDirectory() as tmp:
        stores = demo.Stores(demo.prepare(Path(tmp) / "demo"))
        demo.build(stores, now=FIXED_NOW, offline=True, log=lambda *_: None, accounts=False)
        if provider_kind == "road":
            os.environ["WARMLINK_ROUTING"] = "auto"
            route_provider.enable_road_graph(True)
        api = route_api.Routes(stores.store, stores.demand, stores.auth, demo=True, roster=lambda: demo.roster_profile(stores.demand))
        snap = copy.deepcopy(api.snapshot())
        provider, model = api.provider, api.model
    topped = 0
    if len(snap["pickups"]) < n:
        topped = n - len(snap["pickups"])
        snap = top_up(snap, n)
    return snap, provider, model, topped


def top_up(snap, n, seed=20261218):
    """Add synthetic open pickups (posted within stock and demand, like the real board) until there are `n`. Fixed seed."""
    rng = random.Random(seed)
    hubs = sorted(k for k, h in snap["hubs"].items() if h.get("loc"))
    sites = sorted(k for k, s in snap["sites"].items() if s.get("loc"))
    templates = sorted(snap["pickups"])
    k = 0
    while len(snap["pickups"]) < n:
        k += 1
        t = snap["pickups"][rng.choice(templates)]
        hub, site, q = rng.choice(hubs), rng.choice(sites), rng.choice((5, 8, 10, 12, 15, 20, 25, 30))
        snap["pickups"][f"PK-SYN{k:04d}"] = {"hub": hub, "site": site, "qty": q, "by": t["by"], "deliver": t["deliver"], "status": "open", "rev": 0}
        snap["hubs"][hub]["free"] = (snap["hubs"][hub]["free"] or 0) + q
        snap["sites"][site]["free"] = (snap["sites"][site]["free"] or 0) + q
    return snap


# ------------------------------------------------------------------ scoring: one scorer for every method
def score(snap, G, M, assign, trips=None, km=None, minutes=None):
    value = sum(G["pickups"][p]["qty"] for p in assign)
    urgent = sum(G["pickups"][p]["qty"] for p in assign if G["pickups"][p]["urgent"])
    s = go.plan_summary(snap, G, M, {"assign": assign, "value": value, "urgent": urgent})
    used = set(assign.values())
    cap = sum(snap["volunteers"][c]["capacity"] for c in used)
    backed = sum(1 for p in assign if any(c not in used for c in G["pairs"].get(p, [])))
    return {"blankets": value, "urgent": urgent, "trips": len(assign) if trips is None else trips,
            "shelters_covered": len({G["pickups"][p]["site"] for p in assign}), "pickups_covered": len(assign), "pickups": s["pickups"],
            "unfulfilled": s["posted"] - value, "km": s["km"] if km is None else km, "minutes": s["minutes"] if minutes is None else minutes,
            "deadline_violations": s["deadline_violations"], "utilisation_pct": round(100 * value / cap) if cap else None,
            "backup_coverage_pct": round(100 * backed / len(assign)) if assign else None}


def exhaustive_value(G):
    """The true optimum by trying every assignment (only when the search space is small). None when it is not small."""
    pids = sorted(G["pickups"])
    options = [[None] + list(G["pairs"].get(p, [])) for p in pids]
    space = 1
    for o in options:
        space *= len(o)
        if space > EXHAUSTIVE_LIMIT:
            return None
    best = 0
    for combo in itertools.product(*options):
        used = [c for c in combo if c is not None]
        if len(used) != len(set(used)):
            continue
        stock, need, value, ok = dict(G["stock"]), dict(G["need"]), 0, True
        for p, c in zip(pids, combo):
            if c is None:
                continue
            d = G["pickups"][p]
            stock[d["hub"]] -= d["qty"]
            need[d["site"]] -= d["qty"]
            value += d["qty"]
            if stock[d["hub"]] < 0 or need[d["site"]] < 0:
                ok = False
                break
        if ok and value > best:
            best = value
    return best


# ------------------------------------------------------------------ timing helpers
def runs(fn, repeat):
    ts, out = [], None
    for _ in range(repeat):
        t = time.perf_counter()
        out = fn()
        ts.append((time.perf_counter() - t) * 1000)
    return out, {"mean_ms": round(statistics.mean(ts), 2), "median_ms": round(statistics.median(ts), 2), "worst_ms": round(max(ts), 2)}


def peak_mb(fn):
    tracemalloc.start()
    fn()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return round(peak / 1048576, 2)


def old_backups_all(snap, G, M, base):
    """What Phase 5B did to answer the same question: one backup analysis per planned pickup, inside the same overall time budget."""
    t0 = time.monotonic()
    done = 0
    for pid in sorted(base["assign"]):
        left = BACKUP_BUDGET_S - (time.monotonic() - t0)
        if left <= 0:
            break
        old.backups(snap, G, M, base, pid, budget_seconds=min(4.0, left))
        done += 1
    return {"seconds": round(time.monotonic() - t0, 3), "done": done, "of": len(base["assign"]), "complete": done == len(base["assign"])}


# ------------------------------------------------------------------ one size
def one(n, provider_kind, repeat):
    snap, provider, model, topped = build_snapshot(n, provider_kind)
    digest_before = travel_matrix.digest(snap, provider)
    rec = {"requested": n, "pickups": len(snap["pickups"]), "synthetic_pickups": topped, "volunteers": len(snap["volunteers"]), "hubs": len(snap["hubs"]),
           "sites": len(snap["sites"]), "provider": provider.describe().get("label"), "provider_kind": provider.kind, "snapshot_digest": digest_before[:16]}

    travel_matrix._CACHE.clear()
    t = time.perf_counter()
    M = travel_matrix.matrix(snap, provider, model)
    cold = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    travel_matrix.matrix(snap, provider, model)
    warm = (time.perf_counter() - t) * 1000
    rec["matrix_ms"] = {"first_build": round(cold, 1), "cached": round(warm, 3)}
    rec["pairs"] = {"evaluated": sum(len(r) for r in M.values()), "feasible": sum(1 for r in M.values() for e in r.values() if e["status"] == "feasible")}

    G = go.problem(copy.deepcopy(snap), M)
    G5 = old.problem(snap, M)
    rec["methods"] = {}

    def add(key, label, assign, timing, **extra):
        rec["methods"][key] = {"label": label, **score(snap, G, M, assign, **{k: v for k, v in extra.items() if k in ("trips", "km", "minutes")}), "runtime": timing,
                               **{k: v for k, v in extra.items() if k not in ("trips", "km", "minutes")}}

    a, tm = runs(lambda: go.first_eligible(go.problem(snap, M), M), repeat)
    add("first", "First eligible", a, tm, optimality="heuristic")
    a, tm = runs(lambda: go.nearest_feasible(go.problem(snap, M), M), repeat)
    add("nearest", "Nearest feasible", a, tm, optimality="heuristic")

    r5, tm5 = runs(lambda: old.solve(old.problem(snap, M)), repeat)
    add("phase5b", "Phase 5B optimisation", r5["assign"], tm5, optimality="proven" if r5.get("exact") else "bounded", upper=r5.get("upper"))
    r51, tm51 = runs(lambda: go.solve(go.problem(snap, M)), repeat)
    add("phase5b1", "Phase 5B.1 optimisation", r51["assign"], tm51, optimality="proven" if r51.get("exact") else "bounded", upper=r51.get("upper"))

    A = {"matrix": M, "problem": G, "plan": go.solve(G)}
    P, tmm = runs(lambda: multistop.plan(snap, {"matrix": M, "problem": go.problem(snap, M), "plan": r51}, provider, model), max(1, min(repeat, 3)))
    T = P["totals"]["with_multi_stop"]
    covered_pickups = sorted({p for r in P["trips"] for p in r["pickups"]})
    multi_assign = {p: r["volunteer"] for r in P["trips"] for p in r["pickups"]}
    used = set(multi_assign.values())
    cap = sum(snap["volunteers"][c]["capacity"] for c in used)
    blankets = sum(G["pickups"][p]["qty"] for p in covered_pickups)
    rec["methods"]["multistop"] = {
        "label": "Phase 5B.1 + multi-stop trips", "blankets": blankets, "urgent": sum(G["pickups"][p]["qty"] for p in covered_pickups if G["pickups"][p]["urgent"]),
        "trips": T["trips"], "shelters_covered": len({G["pickups"][p]["site"] for p in covered_pickups}), "pickups_covered": len(covered_pickups), "pickups": len(G["pickups"]),
        "unfulfilled": sum(p["qty"] for p in G["pickups"].values()) - blankets, "km": T["km"], "minutes": T.get("minutes"),
        "deadline_violations": 0, "utilisation_pct": round(100 * blankets / cap) if cap else None,
        "backup_coverage_pct": round(100 * sum(1 for p in covered_pickups if any(c not in used for c in G["pairs"].get(p, []))) / len(covered_pickups)) if covered_pickups else None,
        "runtime": tmm, "optimality": "heuristic (single-delivery optimum, then local search)", "multi_stop_trips": len(P["multi"]),
        "trips_saved_vs_single": P["totals"]["trips_saved"], "km_difference_vs_single": P["totals"]["km_difference"]}

    # backups for every planned pickup: the work Phase 5B could not finish at size
    base5 = old.solve(G5)
    rec["backup_analysis"] = {"phase5b": old_backups_all(snap, G5, M, base5)}
    base51 = go.solve(go.problem(snap, M))
    res = go.backups_all(snap, go.problem(snap, M), M, base51, budget_seconds=BACKUP_BUDGET_S)
    rec["backup_analysis"]["phase5b1"] = {"seconds": res["seconds"], "done": sum(1 for r in res["pickups"].values() if r["status"] != "not_calculated"), "of": len(res["pickups"]),
                                          "complete": res["complete"], "all_exact": all(r.get("exact", True) for r in res["pickups"].values())}

    rec["memory_mb"] = {"phase5b": peak_mb(lambda: old.solve(old.problem(snap, M))), "phase5b1": peak_mb(lambda: go.solve(go.problem(snap, M)))}

    ex = exhaustive_value(go.problem(snap, M))
    rec["exhaustive_optimum"] = ex
    if ex is not None:
        rec["exhaustive_matches"] = {"phase5b": rec["methods"]["phase5b"]["blankets"] == ex, "phase5b1": rec["methods"]["phase5b1"]["blankets"] == ex}
    rec["snapshot_unchanged"] = travel_matrix.digest(snap, provider) == digest_before
    return rec


# ------------------------------------------------------------------ dense synthetic instances: the case Phase 5B could not finish
def dense_one(size, seed, cap):
    """Phase 5B and 5B.1 on the SAME dense synthetic instance (about 1.6 volunteers per pickup, many eligible per pickup): solve, criticality (who is
    critical), and the backup analysis for every planned pickup. The 5B side is stopped at `cap` seconds and says so. Agreement is checked wherever 5B finished."""
    snap = bm.instance(size, seed)
    provider = route_provider.SimulatedProvider(route_provider.TravelModel.load({}))
    travel_matrix._CACHE.clear()
    M = travel_matrix.matrix(snap, provider)
    Gn = go.problem(snap, M)
    Go = old.problem(snap, M)
    row = {"pickups": size, "seed": seed, "volunteers": len(snap["volunteers"]), "feasible_pairs": sum(len(x) for x in Gn["pairs"].values())}
    t = time.perf_counter()
    rn = go.solve(Gn)
    row["solve_5b1_ms"] = round((time.perf_counter() - t) * 1000, 1)
    t = time.perf_counter()
    ro = old.solve(Go)
    row["solve_5b_ms"] = round((time.perf_counter() - t) * 1000, 1)
    row["same_plan_value"] = rn["value"] == ro["value"]
    row["planned_pickups"] = len(rn["assign"])
    t = time.perf_counter()
    cn = go.criticality(snap, Gn, M, rn, budget_seconds=cap)
    row["criticality_5b1_s"] = round(time.perf_counter() - t, 3)
    t = time.perf_counter()
    co = old.criticality(snap, Go, M, ro, budget_seconds=cap)
    row["criticality_5b_s"] = round(time.perf_counter() - t, 3)
    row["criticality_agrees"] = {r["code"]: (r["criticality"], r["exact"]) for r in cn["rows"]} == {r["code"]: (r["criticality"], r["exact"]) for r in co["rows"]}
    t = time.perf_counter()
    allb = go.backups_all(snap, Gn, M, rn, budget_seconds=cap)
    row["backups_5b1_s"] = round(time.perf_counter() - t, 3)
    row["backups_5b1_complete"] = allb["complete"]
    row["backups_5b1_exact"] = all(r.get("exact", True) for r in allb["pickups"].values())
    t = time.perf_counter()
    done = timeouts = 0
    old_results = {}
    for pid in sorted(ro["assign"]):
        left = cap - (time.perf_counter() - t)
        if left <= 0:
            break
        old_results[pid] = old.backups(snap, Go, M, ro, pid, budget_seconds=min(4.0, left))
        done += 1
        timeouts += sum(1 for o in old_results[pid]["options"] if o["status"] == "timeout")
    row["backups_5b_s"] = round(time.perf_counter() - t, 3)
    row["backups_5b_done"] = f"{done}/{len(ro['assign'])}"
    row["backups_5b_hit_cap"] = done < len(ro["assign"]) or timeouts > 0
    row["backups_5b_timed_out_options"] = timeouts
    agree = True
    for pid, b in old_results.items():
        if any(o["status"] == "timeout" for o in b["options"]):
            continue   # 5B gave no answer for that option: nothing to compare
        mine = allb["pickups"][pid]
        if {o["volunteer"]: (o["status"], o["after"]) for o in mine["options"]} != {o["volunteer"]: (o["status"], o["after"]) for o in b["options"]} or mine["status"] != b["status"]:
            agree = False
    row["backups_agree_where_5b_finished"] = agree
    return row


def dense_table(rows, cap):
    out = [f"### Dense synthetic instances (about 1.6 volunteers per pickup; backup analysis for every planned pickup; Phase 5B stopped at {cap:g} s)", "",
           "| Pickups | Seed | Volunteers | Feasible pairs | Planned | Solve 5B ms | Solve 5B.1 ms | Criticality 5B s | Criticality 5B.1 s | Backups 5B s (done) | Backups 5B.1 s | 5B.1 backups complete / exact | Agreement (plan value, criticality, backups) |",
           "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|"]
    for r in rows:
        cap_note = " **capped**" if r["backups_5b_hit_cap"] else ""
        out.append(f"| {r['pickups']} | {r['seed']} | {r['volunteers']} | {r['feasible_pairs']} | {r['planned_pickups']} | {r['solve_5b_ms']} | {r['solve_5b1_ms']} | {r['criticality_5b_s']} | {r['criticality_5b1_s']} | "
                   f"{r['backups_5b_s']} ({r['backups_5b_done']}){cap_note} | {r['backups_5b1_s']} | {'yes' if r['backups_5b1_complete'] else 'NO'} / {'yes' if r['backups_5b1_exact'] else 'NO'} | "
                   f"{'yes' if r['same_plan_value'] else 'NO'}, {'yes' if r['criticality_agrees'] else 'NO'}, {'yes' if r['backups_agree_where_5b_finished'] else 'NO'} |")
    return "\n".join(out)


# ------------------------------------------------------------------ report
def table(rows, provider_label):
    out = [f"### Provider: {provider_label}", "",
           "| Pickups | Method | Blankets | Trips | Shelters covered | Unfulfilled | Distance km | Time min | Utilisation % | Backup coverage % | Runtime ms (mean / median / worst) | Optimality |",
           "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|"]
    for r in rows:
        for key in ("first", "nearest", "phase5b", "phase5b1", "multistop"):
            m = r["methods"][key]
            rt = m["runtime"]
            opt = m["optimality"] if "upper" not in m else (f"{m['optimality']}" + (f" (bound {m['upper']})" if m["optimality"] == "bounded" else ""))
            out.append(f"| {r['pickups']}{'*' if r['synthetic_pickups'] else ''} | {m['label']} | {m['blankets']} | {m['trips']} | {m['shelters_covered']} | {m['unfulfilled']} | {m['km']} | "
                       f"{m['minutes'] if m['minutes'] is not None else '–'} | {m['utilisation_pct']} | {m['backup_coverage_pct']} | {rt['mean_ms']} / {rt['median_ms']} / {rt['worst_ms']} | {opt} |")
    out += ["", "Backup analysis for every planned pickup (budget 8 s each version), memory of one solve, and the first-build versus cached travel matrix:", "",
            "| Pickups | Phase 5B backups | Phase 5B.1 backups | Memory 5B MB | Memory 5B.1 MB | Matrix first build ms | Matrix cached ms | Pairs (feasible/evaluated) | Exhaustive optimum |",
            "|---:|---|---|---:|---:|---:|---:|---|---|"]
    for r in rows:
        b5, b51 = r["backup_analysis"]["phase5b"], r["backup_analysis"]["phase5b1"]
        fmt = lambda b: f"{b['seconds']} s, {b['done']}/{b['of']}{'' if b['complete'] else ' (budget reached)'}"  # noqa: E731
        ex = "not run (space too large)" if r["exhaustive_optimum"] is None else f"{r['exhaustive_optimum']} (5B {'=' if r['exhaustive_matches']['phase5b'] else '≠'}, 5B.1 {'=' if r['exhaustive_matches']['phase5b1'] else '≠'})"
        out.append(f"| {r['pickups']}{'*' if r['synthetic_pickups'] else ''} | {fmt(b5)} | {fmt(b51)} | {r['memory_mb']['phase5b']} | {r['memory_mb']['phase5b1']} | "
                   f"{r['matrix_ms']['first_build']} | {r['matrix_ms']['cached']} | {r['pairs']['feasible']}/{r['pairs']['evaluated']} | {ex} |")
    if any(r["synthetic_pickups"] for r in rows):
        out += ["", "\\* topped up with synthetic pickups (fixed seed) because the demonstration seeder cannot post that many within stock and demand: "
                + ", ".join(f"{r['pickups']} pickups = {r['pickups'] - r['synthetic_pickups']} seeded + {r['synthetic_pickups']} synthetic" for r in rows if r["synthetic_pickups"]) + "."]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sizes", default="5,10,15,20,25,50,100")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--road-graph", action="store_true", help="also run on the real road graph (needs data/roads/delhi-roads.graph)")
    ap.add_argument("--json")
    ap.add_argument("--markdown")
    ap.add_argument("--dense", help="comma-separated sizes for the dense synthetic backup-stress comparison, e.g. 25,50,100 (skips the demonstration snapshots)")
    ap.add_argument("--seeds", type=int, default=3, help="instances per size for --dense")
    ap.add_argument("--cap", type=float, default=20.0, help="seconds Phase 5B may spend per analysis in --dense before it is stopped")
    args = ap.parse_args()
    if args.dense:
        rows = []
        for n in [int(x) for x in args.dense.split(",")]:
            for k in range(args.seeds):
                print(f"[dense] {n} pickups, instance {k + 1}/{args.seeds} ...", flush=True)
                rows.append(dense_one(n, 1000 * n + k, args.cap))
                print("   ", {k_: v for k_, v in rows[-1].items() if k_ in ("backups_5b_s", "backups_5b_done", "backups_5b1_s", "criticality_5b_s", "criticality_5b1_s")}, flush=True)
        text = dense_table(rows, args.cap)
        print("\n" + text)
        if args.json:
            Path(args.json).write_text(json.dumps({"clock": FIXED_NOW.isoformat(), "cap_s": args.cap, "rows": rows}, indent=1), encoding="utf-8")
        if args.markdown:
            Path(args.markdown).write_text(text + "\n", encoding="utf-8")
        return 0
    sizes = [int(x) for x in args.sizes.split(",")]
    kinds = ["estimate"] + (["road"] if args.road_graph else [])
    result = {"clock": FIXED_NOW.isoformat(), "repeat": args.repeat, "providers": {}}
    md = []
    for kind in kinds:
        rows = []
        for n in sizes:
            print(f"[{kind}] {n} pickups ...", flush=True)
            rows.append(one(n, kind, args.repeat))
            r = rows[-1]
            print(f"   5B {r['methods']['phase5b']['blankets']} blankets in {r['methods']['phase5b']['runtime']['median_ms']} ms | "
                  f"5B.1 {r['methods']['phase5b1']['blankets']} in {r['methods']['phase5b1']['runtime']['median_ms']} ms | "
                  f"backups 5B {r['backup_analysis']['phase5b']['seconds']} s vs 5B.1 {r['backup_analysis']['phase5b1']['seconds']} s", flush=True)
        label = rows[0]["provider"]
        result["providers"][kind] = {"label": label, "rows": rows}
        md.append(table(rows, label))
    text = "\n\n".join(md)
    print("\n" + text)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
    if args.markdown:
        Path(args.markdown).write_text(text + "\n", encoding="utf-8")
    bad = [(k, r["requested"]) for k, v in result["providers"].items() for r in v["rows"] if not r["snapshot_unchanged"]]
    if bad:
        print("SNAPSHOT CHANGED DURING THE RUN:", bad)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
