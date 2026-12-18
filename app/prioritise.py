"""Explainable demand prioritisation (Phase 5.5B). Pure functions, no I/O.

Two independent ranked lists:

A. `potential_need`: public shelters that may deserve a verification call. It reads
   public DUSIB figures and counts of unverified submissions. It never creates demand.
B. `verified_demand`: officer-confirmed requirements waiting for blankets. It reads only
   the operational board and verification records. Missing public data never lowers a
   verified requirement.

Both are rule-based point scores with fixed, documented values (`CONFIG`). The values are
judgement calls for ordering a to-do list, not statistically fitted or validated, and
this is not a machine-learning model. Every item carries the factors behind its score in
plain language, so an officer can disagree with the order and see why.
"""

from datetime import datetime

CONFIG = {
    "potential": {
        # Attendance change against the shelter's own 7-night median. A rise of `rise_full` (50%)
        # or more earns the full points. A baseline of fewer than `min_baseline` nights earns none.
        "rise_points": 30, "rise_full": 0.5, "min_baseline": 3, "rise_floor": 10,
        # Over the listed capacity counts only when the capacity is a usable number (> 0).
        "over_points": 30, "over_full": 0.5,
        # No night report for the latest night: a reason to ask, not evidence of need.
        "missing_points": 15,
        # Unverified requests already waiting for this shelter: +8 each, at most 16.
        "pending_each": 8, "pending_max": 16,
        # Weight of an observation that is more than one night old.
        "stale_factor": 0.7,
        "bands": {"high": 40, "medium": 20},
    },
    "verified": {
        "urgency": {"low": 0, "normal": 10, "high": 25, "critical": 40},
        "deadline_hours": [(6, 35), (24, 25), (72, 12)],  # within N hours -> points
        "waiting_per_day": 3, "waiting_max": 15,
        "size_points": 10, "size_full": 100,  # shortage of 100+ earns the full size points
        "partial_points": 5,
        "bands": {"high": 60, "medium": 30},
    },
}


def band(score, bands):
    return "high" if score >= bands["high"] else "medium" if score >= bands["medium"] else "low"


def potential_need(rows, pending_by_code=None, weather=None, now=None, config=None):
    """Rank public shelters for verification calls.

    The occupancy indicators (attendance rise and over-capacity) are correlated, so only the
    larger of the two counts. The citywide forecast is the same for every shelter, so it is
    reported as context and does not change the order."""
    cfg = (config or CONFIG)["potential"]
    pending_by_code = pending_by_code or {}
    context = None
    if weather and weather.get("night"):
        n = weather["night"]
        context = {"text": f"Citywide forecast low {n.get('min_temperature_c')} °C, feels like {n.get('min_apparent_c')} °C. "
                           "This is one reference point for the whole city, not weather at this shelter.",
                   "citywide": True}
    out = []
    for r in rows:
        factors = []
        median, latest = r.get("median"), r.get("latest")
        rise_pts = over_pts = 0.0
        if latest is not None and median is not None and (r.get("valid_prior") or 0) >= cfg["min_baseline"] and latest > median:
            ratio = (latest - median) / max(median, cfg["rise_floor"])
            rise_pts = cfg["rise_points"] * min(1.0, ratio / cfg["rise_full"])
        cap = r.get("capacity")
        if latest is not None and isinstance(cap, int) and cap > 0 and latest > cap:
            over_pts = cfg["over_points"] * min(1.0, ((latest - cap) / cap) / cfg["over_full"])
        occupancy = max(rise_pts, over_pts)
        if occupancy:
            if over_pts >= rise_pts:
                factors.append({"label": "Over listed capacity", "points": round(over_pts, 1),
                                "text": f"{latest} people reported against a listed capacity of {cap}."})
            else:
                factors.append({"label": "Attendance above its usual level", "points": round(rise_pts, 1),
                                "text": f"{latest} people reported, against a 7-night median of {median}."})
            if rise_pts and over_pts:
                factors[-1]["text"] += " The two occupancy signals overlap, so only the larger one is counted."
        elif latest is not None and isinstance(cap, int) and cap <= 0:
            factors.append({"label": "Capacity requires verification", "points": 0,
                            "text": f"The source lists capacity {cap}, which cannot be used to judge crowding."})
        points = occupancy
        if r.get("status") == "missing":
            points += cfg["missing_points"]
            factors.append({"label": "No report for the latest night", "points": cfg["missing_points"],
                            "text": "A missing report is a reason to ask the shelter. It is not evidence of need."})
        pend = pending_by_code.get(str(r.get("code")), 0)
        if pend:
            p = min(cfg["pending_max"], cfg["pending_each"] * pend)
            points += p
            factors.append({"label": "Unverified request waiting", "points": p,
                            "text": f"{pend} request{'s' if pend != 1 else ''} from this shelter await verification."})
        if not points:
            continue
        stale = r.get("last_reported") and r.get("status") == "missing"
        if stale:
            points *= cfg["stale_factor"]
            factors.append({"label": "Observation is more than one night old", "points": 0,
                            "text": "The score is weighted down because the latest figure is not from the latest night."})
        score = round(points, 1)
        out.append({
            "code": r["code"], "name": r["name"], "type": r.get("type"), "score": score,
            "band": band(score, cfg["bands"]), "factors": factors,
            "explanation": " ".join(f["text"] for f in factors if f["points"]) or factors[0]["text"],
            "latest": latest, "median": median, "capacity": cap, "pending_requests": pend,
            "action": "Contact the shelter and, if it confirms a shortage, record a verified requirement.",
        })
    out.sort(key=lambda x: (-x["score"], str(x["code"])))
    return {"items": out, "context": context, "method": method_text("potential")}


def verified_demand(items, now=None, supply=None, config=None):
    """Rank officer-confirmed requirements that still need blankets.

    `items` are dicts with: ref, name, urgency, shortage (blankets still needing allocation, or None
    when the board marks the figure unusable), needed_by (ISO), verified_at (ISO), received (blankets
    already confirmed received for this request). Requirements already past their deadline are
    left out: expired demand is never assignable."""
    cfg = (config or CONFIG)["verified"]
    now = now or datetime.now().astimezone()
    out = []
    for it in items:
        shortage = it.get("shortage")
        if not shortage or shortage <= 0:
            continue
        factors = []
        pts = cfg["urgency"].get(it.get("urgency") or "normal", 10)
        factors.append({"label": f"Urgency: {it.get('urgency') or 'normal'}", "points": pts,
                        "text": "Urgency as set by the Duty Officer who verified the requirement."})
        hours = None
        if it.get("needed_by"):
            hours = (datetime.fromisoformat(it["needed_by"]) - now).total_seconds() / 3600
            if hours <= 0:
                continue
            dp = next((p for h, p in cfg["deadline_hours"] if hours <= h), 0)
            if dp:
                pts += dp
                factors.append({"label": "Delivery deadline", "points": dp, "text": f"Needed within {round(hours)} hours."})
        waited = None
        if it.get("verified_at"):
            waited = max(0.0, (now - datetime.fromisoformat(it["verified_at"])).total_seconds() / 86400)
            wp = min(cfg["waiting_max"], round(waited * cfg["waiting_per_day"], 1))
            if wp:
                pts += wp
                factors.append({"label": "Waiting time", "points": wp, "text": f"Verified {waited:.1f} days ago and still unmet."})
        sp = round(cfg["size_points"] * min(1.0, shortage / cfg["size_full"]), 1)
        pts += sp
        factors.append({"label": "Size of shortage", "points": sp,
                        "text": f"{shortage} blankets still need allocation. Counted up to {cfg['size_full']} so size alone cannot dominate."})
        if it.get("received"):
            pts += cfg["partial_points"]
            factors.append({"label": "Previously part-served", "points": cfg["partial_points"],
                            "text": f"{it['received']} blankets already received; finishing the requirement."})
        score = round(pts, 1)
        coverage = None if supply is None else min(1.0, supply / shortage)
        out.append({
            "ref": it["ref"], "name": it["name"], "score": score, "band": band(score, cfg["bands"]), "factors": factors,
            "shortage": shortage, "urgency": it.get("urgency"), "hours_left": None if hours is None else round(hours, 1),
            "needed_by": it.get("needed_by"), "supply_coverage": coverage,
            "explanation": " ".join(f["text"] for f in factors if f["points"]),
        })
    out.sort(key=lambda x: (-x["score"], x["hours_left"] if x["hours_left"] is not None else 1e9, x["ref"]))
    return {"items": out, "method": method_text("verified")}


def method_text(kind):
    if kind == "potential":
        return ("Rule-based points from public DUSIB figures and unverified submissions. Weights are documented judgement values, "
                "not fitted or validated, and this is not a trained model. It only suggests whom to call first.")
    return ("Rule-based points from the Duty Officer's verified urgency, deadline, waiting time and remaining shortage. "
            "Public attendance is not used. It orders the allocation review; the optimiser and the officer decide.")
