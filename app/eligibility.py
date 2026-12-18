"""Phase 5B.1: ONE eligibility check for every way a volunteer can come to carry a pickup. DERIVED from the same frozen snapshot
the allocation uses; it writes nothing.

Phase 5B applied journey feasibility (distance, deadlines, shift end, vehicle) only to a volunteer's own claim. A Duty Officer's
assignment went straight to the board, which knows stock, demand, capacity and availability but not geography, so an officer
could assign a journey that provably could not meet its deadline. Every route into a reservation now goes through `judge`:

    volunteer claim  ->  Routes.gate  ->  judge  ->  board command
    officer assign   ->  Routes.gate  ->  judge  ->  board command
    reallocation approved by an officer, journey (multi-stop) assignment: the same gate

What the check can say
  refuse        a rule that is known to be broken (a deadline that cannot be met on the route, a distance beyond the volunteer's
                limit, a vehicle that cannot carry the load, an inactive account, an unavailable supplier). Nobody can override
                this, an officer included. Inventory, custody and capacity are enforced again inside the board transaction.
  verify        a fact that is missing (no travel time, no confirmed starting point, an expired location). A volunteer's own claim
                proceeds, as in Phase 5B, because they confirm their own journey. An officer's assignment needs a documented
                manual verification: confirmed:true and a reason of at least MIN_REASON characters. It is written to the audit
                log and to the delivery record.
  allow         nothing is known to be wrong.

Nothing slow runs inside the board transaction. The verdict carries a `stamp` of the record revisions it was based on; the
board command compares those few values inside its read-modify-write and refuses if any moved (`gate_stale`), so the check
is effectively re-validated at the moment of commit without routing there.
"""

import access
import multistop
import routing

GATE_CODES = {"distance_exceeds", "collection_deadline", "delivery_deadline", "shift_too_short", "vehicle_unsuitable", "route_blocked",
              "account_inactive", "supplier_unavailable"}
MIN_REASON = 10
MAX_REASON = 160

# What a volunteer is told about a pickup they do not hold. The eligibility engine's own `detail` text carries exact distances,
# arrival times, opening hours and stock figures; any of those would help locate or describe the hidden collection point.
VOLUNTEER_REASON = {
    "distance_exceeds": "The journey is longer than the travel distance you set for this shift.",
    "collection_deadline": "You could not reach the collection point and finish loading before the collection deadline.",
    "delivery_deadline": "You could not complete the delivery before the delivery deadline.",
    "shift_too_short": "The journey would end after your shift does.",
    "route_blocked": "Part of the route is marked as unavailable.",
}


def volunteer_reasons(reasons):
    return " ".join(VOLUNTEER_REASON.get(r["code"], r["label"] + ".") for r in reasons)


def manual_check(value):
    """(record, error) for an officer's manual verification. The record is what is stored."""
    if not isinstance(value, dict) or value.get("confirmed") is not True:
        return None, "Tick the confirmation that you have checked this journey yourself."
    reason = value.get("reason")
    if not isinstance(reason, str) or len(" ".join(reason.split())) < MIN_REASON:
        return None, f"Describe how you verified the journey (at least {MIN_REASON} characters)."
    return {"confirmed": True, "reason": " ".join(reason.split())[:MAX_REASON]}, None


def stamp_of(doc, pid, code):
    """The few record revisions a verdict rests on. Pure data, so it can be compared inside the board transaction."""
    p = (doc.get("pickups") or {}).get(pid) or {}
    return {"pickup_rev": p.get("rev", 0), "driver": ((doc.get("volunteers") or {}).get(code) or {}).get("reported"),
            "hub": ((doc.get("hubs") or {}).get(p.get("hub")) or {}).get("reported"),
            "site": ((doc.get("sites") or {}).get(p.get("site")) or {}).get("reported")}


def judge(snap, doc, cmd, provider, model, officer):
    """Verdict for one (pickup, volunteer) proposal.

    {"ok": bool, "refusal": text|None, "reason": code|None, "manual": record|None, "stamp": {...}|None, "evaluation": e|None}"""
    pid, driver = cmd.get("pickup"), cmd.get("driver")
    out = {"ok": True, "refusal": None, "reason": None, "manual": None, "stamp": None, "evaluation": None}
    if not isinstance(pid, str) or not isinstance(driver, str):
        return out
    code = access.key_of(driver)
    if pid not in snap["pickups"] or code not in snap["volunteers"]:
        return out  # the board's own checks give the right message for these
    e = routing.evaluate(snap, pid, code, provider, model)
    out["evaluation"] = e
    hard = [r for r in e["reasons"] if r["code"] in GATE_CODES]
    if hard:
        text = ("; ".join(r["detail"] for r in hard) + " ") if officer else volunteer_reasons(hard) + " "
        lead = "This assignment cannot be completed as things stand: " if officer else "This pickup cannot be completed as things stand: "
        out.update(ok=False, reason="journey_infeasible", refusal=lead + text + "Nothing was reserved.")
        return out
    if officer and e["verify"]:
        manual, err = manual_check(cmd.get("manual_verification"))
        if manual is None:
            need = "; ".join(r["label"] for r in e["verify"])
            out.update(ok=False, reason="manual_verification_required",
                       refusal=f"The journey cannot be confirmed from the recorded information ({need}). Verify it yourself, then assign with a manual verification. {err} Nothing was reserved.")
            return out
        out["manual"] = {**manual, "unverified": [r["code"] for r in e["verify"]]}
    out["stamp"] = stamp_of(doc, pid, code)
    return out


def judge_journey(snap, doc, cmd, provider, model, officer):
    """Verdict for a multi-stop proposal: one volunteer, several pickups from ONE collection point, delivered in the order given. The exact
    timeline of that order is checked (collection before delivery, every shelter deadline, the shift, the distance limit, the combined load)."""
    out = {"ok": True, "refusal": None, "reason": None, "manual": None, "stamp": None, "stamps": None, "evaluation": None}
    pids, driver = cmd.get("pickups"), cmd.get("driver")
    if not (isinstance(driver, str) and isinstance(pids, list) and 2 <= len(pids) <= multistop.MAX_STOPS and all(isinstance(x, str) for x in pids)
            and len(set(pids)) == len(pids)):
        return out  # the board's own checks give the right message
    code = access.key_of(driver)
    if code not in snap["volunteers"] or any(p not in snap["pickups"] for p in pids):
        return out
    if len({snap["pickups"][p]["hub"] for p in pids}) != 1:
        return out
    t = multistop.timeline(snap, code, list(pids), list(pids), provider, model)
    out["evaluation"] = t
    hard = [r for r in t["reasons"] if r["code"] in GATE_CODES]
    if hard:
        text = ("; ".join(r["detail"] for r in hard) + " ") if officer else volunteer_reasons(hard) + " "
        lead = "This trip cannot be completed as things stand: "
        out.update(ok=False, reason="journey_infeasible", refusal=lead + text + "Nothing was reserved.")
        return out
    if officer and t["verify"]:
        manual, err = manual_check(cmd.get("manual_verification"))
        if manual is None:
            need = "; ".join(r["label"] for r in t["verify"])
            out.update(ok=False, reason="manual_verification_required",
                       refusal=f"The trip cannot be confirmed from the recorded information ({need}). Verify it yourself, then assign with a manual verification. {err} Nothing was reserved.")
            return out
        out["manual"] = {**manual, "unverified": [r["code"] for r in t["verify"]]}
    out["stamps"] = {p: stamp_of(doc, p, code) for p in pids}
    return out
