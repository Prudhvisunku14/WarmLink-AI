"""Check WarmLink's own road graph against an independent engine, and against geometry.

    py -3.12 -X utf8 -B tools/verify_roadgraph.py [--pairs 200] [--seed 11] [--osrm http://127.0.0.1:5001] [--json out.json]

Always (needs only data/roads/delhi-roads.graph):
  * the road distance is never shorter than the straight line between the same two points (a violation would mean a wrong graph);
  * the distance from A to B is a finite number whenever the graph connects them; the share of pairs it could not connect is reported;
  * a bicycle's route is compared with a car's over the same pair (profile restrictions themselves are proved by brute force in tests/test_roads_traffic.py).
When a loopback OSRM engine is given and reachable (car profile):
  * the ratio graph distance / OSRM distance and graph minutes / OSRM minutes over the same random pairs: median, 10th and 90th percentile.
    Distance is compared as a road length. Minutes are NOT expected to match: WarmLink estimates a duration from road-class speeds, OSRM from its own.
If OSRM is not running this part is reported as PENDING (an external dependency), never as passed.

Random points are drawn inside the area the graph covers, at a fixed seed. The points are not real people or places.
"""

import argparse
import json
import random
import statistics
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import geo  # noqa: E402
import roadgraph  # noqa: E402
import route_provider as rp  # noqa: E402

BOX = (28.52, 28.74, 77.08, 77.32)   # inside the Delhi extract


def points(n, seed):
    rng = random.Random(seed)
    return [({"lat": rng.uniform(BOX[0], BOX[1]), "lon": rng.uniform(BOX[2], BOX[3]), "state": "simulated"},
             {"lat": rng.uniform(BOX[0], BOX[1]), "lon": rng.uniform(BOX[2], BOX[3]), "state": "simulated"}) for _ in range(n)]


def quantiles(xs):
    xs = sorted(xs)
    pick = lambda q: xs[min(len(xs) - 1, int(q * len(xs)))]  # noqa: E731
    return {"n": len(xs), "p10": round(pick(0.10), 3), "median": round(statistics.median(xs), 3), "p90": round(pick(0.90), 3)}


def osrm_up(url):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        opener.open(f"{url}/route/v1/driving/77.2090,28.6139;77.2295,28.6129?overview=false", timeout=3).read()
        return True
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pairs", type=int, default=200)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--osrm", default="http://127.0.0.1:5001")
    ap.add_argument("--json")
    a = ap.parse_args()
    provider = roadgraph.load_provider()
    if provider is None:
        print("No road graph found. Run  py -3.12 tools/setup_road_network.py  first. Nothing was verified.")
        return 2
    pairs = points(a.pairs, a.seed)
    out = {"pairs": a.pairs, "seed": a.seed, "graph": str(roadgraph.default_path().name), "checks": {}}

    routed, shorter, unconnected = [], 0, 0
    for p, q in pairs:
        r = provider.route(p, q, "car")
        if r["status"] != "ok":
            unconnected += 1
            continue
        straight = geo.km((p["lat"], p["lon"]), (q["lat"], q["lon"]))
        if r["km"] + 0.02 < straight:
            shorter += 1
        routed.append((p, q, r, straight))
    out["checks"]["car_routes_found"] = {"found": len(routed), "not_connected": unconnected}
    out["checks"]["road_never_shorter_than_straight_line"] = {"violations": shorter, "of": len(routed), "passed": shorter == 0}
    detour = [r["km"] / s for _, _, r, s in routed if s > 0.2]
    out["checks"]["detour_factor_road_over_straight"] = quantiles(detour) if detour else None

    bike_vs_car = []
    for p, q, r, s in routed[:60]:
        b = provider.route(p, q, "bicycle")
        if b["status"] == "ok":
            bike_vs_car.append(b["km"] / r["km"])
    out["checks"]["bicycle_over_car_distance"] = quantiles(bike_vs_car) if bike_vs_car else None

    if osrm_up(a.osrm):
        engine = rp.OsrmProvider(a.osrm, timeout=5.0)
        dist, mins, both = [], [], 0
        for p, q, r, s in routed:
            o = engine.route(p, q, "car")
            if o["status"] != "ok" or not o["km"]:
                continue
            both += 1
            dist.append(r["km"] / o["km"])
            if o["minutes"]:
                mins.append(r["minutes"] / o["minutes"])
        out["checks"]["against_osrm_car"] = {"status": "compared", "pairs_both_routed": both, "distance_ratio_graph_over_osrm": quantiles(dist) if dist else None,
                                             "minutes_ratio_graph_over_osrm": quantiles(mins) if mins else None,
                                             "note": "distance should be close to 1; minutes differ because WarmLink estimates a duration from road-class speeds"}
    else:
        out["checks"]["against_osrm_car"] = {"status": "PENDING: no OSRM engine reachable at " + a.osrm + " (external dependency; start one with tools/osrm_docker.py)"}

    print(json.dumps(out, indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1), encoding="utf-8")
    ok = out["checks"]["road_never_shorter_than_straight_line"]["passed"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
