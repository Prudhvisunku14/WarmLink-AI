"""Phase 4: volunteer criticality and backup analysis. DERIVED, READ-ONLY.

Nothing here writes. `analyse()` deep-copies the board, freezes one evaluation
time and one board revision, and returns numbers. It never assigns, cancels or
redirects anything.

Model (docs/optimisation-model.md). One pool of confirmed records:
  hubs   h: free stock F_h      (on hand - reserved; None/issue => excluded)
  sites  s: uncommitted demand D_s
  pickups p (open, not lapsed): indivisible quantity q_p from h(p) to s(p)
  volunteers v: registered availability; eligible(p, v) iff v has no active
                delivery, capacity >= q_p, window reaches the pickup deadline
  rides  r_v: legacy confirmed direct route offers (divisible load <= cap)

  maximise   sum_p q_p x[p,v]  +  sum_r y_r
  s.t.       sum_v x[p,v] <= 1                      (no split, no double count)
             sum_p x[p,v] + [v has ride used] <= 1  (one delivery per volunteer)
             sum_{p: h(p)=h} q_p x + sum_{r: h} y_r <= F_h
             sum_{p: s(p)=s} q_p x + sum_{r: s} y_r <= D_s
             0 <= y_r <= cap_r, x binary

Exact branch and bound over the binary x; for a fixed x the legacy part is the
existing maximum-flow in plan.allocation (unchanged), run on the capacity that
is left. One physical blanket can therefore never be counted by both planners.
A node/time limit is honoured: a result that is not proven optimal says so.
"""

import copy
import hashlib
import json
import time
from collections import OrderedDict
from datetime import datetime

from plan import IST, allocation, view

SOLVER = "exact branch-and-bound + max-flow (pure Python, no dependencies)"
DEFAULTS = {"node_limit": 300000, "solve_seconds": 1.5, "budget_seconds": 8.0, "alternatives": 6}
LABEL = ("Derived analysis. Calculated from confirmed board records at one frozen revision and time. "
         "It is a what-if scenario, not a prediction, and nothing has been assigned, cancelled or redirected.")


# ------------------------------------------------------------------ solver
# Phase 5B: a component with pickups only (no legacy route offers) is an assignment problem with two shared-capacity
# rows, so it goes to the exact matching-based solver in geo_optimise. The branch and bound below still handles
# components with route offers, and any call with a deliberately small node limit.
FAST_MIN_NODES = 1000


def _matching(P, force, node_limit, deadline):
    import geo_optimise
    t0 = time.monotonic()
    G = {"pickups": {p: {"hub": d["hub"], "site": d["site"], "qty": d["qty"], "urgent": False} for p, d in P["pickups"].items()},
         "pairs": {p: list(P["elig"].get(p, [])) for p in P["pickups"]},
         "costs": {(p, c): (0, 0) for p in P["pickups"] for c in P["elig"].get(p, [])},
         "stock": dict(P["hubs"]), "need": dict(P["sites"])}
    res = geo_optimise.solve(G, force=force, time_limit=max(0.0, deadline - t0), node_limit=node_limit)
    status = res["status"]
    return {"value": res["value"], "upper": res["upper"] if res["upper"] is not None else 0, "assign": res["assign"], "loads": {},
            "status": status, "exact": status != "feasible", "nodes": res["nodes"], "seconds": round(time.monotonic() - t0, 4)}


# Single connected component: exact branch and bound (the Phase 4 search, with
# a per-volunteer bound, a warm start and a proven upper bound when stopped).
def _bnb(P, force, node_limit, deadline, warm=None):
    t0 = time.monotonic()
    force = dict(force or {})
    pk = P["pickups"]
    pids = sorted(pk, key=lambda p: (-pk[p]["qty"], pk[p]["by"], p))
    elig = {p: list(P["elig"].get(p, [])) for p in pids}
    rides = P["rides"]
    codes = sorted({c for p in pids for c in elig[p]})
    sig = {c: (tuple(p for p in pids if c in elig[p]), tuple(sorted(rides[c].items())) if c in rides else None)
           for c in codes}
    best = {"value": -1, "assign": {}, "loads": {}}
    if warm is not None:  # a feasible plan supplied by the caller: the incumbent
        best.update(value=sum(pk[p]["qty"] for p in warm["assign"]) + sum(warm["loads"].values()),
                    assign=dict(warm["assign"]), loads=dict(warm["loads"]))
    st = {"nodes": 0, "limited": False, "root_ub": None}

    def leaf(assign, used, hrem, srem, value):
        free = {c: r for c, r in rides.items() if c not in used}
        loads = {}
        if free:
            res = allocation(
                {k: {"free": v} for k, v in hrem.items()},
                {k: {"free": v} for k, v in srem.items()},
                {c: {"issue": "", "hub": r["hub"], "site": r["site"], "quantity": r["cap"], "depart": r["depart"]}
                 for c, r in free.items()})
            loads = {c: n for c, n in res.items() if n > 0}
        total = value + sum(loads.values())
        if total > best["value"]:
            best.update(value=total, assign=dict(assign), loads=loads)

    def bound(i, used, hrem, srem):
        """Valid upper bound on what the pickups from i on, plus unused routes, can still add."""
        rc_h, rc_s, cap_rides, per_v = {}, {}, 0, {}
        for c, r in rides.items():
            if c not in used:
                cap_rides += r["cap"]
                rc_h[r["hub"]] = rc_h.get(r["hub"], 0) + r["cap"]
                rc_s[r["site"]] = rc_s.get(r["site"], 0) + r["cap"]
                per_v[c] = r["cap"]
        cand, ph, ps = 0, dict(rc_h), dict(rc_s)
        for j in range(i, len(pids)):
            pj = pids[j]
            qj, hj, sj = pk[pj]["qty"], pk[pj]["hub"], pk[pj]["site"]
            free_v = [c for c in elig[pj] if c not in used]
            if free_v and hrem.get(hj, 0) >= qj and srem.get(sj, 0) >= qj:
                cand += qj
                ph[hj] = ph.get(hj, 0) + qj
                ps[sj] = ps.get(sj, 0) + qj
                for c in free_v:  # a volunteer carries one load: at most its largest
                    if qj > per_v.get(c, 0):
                        per_v[c] = qj
        return min(cand + cap_rides, sum(min(hrem.get(k, 0), n) for k, n in ph.items()),
                   sum(min(srem.get(k, 0), n) for k, n in ps.items()), sum(per_v.values()))

    def dfs(i, assign, used, hrem, srem, value):
        if st["limited"]:
            return
        st["nodes"] += 1
        if st["nodes"] > node_limit or (st["nodes"] & 31 == 0 and time.monotonic() > deadline):
            st["limited"] = True
            return
        if i == len(pids):
            leaf(assign, used, hrem, srem, value)
            return
        ub = bound(i, used, hrem, srem)
        if i == 0:
            st["root_ub"] = value + ub
        if value + ub <= best["value"]:
            return
        p = pids[i]
        q, h, s = pk[p]["qty"], pk[p]["hub"], pk[p]["site"]
        fits = hrem.get(h, 0) >= q and srem.get(s, 0) >= q
        if p in force:
            w = force[p]
            if not (fits and w in elig[p] and w not in used):
                return  # forced cover is impossible on this branch
            options = [w]
        else:
            options, seen = [], set()
            for c in sorted(elig[p], key=lambda c: (len(sig[c][0]), c)):
                if c not in used and sig[c] not in seen:
                    seen.add(sig[c])
                    options.append(c)
            if not fits:
                options = []
        for c in options:
            hrem[h] -= q
            srem[s] -= q
            used.add(c)
            assign[p] = c
            dfs(i + 1, assign, used, hrem, srem, value + q)
            del assign[p]
            used.discard(c)
            hrem[h] += q
            srem[s] += q
        if p not in force:
            dfs(i + 1, assign, used, hrem, srem, value)

    dfs(0, {}, set(), dict(P["hubs"]), dict(P["sites"]), 0)
    found = best["value"] >= 0
    status = ("optimal" if not st["limited"] else "feasible") if found else (
        "infeasible" if not st["limited"] else "limit_no_solution")
    value = best["value"] if found else None
    if status == "optimal":
        upper = value
    else:
        fallback = min(sum(P["hubs"].values()), sum(P["sites"].values()))
        upper = max(st["root_ub"] if st["root_ub"] is not None else fallback, value or 0)
    return {"value": value, "upper": upper, "assign": best["assign"], "loads": best["loads"], "status": status,
            "exact": status == "optimal", "nodes": st["nodes"], "seconds": round(time.monotonic() - t0, 4)}


def _components(P, remove, force):
    """Independent sub-problems: pickups, volunteers, routes, hubs and shelters
    that share nothing with another group are solved (and cached) separately."""
    pk = P["pickups"]
    elig = {p: [c for c in P["elig"].get(p, []) if c not in remove] for p in pk}
    rides = {c: r for c, r in P["rides"].items() if c not in remove}
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    for p, d in pk.items():
        union(("p", p), ("h", d["hub"]))
        union(("p", p), ("s", d["site"]))
        for c in elig[p]:
            union(("p", p), ("v", c))
    for c, r in rides.items():
        union(("v", c), ("h", r["hub"]))
        union(("v", c), ("s", r["site"]))
    groups = {}
    for p in pk:
        groups.setdefault(find(("p", p)), {"pickups": [], "rides": []})["pickups"].append(p)
    for c in rides:
        groups.setdefault(find(("v", c)), {"pickups": [], "rides": []})["rides"].append(c)
    out = []
    for g in groups.values():
        hubs = {pk[p]["hub"] for p in g["pickups"]} | {rides[c]["hub"] for c in g["rides"]}
        sites = {pk[p]["site"] for p in g["pickups"]} | {rides[c]["site"] for c in g["rides"]}
        out.append({"hubs": {h: P["hubs"][h] for h in sorted(hubs) if h in P["hubs"]},
                    "sites": {s: P["sites"][s] for s in sorted(sites) if s in P["sites"]},
                    "pickups": {p: pk[p] for p in sorted(g["pickups"])},
                    "elig": {p: elig[p] for p in sorted(g["pickups"])},
                    "rides": {c: rides[c] for c in sorted(g["rides"])}})
    out.sort(key=lambda c: (len(c["pickups"]) + len(c["rides"]), sorted(c["pickups"]), sorted(c["rides"])))
    return out


_MEMO = OrderedDict()
MEMO_SIZE = 2048
STATS = {"memo_hits": 0, "memo_misses": 0}


def solve(P, remove=(), force=None, node_limit=DEFAULTS["node_limit"], time_limit=DEFAULTS["solve_seconds"],
          warm=None):
    """Maximum assignable blankets for problem P without the volunteers in
    `remove`, with `force` {pickup: volunteer} pre-assigned. Deterministic.

    The problem is split into independent components. Each is solved exactly
    by branch and bound, or answered from the memo when an identical component
    was already proven. `warm` is an optional feasible plan for P-without-remove
    (it only seeds the incumbent). Result keys: value (best feasible, None if
    none), upper (proven upper bound; equals value when exact), status, exact."""
    t0 = time.monotonic()
    deadline = t0 + time_limit
    remove, force = set(remove), dict(force or {})
    comps = _components(P, remove, force)
    total_v, total_u, assign, loads, nodes, hits = 0, 0, {}, {}, 0, 0
    statuses = []
    for comp in comps:
        f = {p: w for p, w in force.items() if p in comp["pickups"]}
        key = hashlib.sha256(json.dumps([comp, f], sort_keys=True).encode()).hexdigest()
        res = _MEMO.get(key)
        hit_now = res is not None
        if hit_now:
            _MEMO.move_to_end(key)
            STATS["memo_hits"] += 1
            hits += 1
        else:
            STATS["memo_misses"] += 1
            w = None
            if warm is not None:
                w = {"assign": {p: c for p, c in warm["assign"].items() if p in comp["pickups"]},
                     "loads": {c: n for c, n in warm.get("loads", {}).items() if c in comp["rides"]}}
            if not comp["rides"] and node_limit >= FAST_MIN_NODES:
                res = _matching(comp, f, node_limit, deadline)
                if res["status"] == "infeasible":
                    res["upper"] = 0
            else:
                res = _bnb(comp, f, node_limit, deadline, w)
            if res["status"] in ("optimal", "infeasible"):
                _MEMO[key] = res
                while len(_MEMO) > MEMO_SIZE:
                    _MEMO.popitem(last=False)
        statuses.append(res["status"])
        nodes += 0 if hit_now else res["nodes"]
        if res["value"] is not None:
            total_v += res["value"]
            assign.update(res["assign"])
            loads.update(res["loads"])
        total_u += res["upper"]
    if any(s == "infeasible" for s in statuses):
        status, found = "infeasible", False
    elif any(s == "limit_no_solution" for s in statuses):
        status, found = "limit_no_solution", False
    else:
        status, found = ("optimal" if all(s == "optimal" for s in statuses) else "feasible"), True
    return {"value": total_v if found else None, "upper": total_u if found else None, "assign": assign if found else {},
            "loads": loads if found else {}, "status": status, "exact": status == "optimal", "nodes": nodes,
            "seconds": round(time.monotonic() - t0, 4), "components": len(comps), "memo_hits": hits}


def clear_memo():
    _MEMO.clear()
    STATS.update(memo_hits=0, memo_misses=0)


# ------------------------------------------------------------------ extraction
def build_problem(doc, now):
    """Read confirmed records into the abstract problem. Works on a copy."""
    v = view(copy.deepcopy(doc), now)
    hubs = {k: h["free"] for k, h in v["hubs"].items() if h["free"] is not None}
    sites = {k: s["free"] for k, s in v["sites"].items() if s["free"] is not None}
    busy = set(v["trips"])
    iso = now.isoformat(timespec="seconds")
    pickups, elig, excluded = {}, {}, []
    for pid, p in sorted(v["pickups"].items()):
        if p["status"] != "open":
            continue
        H, S = v["hubs"].get(p["hub"]), v["sites"].get(p["site"])
        why = ("past its pickup deadline" if p["lapsed"] else
               "collection point needs a recount or has expired" if not H or H["issue"] else
               "shelter request needs reconfirmation or has expired" if not S or S["issue"] else
               "pickup deadline is after the count expires" if p["pickup_by"] > H["until"] else
               "delivery deadline is after the request expires" if p["deliver_by"] > S["until"] else "")
        if why:
            excluded.append({"pickup": pid, "reason": why})
            continue
        pickups[pid] = {"hub": p["hub"], "site": p["site"], "qty": p["quantity"], "by": p["pickup_by"],
                        "deliver": p["deliver_by"]}
        elig[pid] = sorted(c for c, a in v["volunteers"].items()
                           if c not in busy and a["until"] > iso and a["from"] <= p["pickup_by"]
                           and a["capacity"] >= p["quantity"])
    rides = {c: {"hub": r["hub"], "site": r["site"], "cap": r["quantity"], "depart": r["depart"]}
             for c, r in sorted(v["rides"].items())
             if not r["issue"] and c not in busy and r["hub"] in hubs and r["site"] in sites}
    P = {"hubs": hubs, "sites": sites, "pickups": pickups, "elig": elig, "rides": rides}
    return P, v, excluded


# ------------------------------------------------------------------ cache
_CACHE = OrderedDict()
CACHE_SIZE = 16
TRAVEL = "Time-window eligible; travel feasibility unverified."


def _key(P, limits):
    return hashlib.sha256(json.dumps([P, limits], sort_keys=True).encode()).hexdigest()


def _core(P, limits):
    """Every solve for one frozen problem. Cached on the digest of the problem,
    so any change to a record, deadline or revision that matters is a miss.

    Savings that are mathematically valid, and counted in `saved`:
    * a volunteer NOT used in a proven-optimal baseline cannot lower the
      optimum when removed (the baseline plan stays feasible), so
      F_without_v = F with no re-solve;
    * independent components are solved separately and memoised, so removing a
      volunteer re-solves only that volunteer's component;
    * the baseline minus the removed volunteer's load warm-starts the re-solve."""
    key = _key(P, limits)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key], True
    t0 = time.monotonic()
    budget = limits["budget_seconds"]
    memo0 = dict(STATS)

    def run(**kw):
        left = budget - (time.monotonic() - t0)
        if left <= 0:
            return None
        return solve(P, node_limit=limits["node_limit"], time_limit=min(limits["solve_seconds"], left), **kw)

    base = run()
    vols = sorted({c for p in P["pickups"] for c in P["elig"][p]} | set(P["rides"]))
    carried = {c: 0 for c in vols}
    for p, c in base["assign"].items():
        carried[c] += P["pickups"][p]["qty"]
    for c, n in base["loads"].items():
        carried[c] += n
    without, inferred = {}, 0
    for c in vols:
        if base["exact"] and carried.get(c, 0) == 0:
            without[c] = {"value": base["value"], "upper": base["value"], "assign": base["assign"],
                          "loads": base["loads"], "status": "inferred", "exact": True, "nodes": 0, "inferred": True}
            inferred += 1
            continue
        warm = {"assign": {p: w for p, w in base["assign"].items() if w != c},
                "loads": {w: n for w, n in base["loads"].items() if w != c}} if base["value"] is not None else None
        without[c] = run(remove={c}, warm=warm)
    base_ok = base["value"] is not None
    F_lb = base["value"]
    for s_ in without.values():
        if s_ and s_["value"] is not None and base_ok and s_["value"] > F_lb:
            F_lb = s_["value"]  # a plan avoiding v is also a plan with v: a better feasible value
    F_ub = base["upper"] if base_ok else None
    if F_ub is not None:
        F_ub = max(F_ub, F_lb)
    exact = bool(base["exact"] and all(s_ and s_["exact"] for s_ in without.values()))
    crit = {}
    for c, s_ in without.items():
        ok = base_ok and s_ is not None and s_["value"] is not None
        if not ok:
            crit[c] = {"value": None, "lower": 0, "upper": None, "without": None, "without_upper": None, "exact": False}
            continue
        w_lb, w_ub = s_["value"], min(s_["upper"], F_ub)
        is_exact = bool(base["exact"] and s_["exact"])
        lo, hi = max(0, F_lb - w_ub), max(0, F_ub - w_lb)
        crit[c] = {"value": (F_lb - w_lb) if is_exact else None, "lower": lo, "upper": hi,
                   "without": w_lb, "without_upper": w_ub, "exact": is_exact, "inferred": bool(s_.get("inferred"))}
    options = {}
    for pid, w in base["assign"].items():
        rows = []
        for alt in [c for c in P["elig"][pid] if c != w][: limits["alternatives"]]:
            s_ = run(remove={w}, force={pid: alt})
            if s_ is None or s_["value"] is None:
                # "infeasible" is a proof; anything else here is a search that did not finish.
                rows.append({"volunteer": alt, "covers": False, "after": None, "assign": {}, "exact": False,
                             "status": "not_run" if s_ is None else s_["status"]})
                continue
            rows.append({"volunteer": alt, "covers": True, "after": s_["value"], "after_upper": s_["upper"],
                         "assign": s_["assign"], "loads": s_["loads"], "exact": s_["exact"], "status": s_["status"]})
        options[pid] = rows
    core = {"F": F_lb, "F_upper": F_ub, "base": base, "without": {c: (x or {}) for c, x in without.items()},
            "crit": crit, "options": options, "exact": exact, "seconds": round(time.monotonic() - t0, 4),
            "solves": 1 + sum(1 for x in without.values() if x and not x.get("inferred")) + sum(len(r) for r in options.values()),
            "saved": {"inferred_unused": inferred, "memo_hits": STATS["memo_hits"] - memo0["memo_hits"]},
            "components": base.get("components"), "budget_exhausted": any(x is None for x in without.values())}
    _CACHE[key] = core
    while len(_CACHE) > CACHE_SIZE:
        _CACHE.popitem(last=False)
    return core, False


def clear_cache():
    _CACHE.clear()


# ------------------------------------------------------------------ analysis
def _km(a, b):
    """Straight-line distance between two verified coordinates, or None. Never a travel time."""
    if not a or not b or a.get("lat") is None or b.get("lat") is None:
        return None
    from math import asin, cos, radians, sin, sqrt
    p1, p2 = radians(a["lat"]), radians(b["lat"])
    d = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(b["lon"] - a["lon"]) / 2) ** 2
    return round(12742 * asin(sqrt(d)), 1)


def _travel(hub, site):
    return {"verified": False, "label": TRAVEL, "straight_line_km": _km(hub, site)}


def _checklist(v, P, excluded):
    hubs_ok = sum(1 for h in v["hubs"].values() if h["free"] is not None and h["free"] > 0)
    sites_ok = sum(1 for s in v["sites"].values() if s["free"] is not None and s["free"] > 0)
    open_pk = len(P["pickups"])
    n_rides = len(P["rides"])
    vols = len({c for p in P["pickups"] for c in P["elig"][p]})
    rows = [
        ("hub", "Physical count with unreserved stock",
         hubs_ok > 0, f"{hubs_ok} collection point(s) with current unreserved stock, {len(v['hubs'])} recorded",
         "Record a physical count at a collection point.", "count"),
        ("site", "Confirmed shelter request with uncommitted demand",
         sites_ok > 0, f"{sites_ok} request(s) with uncommitted demand, {len(v['sites'])} recorded",
         "Ask a shelter to confirm its outstanding need (Shelter Requirements). Attendance is never used.", "request"),
        ("pickup", "Open shared pickup or confirmed route offer",
         open_pk + n_rides > 0, f"{open_pk} open pickup(s), {n_rides} confirmed route offer(s)"
         + (f"; {len(excluded)} excluded" if excluded else ""),
         "Post a pickup (Pickup Coordination) or confirm a volunteer route (Volunteer Management).", "pickup"),
        ("volunteer", "Volunteer with current availability and enough capacity",
         vols + n_rides > 0, f"{vols} volunteer(s) eligible for an open pickup, {n_rides} with a route offer",
         "A volunteer registers availability with a capacity that covers a pickup (Volunteer Management).", "available"),
    ]
    return [{"key": k, "label": a, "have": ok, "detail": d, "action": "" if ok else act, "form": f}
            for k, a, ok, d, act, f in rows]


def _why_not(v, now_iso, p, code):
    """Why registered volunteer `code` cannot carry pickup `p` (a pickups[] entry), or ''."""
    a = v["volunteers"][code]
    if code in v["trips"]:
        return "already has an active delivery in this round"
    if a["capacity"] < p["qty"]:
        return f"capacity {a['capacity']} is below the pickup's {p['qty']} (a pickup cannot be split)"
    if a["until"] <= now_iso:
        return "availability has ended"
    if a["from"] > p["by"]:
        return f"availability starts {a['from'][5:16].replace('T', ' ')}, after the pickup deadline"
    return ""


def analyse(doc, now=None, limits=None):
    """The whole derived analysis for one frozen (board revision, time)."""
    now = now or datetime.now(IST)
    limits = {**DEFAULTS, **(limits or {})}
    P, v, excluded = build_problem(doc, now)
    checklist = _checklist(v, P, excluded)
    hubs, sites = v["hubs"], v["sites"]
    ts = [h["reported"] for h in hubs.values()] + [s["reported"] for s in sites.values()]
    exp = [h["until"] for h in hubs.values()] + [s["until"] for s in sites.values()]
    iso_now = now.isoformat(timespec="seconds")
    out = {
        "derived": True, "label": LABEL, "revision": v["version"], "evaluated_at": iso_now,
        "solver": SOLVER, "limits": limits, "checklist": checklist, "travel_verified": False, "travel_note": TRAVEL,
        "freshness": {"oldest_report": min(ts) if ts else None, "soonest_expiry": min(exp) if exp else None,
                      "hubs": len(hubs), "sites": len(sites)},
        "excluded": excluded,
        "records": {"hubs": sorted(P["hubs"]), "sites": sorted(P["sites"]), "pickups": sorted(P["pickups"]),
                    "volunteers": sorted({c for p in P["pickups"] for c in P["elig"][p]}),
                    "rides": sorted(P["rides"]), "active_deliveries_preserved": sorted(
                        t.get("id") for t in v["trips"].values())},
    }
    if not all(c["have"] for c in checklist):
        needed = [c["action"] for c in checklist if not c["have"]]
        out.update(status="no_data", F=None, F_upper=None, worst_remaining=None, worst_range=None, at_risk=None,
                   at_risk_range=None, volunteers=[], pickups=[], top=[], registered=[], exact=None, cache=None,
                   unavailable={"why": "The analysis needs confirmed stock, a confirmed request, an open pickup or "
                                       "route, and an eligible volunteer. Missing records are unknown, never zero.",
                                "needed": needed},
                   message="Not enough confirmed records to run the analysis. Missing figures are unknown, not zero.")
        return out

    core, hit = _core(P, limits)
    F, F_ub = core["F"], core["F_upper"]
    names = {k: x["name"] for k, x in {**hubs, **sites}.items()}
    pk = P["pickups"]

    def depart(c):
        times = [r["depart"] for k, r in P["rides"].items() if k == c]
        times += [pk[p]["by"] for p in pk if c in P["elig"][p]]
        return min(times) if times else "9999"

    vol_rows = []
    for c, cr in core["crit"].items():
        mine = sorted(p for p, w in core["base"]["assign"].items() if w == c)
        sole = [p for p in mine if P["elig"][p] == [c]]
        vol_rows.append({
            "code": c, "criticality": cr["value"], "criticality_lower": cr["lower"], "criticality_upper": cr["upper"],
            "without": cr["without"] if cr["exact"] else None, "without_lower": cr["without"],
            "without_upper": cr["without_upper"], "exact": cr["exact"], "inferred": cr.get("inferred", False),
            "earliest": depart(c), "assigned": mine, "ride_load": core["base"]["loads"].get(c, 0),
            "capacity_loss_pct": round(100 * cr["value"] / F) if (F and cr["value"] is not None) else None,
            "why": (f"Critical: sole eligible volunteer for {', '.join(sole)}." if sole and cr["value"] else
                    "Not used in the proven optimal plan, so withdrawing this volunteer cannot reduce what is "
                    "assignable." if cr.get("inferred") else
                    f"Removing this volunteer leaves {cr['without']} of {F} blankets assignable." if cr["exact"] and cr["value"] else
                    "Others can absorb this volunteer's load: criticality 0." if cr["exact"] else
                    "Not proven: the solver reached its limit, so only a range is known." if cr["lower"] is not None else
                    "Unavailable: the solver did not finish this scenario.")})
    key_of = lambda r: (-(r["criticality"] if r["criticality"] is not None else (r["criticality_lower"] or 0)),
                        r["earliest"], r["code"])
    vol_rows.sort(key=key_of)
    score = lambda r: (r["exact"], r["criticality"] if r["exact"] else (r["criticality_lower"], r["criticality_upper"]))
    prev, rank = None, 0
    for i, r in enumerate(vol_rows, 1):
        if score(r) != prev:
            prev, rank = score(r), i
        r["rank"] = rank
    for r in vol_rows:
        r["tied_with"] = sorted(x["code"] for x in vol_rows if x["rank"] == r["rank"] and x["code"] != r["code"])
    all_exact = core["exact"]
    lows = [r["without_lower"] for r in vol_rows if r["without_lower"] is not None]
    ups = [r["without_upper"] for r in vol_rows if r["without_upper"] is not None]
    worst = min(lows) if (all_exact and lows) else None
    worst_range = None if all_exact or not lows else [min(lows), min(ups)]
    his = [r["criticality_upper"] for r in vol_rows if r["criticality_upper"] is not None]
    los = [r["criticality_lower"] for r in vol_rows if r["criticality_lower"] is not None]
    at_risk = max((r["criticality"] for r in vol_rows if r["criticality"] is not None), default=0) if all_exact else None
    at_risk_range = None if all_exact or not his else [max(los), max(his)]
    top_v = next((r for r in vol_rows if r["criticality"]), None) if all_exact else None
    worst_tied = sorted([top_v["code"], *top_v["tied_with"]]) if top_v else []
    crit_of = {r["code"]: r for r in vol_rows}
    registered = []
    for code in sorted(v["volunteers"]):
        why = {pid: _why_not(v, iso_now, {"qty": p["qty"], "by": p["by"]}, code) for pid, p in pk.items()}
        registered.append({"code": code, "eligible_for": sorted(pid for pid, w in why.items() if not w),
                           "ineligible": [{"pickup": pid, "reason": w} for pid, w in sorted(why.items()) if w]})
    reg = {r["code"]: r for r in registered}

    pk_rows = []
    sev_rank = {"critical": 0, "high": 1, "watch": 2, "ok": 3, "unassigned": 4}
    for pid in sorted(pk):
        p = pk[pid]
        w = core["base"]["assign"].get(pid)
        H, S = hubs.get(p["hub"]), sites.get(p["site"])
        row = {"id": pid, "hub": p["hub"], "site": p["site"], "hub_name": names.get(p["hub"], p["hub"]),
               "site_name": names.get(p["site"], p["site"]), "qty": p["qty"], "pickup_by": p["by"],
               "deliver_by": p["deliver"], "eligible": P["elig"][pid], "assigned": w, "travel": _travel(H, S),
               "ineligible": [{"volunteer": c, "reason": x["reason"]} for c, r_ in reg.items() for x in r_["ineligible"]
                              if x["pickup"] == pid for _ in [0] for c in [c]]}
        if not w:
            row.update(severity="unassigned", backup_status="n/a", options=[], criticality=None,
                       reasons=[_unassigned_reason(P, pid, row)],
                       action="No volunteer is needed in the optimal plan for this pickup. Review the reason, or "
                              "register a volunteer whose capacity and availability fit.")
            pk_rows.append(row)
            continue
        cr = crit_of[w]
        opts = []
        for o in core["options"].get(pid, []):
            alt = o["volunteer"]
            a = v["volunteers"][alt]
            keeps = None if o["after"] is None else True if o["after"] >= F_ub else False if o["exact"] else None
            checks = [
                ("Carries the whole load", a["capacity"] >= p["qty"], f"capacity {a['capacity']} vs {p['qty']}"),
                ("Reaches the pickup by its deadline", a["from"] <= p["by"] and a["until"] > iso_now,
                 f"available {a['from'][5:16]} to {a['until'][5:16]} IST"),
                ("Availability covers the delivery deadline", a["until"] >= p["deliver"],
                 f"available until {a['until'][5:16]}, delivery by {p['deliver'][5:16]}"),
                ("Existing reservations and in-transit loads unchanged", True,
                 "analysis never edits records; active deliveries are excluded from the pool"),
                ("Maintains total delivery capacity", keeps,
                 f"{o['after'] if o['after'] is not None else 'unknown'} vs {F_ub} blankets" +
                 ("" if o["exact"] or keeps else " (search did not finish: not established)")),
                ("Travel feasibility", None, TRAVEL),
            ]
            verified = o["covers"] and all(ok for _, ok, _ in checks[:3])
            displaced = sorted(q for q, c in core["base"]["assign"].items()
                               if q != pid and o.get("assign", {}).get(q) != c) if o["covers"] else []
            lost = sorted(q for q in displaced if q not in o.get("assign", {}))
            state_, why_ = _backup_class(o, checks, verified, keeps, p, a, F_ub)
            opts.append({"volunteer": alt, "verified": verified, "covers": o["covers"], "after": o["after"],
                         "status": state_, "explanation": why_,
                         "preserves_total": o["after"] is not None and o["after"] >= F_ub,
                         "displaced": displaced, "uncovered": lost, "exact": o["exact"], "travel": _travel(H, S),
                         "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks]})
        opts.sort(key=lambda o: (not o["verified"], not o["preserves_total"], len(o["uncovered"]), o["volunteer"]))
        good = [o for o in opts if o["verified"]]
        full = [o for o in good if o["preserves_total"]]
        untested = len([c_ for c_ in P["elig"][pid] if c_ != w]) - len(opts)
        open_search = untested > 0 or any(o["status"] in ("unverified", "timeout") for o in opts)
        # "none" is a statement that no backup exists, so it needs a finished search over every eligible volunteer.
        status = "covered" if full else "coverage_only" if good else "unverified" if open_search else "none"
        row["untested"] = untested
        c = cr["criticality"] or 0
        known = cr["exact"]
        sev = ("ok" if status == "covered" else
               "critical" if (status in ("none", "unverified") and (c > 0 or not known)) else
               "high" if (c > 0 or not known) else "watch")
        row.update(criticality=cr["criticality"], criticality_range=None if known else [cr["criticality_lower"], cr["criticality_upper"]],
                   backup_status=status, options=opts, severity=sev,
                   capacity_preserved=(cr["without"] is not None and cr["without"] >= F_ub) if known else None,
                   reasons=_reasons(row, w, core["crit"][w], F, status, opts, v, reg, w), action=_action(row, w, status, c, opts))
        pk_rows.append(row)
    need = [r for r in pk_rows if r["severity"] in ("critical", "high", "watch")]
    need.sort(key=lambda r: (sev_rank[r["severity"]], -(r["criticality"] or 0), r["pickup_by"], r["id"]))
    pk_rows.sort(key=lambda r: (sev_rank[r["severity"]], -(r.get("criticality") or 0), r["pickup_by"], r["id"]))

    stock, demand = sum(P["hubs"].values()), sum(P["sites"].values())
    transport = sum(p["qty"] for k, p in pk.items() if P["elig"][k]) + sum(r["cap"] for r in P["rides"].values())
    out.update(
        status="ok", F=F, F_upper=F_ub, exact=core["exact"], cache="hit" if hit else "miss",
        worst_remaining=worst, worst_range=worst_range, worst_volunteer=top_v["code"] if len(worst_tied) == 1 else None, worst_tied=worst_tied,
        at_risk=at_risk, at_risk_range=at_risk_range, volunteers=vol_rows, pickups=pk_rows,
        top=[r["id"] for r in need[:3]], registered=registered, totals={"stock": stock, "demand": demand, "transport": transport},
        limiting=_limiting(P, core, F, F_ub, stock, demand),
        solves={"count": core["solves"], "seconds": core["seconds"], "nodes_base": core["base"]["nodes"],
                "budget_exhausted": core["budget_exhausted"], "components": core["components"], "saved": core["saved"]},
        assignment=[{"pickup": p, "volunteer": w, "qty": pk[p]["qty"]} for p, w in sorted(core["base"]["assign"].items())],
        ride_loads=[{"volunteer": c, "qty": n} for c, n in sorted(core["base"]["loads"].items())],
        unavailable=None if core["exact"] else {
            "why": "The solver stopped at its time or node limit, so exact criticality is not available for every "
                   "volunteer. Ranges are shown where they are proven.",
            "needed": ["Reduce the number of open pickups that share the same collection points, shelters and "
                       "volunteers, or run the analysis again after some pickups are claimed or closed."]},
        message="" if core["exact"] else
        f"The solver reached its limit. F is at least {F} and at most {F_ub}; criticality is shown only as a proven range.")
    return out


def _limiting(P, core, F, F_ub, stock, demand):
    """What actually stops the plan from being larger. Only claims that the numbers establish."""
    pk, assigned = P["pickups"], core["base"]["assign"]
    rides = sum(r["cap"] for r in P["rides"].values())
    posted = sum(p["qty"] for p in pk.values())
    left = sorted(p for p in pk if p not in assigned)
    orphan = [p for p in left if not P["elig"][p]]
    n = len(pk)
    plural = lambda k, word: f"{k} {word}{'' if k == 1 else 's'}"
    if not core["base"]["exact"] and (F_ub is None or F < F_ub):
        return (f"Not established: the solver stopped early. At least {F} blankets are assignable and at most {F_ub}, "
                "so no single constraint can be named as the limit.")
    if n and not left and not rides:
        which = "the only open pickup is" if n == 1 else f"all {n} open pickups are"
        return (f"Nothing is blocking the posted work: {which} covered ({posted} blankets). "
                f"The total is limited by how much has been posted as pickups; unreserved stock is {stock} and uncommitted shelter demand is {demand}.")
    parts = []
    if F == stock:
        parts.append(f"unreserved stock ({stock} blankets, all of it used)")
    if F == demand:
        parts.append(f"uncommitted shelter demand ({demand} blankets, all of it met)")
    if parts:
        return f"F = {F} blankets is limited by {' and '.join(parts)}."
    if n and not rides and left and left == orphan:
        q = sum(pk[p]["qty"] for p in orphan)
        return (f"Every pickup that has an eligible volunteer is covered. {plural(len(orphan), 'pickup')} "
                f"({q} blankets) have no eligible volunteer, which is what limits the plan to {F}.")
    used = set(assigned.values())
    bits = []
    if orphan:
        bits.append(f"{plural(len(orphan), 'pickup')} with no eligible volunteer")
    blocked_stock = blocked_demand = contested = 0
    for p in left:
        if p in orphan:
            continue
        h, s, q = pk[p]["hub"], pk[p]["site"], pk[p]["qty"]
        uh = sum(pk[x]["qty"] for x in assigned if pk[x]["hub"] == h)
        us = sum(pk[x]["qty"] for x in assigned if pk[x]["site"] == s)
        if P["hubs"].get(h, 0) - uh < q:
            blocked_stock += 1
        elif P["sites"].get(s, 0) - us < q:
            blocked_demand += 1
        else:
            contested += 1
    if blocked_stock:
        bits.append(f"{plural(blocked_stock, 'pickup')} no longer fitting the stock at its collection point")
    if blocked_demand:
        bits.append(f"{plural(blocked_demand, 'pickup')} no longer fitting its shelter's uncommitted demand")
    if contested:
        bits.append(f"{plural(contested, 'pickup')} competing for volunteers who can each take only one delivery")
    if not bits:
        return f"F = {F} blankets, from {posted} posted as pickups and {rides} of route capacity; stock {stock}, demand {demand}."
    return f"F = {F} of {posted + rides} blankets on offer. What holds it back: " + "; ".join(bits) + "."


def _unassigned_reason(P, pid, row):
    p = P["pickups"][pid]
    if not P["elig"][pid]:
        why = "; ".join(f"{x['volunteer']}: {x['reason']}" for x in row["ineligible"][:4])
        return ("No registered volunteer is eligible: each needs availability reaching the pickup deadline, no active "
                f"delivery and capacity of at least {p['qty']}." + (f" Registered volunteers excluded: {why}." if why else
                                                                     " No volunteer is registered."))
    return ("Eligible volunteers exist, but the best plan uses the shared stock at the collection point, the "
            "uncommitted demand at the shelter, or those volunteers elsewhere.")


def _reasons(row, w, cr, F, status, opts, v, reg, code):
    why = [f"The optimal plan assigns {row['qty']} blankets from {row['hub_name']} to {row['site_name']} to {w} "
           f"({len(row['eligible'])} eligible volunteer{'s' if len(row['eligible']) != 1 else ''})."]
    if cr["exact"]:
        c = cr["value"] or 0
        if c:
            why.append(f"If {w} became unavailable, at most {cr['without']} of {F} blankets remain assignable "
                       f"(criticality {c}).")
        elif status == "covered":
            why.append(f"If {w} became unavailable, total assignable blankets stay at {F}.")
        else:
            why.append(f"If {w} became unavailable, total assignable blankets stay at {F} (criticality 0), but this "
                       "pickup would not be covered.")
    else:
        why.append(f"Criticality of {w} is not proven (solver limit); it lies between {cr['lower']} and {cr['upper']}.")
    if status == "covered":
        why.append(f"{opts[0]['volunteer']} can take this pickup with total capacity unchanged.")
    elif status == "coverage_only":
        o = next(x for x in opts if x["verified"])
        why.append(f"{o['volunteer']} could cover this pickup, but total assignable blankets would fall to "
                   f"{o['after']}" + (f", leaving {', '.join(o['uncovered'])} uncovered." if o["uncovered"] else "."))
    elif status == "unverified":
        open_ = [o["volunteer"] for o in opts if o["status"] in ("unverified", "timeout")]
        parts = []
        if open_:
            parts.append(f"the check did not finish for {', '.join(open_)}")
        if row.get("untested"):
            parts.append(f"{row['untested']} other eligible volunteer(s) were not tested")
        why.append("Backup not established: " + " and ".join(parts) + ". A backup may exist; this is not a finding that none does.")
    else:
        why.append("No backup: " + _no_backup(row, opts, w, v, reg))
    why.append(TRAVEL)
    return why


def _backup_class(o, checks, verified, keeps, p, a, F_ub):
    """One of feasible, feasible_capacity_loss, infeasible, unverified, timeout, with the actual reason."""
    alt = o["volunteer"]
    if not checks[0][1]:
        return "infeasible", f"{alt} carries {a['capacity']} blankets and this pickup needs {p['qty']}."
    if not checks[1][1]:
        return "infeasible", f"{alt}'s availability ({a['from'][5:16].replace('T', ' ')} to {a['until'][5:16].replace('T', ' ')}) does not reach the collection deadline {p['by'][5:16].replace('T', ' ')}."
    if not checks[2][1]:
        return "infeasible", f"{alt}'s availability ends {a['until'][5:16].replace('T', ' ')}, before the delivery deadline {p['deliver'][5:16].replace('T', ' ')}."
    if not o["covers"]:
        st = o.get("status")
        if st == "infeasible":
            return "infeasible", f"Proved: {alt} cannot take this pickup together with the stock and demand limits."
        if st == "not_run":
            return "timeout", f"The time budget ran out before {alt} could be tested."
        return "timeout", f"The solver stopped before finding or ruling out a plan with {alt}."
    if keeps:
        return "feasible", f"{alt} can take this pickup and {o['after']} blankets stay assignable."
    if keeps is None:
        return "unverified", f"{alt} can take this pickup, but the search did not finish, so the effect on total capacity is not established."
    return "feasible_capacity_loss", f"{alt} can take this pickup, but total assignable blankets fall from {F_ub} to {o['after']}."


def _no_backup(row, opts, w, v, reg):
    bits = [o["explanation"].rstrip(".") for o in opts if o["status"] == "infeasible"]
    others = [f"{x['volunteer']} ({x['reason']})" for x in row["ineligible"] if x["volunteer"] != w]
    if others:
        bits.append("registered but ineligible: " + "; ".join(others[:4]))
    if not bits:
        bits.append("no other volunteer is registered for this window")
    return "; ".join(bits) + "."


def _action(row, w, status, c, opts):
    if status == "covered":
        return f"No action needed now. Keep {opts[0]['volunteer']}'s availability current as the standby for {row['id']}."
    if status == "coverage_only":
        return (f"Line up a standby for {row['id']}: ask the volunteer to confirm, or accept that a replacement "
                "displaces other pickups. Assignments stay a coordinator decision.")
    if status == "unverified":
        return (f"Ask a likely volunteer directly whether they could cover {row['id']}, or run the analysis again "
                "when fewer pickups compete. Nothing is assigned automatically.")
    return (f"Recruit or confirm another volunteer with capacity for {row['qty']} blankets and availability "
            f"covering {row['pickup_by'][5:16]} to {row['deliver_by'][5:16]} IST, then register it "
            "(Volunteer Management). Nothing is assigned automatically.")
