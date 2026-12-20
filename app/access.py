"""Role-based access control and role-scoped views (Phase 5.5A).

Every decision here uses the `Identity` that the server derived from the session
cookie. Nothing the browser sends (a role field, a header, a stored value) is
read as authority. Restricted roles never receive the officer board: their
responses are built from explicit allowlists below, so a field that is not
listed cannot leak.

Ownership (which supplier owns which collection point, which volunteer code
belongs to which account) is kept in the auth database, outside the board, and
is created only by (a) the owner's own first write or registration or (b) an
explicit Duty Officer link. Existing operational records are never assigned to a
new account automatically.
"""

import re

from plan import IST, Conflict, current as _clock_now, driver_of, find_trip, numbers, place, upgrade, view

OFFICER_ACTIONS = {
    "count", "request", "ride", "withdraw", "reserve", "available", "unavailable", "pickup", "pickup_cancel",
    "reopen", "assign", "cancel", "adjust", "review", "pick", "receive", "redirect", "return_start", "return",
    "status", "journey_assign", "journey_pick", "journey_cancel", "reallocate",
}
COMMANDS = {
    "duty_officer": OFFICER_ACTIONS,
    "supplier": {"count", "pick", "status", "journey_pick"},
    "volunteer": {"available", "unavailable", "claim", "pick", "receive", "return_start", "cancel", "status", "journey_claim", "journey_pick", "journey_cancel"},
}
# Endpoint permissions. "any" = any authenticated active account.
ENDPOINTS = {
    "GET /api/auth/me": "any",
    "POST /api/auth/logout": "any",
    "POST /api/auth/password": "any",
    "POST /api/account/profile": "any",
    "GET /api": "any",            # response is filtered to the caller's role
    "POST /api": "any",           # action allowlist and ownership checks per role
    "GET /api/analysis": {"duty_officer"},
    "POST /api/aws/audit": {"duty_officer"},
    "GET /api/aws/board": "any",  # persistence metadata only (table, revision, hash, history): no operational record
    "POST /api/import/preview": {"duty_officer"},
    "POST /api/import/commit": {"duty_officer"},
    "GET /api/import/template": {"duty_officer"},
    "GET /api/officer/directory": {"duty_officer"},
    "POST /api/officer/decision": {"duty_officer"},
    "POST /api/officer/invitation": {"duty_officer"},
    "POST /api/officer/link": {"duty_officer"},
    "POST /api/officer/verify": {"duty_officer"},
    "GET /api/officer/audit": {"duty_officer"},
    # Phase 5.5B demand intelligence: officers only. Public submissions use /api/public/* and carry no session.
    **{f"GET /api/demand/{n}": {"duty_officer"} for n in ("summary", "requests", "request", "reports", "priority", "map")},
    **{f"POST /api/demand/{n}": {"duty_officer"} for n in ("act", "contact", "report", "invite", "invite/revoke", "coords", "coords/remove")},
}
# Phase 5A: geographical intelligence and demonstration controls
ENDPOINTS.update({
    "GET /api/geo/map": {"duty_officer"}, "POST /api/geo/verify": {"duty_officer"}, "POST /api/geo/locate": {"duty_officer"},
    "POST /api/geo/geocode": {"duty_officer"},
    "GET /api/geo/mylocation": {"supplier", "volunteer"}, "POST /api/geo/mylocation": {"supplier", "volunteer"},
    "GET /api/analytics": {"duty_officer"},
    # demonstration only: run.py answers 404 for all of these unless started with --demo
    "GET /api/demo/status": {"duty_officer"}, "GET /api/demo/changes": {"duty_officer"}, "POST /api/demo/scenario": {"duty_officer"},
    "POST /api/demo/reset": {"duty_officer"}, "POST /api/demo/recalculate": {"duty_officer"}, "POST /api/demo/automation": {"duty_officer"},
})
# Phase 5B: routing, matching and simulation. Officer analysis is officer-only; a volunteer sees estimates for their own code.
ENDPOINTS.update({
    **{f"GET /api/routes/{n}": {"duty_officer"} for n in ("intelligence", "pickup", "criticality", "backups", "allocation", "journeys", "reallocation", "traffic", "compare", "options")},
    "POST /api/routes/simulate": {"duty_officer"},
    "POST /api/routes/reallocation": {"duty_officer"},
    "POST /api/routes/traffic": {"duty_officer"},
    "GET /api/routes/mine": {"volunteer"},
})
# Phase 5B.2: automated approval and verification. Officers see and decide; suppliers and volunteers use only the one-time-code steps of their own deliveries.
ENDPOINTS.update({
    **{f"GET /api/automation/{n}": {"duty_officer"} for n in ("summary", "evaluations", "evaluation", "orgs", "dispatch", "stock", "audit", "delivery")},
    **{f"POST /api/automation/{n}": {"duty_officer"} for n in ("decision", "org", "org/revoke", "enrolment", "settings", "dispatch/run", "dispatch/post", "stock/verify", "otp/reissue", "ai/explain", "dispute/resolve")},
    "GET /api/verify/mine": {"volunteer"}, "GET /api/verify/supplier": {"supplier"},
    "POST /api/verify/collect": {"volunteer"}, "POST /api/verify/receipt": {"volunteer"}, "POST /api/verify/failed": {"volunteer"},
    "POST /api/verify/handover": {"supplier"}, "POST /api/verify/return": {"supplier"}, "POST /api/verify/dispute": {"supplier", "volunteer"},
})
PUBLIC_ENDPOINTS = ("GET /api/public", "POST /api/auth/login", "POST /api/auth/register", "POST /api/auth/verify-contact", "POST /api/public/dispute", "GET static",
                    "POST /api/public/request", "POST /api/public/report", "POST /api/public/track", "POST /api/public/invite", "POST /api/public/invite/submit")


class Forbidden(Exception):
    def __init__(self, message, reason="forbidden"):
        super().__init__(message)
        self.reason = reason


def role_allowed(identity, endpoint):
    rule = ENDPOINTS.get(endpoint)
    return rule == "any" or (isinstance(rule, set) and identity.role in rule)


def key_of(value):
    return " ".join(str(value).split()).casefold()


def _own(identity, value):
    return isinstance(value, str) and key_of(value) == key_of(identity.code)


# ------------------------------------------------------------------ commands
def authorise(identity, req, doc, auth):
    """Return the command to execute, with identity-derived fields stamped on, or raise Forbidden.
    May record an ownership claim (rolled back by `release_claim` if the write then fails)."""
    if not isinstance(req, dict) or not isinstance(req.get("action"), str):
        raise Forbidden("Unsupported operation.", "invalid")
    action = req["action"]
    allowed = COMMANDS.get(identity.role, set())
    if action not in allowed:
        raise Forbidden("Your account is not permitted to do this.", "role")
    out = {k: v for k, v in req.items() if k not in ("role", "account", "owner")}
    out["by"] = identity.code
    claimed = None
    upgrade(doc)
    if identity.role == "duty_officer" or action == "status":
        return out, claimed
    if identity.role == "volunteer":
        if action in ("available", "unavailable", "claim", "journey_claim"):
            if out.get("driver") not in (None, "") and not _own(identity, out["driver"]):
                raise Forbidden("You can only act for your own volunteer code.", "ownership")
            out["driver"] = identity.code
        elif action in ("journey_pick", "journey_cancel"):
            j = (doc.get("journeys") or {}).get(out.get("journey")) if isinstance(out.get("journey"), str) else None
            if not j or j["driver"] != key_of(identity.code):
                raise Forbidden("You can only act on your own assignments.", "ownership")
            out["driver"] = identity.code
        else:  # pick / receive / return_start / cancel act on an existing delivery
            driver = _trip_driver(doc, out)
            if driver is None or driver != key_of(identity.code):
                raise Forbidden("You can only act on your own assignments.", "ownership")
            out["driver"] = identity.code
        return out, claimed
    # supplier
    if action == "journey_pick":
        j = (doc.get("journeys") or {}).get(out.get("journey")) if isinstance(out.get("journey"), str) else None
        if not j or j["hub"] not in auth.owned("hub", identity.id):
            raise Forbidden("You can only confirm handover of your own stock.", "ownership")
        out["driver"] = j["driver"]
        return out, claimed
    if action == "pick":
        driver = _trip_driver(doc, out, with_trip=True)
        if driver is None or driver[1]["hub"] not in auth.owned("hub", identity.id):
            raise Forbidden("You can only confirm handover of your own stock.", "ownership")
        out["driver"] = driver_of(*driver)
        return out, claimed
    # supplier count: the collection point must be theirs, or new
    try:
        name = place(out.get("name"))
    except Conflict as exc:
        raise Forbidden(str(exc), "invalid")
    key = name.casefold()
    owner = auth.owner_of("hub", key)
    if owner is not None and owner != identity.id:
        raise Forbidden("That collection point name is not available to your account.", "ownership")
    if owner is None:
        if key in doc["hubs"]:
            raise Forbidden("A record with this name already exists and has not been linked to any account. "
                            "Ask a Duty Officer to review it.", "unlinked")
        if len(auth.owned("hub", identity.id)) >= 20:
            raise Forbidden("An organisation can register up to 20 collection points.", "limit")
        if not auth.claim("hub", key, identity.id):
            raise Forbidden("That collection point name is not available to your account.", "ownership")
        claimed = key
    out["name"] = name
    out["organisation"] = identity.display_name  # an organisation cannot record stock under another's name
    if not out.get("area"):
        out["area"] = (identity.profile or {}).get("collection_area", "")
    return out, claimed


def _trip_driver(doc, req, with_trip=False):
    try:
        driver, t = find_trip(doc, req)
    except Conflict:
        return None
    return (driver, t) if with_trip else driver_of(driver, t)


# ------------------------------------------------------------------ messages
GENERIC = {
    "insufficient_stock": "This pickup can no longer be fulfilled from current stock. Choose another.",
    "insufficient_demand": "This pickup can no longer be delivered against the current request. Choose another.",
    "reconciliation_required": "This pickup is on hold while a Duty Officer reviews it.",
    "window": "This pickup no longer fits its time window.",
}


def clean_message(identity, reason, message):
    """Messages from the planner may name private collection points or stock levels. Restricted
    roles receive a generic message for those reasons."""
    if identity.role == "duty_officer":
        return message
    return GENERIC.get(reason, message)


# ------------------------------------------------------------------ views
def _iso_now():
    return _clock_now().isoformat(timespec="seconds")


def view_for(identity, doc, auth):
    upgrade(doc)
    if identity.role == "supplier":
        return supplier_view(identity, doc, auth)
    if identity.role == "volunteer":
        return volunteer_view(identity, doc, auth)
    raise Forbidden("Officer views are built by the board service.", "role")


def _hub_row(h):
    return {k: h.get(k) for k in ("name", "organisation", "area", "quantity", "reported", "until", "by", "committed",
                                   "posted", "free", "issue", "returned_pending", "recount")}


def supplier_view(identity, doc, auth):
    now = _clock_now()
    mine = auth.owned("hub", identity.id)
    v = view(doc, now)
    hubs = {k: _hub_row(h) | {"key": k} for k, h in v["hubs"].items() if k in mine}
    names = {k: h["name"] for k, h in doc["hubs"].items()}
    sites = {k: s["name"] for k, s in doc["sites"].items()}
    pickups = []
    for p in doc["pickups"].values():
        if p["hub"] not in mine:
            continue
        pickups.append({"id": p["id"], "status": p["status"], "display": "lapsed" if v["pickups"][p["id"]]["lapsed"] else p["status"],
                        "quantity": p["quantity"], "hub": p["hub"], "hub_name": names.get(p["hub"], p["hub"]),
                        "site_name": sites.get(p["site"], p["site"]), "pickup_by": p["pickup_by"], "deliver_by": p["deliver_by"],
                        "volunteer": p.get("assigned") if p["status"] in ("reserved", "collected") else None,
                        "delivery": p.get("delivery")})
    pickups.sort(key=lambda r: (r["status"] not in ("open", "reserved"), r["pickup_by"]))
    trips = []
    for driver, t in doc["trips"].items():
        if t["hub"] in mine:
            trips.append({"id": t.get("id"), "pickup": t.get("pickup"), "hub": t["hub"], "hub_name": names.get(t["hub"], t["hub"]),
                          "site_name": sites.get(t["site"], t["site"]), "volunteer": driver_of(driver, t), "qty": t["qty"],
                          "journey": t.get("journey"), "seq": t.get("seq"),
                          "state": t["state"], "status": t.get("status"), "depart": t["depart"], "expires": t.get("expires"),
                          "picked": t.get("picked"), "delivered": t.get("delivered", 0), "returned": t.get("returned", 0),
                          "rev": t.get("rev", 0)})
    history = [{"id": h.get("id"), "status": h.get("status"), "hub_name": h.get("hub_name"), "site_name": h.get("site_name"),
                "volunteer": h.get("driver"), "qty": h.get("qty"), "delivered": h.get("delivered", 0),
                "returned": h.get("returned", 0), "picked": h.get("picked"), "closed": h.get("closed")}
               for h in doc.get("history", []) if h.get("hub") in mine and h.get("driver")]
    log = [{"time": e.get("time"), "note": e.get("note"), "kind": e.get("kind"), "revision": e.get("revision"), "by": e.get("by")}
           for e in doc["log"] if e.get("hub") in mine or (e.get("kind") == "count" and e.get("key") in mine)][:100]
    return {
        "role": "supplier", "version": doc["version"], "now": now.isoformat(timespec="seconds"),
        "organisation": {"name": identity.display_name, "code": identity.code, **identity.profile},
        "hubs": hubs, "pickups": pickups, "deliveries": trips, "history": history, "log": log,
        "totals": {
            "on_hand": sum(h["quantity"] for h in hubs.values() if not h["issue"]) if hubs else None,
            "available": sum(h["free"] for h in hubs.values() if h["free"] is not None) if hubs else None,
            "reserved": sum(h["committed"] for h in hubs.values()) if hubs else None,
            "handovers_due": len({t.get("journey") or t["id"] for t in trips if t["state"] == "reserved"}),
            "open_pickups": sum(1 for p in pickups if p["status"] == "open"),
            "donated_qty": sum(h["delivered"] or 0 for h in history) + sum(t["delivered"] for t in trips),
        },
        "notifications": _supplier_notes(hubs, pickups, trips),
    }


def _supplier_notes(hubs, pickups, trips):
    out = []
    grouped = {}
    for t in trips:
        if t["state"] == "reserved" and t.get("journey"):
            grouped.setdefault(t["journey"], []).append(t)
    shown = set()
    for t in trips:
        if t["state"] == "reserved" and t.get("journey"):
            if t["journey"] in shown:
                continue
            shown.add(t["journey"])
            rows = grouped[t["journey"]]
            out.append({"severity": "info", "title": f"Volunteer {t['volunteer']} will collect {sum(r['qty'] for r in rows)} blankets in one trip",
                        "detail": f"{t['hub_name']} → {len(rows)} shelters ({', '.join(r['site_name'] for r in sorted(rows, key=lambda r: r.get('seq') or 0))}). Confirm one handover when they collect.",
                        "ref": t["id"], "journey": t["journey"]})
        elif t["state"] == "reserved":
            out.append({"severity": "info", "title": f"Volunteer {t['volunteer']} will collect {t['qty']} blankets",
                        "detail": f"{t['hub_name']} → {t['site_name']}. Confirm handover when they collect.", "ref": t["id"]})
        if t["state"] == "returning":
            out.append({"severity": "warning", "title": f"{t['qty']} blankets are returning to {t['hub_name']}",
                        "detail": "A Duty Officer will ask you to recount.", "ref": t["id"]})
    posted = [p for p in pickups if p["status"] == "open"]
    if posted:  # an approved pickup that draws on this supplier's stock, not yet claimed
        out.append({"severity": "info", "title": f"{len(posted)} pickup{'s' if len(posted) != 1 else ''} posted from your stock",
                    "detail": "A volunteer has not claimed it yet. Keep the blankets available.", "ref": posted[0]["id"]})
    for k, h in hubs.items():
        if h["recount"]:
            out.append({"severity": "warning", "title": f"Recount {h['name']}", "detail": "Returned goods need a fresh count.", "ref": k})
        elif h["issue"]:
            out.append({"severity": "warning", "title": f"Count expired at {h['name']}", "detail": h["issue"], "ref": k})
    return out


def _eligible(v, p, volunteers, trips, code_key, now_iso):
    """Mirror of the claim rules a volunteer can check from their own record."""
    me = volunteers.get(code_key)
    return bool(me) and code_key not in trips and me["capacity"] >= p["quantity"] and me["until"] > now_iso \
        and me["from"] <= p["pickup_by"]


def volunteer_view(identity, doc, auth):
    now = _clock_now()
    now_iso = now.isoformat(timespec="seconds")
    key = key_of(identity.code)
    v = view(doc, now)
    me = doc["volunteers"].get(key)
    trip = doc["trips"].get(key)
    sites = {k: s["name"] for k, s in doc["sites"].items()}
    ops_open = []
    if me and not trip:
        for p in doc["pickups"].values():
            row = v["pickups"][p["id"]]
            if p["status"] != "open" or row["lapsed"] or not _eligible(v, p, doc["volunteers"], doc["trips"], key, now_iso):
                continue
            H, S = v["hubs"].get(p["hub"]), v["sites"].get(p["site"])
            if not H or H["issue"] or H["free"] < p["quantity"] or not S or S["issue"] or S["free"] < p["quantity"]:
                continue
            if p["pickup_by"] > H["until"] or p["deliver_by"] > S["until"]:
                continue
            # Collection point name, organisation and exact place stay hidden until the volunteer claims.
            ops_open.append({"id": p["id"], "rev": p.get("rev", 0), "quantity": p["quantity"], "site_name": sites.get(p["site"], p["site"]),
                             "area": H.get("area") or "Area not given", "pickup_by": p["pickup_by"], "deliver_by": p["deliver_by"]})
        ops_open.sort(key=lambda r: r["pickup_by"])
    active = None
    if trip:
        hub = doc["hubs"].get(trip["hub"], {})
        owner = auth.owner_of("hub", trip["hub"])
        owner_acct = auth.get(owner) if owner else None
        active = {"id": trip.get("id"), "pickup": trip.get("pickup"), "rev": trip.get("rev", 0), "state": trip["state"],
                  "status": trip.get("status"), "qty": trip["qty"], "delivered": trip.get("delivered", 0),
                  "returned": trip.get("returned", 0), "remaining": trip["qty"] - trip.get("delivered", 0) - trip.get("returned", 0),
                  "depart": trip["depart"], "arrival": trip["arrival"], "expires": trip.get("expires"), "picked": trip.get("picked"),
                  "site_name": sites.get(trip["site"], trip["site"]),
                  # revealed only because this volunteer holds the reservation
                  "hub_name": hub.get("name", trip["hub"]), "organisation": hub.get("organisation", ""), "area": hub.get("area", ""),
                  "collection_window": (owner_acct.profile.get("collection_window", "") if owner_acct else ""),
                  "events": trip.get("events", [])[-8:], "receipts": trip.get("receipts", [])}
    journey = None
    if trip and trip.get("journey"):
        jid = trip["journey"]
        j = (doc.get("journeys") or {}).get(jid, {})
        stops = []
        for k, t in doc["trips"].items():
            if t.get("journey") == jid:
                stops.append({"seq": t.get("seq", 1), "delivery": t.get("id"), "pickup": t.get("pickup"), "site_name": sites.get(t["site"], t["site"]),
                              "qty": t["qty"], "delivered": t.get("delivered", 0), "state": t["state"], "status": t.get("status"), "rev": t.get("rev", 0),
                              "remaining": t["qty"] - t.get("delivered", 0) - t.get("returned", 0)})
        for h in doc.get("history", []):
            if h.get("journey") == jid and h.get("driver") == key:
                stops.append({"seq": next((x["seq"] for x in j.get("stops", []) if x["delivery"] == h.get("id")), 99), "delivery": h.get("id"), "pickup": h.get("pickup"),
                              "site_name": h.get("site_name"), "qty": h.get("qty"), "delivered": h.get("delivered", 0), "state": "closed", "status": h.get("status"),
                              "rev": 0, "remaining": 0})
        stops.sort(key=lambda x: x["seq"])
        nxt = next((x["delivery"] for x in stops if x["state"] != "closed"), None)
        for x in stops:
            x["current"] = x["delivery"] == nxt
        carried = sum(x["remaining"] for x in stops if x["state"] in ("moving", "returning"))
        unfinished = sum(x["remaining"] for x in stops if x["state"] != "closed")  # still to deliver, whether or not it is on the vehicle yet
        journey = {"id": jid, "stops": stops, "load": j.get("load"), "capacity": me["capacity"] if me else None, "carrying": carried, "to_deliver": unfinished,
                   "spare_capacity": (me["capacity"] - unfinished) if me else None, "collected": all(x["state"] != "reserved" for x in stops)}
    history = [{"id": h.get("id"), "status": h.get("status"), "hub_name": h.get("hub_name"), "site_name": h.get("site_name"),
                "qty": h.get("qty"), "delivered": h.get("delivered", 0), "returned": h.get("returned", 0), "picked": h.get("picked"),
                "closed": h.get("closed")} for h in doc.get("history", []) if h.get("driver") == key]
    delivered = sum(h["delivered"] or 0 for h in history) + (active["delivered"] if active else 0)
    notes = []
    if not me:
        notes.append({"severity": "info", "title": "Register your availability", "detail": "Pickups appear once your availability and capacity are recorded."})
    elif me["until"] <= now_iso:
        notes.append({"severity": "warning", "title": "Your availability has ended", "detail": "Update it to see open pickups."})
    if ops_open:
        notes.append({"severity": "info", "title": f"{len(ops_open)} eligible pickup{'s' if len(ops_open) != 1 else ''} available",
                      "detail": "They fit your capacity and availability. Claim one from Available Pickups."})
    if journey and not journey["collected"]:
        notes.append({"severity": "info", "title": f"Collect your {len(journey['stops'])}-stop trip",
                      "detail": f"Pick up all {journey['load']} blankets by {active['depart'][5:16].replace('T', ' ')} IST, then deliver in the order shown."})
    elif active and active["state"] == "reserved":
        notes.append({"severity": "info", "title": "Collect your reserved load", "detail": f"Pick up by {active['depart'][5:16].replace('T', ' ')} IST."})
    if active and active["state"] == "moving":
        notes.append({"severity": "info", "title": "Load in transit", "detail": f"Deliver to {active['site_name']} and confirm the quantity received."})
    return {
        "role": "volunteer", "version": doc["version"], "now": now_iso,
        "profile": {"code": identity.code, "display_name": identity.display_name, **identity.profile},
        "availability": {k: me.get(k) for k in ("capacity", "from", "until", "reported")} if me else None,
        "open_pickups": ops_open, "active": active, "journey": journey, "history": history,
        "contributions": {"deliveries": sum(1 for h in history if h["status"] == "DELIVERED"), "blankets_delivered": delivered,
                          "assignments": len(history) + (1 if active else 0)},
        "notifications": notes,
    }


# ------------------------------------------------------------------ officer directory
def officer_directory(doc, auth, now=None):
    """Accounts and unlinked records for the Duty Officer. Emails are masked."""
    upgrade(doc)
    owners_hub, owners_vol = auth.all_owned("hub"), auth.all_owned("volunteer")
    accounts = auth.list_accounts()
    by_id = {a["id"]: a for a in accounts}
    for a in accounts:
        if a["role"] == "supplier":
            a["hubs"] = sorted(k for k, o in owners_hub.items() if o == a["id"])
        if a["role"] == "volunteer":
            a["linked"] = owners_vol.get(key_of(a["code"])) == a["id"]
    vol_keys = set(doc["volunteers"]) | set(doc["rides"]) | set(doc["trips"])
    unlinked_hubs = [{"key": k, "name": h["name"], "organisation": h.get("organisation", ""), "quantity": h["quantity"],
                      "reported": h["reported"], "by": h.get("by")} for k, h in doc["hubs"].items() if k not in owners_hub]
    unlinked_vols = [{"key": k} for k in sorted(vol_keys) if k not in owners_vol]
    return {"accounts": accounts, "pending": [a for a in accounts if a["status"] == "pending"],
            "unlinked_hubs": unlinked_hubs, "unlinked_volunteers": unlinked_vols,
            "invitations": auth.list_invitations(),
            "verifications": [{"kind": k, "ref": r, **v} for (k, r), v in auth.verifications().items()],
            "owners": {"hub": {k: by_id.get(o, {}).get("display_name", "") for k, o in owners_hub.items()}}}


def link_record(auth, doc, officer, kind, key, account_id):
    """Explicit Duty Officer link of an existing record to an account."""
    upgrade(doc)
    acct = auth.get(account_id)
    if not acct or acct.status != "active":
        raise Forbidden("Choose an active account.", "invalid")
    if kind == "hub":
        if acct.role != "supplier" or key not in doc["hubs"]:
            raise Forbidden("Link a collection point to a supplier account.", "invalid")
    elif kind == "volunteer":
        known = set(doc["volunteers"]) | set(doc["rides"]) | set(doc["trips"])
        if acct.role != "volunteer" or key not in known or key_of(acct.code) != key:
            raise Forbidden("A volunteer record can only be linked to the account with the same volunteer code.", "invalid")
    else:
        raise Forbidden("Unknown record type.", "invalid")
    if not auth.claim(kind, key, account_id, officer.id):
        raise Forbidden("That record is already linked to another account.", "conflict")
    auth.audit(officer.id, "record_linked", f"{kind}:{key}", account_id)


def check_volunteer_code(doc, code):
    """A new volunteer account may not silently inherit an existing operational record."""
    upgrade(doc)
    k = key_of(code)
    if k in doc["volunteers"] or k in doc["rides"] or k in doc["trips"] or any(h.get("driver") == k for h in doc.get("history", [])):
        raise Forbidden("That code already appears in operational records. Choose a different code, or ask a Duty Officer "
                        "to link the existing record.", "unlinked")
