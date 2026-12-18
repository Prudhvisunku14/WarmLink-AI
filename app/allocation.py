"""Phase 5B.1: the ONE allocation service. DERIVED, READ-ONLY.

Why two numbers used to disagree. The demonstration showed 373 blankets on Allocation Optimisation and 268 on Route Intelligence.
Both were right about different questions:

  capacity-only allocation       Phase 4 (app/optimise.py). A volunteer is eligible for a pickup if they have no active delivery,
                                 carry enough, and their availability window reaches the pickup deadline. No distance, no travel
                                 time, no vehicle limit, no delivery deadline. It is the most that could be assigned if every journey
                                 were possible, so it is an upper bound on what can really be delivered.
  geographically feasible        Phase 5B (app/geo_optimise.py). Adds where everyone is: the route to the supplier and on to the
                                 shelter, the volunteer's own distance limit and shift end, the vehicle, the collection window and both
                                 deadlines. It is the dispatch recommendation.

They are not two analyses of two data sets. Every figure on every page now comes from `build`, which is given ONE canonical
snapshot (the board document as it stood at one revision, one evaluation minute, the recorded locations, one travel provider) and
derives both models, the commitments and the exclusion reasons from it. Pages that show an allocation show this one.

The five labelled metrics
  capacity_only        what the time-window and capacity model allows (an upper bound; travel not considered)
  geographic           what can be delivered once real journeys, deadlines and vehicles are applied (the dispatch recommendation)
  committed            blankets already reserved or on their way (confirmed operational commitments)
  unallocated          outstanding verified demand that is not committed yet, and what remains uncovered if the recommended plan is carried out
  needs_verification   pickups with no proven journey where at least one volunteer could be considered after the missing fact is checked

`exclusions` gives, for every pickup, why volunteers are ruled out in the categories an officer acts on. Nothing is hardcoded:
every number is recomputed from the snapshot on each call.
"""

import copy
import hashlib
import json

import geo_optimise as go
import operations
import optimise
import plan
import routing
import travel_matrix

# What an officer does about each kind of exclusion. Each routing reason code belongs to exactly one category.
CATEGORIES = {
    "missing_location": "Missing or unconfirmed location",
    "insufficient_capacity": "Insufficient capacity",
    "volunteer_unavailable": "Volunteer unavailable",
    "excessive_distance": "Excessive distance",
    "collection_deadline": "Collection deadline missed",
    "delivery_deadline": "Delivery deadline missed",
    "existing_commitment": "Existing commitment",
    "route_unavailable": "Route unavailable or unverified",
    "supply_or_demand": "Supplier stock or shelter requirement",
    "other": "Other",
}
CATEGORY_OF = {
    "volunteer_location_missing": "missing_location", "volunteer_location_expired": "missing_location", "pickup_location_unavailable": "missing_location",
    "shelter_location_unavailable": "missing_location", "location_unverified": "missing_location", "vehicle_unknown": "missing_location",
    "insufficient_capacity": "insufficient_capacity", "vehicle_unsuitable": "insufficient_capacity",
    "no_availability": "volunteer_unavailable", "shift_ended": "volunteer_unavailable", "shift_starts_late": "volunteer_unavailable",
    "shift_too_short": "volunteer_unavailable", "account_inactive": "volunteer_unavailable", "account_unlinked": "volunteer_unavailable",
    "distance_exceeds": "excessive_distance", "distance_limit_unverified": "route_unavailable",
    "collection_deadline": "collection_deadline", "pickup_not_open": "collection_deadline",
    "delivery_deadline": "delivery_deadline",
    "existing_assignment": "existing_commitment",
    "route_blocked": "route_unavailable", "route_unavailable": "route_unavailable", "travel_time_unverified": "route_unavailable",
    "insufficient_stock": "supply_or_demand", "inventory_expired": "supply_or_demand", "supplier_unavailable": "supply_or_demand",
    "requirement_allocated": "supply_or_demand", "requirement_expired": "supply_or_demand",
}


def category(code):
    return CATEGORY_OF.get(code, "other")


def exclusions(row):
    """{category: {label, volunteers, example}} for one pickup's row of evaluations. A volunteer counts once per category."""
    out = {}
    for code, e in sorted(row.items()):
        if e["status"] == routing.FEASIBLE:
            continue
        seen = set()
        for r in (e["reasons"] if e["status"] == routing.REJECTED else e["verify"]):
            cat = category(r["code"])
            if cat in seen:
                continue
            seen.add(cat)
            slot = out.setdefault(cat, {"category": cat, "label": CATEGORIES[cat], "volunteers": 0, "blocking": 0, "to_verify": 0, "example": r["detail"]})
            slot["volunteers"] += 1
            slot["blocking" if e["status"] == routing.REJECTED else "to_verify"] += 1
    return sorted(out.values(), key=lambda x: (-x["volunteers"], x["label"]))


def digest_of(snap, provider):
    return hashlib.sha256(json.dumps([travel_matrix.digest(snap, provider)], sort_keys=True).encode()).hexdigest()[:16]


def build(doc, snap, A, provider, demo=False):
    """The unified allocation summary for one canonical snapshot. `doc` is the board document the snapshot was frozen from,
    `snap` the frozen snapshot, `A` the geographic analysis of that snapshot (go.analyse)."""
    now = routing.parse_time(snap["now"])
    M, G, res = A["matrix"], A["problem"], A["plan"]
    geo = go.plan_summary(snap, G, M, res)
    cap = optimise.analyse(doc, now)  # copies the board itself
    view = plan.view(copy.deepcopy(doc), now)
    ledger = operations.demand_ledger(view["sites"], view["trips"])

    cap_ok = cap["status"] == "ok"
    cap_assign = {r["pickup"]: r["volunteer"] for r in cap["assignment"]} if cap_ok else {}
    cap_pickup_blankets = sum(snap["pickups"][p]["qty"] for p in cap_assign if p in snap["pickups"]) if cap_ok else None
    ride_blankets = sum(r["qty"] for r in cap.get("ride_loads", [])) if cap_ok else None
    F_cap = cap["F"] if cap_ok else None

    rows, verify_pickups, verify_blankets = [], [], 0
    by_geo = res["assign"]
    for pid in sorted(snap["pickups"]):
        p = snap["pickups"][pid]
        row = M.get(pid, {})
        feasible = sorted(c for c, e in row.items() if e["status"] == routing.FEASIBLE)
        verify = sorted(c for c, e in row.items() if e["status"] == routing.VERIFY)
        if pid in by_geo:
            state = "planned"
        elif feasible:
            state = "contested"
        elif verify:
            state = "needs_verification"
            verify_pickups.append(pid)
            verify_blankets += p["qty"]
        else:
            state = "infeasible"
        rows.append({"pickup": pid, "qty": p["qty"], "state": state, "geographic_volunteer": by_geo.get(pid), "capacity_volunteer": cap_assign.get(pid),
                     "in_capacity_plan": pid in cap_assign, "eligible": len(feasible), "to_verify": len(verify),
                     "hub": snap["hubs"].get(p["hub"], {}).get("name", p["hub"]), "site": snap["sites"].get(p["site"], {}).get("name", p["site"]),
                     "exclusions": exclusions(row)})

    lost = [r for r in rows if r["in_capacity_plan"] and r["state"] != "planned"]
    lost_blankets = sum(r["qty"] for r in lost)
    kinds = {k: [r for r in lost if r["state"] == k] for k in ("infeasible", "needs_verification", "contested")}
    reasons = {}
    for r in kinds["infeasible"] + kinds["needs_verification"]:
        for x in r["exclusions"]:
            slot = reasons.setdefault(x["category"], {"category": x["category"], "label": x["label"], "pickups": 0, "volunteers": 0})
            slot["pickups"] += 1
            slot["volunteers"] += x["volunteers"]
    reasons = sorted(reasons.values(), key=lambda x: (-x["pickups"], -x["volunteers"], x["label"]))

    planned = geo["blankets"]
    unallocated = ledger["unallocated"]
    top = ", ".join(f"{x['label'].lower()} ({x['pickups']} pickup{'s' if x['pickups'] != 1 else ''})" for x in reasons[:3])
    plural = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"  # noqa: E731
    qty_of = lambda rs: sum(r["qty"] for r in rs)  # noqa: E731
    if F_cap is None:
        explanation = "The capacity-only model could not run yet because confirmed stock, demand, a pickup or a volunteer is missing."
    elif F_cap == planned and not ride_blankets:
        explanation = f"Both models give {planned} blankets: every pickup the capacity model could assign is also geographically feasible."
    else:
        parts = []
        if kinds["infeasible"]:
            parts.append(f"{qty_of(kinds['infeasible'])} blankets in {plural(len(kinds['infeasible']), 'pickup')} have no volunteer who can complete the journey once "
                         f"distance, travel time and deadlines are applied" + (f" (mainly {top})" if top else ""))
        if kinds["needs_verification"]:
            parts.append(f"{qty_of(kinds['needs_verification'])} blankets in {plural(len(kinds['needs_verification']), 'pickup')} could only be assigned after a missing location, "
                         f"vehicle or travel time is verified")
        if kinds["contested"]:
            parts.append(f"{qty_of(kinds['contested'])} blankets in {plural(len(kinds['contested']), 'pickup')} could each be carried by someone, but the volunteers who can reach them "
                         f"are needed for other pickups, so not all can be delivered at once")
        if ride_blankets:
            parts.append(f"{ride_blankets} blankets on legacy route offers, which the geographic model does not plan")
        explanation = (f"The capacity-only figure ({F_cap}) is an upper bound because it ignores travel. The geographic plan ({planned}) is smaller by "
                       f"{F_cap - planned}: " + "; ".join(parts) + ".") if parts else f"The capacity-only model gives {F_cap}; the geographic plan gives {planned}."

    feasible_pairs = sum(len(v) for v in G["pairs"].values())
    verify_pairs = sum(1 for r_ in M.values() for e in r_.values() if e["status"] == routing.VERIFY)
    reliable = geo["covered"] > 0 or not verify_pickups
    pick_locs = [snap["hubs"].get(p["hub"], {}).get("loc") and snap["sites"].get(p["site"], {}).get("loc") for p in snap["pickups"].values()]
    vol_locs = [v["loc"] and not v["loc_expired"] for v in snap["volunteers"].values()]
    primary = "geographic" if reliable else "capacity_only"
    if primary == "geographic":
        advice = ("Dispatch from the geographically feasible plan. The capacity-only figure is shown so the difference is visible, not hidden.")
    else:
        advice = ("No journey can be proved feasible yet, so the geographic plan is empty. The capacity-only figure is a theoretical upper bound, not a dispatch plan: "
                  "confirm locations and travel before assigning anyone.")
    checks = [
        ("Committed plus unallocated equals outstanding demand", ledger["total_outstanding"] is None or ledger["committed"] + ledger["unallocated"] == ledger["total_outstanding"]),
        ("The geographic plan never exceeds the capacity-only upper bound", F_cap is None or planned <= F_cap),
        ("The capacity plan is the pickup part plus the route-offer part", F_cap is None or F_cap == (cap_pickup_blankets or 0) + (ride_blankets or 0)),
        ("The geographic plan is within the posted pickups", planned <= geo["posted"]),
    ]
    return {
        "derived": True, "demo": demo, "revision": snap["revision"], "evaluated_at": snap["now"], "snapshot": digest_of(snap, provider),
        "provider": provider.describe(), "primary": primary, "advice": advice,
        "metrics": {
            "capacity_only": {"label": "Capacity-only allocation", "blankets": F_cap, "upper": cap.get("F_upper") if cap_ok else None, "exact": cap.get("exact") if cap_ok else None,
                              "pickups_covered": len(cap_assign) if cap_ok else None, "of_pickups": len(snap["pickups"]),
                              "note": "Time windows and capacity only. No travel distance, travel time, vehicle limit or delivery deadline. An upper bound, not a dispatch plan."},
            "geographic": {"label": "Geographically feasible allocation", "blankets": planned, "upper": res["upper"], "exact": res["exact"],
                           "pickups_covered": geo["covered"], "of_pickups": geo["pickups"], "km": geo["km"], "minutes": geo["minutes"],
                           "note": "Real journeys, deadlines, vehicles and shifts applied. This is the dispatch recommendation when its inputs are reliable.",
                           "recommended": primary == "geographic"},
            "committed": {"label": "Confirmed operational commitments", "blankets": ledger["committed"], "moving": ledger["moving_to_shelters"],
                          "reserved": ledger["reserved_for_collection"],
                          "note": "Reserved for collection or on their way to a shelter. Never changed by an analysis."},
            "unallocated": {"label": "Remaining unallocated demand", "blankets": unallocated, "outstanding": ledger["total_outstanding"],
                            "uncovered_after_plan": None if unallocated is None else max(0, unallocated - planned),
                            "posted_not_planned": geo["unassigned_blankets"],
                            "note": "Outstanding verified demand that nobody has committed to, and what stays uncovered if the geographic plan is carried out."},
            "needs_verification": {"label": "Allocation requiring travel verification", "blankets": verify_blankets, "pickups": len(verify_pickups), "pairs": verify_pairs,
                                   "note": "No journey is proved feasible, but a volunteer could be considered after the missing location, vehicle or travel time is checked."},
        },
        "difference": {"blankets": None if F_cap is None else F_cap - planned, "pickups_lost": len(lost), "blankets_lost": lost_blankets,
                       "by_kind": {k: {"pickups": len(v), "blankets": sum(r["qty"] for r in v)} for k, v in kinds.items()},
                       "route_offer_blankets": ride_blankets, "reasons": reasons, "explanation": explanation},
        "reliability": {"geographic_reliable": reliable, "feasible_pairs": feasible_pairs, "verify_pairs": verify_pairs,
                        "pickups_with_locations": sum(1 for x in pick_locs if x), "pickups": len(pick_locs),
                        "volunteers_with_fresh_location": sum(1 for x in vol_locs if x), "volunteers": len(vol_locs)},
        "pickups": rows, "categories": CATEGORIES,
        "consistency": [{"check": name, "ok": bool(ok)} for name, ok in checks],
        "solver": {"status": res["status"], "exact": res["exact"], "nodes": res["nodes"]},
    }
