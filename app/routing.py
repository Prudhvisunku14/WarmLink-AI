"""Phase 5B: journey timing and the volunteer eligibility engine.

A journey is:  volunteer's starting point -> collection point -> shelter.

  T1 travel to the collection point     D1 its distance
  T2 waiting until the point is open
  T3 loading
  T4 travel to the shelter              D2 its distance
  T5 handover

All clock times are IST. Nothing here reads a database or writes anything: the caller supplies a plain snapshot
(app/travel_matrix.py) and a routing provider (app/route_provider.py).

`evaluate` answers one question - can THIS volunteer complete THIS pickup - with one of three statuses:

  feasible            every check passed on recorded information
  needs_verification  nothing rules it out, but something needed to prove it is missing. Manual coordination stays open.
  rejected            at least one rule is broken. Every broken rule is listed with its reason.
"""

import re
from datetime import datetime, timedelta

from route_provider import IST, StraightLineProvider, TravelModel, haversine_km

FEASIBLE, VERIFY, REJECTED = "feasible", "needs_verification", "rejected"

# Hard failures: the volunteer cannot do this pickup as things stand.
REASONS = {
    "pickup_not_open": "Pickup is no longer open",
    "inventory_expired": "Inventory expired",
    "insufficient_stock": "Insufficient stock at the collection point",
    "requirement_expired": "Requirement needs reconfirmation",
    "requirement_allocated": "Requirement already allocated",
    "supplier_unavailable": "Collection point unavailable",
    "no_availability": "No confirmed availability",
    "shift_ended": "Shift already ended",
    "shift_starts_late": "Shift starts after the collection deadline",
    "existing_assignment": "Existing delivery assignment",
    "account_inactive": "Volunteer account is not active",
    "insufficient_capacity": "Insufficient carrying capacity",
    "vehicle_unsuitable": "Vehicle not suitable for this load",
    "distance_exceeds": "Travel distance exceeds preference",
    "collection_deadline": "Collection deadline cannot be met",
    "delivery_deadline": "Delivery deadline cannot be met",
    "shift_too_short": "Journey does not fit the shift",
    "route_blocked": "Route unavailable",
}
# Missing information: a person can still coordinate this, but the system will not call it feasible.
VERIFY_REASONS = {
    "volunteer_location_missing": "Starting location not confirmed",
    "volunteer_location_expired": "Starting location has expired",
    "pickup_location_unavailable": "Pickup location unavailable",
    "shelter_location_unavailable": "Shelter location unavailable",
    "location_unverified": "A position is only approximate",
    "vehicle_unknown": "Vehicle type not recorded",
    "account_unlinked": "Volunteer has no linked account",
    "travel_time_unverified": "Travel time unverified",
    "route_unavailable": "Route unavailable",
    "distance_limit_unverified": "Travel-distance preference cannot be checked",
}
USABLE_POINT = ("verified", "reported", "simulated")

# The largest load each vehicle type is treated as able to carry (the upper end of auth.VEHICLE_CAPACITY).
VEHICLE_MAX_LOAD = {"none": 3, "bicycle": 5, "two_wheeler": 8, "auto_rickshaw": 25, "car": 40, "van": 100, "truck": 200}


def parse_time(value):
    t = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return (t.replace(tzinfo=IST) if t.tzinfo is None else t).astimezone(IST)


def iso(t):
    return t.isoformat(timespec="seconds")


def clock_label(t):
    return t.strftime("%d %b %H:%M")


# ------------------------------------------------------------------ opening hours
_WINDOW = re.compile(r"(?<!\d)([01]?\d|2[0-4])[:.]([0-5]\d)\s*(?:to|-|–|—)\s*([01]?\d|2[0-4])[:.]([0-5]\d)(?!\d)", re.I)


def parse_window(text):
    """'10:00 to 18:00' -> (600, 1080) in minutes after midnight IST. None when no daily window is recorded.
    A window whose end is earlier than its start crosses midnight ('20:00 to 06:00')."""
    m = _WINDOW.search(text or "")
    if not m:
        return None
    a = int(m[1]) * 60 + int(m[2])
    b = int(m[3]) * 60 + int(m[4])
    if a >= 1440 or b > 1440:
        return None
    return (a, b)


def collection_start(arrival, window, loading_min):
    """The first moment at or after `arrival` when loading can start AND finish inside the opening window.
    Returns None when the window is shorter than the loading time."""
    if window is None:
        return arrival
    a, b = window
    length = (b - a) % 1440 or 1440
    if length == 1440:
        return arrival
    if loading_min > length:
        return None
    day = arrival.replace(hour=0, minute=0, second=0, microsecond=0)
    for offset in (-1, 0, 1, 2):
        opens = day + timedelta(days=offset, minutes=a)
        closes = opens + timedelta(minutes=length)
        start = max(arrival, opens)
        if start + timedelta(minutes=loading_min) <= closes:
            return start
    return None


# ------------------------------------------------------------------ journey
def journey(ready, leg1, leg2, window, model):
    """Times for one journey that can set off at `ready`. None when a leg has no duration."""
    if leg1["minutes"] is None or leg2["minutes"] is None:
        return None
    arrive = ready + timedelta(minutes=leg1["minutes"])
    start = collection_start(arrive, window, model.loading_min)
    if start is None:
        return None
    loaded = start + timedelta(minutes=model.loading_min)
    at_shelter = loaded + timedelta(minutes=leg2["minutes"])
    done = at_shelter + timedelta(minutes=model.handover_min)
    wait = int(round((start - arrive).total_seconds() / 60))
    return {
        "departure": iso(ready), "supplier_arrival": iso(arrive), "collection_start": iso(start), "pickup_complete": iso(loaded),
        "shelter_arrival": iso(at_shelter), "delivery_complete": iso(done),
        "t1_to_supplier": leg1["minutes"], "t2_wait": wait, "t3_loading": model.loading_min,
        "t4_to_shelter": leg2["minutes"], "t5_handover": model.handover_min,
        "total_min": int(round((done - ready).total_seconds() / 60)),
    }


# ------------------------------------------------------------------ eligibility
def _reason(code, detail):
    return {"code": code, "label": (REASONS.get(code) or VERIFY_REASONS[code]), "detail": detail}


def static_checks(snap, pid, code):
    """Every rule that needs no route: stock, demand, shift, vehicle, capacity, account and recorded positions.
    Returns the context `evaluate` continues from. Cheap, so it can be run for every pair before any routing."""
    now = parse_time(snap["now"])
    p = snap["pickups"][pid]
    v = snap["volunteers"][code]
    H, S = snap["hubs"].get(p["hub"]), snap["sites"].get(p["site"])
    bad, ask = [], []
    qty = p["qty"]
    by, deliver = parse_time(p["by"]), parse_time(p["deliver"])

    if p.get("status", "open") != "open" or by <= now:
        bad.append(_reason("pickup_not_open", "The collection deadline has passed." if by <= now else f"The pickup is {p['status']}."))
    if not H or H.get("unavailable"):
        bad.append(_reason("supplier_unavailable", "The collection point is not available for collection."))
    elif H["issue"]:
        bad.append(_reason("inventory_expired", H["issue"] + "."))
    else:
        if H["free"] < qty:
            bad.append(_reason("insufficient_stock", f"{H['free']} blankets are unreserved and the pickup needs {qty}."))
        if by > parse_time(H["until"]):
            bad.append(_reason("inventory_expired", "The physical count expires before the collection deadline."))
    if not S or S["issue"]:
        bad.append(_reason("requirement_expired", (S["issue"] + ".") if S else "No current requirement is recorded."))
    else:
        if S["free"] < qty:
            bad.append(_reason("requirement_allocated", f"{S['free']} blankets of the requirement are uncommitted and the pickup carries {qty}."))
        if deliver > parse_time(S["until"]):
            bad.append(_reason("requirement_expired", "The requirement expires before the delivery deadline."))

    avail_from, until = v.get("from"), v.get("until")
    if not until:
        bad.append(_reason("no_availability", "No availability is registered for this volunteer."))
    elif parse_time(until) <= now:
        bad.append(_reason("shift_ended", f"Availability ended {clock_label(parse_time(until))} IST."))
    elif parse_time(avail_from) > by:
        bad.append(_reason("shift_starts_late", f"Availability starts {clock_label(parse_time(avail_from))}; collection is due by {clock_label(by)} IST."))
    if v.get("busy"):
        bad.append(_reason("existing_assignment", "The volunteer already has a delivery in progress."))
    account = v.get("account", "unlinked")
    if account in ("suspended", "rejected", "pending"):
        bad.append(_reason("account_inactive", f"The linked account is {account}."))
    elif account == "unlinked":
        ask.append(_reason("account_unlinked", "Confirm the volunteer's identity and availability directly."))
    if v["capacity"] < qty:
        bad.append(_reason("insufficient_capacity", f"Carries {v['capacity']} blankets; the pickup is {qty} and cannot be split."))
    vehicle = v.get("vehicle") or None
    if vehicle is None:
        ask.append(_reason("vehicle_unknown", "Ask what the volunteer will travel by."))
    elif qty > VEHICLE_MAX_LOAD.get(vehicle, 10 ** 9):
        bad.append(_reason("vehicle_unsuitable", f"This vehicle type is treated as carrying at most {VEHICLE_MAX_LOAD[vehicle]} blankets; the pickup is {qty}."))

    a = v.get("loc")
    h = (H or {}).get("loc")
    s = (S or {}).get("loc")
    if v.get("loc_expired"):
        ask.append(_reason("volunteer_location_expired", "The starting location was confirmed for an earlier shift."))
        a = None
    elif not a:
        ask.append(_reason("volunteer_location_missing", "The volunteer has not confirmed where they will start from."))
    if not h:
        ask.append(_reason("pickup_location_unavailable", "No position is recorded for the collection point."))
    if not s:
        ask.append(_reason("shelter_location_unavailable", "No position is recorded for the shelter."))
    weak = [name for name, pt in (("starting point", a), ("collection point", h), ("shelter", s)) if pt and pt.get("state") not in USABLE_POINT]
    if weak:
        ask.append(_reason("location_unverified", "Check the position of the " + " and the ".join(weak) + "."))
    return {"now": now, "p": p, "v": v, "H": H, "S": S, "bad": bad, "ask": ask, "qty": qty, "by": by, "deliver": deliver,
            "avail_from": avail_from, "until": until, "vehicle": vehicle, "a": a, "h": h, "s": s}


def straight_km(a, b):
    return haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) if a and b else None


def lower_bound_reasons(c, provider, model):
    """Reasons a pair is impossible even on the most optimistic straight-line journey. Cheap and honest: a road is never
    shorter than the straight line, and no vehicle here goes faster than provider.min_minutes allows. Empty when nothing
    can be concluded without a real route."""
    a, h, s, v = c["a"], c["h"], c["s"], c["v"]
    out = []
    k1, k2 = straight_km(a, h), straight_km(h, s)
    limit = v.get("max_km")
    if limit and k1 is not None and k2 is not None and k1 + k2 > limit:
        out.append(_reason("distance_exceeds", f"The journey is at least {k1 + k2:.1f} km even in a straight line; the volunteer's own limit is {limit:g} km."))
    m1 = provider.min_minutes(k1, c["vehicle"]) if k1 is not None and c["vehicle"] else None
    m2 = provider.min_minutes(k2, c["vehicle"]) if k2 is not None and c["vehicle"] else None
    if m1 is not None and m2 is not None and not out:
        ready = max(c["now"], parse_time(c["avail_from"])) if c["avail_from"] else c["now"]
        loaded = ready + timedelta(minutes=m1 + model.loading_min)
        done = loaded + timedelta(minutes=m2 + model.handover_min)
        if loaded > c["by"]:
            out.append(_reason("collection_deadline", f"Loading could not finish before {clock_label(c['by'])} IST even at the fastest possible speed."))
        elif done > c["deliver"]:
            out.append(_reason("delivery_deadline", f"Delivery could not be complete before {clock_label(c['deliver'])} IST even at the fastest possible speed."))
    return out


def worth_routing(snap, pid, code, provider, model=None):
    """True when a real route could change the answer for this pair: nothing static rules it out and the optimistic
    straight-line journey still fits. Used to batch only the legs that matter."""
    model = model or getattr(provider, "model", None) or TravelModel()
    c = static_checks(snap, pid, code)
    return not c["bad"] and bool(c["a"] and c["h"] and c["s"] and c["vehicle"]) and not lower_bound_reasons(c, provider, model)


def evaluate(snap, pid, code, provider, model=None):
    """Eligibility of volunteer `code` for pickup `pid` in snapshot `snap`."""
    model = model or getattr(provider, "model", None) or TravelModel()
    c = static_checks(snap, pid, code)
    now, p, v, H, S = c["now"], c["p"], c["v"], c["H"], c["S"]
    bad, ask, qty, by, deliver = c["bad"], c["ask"], c["qty"], c["by"], c["deliver"]
    avail_from, until, vehicle, a, h, s = c["avail_from"], c["until"], c["vehicle"], c["a"], c["h"], c["s"]
    if provider.expensive:
        # A pair that is already ruled out is not worth a real route search: say so with the cheap straight-line bound.
        extra = lower_bound_reasons(c, provider, model) if (a and h and s and vehicle) else []
        if bad or extra:
            bad = bad + extra
            provider = StraightLineProvider()
    leg1 = provider.route(a, h, vehicle)
    leg2 = provider.route(h, s, vehicle)
    blocked = {tuple(x) for x in snap.get("blocked", [])}
    for n, leg, where in ((1, leg1, "to the collection point"), (2, leg2, "from the collection point to the shelter")):
        if (pid, n) in blocked:
            bad.append(_reason("route_blocked", f"The route {where} is marked as unavailable."))
        elif leg["status"] != "ok" and a and h and s and vehicle:
            ask.append(_reason("route_unavailable", f"No route {where}: {leg['detail']}"))

    km = None if leg1["km"] is None or leg2["km"] is None else round(leg1["km"] + leg2["km"], 2)
    limit = v.get("max_km")
    if limit:
        known = km if km is not None else leg1["km"]  # a partial distance is still a lower bound
        if known is not None and known > limit:
            what = "at least " if (km is None or leg1["kind"] == "straight_line") else ""
            bad.append(_reason("distance_exceeds", f"The journey is {what}{known:.1f} km; the volunteer's own limit is {limit:g} km."))
        elif km is None or leg1["kind"] == "straight_line":
            ask.append(_reason("distance_limit_unverified", f"The volunteer travels at most {limit:g} km and the road distance is not known."))

    times = None
    if leg1["status"] == "ok" and leg2["status"] == "ok":
        if leg1["minutes"] is None or leg2["minutes"] is None:
            ask.append(_reason("travel_time_unverified", "No routing engine is configured, so arrival times cannot be estimated. Confirm the timing with the volunteer."))
        else:
            ready = max(now, parse_time(avail_from)) if avail_from else now
            window = parse_window((H or {}).get("window"))
            times = journey(ready, leg1, leg2, window, model)
            if times is None:
                bad.append(_reason("collection_deadline", "The collection point's opening hours are shorter than the loading time."))
            else:
                loaded, done = parse_time(times["pickup_complete"]), parse_time(times["delivery_complete"])
                times["pickup_margin_min"] = int((by - loaded).total_seconds() // 60)
                times["margin_min"] = int((deliver - done).total_seconds() // 60)
                if loaded > by:
                    wait = f", including {times['t2_wait']} min waiting for it to open" if times["t2_wait"] else ""
                    bad.append(_reason("collection_deadline", f"Loading would finish {clock_label(loaded)}{wait}; collection is due by {clock_label(by)} IST."))
                if done > deliver:
                    bad.append(_reason("delivery_deadline", f"Delivery would be complete {clock_label(done)}; it is due by {clock_label(deliver)} IST."))
                if until and parse_time(until) > now and done > parse_time(until):
                    bad.append(_reason("shift_too_short", f"Delivery would be complete {clock_label(done)}; the shift ends {clock_label(parse_time(until))} IST."))

    seen, hard = set(), []
    for r in bad:
        key = (r["code"], "") if r["code"] in ("distance_exceeds", "collection_deadline", "delivery_deadline") else (r["code"], r["detail"])
        if key not in seen:  # one line per geographic rule; the first (most specific) wording wins
            seen.add(key)
            hard.append(r)
    status = REJECTED if hard else VERIFY if ask else FEASIBLE
    return {
        "pickup": pid, "volunteer": code, "status": status, "reasons": hard, "verify": ask,
        "vehicle": vehicle, "capacity": v["capacity"], "until": until,
        "legs": [leg1, leg2], "km_to_supplier": leg1["km"], "km_to_shelter": leg2["km"], "km_total": km,
        "journey": times, "minutes_total": times["total_min"] if times else None,
        "margin_min": times.get("margin_min") if times else None,
    }
