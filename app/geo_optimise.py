"""Phase 5B: geographically feasible, multi-objective allocation. DERIVED, READ-ONLY.

Model (docs/geographical-optimisation.md). P = open pickups, V = registered volunteers, E = the pairs (p, v) that
app/routing.py proved feasible. x[p,v] is binary and exists only for (p, v) in E.

  subject to   sum_v x[p,v] <= 1                        one volunteer per pickup, loads are indivisible
               sum_p x[p,v] <= 1                        one delivery per volunteer
               sum_{p at hub h}  q_p x[p,v] <= stock_h  no oversubscribed collection point
               sum_{p to site s} q_p x[p,v] <= need_s   no oversubscribed requirement

Objective, strictly lexicographic:
  1. maximise blankets assigned
  2. maximise blankets assigned to urgent verified requirements
  3. minimise total journey minutes
  4. minimise total journey distance
  5. keep the most versatile volunteers free, as a proxy for backup resilience
  6. a fixed tie-break on (pickup id, volunteer code), so the same input always gives the same plan

Method. Without the two shared-capacity rows the problem is a maximum-weight bipartite matching, and all six levels
fit exactly into one integer weight per pair (each level's multiplier exceeds anything the lower levels can add up
to; Python integers do not overflow). The Hungarian algorithm solves that in polynomial time. If the matching also
respects stock and demand - the usual case, because a pickup can only be posted within both - it is optimal for the
full problem. If it oversubscribes a collection point or a shelter, at least one of the pickups drawing on it must be
left out, so the search branches on which one, best bound first. The matching value is a valid upper bound at every
node, so a finished search is a proof and an interrupted one reports its bound.
"""

import heapq
import time
from itertools import count

import routing
import sensitivity
import travel_matrix

DEFAULTS = {"solve_seconds": 2.0, "budget_seconds": 8.0, "node_limit": 20000}

PROVEN, FOUND, BOUNDED, TIMED_OUT, INSUFFICIENT, INFEASIBLE = (
    "Optimality proven", "Feasible solution found", "Bounded result", "Timed out", "Insufficient information", "Infeasible")


# ------------------------------------------------------------------ problem
class Problem(dict):
    """The integer problem. A dict (so it serialises and compares like one) that also carries `memo`: work that depends only
    on this frozen problem - the weights, the components, the optimal assignment state, the sensitivity structure - so that
    the many 'what if' questions asked about one plan share it instead of repeating it."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.memo = {}


def _memo(G):
    return getattr(G, "memo", None)


def problem(snap, M):
    """The integer problem for snapshot `snap` with evaluated matrix `M`."""
    pairs, costs = {}, {}
    for pid, row in M.items():
        ok = {c: e for c, e in row.items() if e["status"] == routing.FEASIBLE}
        pairs[pid] = sorted(ok)
        for c, e in ok.items():
            costs[pid, c] = (int(e["minutes_total"]), int(round(e["km_total"] * 1000)))
    pk = {pid: {"hub": p["hub"], "site": p["site"], "qty": p["qty"],
                "urgent": snap["sites"].get(p["site"], {}).get("urgency") in travel_matrix.URGENT}
          for pid, p in snap["pickups"].items()}
    return Problem({"pickups": pk, "pairs": pairs, "costs": costs,
                    "stock": {k: (h["free"] or 0) for k, h in snap["hubs"].items()},
                    "need": {k: (s["free"] or 0) for k, s in snap["sites"].items()}})


def _weights(G):
    """One exact integer weight per feasible pair, encoding the lexicographic objective. Cached on the problem."""
    memo = _memo(G)
    if memo is not None and "weights" in memo:
        return memo["weights"]
    out = _weights_uncached(G)
    if memo is not None:
        memo["weights"] = out
    return out


def _weights_uncached(G):
    pids = sorted(G["pickups"])
    codes = sorted({c for p in pids for c in G["pairs"].get(p, [])})
    ci = {c: i for i, c in enumerate(codes)}
    versatility = {c: 0 for c in codes}
    for p in pids:
        for c in G["pairs"].get(p, []):
            versatility[c] += 1
    n, m = max(len(pids), 1), max(len(codes), 1)
    max_min = max([x[0] for x in G["costs"].values()] or [0])
    max_m = max([x[1] for x in G["costs"].values()] or [0])
    # Tie-break digit: earlier pickups prefer earlier volunteer codes. At most n pairs are summed.
    tie_max = n * m * (n + 1)
    k_vers = tie_max + 1
    k_dist = k_vers * (n * n + 1)
    k_time = k_dist * (n * max_m + 1)
    k_urgent = k_time * (n * max_min + 1)
    qty_total = sum(G["pickups"][p]["qty"] for p in pids)
    k_qty = k_urgent * (qty_total + 1)
    W = {}
    for i, p in enumerate(pids):
        d = G["pickups"][p]
        for c in G["pairs"].get(p, []):
            minutes, metres = G["costs"][p, c]
            tie = ci[c] * (n - i)
            W[p, c] = (d["qty"] * k_qty + (d["qty"] if d["urgent"] else 0) * k_urgent
                       - minutes * k_time - metres * k_dist - versatility[c] * k_vers - tie)
    return pids, codes, W


# ------------------------------------------------------------------ Hungarian algorithm
class _Assign:
    """Exact Hungarian state: maximum-weight matching of `rows` to `cols` using only pairs present in W (all weights
    positive), with one 'leave unassigned' column per row. O(r^2 (c + r)) from scratch, exact on Python integers.

    The state (row and column potentials and the matching) is kept so that a volunteer can be WITHDRAWN without starting
    over: the column is switched off, the one row that used it is freed, and a single shortest augmenting path re-seats it.
    That is the warm start used for criticality; it returns the same optimum a fresh solve would (tests prove it)."""

    def __init__(self, rows, cols, W):
        rs, cs, have_r, have_c = set(rows), set(cols), set(), set()
        for (r, c) in W:
            if r in rs and c in cs:
                have_r.add(r)
                have_c.add(c)
        self.rows = [r for r in rows if r in have_r]
        self.cols = [c for c in cols if c in have_c]
        self.W = W
        n, real = len(self.rows), len(self.cols)
        self.n, self.real, self.m = n, real, real + n
        best = {}
        for (r, c), w in W.items():
            if r in have_r and c in have_c and w > best.get(r, 0):
                best[r] = w
        self.big = 1 + sum(best.get(r, 0) for r in self.rows)
        self.cj = {c: j + 1 for j, c in enumerate(self.cols)}
        cost = []
        for i, r in enumerate(self.rows):
            line = [self.big] * (real + n)
            line[real + i] = 0
            cost.append(line)
        ri = {r: i for i, r in enumerate(self.rows)}
        for (r, c), w in W.items():
            i = ri.get(r)
            j = self.cj.get(c)
            if i is not None and j is not None:
                cost[i][j - 1] = -w
        self.cost = cost
        self.u, self.v = [0] * (n + 1), [0] * (self.m + 1)
        self.match, self.way = [0] * (self.m + 1), [0] * (self.m + 1)
        self.dead = set()
        for i in range(1, n + 1):
            self._insert(i)

    def _insert(self, i):
        """Seat row i (1-based) by one shortest augmenting path over the columns still switched on."""
        m, cost, u, v, match, way = self.m, self.cost, self.u, self.v, self.match, self.way
        inf = (self.big + max(map(abs, u[1:])) + max(map(abs, v[1:])) + 1) * (self.n + 2) * 4
        match[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        for j in self.dead:
            used[j] = True
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], inf, 0
            line, ui = cost[i0 - 1], u[i0]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = line[j - 1] - ui - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            match[j0] = match[j1]
            j0 = j1

    def assignment(self):
        """({row: col}, total weight) of the current matching."""
        out, total = {}, 0
        for j in range(1, self.real + 1):
            if self.match[j] and j not in self.dead:
                r, c = self.rows[self.match[j] - 1], self.cols[j - 1]
                w = self.W.get((r, c))
                if w is not None:
                    out[r] = c
                    total += w
        return out, total

    def without(self, codes):
        """A new state with the volunteers in `codes` withdrawn and the freed rows re-seated. Self is not changed."""
        new = object.__new__(_Assign)
        new.__dict__.update(self.__dict__)
        new.u, new.v, new.match, new.way, new.dead = list(self.u), list(self.v), list(self.match), list(self.way), set(self.dead)
        freed = []
        for c in codes:
            j = new.cj.get(c)
            if j is None or j in new.dead:
                continue
            new.dead.add(j)
            if new.match[j]:
                freed.append(new.match[j])
                new.match[j] = 0
        for i in freed:
            new._insert(i)
        return new


def _match(rows, cols, W):
    """Maximum-weight matching of `rows` to `cols` using only pairs present in W. Returns ({row: col}, total weight)."""
    state = _Assign(rows, cols, W)
    if not state.n:
        return {}, 0
    return state.assignment()


def _violation(G, assign, stock, need):
    """The pickups drawing on one oversubscribed collection point or shelter, or None."""
    for field, limit in (("hub", stock), ("site", need)):
        load = {}
        for p in assign:
            load.setdefault(G["pickups"][p][field], []).append(p)
        for key in sorted(load):
            if sum(G["pickups"][p]["qty"] for p in load[key]) > limit.get(key, 0):
                return sorted(load[key])
    return None


def _greedy(G, pids, codes, W, stock, need):
    """A feasible plan to start from: heaviest pair first."""
    stock, need = dict(stock), dict(need)
    out, used, total = {}, set(), 0
    for (p, c), w in sorted(W.items(), key=lambda kv: -kv[1]):
        if p in out or c in used or p not in pids or c not in codes:
            continue
        d = G["pickups"][p]
        if stock.get(d["hub"], 0) >= d["qty"] and need.get(d["site"], 0) >= d["qty"]:
            stock[d["hub"]] -= d["qty"]
            need[d["site"]] -= d["qty"]
            out[p] = c
            used.add(c)
            total += w
    return out, total


def _components(G, pids, W, stock, need):
    """Groups of pickups that can influence one another: they share a candidate volunteer, or share a collection point or a
    shelter whose limit could actually bind. Pickups in different groups are solved separately; the answer is the union."""
    parent = {p: p for p in pids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    live = set(pids)
    first = {}
    for (p, c) in sorted(W):
        if p not in live:
            continue
        if c in first:
            join(first[c], p)
        else:
            first[c] = p
    for field, limit in (("hub", stock), ("site", need)):
        total, members = {}, {}
        for p in pids:
            k = G["pickups"][p][field]
            total[k] = total.get(k, 0) + G["pickups"][p]["qty"]
            members.setdefault(k, []).append(p)
        for k, t in total.items():
            if t > limit.get(k, 0):
                for p in members[k][1:]:
                    join(members[k][0], p)
    groups = {}
    for p in pids:
        groups.setdefault(find(p), []).append(p)
    return [sorted(g) for _, g in sorted(groups.items())]


# ------------------------------------------------------------------ solve
def _search(G, pids, codes, W, stock, need, deadline, node_limit):
    """Best plan for one component: the matching relaxation, branching on oversubscribed collection points or shelters."""
    best, best_w = _greedy(G, set(pids), set(codes), W, stock, need)
    nodes, finished = 1, True
    state = _Assign(pids, codes, W)
    root, root_w = state.assignment() if state.n else ({}, 0)
    root_value = sum(G["pickups"][p]["qty"] for p in root)
    tick = count()
    heap = [(-root_w, next(tick), frozenset(), root)]
    seen = {frozenset()}
    clean = _violation(G, root, stock, need) is None
    while heap:
        neg, _, excluded, assign = heapq.heappop(heap)
        if -neg <= best_w and best:
            if -neg < best_w or assign == best:
                break  # best-first: nothing left can beat the incumbent
        clash = _violation(G, assign, stock, need)
        if clash is None:
            best, best_w = assign, -neg
            break  # the best remaining relaxation is feasible, so it is optimal
        for p in clash:
            child = excluded | {p}
            if child in seen:
                continue
            if nodes >= node_limit or time.monotonic() > deadline:
                finished = False
                break
            seen.add(child)
            nodes += 1
            sub, w = _match([x for x in pids if x not in child], codes, W)
            if w > best_w:
                if _violation(G, sub, stock, need) is None:
                    best, best_w = sub, w
                else:
                    heapq.heappush(heap, (-w, next(tick), child, sub))
        if not finished:
            break
    return {"assign": best, "finished": finished, "nodes": nodes, "root_value": root_value, "state": state, "clean": clean and finished}


def _result(G, plan_, fixed_value, finished, upper, nodes, t0):
    value = sum(G["pickups"][p]["qty"] for p in plan_)
    return {
        "assign": dict(sorted(plan_.items())), "value": value,
        "upper": value if finished else max(value, fixed_value + upper),
        "urgent": sum(G["pickups"][p]["qty"] for p in plan_ if G["pickups"][p]["urgent"]),
        "minutes": sum(G["costs"][p, c][0] for p, c in plan_.items()),
        "metres": sum(G["costs"][p, c][1] for p, c in plan_.items()),
        "exact": finished, "status": "optimal" if finished else "feasible", "nodes": nodes,
        "seconds": round(time.monotonic() - t0, 4),
    }


def _warm(G, remove, t0):
    """The plan without the volunteers in `remove`, re-optimised from the stored optimal state, or None when no valid
    stored state exists (the base plan was not proven, or a collection point or shelter limit could bind)."""
    memo = _memo(G)
    root = memo.get("root") if memo is not None else None
    if not root:
        return None
    touched = {}
    for c in remove:
        k = root["of"].get(c)
        if k is not None:
            touched.setdefault(k, set()).add(c)
    plan_ = {}
    for k, comp in enumerate(root["comps"]):
        plan_.update(comp["state"].without(touched[k]).assignment()[0] if k in touched else comp["assign"])
    if _violation(G, plan_, G["stock"], G["need"]) is not None:
        return None
    return _result(G, plan_, 0, True, 0, 1, t0)


def solve(G, remove=(), force=None, time_limit=DEFAULTS["solve_seconds"], node_limit=DEFAULTS["node_limit"]):
    """Best plan for G without the volunteers in `remove`, with `force` {pickup: volunteer} pre-assigned.

    Returns assign, value (blankets), upper (proven bound on blankets), urgent, minutes, metres, exact, status, nodes, seconds.
    status: optimal | feasible (interrupted, best plan found so far) | infeasible (the forced pair cannot be honoured).

    Three ways to the same answer, cheapest first: (1) when the base plan was proven and nothing is forced, re-optimise
    from its stored state; (2) otherwise split the problem into independent components and solve each; (3) within a
    component, the matching relaxation with branch and bound on any oversubscribed collection point or shelter."""
    t0 = time.monotonic()
    force = dict(force or {})
    remove = set(remove)
    if remove and not force:
        warm = _warm(G, remove, t0)
        if warm is not None:
            return warm
    stock, need = dict(G["stock"]), dict(G["need"])
    fixed_value = 0
    for p, c in force.items():
        d = G["pickups"].get(p)
        if (d is None or c in remove or c not in G["pairs"].get(p, []) or stock.get(d["hub"], 0) < d["qty"]
                or need.get(d["site"], 0) < d["qty"]):
            return {"assign": {}, "value": None, "upper": None, "urgent": None, "minutes": None, "metres": None, "exact": True,
                    "status": "infeasible", "nodes": 0, "seconds": round(time.monotonic() - t0, 4)}
        stock[d["hub"]] -= d["qty"]
        need[d["site"]] -= d["qty"]
        fixed_value += d["qty"]
    pids, codes, W = _weights(G)
    taken = set(force.values()) | remove
    pids = [p for p in pids if p not in force]
    codes = [c for c in codes if c not in taken]
    W = {(p, c): w for (p, c), w in W.items() if p not in force and c not in taken}

    deadline = t0 + time_limit
    plan_, finished, nodes, upper, comps = {}, True, 0, 0, []
    for comp in _components(G, pids, W, stock, need):
        cp = set(comp)
        Wc = {k: w for k, w in W.items() if k[0] in cp}
        cc = sorted({c for (_, c) in Wc})
        res = _search(G, comp, cc, Wc, stock, need, deadline, node_limit - nodes if node_limit > nodes else 1)
        plan_.update(res["assign"])
        finished = finished and res["finished"]
        nodes += res["nodes"]
        upper += res["root_value"]
        comps.append((cc, res))
    memo = _memo(G)
    if memo is not None and not remove and not force:
        ok = finished and all(r["clean"] for _, r in comps)
        memo.pop("root", None)
        if ok:  # the base plan is proven and feasible without branching: later withdrawals can start from it
            memo["root"] = {"comps": [{"state": r["state"], "assign": dict(r["assign"])} for _, r in comps],
                            "of": {c: k for k, (cc, _) in enumerate(comps) for c in cc}}
    return _result(G, {**plan_, **force}, fixed_value, finished, upper, nodes, t0)


STAGES = (("blankets", "Maximise blankets delivered"), ("urgent", "Maximise urgent verified coverage"),
          ("time", "Minimise total journey time"), ("distance", "Minimise total journey distance"),
          ("resilience", "Keep versatile volunteers free for backup (proxy)"))


def stage_report(res, G, M):
    """Status of each lexicographic level. A level is called proven only if the whole search finished, or - for the
    first level - if the plan already reaches the proven upper bound."""
    out = []
    any_pair = any(G["pairs"].values())
    unknown = any(e["status"] == routing.VERIFY for row in M.values() for e in row.values())
    for key, label in STAGES:
        if not G["pickups"]:
            status, note = INSUFFICIENT, "There are no open pickups."
        elif not any_pair:
            status, note = ((INSUFFICIENT, "No delivery can be proved feasible yet: locations, vehicles or travel times need verification.")
                            if unknown else (INFEASIBLE, "Every volunteer is ruled out for every open pickup."))
        elif res["exact"]:
            status, note = PROVEN, ""
        elif key == "blankets" and res["value"] >= res["upper"]:
            status, note = PROVEN, "The plan reaches the proven upper bound."
        elif key == "blankets":
            status, note = BOUNDED, f"At least {res['value']} and at most {res['upper']} blankets."
        elif key == "urgent":
            status, note = FOUND, "The search was stopped; a better plan may exist."
        else:
            status, note = TIMED_OUT, "Not optimised to completion. The value shown belongs to the best plan found."
        out.append({"key": key, "label": label, "status": status, "note": note})
    return out


# ------------------------------------------------------------------ views on a solved snapshot
def plan_summary(snap, G, M, res):
    assign = res["assign"]
    rows = []
    for pid, c in assign.items():
        e = M[pid][c]
        rows.append({"pickup": pid, "volunteer": c, "qty": G["pickups"][pid]["qty"], "km": e["km_total"], "minutes": e["minutes_total"],
                     "margin_min": e["margin_min"]})
    posted = sum(p["qty"] for p in G["pickups"].values())
    return {
        "assignments": rows, "blankets": res["value"] or 0, "urgent": res["urgent"] or 0, "covered": len(assign),
        "pickups": len(G["pickups"]), "posted": posted, "unassigned_blankets": posted - (res["value"] or 0),
        "km": round(sum(r["km"] for r in rows), 1), "minutes": sum(r["minutes"] for r in rows),
        "deadline_violations": sum(1 for r in rows if r["margin_min"] is not None and r["margin_min"] < 0),
    }


def unassigned_rows(snap, G, M, res):
    out = []
    used = set(res["assign"].values())
    for pid in sorted(G["pickups"]):
        if pid in res["assign"]:
            continue
        row = M[pid]
        ok = G["pairs"].get(pid, [])
        ask = [c for c, e in row.items() if e["status"] == routing.VERIFY]
        if ok:
            why = (f"{len(ok)} volunteer{'s' if len(ok) != 1 else ''} could do this pickup on its own, but the best overall plan "
                   + ("uses them for other pickups." if set(ok) <= used else "needs the stock or the shelter's remaining demand for other pickups."))
            kind = "contested"
        elif ask:
            why = f"No delivery is proved feasible. {len(ask)} volunteer{'s' if len(ask) != 1 else ''} could be coordinated manually after verification."
            kind = "needs_verification"
        else:
            tally = {}
            for e in row.values():
                for r in e["reasons"]:
                    tally[r["label"]] = tally.get(r["label"], 0) + 1
            top = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            why = "No volunteer can complete this pickup. " + ("; ".join(f"{k} ({n})" for k, n in top) + "." if top else "No volunteer is registered.")
            kind = "infeasible"
        out.append({"pickup": pid, "qty": G["pickups"][pid]["qty"], "kind": kind, "why": why, "individually_eligible": ok, "needs_verification": sorted(ask)})
    return out


def rejection_tally(M):
    tally = {}
    for row in M.values():
        for e in row.values():
            for r in e["reasons"]:
                t = tally.setdefault(r["code"], {"code": r["code"], "label": r["label"], "pairs": 0})
                t["pairs"] += 1
    return sorted(tally.values(), key=lambda t: (-t["pairs"], t["label"]))


# ------------------------------------------------------------------ shared work for the what-if questions
def prime(G, base):
    """The problem as a `Problem`, with the optimal state stored so withdrawals can warm-start. Returns it. A plain dict is
    wrapped, so callers that built their own dict get the same speed-up."""
    if not isinstance(G, Problem):
        G = Problem(G)
    if base.get("exact") and "root" not in G.memo and not G.memo.get("primed"):
        G.memo["primed"] = True
        solve(G, time_limit=DEFAULTS["solve_seconds"])
    return G


def sensitivity_for(G, base):
    """The exact shortcut for 'what is lost if ...' questions, or None when it does not apply (see app/sensitivity.py)."""
    memo = _memo(G)
    if memo is None or not base.get("exact"):
        return None
    key = ("sens", id(base))
    hit = memo.get(key)
    if hit is not None and hit[0] is base:
        return hit[1]
    ok, _ = sensitivity.applicable(G, base)
    S = sensitivity.Sensitivity(G, base) if ok else None
    if S is not None and S.value != base.get("value"):
        S = None  # the structure and the plan disagree: do not trust the shortcut
    memo[key] = (base, S)
    return S


# ------------------------------------------------------------------ criticality
def criticality(snap, G, M, base, budget_seconds=DEFAULTS["budget_seconds"]):
    """F - F_without_v for every volunteer with at least one feasible pair, on the same frozen matrix."""
    t0 = time.monotonic()
    G = prime(G, base)
    F = base["value"] or 0
    base_sum = plan_summary(snap, G, M, base)
    codes = sorted({c for row in G["pairs"].values() for c in row})
    used = set(base["assign"].values())
    rows = []
    for c in codes:
        if base["exact"] and c not in used:
            rows.append({"code": c, "criticality": 0, "lower": 0, "upper": 0, "exact": True, "without": F, "inferred": True,
                         "assigned": [], "affected_pickups": [], "affected_shelters": [], "replacements": [], "added_km": 0.0,
                         "added_minutes": 0, "remaining_capacity": None,
                         "why": "Not used in the proven optimal plan, so withdrawing this volunteer cannot reduce what is deliverable."})
            continue
        left = budget_seconds - (time.monotonic() - t0)
        mine = sorted(p for p, w in base["assign"].items() if w == c)
        if left <= 0:
            rows.append({"code": c, "criticality": None, "lower": None, "upper": None, "exact": False, "without": None, "inferred": False,
                         "assigned": mine, "affected_pickups": [], "affected_shelters": [], "replacements": [], "added_km": None,
                         "added_minutes": None, "remaining_capacity": None, "why": "Not calculated: the time budget for this analysis ran out."})
            continue
        res = solve(G, remove={c}, time_limit=min(DEFAULTS["solve_seconds"], left))
        exact = bool(base["exact"] and res["exact"])
        lost = sorted(p for p in base["assign"] if p not in res["assign"])
        after = plan_summary(snap, G, M, res)
        replacements = [{"pickup": p, "volunteer": res["assign"][p], "margin_min": M[p][res["assign"][p]]["margin_min"]}
                        for p in mine if p in res["assign"]]
        busy_after = set(res["assign"].values())
        spare = sum(snap["volunteers"][x]["capacity"] for x in codes if x != c and x not in busy_after)
        lo = max(0, F - res["upper"])
        hi = max(0, base["upper"] - res["value"])
        val = F - res["value"] if exact else None
        if exact and val:
            why = f"Without {c.upper()}, at most {res['value']} of {F} blankets can be delivered in time."
        elif exact:
            why = f"Others can take over: all {F} blankets remain deliverable."
        else:
            why = f"Not proven: the search stopped early. The loss is between {lo} and {hi} blankets."
        rows.append({
            "code": c, "criticality": val, "lower": lo, "upper": hi, "exact": exact, "without": res["value"], "inferred": False,
            "assigned": mine, "affected_pickups": lost, "affected_shelters": sorted({snap["sites"][G["pickups"][p]["site"]]["name"] for p in lost}),
            "replacements": replacements, "added_km": round(after["km"] - base_sum["km"], 1) if not lost else None,
            "added_minutes": (after["minutes"] - base_sum["minutes"]) if not lost else None, "remaining_capacity": spare, "why": why})
    score = lambda r: (0, -r["criticality"]) if r["criticality"] is not None else (1, -(r["lower"] or 0))  # noqa: E731
    rows.sort(key=lambda r: (*score(r), r["code"]))
    prev, rank = None, 0
    for i, r in enumerate(rows, 1):
        if score(r) != prev:
            prev, rank = score(r), i
        r["rank"] = rank
    for r in rows:
        r["tied_with"] = sorted(x["code"] for x in rows if x["rank"] == r["rank"] and x["code"] != r["code"])
    return {"F": F, "rows": rows, "seconds": round(time.monotonic() - t0, 3), "exact": all(r["exact"] for r in rows)}


# ------------------------------------------------------------------ backups
BACKUP_LABEL = {"feasible": "Feasible backup", "feasible_capacity_loss": "Feasible backup with capacity loss", "infeasible": "Infeasible backup",
                "unverified": "Unverified backup", "timeout": "Solver timeout"}


def backups(snap, G, M, base, pid, budget_seconds=4.0):
    """For one assigned pickup: withdraw its volunteer, then force each other candidate onto it and re-solve the rest."""
    t0 = time.monotonic()
    G = prime(G, base)
    w = base["assign"].get(pid)
    if w is None:
        return {"pickup": pid, "assigned": None, "status": "not_assigned", "options": [], "summary": "This pickup is not in the recommended plan, so there is no assignment to back up."}
    F = base["upper"] if base["upper"] is not None else base["value"]
    S = sensitivity_for(G, base)
    opts = []
    for c, e in sorted(M[pid].items()):
        if c == w:
            continue
        row = {"volunteer": c, "after": None, "exact": False, "margin_min": e["margin_min"], "km": e["km_total"], "minutes": e["minutes_total"]}
        if e["status"] == routing.REJECTED:
            row.update(status="infeasible", explanation="; ".join(r["detail"] for r in e["reasons"]), exact=True)
        elif e["status"] == routing.VERIFY:
            row.update(status="unverified", explanation="Cannot be proved feasible yet: " + "; ".join(r["detail"] for r in e["verify"]))
        else:
            left = budget_seconds - (time.monotonic() - t0)
            if left <= 0:
                row.update(status="timeout", explanation=f"The time budget ran out before {c.upper()} could be tested.")
            elif S is not None:  # exact and cheap: one search along alternating paths instead of a whole optimisation
                loss = S.force_backup(pid, w, c)["loss"]
                if loss == 0:
                    row.update(status="feasible", after=F, exact=True, explanation=f"{c.upper()} can take this pickup in time and all {F} blankets stay deliverable.")
                else:
                    row.update(status="feasible_capacity_loss", after=F - loss, exact=True,
                               explanation=f"{c.upper()} can take this pickup in time, but deliverable blankets fall from {F} to {F - loss}.")
            else:
                res = solve(G, remove={w}, force={pid: c}, time_limit=min(DEFAULTS["solve_seconds"], left))
                if res["status"] == "infeasible":
                    row.update(status="infeasible", exact=True, explanation=f"Proved: {c.upper()} cannot take this pickup within the stock and requirement limits.")
                elif res["value"] >= F:
                    row.update(status="feasible", after=res["value"], exact=True, explanation=f"{c.upper()} can take this pickup in time and all {res['value']} blankets stay deliverable.")
                elif res["exact"] and base["exact"]:
                    row.update(status="feasible_capacity_loss", after=res["value"], exact=True, explanation=f"{c.upper()} can take this pickup in time, but deliverable blankets fall from {F} to {res['value']}.")
                else:
                    row.update(status="unverified", after=res["value"], explanation=f"{c.upper()} can take this pickup, but the search did not finish, so the effect on the other pickups is not established.")
        row["label"] = BACKUP_LABEL[row["status"]]
        opts.append(row)
    order = {"feasible": 0, "feasible_capacity_loss": 1, "unverified": 2, "timeout": 3, "infeasible": 4}
    opts.sort(key=lambda o: (order[o["status"]], -(o["after"] or 0), o["minutes"] if o["minutes"] is not None else 10 ** 9, o["volunteer"]))
    kinds = {o["status"] for o in opts}
    if "feasible" in kinds:
        status, text = "covered", f"If {w.upper()} withdraws, {opts[0]['volunteer'].upper()} can take over with no loss of deliverable blankets."
    elif "feasible_capacity_loss" in kinds:
        status, text = "coverage_only", f"If {w.upper()} withdraws, {opts[0]['volunteer'].upper()} can take this pickup, but other deliveries would be lost."
    elif kinds & {"unverified", "timeout"}:
        status, text = "unverified", "No backup is proved yet, but some candidates could not be ruled out. This is not a finding that no backup exists."
    elif opts:
        status, text = "none", f"No other registered volunteer can complete this pickup. All {len(opts)} were checked."
    else:
        status, text = "none", "No other volunteer is registered."
    return {"pickup": pid, "assigned": w, "status": status, "options": opts, "summary": text, "seconds": round(time.monotonic() - t0, 3)}


def backups_all(snap, G, M, base, budget_seconds=8.0):
    """Backup analysis for every assigned pickup, sharing one stored state. {pickup: backups(...)} in pickup order, and the
    time taken. A pickup the time budget did not reach is reported with status 'not_calculated', never guessed."""
    t0 = time.monotonic()
    G = prime(G, base)
    out = {}
    for pid in sorted(base["assign"]):
        left = budget_seconds - (time.monotonic() - t0)
        if left <= 0:
            out[pid] = {"pickup": pid, "assigned": base["assign"][pid], "status": "not_calculated", "options": [],
                        "summary": "Not calculated: the time budget for this analysis ran out."}
            continue
        out[pid] = backups(snap, G, M, base, pid, budget_seconds=left)
    return {"pickups": out, "seconds": round(time.monotonic() - t0, 3),
            "complete": all(r["status"] != "not_calculated" for r in out.values())}


# ------------------------------------------------------------------ recommendations
def recommend(snap, G, M, base, pid):
    """Every registered volunteer for one pickup: ranked eligible candidates first, then the rest with their reasons."""
    p = G["pickups"][pid]
    pick = base["assign"].get(pid)
    elsewhere = {c: q for q, c in base["assign"].items() if q != pid}
    rows = []
    for c, e in M[pid].items():
        v = snap["volunteers"][c]
        row = {"code": c, "status": e["status"], "vehicle": e["vehicle"], "capacity": e["capacity"], "km_to_supplier": e["km_to_supplier"],
               "km_to_shelter": e["km_to_shelter"], "km_total": e["km_total"], "minutes": e["minutes_total"], "journey": e["journey"],
               "margin_min": e["margin_min"], "until": v["until"], "reasons": e["reasons"], "verify": e["verify"],
               "recommended": c == pick, "assigned_elsewhere": elsewhere.get(c), "assignable": False}
        if e["status"] == routing.FEASIBLE:
            row["assignable"] = c not in elsewhere
            if c == pick:
                row["reason"] = "Recommended because this volunteer can carry the complete load, reach the supplier before collection closes, and deliver within the required time window."
            elif c in elsewhere:
                row["reason"] = f"Individually eligible, but the best overall plan uses this volunteer for {elsewhere[c]}."
            elif pick:
                best = M[pid][pick]
                diff = e["minutes_total"] - best["minutes_total"]
                row["reason"] = (f"Eligible alternative, about {diff} min longer than {pick.upper()}." if diff > 0 else
                                 f"Eligible alternative. It is not slower, but {pick.upper()} gives the better plan across all pickups.")
            else:
                row["reason"] = "Individually eligible, but the best overall plan leaves this pickup unassigned."
        elif e["status"] == routing.VERIFY:
            row["reason"] = "Needs verification: " + "; ".join(r["label"] for r in e["verify"]) + "."
        else:
            row["reason"] = "; ".join(r["label"] for r in e["reasons"]) + "."
        rows.append(row)
    rank = {routing.FEASIBLE: 0, routing.VERIFY: 1, routing.REJECTED: 2}
    rows.sort(key=lambda r: (rank[r["status"]], not r["recommended"], bool(r["assigned_elsewhere"]),
                             r["minutes"] if r["minutes"] is not None else 10 ** 9,
                             r["km_to_supplier"] if r["km_to_supplier"] is not None else 10 ** 9, r["code"]))
    feasible_free = [r["code"] for r in rows if r["status"] == routing.FEASIBLE and r["assignable"]]
    for r in rows:
        r["backup_potential"] = ([x for x in feasible_free if x != r["code"]].__len__() if r["status"] == routing.FEASIBLE else None)
    closer = None
    if pick and M[pid][pick]["km_to_supplier"] is not None:
        near = sorted((r for r in rows if r["code"] != pick and r["km_to_supplier"] is not None and r["km_to_supplier"] < M[pid][pick]["km_to_supplier"]),
                      key=lambda r: r["km_to_supplier"])
        if near:
            n = near[0]
            why = n["reason"]
            if n["status"] == routing.REJECTED:
                why = "; ".join(r["detail"] for r in n["reasons"])
            closer = {"code": n["code"], "km_to_supplier": n["km_to_supplier"], "status": n["status"], "why": why}
    return {"pickup": pid, "qty": p["qty"], "urgent": p["urgent"], "recommended": pick, "candidates": rows, "closer": closer,
            "counts": {k: sum(1 for r in rows if r["status"] == k) for k in (routing.FEASIBLE, routing.VERIFY, routing.REJECTED)}}


# ------------------------------------------------------------------ algorithm comparison
def first_eligible(G, M):
    """Baseline A: pickups in id order, each takes the first eligible free volunteer in code order."""
    stock, need, out, used = dict(G["stock"]), dict(G["need"]), {}, set()
    for pid in sorted(G["pickups"]):
        d = G["pickups"][pid]
        for c in G["pairs"].get(pid, []):
            if c not in used and stock.get(d["hub"], 0) >= d["qty"] and need.get(d["site"], 0) >= d["qty"]:
                out[pid] = c
                used.add(c)
                stock[d["hub"]] -= d["qty"]
                need[d["site"]] -= d["qty"]
                break
    return out


def nearest_feasible(G, M):
    """Baseline B: pickups in id order, each takes the eligible free volunteer closest to its collection point."""
    stock, need, out, used = dict(G["stock"]), dict(G["need"]), {}, set()
    for pid in sorted(G["pickups"]):
        d = G["pickups"][pid]
        free = sorted((c for c in G["pairs"].get(pid, []) if c not in used), key=lambda c: (M[pid][c]["km_to_supplier"], c))
        if free and stock.get(d["hub"], 0) >= d["qty"] and need.get(d["site"], 0) >= d["qty"]:
            out[pid] = free[0]
            used.add(free[0])
            stock[d["hub"]] -= d["qty"]
            need[d["site"]] -= d["qty"]
    return out


ALGORITHMS = (("first", "A. First eligible volunteer"), ("nearest", "B. Nearest feasible volunteer"), ("warmlink", "C. WarmLink geographical optimisation"))


def compare(snap, G, M):
    """The three allocators on identical inputs, constraints and eligibility. Only the choosing differs."""
    out = []
    for key, label in ALGORITHMS:
        t0 = time.perf_counter()
        if key == "warmlink":
            res = solve(G)
            assign, exact = res["assign"], res["exact"]
        else:
            assign, exact = (first_eligible if key == "first" else nearest_feasible)(G, M), None
        took = time.perf_counter() - t0
        value = sum(G["pickups"][p]["qty"] for p in assign)
        s = plan_summary(snap, G, M, {"assign": assign, "value": value, "urgent": sum(G["pickups"][p]["qty"] for p in assign if G["pickups"][p]["urgent"])})
        used = set(assign.values())
        cap = sum(snap["volunteers"][c]["capacity"] for c in used)
        backed = sum(1 for p in assign if any(c not in used for c in G["pairs"].get(p, [])))
        out.append({"key": key, "label": label, "blankets": value, "urgent": s["urgent"], "covered": s["covered"], "pickups": s["pickups"],
                    "unfulfilled": s["unassigned_blankets"], "km": s["km"], "minutes": s["minutes"], "deadline_violations": s["deadline_violations"],
                    "km_per_100": round(100 * s["km"] / value, 1) if value else None,
                    "utilisation_pct": round(100 * value / cap) if cap else None,
                    "backup_coverage_pct": round(100 * backed / len(assign)) if assign else None,
                    "runtime_ms": round(took * 1000, 2), "optimality": None if exact is None else (PROVEN if exact else FOUND)})
    return out


# ------------------------------------------------------------------ one call for a snapshot
def analyse(snap, provider, model=None, time_limit=DEFAULTS["solve_seconds"]):
    t0 = time.perf_counter()
    M = travel_matrix.matrix(snap, provider, model)
    t1 = time.perf_counter()
    G = problem(snap, M)
    res = solve(G, time_limit=time_limit)
    return {"matrix": M, "problem": G, "plan": res, "timing": {"matrix_s": round(t1 - t0, 3), "solve_s": round(time.perf_counter() - t1, 3)}}
