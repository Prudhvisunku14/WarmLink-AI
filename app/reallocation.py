"""Phase 5B.1: dynamic reallocation. DERIVED RECOMMENDATIONS ONLY: nothing here writes to the board.

Operations change after a plan is made: a volunteer withdraws or changes their shift, a new one registers, stock is recounted, a shelter's
requirement changes, an urgent requirement appears, a deadline moves, a pickup is claimed or lapses, a route closes, a delivery is
received in part, a supplier becomes unavailable. The recommended plan is recalculated for the new records and compared with the plan an
officer last reviewed (the *reference*). What comes out is a proposal to review:

  - the events that changed (found by comparing the records behind the reference with the records now),
  - for each pickup whose recommendation changed: the previous volunteer, the updated one, the extra distance and time, the shelter
    affected, and the alternatives,
  - blankets lost and recovered, and an explanation,
  - separately, confirmed reservations that no longer look deliverable (a volunteer's shift ended, the supplier is unavailable, the
    requirement fell below the reserved quantity, a route is closed), each with the volunteers who could take it over.

Confirmed assignments and custody are NEVER changed here. A reserved delivery stays locked to its volunteer until an officer approves a
reallocation, which is the ordinary `reallocate` command: it re-checks everything, writes an audit record and refuses anything already
collected. Approving a plan change only moves the reference; rejecting it hides that proposal until the records change again.
"""

import routing

DEBOUNCE_S = 2.0       # a burst of changes is answered once, for the last of them
KEEP_DECISIONS = 50    # decisions kept for the audit view (the authoritative record is the audit log)
MAX_ALTERNATIVES = 3
MAX_ALERTS = 12

EVENT_LABEL = {
    "volunteer_withdrew": "A volunteer withdrew or their shift ended", "availability_changed": "A volunteer changed their availability or capacity",
    "new_volunteer": "A volunteer became available", "stock_change": "A collection point's available stock changed",
    "requirement_change": "A shelter's uncommitted requirement changed", "new_pickup": "A pickup was posted",
    "new_urgent_requirement": "An urgent requirement appeared", "pickup_closed": "A pickup was claimed, cancelled or lapsed",
    "deadline_change": "A deadline changed", "route_unavailable": "A route was marked unavailable", "route_restored": "A route was restored",
    "supplier_unavailable": "A supplier became unavailable", "supplier_restored": "A supplier became available again",
    "partial_fulfilment": "A delivery was received in part",
    "traffic_changed": "The simulated traffic scenario changed",
}


# ------------------------------------------------------------------ the reference
def summarise(snap, A, doc, traffic=""):
    """A compact record of the plan and of the records it rests on, small enough to keep and to compare."""
    G, M, res = A["problem"], A["matrix"], A["plan"]
    assign = {}
    for pid, code in res["assign"].items():
        e = M[pid][code]
        p = snap["pickups"][pid]
        assign[pid] = {"volunteer": code, "km": e["km_total"], "minutes": e["minutes_total"], "margin_min": e["margin_min"], "qty": p["qty"],
                       "site": p["site"], "hub": p["hub"]}
    return {
        "revision": snap["revision"], "at": snap["now"], "assign": assign, "traffic": traffic,
        "blankets": res["value"] or 0, "covered": len(assign), "exact": bool(res["exact"]),
        "pickups": {pid: {"qty": p["qty"], "hub": p["hub"], "site": p["site"], "by": p["by"], "deliver": p["deliver"],
                          "urgent": bool(G["pickups"][pid]["urgent"])} for pid, p in snap["pickups"].items()},
        "volunteers": {c: {"capacity": v["capacity"], "from": v["from"], "until": v["until"], "busy": bool(v["busy"])} for c, v in snap["volunteers"].items()},
        "hub_free": {k: h["free"] for k, h in snap["hubs"].items()},
        "site_free": {k: s["free"] for k, s in snap["sites"].items()},
        "hub_unavailable": sorted(k for k, h in snap["hubs"].items() if h.get("issue")),
        "blocked": sorted(map(list, snap.get("blocked") or [])),
        "partials": sorted(t["id"] for t in (doc.get("trips") or {}).values() if t.get("delivered", 0) and t["qty"] - t.get("delivered", 0) - t.get("returned", 0) > 0),
    }


# ------------------------------------------------------------------ what changed
def _name(snap, kind, key):
    return ((snap["hubs"] if kind == "hub" else snap["sites"]).get(key) or {}).get("name", key)


def events_between(base, cur, snap):
    """The changes in the records between the reference and now, in plain terms. Derived by comparison, so it is complete by construction:
    nothing that affects the plan can change without appearing here."""
    out = []

    def add(kind, text, **extra):
        out.append({"kind": kind, "label": EVENT_LABEL[kind], "text": text, **extra})

    bv, cv = base["volunteers"], cur["volunteers"]
    for c in sorted(set(bv) - set(cv)):
        add("volunteer_withdrew", f"{c.upper()} is no longer available.", volunteer=c)
    for c in sorted(set(cv) - set(bv)):
        add("new_volunteer", f"{c.upper()} is available with capacity {cv[c]['capacity']}.", volunteer=c)
    for c in sorted(set(bv) & set(cv)):
        a, b = bv[c], cv[c]
        if (a["capacity"], a["from"], a["until"], a["busy"]) != (b["capacity"], b["from"], b["until"], b["busy"]):
            what = []
            if a["capacity"] != b["capacity"]:
                what.append(f"capacity {a['capacity']} → {b['capacity']}")
            if a["until"] != b["until"]:
                what.append("shift end changed")
            if a["from"] != b["from"]:
                what.append("shift start changed")
            if a["busy"] != b["busy"]:
                what.append("now on a delivery" if b["busy"] else "free again")
            add("availability_changed", f"{c.upper()}: {', '.join(what)}.", volunteer=c)
    for k in sorted(set(base["hub_free"]) | set(cur["hub_free"])):
        a, b = base["hub_free"].get(k), cur["hub_free"].get(k)
        if a != b:
            add("stock_change", f"{_name(snap, 'hub', k)}: {a if a is not None else 'new'} → {b if b is not None else 'gone'} blankets unreserved.", hub=k, before=a, after=b)
    for k in sorted(set(base["site_free"]) | set(cur["site_free"])):
        a, b = base["site_free"].get(k), cur["site_free"].get(k)
        if a != b:
            add("requirement_change", f"{_name(snap, 'site', k)}: {a if a is not None else 'new'} → {b if b is not None else 'gone'} blankets uncommitted.", site=k, before=a, after=b)
    for pid in sorted(set(cur["pickups"]) - set(base["pickups"])):
        p = cur["pickups"][pid]
        add("new_urgent_requirement" if p["urgent"] else "new_pickup", f"{pid}: {p['qty']} blankets for {_name(snap, 'site', p['site'])}.", pickup=pid)
    for pid in sorted(set(base["pickups"]) - set(cur["pickups"])):
        add("pickup_closed", f"{pid} is no longer open.", pickup=pid)
    for pid in sorted(set(base["pickups"]) & set(cur["pickups"])):
        a, b = base["pickups"][pid], cur["pickups"][pid]
        if (a["by"], a["deliver"]) != (b["by"], b["deliver"]):
            add("deadline_change", f"{pid}: collection or delivery deadline changed.", pickup=pid)
    bb, cb = {tuple(x) for x in base["blocked"]}, {tuple(x) for x in cur["blocked"]}
    for x in sorted(cb - bb):
        add("route_unavailable", f"The route for {x[0]} is unavailable.", pickup=x[0])
    for x in sorted(bb - cb):
        add("route_restored", f"The route for {x[0]} is available again.", pickup=x[0])
    for k in sorted(set(cur["hub_unavailable"]) - set(base["hub_unavailable"])):
        add("supplier_unavailable", f"{_name(snap, 'hub', k)} cannot be collected from.", hub=k)
    for k in sorted(set(base["hub_unavailable"]) - set(cur["hub_unavailable"])):
        add("supplier_restored", f"{_name(snap, 'hub', k)} can be collected from again.", hub=k)
    for d in sorted(set(cur["partials"]) - set(base["partials"])):
        add("partial_fulfilment", f"Delivery {d} was received in part.", delivery=d)
    if (base.get("traffic") or "") != (cur.get("traffic") or ""):
        add("traffic_changed", f"Traffic: {base.get('traffic') or 'none applied'} → {cur.get('traffic') or 'none applied'} (simulated, not live).")
    return out


# ------------------------------------------------------------------ the revised plan
def _why_not(M, pid, code):
    e = (M.get(pid) or {}).get(code)
    if not e:
        return None
    if e["status"] == routing.REJECTED:
        return "; ".join(r["label"] for r in e["reasons"][:2]) or "no longer eligible"
    return None


def _alternatives(M, pid, skip):
    rows = [(e["minutes_total"] if e["minutes_total"] is not None else 10 ** 6, c, e) for c, e in (M.get(pid) or {}).items() if e["status"] == routing.FEASIBLE and c != skip]
    rows.sort(key=lambda r: (r[0], r[1]))
    return [{"volunteer": c, "km": e["km_total"], "minutes": e["minutes_total"], "margin_min": e["margin_min"]} for _, c, e in rows[:MAX_ALTERNATIVES]]


def propose(base, cur, snap, A, doc):
    """The revised plan against the reference: events, per-pickup changes, blankets lost and recovered, components touched."""
    import geo_optimise as go
    G, M = A["problem"], A["matrix"]
    events = events_between(base, cur, snap)
    changes = []
    in_trips = {t.get("pickup"): (driver, t) for driver, t in (doc.get("trips") or {}).items() if t.get("pickup")}
    for pid in sorted(set(base["assign"]) | set(cur["assign"])):
        b, c = base["assign"].get(pid), cur["assign"].get(pid)
        site = _name(snap, "site", (c or b)["site"])
        if b and c and b["volunteer"] == c["volunteer"]:
            continue
        if b and not c and pid not in cur["pickups"]:
            held = in_trips.get(pid)
            if held:  # claimed since: the plan was followed (or overtaken by a real claim), nothing was lost
                continue
            changes.append({"pickup": pid, "kind": "closed", "qty": b["qty"], "site": site, "previous": b, "updated": None, "reason": "The pickup is no longer open."})
            continue
        if b and c:
            why = _why_not(M, pid, b["volunteer"])
            if why is None:
                gone = b["volunteer"] not in cur["volunteers"]
                why = f"{b['volunteer'].upper()} is no longer available." if gone else ("The recalculated plan serves the open pickups better with this volunteer." if not cur["volunteers"].get(b["volunteer"], {}).get("busy") else f"{b['volunteer'].upper()} is now on another delivery.")
            changes.append({"pickup": pid, "kind": "replaced", "qty": c["qty"], "site": site, "previous": b, "updated": c, "reason": why,
                            "extra_km": None if b["km"] is None or c["km"] is None else round(c["km"] - b["km"], 2),
                            "extra_minutes": None if b["minutes"] is None or c["minutes"] is None else int(c["minutes"] - b["minutes"]),
                            "alternatives": _alternatives(M, pid, c["volunteer"])})
        elif c and not b:
            new = pid not in base["pickups"]
            changes.append({"pickup": pid, "kind": "new" if new else "recovered", "qty": c["qty"], "site": site, "previous": None, "updated": c,
                            "reason": "A new pickup is covered." if new else "A volunteer can now cover it.", "alternatives": _alternatives(M, pid, c["volunteer"])})
        elif b and not c:
            why = "; ".join(sorted({r["label"] for e in (M.get(pid) or {}).values() for r in e["reasons"]})[:3]) if M.get(pid) is not None else "The pickup is no longer open."
            changes.append({"pickup": pid, "kind": "lost", "qty": b["qty"], "site": site, "previous": b, "updated": None,
                            "reason": f"No feasible volunteer remains ({why})." if why else "No feasible volunteer remains.", "alternatives": []})
    lost = sum(x["qty"] for x in changes if x["kind"] in ("lost", "closed"))
    recovered = sum(x["qty"] for x in changes if x["kind"] in ("recovered", "new"))
    km = [x["extra_km"] for x in changes if x["kind"] == "replaced" and x["extra_km"] is not None]
    mins = [x["extra_minutes"] for x in changes if x["kind"] == "replaced" and x["extra_minutes"] is not None]
    # Which independent groups of pickups the change touched. The recalculation itself is the full exact solve (it is fast enough that
    # skipping the untouched groups would save nothing worth the risk); this only reports how local the change was.
    touched = {x["pickup"] for x in changes} | {e["pickup"] for e in events if e.get("pickup")}
    touched_vols = {e["volunteer"] for e in events if e.get("volunteer")}
    live = sorted(G["pickups"])
    if live:
        pids, codes, W = go._weights(G)
        groups = go._components(G, pids, W, dict(G["stock"]), dict(G["need"]))
    else:
        groups = []
    affected = sum(1 for g in groups if set(g) & touched or {c for p in g for c in G["pairs"].get(p, [])} & touched_vols)
    return {
        "events": events, "changes": changes,
        "totals": {"lost_blankets": lost, "recovered_blankets": recovered, "net_blankets": recovered - lost,
                   "replaced": sum(1 for x in changes if x["kind"] == "replaced"), "extra_km": round(sum(km), 1), "extra_minutes": sum(mins),
                   "blankets_before": base["blankets"], "blankets_after": cur["blankets"]},
        "affected_shelters": sorted({x["site"] for x in changes}),
        "components": {"total": len(groups), "affected": affected, "unchanged": len(groups) - affected,
                       "note": "The whole plan is recalculated exactly; this shows how many independent groups of pickups the change touched."},
        "explanation": _explain(events, changes, lost, recovered),
    }


def _explain(events, changes, lost, recovered):
    if not events and not changes:
        return "Nothing has changed since the reference plan was reviewed."
    parts = []
    if events:
        kinds = sorted({e["label"].lower() for e in events})
        parts.append(f"{len(events)} change{'s' if len(events) != 1 else ''} in the records since the reference ({'; '.join(kinds[:4])}).")
    if not changes:
        parts.append("The recommended plan is unchanged by them.")
    else:
        rep = sum(1 for x in changes if x["kind"] == "replaced")
        if rep:
            parts.append(f"{rep} pickup{'s' if rep != 1 else ''} would be served by a different volunteer.")
        if lost:
            parts.append(f"{lost} blankets that were planned can no longer be delivered.")
        if recovered:
            parts.append(f"{recovered} blankets are newly covered.")
    return " ".join(parts)


# ------------------------------------------------------------------ confirmed reservations that need a decision
def commitment_alerts(doc, snap, provider, model, limit=MAX_ALERTS):
    """Confirmed reservations (not yet collected) whose volunteer, supplier, shelter or route no longer supports them, each with the
    volunteers who could take it over. These are never changed here: the officer approves a reallocation explicitly."""
    now = snap["now"]
    out = []
    blocked = {x[0] for x in (snap.get("blocked") or [])}
    for key, t in sorted((doc.get("trips") or {}).items()):
        if t["state"] != "reserved" or not t.get("pickup"):
            continue
        driver = t.get("driver") or key
        v = (doc.get("volunteers") or {}).get(driver)
        hub, site = snap["hubs"].get(t["hub"]) or {}, snap["sites"].get(t["site"]) or {}
        why = []
        if v is None:
            why.append(("volunteer_withdrew", f"{driver.upper()} has withdrawn their availability."))
        elif v["until"] <= now:
            why.append(("volunteer_withdrew", f"{driver.upper()}'s shift ended before collection."))
        if hub.get("issue"):
            why.append(("supplier_unavailable", f"{hub.get('name', t['hub'])}: {hub['issue']}."))
        if site.get("issue"):
            why.append(("requirement_change", f"{site.get('name', t['site'])}: {site['issue']}."))
        if t["pickup"] in blocked:
            why.append(("route_unavailable", "The route for this delivery is marked unavailable."))
        if not why:
            continue
        row = {"delivery": t["id"], "pickup": t["pickup"], "volunteer": driver, "qty": t["qty"], "journey": t.get("journey"), "site": site.get("name", t["site"]),
               "hub": hub.get("name", t["hub"]), "reasons": [{"kind": k, "text": x} for k, x in why], "candidates": [], "locked": True}
        if t.get("journey"):
            row["note"] = "This load belongs to a multi-stop trip. Release the whole trip, then plan it again."
        else:
            row["candidates"] = _replacements(doc, snap, t, driver, provider, model)
        out.append(row)
        if len(out) >= limit:
            break
    return out


def released_snapshot(doc, snap, t):
    """The snapshot as it would be if the reserved delivery `t` were released now (its pickup open again, its stock and requirement free), or None."""
    pk = (doc.get("pickups") or {}).get(t["pickup"])
    if not pk:
        return None
    return {**snap, "pickups": {**snap["pickups"], t["pickup"]: {"hub": t["hub"], "site": t["site"], "qty": t["qty"], "by": pk["pickup_by"], "deliver": pk["deliver_by"],
                                                               "status": "open", "rev": pk.get("rev", 0)}},
          "hubs": {**snap["hubs"], t["hub"]: {**snap["hubs"][t["hub"]], "free": (snap["hubs"][t["hub"]]["free"] or 0) + t["qty"]}},
          "sites": {**snap["sites"], t["site"]: {**snap["sites"][t["site"]], "free": (snap["sites"][t["site"]]["free"] or 0) + t["qty"]}}}


def _replacements(doc, snap, t, driver, provider, model):
    """Volunteers who could take over a reserved load if it were released now: the same checks as an assignment, on a frozen copy."""
    s2 = released_snapshot(doc, snap, t)
    if s2 is None:
        return []
    rows = []
    for c, v in sorted(snap["volunteers"].items()):
        if c == driver or v["busy"]:
            continue
        e = routing.evaluate(s2, t["pickup"], c, provider, model)
        if e["status"] == routing.REJECTED:
            continue
        rows.append((e["status"] != routing.FEASIBLE, e["minutes_total"] if e["minutes_total"] is not None else 10 ** 6, c, e))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return [{"volunteer": c, "status": e["status"], "km": e["km_total"], "minutes": e["minutes_total"], "margin_min": e["margin_min"],
             "needs_verification": [r["label"] for r in e["verify"]]} for _, _, c, e in rows[:MAX_ALTERNATIVES + 2]]
