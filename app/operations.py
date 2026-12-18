"""Derived operational views for the dashboards.

Pure functions over plan.view() output. Nothing here writes to the board, and
nothing here reads public monitoring data. Unknown stays None; a value is 0
only when the board positively records zero.
"""

from datetime import datetime, timedelta

from cities import coverage
from plan import ALLOWED, ITEMS, TRANSITIONS, driver_of, remaining, status_of

EXPIRING_SOON = timedelta(minutes=60)

# Visible delivery states. Each maps to one backend fact. Transitions are
# enforced by plan.TRANSITIONS and plan.ALLOWED, never by the browser alone.
DELIVERY_STATES = {
    "open": {"label": "Open", "status": "OPEN", "backend": "pickups[id].status = open, or rides[driver]",
             "meaning": "Posted for volunteers. Nothing is reserved until one volunteer claims it."},
    "reserved": {"label": "Reserved", "status": "RESERVED", "backend": "trips[driver].status = RESERVED",
                 "meaning": "One volunteer holds it. Blankets are held at the centre until pickup."},
    "in_transit": {"label": "In transit", "status": "IN_TRANSIT", "backend": "trips[driver].status = IN_TRANSIT",
                   "meaning": "The load left the centre and cannot be allocated again."},
    "partial": {"label": "Partly delivered", "status": "PARTIALLY_DELIVERED",
                "backend": "trips[driver].status = PARTIALLY_DELIVERED",
                "meaning": "The shelter confirmed part of the load. The rest is still with the volunteer."},
    "delivered": {"label": "Delivered", "status": "DELIVERED", "backend": "history[].status = DELIVERED",
                  "meaning": "The shelter confirmed receipt of everything that was collected."},
    "cancelled": {"label": "Cancelled", "status": "CANCELLED", "backend": "history[].status = CANCELLED",
                  "meaning": "The reservation was released before pickup."},
    "withdrawn": {"label": "Withdrawn", "status": "WITHDRAWN", "backend": "history[].state = withdrawn",
                  "meaning": "The volunteer withdrew the route offer."},
    "return_pending": {"label": "Return pending", "status": "RETURN_PENDING",
                       "backend": "trips[driver].status = RETURN_PENDING",
                       "meaning": "A return to the centre was approved. The goods are still with the volunteer."},
    "returned": {"label": "Returned", "status": "RETURNED", "backend": "history[].status = RETURNED",
                 "meaning": "Undelivered blankets came back to the centre. A recount is required."},
    "reconcile": {"label": "Reconciliation required", "status": "RECONCILIATION_REQUIRED",
                  "backend": "trips[driver].status = RECONCILIATION_REQUIRED, or an expired reservation",
                  "meaning": "A count, request or deadline changed. Custody is unchanged; a coordinator decides the next step."},
}
STATUS_KEY = {v["status"]: k for k, v in DELIVERY_STATES.items()}


def _sum(values):
    values = list(values)
    return sum(values) if values else 0


def _action(severity, kind, title, reason, button, key="", route=None):
    return {"severity": severity, "kind": kind, "title": title, "reason": reason,
            "button": button, "key": key, "route": route}


def _closed_qty(h, field):
    """Delivered or returned quantity of a closed record. Phase 2 records have
    no per-quantity fields: their whole load was delivered or returned."""
    if field in h:
        return h[field] or 0
    return (h.get("qty") or 0) if h["state"] == field else 0


def _expired(t, now):
    exp = t.get("expires") or t.get("arrival")
    return t["state"] == "reserved" and bool(exp) and datetime.fromisoformat(exp) <= now


def next_steps(t, now):
    """Commands the backend will accept for this delivery right now."""
    phase = status_of(t) if status_of(t) != "RECONCILIATION_REQUIRED" else f"RECONCILIATION_REQUIRED/{t['state']}"
    out = [a for a, phases in ALLOWED.items() if phase in phases and a not in ("reserve", "claim", "assign", "withdraw")]
    if _expired(t, now):
        out = [a for a in out if a != "pick"]
    else:
        out = [a for a in out if a != "review"]
    if t["state"] == "reserved" and t["qty"] <= 1:
        out = [a for a in out if a != "adjust"]
    return out


def alternatives(t, sites, now):
    """Other verified requests that could take a moving load. Read-only: a
    coordinator must approve any change of destination."""
    left = remaining(t)
    rows = []
    for key, s in sites.items():
        if key == t["site"] or s["issue"] or s.get("item", "blankets") != t.get("item", "blankets"):
            continue
        room = (s["free"] or 0) - s.get("posted", 0)
        rows.append({"key": key, "name": s["name"], "room": room, "until": s["until"],
                     "fits": room >= left, "hours_left": round((datetime.fromisoformat(s["until"]) - now).total_seconds() / 3600, 1)})
    rows.sort(key=lambda r: (not r["fits"], -r["room"]))
    return rows[:8]


def readiness(state, now, hubs, sites, rides, volunteers, pickups, history, trips):
    """Per-category data-collection status, derived only from board records.
    A category with no record is MISSING, never zero stock or zero demand."""
    def newest(rows):
        times = [r.get("reported") for r in rows if r.get("reported")]
        return max(times) if times else None

    def row(key, label, rows, expired, missing, next_action, form, note, route, verified=None):
        n = len(rows)
        return {"key": key, "label": label, "count": n, "confirmed": n - expired,
                "verified_at": verified if verified is not None else newest(rows),
                "missing": missing, "expired": expired, "next": next_action, "form": form, "route": route,
                "status": "missing" if not n else ("expired" if expired == n else ("attention" if expired or missing else "ready")),
                "note": note, "origin": "verified operational"}

    hl, sl = list(hubs.values()), list(sites.values())
    hx = sum(1 for h in hl if h["issue"])
    sx = sum(1 for x in sl if x["issue"])
    vl = list(volunteers.values())
    vx = sum(1 for v in vl if datetime.fromisoformat(v["until"]) <= now)
    rl = list(rides.values())
    rx = sum(1 for r in rl if r["issue"])
    openp = [p for p in pickups.values() if p["status"] == "open"]
    lapsed_n = sum(1 for p in openp if p.get("lapsed"))
    receipts = [r for t in trips.values() for r in t.get("receipts", [])] + [
        r for h in history for r in h.get("receipts", [])]
    awaiting = sum(1 for t in trips.values() if t["state"] == "moving")
    delivered = sum(1 for h in history if h["state"] == "delivered") + len(receipts)

    return [
        row("inventory", "Verified blanket inventory", hl, hx,
            [f"{h['name']}: no organisation recorded" for h in hl if not h.get("organisation")][:5],
            "Record a physical count at each collection point." if not hl else
            ("Recount expired or conflicting centres." if hx else "Keep counts current before they expire."),
            "count", "Physical counts only. No count means stock is unknown, not zero.", "collection"),
        row("requests", "Confirmed shelter requests", sl, sx,
            [f"{x['name']}: not linked to an official shelter code" for x in sl if not x.get("ref")][:5],
            "Phone a shelter and record its confirmed outstanding need." if not sl else
            ("Reconfirm expired requests with the shelter." if sx else "Reconfirm before each request's receive-by time."),
            "request", "Shelter-confirmed need only. Attendance never counts as demand.", "requests"),
        row("volunteers", "Volunteer availability", vl, vx, [],
            "Register volunteers with a window and carrying capacity." if not vl else
            ("Ask volunteers with ended windows to re-register." if vx else "Availability is current."),
            "available", "Codes only. No contact details are collected.", "volunteers"),
        row("routes", "Eligible direct routes", rl, rx, [],
            "A volunteer confirms a collection point, shelter, capacity and window." if not rl else
            ("Re-confirm routes outside their reporting windows." if rx else "Routes fit both reporting windows."),
            "ride", "Time-window eligible; travel feasibility unverified.", "volunteers"),
        row("pickups", "Open pickups", openp, lapsed_n, [],
            "Post a pickup so volunteers can claim it." if not openp else
            ("Reopen or cancel lapsed pickups." if lapsed_n else "Open pickups await a volunteer claim."),
            "pickup", "A pickup is a posting, not a delivery.", "collection",
            verified=max((p.get("created") for p in openp if p.get("created")), default=None)),
        row("deliveries", "Delivery confirmations", [{"reported": None}] * delivered, 0, [],
            "Nothing delivered yet." if not delivered and not awaiting else
            (f"Confirm receipt for {awaiting} load(s) in transit." if awaiting else "Receipts are recorded."),
            "receive", "Shelter-acknowledged receipts only.", "deliveries",
            verified=max([r.get("time") or r.get("at") or "" for r in receipts] or [""]) or None),
    ]


def demand_ledger(sites, trips):
    """One definition of the demand figures, used by every dashboard. Over shelter requirements that are current
    (not expired, not under reconciliation):  total outstanding = committed + remaining unallocated.
    Committed means reserved or moving towards the shelter. A load on its way BACK to a collection point is
    physically with a volunteer but no longer committed to any shelter, so it is reported separately."""
    current = [s for s in sites.values() if not s["issue"]]
    reserved = _sum(t["qty"] for t in trips.values() if t["state"] == "reserved")
    moving = _sum(remaining(t) for t in trips.values() if t["state"] == "moving")
    returning = _sum(remaining(t) for t in trips.values() if t["state"] == "returning")
    return {
        "requirements": len(current),
        "total_outstanding": _sum(s["quantity"] for s in current) if current else None,
        "committed": _sum(s["committed"] for s in current) if current else None,
        "unallocated": _sum(s["free"] for s in current) if current else None,
        "needs_reconfirmation": len(sites) - len(current),
        "reserved_for_collection": reserved, "moving_to_shelters": moving, "returning_to_suppliers": returning,
        "physically_with_volunteers": moving + returning,
    }


def volunteer_counts(volunteers, trips, now_iso):
    """One definition of the volunteer figures. `registered` = free_now + assigned + starts_later + shift_ended."""
    out = {"registered": len(volunteers), "active_shift": 0, "free_now": 0, "assigned": 0, "starts_later": 0, "shift_ended": 0}
    for code, v in volunteers.items():
        if v["until"] > now_iso:
            out["active_shift"] += 1
        if code in trips:
            out["assigned"] += 1
        elif v["until"] <= now_iso:
            out["shift_ended"] += 1
        elif v["from"] > now_iso:
            out["starts_later"] += 1
        else:
            out["free_now"] += 1
    out["on_delivery_without_availability"] = len({driver_of(k, t) for k, t in trips.items() if driver_of(k, t) not in volunteers})
    return out


def derive(state):
    now = datetime.fromisoformat(state["now"])
    hubs, sites, rides, trips = state["hubs"], state["sites"], state["rides"], state["trips"]
    pickups = state.get("pickups", {})
    volunteers = state.get("volunteers", {})
    history = state.get("history", [])
    have_stock = bool(hubs)
    reserved = _sum(t["qty"] for t in trips.values() if t["state"] == "reserved")
    moving = _sum(remaining(t) for t in trips.values() if t["state"] in ("moving", "returning"))
    delivered = [h for h in history if h["state"] == "delivered"]
    current_hubs = [h for h in hubs.values() if not h["issue"]]
    received_active = _sum(t.get("delivered", 0) for t in trips.values())
    returned_all = _sum(_closed_qty(h, "returned") for h in history) + _sum(t.get("returned", 0) for t in trips.values())
    statuses = [status_of(t) for t in trips.values()]
    expired = [t for t in trips.values() if _expired(t, now)]
    expiring = [t for t in trips.values() if t["state"] == "reserved" and not _expired(t, now)
                and datetime.fromisoformat(t.get("expires") or t["arrival"]) - now <= EXPIRING_SOON]

    totals = {
        "item": "blankets",
        "points": len(hubs),
        "points_current": len(current_hubs),
        "on_hand": _sum(h["quantity"] for h in current_hubs) if current_hubs else None,
        "available": state["supply"],
        "reserved": reserved if have_stock else None,
        "in_transit": moving if have_stock else None,
        "requests": len(sites),
        "requests_current": sum(1 for s in sites.values() if not s["issue"]),
        "need": state["need"],
        "routes": len(rides),
        "routes_open": sum(1 for r in rides.values() if not r["issue"]),
        "active_deliveries": len(trips),
        "delivered_count": len(delivered),
        "delivered_qty": _sum(_closed_qty(h, "delivered") for h in history) + received_active,
        "suggested": state["suggested"],
        # Phase 3: lifecycle counts are record counts, so 0 means none recorded.
        "active_reservations": sum(1 for t in trips.values() if t["state"] == "reserved"),
        "expiring_reservations": len(expiring),
        "expired_reservations": len(expired),
        "in_transit_count": sum(1 for t in trips.values() if t["state"] == "moving"),
        "partial_deliveries": statuses.count("PARTIALLY_DELIVERED"),
        "awaiting_receipt": sum(1 for t in trips.values() if t["state"] == "moving"),
        "return_pending": sum(1 for t in trips.values() if t["state"] == "returning"),
        "reconciliation": statuses.count("RECONCILIATION_REQUIRED") + len(expired)
        + sum(1 for x in list(hubs.values()) + list(sites.values()) if x["issue"] == "Reported below commitments"),
        "returned_qty": returned_all if (history or trips) else None,
        "recount_pending_qty": _sum(h.get("returned_pending", 0) for h in hubs.values()) if have_stock else None,
        "open_pickups": sum(1 for p in pickups.values() if p["status"] == "open" and not p.get("lapsed")),
        "pickups": len(pickups),
        "volunteers_available": sum(1 for v in volunteers.values() if datetime.fromisoformat(v["until"]) > now),
        "demand": demand_ledger(sites, trips),
        "volunteers": volunteer_counts(volunteers, trips, state["now"]),
    }

    # ------------------------------------------------------------ requests
    requests = {}
    for key, s in sites.items():
        active = [t for t in trips.values() if t["site"] == key]
        got = [h for h in delivered if h["site"] == key]
        if s["issue"] == "Reported below commitments":
            status = "reconcile"
        elif s["issue"]:
            status = "expired"
        elif s["quantity"] == 0 and not s["committed"]:
            status = "fulfilled"
        elif s["free"] == 0:
            status = "committed"
        else:
            status = "open"
        routes_here = [r for r in rides.values() if r["site"] == key]
        receipts_here = [r for t in trips.values() for r in t.get("receipts", []) if r["site"] == key] + [
            r for h in history for r in h.get("receipts", []) if r["site"] == key]
        legacy = [h for h in got if not h.get("receipts")]
        requests[key] = {
            "status": status,
            "remaining": s["free"],
            "committed": s["committed"],
            "reserved": _sum(t["qty"] for t in active if t["state"] == "reserved"),
            "in_transit": _sum(remaining(t) for t in active if t["state"] == "moving"),
            "posted": s.get("posted", 0),
            "received_qty": _sum(r["qty"] for r in receipts_here) + _sum(h["qty"] for h in legacy),
            "received_count": len(receipts_here) + len(legacy),
            "active": [t.get("id") for t in active],
            "routes": len(routes_here),
            "routable": _sum(r["load"] for r in routes_here),
        }

    # ------------------------------------------------------------ points
    points = {}
    for key, h in hubs.items():
        picked = [x for x in history if x["hub"] == key and x.get("picked")]
        moving_here = [t for t in trips.values() if t["hub"] == key and t["state"] != "reserved"]
        if h.get("recount"):
            status = "recount"
        elif h["issue"] == "Reported below commitments":
            status = "reconcile"
        elif h["issue"]:
            status = "expired"
        else:
            status = "current"
        points[key] = {
            "status": status,
            "physical": h["quantity"],
            "reserved": h["committed"],
            "free": h["free"],
            "posted": h.get("posted", 0),
            "returned_pending": h.get("returned_pending", 0),
            "pending_pickups": sum(1 for t in trips.values() if t["hub"] == key and t["state"] == "reserved")
            + sum(1 for p in pickups.values() if p["hub"] == key and p["status"] == "open" and not p.get("lapsed")),
            "pickups": len(picked) + len(moving_here),
            "picked_qty": _sum(x["qty"] for x in picked) + _sum(t["qty"] for t in moving_here),
            "hours_left": round((datetime.fromisoformat(h["until"]) - now).total_seconds() / 3600, 1),
        }

    # ------------------------------------------------------------ deliveries
    def trip_view(driver, t):
        st = STATUS_KEY.get(status_of(t), "in_transit")
        linked = sites.get(t["site"], {}).get("issue") if t["state"] == "moving" else ""
        if t["state"] == "reserved":
            linked = hubs.get(t["hub"], {}).get("issue") or sites.get(t["site"], {}).get("issue") or ""
        issue = (t.get("exception") or {}).get("cause") or ""
        if _expired(t, now):
            issue = issue or "Reservation expired. Confirm physical custody before releasing or recording the pickup."
            st = "reconcile"
        elif linked and not issue:
            issue = linked
            st = "reconcile"
        row = {
            "id": t.get("id"), "route": t.get("route"), "pickup": t.get("pickup"), "driver": driver_of(driver, t),
            "journey": t.get("journey"), "seq": t.get("seq"),
            "hub": t["hub"], "site": t["site"], "state": st, "status": status_of(t), "backend": t["state"],
            "custody": t["state"], "qty": t["qty"], "reserved_qty": t.get("reserved_qty", t["qty"]),
            "delivered": t.get("delivered", 0), "returned": t.get("returned", 0), "remaining": remaining(t),
            "capacity": t.get("quantity"), "depart": t["depart"], "arrival": t["arrival"],
            "expires": t.get("expires") or t["arrival"], "expired": _expired(t, now),
            "claimed": t.get("claimed"), "picked": t.get("picked"), "issue": issue, "rev": t.get("rev", 0),
            "events": t.get("events", []), "receipts": t.get("receipts", []), "redirects": t.get("redirects", []),
            "exception": t.get("exception"), "next": next_steps(t, now),
        }
        if t["state"] == "moving" and (issue or sites.get(t["site"], {}).get("issue")):
            row["alternatives"] = alternatives(t, sites, now)
        return row

    deliveries = []
    for driver, r in rides.items():
        deliveries.append({"id": r.get("id"), "driver": driver, "hub": r["hub"], "site": r["site"],
                           "state": "open", "status": "OPEN", "qty": r["load"], "capacity": r["quantity"],
                           "depart": r["depart"], "arrival": r["arrival"], "issue": r["issue"],
                           "eligible": not r["issue"] and r["load"] > 0, "kind": "route"})
    for driver, t in trips.items():
        deliveries.append(trip_view(driver, t))
    for x in history:
        st = STATUS_KEY.get(x.get("status") or x["state"].upper(), x["state"])
        if st == "returned" and hubs.get(x["hub"], {}).get("recount"):
            issue = "Recount required after return"
        else:
            issue = ""
        deliveries.append({**x, "state": st, "status": x.get("status") or x["state"].upper(), "backend": x["state"],
                           "remaining": 0, "issue": issue, "closed_record": True})

    # ------------------------------------------------------------ shared pickups
    pickup_rows = []
    for key, p in pickups.items():
        H, S = hubs.get(p["hub"]), sites.get(p["site"])
        blockers = []
        if p["status"] == "open":
            if p.get("lapsed"):
                blockers.append("Pickup deadline passed")
            if not H or H["issue"]:
                blockers.append(f"Collection point: {H['issue'] if H else 'no count'}")
            elif H["free"] < p["quantity"]:
                blockers.append(f"Only {H['free']} unreserved at the collection point")
            if not S or S["issue"]:
                blockers.append(f"Shelter: {S['issue'] if S else 'no request'}")
            elif S["free"] < p["quantity"]:
                blockers.append(f"Only {S['free']} of the request uncommitted")
        eligible = sorted(code for code, v in volunteers.items()
                          if code not in trips and v["capacity"] >= p["quantity"]
                          and datetime.fromisoformat(v["until"]) > now and v["from"] <= p["pickup_by"])
        t = trips.get(p.get("assigned") or "")
        pickup_rows.append({
            **{k: v for k, v in p.items() if k != "changes"},
            "hub_name": H["name"] if H else p["hub"], "site_name": S["name"] if S else p["site"],
            "display": "lapsed" if p.get("lapsed") else p["status"],
            "claimable": p["status"] == "open" and not blockers,
            "blockers": blockers, "eligible": eligible if p["status"] == "open" else [],
            "delivery_status": status_of(t) if t else None, "changes": p.get("changes", []),
        })
    pickup_rows.sort(key=lambda r: (r["status"] != "open", r["pickup_by"]))

    # ------------------------------------------------------------ action required
    actions = []
    if not hubs:
        actions.append(_action("info", "missing_inventory", "No verified inventory yet",
                               "No collection point has recorded a physical blanket count. Available stock stays unknown until one does.",
                               {"label": "Record first count", "action": "count"}))
    for key, h in hubs.items():
        if h.get("recount"):
            back = h.get("returned_pending")
            actions.append(_action("warning", "recount", f"Recount {h['name']}",
                                   (f"{back} blankets were returned here. " if back else "Blankets were returned to this point. ")
                                   + "A fresh physical count is required before it can supply new loads.",
                                   {"label": "Recount", "action": "count"}, key))
        elif h["issue"] == "Reported below commitments":
            actions.append(_action("critical", "conflict", f"Stock conflict at {h['name']}",
                                   f"On-hand count {h['quantity']} is below the {h['committed']} blankets reserved there. New claims are blocked. Recount, or reduce or cancel a reservation.",
                                   {"label": "Recount", "action": "count"}, key))
        elif h["issue"]:
            actions.append(_action("warning", "expired_inventory", f"Count expired at {h['name']}",
                                   f"The physical count was valid until {h['until'][:16].replace('T', ' ')} IST. Expired stock cannot enter a new allocation.",
                                   {"label": "Recount", "action": "count"}, key))
    for key, s in sites.items():
        r = requests[key]
        if s["issue"] == "Reported below commitments":
            actions.append(_action("critical", "conflict", f"Request below commitments at {s['name']}",
                                   f"The shelter's outstanding request ({s['quantity']}) is below the {s['committed']} blankets already committed. Adjust or cancel reservations; redirect or return loads already moving.",
                                   {"label": "Open Delivery Tracking", "route": "deliveries"}, key, "deliveries"))
        elif s["issue"]:
            actions.append(_action("warning", "expired_request", f"Request expired at {s['name']}",
                                   "The request's receive-by time has passed. Confirm the current requirement with the shelter.",
                                   {"label": "Update request", "action": "request"}, key))
        elif r["remaining"]:
            uncovered = r["remaining"] - r["posted"]
            if uncovered <= 0:
                continue
            if r["routable"] == 0:
                why = ("No open pickup or confirmed route covers it yet." if not r["routes"]
                       else "Confirmed routes to this shelter have no matchable stock or fall outside a reporting window.")
                actions.append(_action("warning", "no_transport", f"{uncovered} blankets without transport for {s['name']}",
                                       why, {"label": "Post pickup", "action": "pickup"}, key))
            else:
                actions.append(_action("info", "outstanding", f"{uncovered} blankets outstanding for {s['name']}",
                                       f"Confirmed routes can carry {r['routable']} of them. Reserve a load once the volunteer accepts.",
                                       {"label": "Open Volunteer Management", "route": "volunteers"}, key, "volunteers"))
    for driver, t in trips.items():
        label = t.get("id") or driver
        st = status_of(t)
        if st == "RECONCILIATION_REQUIRED":
            moving_now = t["state"] == "moving"
            actions.append(_action("critical", "reconcile_delivery", f"Reconcile delivery {label}",
                                   (t.get("exception") or {}).get("cause", "A linked count or request changed.")
                                   + (" Goods stay with the volunteer: confirm a partial receipt, approve a redirect or a return."
                                      if moving_now else " Reduce or cancel the reservation, or recount."),
                                   {"label": "Review options" if moving_now else "Adjust reservation",
                                    "action": "redirect" if moving_now else "adjust"}, driver))
        elif _expired(t, now):
            actions.append(_action("critical", "expired_reservation", f"Reservation expired: {label}",
                                   "The pickup deadline passed without a pickup confirmation. Check where the goods physically are before releasing anything.",
                                   {"label": "Review custody", "action": "review"}, driver))
        elif t["state"] == "returning":
            actions.append(_action("warning", "return_pending", f"Confirm return of {remaining(t)} for {label}",
                                   f"The goods are still with the volunteer on the way back to {hubs.get(t['hub'], {}).get('name', t['hub'])}.",
                                   {"label": "Confirm return", "action": "return"}, driver))
        elif t["state"] == "moving":
            part = t.get("delivered", 0)
            actions.append(_action("warning", "awaiting_receipt", f"Confirm delivery {label}",
                                   (f"{part} received so far; " if part else "")
                                   + f"{remaining(t)} blankets are in transit to {sites.get(t['site'], {}).get('name', t['site'])}. Record exactly what the shelter acknowledges.",
                                   {"label": "Confirm receipt", "action": "receive"}, driver))
        elif t in expiring:
            actions.append(_action("info", "expiring", f"Pickup due soon for {label}",
                                   f"The reservation expires at {(t.get('expires') or t['arrival'])[11:16]} IST. Confirm the pickup when it happens.",
                                   {"label": "Confirm pickup", "action": "pick"}, driver))
        elif datetime.fromisoformat(t["depart"]) <= now:
            actions.append(_action("warning", "awaiting_pickup", f"Pickup time passed for {label}",
                                   "The confirmed departure has passed. Record the physical pickup, or cancel if the driver did not collect.",
                                   {"label": "Confirm pickup", "action": "pick"}, driver))
    for row in pickup_rows:
        if row["display"] == "lapsed":
            actions.append(_action("warning", "lapsed_pickup", f"Pickup {row['id']} was not claimed in time",
                                   "Nobody claimed it before its pickup deadline. Reopen it with new deadlines or cancel it.",
                                   {"label": "Reopen", "action": "reopen"}, row["id"]))
    order = {"critical": 0, "warning": 1, "info": 2}
    actions.sort(key=lambda a: order[a["severity"]])

    return {
        "totals": totals,
        "readiness": readiness(state, now, hubs, sites, rides, volunteers, pickups, history, trips),
        "requests": requests,
        "points": points,
        "deliveries": deliveries,
        "pickups": pickup_rows,
        "actions": actions,
        "states": DELIVERY_STATES,
        "transitions": {k: sorted(v) for k, v in TRANSITIONS.items()},
        "items": ITEMS,
        "cities": coverage(),
    }
