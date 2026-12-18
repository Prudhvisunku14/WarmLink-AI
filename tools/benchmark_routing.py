"""Phase 5B benchmark: three allocation methods and the geographical optimiser's running time, on SIMULATED instances.

Every instance is generated in memory from a seed: random positions in Delhi, random vehicles, loads, deadlines and distance
limits. No stored record is read and nothing is written except the optional --json report. The figures describe this code on
these synthetic instances and this machine. They are not operational results.

usage:  py -3.12 -X utf8 -B tools\\benchmark_routing.py [--sizes 5,10,12,15,20,25,50,100] [--seeds 20] [--json PATH]
"""

import argparse
import json
import platform
import random
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import geo_optimise as go  # noqa: E402
import route_provider as rp  # noqa: E402
import travel_matrix  # noqa: E402

NOW = datetime(2026, 12, 18, 18, 0, tzinfo=rp.IST)
VEHICLES = (("bicycle", 5), ("two_wheeler", 8), ("auto_rickshaw", 25), ("car", 40), ("van", 100), ("truck", 200))
MAX_KM = {"bicycle": 8, "two_wheeler": 20, "auto_rickshaw": 25, "car": 35, "van": 45, "truck": 50}


def iso(**delta):
    return (NOW + timedelta(**delta)).isoformat(timespec="seconds")


def point(rng):
    return {"lat": round(rng.uniform(28.50, 28.76), 5), "lon": round(rng.uniform(77.03, 77.32), 5), "state": "simulated"}


def instance(pickups, seed):
    """`pickups` open pickups and about 1.6 volunteers per pickup. As on the real board, pickups are posted within stock and demand."""
    rng = random.Random(seed)
    hubs, sites, rows = {}, {}, {}
    for i in range(max(2, pickups // 2)):
        hubs[f"h{i}"] = {"name": f"Hub {i}", "free": 0, "issue": None, "until": iso(days=3), "loc": point(rng), "area": "", "window": ""}
    for i in range(max(2, pickups)):
        sites[f"s{i}"] = {"name": f"Shelter {i}", "code": str(i), "free": 0, "issue": None, "until": iso(days=3), "loc": point(rng), "area": "",
                          "urgency": rng.choice(("normal", "normal", "high", "critical"))}
    for i in range(pickups):
        h, s = rng.choice(sorted(hubs)), rng.choice(sorted(sites))
        qty = rng.choice((5, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60))
        hubs[h]["free"] += qty
        sites[s]["free"] += qty
        by = rng.uniform(1.5, 7)
        rows[f"PK-{i:03d}"] = {"hub": h, "site": s, "qty": qty, "status": "open", "rev": 0, "by": iso(hours=by), "deliver": iso(hours=by + rng.uniform(1, 5))}
    volunteers = {}
    for i in range(int(pickups * 1.6) + 2):
        kind, top = rng.choices(VEHICLES, weights=(1, 4, 4, 5, 4, 2))[0]
        volunteers[f"v{i:03d}"] = {"capacity": rng.randint(max(2, top // 2), top), "from": iso(hours=-1), "until": iso(hours=rng.uniform(5, 14)), "busy": False,
                                   "vehicle": kind, "account": "simulated", "loc": point(rng), "loc_expired": False,
                                   "max_km": MAX_KM[kind] if rng.random() < .7 else None, "area": ""}
    return {"now": iso(), "revision": 1, "hubs": hubs, "sites": sites, "pickups": rows, "volunteers": volunteers, "rides": {}, "trips": {}, "blocked": []}


def one(size, seed, provider):
    snap = instance(size, seed)
    travel_matrix.clear()
    t0 = time.perf_counter()
    M = travel_matrix.matrix(snap, provider)
    t1 = time.perf_counter()
    G = go.problem(snap, M)
    res = go.solve(G)
    t2 = time.perf_counter()
    crit = go.criticality(snap, G, M, res)
    t3 = time.perf_counter()
    checked = timeouts = 0
    deadline = t3 + 8.0
    for pid in res["assign"]:
        b = go.backups(snap, G, M, res, pid, budget_seconds=max(0.0, deadline - time.perf_counter()))
        timeouts += sum(1 for o in b["options"] if o["status"] == "timeout")
        checked += 1
    t4 = time.perf_counter()
    return {"size": size, "seed": seed, "volunteers": len(snap["volunteers"]), "pairs": size * len(snap["volunteers"]),
            "feasible_pairs": sum(len(x) for x in G["pairs"].values()),
            "matrix_s": t1 - t0, "solve_s": t2 - t1, "criticality_s": t3 - t2, "backups_s": t4 - t3,
            "solve_proven": res["exact"], "criticality_proven": crit["exact"], "backups_complete": timeouts == 0, "backup_timeouts": timeouts,
            "methods": go.compare(snap, G, M)}


def summarise(runs):
    out = []
    for size in sorted({r["size"] for r in runs}):
        rs = [r for r in runs if r["size"] == size]
        med = lambda k: statistics.median(r[k] for r in rs)  # noqa: E731
        row = {"pickups": size, "volunteers": rs[0]["volunteers"], "seeds": len(rs),
               "matrix_s": med("matrix_s"), "solve_s": med("solve_s"), "solve_worst_s": max(r["solve_s"] for r in rs),
               "criticality_s": med("criticality_s"), "criticality_worst_s": max(r["criticality_s"] for r in rs),
               "backups_s": med("backups_s"), "backups_worst_s": max(r["backups_s"] for r in rs),
               "solve_proven": sum(r["solve_proven"] for r in rs), "criticality_proven": sum(r["criticality_proven"] for r in rs),
               "backups_complete": sum(r["backups_complete"] for r in rs), "methods": {}}
        for i, (key, label) in enumerate(go.ALGORITHMS):
            ms = [r["methods"][i] for r in rs]
            mean = lambda k: statistics.mean(x[k] for x in ms if x[k] is not None) if any(x[k] is not None for x in ms) else None  # noqa: E731
            row["methods"][key] = {"label": label, **{k: mean(k) for k in ("blankets", "urgent", "covered", "unfulfilled", "km", "minutes", "km_per_100",
                                                                               "utilisation_pct", "backup_coverage_pct", "deadline_violations", "runtime_ms")}}
        out.append(row)
    return out


def show(summary):
    print("\nRunning time, median (worst) in seconds, and how many instances finished completely")
    print(f"{'pickups':>7} {'vols':>5} {'routes':>7} {'optimise':>15} {'proven':>7} {'criticality':>15} {'proven':>7} {'all backups':>15} {'complete':>9}")
    for r in summary:
        n = r["seeds"]
        f = lambda a, b: f"{a:6.2f} ({b:5.2f})"  # noqa: E731
        print(f"{r['pickups']:>7} {r['volunteers']:>5} {r['matrix_s']:>7.2f} {f(r['solve_s'], r['solve_worst_s']):>15} {r['solve_proven']:>4}/{n:<2} "
              f"{f(r['criticality_s'], r['criticality_worst_s']):>15} {r['criticality_proven']:>4}/{n:<2} {f(r['backups_s'], r['backups_worst_s']):>15} {r['backups_complete']:>6}/{n:<2}")
    print("\nAllocation methods, mean over the seeds (simulated instances)")
    print(f"{'pickups':>7}  {'method':<38} {'blankets':>9} {'covered':>8} {'km/100':>7} {'minutes':>8} {'used%':>6} {'backup%':>8}")
    for r in summary:
        for m in r["methods"].values():
            g = lambda k, d=0: "-" if m[k] is None else f"{m[k]:.{d}f}"  # noqa: E731
            print(f"{r['pickups']:>7}  {m['label']:<38} {g('blankets'):>9} {g('covered', 1):>8} {g('km_per_100', 1):>7} {g('minutes'):>8} {g('utilisation_pct'):>6} {g('backup_coverage_pct'):>8}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sizes", default="5,10,12,15,20,25,50,100")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--json")
    a = ap.parse_args()
    provider = rp.SimulatedProvider()
    runs = []
    for size in [int(x) for x in a.sizes.split(",")]:
        t = time.perf_counter()
        seeds = a.seeds if size <= 25 else max(3, a.seeds // 4)
        for s in range(seeds):
            runs.append(one(size, 1000 * size + s, provider))
        print(f"{size} pickups x {seeds} seeds: {time.perf_counter() - t:.1f} s", flush=True)
    summary = summarise(runs)
    show(summary)
    if a.json:
        Path(a.json).write_text(json.dumps({"machine": {"python": platform.python_version(), "system": platform.platform(), "processor": platform.processor()},
                                            "simulated": True, "summary": summary}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
