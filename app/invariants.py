"""Inventory and lifecycle invariants, checked on every candidate board before
it is written. A violation rejects the write; nothing is repaired silently.

These are the rules from docs/inventory-invariants.md:
- every quantity is a whole number (int, never bool or float) and never negative;
- per delivery: picked = delivered + remaining in transit + returned, remaining >= 0;
- custody and lifecycle status agree (a reservation has delivered = returned = 0);
- at most one active delivery per volunteer (trips are keyed by volunteer code), or one active journey: several deliveries
  from one collection point whose later stops sit under "<code>~<n>" and name the same journey; every delivery ID is unique
  across active and closed deliveries;
- a shared pickup and its delivery point at each other, exactly once.
"""

from plan import CUSTODY_STATUS, FINAL, PICKUP_STATUSES, STATUSES, driver_of, remaining, status_of


def _count(value):
    return type(value) is int and value >= 0


def check(doc):
    problems = []
    add = problems.append
    for table in ("hubs", "sites"):
        for key, row in doc.get(table, {}).items():
            if not _count(row.get("quantity")):
                add(f"{table}/{key}: quantity must be a non-negative whole number")
            if not _count(row.get("returned_pending", 0)):
                add(f"{table}/{key}: returned quantity must be a non-negative whole number")

    seen = {}
    pickups = doc.get("pickups", {})
    linked = {}
    journeys = doc.get("journeys", {})
    by_driver = {}
    for key, t in doc.get("trips", {}).items():
        by_driver.setdefault(driver_of(key, t), []).append((key, t))
    for who, rows in by_driver.items():
        if len(rows) > 1:
            ids = {t.get("journey") for _, t in rows}
            if len(ids) != 1 or None in ids or next(iter(ids)) not in journeys:
                add(f"volunteer {who}: more than one active delivery that is not one journey")
            elif who not in doc.get("trips", {}):
                add(f"volunteer {who}: journey stops exist but the first stop is missing")
            elif len({t.get("hub") for _, t in rows}) != 1:
                add(f"volunteer {who}: a journey collects at one collection point")
    for key, t in doc.get("trips", {}).items():
        if "~" in key and driver_of(key, t) == key:
            add(f"delivery {t.get('id')}: a later stop must name its volunteer")
    for driver, t in doc.get("trips", {}).items():
        did = t.get("id")
        if did in seen:
            add(f"delivery {did} appears twice")
        seen[did] = driver
        driver = driver_of(driver, t)
        qty, got, back = t.get("qty"), t.get("delivered", 0), t.get("returned", 0)
        if not (type(qty) is int and qty > 0 and _count(got) and _count(back)):
            add(f"delivery {did}: quantities must be whole numbers, with at least 1 blanket")
            continue
        if remaining(t) < 0:
            add(f"delivery {did}: delivered {got} + returned {back} exceeds the {qty} picked up")
        state, status = t.get("state"), status_of(t)
        if state not in CUSTODY_STATUS:
            add(f"delivery {did}: unknown custody {state!r}")
        elif status not in CUSTODY_STATUS[state]:
            add(f"delivery {did}: status {status} does not match custody {state}")
        if status not in STATUSES or status in FINAL:
            add(f"delivery {did}: active delivery cannot be {status}")
        if state == "reserved" and (got or back):
            add(f"delivery {did}: nothing can be delivered or returned before pickup")
        if state == "moving" and remaining(t) == 0:
            add(f"delivery {did}: nothing remains in transit, so it must be closed")
        if t.get("pickup"):
            p = pickups.get(t["pickup"])
            if not p or p.get("delivery") != did or p.get("assigned") != driver:
                add(f"delivery {did}: linked pickup {t['pickup']} does not point back to it")
            if t["pickup"] in linked:
                add(f"pickup {t['pickup']} is linked to two deliveries")
            linked[t["pickup"]] = did

    for entry in doc.get("history", []):
        did = entry.get("id")
        if did and did in seen and entry.get("status") not in ("WITHDRAWN",):
            add(f"delivery {did} is both active and closed")
        q, got, back = entry.get("qty"), entry.get("delivered", 0), entry.get("returned", 0)
        if type(q) is int and _count(got) and _count(back) and got + back > q:
            add(f"closed delivery {did}: delivered + returned exceeds the quantity picked up")

    for pid, p in pickups.items():
        if p.get("status") not in PICKUP_STATUSES:
            add(f"pickup {pid}: unknown status {p.get('status')!r}")
        if not (type(p.get("quantity")) is int and p["quantity"] > 0):
            add(f"pickup {pid}: quantity must be a whole number of at least 1")
        if p.get("status") in ("reserved", "collected"):
            hit = next(((k, x) for k, x in doc.get("trips", {}).items() if x.get("id") == p.get("delivery")), None)
            if not hit or hit[1].get("pickup") != pid or driver_of(*hit) != p.get("assigned"):
                add(f"pickup {pid}: marked {p['status']} but its delivery is missing")
        elif p.get("delivery") or p.get("assigned"):
            add(f"pickup {pid}: {p.get('status')} pickups cannot hold an assignment")

    for code, v in doc.get("volunteers", {}).items():
        if not (type(v.get("capacity")) is int and v["capacity"] > 0):
            add(f"volunteer {code}: capacity must be a whole number of at least 1")
    return problems
