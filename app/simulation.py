"""Phase 5B: the What-If Simulator. READ-ONLY by construction.

Every function here takes a snapshot (a plain dict from travel_matrix.snapshot) and returns a new one or a report.
No store, path or connection is passed in, so a scenario has no way to reach the board, the ledger or the database.
The same matrix builder, eligibility rules and optimiser as the real recommendation are used on both sides.
"""

import copy
from datetime import timedelta

import geo
import geo_optimise as go
import routing
import travel_matrix
from route_provider import VEHICLES

SCENARIOS = {
    "volunteer_unavailable": "A volunteer becomes unavailable",
    "supplier_stock": "A supplier reports less stock",
    "demand_increase": "A shelter's demand increases",
    "deadline_shorter": "A delivery deadline becomes shorter",
    "supplier_unavailable": "A supplier becomes unavailable",
    "route_unavailable": "A route becomes unavailable",
    "backup_available": "A backup volunteer becomes available",
}
HYPOTHETICAL = "what-if-1"
MAX_KM = {"none": 3, "bicycle": 6, "two_wheeler": 15, "auto_rickshaw": 20, "car": 25, "van": 35, "truck": 40}


class Invalid(ValueError):
    pass


def _whole(value, low, high, what):
    if type(value) is not int or not low <= value <= high:
        raise Invalid(f"Enter {what} as a whole number from {low:,} to {high:,}.")
    return value


def _pick(table, key, what):
    if not isinstance(key, str) or key not in table:
        raise Invalid(f"Choose {what} from the list.")
    return key


def apply(snap, sc):
    """(changed copy of the snapshot, one-sentence description of the change)."""
    if not isinstance(sc, dict):
        raise Invalid("Choose a scenario.")
    kind = sc.get("type")
    out = copy.deepcopy(snap)
    if kind == "volunteer_unavailable":
        code = _pick(out["volunteers"], sc.get("volunteer"), "a volunteer")
        del out["volunteers"][code]
        return out, f"{code.upper()} is treated as unavailable."
    if kind == "supplier_stock":
        key = _pick(out["hubs"], sc.get("hub"), "a collection point")
        h = out["hubs"][key]
        if h["free"] is None:
            raise Invalid("That collection point has no usable count to reduce.")
        new = _whole(sc.get("quantity"), 0, h["free"], "the unreserved stock")
        before, h["free"] = h["free"], new
        return out, f"Unreserved stock at {h['name']} falls from {before} to {new} blankets."
    if kind == "demand_increase":
        key = _pick(out["sites"], sc.get("site"), "a shelter requirement")
        s = out["sites"][key]
        if s["free"] is None:
            raise Invalid("That requirement needs reconfirmation before it can be simulated.")
        add = _whole(sc.get("quantity"), 1, 100000, "the additional blankets")
        s["free"] += add
        note = f"Unallocated demand at {s['name']} rises by {add} blankets."
        hub = sc.get("hub")
        if hub:
            _pick(out["hubs"], hub, "a collection point")
            qty = min(add, out["hubs"][hub]["free"] or 0)
            if qty < 1:
                raise Invalid("That collection point has no unreserved stock for an extra pickup.")
            base = routing.parse_time(out["now"])
            out["pickups"]["WHAT-IF-PICKUP"] = {"hub": hub, "site": key, "qty": qty, "status": "open", "rev": 0,
                                               "by": routing.iso(base + timedelta(hours=4)), "deliver": routing.iso(base + timedelta(hours=8))}
            note += f" A hypothetical pickup of {qty} from {out['hubs'][hub]['name']} is added, due in 8 hours."
        return out, note
    if kind == "deadline_shorter":
        pid = _pick(out["pickups"], sc.get("pickup"), "an open pickup")
        minutes = _whole(sc.get("minutes"), 5, 7 * 24 * 60, "the minutes left to deliver")
        p = out["pickups"][pid]
        base = routing.parse_time(out["now"])
        new = base + timedelta(minutes=minutes)
        if new >= routing.parse_time(p["deliver"]):
            raise Invalid("Choose a deadline earlier than the current one.")
        p["deliver"] = routing.iso(new)
        p["by"] = min(p["by"], p["deliver"])
        return out, f"{pid} must be delivered within {minutes} minutes, by {routing.clock_label(new)} IST."
    if kind == "supplier_unavailable":
        key = _pick(out["hubs"], sc.get("hub"), "a collection point")
        out["hubs"][key]["unavailable"] = True
        return out, f"{out['hubs'][key]['name']} is treated as closed for collection."
    if kind == "route_unavailable":
        pid = _pick(out["pickups"], sc.get("pickup"), "an open pickup")
        leg = sc.get("leg")
        if leg not in (1, 2):
            raise Invalid("Choose which part of the journey is blocked.")
        out["blocked"] = sorted({(a, b) for a, b in (tuple(x) for x in out.get("blocked", []))} | {(pid, leg)})
        out["blocked"] = [list(x) for x in out["blocked"]]
        where = "to the collection point" if leg == 1 else "from the collection point to the shelter"
        return out, f"For {pid}, the route {where} is treated as unavailable."
    if kind == "backup_available":
        area = sc.get("area")
        if not isinstance(area, str) or area not in geo.LOCALITY:
            raise Invalid("Choose a starting area from the list.")
        vehicle = sc.get("vehicle")
        if vehicle not in VEHICLES:
            raise Invalid("Choose a vehicle type from the list.")
        cap = _whole(sc.get("capacity"), 1, 100000, "the carrying capacity")
        g = geo.LOCALITY[area]
        base = routing.parse_time(out["now"])
        out["volunteers"][HYPOTHETICAL] = {"capacity": cap, "from": out["now"], "until": routing.iso(base + timedelta(hours=36)), "busy": False,
                                           "vehicle": vehicle, "account": "simulated", "loc": {"lat": g["lat"], "lon": g["lon"], "state": "simulated"},
                                           "loc_expired": False, "max_km": MAX_KM[vehicle], "area": g["name"]}
        return out, f"A hypothetical volunteer ({HYPOTHETICAL.upper()}) with capacity {cap} becomes available near {g['name']}."
    raise Invalid("Choose a scenario from the list.")


def _side(snap, provider, model):
    A = go.analyse(snap, provider, model)
    M, G, res = A["matrix"], A["problem"], A["plan"]
    summary = go.plan_summary(snap, G, M, res)
    crit = go.criticality(snap, G, M, res, budget_seconds=4.0)
    critical = sorted(r["code"] for r in crit["rows"] if (r["criticality"] or 0) > 0)
    covered = 0
    checked = True
    for pid in res["assign"]:
        b = go.backups(snap, G, M, res, pid, budget_seconds=1.5)
        covered += b["status"] == "covered"
        checked = checked and not any(o["status"] == "timeout" for o in b["options"])
    demand = sum(s["free"] for s in snap["sites"].values() if s["free"] is not None)
    lines = []
    for pid, c in res["assign"].items():
        p = snap["pickups"][pid]
        pts = [snap["volunteers"][c]["loc"], snap["hubs"][p["hub"]]["loc"], snap["sites"][p["site"]]["loc"]]
        lines.append({"pickup": pid, "volunteer": c, "points": [[x["lat"], x["lon"]] for x in pts],
                      "geometry": [leg["geometry"] for leg in M[pid][c]["legs"]]})
    metrics = {
        "blankets": summary["blankets"], "covered": summary["covered"], "pickups": summary["pickups"], "unassigned": summary["unassigned_blankets"],
        "km": summary["km"], "minutes": summary["minutes"], "critical_volunteers": len(critical),
        "backup_covered": covered, "deadline_violations": summary["deadline_violations"],
        "unmet_demand": demand - summary["blankets"],
    }
    return A, {"metrics": metrics, "assignments": summary["assignments"], "critical": critical, "routes": lines,
               "stages": go.stage_report(res, G, M), "unassigned": go.unassigned_rows(snap, G, M, res),
               "exact": bool(res["exact"] and crit["exact"] and checked)}


def run(snap, sc, provider, model=None):
    """Before-and-after comparison for one hypothetical change. Changes nothing."""
    changed, description = apply(snap, sc)
    A0, before = _side(snap, provider, model)
    A1, after = _side(changed, provider, model)
    b = {r["pickup"]: r["volunteer"] for r in before["assignments"]}
    a = {r["pickup"]: r["volunteer"] for r in after["assignments"]}
    moves = []
    for pid in sorted(set(b) | set(a)):
        if b.get(pid) == a.get(pid):
            continue
        if pid not in a:
            why = next((u["why"] for u in after["unassigned"] if u["pickup"] == pid), "It is no longer in the plan.")
            moves.append({"pickup": pid, "from": b[pid], "to": None, "text": f"{pid} loses its delivery ({b[pid].upper()}). {why}"})
        elif pid not in b:
            moves.append({"pickup": pid, "from": None, "to": a[pid], "text": f"{pid} becomes deliverable by {a[pid].upper()}."})
        else:
            moves.append({"pickup": pid, "from": b[pid], "to": a[pid], "text": f"{pid} moves from {b[pid].upper()} to {a[pid].upper()}."})
    # deliveries the current recommendation relies on that would now break a rule
    broken = []
    for pid, c in sorted(b.items()):
        e = A1["matrix"].get(pid, {}).get(c)
        if e and e["status"] == routing.REJECTED:
            broken.append({"pickup": pid, "volunteer": c, "reasons": e["reasons"]})
    touched = {m["pickup"] for m in moves} | {x["pickup"] for x in broken}
    both = {**snap["pickups"], **changed["pickups"]}
    name = lambda table, k: (changed[table].get(k) or snap[table].get(k) or {}).get("name", k)  # noqa: E731
    d = {k: round(after["metrics"][k] - before["metrics"][k], 1) if isinstance(after["metrics"][k], float) else after["metrics"][k] - before["metrics"][k]
         for k in after["metrics"]}
    say = [description]
    if d["blankets"] < 0:
        say.append(f"Deliverable blankets fall by {-d['blankets']}, from {before['metrics']['blankets']} to {after['metrics']['blankets']}.")
    elif d["blankets"] > 0:
        say.append(f"Deliverable blankets rise by {d['blankets']}, from {before['metrics']['blankets']} to {after['metrics']['blankets']}.")
    else:
        say.append(f"Deliverable blankets stay at {after['metrics']['blankets']}.")
    if broken:
        say.append(f"{len(broken)} currently recommended deliver{'y' if len(broken) == 1 else 'ies'} would no longer be valid as planned.")
    if moves:
        say.append(f"{len(moves)} pickup assignment{'s' if len(moves) != 1 else ''} change{'s' if len(moves) == 1 else ''}.")
    else:
        say.append("No assignment changes.")
    if not (before["exact"] and after["exact"]):
        say.append("At least one calculation did not finish, so some figures are bounds rather than proven values.")
    return {
        "hypothetical": True, "label": "Hypothetical scenario. Nothing has been assigned, reserved, cancelled or saved.",
        "scenario": {k: sc.get(k) for k in ("type", "volunteer", "hub", "site", "quantity", "pickup", "minutes", "leg", "area", "vehicle", "capacity") if sc.get(k) is not None},
        "title": SCENARIOS[sc["type"]], "description": description, "revision": snap["revision"], "evaluated_at": snap["now"],
        "provider": provider.describe(), "before": before, "after": after, "diff": d, "changes": moves, "broken": broken, "explanation": say,
        "affected": {
            "shelters": sorted({name("sites", both[p]["site"]) for p in touched if p in both}),
            "suppliers": sorted({name("hubs", both[p]["hub"]) for p in touched if p in both}),
            "volunteers": sorted({x for m in moves for x in (m["from"], m["to"]) if x} | {x["volunteer"] for x in broken}),
        },
    }


def options(snap):
    """Choices for the simulator form, from the same snapshot."""
    return {
        "scenarios": [{"type": k, "label": v} for k, v in SCENARIOS.items()],
        "volunteers": [{"code": c, "capacity": v["capacity"], "vehicle": v["vehicle"], "busy": v["busy"]} for c, v in sorted(snap["volunteers"].items())],
        "hubs": [{"key": k, "name": h["name"], "free": h["free"]} for k, h in sorted(snap["hubs"].items(), key=lambda kv: kv[1]["name"]) if h["free"] is not None],
        "sites": [{"key": k, "name": s["name"], "free": s["free"]} for k, s in sorted(snap["sites"].items(), key=lambda kv: kv[1]["name"]) if s["free"] is not None],
        "pickups": [{"id": p, "qty": d["qty"], "hub": snap["hubs"].get(d["hub"], {}).get("name", d["hub"]), "site": snap["sites"].get(d["site"], {}).get("name", d["site"]), "deliver": d["deliver"]}
                    for p, d in sorted(snap["pickups"].items())],
        "areas": [{"id": g["id"], "name": g["name"]} for g in sorted(geo.GAZETTEER, key=lambda g: g["name"])],
        "vehicles": list(VEHICLES), "revision": snap["revision"],
    }


def clear():
    travel_matrix.clear()
