"""Phase 5B.1: multi-stop trips. DERIVED, READ-ONLY (the plan); the commands that act on it are in app/plan.py.

One volunteer collects several loads at ONE collection point and delivers them to several shelters in one trip. This is a small
vehicle-routing problem with time windows (VRPTW): one depot (the collection point), a capacity, a deadline at every shelter, a collection
deadline, an opening window, a shift end and a distance limit.

Method (docs/multi-stop-optimisation.md)
  order      For a fixed set of stops the best delivery order is found EXACTLY by trying every order when there are at most six stops
             (720 orders), and by cheapest insertion followed by 2-opt beyond that. The score of an order is lexicographic: finish earliest,
             then shortest distance. An order is feasible only if every deadline, the shift, the distance limit and the capacity hold.
  grouping   Start from the optimal single-delivery plan of app/geo_optimise.py (proven optimal where it says so), then
               1. COVER: a pickup the single plan could not place is inserted into an existing journey at the same collection point
                  if the combined trip is feasible (cheapest added distance first, largest load first);
               2. CONSOLIDATE: two journeys from the same collection point become one when one of the two volunteers can carry both
                  without breaking any rule and the combined distance is not longer, which frees a volunteer.
             Both are local search over feasible plans, so the result is never worse in blankets than the single-delivery plan and never
             breaks a constraint. They are heuristics: the result is feasible, not claimed optimal, and is reported as such.

Timing assumptions are the same as for a single delivery (routing.journey), plus one: loading n loads takes loading_min for the first and half
of that for each additional load (configurable assumption, not a measurement). Handover at each shelter takes handover_min.

Out of scope in this version (documented, not hidden): several collection points in one trip. They need the extra proof that stock, timing and
custody stay correct at each pickup; every journey here has exactly one.
"""

from datetime import timedelta
from itertools import permutations

import routing

MAX_STOPS = 6
MAX_PLAN_STOPS = 4  # the planner proposes trips of at most this many stops; an officer may assign up to MAX_STOPS
EXACT_UP_TO = 6


def loading_minutes(model, n):
    return int(round(model.loading_min * (1 + 0.5 * (n - 1))))


def _legs(snap, code, pids, provider):
    """Every leg the orders of this trip can use, asked once: start->collection point, collection point->each shelter, shelter->shelter."""
    v = snap["volunteers"][code]
    p0 = snap["pickups"][pids[0]]
    hub = snap["hubs"].get(p0["hub"]) or {}
    sites = {pid: (snap["sites"].get(snap["pickups"][pid]["site"]) or {}) for pid in pids}
    veh = v.get("vehicle") or None
    ok = v.get("loc") and not v.get("loc_expired")
    table = {("start", "hub"): provider.route(v["loc"] if ok else None, hub.get("loc"), veh)}
    for a in pids:
        table[("hub", a)] = provider.route(hub.get("loc"), sites[a].get("loc"), veh)
        for b in pids:
            if a != b:
                table[(a, b)] = provider.route(sites[a].get("loc"), sites[b].get("loc"), veh)
    return table


def timeline(snap, code, pids, order, provider, model, legs=None):
    """Exact times for volunteer `code` carrying `pids` in delivery order `order`. A dict with `status` feasible / needs_verification /
    rejected, structured `reasons` and `verify`, and the stops with their arrival, completion, deadline and margin."""
    now = routing.parse_time(snap["now"])
    v = snap["volunteers"][code]
    pk = snap["pickups"]
    H = snap["hubs"].get(pk[pids[0]]["hub"]) or {}
    bad, ask = [], []
    r = lambda c, d: routing._reason(c, d)  # noqa: E731
    veh = v.get("vehicle") or None
    load = sum(pk[p]["qty"] for p in pids)
    per_site = {}
    for p in pids:
        per_site[pk[p]["site"]] = per_site.get(pk[p]["site"], 0) + pk[p]["qty"]

    # rules that need no route, applied to the trip as a whole
    if len({pk[p]["hub"] for p in pids}) != 1:
        bad.append(r("pickup_not_open", "Every stop of one trip must be collected at the same collection point."))
    for p in pids:
        c = routing.static_checks(snap, p, code)
        for x in c["bad"]:
            if x["code"] in ("insufficient_capacity", "vehicle_unsuitable", "insufficient_stock", "requirement_allocated"):
                continue  # judged on the combined load below
            if x["code"] not in {y["code"] for y in bad}:
                bad.append(x)
        for x in c["ask"]:
            if x["code"] not in {y["code"] for y in ask}:
                ask.append(x)
    if H and not H.get("unavailable") and not H.get("issue") and H.get("free", 0) < load:
        bad.append(r("insufficient_stock", f"{H['free']} blankets are unreserved and the trip needs {load}."))
    for s, q in per_site.items():
        S = snap["sites"].get(s) or {}
        if S and not S.get("issue") and S.get("free", 0) < q:
            bad.append(r("requirement_allocated", f"{S['free']} blankets of the requirement at {S.get('name', s)} are uncommitted and the trip carries {q} there."))
    if v["capacity"] < load:
        bad.append(r("insufficient_capacity", f"Carries {v['capacity']} blankets; the trip is {load} and the loads cannot be split."))
    if veh is not None and load > routing.VEHICLE_MAX_LOAD.get(veh, 10 ** 9):
        bad.append(r("vehicle_unsuitable", f"This vehicle type is treated as carrying at most {routing.VEHICLE_MAX_LOAD[veh]} blankets; the trip is {load}."))

    legs = legs or _legs(snap, code, pids, provider)
    chain = [("start", "hub"), ("hub", order[0])] + [(order[i], order[i + 1]) for i in range(len(order) - 1)]
    used = [legs[k] for k in chain]
    for leg, k in zip(used, chain):
        if leg["status"] != "ok":
            ask.append(r("route_unavailable", f"No route for a leg of this trip: {leg['detail']}"))
            break
    out = {"volunteer": code, "pickups": list(pids), "order": list(order), "load": load, "capacity": v["capacity"], "spare": v["capacity"] - load,
           "hub": pk[pids[0]]["hub"], "reasons": bad, "verify": ask, "stops": [], "km": None, "minutes": None, "finish": None, "status": routing.REJECTED if bad else routing.VERIFY}
    if any(leg["status"] != "ok" for leg in used):
        return out
    if any(leg["minutes"] is None for leg in used):
        out["verify"] = ask + [r("travel_time_unverified", "No routing engine is configured, so arrival times cannot be estimated.")]
        out["status"] = routing.REJECTED if bad else routing.VERIFY
        return out

    avail_from = v.get("from")
    ready = max(now, routing.parse_time(avail_from)) if avail_from else now
    arrive = ready + timedelta(minutes=used[0]["minutes"])
    window = routing.parse_window(H.get("window"))
    start = routing.collection_start(arrive, window, loading_minutes(model, len(pids)))
    if start is None:
        bad.append(r("collection_deadline", "The collection point's opening hours are shorter than the loading time."))
        out["status"] = routing.REJECTED
        return out
    loaded = start + timedelta(minutes=loading_minutes(model, len(pids)))
    first_by = min(routing.parse_time(pk[p]["by"]) for p in pids)
    if loaded > first_by:
        bad.append(r("collection_deadline", f"Loading would finish {routing.clock_label(loaded)}; the earliest collection deadline is {routing.clock_label(first_by)} IST."))
    clock, km, stops = loaded, used[0]["km"] + 0.0, []
    for i, (pid, leg) in enumerate(zip(order, used[1:])):
        clock = clock + timedelta(minutes=leg["minutes"])
        at = clock
        clock = clock + timedelta(minutes=model.handover_min)
        km += leg["km"] or 0.0
        deadline = routing.parse_time(pk[pid]["deliver"])
        S = snap["sites"].get(pk[pid]["site"]) or {}
        margin = int((deadline - clock).total_seconds() // 60)
        stops.append({"seq": i + 1, "pickup": pid, "site": pk[pid]["site"], "site_name": S.get("name", pk[pid]["site"]), "qty": pk[pid]["qty"],
                      "leg_km": round(leg["km"] or 0.0, 2), "leg_min": leg["minutes"], "arrive": routing.iso(at), "complete": routing.iso(clock),
                      "deadline": pk[pid]["deliver"], "margin_min": margin, "kind": leg["kind"], "label": leg["label"],
                      "loc": S.get("loc")})
        if margin < 0:
            bad.append(r("delivery_deadline", f"Delivery to {S.get('name', pid)} would be complete {routing.clock_label(clock)}; it is due by {routing.clock_label(deadline)} IST."))
    until = v.get("until")
    if until and routing.parse_time(until) > now and clock > routing.parse_time(until):
        bad.append(r("shift_too_short", f"The trip would be complete {routing.clock_label(clock)}; the shift ends {routing.clock_label(routing.parse_time(until))} IST."))
    limit = v.get("max_km")
    if limit and km > limit:
        bad.append(r("distance_exceeds", f"The trip is {km:.1f} km; the volunteer's own limit is {limit:g} km."))
    elif limit and any(leg["kind"] == "straight_line" for leg in used):
        ask.append(r("distance_limit_unverified", f"The volunteer travels at most {limit:g} km and the road distance is not known."))
    out.update(stops=stops, km=round(km, 2), minutes=int(round((clock - ready).total_seconds() / 60)), finish=routing.iso(clock),
               supplier_arrival=routing.iso(arrive), collection_start=routing.iso(start), loaded=routing.iso(loaded), departure=routing.iso(ready),
               reasons=bad, verify=ask, status=routing.REJECTED if bad else routing.VERIFY if ask else routing.FEASIBLE)
    return out


def best_order(snap, code, pids, provider, model):
    """The best delivery order for this set of stops: the feasible one that finishes earliest, then is shortest. If none is feasible, the order
    with the fewest broken rules is returned with its reasons, so a refusal can say why."""
    legs = _legs(snap, code, pids, provider)
    if len(pids) <= EXACT_UP_TO:
        orders = permutations(sorted(pids))
    else:
        orders = [_insertion_order(snap, code, pids, legs)]
    best = None
    for order in orders:
        t = timeline(snap, code, pids, list(order), provider, model, legs)
        key = (t["status"] != routing.FEASIBLE, t["status"] == routing.REJECTED, len(t["reasons"]), t["finish"] or "9", t["km"] if t["km"] is not None else 1e9, list(order))
        if best is None or key < best[0]:
            best = (key, t)
    return best[1]


def _insertion_order(snap, code, pids, legs):
    """Cheapest insertion by distance, then 2-opt. Only used beyond six stops, where trying every order is no longer cheap."""
    def length(seq):
        total = (legs[("start", "hub")]["km"] or 0) + (legs[("hub", seq[0])]["km"] or 0)
        return total + sum((legs[(seq[i], seq[i + 1])]["km"] or 0) for i in range(len(seq) - 1))
    seq = [min(pids, key=lambda p: (legs[("hub", p)]["km"] or 0, p))]
    for p in sorted(pids, key=lambda p: (-snap["pickups"][p]["qty"], p)):
        if p in seq:
            continue
        seq = min((seq[:i] + [p] + seq[i:] for i in range(len(seq) + 1)), key=length)
    improved = True
    while improved:
        improved = False
        for i in range(len(seq) - 1):
            for j in range(i + 1, len(seq)):
                cand = seq[:i] + seq[i:j + 1][::-1] + seq[j + 1:]
                if length(cand) + 1e-9 < length(seq):
                    seq, improved = cand, True
    return seq


# ------------------------------------------------------------------ the plan
def _single_rows(snap, A, provider, model):
    """The optimal single-delivery plan as one-stop trips (with the exact timeline of each)."""
    M = A["matrix"]
    out = {}
    for pid, code in A["plan"]["assign"].items():
        out[code] = best_order(snap, code, [pid], provider, model)
    return out


def _total(rows):
    done = [r for r in rows if r["status"] == routing.FEASIBLE]
    return {"trips": len(done), "volunteers": len({r["volunteer"] for r in done}), "blankets": sum(r["load"] for r in done),
            "pickups": sum(len(r["pickups"]) for r in done), "km": round(sum(r["km"] or 0 for r in done), 1),
            "minutes": sum(r["minutes"] or 0 for r in done)}


def plan(snap, A, provider, model, max_stops=MAX_PLAN_STOPS):
    """Propose multi-stop trips on top of the optimal single-delivery plan (see the module docstring). Pure function of the snapshot."""
    singles = _single_rows(snap, A, provider, model)
    trips = {code: row for code, row in singles.items() if row["status"] == routing.FEASIBLE}
    covered = {p for r in trips.values() for p in r["pickups"]}
    open_ids = sorted(snap["pickups"])
    before = _total(list(trips.values()))
    added, merged = [], []

    # 1. COVER: place pickups the single plan left out into an existing trip at the same collection point.
    left = sorted((p for p in open_ids if p not in covered), key=lambda p: (-snap["pickups"][p]["qty"], p))
    for u in left:
        best = None
        for code, row in trips.items():
            if len(row["pickups"]) >= max_stops or snap["pickups"][u]["hub"] != row["hub"] or u in row["pickups"]:
                continue
            cand = best_order(snap, code, row["pickups"] + [u], provider, model)
            if cand["status"] != routing.FEASIBLE:
                continue
            extra = (cand["km"] or 0) - (row["km"] or 0)
            if best is None or (extra, code) < (best[0], best[1]):
                best = (extra, code, cand)
        if best:
            trips[best[1]] = best[2]
            covered.add(u)
            added.append({"pickup": u, "volunteer": best[1], "extra_km": round(best[0], 2)})

    # 2. CONSOLIDATE: one volunteer takes over a second trip from the same collection point when nothing breaks and the distance does not grow.
    changed = True
    while changed:
        changed = False
        codes = sorted(trips)
        for i, a in enumerate(codes):
            for b in codes[i + 1:]:
                ra, rb = trips.get(a), trips.get(b)
                if not ra or not rb or ra["hub"] != rb["hub"] or len(ra["pickups"]) + len(rb["pickups"]) > max_stops:
                    continue
                union = ra["pickups"] + rb["pickups"]
                options = []
                for keep in (a, b):
                    cand = best_order(snap, keep, union, provider, model)
                    if cand["status"] == routing.FEASIBLE and (cand["km"] or 0) <= (ra["km"] or 0) + (rb["km"] or 0) + 1e-9:
                        options.append(((cand["km"] or 0), keep, cand))
                if options:
                    km, keep, cand = min(options, key=lambda o: (o[0], o[1]))
                    freed = b if keep == a else a
                    trips[keep] = cand
                    del trips[freed]
                    merged.append({"kept": keep, "freed": freed, "pickups": union, "km_saved": round((ra["km"] or 0) + (rb["km"] or 0) - km, 2)})
                    changed = True
                    break
            if changed:
                break

    rows = sorted(trips.values(), key=lambda r: (r["finish"] or "9", r["volunteer"]))
    for r in rows:
        r["kind"] = "multi" if len(r["pickups"]) > 1 else "single"
        r["hub_name"] = (snap["hubs"].get(r["hub"]) or {}).get("name", r["hub"])
        r["vehicle"] = snap["volunteers"][r["volunteer"]].get("vehicle") or None
    after = _total(rows)
    freed_vols = sorted(set(before_code for before_code in singles if before_code not in trips))
    return {
        "trips": rows, "multi": [r for r in rows if r["kind"] == "multi"],
        "totals": {"single": before, "with_multi_stop": after,
                   "blankets_gained": after["blankets"] - before["blankets"], "trips_saved": before["trips"] - after["trips"],
                   "km_difference": round(after["km"] - before["km"], 1),
                   "volunteers_freed": freed_vols},
        "moves": {"covered": added, "consolidated": merged},
        "method": "single-delivery optimum, then cover and consolidate (local search); delivery order exact up to six stops",
        "max_stops": max_stops, "proven_optimal": False,
        "assumptions": {"loading": f"{model.loading_min} min for the first load plus half of that for each further load", "handover": f"{model.handover_min} min at each shelter",
                        "one_collection_point": True},
    }


def trip_legs(snap, row, provider):
    """The legs of a proposed trip in driving order (start, collection point, each shelter), with the provider's geometry for the map."""
    code, order = row["volunteer"], row["order"]
    legs = _legs(snap, code, order, provider)
    chain = [("start", "hub"), ("hub", order[0])] + [(order[i], order[i + 1]) for i in range(len(order) - 1)]
    return [legs[k] for k in chain]


def progress(snap, doc, journey, provider, model, now):
    """Where a confirmed trip stands and when each remaining stop is expected, from the recorded state alone (no live position is used).

    Before collection the volunteer is assumed to set out from their registered start; afterwards from the collection point, or from the
    last shelter served. Estimates carry the provider's own label, so a simulated or straight-line figure is never presented as a road time."""
    code = journey["driver"]
    hub = snap["hubs"].get(journey["hub"]) or {}
    vol = snap["volunteers"].get(code) or {}
    veh = vol.get("vehicle") or None
    live = [(k, t) for k, t in doc["trips"].items() if t.get("journey") == journey["id"]]
    live.sort(key=lambda kt: kt[1].get("seq", 1))
    done = [s for s in journey["stops"] if s["delivery"] not in {t["id"] for _, t in live}]
    collected = bool(live) and all(t["state"] != "reserved" for _, t in live)
    legs, rows, clock, km = [], [], routing.parse_time(snap["now"]), 0.0
    here = hub.get("loc")
    if live and not collected:
        ok = vol.get("loc") and not vol.get("loc_expired")
        first = provider.route(vol["loc"] if ok else None, hub.get("loc"), veh)
        legs.append(first)
        if first["minutes"] is not None:
            win = routing.parse_window(hub.get("window"))
            arrive = clock + timedelta(minutes=first["minutes"])
            start = routing.collection_start(arrive, win, loading_minutes(model, len(live)))
            clock = (start or arrive) + timedelta(minutes=loading_minutes(model, len(live)))
        else:
            clock = None
        km += first["km"] or 0.0
    elif live:
        picked = [routing.parse_time(t["picked"]) for _, t in live if t.get("picked")]
        clock = max(clock, max(picked)) if picked else clock
        if done:  # the volunteer has already served a shelter: continue from there
            last = done[-1]
            here = (snap["sites"].get(last["site"]) or {}).get("loc") or here
    for k, t in live:
        site = snap["sites"].get(t["site"]) or {}
        leg = provider.route(here, site.get("loc"), veh)
        legs.append(leg)
        eta = None
        if clock is not None and leg["minutes"] is not None:
            clock = clock + timedelta(minutes=leg["minutes"])
            eta = routing.iso(clock)
            deadline = routing.parse_time(t["arrival"])
            margin = int((deadline - clock).total_seconds() // 60)
            clock = clock + timedelta(minutes=model.handover_min)
        else:
            clock, margin = None, None
        km += leg["km"] or 0.0
        rows.append({"seq": t.get("seq", 1), "delivery": t["id"], "pickup": t.get("pickup"), "site": t["site"], "site_name": site.get("name", t["site"]),
                     "area": site.get("area", ""), "loc": site.get("loc"), "qty": t["qty"], "remaining": t["qty"] - t.get("delivered", 0) - t.get("returned", 0),
                     "state": t["state"], "eta": eta, "deadline": t["arrival"], "margin_min": margin, "leg_km": leg["km"], "leg_min": leg["minutes"],
                     "kind": leg["kind"], "label": leg["label"]})
        here = site.get("loc") or here
    return {"id": journey["id"], "stops": rows, "legs": legs, "collected": collected, "served": len(done),
            "km": round(km, 1) if legs else None, "finish": routing.iso(clock) if clock is not None and rows else None,
            "hub": {"name": hub.get("name", journey["hub"]), "area": hub.get("area", ""), "window": hub.get("window", ""), "loc": hub.get("loc")}}
