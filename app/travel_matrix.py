"""Phase 5B: a frozen snapshot of everything routing needs, and the travel/eligibility matrix computed from it.

`snapshot` is the only function here that reads stored records, and it reads once. The result is a plain dict, so
the optimiser, the criticality re-solves and the what-if simulator all work on the same frozen facts, and the
simulator can change a copy without any way of reaching the database.

`matrix` evaluates every (open pickup, registered volunteer) pair once. It is cached on a digest of the snapshot and
the provider, so withdrawing a volunteer or re-solving a scenario never recomputes a route.
"""

import copy
import hashlib
import json
import threading
import time
from collections import OrderedDict

import plan
import routing
from plan import view

URGENT = ("high", "critical")


def _point(row):
    return None if not row or row.get("state") == "unavailable" or row.get("lat") is None else {"lat": row["lat"], "lon": row["lon"], "state": row["state"]}


def snapshot(doc, demand=None, now=None, profile_of=None, account_of=None):
    """Freeze one board revision, one moment and the recorded locations into a plain dict."""
    now = (now or plan.current()).replace(second=0, microsecond=0)
    v = view(copy.deepcopy(doc), now)
    iso = now.isoformat(timespec="seconds")
    coords = demand.coords() if demand else {}
    locs = demand.locations() if demand else {}
    profile = profile_of or (lambda kind, key: None)
    account = account_of or (lambda code: "unlinked")

    def place_of(key):
        if key in coords:
            c = coords[key]
            return {"lat": c["lat"], "lon": c["lon"], "state": "verified"}, {}
        row = locs.get(key)
        return _point(row), (row or {}).get("extra") or {}

    urgency = {}
    if demand:
        for r in demand.requests(("verified",)):
            ver = r["verification"] or {}
            if ver.get("site_key"):
                urgency[ver["site_key"]] = ver.get("urgency") or r["urgency"]

    hubs = {}
    for k, h in v["hubs"].items():
        loc, extra = place_of("hub:" + k)
        prof = profile("hub", k) or {}
        hubs[k] = {"name": h["name"], "free": h["free"], "issue": h["issue"], "until": h["until"], "loc": loc,
                   "area": h.get("area") or extra.get("area") or prof.get("collection_area") or "",
                   "window": prof.get("collection_window") or ""}
    sites = {}
    for k, s in v["sites"].items():
        code = (s.get("ref") or {}).get("code")
        loc, extra = place_of(f"shelter:{code}") if code else (None, {})
        sites[k] = {"name": s["name"], "code": code, "free": s["free"], "issue": s["issue"], "until": s["until"], "loc": loc,
                    "area": extra.get("area") or extra.get("locality") or "", "urgency": urgency.get(k, "")}
    pickups = {}
    for pid, p in v["pickups"].items():
        if p["status"] == "open" and not p["lapsed"]:
            pickups[pid] = {"hub": p["hub"], "site": p["site"], "qty": p["quantity"], "by": p["pickup_by"], "deliver": p["deliver_by"],
                            "status": "open", "rev": p.get("rev", 0)}
    volunteers = {}
    for code, a in v["volunteers"].items():
        row = locs.get("volunteer:" + code)
        extra = (row or {}).get("extra") or {}
        expired = bool(row and extra.get("until") and extra["until"] <= iso)
        prof = profile("volunteer", code) or {}
        volunteers[code] = {"capacity": a["capacity"], "from": a["from"], "until": a["until"], "busy": code in v["trips"],
                            "vehicle": prof.get("vehicle_type") or "", "account": account(code),
                            "loc": _point(row), "loc_expired": expired, "max_km": extra.get("max_km"), "area": extra.get("area") or ""}
    rides = {c: {"hub": r["hub"], "site": r["site"], "quantity": r["quantity"], "depart": r["depart"], "arrival": r["arrival"]}
             for c, r in v["rides"].items() if not r["issue"] and c not in v["trips"]}
    trips = {c: {"id": t.get("id"), "pickup": t.get("pickup"), "hub": t["hub"], "site": t["site"], "qty": t["qty"], "state": t["state"],
                 "status": t.get("status")} for c, t in v["trips"].items()}
    return {"now": iso, "revision": v["version"], "hubs": hubs, "sites": sites, "pickups": pickups, "volunteers": volunteers,
            "rides": rides, "trips": trips, "blocked": []}


def digest(snap, provider):
    blob = json.dumps([snap, provider.identity()], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


LAST = {}  # timing of the most recent uncached matrix build, for the API's honest performance report
_CACHE = OrderedDict()
_LOCK = threading.Lock()
CACHE_SIZE = 12


def matrix(snap, provider, model=None):
    """{pickup id: {volunteer code: evaluation}} for every open pickup and registered volunteer."""
    key = digest(snap, provider)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    t0 = time.perf_counter()
    if provider.expensive:
        # one batched pass for every leg that could change an answer; the per-pair evaluation below then only reads the cache
        legs = []
        for pid in sorted(snap["pickups"]):
            p = snap["pickups"][pid]
            h, s = (snap["hubs"].get(p["hub"]) or {}).get("loc"), (snap["sites"].get(p["site"]) or {}).get("loc")
            for code in sorted(snap["volunteers"]):
                if routing.worth_routing(snap, pid, code, provider, model):
                    v = snap["volunteers"][code]
                    legs += [(v["loc"], h, v["vehicle"]), (h, s, v["vehicle"])]
        provider.prepare(legs)
        LAST["legs"], LAST["prepare_s"] = len(legs), round(time.perf_counter() - t0, 3)
    out = {pid: {code: routing.evaluate(snap, pid, code, provider, model) for code in sorted(snap["volunteers"])}
           for pid in sorted(snap["pickups"])}
    LAST["matrix_s"] = round(time.perf_counter() - t0, 3)
    if getattr(provider, "kind", "") == "road" and any(leg["status"] != "ok" for row in out.values() for e in row.values() for leg in e["legs"]):
        return out  # an engine outage must not be remembered
    with _LOCK:
        _CACHE[key] = out
        while len(_CACHE) > CACHE_SIZE:
            _CACHE.popitem(last=False)
    return out


def clear():
    with _LOCK:
        _CACHE.clear()
