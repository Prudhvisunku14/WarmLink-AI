"""Phase 5B: what the HTTP layer serves for routing, matching and simulation.

`Routes` is created once by run.py. Every method takes one snapshot of the stored records and works from that. Nothing
here writes to the board or the demand store. Officer payloads may contain coordinates; `mine` (the volunteer's own
view) never contains a collection point's name or position until that volunteer holds the reservation.
"""

import threading
import time
from collections import OrderedDict
from datetime import timedelta

import access
import allocation
import analysis
import eligibility
import geo_optimise as go
import multistop
import optimise
import plan
import reallocation
import route_provider
import routing
import simulation
import traffic as traffic_mod
import travel_matrix
from auth import AuthError

from eligibility import GATE_CODES, VOLUNTEER_REASON, volunteer_reasons  # noqa: E402,F401  (kept importable from here)


def json_key(x):
    """A short identity for the reference plan, so cached proposals are never served against a different reference."""
    import hashlib
    import json
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:12] if x else ""



BANDS = ((2, "up to 2 km"), (5, "2 to 5 km"), (10, "5 to 10 km"), (15, "10 to 15 km"), (20, "15 to 20 km"), (30, "20 to 30 km"))


def distance_band(km):
    """A coarse band for a distance a volunteer is shown BEFORE claiming. The collection point stays hidden until then, and a precise distance from a
    volunteer's known starting area would locate it, so only a band is given: `km` is the band's upper edge (an integer) and `label` says it in words."""
    if km is None:
        return None, None
    for edge, label in BANDS:
        if km <= edge:
            return edge, label
    return 31, "more than 30 km"


class Routes:
    def __init__(self, store, demand, auth, demo=False, profile_of=None, roster=None, provider=None, model=None):
        self.store, self.demand, self.auth, self.demo = store, demand, auth, demo
        self.profile_of, self.roster = profile_of, roster
        self.model = model or route_provider.TravelModel.load()
        self.provider = provider or route_provider.choose(demo, self.model)
        self.ready = threading.Event()  # set once the first set of routes is computed (immediately for cheap providers)
        if not self.provider.expensive:
            self.ready.set()
        self.analyses = analysis.Analyses()
        self._solved_cache = OrderedDict()  # digest of a frozen snapshot -> its analysis; the optimal plan is computed once per snapshot
        self._solved_lock = threading.Lock()
        self._journey_cache = OrderedDict()  # digest of a frozen snapshot -> its multi-stop proposal
        self._journey_legs = OrderedDict()
        self._re_lock = threading.Lock()
        self._re = {"ident": None, "since": 0.0, "seen": False}  # debounce state: which records the last request saw, and since when
        self._ref = None            # the reference plan an officer last reviewed (in memory; persisted when a decision is made)
        self._re_cache = OrderedDict()
        self._base = self.provider                     # the provider before any simulated traffic scenario is applied
        self._traffic = traffic_mod.NORMAL
        self._closure_note = ""
        self._restore_traffic()

    def warm(self):
        """Compute the routes for the current board in the background at start-up, so the first officer screen is not the one that waits."""
        try:
            self._solved()
        except Exception as exc:  # a warm-up failure must never stop the server; the first real request will report it
            print("Route warm-up skipped:", type(exc).__name__, flush=True)
        finally:
            self.ready.set()

    def status(self):
        return {"ready": self.ready.is_set(), "provider": self.provider.describe(), "matrix": dict(travel_matrix.LAST), "analyses": self.analyses.status()}

    # ------------------------------------------------------------------ snapshot
    def _profile(self, kind, key):
        base = {}
        if self.roster:
            base = dict(self.roster()(kind, key) or {})
        owner = self.auth.owner_of(kind, key)
        ident = self.auth.get(owner) if owner else None
        if ident:
            base.update({k: v for k, v in ident.profile.items() if v not in (None, "")})
        return base or None

    def _account(self, code):
        owner = self.auth.owner_of("volunteer", code)
        ident = self.auth.get(owner) if owner else None
        if ident:
            return ident.status
        if self.demo and self.roster and self.roster()("volunteer", code):
            return "simulated"
        return "unlinked"

    def snapshot(self, doc=None):
        snap = travel_matrix.snapshot(doc if doc is not None else self.store.get(), self.demand, plan.current(),
                                      self.profile_of or self._profile, self._account)
        if self.demo:  # simulated road closures belong to demonstration scenario M and exist nowhere else
            snap["blocked"] = [x for x in (self.demand.meta_get("demo_blocked", []) or []) if x[0] in snap["pickups"]]
        return snap

    def _analyse(self, snap):
        """The optimal plan for one frozen snapshot, computed once and shared by every question asked about it."""
        key = travel_matrix.digest(snap, self.provider)
        with self._solved_lock:
            hit = self._solved_cache.get(key)
            if hit is not None:
                self._solved_cache.move_to_end(key)
                return key, hit
        A = go.analyse(snap, self.provider, self.model)
        if A["plan"]["exact"] or not self.provider.expensive:
            with self._solved_lock:
                self._solved_cache[key] = A
                while len(self._solved_cache) > 6:
                    self._solved_cache.popitem(last=False)
        return key, A

    def _solved(self):
        snap = self.snapshot()
        return snap, self._analyse(snap)[1]

    def _pending(self, what):
        """What a screen is told while the first road routes are still being computed. Nothing is guessed in the meantime."""
        return {"pending": True, "demo": self.demo, "provider": self.provider.describe(),
                "analysis": {"state": analysis.CALCULATING, "label": analysis.LABEL[analysis.CALCULATING], "current": True,
                             "message": f"Road routes are being computed for the first time ({what}). This takes a short while and is not repeated."}}


    # ------------------------------------------------------------------ simulated traffic (Demo Mode only)
    def _traffic_key(self):
        return "" if self._traffic is traffic_mod.NORMAL else self._traffic.key

    def _restore_traffic(self):
        """A demonstration scenario survives a restart. Nothing is restored in Live Mode, which never has a simulated scenario."""
        if not self.demo:
            return
        saved = self.demand.meta_get("demo_traffic")
        if not saved or saved.get("key") in (None, "", "normal"):
            return
        try:
            self._apply_traffic(saved["key"], saved.get("segments"))
        except AuthError:
            self.demand.meta_set("demo_traffic", None)  # a scenario this provider cannot reproduce is dropped, not half-applied

    def traffic(self):
        """The three kinds of traffic information, what each can do here, and which one is in force. Officer view."""
        base = self._base
        graph = hasattr(base, "with_traffic")
        timed = bool(getattr(base, "has_duration", False))
        osrm = isinstance(base, route_provider.OsrmProvider)
        live = traffic_mod.LiveTrafficProvider()
        can_scenarios = self.demo and timed and not osrm
        why = None if can_scenarios else ("Traffic scenarios are available in Demo Mode only." if not self.demo
                                          else "A locally hosted OSRM engine cannot apply a simulated scenario." if osrm
                                          else "Straight-line distances carry no travel time, so a scenario would change nothing.")
        closure_ok = self.demo and graph
        scenarios = []
        for k, t in traffic_mod.SCENARIOS.items():
            if k == "normal":
                continue
            scenarios.append({**t.public(), "available": can_scenarios, "why": why})
        scenarios.append({"key": traffic_mod.CLOSURE, "label": "Temporary road closure (simulated)", "mode": "simulated", "simulated": True, "available": closure_ok,
                          "note": "Closes real road segments on the road network and finds the genuinely different route.",
                          "why": None if closure_ok else ("Traffic scenarios are available in Demo Mode only." if not self.demo else
                                                           "Needs a loaded road network. With the straight-line or simulated estimates no alternative path is calculated, so none is claimed.")})
        current = self._traffic.public() if self._traffic is not traffic_mod.NORMAL else {**traffic_mod.NORMAL.public(), "key": "normal"}
        return {"demo": self.demo, "editable": self.demo, "provider": self.provider.describe(), "current": current,
                "closure": self._closure_note or None,
                "modes": [{**live.describe(), "key": "live_traffic", "active": False},
                          {"key": "road_network", "label": traffic_mod.MODES["road_network"], "available": timed, "active": self._traffic is traffic_mod.NORMAL,
                           "note": "Travel times come from the road network's own class speeds, or from the estimate in Demo Mode. No traffic is applied."},
                          {"key": "simulated", "label": traffic_mod.MODES["simulated"], "available": can_scenarios, "active": self._traffic is not traffic_mod.NORMAL,
                           "note": "Documented multipliers applied to estimated travel times. Always labelled simulated, never live.", "why": why}],
                "scenarios": scenarios}

    def _apply_traffic(self, key, segments=None, pickup=None):
        """Switch the provider to a scenario. Returns a plain description. Raises AuthError when this provider cannot honestly do it."""
        base = self._base
        if key in (None, "", "normal", "road_network", "none"):
            self.provider, self._traffic, self._closure_note = base, traffic_mod.NORMAL, ""
            return "Traffic scenario cleared."
        if not getattr(base, "has_duration", False):
            raise AuthError("Straight-line distances carry no travel time, so a traffic scenario would change nothing.", 409, "no_travel_time")
        if isinstance(base, route_provider.OsrmProvider):
            raise AuthError("A locally hosted OSRM engine cannot apply a simulated scenario.", 409, "traffic_unsupported")
        if key == traffic_mod.CLOSURE:
            if not hasattr(base, "closure_on_route"):
                raise AuthError("A road closure needs a loaded road network. With estimates there is no alternative path to find, so none is claimed. "
                                "Mark a route unavailable in the What-If Simulator instead.", 409, "closure_not_modelled")
            if segments:
                t = base.graph.closure(segments, traffic_mod.CLOSURE, "Temporary road closure (simulated)")
                note = f"{len(set(segments))} road segment(s) closed in the simulation."
            else:
                a, b, vehicle = self._closure_target(pickup)
                t, note = base.closure_on_route(a, b, vehicle, key=traffic_mod.CLOSURE)
                if t is None:
                    raise AuthError(note, 409, "closure_unavailable")
            self.provider, self._traffic, self._closure_note = base.with_traffic(t), t, note
            return note
        if key not in traffic_mod.SCENARIOS:
            raise AuthError("Choose one of: " + ", ".join(k for k in traffic_mod.SCENARIOS if k != "normal") + ", " + traffic_mod.CLOSURE + ", or normal.", 400, "invalid")
        t = traffic_mod.SCENARIOS[key]
        self.provider = base.with_traffic(t) if hasattr(base, "with_traffic") else route_provider.TrafficProvider(base, t)
        self._traffic, self._closure_note = t, ""
        return t.note

    def _closure_target(self, pickup=None):
        """The leg to close: the collection-to-shelter leg of `pickup` if one is named, otherwise the longest such leg among the planned pickups."""
        snap, A = self._solved()
        best = None
        for pid, code in sorted(A["plan"]["assign"].items()):
            if pickup and pid != pickup:
                continue
            p = snap["pickups"][pid]
            a, b = (snap["hubs"].get(p["hub"]) or {}).get("loc"), (snap["sites"].get(p["site"]) or {}).get("loc")
            km = A["matrix"][pid][code].get("km_to_shelter") or 0
            if a and b and (best is None or km > best[0]):
                best = (km, a, b, snap["volunteers"][code]["vehicle"])
        if best is None and pickup and pickup in snap["pickups"]:  # the named pickup is not in the plan: close its leg for a car, the commonest vehicle
            p = snap["pickups"][pickup]
            a, b = (snap["hubs"].get(p["hub"]) or {}).get("loc"), (snap["sites"].get(p["site"]) or {}).get("loc")
            if a and b:
                best = (0, a, b, "car")
        if best is None:
            raise AuthError("There is no planned delivery whose route could be closed.", 409, "closure_unavailable")
        return best[1], best[2], best[3]

    def set_traffic(self, identity, body):
        """Demo Mode: choose the simulated traffic scenario. Changes how long routes take; every plan, ETA, ranking, alternative and backup is
        recalculated from the new times. It writes nothing to the board and never touches a reservation."""
        if not self.demo:
            raise AuthError("Traffic scenarios are for the demonstration only. Live Mode shows road-network times with no traffic.", 403, "demo_only")
        key = (body or {}).get("scenario")
        if not isinstance(key, str) or len(key) > 40:
            raise AuthError("Choose a scenario.", 400, "invalid")
        pickup = (body or {}).get("pickup")
        note = self._apply_traffic(key, pickup=pickup if isinstance(pickup, str) and len(pickup) < 40 else None)
        with self._solved_lock:
            self._solved_cache.clear()
            self._re_cache.clear()
            self._journey_cache.clear()
            self._journey_legs.clear()
        with self._re_lock:
            self._re["since"] = time.monotonic()  # the plan is re-solved once, after the change has settled
        saved = {"key": "normal" if self._traffic is traffic_mod.NORMAL else traffic_mod.CLOSURE if self._traffic.closed else self._traffic.key,
                 "segments": sorted(self._traffic.closed) if self._traffic.closed else []}
        self.demand.meta_set("demo_traffic", saved)
        self.auth.audit(identity.id, "traffic_scenario", saved["key"], note[:120])
        return self.traffic()

    # ------------------------------------------------------------------ Duty Officer
    def intelligence(self, wait=None):
        if wait is not None and self.provider.expensive and not self.ready.is_set():
            return self._pending("allocation")
        t0 = time.perf_counter()
        doc = self.store.get()
        snap = self.snapshot(doc)
        A = self._analyse(snap)[1]
        M, G, res = A["matrix"], A["problem"], A["plan"]
        summary = go.plan_summary(snap, G, M, res)
        by = {r["pickup"]: r for r in summary["assignments"]}
        rows, risk = [], 0
        for pid, p in sorted(snap["pickups"].items(), key=lambda kv: (kv[1]["deliver"], kv[0])):
            H, S = snap["hubs"].get(p["hub"], {}), snap["sites"].get(p["site"], {})
            counts = {k: sum(1 for e in M[pid].values() if e["status"] == k) for k in (routing.FEASIBLE, routing.VERIFY, routing.REJECTED)}
            a = by.get(pid)
            free_backups = sum(1 for c in G["pairs"].get(pid, []) if c not in set(res["assign"].values()))
            at_risk = bool(a and ((a["margin_min"] is not None and a["margin_min"] < 120) or counts[routing.FEASIBLE] < 2))
            risk += at_risk
            v = snap["volunteers"].get(a["volunteer"]) if a else None
            rows.append({
                "id": pid, "qty": p["qty"], "pickup_by": p["by"], "deliver_by": p["deliver"],
                "hub": p["hub"], "hub_name": H.get("name", p["hub"]), "hub_area": H.get("area", ""),
                "site": p["site"], "site_name": S.get("name", p["site"]), "urgency": S.get("urgency", ""),
                "volunteer": a["volunteer"] if a else None, "vehicle": v["vehicle"] if v else None,
                "km": a["km"] if a else None, "minutes": a["minutes"] if a else None, "margin_min": a["margin_min"] if a else None,
                "eligible": counts[routing.FEASIBLE], "verify": counts[routing.VERIFY], "rejected": counts[routing.REJECTED],
                "free_backups": free_backups, "at_risk": at_risk,
                "state": "planned" if a else "contested" if counts[routing.FEASIBLE] else "verify" if counts[routing.VERIFY] else "infeasible",
            })
        alloc = allocation.build(doc, snap, A, self.provider, self.demo)
        cap = alloc["metrics"]["capacity_only"]
        window_only = None if not snap["pickups"] or cap["blankets"] is None else {
            "blankets": cap["blankets"], "upper": cap["upper"], "exact": cap["exact"], "covered": cap["pickups_covered"]}
        eligible = {c for codes in G["pairs"].values() for c in codes}
        return {
            "revision": snap["revision"], "calculated_at": snap["now"], "provider": self.provider.describe(), "demo": self.demo,
            "digest": travel_matrix.digest(snap, self.provider)[:16],
            "metrics": {"open_pickups": len(snap["pickups"]), "eligible_volunteers": len(eligible), "registered_volunteers": len(snap["volunteers"]),
                        "feasible_deliveries": summary["covered"], "at_risk": risk, "km": summary["km"], "minutes": summary["minutes"],
                        "unassigned_blankets": summary["unassigned_blankets"], "planned_blankets": summary["blankets"], "posted_blankets": summary["posted"]},
            "pickups": rows, "stages": go.stage_report(res, G, M), "unassigned": go.unassigned_rows(snap, G, M, res),
            "rejections": go.rejection_tally(M),
            "comparison": {"window_only": window_only, "geographical": {"blankets": summary["blankets"], "upper": res["upper"], "exact": res["exact"], "covered": summary["covered"]}},
            "solver": {"status": res["status"], "exact": res["exact"], "nodes": res["nodes"], **A["timing"], "total_s": round(time.perf_counter() - t0, 3)},
            "bounds": {"value": res["value"], "upper": res["upper"]}, "allocation": alloc,
            "analysis": {"state": analysis.COMPLETED, "label": analysis.LABEL[analysis.COMPLETED], "current": True},
        }

    def allocation(self, wait=None):
        """The unified allocation summary: the five labelled metrics, the explanation of the difference between the capacity-only and
        the geographic figures, and per-pickup exclusion reasons, all from one canonical snapshot."""
        if wait is not None and self.provider.expensive and not self.ready.is_set():
            return self._pending("allocation")
        doc = self.store.get()
        snap = self.snapshot(doc)
        A = self._analyse(snap)[1]
        return {**allocation.build(doc, snap, A, self.provider, self.demo), "analysis": {"state": analysis.COMPLETED, "label": analysis.LABEL[analysis.COMPLETED], "current": True}}

    def _proposal(self, snap):
        """(digest, multi-stop proposal) for one frozen snapshot, computed once and shared by every screen that asks."""
        key, A = self._analyse(snap)
        with self._solved_lock:
            proposal = self._journey_cache.get(key)
        if proposal is None:
            proposal = multistop.plan(snap, A, self.provider, self.model)
            with self._solved_lock:
                self._journey_cache[key] = proposal
                while len(self._journey_cache) > 6:
                    self._journey_cache.popitem(last=False)
        return key, proposal

    def journeys(self, wait=None):
        """Multi-stop trips proposed on top of the optimal single-delivery plan, with the trips already confirmed. Read-only: nothing is
        reserved until an officer assigns a trip (or a volunteer claims one), and that goes through the same check as a single pickup."""
        if wait is not None and self.provider.expensive and not self.ready.is_set():
            return self._pending("multi-stop trips")
        doc = self.store.get()
        snap = self.snapshot(doc)
        key, proposal = self._proposal(snap)
        with self._solved_lock:
            legs = self._journey_legs.get(key)
        if legs is None:  # geometry for the map, only for the multi-stop trips (a handful), computed once per snapshot
            legs = {r["volunteer"]: multistop.trip_legs(snap, r, self.provider) for r in proposal["multi"]}
            with self._solved_lock:
                self._journey_legs[key] = legs
                while len(self._journey_legs) > 6:
                    self._journey_legs.popitem(last=False)
        shown = {**proposal, "multi": [{**r, "legs": legs.get(r["volunteer"])} for r in proposal["multi"]]}
        return {"revision": snap["revision"], "calculated_at": snap["now"], "provider": self.provider.describe(), "demo": self.demo,
                "digest": key[:16] if isinstance(key, str) else str(key)[:16], "proposal": shown, "active": self._active_journeys(doc, snap),
                "analysis": {"state": analysis.COMPLETED, "label": analysis.LABEL[analysis.COMPLETED], "current": True}}

    # ------------------------------------------------------------------ dynamic reallocation
    def _reference(self, cur):
        """The plan an officer last reviewed. Until a decision is made it is the plan as first seen by this process, so a GET never writes."""
        if self._ref is None:
            self._ref = self.demand.meta_get("realloc_reference") or cur
        return self._ref

    def reallocation(self, wait=None):
        """The revised plan against the one an officer last reviewed, and the confirmed reservations that need a decision. Read-only.
        A burst of changes is answered once: while the records are still changing the reply says so and no recalculation is started."""
        if wait is not None and self.provider.expensive and not self.ready.is_set():
            return self._pending("reallocation")
        doc = self.store.get()
        snap = self.snapshot(doc)
        ident = travel_matrix.digest({**snap, "now": ""}, self.provider)  # the RECORDS, not the clock: time passing is not an event
        now = time.monotonic()
        with self._re_lock:
            if self._re["ident"] != ident:  # the records changed: start the quiet period again
                self._re["ident"], self._re["since"] = ident, now
            settling = self._re["seen"] and now - self._re["since"] < reallocation.DEBOUNCE_S  # the first request is never held back
            if not settling:
                self._re["seen"] = True
        if settling:
            return {"pending": True, "debounced": True, "demo": self.demo, "retry_after_s": reallocation.DEBOUNCE_S,
                    "analysis": {"state": analysis.PENDING, "label": analysis.LABEL[analysis.PENDING], "current": True,
                                 "message": "The records are still changing. The plan is recalculated once, when they settle."}}
        key, A = self._analyse(snap)
        cache_key = (key, json_key(self._ref))
        with self._solved_lock:
            hit = self._re_cache.get(cache_key)
        if hit is None:
            cur = reallocation.summarise(snap, A, doc, self._traffic_key())
            base = self._reference(cur)
            prop = reallocation.propose(base, cur, snap, A, doc)
            alerts = reallocation.commitment_alerts(doc, snap, self.provider, self.model)
            hit = {"revision": snap["revision"], "calculated_at": snap["now"], "ident": ident, "reference": {k: base[k] for k in ("revision", "at", "blankets", "covered")},
                   "current": {k: cur[k] for k in ("revision", "at", "blankets", "covered")}, "proposal": prop, "alerts": alerts}
            with self._solved_lock:
                self._re_cache[cache_key] = hit
                while len(self._re_cache) > 6:
                    self._re_cache.popitem(last=False)
        decisions = self.demand.meta_get("realloc_decisions", []) or []
        dismissed = self.demand.meta_get("realloc_dismissed") == hit["ident"]
        return {**hit, "digest": hit["ident"][:16], "demo": self.demo, "provider": self.provider.describe(), "dismissed": dismissed,
                "has_changes": bool(hit["proposal"]["events"] or hit["proposal"]["changes"] or hit["alerts"]),
                "decisions": decisions[-5:][::-1],
                "analysis": {"state": analysis.COMPLETED, "label": analysis.LABEL[analysis.COMPLETED], "current": True}}

    def reallocation_decision(self, identity, body):
        """An officer's decision on the revised plan. Approving makes it the new reference; rejecting hides it until the records change again.
        Neither changes a reservation or custody. The decision is recorded in the audit log and in the decisions kept for display."""
        decision = (body or {}).get("decision")
        if decision not in ("approve", "reject"):
            raise AuthError("Choose approve or reject.", 400, "invalid")
        doc = self.store.get()
        snap = self.snapshot(doc)
        ident = travel_matrix.digest({**snap, "now": ""}, self.provider)
        if not isinstance(body.get("digest"), str) or not ident.startswith(body["digest"]) or len(body["digest"]) < 8:
            raise AuthError("The records changed since this proposal was drawn. Review the latest one.", 409, "stale_proposal")
        key, A = self._analyse(snap)
        cur = reallocation.summarise(snap, A, doc, self._traffic_key())
        base = self._reference(cur)
        prop = reallocation.propose(base, cur, snap, A, doc)
        record = {"time": snap["now"], "officer": identity.code, "decision": decision, "digest": ident[:16], "revision": snap["revision"],
                  "events": len(prop["events"]), "changes": len(prop["changes"]), "lost": prop["totals"]["lost_blankets"], "recovered": prop["totals"]["recovered_blankets"]}
        if decision == "approve":
            self.demand.meta_set("realloc_reference", cur)
            self._ref = cur
            self.demand.meta_set("realloc_dismissed", None)
        else:
            self.demand.meta_set("realloc_dismissed", ident)
        self.demand.meta_set("realloc_decisions", ((self.demand.meta_get("realloc_decisions", []) or []) + [record])[-reallocation.KEEP_DECISIONS:])
        self.auth.audit(identity.id, {"approve": "reallocation_approved", "reject": "reallocation_rejected"}[decision], ident[:16], f"{len(prop['changes'])} changes, {prop['totals']['lost_blankets']} lost, {prop['totals']['recovered_blankets']} recovered")
        with self._solved_lock:
            self._re_cache.clear()
        return self.reallocation()

    def _active_journeys(self, doc, snap):
        """The confirmed multi-stop trips: who carries what, and how far each stop has got. Officer view."""
        out = []
        for jid, j in sorted((doc.get("journeys") or {}).items()):
            if j.get("closed"):
                continue
            rows = []
            for s in j["stops"]:
                key, t = next(((k, x) for k, x in doc["trips"].items() if x.get("id") == s["delivery"]), (None, None))
                site = snap["sites"].get(s["site"]) or {}
                rows.append({"seq": s["seq"], "delivery": s["delivery"], "pickup": s["pickup"], "site": s["site"], "site_name": site.get("name", s["site"]),
                             "qty": s["qty"], "state": t["state"] if t else "closed", "delivered": t.get("delivered", 0) if t else s["qty"]})
            hub = snap["hubs"].get(j["hub"]) or {}
            out.append({"id": jid, "driver": j["driver"], "hub": j["hub"], "hub_name": hub.get("name", j["hub"]), "load": j["load"], "created": j.get("created"),
                        "stops": rows, "by": j.get("by")})
        return out

    def pickup(self, pid):
        snap, A = self._solved()
        if pid not in snap["pickups"]:
            raise AuthError("That pickup is no longer open.", 404, "not_found")
        M, G, res = A["matrix"], A["problem"], A["plan"]
        rec = go.recommend(snap, G, M, res, pid)
        p = snap["pickups"][pid]
        H, S = snap["hubs"].get(p["hub"], {}), snap["sites"].get(p["site"], {})
        routes = []
        shown = [r for r in rec["candidates"] if r["recommended"]][:1] + [r for r in rec["candidates"] if not r["recommended"] and r["status"] == routing.FEASIBLE][:3]
        shown += [r for r in rec["candidates"] if r["status"] == routing.REJECTED and r["km_to_supplier"] is not None][:2]
        for r in shown:
            e = M[pid][r["code"]]
            routes.append({"code": r["code"], "role": "recommended" if r["recommended"] else "alternative" if r["status"] == routing.FEASIBLE else "infeasible",
                           "start": snap["volunteers"][r["code"]]["loc"], "legs": e["legs"]})
        return {"revision": snap["revision"], "calculated_at": snap["now"], "provider": self.provider.describe(), "demo": self.demo, **rec,
                "hub": {"name": H.get("name", p["hub"]), "area": H.get("area", ""), "loc": H.get("loc"), "window": H.get("window", "")},
                "site": {"name": S.get("name", p["site"]), "loc": S.get("loc"), "urgency": S.get("urgency", "")},
                "pickup_by": p["by"], "deliver_by": p["deliver"], "routes": routes,
                "backup": go.backups(snap, G, M, res, pid)}

    def _analysis_meta(self, rec):
        return {k: rec[k] for k in ("state", "label", "stale", "current", "snapshot", "version", "seconds", "budget_s", "message")}

    def criticality(self, wait=None, budget=8.0):
        """Volunteer criticality as a background analysis of one snapshot. `wait` seconds are spent waiting for it (None: until it
        finishes); the status says whether what comes back is complete."""
        if wait is not None and self.provider.expensive and not self.ready.is_set():
            return self._pending("criticality")
        snap = self.snapshot()
        key, A = self._analyse(snap)

        def run(budget_s):
            out = go.criticality(snap, A["problem"], A["matrix"], A["plan"], budget_seconds=budget_s)
            known = [r for r in out["rows"] if r["lower"] is not None]
            state = (analysis.COMPLETED if len(known) == len(out["rows"]) else analysis.PARTIAL if known else analysis.TIMED_OUT)
            note = "" if state == analysis.COMPLETED else f"{len(out['rows']) - len(known)} of {len(out['rows'])} volunteers were not reached within the time budget."
            return out, state, note

        rec = self.analyses.request("criticality", "criticality:" + key, (snap["revision"], snap["now"]), run, budget=budget, wait=wait)
        out = rec["payload"] or {"F": None, "rows": [], "seconds": None, "exact": False}
        return {"revision": snap["revision"], "calculated_at": snap["now"], "provider": self.provider.describe(), "demo": self.demo,
                **out, "analysis": self._analysis_meta(rec)}

    def backups(self, wait=None, budget=8.0):
        """Backup readiness for every pickup in the recommended plan, as a background analysis of one snapshot."""
        if wait is not None and self.provider.expensive and not self.ready.is_set():
            return self._pending("backups")
        snap = self.snapshot()
        key, A = self._analyse(snap)

        def run(budget_s):
            out = go.backups_all(snap, A["problem"], A["matrix"], A["plan"], budget_seconds=budget_s)
            rows = out["pickups"]
            done = [r for r in rows.values() if r["status"] != "not_calculated"]
            state = (analysis.COMPLETED if len(done) == len(rows) else analysis.PARTIAL if done else analysis.TIMED_OUT)
            note = "" if state == analysis.COMPLETED else f"{len(rows) - len(done)} of {len(rows)} pickups were not reached within the time budget."
            return out, state, note

        rec = self.analyses.request("backups", "backups:" + key, (snap["revision"], snap["now"]), run, budget=budget, wait=wait)
        out = rec["payload"] or {"pickups": {}, "seconds": None, "complete": False}
        tally = {}
        for r in out["pickups"].values():
            tally[r["status"]] = tally.get(r["status"], 0) + 1
        return {"revision": snap["revision"], "calculated_at": snap["now"], "provider": self.provider.describe(), "demo": self.demo,
                **out, "tally": tally, "analysis": self._analysis_meta(rec)}

    def compare(self):
        snap, A = self._solved()
        return {"revision": snap["revision"], "calculated_at": snap["now"], "provider": self.provider.describe(), "demo": self.demo,
                "pickups": len(snap["pickups"]), "volunteers": len(snap["volunteers"]), "rows": go.compare(snap, A["problem"], A["matrix"])}

    def options(self):
        return {**simulation.options(self.snapshot()), "demo": self.demo, "provider": self.provider.describe()}

    def simulate(self, body):
        snap = self.snapshot()
        try:
            out = simulation.run(snap, body, self.provider, self.model)
        except simulation.Invalid as exc:
            raise AuthError(str(exc), 400, "scenario") from None
        return {**out, "demo": self.demo}

    # ------------------------------------------------------------------ claim-time revalidation
    def gate(self, cmd, identity=None):
        """The journey check for every command that reserves a pickup for a volunteer (claim, officer assign, ...), as a verdict
        dict (see app/eligibility.py). Runs BEFORE the board transaction starts, so no routing work is ever done inside it."""
        doc = self.store.get()
        snap = self.snapshot(doc)
        officer = bool(identity and identity.role == "duty_officer")
        if cmd.get("action") in ("journey_claim", "journey_assign"):
            return eligibility.judge_journey(snap, doc, cmd, self.provider, self.model, officer)
        if cmd.get("action") == "reallocate":
            try:
                _, t = plan.find_trip(doc, {"delivery": cmd.get("delivery")})
            except plan.Conflict:
                return eligibility.judge(snap, doc, {}, self.provider, self.model, officer)  # the board gives the right refusal
            if t.get("pickup") is None or t["state"] != "reserved" or t.get("journey"):
                return eligibility.judge(snap, doc, {}, self.provider, self.model, officer)
            released = reallocation.released_snapshot(doc, snap, t)
            if released is None:
                return eligibility.judge(snap, doc, {}, self.provider, self.model, officer)
            return eligibility.judge(released, doc, {**cmd, "pickup": t["pickup"]}, self.provider, self.model, officer)
        return eligibility.judge(snap, doc, cmd, self.provider, self.model, officer)

    def claim_gate(self, cmd):
        """Reason this claim must be refused on geographical or timing grounds, or None (the Phase 5B interface)."""
        return self.gate(cmd)["refusal"]

    # ------------------------------------------------------------------ volunteer's own view
    def mine(self, identity):
        key = access.key_of(identity.code)
        doc = self.store.get()
        view = access.volunteer_view(identity, doc, self.auth)
        snap = self.snapshot(doc)
        pickups = {}
        for row in view["open_pickups"]:
            pid = row["id"]
            if pid not in snap["pickups"] or key not in snap["volunteers"]:
                continue
            e = routing.evaluate(snap, pid, key, self.provider, self.model)
            p = snap["pickups"][pid]
            j = e["journey"]
            site = snap["sites"].get(p["site"], {})
            text = {routing.FEASIBLE: "You can carry the whole load, reach the collection point in time and deliver before the deadline.",
                    routing.VERIFY: "This fits your capacity and times. Confirm the journey yourself before claiming: " + "; ".join(r["label"].lower() for r in e["verify"]) + ".",
                    routing.REJECTED: volunteer_reasons(e["reasons"])}[e["status"]]
            # Only a distance band and a five-minute time are given, and no leg, so the hidden collection point cannot be located from them.
            pickups[pid] = {
                "status": e["status"], "explanation": text, "claimable": not any(r["code"] in GATE_CODES for r in e["reasons"]),
                "km": distance_band(e["km_total"])[0], "km_band": distance_band(e["km_total"])[1],
                "minutes": None if e["minutes_total"] is None else int(5 * round(e["minutes_total"] / 5)),
                "kind": e["legs"][0]["kind"], "label": e["legs"][0]["label"],
                "destination_area": site.get("area") or "", "reasons": [r["label"] for r in e["reasons"]],
            }
        out = {"provider": self.provider.describe(), "demo": self.demo, "revision": snap["revision"], "pickups": pickups, "active": None,
               "journey": None, "recommended_trip": None}
        trip = doc["trips"].get(key)
        if trip:
            out["active"] = self._active(snap, key, trip, identity)
            j = (doc.get("journeys") or {}).get(trip.get("journey")) if trip.get("journey") else None
            if j:
                out["journey"] = multistop.progress(snap, doc, j, self.provider, self.model, plan.current())
        elif key in snap["volunteers"] and pickups:
            out["recommended_trip"] = self._recommended_trip(snap, key)
        verified = {ref for (kind, ref) in self.auth.verifications() if kind == "receipt"}
        out["completed"] = [{"id": h.get("id"), "receipt_verified": h.get("id") in verified} for h in doc.get("history", []) if h.get("driver") == key][-20:]
        return out

    def _recommended_trip(self, snap, key):
        """The multi-stop trip the plan gives this volunteer, if any, described without the collection point's name or position:
        stops by shelter area, a distance band and five-minute time, exactly as for a single pickup before it is claimed."""
        try:
            row = next((r for r in self._proposal(snap)[1]["multi"] if r["volunteer"] == key), None)
        except Exception:  # a failed proposal must never break the volunteer's page
            return None
        if row is None:
            return None
        stops = [{"pickup": s["pickup"], "qty": s["qty"], "destination_area": (snap["sites"].get(s["site"]) or {}).get("area") or "", "seq": s["seq"]} for s in row["stops"]]
        return {"pickups": list(row["order"]), "stops": stops, "load": row["load"], "capacity": row["capacity"], "spare": row["spare"],
                "km": distance_band(row["km"])[0], "km_band": distance_band(row["km"])[1], "minutes": None if row["minutes"] is None else int(5 * round(row["minutes"] / 5)),
                "kind": row["stops"][0]["kind"] if row["stops"] else None, "label": row["stops"][0]["label"] if row["stops"] else None,
                "explanation": f"One trip carries {row['load']} blankets to {len(stops)} shelters. It fits your vehicle and every delivery deadline."}

    def _active(self, snap, key, trip, identity):
        hub = snap["hubs"].get(trip["hub"], {})
        site = snap["sites"].get(trip["site"], {})
        v = snap["volunteers"].get(key)
        me = v["loc"] if v and not v["loc_expired"] else None
        vehicle = (v or {}).get("vehicle") or ((self.profile_of or self._profile)("volunteer", key) or {}).get("vehicle_type") or None
        leg2 = self.provider.route(hub.get("loc"), site.get("loc"), vehicle)
        leg1 = self.provider.route(me, hub.get("loc"), vehicle) if trip["state"] == "reserved" else None
        now = routing.parse_time(snap["now"])
        arrival = None
        if trip["state"] == "reserved" and leg1:
            j = routing.journey(now, leg1, leg2, routing.parse_window(hub.get("window")), self.model)
            arrival = j["shelter_arrival"] if j else None
        elif trip["state"] == "moving" and leg2["minutes"] is not None and trip.get("picked"):
            arrival = routing.iso(max(now, routing.parse_time(trip["picked"]) + timedelta(minutes=leg2["minutes"])))
        verified = ("receipt", trip.get("id")) in self.auth.verifications()
        delivered = trip.get("delivered", 0)
        moving = trip["state"] in ("moving", "returning")
        steps = [
            ("confirmed", "Assignment confirmed", True, trip.get("claimed")),
            ("awaiting", "Awaiting collection", trip["state"] != "reserved", None),
            ("collected", "Collected", moving, trip.get("picked")),
            ("transit", "In transit", delivered > 0 or trip["state"] == "returning", trip.get("picked")),
            ("reported", "Delivery reported", delivered > 0, (trip.get("receipts") or [{}])[-1].get("time")),
            ("verified", "Receipt verified", verified, None),
        ]
        current = next((k for k, _, done, _ in steps if not done), "verified")
        if trip["state"] == "moving" and not delivered:
            current = "transit"
        return {
            "id": trip.get("id"), "state": trip["state"],
            "hub": {"name": hub.get("name", trip["hub"]), "area": hub.get("area", ""), "window": hub.get("window", ""), "loc": hub.get("loc")},
            "site": {"name": site.get("name", trip["site"]), "loc": site.get("loc")},
            "start": me, "legs": [x for x in (leg1, leg2) if x], "expected_arrival": arrival, "vehicle": vehicle,
            "contact": "Arrange any change to the collection through your Duty Officer.",
            "timeline": [{"key": k, "label": t, "done": bool(done), "current": k == current, "time": when if done else None} for k, t, done, when in steps],
        }
