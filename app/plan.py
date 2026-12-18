"""Inventory from explicit current observations. No sample points, stock or trips.

Public monitoring context (attendance, weather) is stored separately by
service.py and is never an input to anything in this module.
"""

import re
import threading
from collections import Counter, defaultdict, deque
from datetime import datetime

from cities import CITIES, DEFAULT_CITY
from feeds import IST

# Item types. Each quantity in the ledger belongs to exactly one item and is
# never summed with another item. Only blankets are enabled in this phase; the
# others are declared so records and screens already carry an item field.
ITEMS = {
    "blankets": {"label": "Blankets", "unit": "blankets", "enabled": True},
    "jackets": {"label": "Jackets", "unit": "jackets", "enabled": False},
    "sweaters": {"label": "Sweaters", "unit": "sweaters", "enabled": False},
    "socks": {"label": "Socks", "unit": "pairs", "enabled": False},
    "winter_kits": {"label": "Winter kits", "unit": "kits", "enabled": False},
}
HISTORY_LIMIT = 200  # closed deliveries and withdrawn routes kept on the board
PICKUP_LIMIT = 200  # finished (closed, cancelled, expired) pickups kept on the board
EVENT_LIMIT = 30  # transitions kept on each active delivery
MAX_QTY = 2147483647

# --------------------------------------------------------------------------
# Delivery lifecycle. `status` is the lifecycle state; `state` on a trip is
# the physical custody (reserved at the centre, moving with the volunteer, or
# returning to the centre). An exception (RECONCILIATION_REQUIRED) changes the
# status only: custody is never altered by raising or clearing it.
STATUSES = (
    "OPEN", "RESERVED", "IN_TRANSIT", "PARTIALLY_DELIVERED", "DELIVERED",
    "CANCELLED", "RETURN_PENDING", "RETURNED", "RECONCILIATION_REQUIRED",
)
FINAL = {"DELIVERED", "CANCELLED", "RETURNED"}
TRANSITIONS = {
    "OPEN": {"RESERVED", "CANCELLED"},
    "RESERVED": {"RESERVED", "IN_TRANSIT", "CANCELLED", "RECONCILIATION_REQUIRED"},
    "IN_TRANSIT": {"IN_TRANSIT", "PARTIALLY_DELIVERED", "DELIVERED", "RETURN_PENDING", "RETURNED",
                   "RECONCILIATION_REQUIRED"},
    "PARTIALLY_DELIVERED": {"PARTIALLY_DELIVERED", "DELIVERED", "RETURN_PENDING", "RETURNED",
                            "RECONCILIATION_REQUIRED"},
    "RETURN_PENDING": {"RETURN_PENDING", "RETURNED"},
    "RECONCILIATION_REQUIRED": {"RECONCILIATION_REQUIRED", "RESERVED", "IN_TRANSIT", "PARTIALLY_DELIVERED",
                                "RETURN_PENDING", "CANCELLED", "DELIVERED", "RETURNED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
    "RETURNED": set(),
}
# Which lifecycle phase each command may start from. A phase is the status,
# or "RECONCILIATION_REQUIRED/<custody>" while an exception is open.
R_RESERVED = "RECONCILIATION_REQUIRED/reserved"
R_MOVING = "RECONCILIATION_REQUIRED/moving"
R_RETURNING = "RECONCILIATION_REQUIRED/returning"
ALLOWED = {
    "reserve": {"OPEN"},
    "claim": {"OPEN"},
    "assign": {"OPEN"},
    "withdraw": {"OPEN"},
    "cancel": {"RESERVED", R_RESERVED},
    "adjust": {"RESERVED", R_RESERVED},
    "review": {"RESERVED", R_RESERVED},
    "pick": {"RESERVED"},
    "receive": {"IN_TRANSIT", "PARTIALLY_DELIVERED", R_MOVING},
    "redirect": {"IN_TRANSIT", "PARTIALLY_DELIVERED", R_MOVING},
    "return_start": {"IN_TRANSIT", "PARTIALLY_DELIVERED", R_MOVING},
    "return": {"IN_TRANSIT", "PARTIALLY_DELIVERED", "RETURN_PENDING", R_MOVING, R_RETURNING},
}
CUSTODY_STATUS = {
    "reserved": {"RESERVED", "RECONCILIATION_REQUIRED"},
    "moving": {"IN_TRANSIT", "PARTIALLY_DELIVERED", "RECONCILIATION_REQUIRED"},
    "returning": {"RETURN_PENDING", "RECONCILIATION_REQUIRED"},
}
PICKUP_STATUSES = ("open", "reserved", "collected", "closed", "cancelled", "expired")
# Commands that carry a record-level revision. When it matches, an unrelated
# change elsewhere on the board does not reject the command: every rule is
# re-checked against the latest board instead.
REBASE = {
    "claim": "pickup_rev", "assign": "pickup_rev", "pickup_cancel": "pickup_rev", "reopen": "pickup_rev",
    "cancel": "delivery_rev", "adjust": "delivery_rev", "review": "delivery_rev", "pick": "delivery_rev",
    "receive": "delivery_rev", "redirect": "delivery_rev", "return_start": "delivery_rev",
    "return": "delivery_rev", "reallocate": "delivery_rev",
}


# Time source. Live mode always uses the real clock. The demonstration seeder (tools/seed_demo.py) replaces
# it for the duration of a seeding run so that 14 days of history can be replayed through the ordinary command
# path with their own timestamps; it is restored afterwards and is never set by any web request.
_LOCAL = threading.local()  # per-thread, so one request's replayed time can never leak into another's


def set_clock(fn):
    """Install (or, with None, remove) a replacement time source for THIS thread only. Returns the previous one."""
    previous = getattr(_LOCAL, "clock", None)
    _LOCAL.clock = fn
    return previous


def current():
    fn = getattr(_LOCAL, "clock", None)
    return fn() if fn else datetime.now(IST)


def stamp():
    return current().isoformat(timespec="seconds")


def initial():
    return {
        "version": 0,
        "hubs": {},
        "sites": {},
        "rides": {},
        "trips": {},
        "pickups": {},
        "volunteers": {},
        "history": [],
        "receipts": [],
        "log": [],
    }


def upgrade(doc):
    """Fill containers added after a board was first written. Idempotent."""
    for key in ("pickups", "volunteers", "journeys"):
        doc.setdefault(key, {})
    doc.setdefault("history", [])
    return doc


class Conflict(Exception):
    """A rule rejected the command. `reason` is a stable machine-readable code."""

    def __init__(self, message, reason="rejected"):
        super().__init__(message)
        self.reason = reason


def require(ok, message, reason="rejected"):
    if not ok:
        raise Conflict(message, reason)


def whole(value, low=0, high=MAX_QTY, message="Enter a whole number of blankets.", reason="quantity"):
    """Integers only: rejects floats, strings and booleans."""
    require(type(value) is int and low <= value <= high, message, reason)
    return value


def remaining(t):
    """Blankets still with the volunteer: picked = delivered + remaining + returned."""
    return t["qty"] - t.get("delivered", 0) - t.get("returned", 0)


def status_of(t):
    if t.get("status"):
        return t["status"]
    return {"reserved": "RESERVED", "returning": "RETURN_PENDING"}.get(t["state"], "IN_TRANSIT")


def phase_of(t):
    s = status_of(t)
    return f"{s}/{t['state']}" if s == "RECONCILIATION_REQUIRED" else s


def natural(t):
    """The lifecycle status implied by custody and quantities alone."""
    if t["state"] == "reserved":
        return "RESERVED"
    if t["state"] == "returning":
        return "RETURN_PENDING"
    return "PARTIALLY_DELIVERED" if t.get("delivered", 0) else "IN_TRANSIT"


def move(t, to, when, by, note, qty=None, reason=""):
    """The only way a delivery changes lifecycle status. Rejects edges not in TRANSITIONS."""
    frm = status_of(t)
    require(to in TRANSITIONS[frm], f"A delivery cannot move from {frm} to {to}.", "invalid_transition")
    t["status"] = to
    t["rev"] = t.get("rev", 0) + 1
    t["events"] = (t.get("events", []) + [{
        "time": when, "by": by, "from": frm, "to": to, "qty": qty, "note": note, "reason": reason,
    }])[-EVENT_LIMIT:]
    return frm


TRANSITION_HELP = {
    ("pick", "IN_TRANSIT"): "Already collected. Confirm a receipt or physical return.",
    ("pick", "PARTIALLY_DELIVERED"): "Already collected. Confirm a receipt or physical return.",
    ("pick", R_RESERVED): "Resolve the reconciliation first: adjust or cancel the reservation, or recount.",
    ("cancel", "IN_TRANSIT"): "Already collected. Confirm a receipt or physical return.",
    ("cancel", "PARTIALLY_DELIVERED"): "Already collected. Confirm a receipt or physical return.",
    ("cancel", "RETURN_PENDING"): "Already collected. Confirm the physical return instead.",
    ("receive", "RESERVED"): "Record the physical pickup first.",
    ("receive", "RETURN_PENDING"): "This load is being returned to the collection centre. Confirm the return.",
    ("redirect", "RESERVED"): "Not collected yet. Adjust or cancel the reservation instead of redirecting.",
    ("return", "RESERVED"): "Not collected yet. Cancel the reservation to release it.",
    ("return_start", "RESERVED"): "Not collected yet. Cancel the reservation to release it.",
    ("return_start", "RETURN_PENDING"): "A return is already pending for this delivery.",
}


def allowed(action, t):
    phase = phase_of(t)
    require(
        phase in ALLOWED[action],
        TRANSITION_HELP.get((action, phase))
        or f"This step is not possible while the delivery is {phase.replace('/', ' · ').replace('_', ' ').lower()}.",
        "invalid_transition",
    )


def reason_text(value, needed):
    """A short free-text reason. Rejects contact details like every other field."""
    if value in (None, "") and not needed:
        return ""
    require(isinstance(value, str) and value.strip(), "Give a short reason for this change.", "reason")
    return place(value, 160)


def label(value):
    require(isinstance(value, str), "Enter a valid name or team code.")
    name = " ".join(value.split())
    require(
        1 <= len(name) <= 50
        and any(c.isalnum() for c in name)
        and all(c.isalnum() or c in " ._()-/" for c in name)
        # Seven or more digits in a row reads as a phone number, not a code.
        and not re.search(r"\d{7,}", name.replace(" ", "")),
        "Use a short name or code without contact details.",
    )
    return name


PLACE_CHARS = " ._()-/,&'#:"


def place(value, limit=120):
    """A place or organisation name. Wider than label() so real shelter names
    fit, but still rejects anything that looks like contact details."""
    require(isinstance(value, str), "Enter a valid place name.")
    name = " ".join(value.split())
    require(
        1 <= len(name) <= limit
        and any(c.isalnum() for c in name)
        and all(c.isalnum() or c in PLACE_CHARS for c in name)
        and not re.search(r"\d{7,}", name.replace(" ", "")),
        "Use a place name or code without phone numbers, emails or other contact details.",
    )
    return name


def optional_place(value, default, limit=80):
    if value is None:
        return default
    if isinstance(value, str) and not value.strip():
        return ""
    return place(value, limit)


def ident(prefix, req, taken=()):
    """Stable record ID derived from the client's command ID. Lengthens the
    token rather than reuse an ID already on the board."""
    token = re.sub(r"[^A-Za-z0-9]", "", str(req.get("id", ""))).upper()
    for size in (8, 12, 16, 24, 32, 64):
        candidate = f"{prefix}-{token[:size] or 'LOCAL'}"
        if candidate not in taken:
            return candidate
    raise Conflict("Could not allocate a unique record ID. Submit again.", "id_collision")


def delivery_ids(doc):
    return {t.get("id") for t in doc["trips"].values()} | {h.get("id") for h in doc.get("history", [])}


# ------------------------------------------------------------------ multi-stop journeys (Phase 5B.1)
# A journey is one volunteer carrying several authorised deliveries from ONE collection point in one trip. Every stop is an
# ordinary delivery record (its own custody, receipts, redirects, returns and reconciliation). The first sits under the volunteer's
# code, as every single delivery always has; further stops sit under "<code>~2", "<code>~3", ... A "~" can never appear in a volunteer
# code, so a stop can never be mistaken for another volunteer. Existing boards and single deliveries are untouched.
JOURNEY_LIMIT = 40
MAX_STOPS = 6


def driver_of(key, t):
    """The volunteer a delivery belongs to (its dict key unless it is a later stop of a journey)."""
    return t.get("driver") or key


def slot_key(driver, seq):
    return driver if seq <= 1 else f"{driver}~{seq}"


def drivers_busy(trips):
    """Volunteer codes that currently carry something: one per volunteer however many stops they have."""
    return {driver_of(k, t) for k, t in trips.items()}


def journey_ids(doc):
    return set(doc.get("journeys", {}))


def normalise_journeys(doc, when):
    """Keep the journey bookkeeping consistent after any command: a volunteer whose first stop closed keeps the others, now under their own code
    (so the volunteer still counts as busy); a journey with no active stop is marked closed and the oldest closed ones are dropped."""
    trips, journeys = doc["trips"], doc.setdefault("journeys", {})
    by_driver = {}
    for key, t in trips.items():
        if "~" in key:
            by_driver.setdefault(driver_of(key, t), []).append(key)
    for driver, keys in by_driver.items():
        if driver not in trips:
            first = sorted(keys, key=lambda k: int(k.rsplit("~", 1)[1]))[0]
            trips[driver] = trips.pop(first)
    live = {t.get("journey") for t in trips.values() if t.get("journey")}
    for jid, j in journeys.items():
        if jid not in live and not j.get("closed"):
            j["closed"] = when
    closed = sorted((j for j in journeys.values() if j.get("closed")), key=lambda j: j["closed"], reverse=True)
    for j in closed[JOURNEY_LIMIT:]:
        del journeys[j["id"]]


def close(doc, record, driver, state, when, by, status=None):
    """Archive a finished trip or withdrawn route on the board's history."""
    entry = {
        "status": status or state.upper(),
        "pickup": record.get("pickup"),
        "reserved_qty": record.get("reserved_qty"),
        "delivered": record.get("delivered", 0),
        "returned": record.get("returned", 0),
        "receipts": record.get("receipts", []),
        "events": record.get("events", []),
        "redirects": record.get("redirects", []),
        "id": record.get("id"),
        "route": record.get("route", record.get("id")),
        "driver": driver_of(driver, record),
        "journey": record.get("journey"),
        "hub": record["hub"],
        "site": record["site"],
        "hub_name": doc["hubs"].get(record["hub"], {}).get("name", record["hub"]),
        "site_name": doc["sites"].get(record["site"], {}).get("name", record["site"]),
        "item": record.get("item", "blankets"),
        "qty": record.get("qty"),
        "capacity": record.get("quantity"),
        "depart": record.get("depart"),
        "arrival": record.get("arrival"),
        "claimed": record.get("claimed"),
        "picked": record.get("picked"),
        "closed": when,
        "closed_by": by,
        "state": state,
    }
    doc["history"] = ([entry] + doc.get("history", []))[:HISTORY_LIMIT]


def future(text, now):
    t = datetime.fromisoformat(text)
    if t.tzinfo is None:
        t = t.replace(tzinfo=IST)
    require(t > now, "Choose a future time in IST.")
    return t.astimezone(IST).isoformat(timespec="seconds")


def lapsed(p, now):
    return p["status"] == "open" and datetime.fromisoformat(p["pickup_by"]) <= now


def numbers(doc, now):
    """Per-location ledger. Reserved = claimed, not yet collected. Committed at a
    shelter = reserved plus blankets still moving towards it. Posted = open
    pickups not yet claimed (visible to volunteers, not yet reserved)."""
    reserved = Counter()
    inbound = Counter()
    posted_out, posted_in = Counter(), Counter()
    for t in doc["trips"].values():
        if t["state"] == "reserved":
            reserved[t["hub"]] += t["qty"]
        if t["state"] in ("reserved", "moving"):
            inbound[t["site"]] += remaining(t)
    for p in doc.get("pickups", {}).values():
        if p["status"] == "open" and not lapsed(p, now):
            posted_out[p["hub"]] += p["quantity"]
            posted_in[p["site"]] += p["quantity"]

    def compute(group, held, posted):
        out = {}
        for key, x in doc[group].items():
            gap = x["quantity"] - held[key]
            problem = (
                "Recount after return"
                if x.get("recount")
                else "Reported below commitments"
                if gap < 0
                else "Confirmation expired"
                if datetime.fromisoformat(x["until"]) <= now
                else ""
            )
            out[key] = {
                **x,
                "committed": held[key],
                "posted": posted[key],
                "issue": problem,
                "free": None if problem else gap,
            }
        return out

    return compute("hubs", reserved, posted_out), compute("sites", inbound, posted_in)


def lane_issue(r, hubs, sites, now):
    if hubs[r["hub"]]["issue"] or sites[r["site"]]["issue"]:
        return "Refresh or reconcile counts"
    if datetime.fromisoformat(r["depart"]) <= now:
        return "Departure passed"
    if (
        r["depart"] > hubs[r["hub"]]["until"]
        or r["arrival"] > sites[r["site"]]["until"]
    ):
        return "Outside the confirmed windows"
    return ""


def allocation(hubs, sites, rides):
    """Exact max flow on confirmed direct routes. Residual edges permit reassignment."""
    cap = defaultdict(int)
    adj = defaultdict(list)

    def add(u, v, n):
        adj[u].append(v)
        adj[v].append(u)
        cap[u, v] = n

    start, finish = "start", "finish"
    for key, v in hubs.items():
        if v["free"] is not None:
            add(start, ("hub", key), v["free"])
    for key, v in sites.items():
        if v["free"] is not None:
            add(("site", key), finish, v["free"])
    for driver, r in sorted(rides.items(), key=lambda x: (x[1]["depart"], x[0])):
        if r["issue"]:
            continue
        add(("hub", r["hub"]), ("ride", driver), r["quantity"])
        add(("ride", driver), ("site", r["site"]), r["quantity"])
    while True:
        q = deque([start])
        parent = {start: None}
        while q and finish not in parent:
            u = q.popleft()
            for v in adj[u]:
                if v not in parent and cap[u, v] > 0:
                    q.append(v)
                    parent[v] = u
        if finish not in parent:
            break
        edges = []
        v = finish
        while v != start:
            u = parent[v]
            edges.append((u, v))
            v = u
        delta = min(cap[e] for e in edges)
        for u, v in edges:
            cap[u, v] -= delta
            cap[v, u] += delta
    return {k: cap[("ride", k), ("hub", r["hub"])] for k, r in rides.items()}


def subtotal(rows):
    values = [v["free"] for v in rows.values() if v["free"] is not None]
    return sum(values) if values else None


def view(doc, now=None):
    now = now or current()
    upgrade(doc)
    hubs, sites = numbers(doc, now)
    rides = {
        k: {**v, "issue": lane_issue(v, hubs, sites, now)}
        for k, v in doc["rides"].items()
    }
    loads = allocation(hubs, sites, rides)
    for k, v in rides.items():
        v["load"] = loads[k]
    supply, need = subtotal(hubs), subtotal(sites)
    available = sum(loads.values())
    if any(x["issue"] for x in list(hubs.values()) + list(sites.values())):
        advice = "Review expired or conflicting reports. These locations are excluded from new assignments."
    elif supply is None:
        advice = "Record a physical count at a collection point. No available stock has been reported."
    elif need is None:
        advice = "Ask a shelter for its current outstanding request. Occupancy cannot establish blanket demand."
    elif not need:
        advice = "There is no remaining unassigned demand in the current reports."
    elif not supply:
        advice = "No unreserved stock remains at the reporting points. Confirm additional supplies before planning."
    elif available < min(supply, need):
        advice = f"Confirmed routes leave {min(supply, need) - available} matchable blankets without transport. Check pickup points, capacities and windows."
    elif supply < need:
        advice = f"Reported demand exceeds available blankets by {need - supply}. Verify new contributions at collection points."
    else:
        advice = "Confirmed routes can cover the current open requests. Review and reserve each load before pickup."
    return {
        "version": doc["version"],
        "now": now.isoformat(timespec="seconds"),
        "hubs": hubs,
        "sites": sites,
        "rides": rides,
        "trips": doc["trips"],
        "supply": supply,
        "need": need,
        "advice": advice,
        "suggested": available
        if need is not None
        and supply is not None
        and any(not v["issue"] for v in rides.values())
        else None,
        "pickups": {k: {**p, "lapsed": lapsed(p, now)} for k, p in doc["pickups"].items()},
        "volunteers": doc["volunteers"],
        "history": doc.get("history", []),
        "log": doc["log"],
    }


def expiry_report(doc, now=None):
    """Read-only list of reservations whose pickup deadline has passed and open
    pickups nobody claimed in time. Nothing is released: a missed confirmation
    does not prove the goods were not collected, so a coordinator reviews each."""
    now = now or current()
    upgrade(doc)
    out = []
    for driver, t in doc["trips"].items():
        expires = t.get("expires") or t.get("arrival")
        if t["state"] == "reserved" and expires and datetime.fromisoformat(expires) <= now:
            out.append({"kind": "reservation_expired", "delivery": t.get("id"), "driver": driver,
                        "pickup": t.get("pickup"), "hub": t["hub"], "expires": expires, "custody": "reserved"})
    for key, p in doc["pickups"].items():
        if lapsed(p, now):
            out.append({"kind": "pickup_lapsed", "pickup": key, "hub": p["hub"], "expires": p["pickup_by"]})
    return out


# ------------------------------------------------------------------ reconciliation
def flag_affected(doc, table, key, now, when, by):
    """After a count or request is replaced: if it now falls below what is
    already committed, mark every linked active delivery for reconciliation.
    Custody is unchanged; nothing is cancelled or reassigned automatically."""
    hubs, sites = numbers(doc, now)
    row = (hubs if table == "hubs" else sites)[key]
    if row["quantity"] >= row["committed"]:
        return []
    kind = "stock_below" if table == "hubs" else "demand_reduced"
    hit = []
    for t in doc["trips"].values():
        linked = (t["hub"] == key and t["state"] == "reserved") if table == "hubs" else (
            t["site"] == key and t["state"] in ("reserved", "moving"))
        if not linked or status_of(t) == "RECONCILIATION_REQUIRED":
            continue
        cause = (f"Collection point recount {row['quantity']} is below the {row['committed']} reserved there."
                 if table == "hubs" else
                 f"Shelter request reduced to {row['quantity']}; {row['committed']} already committed.")
        t["exception"] = {"kind": kind, "table": table, "key": key, "raised": when, "by": by, "cause": cause}
        move(t, "RECONCILIATION_REQUIRED", when, by, cause, remaining(t), kind)
        hit.append(t.get("id"))
    return hit


def settle(doc, now, when, by):
    """Clear exceptions whose cause no longer holds, restoring the status that
    custody implies. Runs after every accepted command, in the same write."""
    hubs, sites = numbers(doc, now)
    cleared = []
    for t in doc["trips"].values():
        ex = t.get("exception")
        if status_of(t) != "RECONCILIATION_REQUIRED" or not ex:
            continue
        if ex["kind"] == "stock_below":
            row = hubs.get(ex["key"])
            ok = t["state"] != "reserved" or t["hub"] != ex["key"] or (row and row["quantity"] >= row["committed"])
        else:
            row = sites.get(ex["key"])
            ok = t["state"] == "returning" or t["site"] != ex["key"] or (row and row["quantity"] >= row["committed"])
        if ok:
            t.pop("exception")
            move(t, natural(t), when, by, "Reconciled: commitments are within the current report.", remaining(t))
            cleared.append(t.get("id"))
    return cleared


def find_trip(doc, req):
    """Locate an active delivery by delivery ID (preferred) or volunteer code.
    A closed delivery gives a clear invalid-transition message."""
    trips = doc["trips"]
    did = req.get("delivery")
    if did not in (None, ""):
        require(isinstance(did, str) and re.fullmatch(r"DL-[A-Z0-9]{1,64}", did), "Unknown delivery.", "not_found")
        for driver, t in trips.items():
            if t.get("id") == did:
                if req.get("driver") not in (None, ""):
                    require(label(req["driver"]).casefold() == driver_of(driver, t),
                            "This delivery belongs to a different volunteer.", "not_found")
                return driver, t
        for h in doc.get("history", []):
            if h.get("id") == did:
                raise Conflict(f"Delivery {did} is already {h.get('status', h['state']).replace('_', ' ').lower()}. "
                               "Nothing was changed.", "invalid_transition")
        raise Conflict("No active delivery with that ID.", "not_found")
    driver = label(req["driver"]).casefold()
    require(driver in trips, "No active trip for that volunteer.", "not_found")
    return driver, trips[driver]


def release_pickup(doc, t, now, when, by, outcome):
    """A reservation ended before pickup: reopen the shared pickup while its
    deadline is still ahead, otherwise mark it expired for coordinator review."""
    p = doc["pickups"].get(t.get("pickup") or "")
    if not p:
        return None
    status = "open" if datetime.fromisoformat(p["pickup_by"]) > now else "expired"
    p.update(status=status, assigned=None, reserved_at=None, expires=None, delivery=None,
             rev=p.get("rev", 0) + 1, updated=when, updated_by=by)
    p["changes"] = (p.get("changes", []) + [{"time": when, "by": by, "change": outcome, "status": status}])[-EVENT_LIMIT:]
    return status


def touch_pickup(doc, t, status, when, by, change):
    p = doc["pickups"].get(t.get("pickup") or "")
    if p:
        # A finished pickup holds no assignment (inventory invariant); the delivery id stays in its change history.
        release = {"assigned": None, "delivery": None, "reserved_at": None, "expires": None} if status in ("closed", "cancelled", "expired") else {}
        p.update(status=status, rev=p.get("rev", 0) + 1, updated=when, updated_by=by, **release)
        p["changes"] = (p.get("changes", []) + [{"time": when, "by": by, "change": change, "status": status, "delivery": t.get("id")}])[-EVENT_LIMIT:]


def prune_pickups(doc):
    pickups = doc["pickups"]
    done = sorted((k for k, p in pickups.items() if p["status"] in ("closed", "cancelled", "expired")),
                  key=lambda k: pickups[k].get("updated") or pickups[k]["created"], reverse=True)
    for k in done[PICKUP_LIMIT:]:
        del pickups[k]


def apply(doc, req):
    """Validate and apply one command to `doc` in memory. The caller saves the
    result with a conditional write, so a concurrent change re-runs this."""
    now = current()
    when = now.isoformat(timespec="seconds")
    upgrade(doc)
    action = req["action"]
    require(isinstance(action, str), "Unsupported operation.")
    rev_field = REBASE.get(action)
    rebase = rev_field is not None and type(req.get(rev_field)) is int
    require(type(req.get("version")) is int, "Board updated by another action. Review the latest figures and submit again.",
            "stale_revision")
    if rebase:
        # Record-level optimistic concurrency: the record's own revision is
        # checked below; the board revision may have moved for unrelated reasons.
        require(req["version"] <= doc["version"], "Unknown board revision. Reload the board.", "stale_revision")
    else:
        require(doc["version"] == req["version"],
                "Board updated by another action. Review the latest figures and submit again.", "stale_revision")
    by = label(req["by"])
    require(req.get("confirmed") is True, "Confirm this observation or action.", "unconfirmed")
    qty = req.get("quantity")
    if action in ("count", "request", "ride"):
        require(
            type(qty) is int and 0 <= qty <= MAX_QTY,
            "Enter a non-negative whole number of blankets.", "quantity",
        )
    item = req.get("item", "blankets")
    require(
        isinstance(item, str) and item in ITEMS and ITEMS[item]["enabled"],
        "Only blankets can be recorded in this phase.",
    )
    city = req.get("city", DEFAULT_CITY)
    require(isinstance(city, str) and city in CITIES, "Choose a supported city.")
    doc.setdefault("history", [])
    note = _command(doc, req, action, now, when, by, qty, item, city)
    normalise_journeys(doc, when)
    cleared = settle(doc, now, when, by)
    if cleared:
        doc.setdefault("_event", {})["cleared"] = cleared
        note += f" · reconciled {', '.join(c for c in cleared if c)}"
    prune_pickups(doc)
    return note


def _command(doc, req, action, now, when, by, qty, item, city):
    if action in ("count", "request"):
        table = "hubs" if action == "count" else "sites"
        name = place(req["name"])
        ref = None
        code = req.get("ref")
        if action == "request" and code not in (None, ""):
            require(
                isinstance(code, str) and code.isdigit() and 1 <= len(code) <= 6
                and CITIES[city]["shelter_source"] == "dusib",
                "Choose a shelter from the public list, or leave the shelter code empty.",
            )
            ref = {"city": city, "source": "dusib", "code": code}
            key = f"ns-{code}"
        else:
            key = name.casefold()
        until = future(req["until"], now)
        previous = doc[table].get(key, {})
        old = previous.get("quantity")
        record = {
            "name": name,
            "quantity": qty,
            "reported": when,
            "until": until,
            "by": by,
            "item": item,
            "city": city,
            "registered": previous.get("registered", when),
        }
        if action == "count":
            record["organisation"] = optional_place(req.get("organisation"), previous.get("organisation", ""))
            record["area"] = optional_place(req.get("area"), previous.get("area", ""))
        if ref or previous.get("ref"):
            record["ref"] = ref or previous["ref"]
        change = reason_text(req.get("reason"), False)
        if change:
            record["reason"] = change
        # A recount replaces the previous count, including any returned-goods flag.
        doc[table][key] = record
        affected = flag_affected(doc, table, key, now, when, by)
        doc["_event"] = {"kind": action, "key": key, "item": item, "qty": qty, "prev": old,
                         "reason": change, "affected": affected}
        tail = f" · reconciliation required for {', '.join(a for a in affected if a)}" if affected else ""
        return (f"{name} · {'counted on site' if table == 'hubs' else 'outstanding request'} {qty} · previously "
                f"{old if old is not None else 'unknown'} · valid until {until[:16].replace('T', ' ')} IST{tail}")

    if action in ("available", "unavailable"):
        return _availability(doc, req, action, now, when, by, item, city)
    if action in ("pickup", "pickup_cancel", "reopen"):
        return _pickup(doc, req, action, now, when, by, item, city)
    if action == "claim":
        return _claim(doc, req, now, when, by)
    if action == "assign":  # Duty Officer assignment: the same rules as a claim, plus a recorded reason
        return _claim(doc, req, now, when, by, reason_text(req.get("reason"), True))
    if action in ("journey_claim", "journey_assign"):  # a volunteer's own trip, or an officer's assignment of one (with a recorded reason)
        return _journey_assign(doc, req, now, when, by, reason_text(req.get("reason"), True) if action == "journey_assign" else None)
    if action == "journey_pick":
        return _journey_pick(doc, req, now, when, by)
    if action == "journey_cancel":
        return _journey_cancel(doc, req, now, when, by)
    if action == "reallocate":
        return _reallocate(doc, req, now, when, by)
    if action in ("ride", "withdraw", "reserve"):
        return _route(doc, req, action, now, when, by, qty, item, city)
    if action in ALLOWED:
        return _lifecycle(doc, req, action, now, when, by)
    raise Conflict("Unsupported operation.", "unsupported")


# ------------------------------------------------------------------ volunteers
def _availability(doc, req, action, now, when, by, item, city):
    driver = label(req["driver"]).casefold()
    vols = doc["volunteers"]
    if action == "unavailable":
        require(driver in vols, "This volunteer has no registered availability.", "not_found")
        del vols[driver]
        busy = driver in doc["trips"]
        doc["_event"] = {"kind": action, "key": driver}
        return f"{driver} · availability withdrawn" + (" · the active delivery is unchanged" if busy else "")
    capacity = whole(req.get("quantity"), 1, 100000, "Enter a carrying capacity of at least 1 blanket.", "capacity")
    start = req.get("from")
    start = when if start in (None, "") else _time(start)
    until = future(req["until"], now)
    require(start < until, "Availability must end after it starts.", "window")
    vols[driver] = {"capacity": capacity, "from": start, "until": until, "city": city, "item": item,
                    "by": by, "reported": when}
    doc["_event"] = {"kind": action, "key": driver, "qty": capacity}
    return f"{driver} · available until {until[:16].replace('T', ' ')} IST · capacity {capacity}"


def _time(text):
    t = datetime.fromisoformat(text)
    if t.tzinfo is None:
        t = t.replace(tzinfo=IST)
    return t.astimezone(IST).isoformat(timespec="seconds")


# ------------------------------------------------------------------ shared pickups
def _pickup_rev(p, req):
    rev = req.get("pickup_rev")
    if type(rev) is int:
        require(rev == p.get("rev", 0), "This pickup changed since you loaded it. Review the latest details.",
                "pickup_changed")


def _check_route(hubs, sites, hub, site, qty, pickup_by, deliver_by, exclude=0):
    """Stock, demand and windows for a pickup. `exclude` discounts the pickup's
    own posted quantity when it is re-validated."""
    require(hub in hubs, "Choose a collection centre with a current count.", "not_found")
    require(site in sites, "Choose a shelter with a confirmed request.", "not_found")
    H, S = hubs[hub], sites[site]
    require(not H["issue"], f"{H['name']}: {H['issue']}. Recount before posting or claiming pickups.",
            "reconciliation_required")
    require(not S["issue"], f"{S['name']}: {S['issue']}. Ask the shelter to reconfirm first.",
            "reconciliation_required")
    require(pickup_by < deliver_by, "The delivery deadline must follow the pickup deadline.", "window")
    require(pickup_by <= H["until"], f"Pickup must happen before {H['name']}'s count expires.", "window")
    require(deliver_by <= S["until"], f"Delivery must happen before {S['name']}'s receive-by time.", "window")
    stock = H["free"] - H["posted"] + exclude
    need = S["free"] - S["posted"] + exclude
    require(qty <= stock, f"Only {max(stock, 0)} blankets at {H['name']} are neither reserved nor already posted.",
            "insufficient_stock")
    require(qty <= need, f"Only {max(need, 0)} blankets of {S['name']}'s request are neither committed nor already posted.",
            "insufficient_demand")


def _pickup(doc, req, action, now, when, by, item, city):
    pickups = doc["pickups"]
    hubs, sites = numbers(doc, now)
    if action == "pickup":
        qty = whole(req.get("quantity"), 1, MAX_QTY, "Enter at least 1 blanket.")
        hub, site = req["hub"], req["site"]
        require(isinstance(hub, str) and isinstance(site, str), "Choose a collection centre and a shelter.", "not_found")
        pickup_by = future(req["pickup_by"], now)
        deliver_by = future(req["deliver_by"], now)
        _check_route(hubs, sites, hub, site, qty, pickup_by, deliver_by)
        pid = ident("PK", req, pickups)
        pickups[pid] = {
            "id": pid, "hub": hub, "site": site, "item": item, "city": city, "quantity": qty,
            "created": when, "created_by": by, "pickup_by": pickup_by, "deliver_by": deliver_by,
            "status": "open", "rev": 1, "assigned": None, "reserved_at": None, "expires": None,
            "delivery": None, "updated": when, "updated_by": by,
            "changes": [{"time": when, "by": by, "change": "posted", "status": "open"}],
        }
        doc["_event"] = {"kind": action, "pickup": pid, "qty": qty, "hub": hub, "site": site, "to_state": "OPEN"}
        return f"{pid} · {qty} from {hubs[hub]['name']} to {sites[site]['name']} posted for volunteers"
    pid = req["pickup"]
    require(isinstance(pid, str) and pid in pickups, "Pickup not found.", "not_found")
    p = pickups[pid]
    _pickup_rev(p, req)
    reason = reason_text(req.get("reason"), True)
    if action == "pickup_cancel":
        require(p["status"] in ("open", "reserved", "expired"),
                "Goods already collected. Redirect or return them instead." if p["status"] == "collected"
                else f"This pickup is already {p['status']}.", "invalid_transition")
        delivery = None
        if p["status"] == "reserved":
            driver = next((k for k, x in doc["trips"].items() if x.get("id") == p.get("delivery")), p["assigned"])
            t = doc["trips"][driver]
            allowed("cancel", t)
            move(t, "CANCELLED", when, by, "Pickup cancelled by coordinator before collection.", t["qty"], reason)
            close(doc, t, driver, "cancelled", when, by, "CANCELLED")
            del doc["trips"][driver]
            delivery = t["id"]
        p.update(status="cancelled", assigned=None, delivery=None, expires=None, rev=p["rev"] + 1,
                 updated=when, updated_by=by)
        p["changes"] = (p.get("changes", []) + [{"time": when, "by": by, "change": "cancelled",
                                                  "status": "cancelled", "reason": reason}])[-EVENT_LIMIT:]
        doc["_event"] = {"kind": action, "pickup": pid, "id": delivery, "qty": p["quantity"], "reason": reason,
                         "hub": p["hub"], "site": p["site"], "to_state": "CANCELLED"}
        return f"{pid} · cancelled" + (f" · reservation {delivery} released" if delivery else "") + f" · {reason}"
    # reopen: an expired or lapsed pickup gets new deadlines after a fresh check.
    require(p["status"] == "expired" or lapsed(p, now),
            "Only an expired pickup can be reopened." if p["status"] != "open" else "This pickup is still open.",
            "invalid_transition")
    pickup_by = future(req["pickup_by"], now)
    deliver_by = future(req["deliver_by"], now)
    _check_route(hubs, sites, p["hub"], p["site"], p["quantity"], pickup_by, deliver_by)
    p.update(status="open", pickup_by=pickup_by, deliver_by=deliver_by, rev=p["rev"] + 1, updated=when,
             updated_by=by)
    p["changes"] = (p.get("changes", []) + [{"time": when, "by": by, "change": "reopened", "status": "open",
                                              "reason": reason}])[-EVENT_LIMIT:]
    doc["_event"] = {"kind": action, "pickup": pid, "qty": p["quantity"], "reason": reason, "to_state": "OPEN"}
    return f"{pid} · reopened until {pickup_by[:16].replace('T', ' ')} IST"


def stamp_now(doc, pid, volunteer):
    """The record revisions the journey check rests on, as they stand in this board (compared with the stamp the check was made against)."""
    p = doc["pickups"][pid]
    return {"pickup_rev": p.get("rev", 0), "driver": (volunteer or {}).get("reported"), "hub": doc["hubs"].get(p["hub"], {}).get("reported"),
            "site": doc["sites"].get(p["site"], {}).get("reported")}


def _claim(doc, req, now, when, by, assigned_reason=None, slot=None, need=None, journey=None, seq=None):
    """Exclusive claim of a shared pickup (or, with `assigned_reason`, an officer's assignment of it). Checks, in order: pickup, status,
    volunteer availability, capacity, stock, demand, windows, revision. The
    caller commits with a conditional write; a concurrent winner makes this
    re-run against the new board and fail on the status check."""
    pickups, trips = doc["pickups"], doc["trips"]
    pid = req["pickup"]
    require(isinstance(pid, str) and pid in pickups, "Pickup not found. It may have been removed.", "not_found")
    p = pickups[pid]
    driver = label(req["driver"]).casefold()
    if p["status"] in ("reserved", "collected"):
        mine = p.get("assigned") == driver
        raise Conflict(
            "You already hold this pickup." if mine else
            "Another volunteer claimed this pickup first. Nothing was reserved for you. Choose another pickup.",
            "already_yours" if mine else "pickup_claimed")
    require(p["status"] == "open" and not lapsed(p, now),
            f"This pickup is {'past its pickup deadline' if p['status'] == 'open' else p['status']} and cannot be claimed.",
            "invalid_transition")
    v = doc["volunteers"].get(driver)
    officer = assigned_reason is not None
    your, you = (f"{driver}'s", f"{driver} has") if officer else ("your", "You already have")
    require(v is not None, f"{driver} has no registered availability." if officer else
            "Register your availability before claiming a pickup.", "volunteer_unavailable")
    slot = slot or driver
    require(slot not in trips and (slot == driver or driver in trips or seq == 1), f"{driver} already has an active delivery." if officer else
            "You already have an active delivery. Complete or cancel it first.", "volunteer_busy")
    require(v["until"] > when and v["from"] <= p["pickup_by"],
            f"{your[0].upper() + your[1:] if not officer else your} registered availability does not cover this pickup's deadline.", "volunteer_unavailable")
    require(v["capacity"] >= (need or p["quantity"]),
            f"This {'journey' if need else 'pickup'} needs capacity for {need or p['quantity']}; {your} registered capacity is {v['capacity']}.", "capacity")
    hubs, sites = numbers(doc, now)
    H, S = hubs.get(p["hub"]), sites.get(p["site"])
    require(H is not None and not H["issue"],
            f"{H['name'] if H else p['hub']}: {H['issue'] if H else 'no count'}. Claims are blocked until it is reconciled.",
            "reconciliation_required")
    require(H["free"] >= p["quantity"], f"Only {H['free']} blankets at {H['name']} are unreserved.", "insufficient_stock")
    require(S is not None and not S["issue"],
            f"{S['name'] if S else p['site']}: {S['issue'] if S else 'no request'}. Claims are blocked until it is reconciled.",
            "reconciliation_required")
    require(S["free"] >= p["quantity"], f"Only {S['free']} of {S['name']}'s request is uncommitted.",
            "insufficient_demand")
    require(p["pickup_by"] <= H["until"] and p["deliver_by"] <= S["until"],
            "The pickup no longer fits the current count or request windows.", "window")
    rev = req.get("pickup_rev")
    if type(rev) is int:
        require(rev == p.get("rev", 0), "This pickup changed since you loaded it. Review the latest details.",
                "pickup_changed")
    gate = req.get("gate_stamp")
    if gate is not None:  # the journey check ran against these record revisions; if any moved, it must be run again
        now_stamp = stamp_now(doc, pid, v)
        require(gate == now_stamp, "The pickup, the volunteer or the stock changed while the journey was being checked. Checking again.", "gate_stale")
    manual = req.get("manual_verification") if officer else None
    if manual is not None:
        require(isinstance(manual, dict) and manual.get("confirmed") is True and isinstance(manual.get("reason"), str) and len(manual["reason"].strip()) >= 10,
                "Manual verification needs a confirmation and a reason.", "manual_verification")
        manual = {"confirmed": True, "reason": place(manual["reason"], 160), "by": by, "at": when,
                  "unverified": [x for x in (manual.get("unverified") or []) if isinstance(x, str)][:8]}
    did = ident("DL", req, delivery_ids(doc))
    t = {
        "id": did, "pickup": pid, "hub": p["hub"], "site": p["site"], "item": p.get("item", "blankets"),
        "city": p.get("city", DEFAULT_CITY), "qty": p["quantity"], "reserved_qty": p["quantity"],
        "delivered": 0, "returned": 0, "quantity": v["capacity"], "depart": p["pickup_by"],
        "arrival": p["deliver_by"], "expires": p["pickup_by"], "state": "reserved", "status": "OPEN",
        "claimed": when, "operator": by, "rev": 0, "events": [], "receipts": [],
    }
    if journey:
        t.update(journey=journey, seq=seq, driver=driver)
    if officer:
        t["assigned_by"] = by
        if manual:
            t["manual_verification"] = manual
        move(t, "RESERVED", when, by, f"Assigned shared pickup {pid} by Duty Officer {by}.", p["quantity"], assigned_reason)
    else:
        move(t, "RESERVED", when, by, f"Claimed shared pickup {pid}.", p["quantity"])
    trips[slot] = t
    p.update(status="reserved", assigned=driver, reserved_at=when, expires=p["pickup_by"], delivery=did,
             rev=p.get("rev", 0) + 1, updated=when, updated_by=by)
    change = {"time": when, "by": by, "change": f"assigned to {driver} by a Duty Officer" if officer else f"claimed by {driver}",
              "status": "reserved"}
    if officer:
        change["reason"] = assigned_reason
    p["changes"] = (p.get("changes", []) + [change])[-EVENT_LIMIT:]
    doc["_event"] = {"kind": "assign" if officer else "claim", "key": driver, "id": did, "pickup": pid, "qty": p["quantity"],
                     "hub": p["hub"], "site": p["site"], "from_state": "OPEN", "to_state": "RESERVED"}
    if officer:
        doc["_event"]["reason"] = assigned_reason
        if manual:
            doc["_event"]["manual_verification"] = True
        return f"{driver} · assigned {pid} by {by} · {p['quantity']} reserved at {H['name']} for {S['name']} · {assigned_reason}"
    return f"{driver} · claimed {pid} · {p['quantity']} reserved at {H['name']} for {S['name']}"


def _journey_assign(doc, req, now, when, by, assigned_reason=None):
    """Reserve several pickups from ONE collection point for one volunteer in one trip, in the order they will be delivered.
    All or nothing: every stop passes the same checks as a single claim (stock, demand, windows, availability), the combined load must fit the
    volunteer's capacity, and any failure rejects the whole command. The volunteer must have no other delivery."""
    driver = label(req["driver"]).casefold()
    pids = req.get("pickups")
    require(isinstance(pids, list) and 2 <= len(pids) <= MAX_STOPS and all(isinstance(x, str) for x in pids) and len(set(pids)) == len(pids),
            f"A journey carries 2 to {MAX_STOPS} different pickups.", "journey")
    pickups = doc["pickups"]
    require(all(x in pickups for x in pids), "Pickup not found. It may have been removed.", "not_found")
    require(len({pickups[x]["hub"] for x in pids}) == 1, "Every pickup in one journey must be collected at the same collection point.", "journey_hubs")
    total = sum(pickups[x]["quantity"] for x in pids)
    revs, stamps = req.get("pickup_revs"), req.get("gate_stamps")
    jid = ident("JR", req, journey_ids(doc))
    stops = []
    for n, pid in enumerate(pids, 1):
        step = {**req, "pickup": pid, "driver": driver, "id": f"{req.get('id', '')}-{n}"}
        for k in ("pickup_rev", "gate_stamp", "manual_verification"):
            step.pop(k, None)
        if isinstance(revs, dict) and type(revs.get(pid)) is int:
            step["pickup_rev"] = revs[pid]
        if isinstance(stamps, dict) and isinstance(stamps.get(pid), dict):
            step["gate_stamp"] = stamps[pid]
        if assigned_reason is not None and isinstance(req.get("manual_verification"), dict):
            step["manual_verification"] = req["manual_verification"]
        _claim(doc, step, now, when, by, assigned_reason, slot=slot_key(driver, n), need=total, journey=jid, seq=n)
        t = doc["trips"][slot_key(driver, n)]
        stops.append({"pickup": pid, "delivery": t["id"], "site": t["site"], "qty": t["qty"], "seq": n})
    hub = pickups[pids[0]]["hub"]
    doc["journeys"][jid] = {"id": jid, "driver": driver, "hub": hub, "created": when, "by": by, "load": total, "stops": stops,
                            **({"reason": assigned_reason} if assigned_reason else {})}
    doc["_event"] = {"kind": "journey_assign" if assigned_reason is not None else "journey_claim", "key": driver, "id": jid, "qty": total, "hub": hub,
                     "site": stops[0]["site"], "stops": len(stops), "from_state": "OPEN", "to_state": "RESERVED"}
    if assigned_reason is not None:
        doc["_event"]["reason"] = assigned_reason
    names = ", ".join(x["pickup"] for x in stops)
    who = f"assigned by {by} · {assigned_reason}" if assigned_reason is not None else "claimed"
    return f"{driver} · journey {jid} {who} · {len(stops)} stops ({names}) · {total} reserved at {doc['hubs'][hub]['name'] if hub in doc['hubs'] else hub}"


def _journey_pick(doc, req, now, when, by):
    """Confirm the collection of every load of a journey in one write. Each stop keeps its own record, so receipts stay per shelter."""
    jid, driver = req.get("journey"), label(req["driver"]).casefold() if req.get("driver") not in (None, "") else None
    j = doc.get("journeys", {}).get(jid) if isinstance(jid, str) else None
    require(j is not None, "No such journey.", "not_found")
    keys = sorted((k for k, t in doc["trips"].items() if t.get("journey") == jid and t["state"] == "reserved"),
                  key=lambda k: doc["trips"][k].get("seq", 1))
    require(keys, "Nothing in this journey is waiting for collection.", "invalid_transition")
    if driver is not None:
        require(j["driver"] == driver, "This journey belongs to a different volunteer.", "not_found")
    notes = []
    for k in keys:
        step = {**req, "action": "pick", "delivery": doc["trips"][k]["id"], "driver": j["driver"]}
        for f in ("quantity", "delivery_rev", "journey"):
            step.pop(f, None)
        notes.append(_lifecycle(doc, step, "pick", now, when, by))
    doc["_event"] = {"kind": "journey_pick", "key": j["driver"], "id": jid, "qty": sum(doc["trips"][k]["qty"] for k in keys if k in doc["trips"]), "hub": j["hub"],
                     "from_state": "RESERVED", "to_state": "IN_TRANSIT"}
    return f"{j['driver']} · journey {jid} collected · {len(keys)} loads"


def _reallocate(doc, req, now, when, by):
    """A Duty Officer moves a reserved, not yet collected delivery to another volunteer: release it and reserve it again in ONE write.
    The new volunteer passes every check an assignment does, so nothing is reserved twice and nothing can fall between the two steps.
    Collected goods are never touched (custody does not move by a reallocation), and one stop of a multi-stop trip cannot be moved alone."""
    key, t = find_trip(doc, {"delivery": req.get("delivery")})  # by delivery id: req["driver"] names the NEW volunteer
    old = driver_of(key, t)
    require(t["state"] == "reserved", "Collected goods cannot be reallocated. Deliver, redirect or return them.", "invalid_transition")
    require(not t.get("journey"), "This load belongs to a multi-stop trip. Release the whole trip and plan it again.", "invalid_transition")
    pid = t.get("pickup")
    require(pid in doc["pickups"], "Only a shared pickup can be reallocated.", "invalid_transition")
    new = label(req["driver"]).casefold() if req.get("driver") else ""
    require(new and new != old, "Choose a different volunteer.", "volunteer_unavailable")
    reason = reason_text(req.get("reason"), True)
    gate = req.get("gate_stamp")
    if gate is not None:  # the journey check ran against these revisions, taken before the release
        require(gate == stamp_now(doc, pid, doc["volunteers"].get(new)), "The pickup, the volunteer or the stock changed while the check was made. Checking again.", "gate_stale")
    release = {"action": "cancel", "delivery": t["id"], "driver": old, "reason": f"Reallocated to {new}: {reason}"[:160]}
    _lifecycle(doc, {**req, **release}, "cancel", now, when, by)
    claim = {k: v for k, v in req.items() if k not in ("delivery", "delivery_rev", "gate_stamp")}
    claim.update(pickup=pid, driver=new, id=f"{req.get('id', '')}-r", pickup_rev=doc["pickups"][pid].get("rev", 0))
    if gate is not None:
        claim["gate_stamp"] = stamp_now(doc, pid, doc["volunteers"].get(new))
    _claim(doc, claim, now, when, by, reason)
    doc["_event"] = {**doc.get("_event", {}), "kind": "reallocate", "from_key": old, "key": new, "reason": reason}
    return f"{old} → {new} · reallocated before collection · {reason}"


def _journey_cancel(doc, req, now, when, by):
    """Release every stop of a journey in one write, while nothing has been collected. Each stop reopens its pickup exactly as a single
    cancellation does; goods already collected are never cancelled (they are delivered, redirected or returned)."""
    jid = req.get("journey")
    j = doc.get("journeys", {}).get(jid) if isinstance(jid, str) else None
    require(j is not None, "No such journey.", "not_found")
    ids = [t["id"] for t in sorted((t for t in doc["trips"].values() if t.get("journey") == jid), key=lambda t: t.get("seq", 1))]
    require(ids, "Nothing in this journey can be released.", "invalid_transition")
    require(all(t["state"] == "reserved" for t in doc["trips"].values() if t.get("journey") == jid),
            "Collected goods cannot be cancelled. Deliver, redirect or return them instead.", "invalid_transition")
    released = sum(t["qty"] for t in doc["trips"].values() if t.get("journey") == jid)
    for did in ids:
        step = {**req, "action": "cancel", "delivery": did, "driver": j["driver"]}
        for f in ("journey", "delivery_rev"):
            step.pop(f, None)
        _lifecycle(doc, step, "cancel", now, when, by)
    doc["_event"] = {"kind": "journey_cancel", "key": j["driver"], "id": jid, "qty": released, "hub": j["hub"], "from_state": "RESERVED", "to_state": "CANCELLED",
                     "reason": reason_text(req.get("reason"), False) or "Released before pickup."}
    return f"{j['driver']} · journey {jid} released before pickup · {len(ids)} loads · {released} blankets back at {j['hub']}"


# ------------------------------------------------------------------ route offers (Phase 2)
def _route(doc, req, action, now, when, by, qty, item, city):
    driver = label(req["driver"]).casefold()
    rides, trips = doc["rides"], doc["trips"]
    hubs, sites = numbers(doc, now)
    if action == "ride":
        require(driver not in trips, "This volunteer already has a committed trip.", "volunteer_busy")
        require(
            qty > 0 and req["hub"] in hubs and req["site"] in sites,
            "Confirm both locations and the carrying capacity.",
        )
        depart = future(req["depart"], now)
        arrival = future(req["arrival"], now)
        require(depart < arrival, "Arrival must follow departure.", "window")
        ride = {
            "id": rides.get(driver, {}).get("id") or ident("RT", req),
            "hub": req["hub"],
            "site": req["site"],
            "depart": depart,
            "arrival": arrival,
            "quantity": qty,
            "item": item,
            "city": city,
            "by": by,
            "reported": when,
        }
        require(
            not lane_issue(ride, hubs, sites, now),
            "The trip must fit within both current reporting windows.", "window",
        )
        rides[driver] = ride
        doc["_event"] = {"kind": action, "key": driver, "id": ride["id"], "item": item, "qty": qty,
                         "hub": ride["hub"], "site": ride["site"]}
        return f"{driver} · confirmed route from {ride['hub']} to {ride['site']} · capacity {qty}"
    if action == "withdraw":
        require(driver in rides, "Only an open offer can be withdrawn.", "not_found")
        r = rides[driver]
        close(doc, r, driver, "withdrawn", when, by, "WITHDRAWN")
        del rides[driver]
        doc["_event"] = {"kind": action, "key": driver, "id": r.get("id"), "hub": r["hub"], "site": r["site"]}
        return f"{driver} · route withdrawn"
    # reserve
    require(driver not in trips, "This volunteer already has an active delivery.", "volunteer_busy")
    require(driver in rides, "Route already claimed or unavailable.", "pickup_claimed")
    plan = view(doc, now)["rides"][driver]
    require(
        type(qty) is int and qty > 0 and qty == plan["load"] and not plan["issue"],
        "Route or stock has changed. Refresh the plan.", "insufficient_stock",
    )
    route = rides.pop(driver)
    t = {
        **route,
        "id": ident("DL", req, delivery_ids(doc)),
        "route": route.get("id"),
        "item": route.get("item", "blankets"),
        "qty": qty,
        "reserved_qty": qty,
        "delivered": 0,
        "returned": 0,
        "expires": route["arrival"],
        "state": "reserved",
        "status": "OPEN",
        "claimed": when,
        "operator": by,
        "rev": 0,
        "events": [],
        "receipts": [],
    }
    move(t, "RESERVED", when, by, f"Reserved on route {route.get('id')}.", qty)
    trips[driver] = t
    doc["_event"] = {"kind": action, "key": driver, "id": t["id"], "qty": qty, "hub": plan["hub"],
                     "site": plan["site"], "from_state": "OPEN", "to_state": "RESERVED"}
    return f"{driver} · reserved {qty} from {plan['hub']} for {plan['site']}"


# ------------------------------------------------------------------ delivery lifecycle
def _lifecycle(doc, req, action, now, when, by):
    key, t = find_trip(doc, req)
    driver = driver_of(key, t)  # the volunteer; `key` is only where the record sits on the board
    allowed(action, t)
    rev = req.get("delivery_rev")
    if type(rev) is int:
        require(rev == t.get("rev", 0),
                "This delivery changed since you opened the form (another step may already be recorded). "
                "Review the latest state.", "delivery_changed")
    hubs, sites = numbers(doc, now)
    h, s = t["hub"], t["site"]
    before = status_of(t)
    left = remaining(t)
    event = {"kind": action, "key": driver, "id": t.get("id"), "pickup": t.get("pickup"), "hub": h, "site": s,
             "from_state": before}
    doc["_event"] = event

    def done(note, qty, to=None, reason=""):
        event.update(qty=qty, to_state=to or status_of(t), reason=reason)
        return note

    if action == "cancel":
        reason = reason_text(req.get("reason"), False) or "Released before pickup."
        move(t, "CANCELLED", when, by, reason, t["qty"], reason)
        close(doc, t, driver, "cancelled", when, by, "CANCELLED")
        del doc["trips"][key]
        reopened = release_pickup(doc, t, now, when, by, "reservation released")
        tail = f" · pickup {t['pickup']} is {reopened}" if reopened else ""
        return done(f"{driver} · cancelled before pickup · {t['qty']} released at {h}{tail}", t["qty"], "CANCELLED", reason)

    if action == "adjust":
        reason = reason_text(req.get("reason"), True)
        n = whole(req.get("quantity"), 1, t["qty"] - 1,
                  f"Enter a smaller reservation between 1 and {t['qty'] - 1}. To release all of it, cancel instead.")
        old = t["qty"]
        t["qty"] = n
        nxt = "RECONCILIATION_REQUIRED" if t.get("exception") else "RESERVED"
        move(t, nxt, when, by, f"Reservation reduced from {old} to {n}.", n - old, reason)
        p = doc["pickups"].get(t.get("pickup") or "")
        if p:
            p.update(quantity=n, rev=p["rev"] + 1, updated=when, updated_by=by)
            p["changes"] = (p.get("changes", []) + [{"time": when, "by": by, "change": f"reduced {old} → {n}",
                                                      "status": p["status"], "reason": reason}])[-EVENT_LIMIT:]
        return done(f"{driver} · reservation reduced {old} → {n} · {old - n} released at {h} · {reason}", n - old,
                    reason=reason)

    if action == "review":
        expires = t.get("expires") or t["arrival"]
        require(datetime.fromisoformat(expires) <= now,
                "This reservation has not expired. Confirm the pickup or cancel it instead.", "invalid_transition")
        outcome = req.get("outcome")
        require(outcome in ("not_collected", "collected"),
                "Choose whether the goods are still at the collection centre or were collected.", "outcome")
        reason = reason_text(req.get("reason"), False)
        if outcome == "not_collected":
            note = reason or "Reservation expired; the team confirmed the goods are still at the collection centre."
            move(t, "CANCELLED", when, by, note, t["qty"], "expired")
            close(doc, t, driver, "cancelled", when, by, "CANCELLED")
            del doc["trips"][key]
            reopened = release_pickup(doc, t, now, when, by, "expired, not collected")
            tail = f" · pickup {t['pickup']} is {reopened}" if reopened else ""
            return done(f"{driver} · expired reservation released after custody check · {t['qty']} at {h}{tail}",
                        t["qty"], "CANCELLED", "expired")
        # The goods did leave: record the late pickup confirmation. If the centre
        # was recounted after the claim, that count may already exclude this
        # load, so it is not subtracted again; a fresh count settles it instead.
        hub = doc["hubs"][h]
        recounted = hub.get("reported", "") > (t.get("claimed") or "")
        if recounted:
            hub["recount"] = True
        else:
            require(hub["quantity"] >= t["qty"], f"The recorded count at {h} is {hub['quantity']}, below this load. "
                    "Recount first.", "reconciliation_required")
            hub["quantity"] -= t["qty"]
        t["state"] = "moving"
        t.update(picked=when, picked_by=by, picked_late=True)
        move(t, "RECONCILIATION_REQUIRED" if t.get("exception") else "IN_TRANSIT", when, by,
             reason or "Late pickup confirmation after the reservation expired.", t["qty"], "expired")
        touch_pickup(doc, t, "collected", when, by, "collected (late confirmation)")
        tail = " · centre recounted since the claim: recount required, not deducted twice" if recounted else ""
        return done(f"{driver} · late pickup confirmed · {t['qty']} left {h}{tail}", t["qty"], reason="expired")

    if action == "pick":
        # Reconciliation (count or request below commitments) is already blocked
        # by ALLOWED. An expired count or a pending recount does not move
        # blankets that are physically reserved, so it does not block a pickup.
        require(now < datetime.fromisoformat(t.get("expires") or t["arrival"]),
                "The pickup deadline passed. Review the expired reservation instead.", "expired")
        n = req.get("quantity")
        n = t["qty"] if n is None else whole(n, 1, t["qty"], f"Enter the blankets actually collected (1 to {t['qty']}).")
        require(doc["hubs"][h]["quantity"] >= n, f"The recorded count at {hubs[h]['name']} is below this load. "
                "Recount and reconcile before pickup.", "reconciliation_required")
        released = t["qty"] - n
        doc["hubs"][h]["quantity"] -= n
        t["qty"] = n
        t["state"] = "moving"
        t.update(picked=when, picked_by=by)
        move(t, "IN_TRANSIT", when, by, f"Collected {n}" + (f"; {released} not collected stay at the centre." if released else "."), n)
        touch_pickup(doc, t, "collected", when, by, "collected")
        return done(f"{driver} · collected {n} at {h} for {s}" + (f" · {released} left unreserved" if released else ""), n)

    if action == "receive":
        n = req.get("quantity")
        n = left if n is None else whole(n, 1, left, f"Enter the blankets the shelter received (1 to {left} still in transit).")
        require(s in doc["sites"], "The destination request no longer exists. Record the shelter's request first.",
                "not_found")
        outstanding = doc["sites"][s]["quantity"]
        require(n <= outstanding,
                f"The shelter's outstanding request is {outstanding}. Record what it accepted, then redirect or "
                "return the rest.", "insufficient_demand")
        doc["sites"][s]["quantity"] -= n
        t["delivered"] = t.get("delivered", 0) + n
        t["receipts"] = (t.get("receipts", []) + [{"time": when, "by": by, "site": s, "qty": n}])[-EVENT_LIMIT:]
        if remaining(t) == 0:
            move(t, "DELIVERED" if not t.get("returned") else "RETURNED", when, by, f"Shelter received {n}.", n)
            touch_pickup(doc, t, "closed", when, by, "delivered")
            close(doc, t, driver, "delivered", when, by, status_of(t))
            del doc["trips"][key]
            return done(f"{driver} · receipt of {n} confirmed at {s} · delivery complete", n, "DELIVERED")
        nxt = "RECONCILIATION_REQUIRED" if t.get("exception") else "PARTIALLY_DELIVERED"
        move(t, nxt, when, by, f"Shelter received {n}; {remaining(t)} still in transit.", n)
        return done(f"{driver} · partial receipt of {n} at {s} · {remaining(t)} still in transit", n)

    if action == "redirect":
        reason = reason_text(req.get("reason"), True)
        to = req["site"]
        require(isinstance(to, str) and to in sites and to != s, "Choose a different shelter with a current request.",
                "not_found")
        S2 = sites[to]
        require(not S2["issue"], f"{S2['name']}: {S2['issue']}. Choose a shelter with a current request.",
                "reconciliation_required")
        room = S2["free"] - S2["posted"]
        require(room >= left, f"{S2['name']} has {max(room, 0)} uncommitted blankets requested; {left} are in transit.",
                "insufficient_demand")
        arrival = future(req["arrival"], now)
        require(arrival <= S2["until"], f"Arrival must be before {S2['name']}'s receive-by time.", "window")
        v = doc["volunteers"].get(driver)
        if v:
            require(arrival <= v["until"], "The volunteer's registered availability ends before this arrival.",
                    "volunteer_unavailable")
        t["redirects"] = t.get("redirects", []) + [{"time": when, "by": by, "from": s, "to": to, "qty": left,
                                                    "reason": reason}]
        t.update(site=to, arrival=arrival)
        # A moving load can only carry a demand exception for its old shelter;
        # the coordinator-approved redirect resolves it.
        t.pop("exception", None)
        move(t, natural(t), when, by, f"Redirected {left} from {s} to {to} (coordinator approved). Not delivered until the "
                               "new shelter confirms receipt.", left, reason)
        event["site"] = to
        event["from_site"] = s
        return done(f"{driver} · {left} redirected from {s} to {to} · {reason}", left, reason=reason)

    if action == "return_start":
        reason = reason_text(req.get("reason"), True)
        t["state"] = "returning"
        t.pop("exception", None)
        move(t, "RETURN_PENDING", when, by, f"Return of {left} to {h} approved; still with the volunteer.", left, reason)
        return done(f"{driver} · return of {left} to {h} approved · awaiting physical return · {reason}", left,
                    reason=reason)

    if action == "return":
        reason = reason_text(req.get("reason"), False)
        n = req.get("quantity")
        n = left if n is None else whole(n, 1, left, f"Enter the blankets physically returned (1 to {left}).")
        t["returned"] = t.get("returned", 0) + n
        hub = doc["hubs"].get(h)
        if hub is not None:
            hub["recount"] = True
            hub["returned_pending"] = hub.get("returned_pending", 0) + n
        if remaining(t) == 0:
            move(t, "RETURNED", when, by, f"{n} physically back at {h}.", n, reason)
            touch_pickup(doc, t, "closed", when, by, "returned")
            close(doc, t, driver, "returned", when, by, "RETURNED")
            del doc["trips"][key]
            return done(f"{driver} · {n} physically returned to {h} · fresh count required", n, "RETURNED", reason)
        t["state"] = "returning"
        t.pop("exception", None)
        move(t, "RETURN_PENDING", when, by, f"{n} back at {h}; {remaining(t)} still with the volunteer.", n, reason)
        return done(f"{driver} · {n} returned to {h} · {remaining(t)} still to return · fresh count required", n,
                    reason=reason)
    raise Conflict("Unsupported operation.", "unsupported")
