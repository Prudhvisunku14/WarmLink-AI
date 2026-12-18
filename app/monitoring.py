"""Shelter follow-up analysis over the public DUSIB snapshot.

Pure functions. Input: the validated snapshot from feeds.parse_dusib.
Output: per-shelter observations, signals and an explainable follow-up order.

Attendance describes how many people a shelter reported. It does not measure
blanket stock or blanket demand, so nothing here produces a quantity of
blankets. Every recommendation ends in a person confirming needs directly.
"""

from datetime import date, timedelta
from math import ceil
from statistics import median

# Every threshold is published to the interface so coordinators can see the rule.
RULES = {
    "baseline_nights": 7,  # preceding calendar nights used for the median
    "min_valid_nights": 3,  # fewer valid reports than this: change not calculated
    "rise_abs": 2,  # a rise needs at least this many people ...
    "rise_rel": 0.05,  # ... and at least this share of the median
    "sharp_abs": 5,
    "sharp_rel": 0.20,
    "near_capacity": 0.90,  # share of listed capacity
    "recent_nights": 7,  # a missing shelter that reported within this many nights
}

TIERS = {
    1: "Contact first",
    2: "Follow up",
    3: "Confirm missing report",
}

ACTION = "Confirm current needs with the shelter. Attendance is not a blanket count."


def _fmt(x):
    return str(int(x)) if float(x).is_integer() else f"{x:.1f}"


def _day(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}"


def threshold(med, absolute, relative):
    return max(absolute, ceil(relative * med))


def analyse_shelter(s, nights, latest_index):
    """Observation and signals for one shelter, relative to the report's latest night."""
    values = s["nights"]
    by_date = {nights[j]: values[j] for j in range(len(nights))}
    latest_night = nights[latest_index]
    latest = values[latest_index]
    d0 = date.fromisoformat(latest_night)
    prior_dates = [(d0 - timedelta(days=k)).isoformat() for k in range(RULES["baseline_nights"], 0, -1)]
    prior = [by_date.get(d) for d in prior_dates]
    valid = [v for v in prior if v is not None]
    reported_idx = [j for j in range(latest_index + 1) if values[j] is not None]
    last_idx = reported_idx[-1] if reported_idx else None

    out = {
        "code": s["code"],
        "name": s["name"],
        "type": s["type"],
        "capacity": s["capacity"],
        "nights": values,
        "latest": latest,
        "baseline_dates": [prior_dates[0], prior_dates[-1]],
        "valid_prior": len(valid),
        "median": None,
        "change": None,
        "change_pct": None,
        "utilisation": None,
        "last_reported": nights[last_idx] if last_idx is not None else None,
        "last_value": values[last_idx] if last_idx is not None else None,
        "status": "",
        "signals": [],
        "tier": None,
    }
    sig = out["signals"]

    if latest is None:
        if last_idx is None:
            out["status"] = "no_reports"
            sig.append({
                "code": "no_reports",
                "text": f"No night report in the {len(nights)} nights from {_day(nights[0])} to {_day(latest_night)}.",
            })
            return out
        gap = (d0 - date.fromisoformat(nights[last_idx])).days
        out["status"] = "missing"
        sig.append({
            "code": "missing_latest",
            "text": f"No night report for {_day(latest_night)}. Last reported {_day(nights[last_idx])}: "
                    f"{values[last_idx]} people ({gap} night{'s' if gap != 1 else ''} earlier).",
        })
        if gap <= RULES["recent_nights"]:
            out["tier"] = 3
        return out

    out["status"] = "reported"
    cap = s["capacity"]
    if cap > 0:
        out["utilisation"] = round(latest / cap, 3)
        if latest > cap:
            sig.append({
                "code": "over_capacity", "tier": 1, "weight": latest - cap,
                "text": f"Reported {latest} people on {_day(latest_night)}, {latest - cap} above the listed capacity of {cap}.",
            })
        elif latest >= RULES["near_capacity"] * cap:
            sig.append({
                "code": "near_capacity", "tier": 2, "weight": 0,
                "text": f"Reported {latest} people on {_day(latest_night)}, {round(100 * latest / cap)}% of the listed capacity of {cap}.",
            })
    else:
        sig.append({
            "code": "capacity_unlisted",
            "text": f"Capacity requires verification: the source lists {cap}, which is kept as published. Attendance is not compared with it.",
        })

    if len(valid) < RULES["min_valid_nights"]:
        sig.append({
            "code": "insufficient_history",
            "text": f"Only {len(valid)} valid night report{'s' if len(valid) != 1 else ''} between "
                    f"{_day(prior_dates[0])} and {_day(prior_dates[-1])}; change not calculated.",
        })
    else:
        med = median(valid)
        change = latest - med
        out["median"] = med
        out["change"] = change
        out["change_pct"] = round(change / med, 3) if med > 0 else None
        basis = f"the prior seven-night median of {_fmt(med)} ({len(valid)} valid nights, {_day(prior_dates[0])}–{_day(prior_dates[-1])})"
        pct = f" (+{round(100 * change / med)}%)" if med > 0 else ""
        if change >= threshold(med, RULES["sharp_abs"], RULES["sharp_rel"]):
            sig.append({"code": "sharp_rise", "tier": 1, "weight": change,
                        "text": f"Attendance rose by {_fmt(change)}{pct} compared with {basis}."})
        elif change >= threshold(med, RULES["rise_abs"], RULES["rise_rel"]):
            sig.append({"code": "rise", "tier": 2, "weight": change,
                        "text": f"Attendance rose by {_fmt(change)}{pct} compared with {basis}."})
        elif change <= -threshold(med, RULES["rise_abs"], RULES["rise_rel"]):
            sig.append({"code": "fall",
                        "text": f"Attendance fell by {_fmt(-change)} compared with {basis}."})
        else:
            sig.append({"code": "steady",
                        "text": f"Attendance is within the usual range of {basis}."})

    tiers = [x["tier"] for x in sig if x.get("tier")]
    out["tier"] = min(tiers) if tiers else None
    return out


def _sort_key(x):
    """Tier, then number of signals in that tier, then additional people, then larger shelter, then code."""
    top = [s for s in x["signals"] if s.get("tier") == x["tier"]]
    weight = max((s.get("weight", 0) for s in top), default=0)
    return (x["tier"], -len(top), -weight, -(x["latest"] if x["latest"] is not None else x["last_value"] or 0), x["code"])


def analyse(snapshot):
    """Whole-report analysis. Returns per-shelter rows and the ranked follow-up list."""
    nights = snapshot["nights"]
    latest_index = nights.index(snapshot["latest_night"])
    rows = [analyse_shelter(s, nights, latest_index) for s in snapshot["shelters"]]
    ranked = sorted((r for r in rows if r["tier"] in (1, 2)), key=_sort_key)
    # Most recently active first, then the larger last-known attendance, then code.
    missing = sorted(
        (r for r in rows if r["status"] == "missing"),
        key=lambda r: (-date.fromisoformat(r["last_reported"]).toordinal(), -(r["last_value"] or 0), r["code"]),
    )
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    reported = [r for r in rows if r["status"] == "reported"]
    per = snapshot["per_night"]
    prior_reported = [per["reported"][j] for j in range(max(0, latest_index - 7), latest_index)]
    return {
        "latest_night": snapshot["latest_night"],
        "nights": nights,
        "rows": rows,
        "follow_up": [r["code"] for r in ranked],
        "missing": [r["code"] for r in missing],
        "counts": {
            "shelters": len(rows),
            "reported": len(reported),
            "missing": sum(r["status"] == "missing" for r in rows),
            "no_reports": sum(r["status"] == "no_reports" for r in rows),
            "tier1": sum(r["tier"] == 1 for r in rows),
            "tier2": sum(r["tier"] == 2 for r in rows),
            "tier3": sum(r["tier"] == 3 for r in rows),
            "over_capacity": sum(any(s["code"] == "over_capacity" for s in r["signals"]) for r in rows),
            "insufficient_history": sum(any(s["code"] == "insufficient_history" for s in r["signals"]) for r in rows),
            "reported_attendance": sum(r["latest"] for r in reported),
            "reported_capacity": sum(r["capacity"] for r in reported),
            "typical_reports": median(prior_reported) if prior_reported else None,
        },
        "rules": RULES,
        "tiers": TIERS,
        "action": ACTION,
    }
