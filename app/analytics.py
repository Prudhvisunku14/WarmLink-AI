"""Phase 5A: operational analytics for the Duty Officer. Everything here is COMPUTED from stored records on each call.

No random values, no stored totals. In Demo Mode the underlying operations are simulated, so the payload says so (`simulated`)
and every chart on the screen carries that label. Distances are straight-line and advisory.

Definitions (also shown in the interface):
  inventory utilisation   reserved + in transit, as a share of blankets on hand at collection points with a usable count
  fulfilment              blankets confirmed received at shelters / blankets confirmed by officers for verified requirements
  delivery completion     closed deliveries that ended DELIVERED / all closed deliveries (delivered, returned, cancelled)
  volunteer capacity      the sum of registered carrying capacities of volunteers available now (a planning figure)
"""

from collections import Counter, defaultdict
from datetime import timedelta

import geo
import plan
from demand import OPEN, fulfilment, official_shelters
from service import board_state

DAYS = 14


def nearest_locality(lat, lon):
    return min(geo.GAZETTEER, key=lambda g: geo.km((lat, lon), (g["lat"], g["lon"])))


def pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def analytics(d, store, demo=False, now=None, analysis=None, profile_of=None):
    now = now or d.clock()
    iso = now.isoformat(timespec="seconds")
    doc = store.get()
    state = board_state(doc)
    totals = state["ops"]["totals"]
    reqs = d.requests()
    verified = [r for r in reqs if r["status"] == "verified"]
    fl = {r["ref"]: fulfilment(r, state) for r in verified}
    locs, coords = d.locations(), d.coords()
    official = official_shelters(store)

    def spot(key):
        c = coords.get(key) or locs.get(key)
        return (c["lat"], c["lon"]) if c else None

    # ---- inventory
    on_hand = totals["on_hand"]
    inventory = {"on_hand": on_hand, "available": totals["available"], "reserved": totals["reserved"], "in_transit": totals["in_transit"],
                 # unknown stays unknown: an empty live board has no counted stock, which is not zero
                 "utilisation_pct": pct((totals["reserved"] or 0) + (totals["in_transit"] or 0), on_hand) if on_hand is not None else None,
                 "collection_points": len(state["hubs"]), "needing_attention": sum(1 for h in state["hubs"].values() if h["issue"]),
                 "awaiting_recount": sum(1 for h in state["hubs"].values() if h.get("recount")),
                 "expired_counts": sum(1 for h in state["hubs"].values() if h["issue"] == "Confirmation expired"),
                 "recount_pending_blankets": totals.get("recount_pending_qty", 0)}
    # ---- demand and fulfilment
    confirmed = sum(f.get("confirmed") or 0 for f in fl.values())
    delivered = sum(f.get("delivered") or 0 for f in fl.values())
    outstanding = sum(f.get("outstanding") or 0 for f in fl.values() if f.get("state") != "expired")
    by_state = Counter(f["state"] for f in fl.values())
    urgency = Counter((r["verification"] or {}).get("urgency") or r["urgency"] for r in verified)
    demand = {"verified_requirements": len(verified), "confirmed_blankets": confirmed, "delivered_blankets": delivered, "outstanding_blankets": outstanding,
              "fulfilment_pct": pct(delivered, confirmed), "by_state": dict(by_state), "by_urgency": dict(urgency),
              "pending_verification": sum(1 for r in reqs if r["status"] in OPEN), "expired": sum(1 for r in reqs if r["status"] == "expired"),
              "duplicates": sum(1 for r in reqs if r["status"] == "duplicate")}
    ages = Counter()
    for r in reqs:
        if r["status"] in OPEN:
            hours = (now - __import__("datetime").datetime.fromisoformat(r["created"])).total_seconds() / 3600
            ages["under 6 hours" if hours < 6 else "6 to 24 hours" if hours < 24 else "over 24 hours"] += 1
    demand["pending_by_age"] = dict(ages)
    # ---- deliveries
    hist = doc.get("history", [])
    closed = Counter(h.get("status") for h in hist)
    done = closed.get("DELIVERED", 0)
    deliveries = {"closed": len(hist), "delivered": done, "returned": closed.get("RETURNED", 0), "cancelled": closed.get("CANCELLED", 0),
                  "completion_pct": pct(done, len(hist)), "active": len(state["trips"]),
                  "partial": sum(1 for t in state["trips"].values() if t["status"] == "PARTIALLY_DELIVERED"),
                  "needing_reconciliation": sum(1 for t in state["trips"].values() if t["status"] == "RECONCILIATION_REQUIRED"),
                  "blankets_delivered_14d": sum(r["qty"] for h in hist for r in h.get("receipts", [])) + sum(r["qty"] for t in state["trips"].values() for r in t.get("receipts", []))}
    # ---- volunteers
    trips = state["trips"]
    avail = {c: v for c, v in state["volunteers"].items() if c not in trips and v["from"] <= iso < v["until"]}
    by_vehicle = defaultdict(lambda: {"volunteers": 0, "capacity": 0})
    for c, v in avail.items():
        prof = (profile_of("volunteer", c) if profile_of else None) or {}
        row = by_vehicle[prof.get("vehicle_type") or "unknown"]
        row["volunteers"] += 1
        row["capacity"] += v["capacity"]
    soon = sum(1 for v in avail.values() if v["until"] <= (now + timedelta(hours=1)).isoformat(timespec="seconds"))
    volunteers = {"registered": len(state["volunteers"]), "available": len(avail), "busy": len(plan.drivers_busy(trips)), "available_capacity": sum(v["capacity"] for v in avail.values()),
                  "expiring_within_hour": soon, "by_vehicle": dict(by_vehicle)}
    # ---- supplier contribution (delivered through each collection point) and current stock
    given = Counter()
    for h in hist:
        given[h["hub"]] += sum(r["qty"] for r in h.get("receipts", []))
    for t in trips.values():
        given[t["hub"]] += sum(r["qty"] for r in t.get("receipts", []))
    suppliers = sorted(({"key": k, "name": h["name"], "on_hand": h["quantity"], "available": h["free"], "reserved": h["committed"], "issue": h["issue"],
                         "delivered_14d": given.get(k, 0)} for k, h in state["hubs"].items()), key=lambda x: (-x["delivered_14d"], x["name"]))
    # ---- area-wise stock and requirements
    area = defaultdict(lambda: {"stock": 0, "demand": 0, "hubs": 0, "shelters": 0})
    for k, h in state["hubs"].items():
        p = spot("hub:" + k)
        a = nearest_locality(*p) if p else None
        g = a["name"] if a else "Location not recorded"
        area[g]["hubs"] += 1
        area[g]["stock"] += h["free"] or 0
    for r in verified:
        f = fl[r["ref"]]
        if f.get("state") == "expired" or not f.get("outstanding"):
            continue
        row = official.get(r["code"] or "")
        hits = geo.locality_matches(row["name"]) if row else []
        g = hits[0]["name"] if len(hits) == 1 else "Location not recorded"
        area[g]["shelters"] += 1
        area[g]["demand"] += f["outstanding"]
    areas = sorted(({"area": a, **v, "gap": v["stock"] - v["demand"]} for a, v in area.items()), key=lambda x: (x["gap"], x["area"]))
    # ---- trends: one point per IST day, from stored timestamps only
    days = [(now - timedelta(days=i)).date().isoformat() for i in range(DAYS - 1, -1, -1)]
    delivered_by_day, closed_by_day = Counter(), Counter()
    for h in hist:
        for r in h.get("receipts", []):
            delivered_by_day[r["time"][:10]] += r["qty"]
        closed_by_day[(h.get("closed") or "")[:10]] += 1
    for t in trips.values():
        for r in t.get("receipts", []):
            delivered_by_day[r["time"][:10]] += r["qty"]
    new_req, verified_by_day, reports_by_day = Counter(), Counter(), Counter()
    for r in reqs:
        new_req[r["created"][:10]] += 1
        v = r["verification"] or {}
        if v.get("verified_at_first"):
            verified_by_day[v["verified_at_first"][:10]] += 1
    for r in d.reports():
        reports_by_day[r["created"][:10]] += 1
    trend = [{"day": x, "delivered_blankets": delivered_by_day.get(x, 0), "deliveries_closed": closed_by_day.get(x, 0), "requests_received": new_req.get(x, 0),
              "requirements_verified": verified_by_day.get(x, 0), "citizen_reports": reports_by_day.get(x, 0)} for x in days]
    return {
        "now": iso, "simulated": bool(demo), "days": DAYS,
        "label": ("Simulated relief operations. Public DUSIB occupancy and weather are real; every other figure here comes from simulated records."
                  if demo else "Computed from the live operational records."),
        "definitions": {"inventory utilisation": "reserved + in transit, as a share of blankets on hand",
                        "fulfilment": "blankets confirmed received / blankets confirmed by officers (verified requirements)",
                        "delivery completion": "closed deliveries that ended delivered / all closed deliveries",
                        "volunteer capacity": "sum of registered carrying capacities of volunteers available now (planning figure, not measured)",
                        "outstanding demand": "verified blankets still to be received at shelters: confirmed minus confirmed receipts",
                        "awaiting verification": "requirements submitted but not yet confirmed by an officer, grouped by how long they have waited",
                        "stock by area": "unreserved blankets at located collection points, placed in the nearest or named locality (a locality is an approximate centre, not a boundary)",
                        "requirement by area": "outstanding verified blankets at located shelters, placed in the same way; distance is advisory and is not used by the allocation plan",
                        "supplier contribution": "blankets confirmed received at shelters from each collection point over the window shown",
                        "daily trend": "counted per day (IST) from the recorded timestamps of receipts, closed deliveries, submitted requests and citizen reports"},
        "inventory": inventory, "demand": demand, "deliveries": deliveries, "volunteers": volunteers, "suppliers": suppliers[:20],
        "areas": areas, "trend": trend, "analysis": analysis,
    }
