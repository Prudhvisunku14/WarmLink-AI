"""Phase 5B.1: exact sensitivity analysis for the blanket-maximising stage of the allocation. DERIVED, READ-ONLY.

THE QUESTION. For an optimal plan: how many blankets stay deliverable if volunteer w withdraws (criticality), or if w
withdraws and volunteer c is made to take w's pickup (backup)? The Phase 5B code answered each by solving the whole
lexicographic optimisation again: one Hungarian solve per question, about 34 ms each at 50 pickups.

WHY A CHEAPER EXACT METHOD EXISTS. When no collection point or shelter is short (sum of posted quantities within stock and
within demand, which the board itself enforces when pickups are posted), the first level of the objective is a plain
bipartite matching in which a pickup is worth its quantity whoever carries it. The pickups that can be matched together
form a transversal matroid, and the plan is a maximum-weight basis of it. Equivalently it is a minimum-cost flow, and the
standard sensitivity result for a flow applies:

  * Removing a matched pair (pickup, volunteer) keeps the rest of the plan optimal (the residual graph only loses arcs).
  * Removing a volunteer c whose pickup q is then unmatched can change the optimum only along ONE alternating path that
    starts at q. If that search reaches a volunteer who is free, q is re-covered and nothing is lost. Otherwise the pickups
    reachable from q compete for one volunteer too few, exactly one of them must be dropped, and the cheapest loss is the
    smallest quantity among them.

So each question costs one graph search (milliseconds) instead of one optimisation. The result is the same number the full
solve would give; tests/test_phase5b1.py proves that on thousands of random instances against an independent exhaustive
solver. When the precondition does not hold (a recount left stock or demand short, or the base plan is not proven optimal),
`applicable()` says so and the caller falls back to the full solver. Nothing is approximated.

What this module does NOT decide: which of several equal-value replacement plans is shortest in time or distance. That
lower-priority part of the objective is still produced by the full solver, on request, for the volunteer being inspected.
"""

from collections import deque


def applicable(G, base):
    """(True, "") when the matching shortcut is exact for this problem and plan, else (False, reason)."""
    if not base.get("exact"):
        return False, "The base plan is not proven optimal, so a shortcut from it would not be exact."
    stock, need = {}, {}
    for pid, d in G["pickups"].items():
        stock[d["hub"]] = stock.get(d["hub"], 0) + d["qty"]
        need[d["site"]] = need.get(d["site"], 0) + d["qty"]
    for hub, total in stock.items():
        if total > G["stock"].get(hub, 0):
            return False, "Open pickups together exceed the stock reported at a collection point."
    for site, total in need.items():
        if total > G["need"].get(site, 0):
            return False, "Open pickups together exceed the demand reported at a shelter."
    return True, ""


class Sensitivity:
    """Answers 'what is lost if ...' for one optimal plan. Build once per (problem, plan); every query is one search."""

    def __init__(self, G, base):
        self.G = G
        self.qty = {p: d["qty"] for p, d in G["pickups"].items()}
        self.assign = dict(base["assign"])
        self.mate = {v: p for p, v in self.assign.items()}
        self.adj = {p: list(G["pairs"].get(p, [])) for p in G["pickups"]}
        self.value = sum(self.qty[p] for p in self.assign)

    # ------------------------------------------------------------------ the one search everything uses
    def _repair(self, start, banned_v, banned_p, mate):
        """The best way to deal with unmatched pickup `start`, given volunteers `banned_v` are gone and pickups `banned_p` are
        out of play, and `mate` {volunteer: pickup} is the current matching.

        Breadth-first over alternating paths. Returns (loss, chain, free_volunteer, dropped):
          loss     blankets that cannot be delivered (0 if `start` is re-covered)
          chain    [(pickup, volunteer), ...] the volunteers each pickup on the path takes over
          free     the free volunteer that completes the path, or None when a pickup has to be dropped
          dropped  the pickup left unserved, or None"""
        q = self.qty
        seen_p = {start}
        via = {}  # pickup reached -> (pickup it was reached from, volunteer used)
        seen_v = set()
        queue = deque([start])
        best = (q[start], start)
        while queue:
            x = queue.popleft()
            for v in self.adj.get(x, ()):
                if v in banned_v or v in seen_v:
                    continue
                seen_v.add(v)
                y = mate.get(v)
                if y is None or y in banned_p:
                    chain = self._chain(via, x, v)
                    return 0, chain, v, None
                if y not in seen_p:
                    seen_p.add(y)
                    via[y] = (x, v)
                    queue.append(y)
                    if (q[y], y) < best:
                        best = (q[y], y)
        loss, dropped = best
        return loss, self._chain(via, dropped, None), None, dropped

    @staticmethod
    def _chain(via, last, final_volunteer):
        """Pickups on the alternating path from the start to `last`, each with the volunteer it moves onto."""
        out, node = [], last
        if final_volunteer is not None:
            out.append((node, final_volunteer))
        while node in via:
            x, v = via[node]
            out.append((x, v))
            node = x
        out.reverse()
        return out

    # ------------------------------------------------------------------ questions
    def remove_volunteer(self, w):
        """Loss and the replacement plan if volunteer `w` withdraws. A volunteer who carries nothing loses nothing."""
        p = self.mate.get(w)
        if p is None:
            return {"loss": 0, "assign": dict(self.assign), "dropped": None, "augmented": False, "chain": []}
        mate = {v: x for v, x in self.mate.items() if v != w}
        loss, chain, free, dropped = self._repair(p, {w}, set(), mate)
        new = {x: v for x, v in self.assign.items() if x != p}
        for x, v in chain:
            new[x] = v
        if dropped:
            new.pop(dropped, None)
        return {"loss": loss, "assign": new, "dropped": dropped, "augmented": free is not None, "chain": chain}

    def force_backup(self, pid, w, c):
        """w (who carries `pid`) withdraws and volunteer c is made to carry `pid` instead. c may be free or carrying another
        pickup. The returned loss is relative to the original plan."""
        q_ = self.mate.get(c)
        if q_ is None:  # a free volunteer simply takes over: nothing else changes
            new = dict(self.assign)
            new[pid] = c
            return {"loss": 0, "assign": new, "dropped": None, "augmented": True, "chain": []}
        banned_v, banned_p = {w, c}, {pid}
        mate = {v: x for v, x in self.mate.items() if v not in banned_v and x not in banned_p}
        loss, chain, free, dropped = self._repair(q_, banned_v, banned_p, mate)
        new = {x: v for x, v in self.assign.items() if x not in (pid, q_)}
        for x, v in chain:
            new[x] = v
        if dropped:
            new.pop(dropped, None)
        new[pid] = c
        return {"loss": loss, "assign": new, "dropped": dropped, "augmented": free is not None, "chain": chain}
