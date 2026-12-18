"""Phase 5B.2: automated dispatch recommendations and unclaimed pickup opportunities.

What this module does, and what it never does

  * It looks at the board (verified demand, usable stock, the pickups already posted) and at the unified geographic allocation, and finds
    (collection point, shelter, quantity) combinations that are worth posting as a pickup.
  * Before anything is posted it SIMULATES the post on a copy of the board and re-solves the allocation on that copy. A pickup is posted only if
      - the board's own validation accepts it (stock, demand, windows, no outstanding recount),
      - at least one registered, eligible volunteer can reach the collection point and the shelter inside the windows (capacity, route
        feasibility, deadlines and commitments are all in that solve), and
      - the pickups that were planned before are still planned afterwards (no regression).
  * In `post` mode the pickup is created as an UNCLAIMED, open pickup through the ordinary `pickup` command with a deterministic command ID,
    so running the same planning twice cannot create it twice. In `recommend` mode the same finding is only listed for an officer, who can
    post it with one action.
  * It NEVER claims a pickup for a volunteer, assigns one, reserves stock or moves custody. The `claim` command (atomic, with its own
    server-side gate) is the only way a pickup becomes a reservation, and only a volunteer's own request can issue it.
  * It reads volunteer positions only through the existing snapshot, shows volunteers by code to officers only, and stores no locations.
"""

import copy
import hashlib
import threading
from datetime import datetime, timedelta

import geo_optimise as go
import plan
import service

MAX_NEW_PER_RUN = 5          # a run never posts more pickups than this
MAX_CANDIDATES = 16          # shelter and collection-point combinations simulated in one run
NEAREST_HUBS = 3             # collection points tried per shelter
PICKUP_LEAD_HOURS = 3        # the pickup deadline is this far ahead (clipped to the collection point's confirmed window)
DELIVERY_WINDOW_HOURS = 6    # the delivery deadline is this long after the pickup deadline (clipped to the shelter's receive-by time)
MIN_MARGIN_MIN = 15          # the planned volunteer must arrive at least this many minutes before the delivery deadline
MIN_WINDOW_MIN = 60          # a shelter whose receive-by time is nearer than this is not planned automatically
AUTO = "AUTO-RULES"

_RUN = threading.Lock()


def _cid(hub, site, qty, hub_row, site_row, now):
    """The same situation within the same hour is the same command, so a repeated run cannot post a second pickup."""
    text = "|".join(str(x) for x in (hub, site, qty, hub_row.get("reported"), site_row.get("reported"), now.strftime("%Y%m%d%H")))
    return "ad-" + hashlib.sha1(text.encode()).hexdigest()[:20]


def _plan_numbers(res):
    return len(res["assign"])


def _windows(h, s, now):
    """(pickup_by, deliver_by) ISO strings, or (None, reason)."""
    h_until, s_until = datetime.fromisoformat(h["until"]), datetime.fromisoformat(s["until"])
    pickup = min(now + timedelta(hours=PICKUP_LEAD_HOURS), h_until - timedelta(minutes=5))
    if pickup <= now + timedelta(minutes=10):
        return None, "the collection point's confirmed count expires too soon"
    deliver = min(s_until, pickup + timedelta(hours=DELIVERY_WINDOW_HOURS))
    if deliver - now < timedelta(minutes=MIN_WINDOW_MIN) or deliver <= pickup:
        return None, "the shelter's receive-by time is too close to plan automatically"
    return pickup.isoformat(timespec="seconds"), deliver.isoformat(timespec="seconds")


def _candidates(doc, hubs, sites, snap, now, volunteer_cap, focus=None):
    """(site, hub, qty) combinations with usable stock and uncovered, verified demand, most urgent shelters first, nearest collection points first."""
    urgency_rank = {"critical": 0, "high": 1, "medium": 2, "normal": 2, "low": 3}
    out = []
    for skey, s in sorted(sites.items(), key=lambda kv: (urgency_rank.get(snap["sites"].get(kv[0], {}).get("urgency", ""), 2), kv[1]["until"], kv[0])):
        need = s["free"] - s["posted"] if s["free"] is not None else 0
        if need <= 0 or s["issue"] or (focus and skey not in focus):
            continue
        sloc = snap["sites"].get(skey, {}).get("loc")
        ranked = []
        for hkey, h in hubs.items():
            supply = h["free"] - h["posted"] if h["free"] is not None else 0
            if supply <= 0 or h["issue"]:
                continue
            hloc = snap["hubs"].get(hkey, {}).get("loc")
            dist = _km(sloc, hloc)
            ranked.append((dist if dist is not None else 1e9, hkey, supply))
        for rank, (_, hkey, supply) in enumerate(sorted(ranked)[:NEAREST_HUBS]):
            qty = min(supply, need, volunteer_cap)
            if qty > 0:
                out.append((skey, hkey, qty, need, supply, rank))
    # nearest collection point of every shelter first, then the second nearest, so one busy shelter cannot crowd the others out of a run
    layered = sorted(range(len(out)), key=lambda i: (out[i][5], i))
    return [out[i][:5] for i in layered][:MAX_CANDIDATES]


def _km(a, b):
    if not a or not b:
        return None
    try:
        import geo
        return geo.km((a["lat"], a["lon"]) if isinstance(a, dict) else tuple(a), (b["lat"], b["lon"]) if isinstance(b, dict) else tuple(b))
    except Exception:
        return None


def recommendations(snap, A):
    """For every open pickup: the planned volunteer, the backups, and how safe the margin is. Codes only, for officers."""
    M, G, res = A["matrix"], A["problem"], A["plan"]
    summary = go.plan_summary(snap, G, M, res)
    by = {r["pickup"]: r for r in summary["assignments"]}
    taken = set(res["assign"].values())
    rows = []
    for pid, p in sorted(snap["pickups"].items(), key=lambda kv: (kv[1]["deliver"], kv[0])):
        a = by.get(pid)
        eligible = list(G["pairs"].get(pid, []))
        backups = [c for c in eligible if c != (a or {}).get("volunteer")]
        spare = [c for c in backups if c not in taken]
        H, S = snap["hubs"].get(p["hub"], {}), snap["sites"].get(p["site"], {})
        state = ("planned" if a else "no_eligible_volunteer" if not eligible else "contested")
        action = (f"Volunteer {a['volunteer']} is the best fit; {len(spare)} spare backup volunteer(s) are free of other pickups." if a and spare
                  else f"Volunteer {a['volunteer']} is the best fit, but no spare backup is free of other pickups; ask another volunteer to register a shift." if a
                  else "Eligible volunteers are all needed on other pickups. Recruit or free a volunteer, or split the load." if eligible
                  else "No registered volunteer can complete this pickup inside its windows. Check shifts, vehicle capacity and the delivery deadline.")
        rows.append({"pickup": pid, "qty": p["qty"], "hub": H.get("name", p["hub"]), "site": S.get("name", p["site"]), "pickup_by": p["by"], "deliver_by": p["deliver"],
                     "recommended_volunteer": a["volunteer"] if a else None, "margin_min": a["margin_min"] if a else None, "km": a["km"] if a else None,
                     "eligible": len(eligible), "backups": backups[:3], "spare_backups": len(spare), "state": state, "action": action})
    return {"rows": rows, "planned": len(res["assign"]), "open": len(snap["pickups"]), "unassigned_blankets": summary["unassigned_blankets"]}


def simulate(auto, doc, cmd, baseline_planned):
    """Apply `cmd` to a copy of the board, solve the allocation on the copy, and say whether posting it is sound. Never writes."""
    sim = copy.deepcopy(doc)
    try:
        note = plan.apply(sim, {**cmd, "version": sim["version"]})
    except plan.Conflict as exc:
        return {"ok": False, "reason": f"The board would refuse it: {exc}", "code": exc.reason}
    new = [k for k in sim["pickups"] if k not in doc["pickups"]]
    if len(new) != 1:
        return {"ok": False, "reason": "The simulation did not create exactly one pickup.", "code": "simulation"}
    pid = new[0]
    snap2 = auto.routes.snapshot(sim)
    _, A2 = auto.routes._analyse(snap2)
    M, G, res = A2["matrix"], A2["problem"], A2["plan"]
    eligible = list(G["pairs"].get(pid, []))
    assigned = res["assign"].get(pid)
    if not eligible:
        return {"ok": False, "reason": "No registered volunteer can reach the collection point and the shelter inside the windows (capacity, route or deadline).", "code": "no_volunteer"}
    if assigned is None:
        return {"ok": False, "reason": f"{len(eligible)} volunteer(s) could do it but all are needed for pickups already planned.", "code": "contested"}
    if _plan_numbers(res) < baseline_planned + 1:
        return {"ok": False, "reason": "Posting it would leave a pickup that is planned today without a volunteer.", "code": "regression"}
    row = next((r for r in go.plan_summary(snap2, G, M, res)["assignments"] if r["pickup"] == pid), None)
    margin = row["margin_min"] if row else None
    if margin is not None and margin < MIN_MARGIN_MIN:
        return {"ok": False, "reason": f"The best volunteer would arrive only {margin:.0f} minutes before the deadline (minimum {MIN_MARGIN_MIN}).", "code": "margin"}
    backups = [c for c in eligible if c != assigned]
    return {"ok": True, "volunteer": assigned, "eligible": len(eligible), "backups": backups[:3], "margin_min": margin, "km": row["km"] if row else None,
            "minutes": row["minutes"] if row else None, "note": note}


def run(auto, trigger="manual", actor="rule-engine", focus=None):
    """Re-plan, recommend, and (in `post` mode) post unclaimed pickups. Safe to call at any time; one run at a time."""
    mode = auto.settings().get("dispatch", "off")
    now = plan.current()
    out = {"mode": mode, "trigger": trigger, "time": now.isoformat(timespec="seconds"), "created": [], "opportunities": [], "skipped": [], "recommendations": None, "error": None}
    if mode == "off":
        out["note"] = "Automated dispatch is switched off."
        return out
    if auto.routes is None:
        out["error"] = "Route planning is not available."
        return out
    if not _RUN.acquire(blocking=False):
        out["note"] = "A planning run is already in progress."
        return out
    try:
        doc = auto.store.get()
        plan.upgrade(doc)
        hubs, sites = plan.numbers(doc, now)
        snap = auto.routes.snapshot(doc)
        _, A = auto.routes._analyse(snap)
        out["recommendations"] = recommendations(snap, A)
        baseline = _plan_numbers(A["plan"])
        caps = [v.get("capacity") or 0 for v in snap["volunteers"].values()]
        cap = max(caps) if caps else 0
        if cap <= 0:
            out["note"] = "No volunteer has a registered shift and capacity, so nothing was planned."
        for skey, hkey, qty, need, supply in _candidates(doc, hubs, sites, snap, now, cap, set(focus) if focus else None) if cap > 0 else []:
            h, s = hubs[hkey], sites[skey]
            pickup_by, deliver_by = _windows(h, s, now)
            label = {"hub": h["name"], "site": s["name"], "qty": qty}
            if pickup_by is None:
                out["skipped"].append({**label, "reason": deliver_by})
                continue
            if len(out["created"]) >= MAX_NEW_PER_RUN:
                out["skipped"].append({**label, "reason": f"At most {MAX_NEW_PER_RUN} pickups are posted per run."})
                continue
            cid = _cid(hkey, skey, qty, h, s, now)
            cmd = {"action": "pickup", "hub": hkey, "site": skey, "quantity": qty, "pickup_by": pickup_by, "deliver_by": deliver_by, "item": "blankets", "city": "delhi",
                   "by": AUTO, "confirmed": True, "id": cid}
            doc = auto.store.get()   # simulate against the latest board
            sim = simulate(auto, doc, cmd, baseline)
            if not sim["ok"]:
                out["skipped"].append({**label, "reason": sim["reason"]})
                continue
            detail = {"cmd": cmd, "volunteer": sim["volunteer"], "backups": sim["backups"], "eligible": sim["eligible"], "margin_min": sim["margin_min"], "km": sim["km"],
                      "hub_name": h["name"], "site_name": s["name"], "need": need, "supply": supply,
                      "why": f"{qty} blankets are usable at {h['name']} and still needed at {s['name']}; {sim['eligible']} volunteer(s) can do it, best fit {sim['volunteer']}."}
            if mode == "post":
                posted = _post(auto, cmd, detail, label)
                if posted:
                    out["created"].append(posted)
                    baseline += 1
                else:
                    out["skipped"].append({**label, "reason": "Already posted or refused by the board when it was attempted."})
            else:
                if auto.ap.dispatch_add(cid, "opportunity", "", hkey, skey, qty, "recommended", detail):
                    pass
                out["opportunities"].append({"id": cid, **label, **{k: detail[k] for k in ("volunteer", "backups", "eligible", "margin_min", "why")}})
        auto.ap.audit(actor, "dispatch_run", "dispatch", "", "", {"mode": mode, "trigger": trigger, "created": len(out["created"]), "opportunities": len(out["opportunities"]),
                                                                    "skipped": len(out["skipped"])})
    except Exception as exc:   # fail closed: nothing half-posted, the failure is audited and shown
        out["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        auto.ap.audit(actor, "dispatch_error", "dispatch", "", "", {"error": out["error"], "trigger": trigger})
    finally:
        _RUN.release()
    return out


def _post(auto, cmd, detail, label):
    """Post the pickup (unclaimed) through the ordinary command. Returns a summary, or None when it was already posted or refused."""
    if not auto.ap.dispatch_add(cmd["id"], "pickup", "", cmd["hub"], cmd["site"], cmd["quantity"], "posting", detail):
        return None   # this very situation was handled earlier in the hour
    res = service.execute(auto.store, {**cmd, "version": auto.store.get()["version"]})
    if res["code"] != 200 and res["reason"] in ("stale_revision", "contention"):
        res = service.execute(auto.store, {**cmd, "version": auto.store.get()["version"]})
    if res["code"] != 200 and res["reason"] != "duplicate":
        auto.ap.dispatch_update(cmd["id"], "refused", {**detail, "refusal": res["message"]})
        return None
    doc = auto.store.get()
    pid = next((k for k, p in doc["pickups"].items() if p["hub"] == cmd["hub"] and p["site"] == cmd["site"] and p["created_by"] == AUTO and p["status"] == "open"
                and p["quantity"] == cmd["quantity"]), "")
    auto.ap.dispatch_update(cmd["id"], "posted", {**detail, "pickup": pid}, pickup=pid)
    auto.ap.audit("rule-engine", "pickup_posted", "dispatch", pid, "", {"qty": cmd["quantity"], "hub": cmd["hub"], "site": cmd["site"], "unclaimed": True})
    return {"id": cmd["id"], "pickup": pid, **label, "volunteer": detail["volunteer"], "backups": detail["backups"], "why": detail["why"], "claimed": False}


def post_recommended(auto, officer, did):
    """An officer posts a recommended opportunity. The board checks it again at this moment."""
    rows = [r for r in auto.ap.dispatch_log(200) if r["id"] == did]
    if not rows or rows[0]["status"] != "recommended":
        from approvals import Refused
        raise Refused("That opportunity is no longer available.", "not_found", 404)
    cmd = {**rows[0]["detail"]["cmd"], "by": officer.code}
    now = plan.current()
    cmd["pickup_by"] = max(cmd["pickup_by"], (now + timedelta(minutes=30)).isoformat(timespec="seconds"))
    res = service.execute(auto.store, {**cmd, "version": auto.store.get()["version"]})
    if res["code"] != 200 and res["reason"] != "duplicate":
        from approvals import Refused
        raise Refused(res["message"] or "The board refused this pickup.", res["reason"] or "refused", 409)
    auto.ap.dispatch_update(did, "posted", {**rows[0]["detail"], "posted_by": officer.code})
    auto.ap.audit(officer.code, "pickup_posted", "dispatch", did, "", {"unclaimed": True})
    return {"posted": True, "claimed": False}
