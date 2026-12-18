"""Timing of the Phase 4 optimiser on ABSTRACT instances (seeded, in memory).

    py -3.12 -X utf8 tools\\benchmark_optimiser.py

These instances are not operational data and say nothing about real stock. They
only measure how solve time grows with size on this machine. For each size it
times one `solve` and one full `_core` (base + one removal per volunteer + backup
forced solves), and reports whether the optimum was proven within the limits.
"""

import random
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import optimise  # noqa: E402
from plan import IST  # noqa: E402

T0 = datetime(2026, 12, 17, 18, 0, tzinfo=IST)


def instance(rng, n, tight):
    hubs = {f"h{i}": 0 for i in range(max(1, n // 6))}
    sites = {f"s{i}": 0 for i in range(max(1, n // 5))}
    pk, elig, total = {}, {}, 0
    vols = [f"V{i:03d}" for i in range(n)]
    for i in range(n):
        q = rng.randint(5, 30)
        h, s = rng.choice(sorted(hubs)), rng.choice(sorted(sites))
        by = (T0 + timedelta(hours=rng.randint(1, 8))).isoformat(timespec="seconds")
        pk[f"p{i:03d}"] = {"hub": h, "site": s, "qty": q, "by": by, "deliver": by}
        elig[f"p{i:03d}"] = sorted(rng.sample(vols, min(3, n)))
        total += q
    for k in hubs:
        hubs[k] = int(total / len(hubs) * (0.6 if tight else 1.5))
    for k in sites:
        sites[k] = int(total / len(sites) * (0.6 if tight else 1.5))
    return {"hubs": hubs, "sites": sites, "pickups": pk, "elig": elig, "rides": {}}


def main():
    rng = random.Random(1)
    print(f"{'pickups':>7} {'stock':>6} {'solve s':>8} {'nodes':>8} {'full analysis s':>16} {'solves':>7} {'comps':>5} {'inferred':>8} {'memo hits':>9} proven")
    for n in (5, 10, 20, 30, 40, 60):
        for tight in (False, True):
            P = instance(rng, n, tight)
            t = time.monotonic()
            sol = optimise.solve(P)
            solve_s = time.monotonic() - t
            optimise.clear_cache()
            t = time.monotonic()
            core, _ = optimise._core(P, optimise.DEFAULTS)
            full = time.monotonic() - t
            print(f"{n:>7} {'tight' if tight else 'ample':>6} {solve_s:>8.3f} {sol['nodes']:>8} {full:>16.3f} {core['solves']:>7} "
                  f"{core['components']:>5} {core['saved']['inferred_unused']:>8} {core['saved']['memo_hits']:>9} "
                  f"{'yes' if core['exact'] else 'NO (limit hit)'}")


if __name__ == "__main__":
    main()
