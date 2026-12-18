"""Phase 5B.2: the explicit approval and verification rules.

Every rule is a plain function of plain facts. Nothing here reads a database, the clock (it is passed in), the network or any model, so
each rule can be tested on its own and an officer can read exactly why a decision was made.

A rule returns a pass or a fail and a sentence. There are no scores that are presented as probabilities: a decision is the combination of
rule outcomes below, and the evaluation reports "n of m rules passed", never a confidence percentage.

How the rules combine (see `decide`)
    a rule that fails with `on_fail` = reject      -> the record is rejected after validation
                                       duplicate   -> it is a duplicate of something already held
                                       flag        -> it looks inconsistent or unusual: an officer reviews it
                                       pending     -> a fact cannot be established automatically: an officer verifies it
                                       info        -> recorded as a risk indicator, never blocks
    when nothing blocks, the record is auto-approved. The order of precedence is reject > duplicate > flag > pending.

Nothing here approves anything by itself. The caller applies a decision through the same commands an officer uses.
"""

import re
from datetime import datetime, timedelta

KINDS = ("supplier_registration", "volunteer_registration", "shelter_request", "citizen_report", "inventory_update", "delivery_confirmation")
KIND_LABEL = {
    "supplier_registration": "Supplier registration", "volunteer_registration": "Volunteer registration",
    "shelter_request": "Shelter blanket request", "citizen_report": "Citizen report",
    "inventory_update": "Supplier inventory update", "delivery_confirmation": "Delivery confirmation",
}
DECISIONS = ("auto_approved", "pending_verification", "flagged", "rejected", "duplicate", "escalated")
DECISION_LABEL = {
    "auto_approved": "Automatically approved", "pending_verification": "Pending verification", "flagged": "Flagged for review",
    "rejected": "Rejected after validation", "duplicate": "Duplicate", "escalated": "Urgent escalation",
}
ON_FAIL = ("reject", "duplicate", "flag", "pending", "info")
PRECEDENCE = ("reject", "duplicate", "flag", "pending")
DECISION_FOR = {"reject": "rejected", "duplicate": "duplicate", "flag": "flagged", "pending": "pending_verification"}

# Policy parameters. Each is a number a Duty Officer can read in docs/verification-rules.md; none is learned from data.
VOLUNTEER_AUTO_MAX_CAPACITY = 60      # a declared carrying capacity above this needs an officer's check before activation
VOLUNTEER_CAPACITY_SLACK = 2.0        # declared capacity may be up to this many times the typical maximum of the vehicle
REQUEST_AUTO_MAX_QTY = 500            # a requested quantity above this is always confirmed by an officer
REQUEST_PER_PERSON_MAX = 3            # blankets per person beyond which a request is flagged (a plausibility check, never a calculation)
REQUEST_MIN_LEAD_MIN = 30             # needed-by must be at least this far ahead for a delivery to be organised
REQUEST_MAX_LEAD_DAYS = 7
REQUEST_REPEAT_HOURS = 24             # a request for at least what a shelter received this recently is a possible repeat
STOCK_SANITY_MAX = 50_000             # one count above this is held for an officer
STOCK_JUMP_FACTOR = 3.0               # a count at least this many times the previous one ...
STOCK_JUMP_MIN_ABS = 100              # ... and at least this many blankets higher is held for review
STOCK_CONFLICT_MINUTES = 30           # two counts of one collection point this close together ...
STOCK_CONFLICT_RATIO = 0.20           # ... that differ by more than this share of the larger one are in conflict
STOCK_DUPLICATE_MINUTES = 10          # the same count, with the same expiry, within this time is a duplicate submission
STOCK_FIRST_COUNT_MAX = 1000          # the first count of a new collection point above this is held
REPORT_NEAR_SHELTER_KM = 1.5
REPORT_DUPLICATE_HOURS = 48
OTP_MAX_ATTEMPTS = 5

ORG_WORDS = re.compile(r"\b(trust|foundation|society|ngo|ltd|limited|pvt|private|llp|association|charitable|samiti|sangh|mission|seva)\b", re.I)
PLACEHOLDER = {"test", "testing", "demo", "abc", "xyz", "na", "none", "null", "asdf", "qwerty", "sample", "example", "organisation", "organization", "supplier"}


# ------------------------------------------------------------------ building blocks
def rule(rid, name, label, passed, detail, on_fail="pending"):
    assert on_fail in ON_FAIL, on_fail
    return {"id": rid, "name": name, "label": label, "passed": bool(passed), "detail": detail, "on_fail": on_fail}


def decide(rules, urgent=False, escalate=False):
    failed = [r for r in rules if not r["passed"] and r["on_fail"] != "info"]
    decision = "auto_approved"
    for level in PRECEDENCE:
        if any(r["on_fail"] == level for r in failed):
            decision = DECISION_FOR[level]
            break
    if urgent and escalate and decision not in ("auto_approved", "rejected", "duplicate"):   # a held duplicate stays labelled as one; its task is still urgent
        return "escalated"
    return decision


def norm(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).split())


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def finish(kind, record_id, rules, now, *, subject="", urgent=False, escalate=False, risks=None, validation=None, eligibility=None,
           next_action=None, extra=None):
    """Assemble the evaluation: every field the specification asks for, derived from the rule outcomes alone."""
    decision = decide(rules, urgent, escalate)
    failed = [r for r in rules if not r["passed"]]
    blocking = [r for r in failed if r["on_fail"] != "info"]
    passed = sum(1 for r in rules if r["passed"])
    risk = list(risks or [])
    for r in failed:
        risk.append({"code": r["id"], "severity": {"reject": "high", "duplicate": "medium", "flag": "medium", "pending": "low", "info": "info"}[r["on_fail"]],
                     "text": r["detail"]})
    if validation is None:
        validation = "invalid" if any(r["on_fail"] == "reject" and not r["passed"] for r in rules) else "valid"
    if eligibility is None:
        eligibility = ("eligible" if decision == "auto_approved" else "not_eligible" if decision in ("rejected", "duplicate")
                       else "unverifiable")
    out = {
        "kind": kind, "record_id": record_id, "subject": subject, "time": _iso(now),
        "validation": validation, "eligibility": eligibility, "risks": risk, "rules": rules,
        "rule_outcome": f"{passed} of {len(rules)} rules passed", "decision": decision, "urgent": bool(urgent),
        "explanation": explain(kind, decision, rules, blocking),
        "next_action": next_action or default_next(kind, decision, blocking),
    }
    out["extra"] = dict(extra or {})
    return out


def explain(kind, decision, rules, blocking):
    ok = [r for r in rules if r["passed"]]
    lines = []
    if decision == "auto_approved":
        lines.append(f"All {len(rules)} rules passed, so this was approved automatically. Each rule is a pass or a fail; no probability is calculated.")
        lines += [f"✓ {r['label']}: {r['detail']}" for r in ok]
        return lines
    lines.append({"pending_verification": "An officer must verify this: at least one fact cannot be established automatically.",
                  "flagged": "Flagged for an officer's review: something is inconsistent or unusual.",
                  "rejected": "Rejected after validation: it cannot be accepted as submitted.",
                  "duplicate": "Held as a probable duplicate: nothing was discarded and an officer decides.",
                  "escalated": "Escalated as urgent: it is shown at the top of the officer's list and was not rejected."}[decision])
    lines += [f"✗ {r['label']}: {r['detail']}" for r in blocking]
    lines += [f"✓ {r['label']}" for r in ok]
    return lines


def default_next(kind, decision, blocking):
    if decision == "auto_approved":
        return {"supplier_registration": "None. The supplier can sign in and report stock.", "volunteer_registration": "None. The volunteer can sign in and register a shift.",
                "shelter_request": "None. The requirement is on the board and dispatch can plan it.", "inventory_update": "None. The count is published as supplier-reported stock.",
                "delivery_confirmation": "None. The ledger was updated."}.get(kind, "None.")
    first = blocking[0]["detail"] if blocking else ""
    return {
        "supplier_registration": "Duty Officer: verify the organisation independently (registration proof), then issue an enrolment code or approve the account.",
        "volunteer_registration": "Duty Officer: review the registration and approve or reject it. The volunteer may also complete contact verification.",
        "shelter_request": "Duty Officer: contact the shelter through its official channel, then verify the quantity or reject the request.",
        "citizen_report": "Duty Officer: review this unverified lead. Nothing is dispatched until a shelter or other authorised party confirms demand.",
        "inventory_update": "Duty Officer: confirm the count with the supplier before it is used for planning.",
        "delivery_confirmation": "Duty Officer: review the confirmation and resolve it.",
    }[kind] + (f" ({first})" if first and kind == "inventory_update" else "")


# ------------------------------------------------------------------ 1. supplier registration
def supplier_rules(f, now):
    """f: name, code, org_type, area, duplicates [{id, why}], enrolment {state, org_name}.
    enrolment.state: none | valid | invalid | expired | used | org_revoked."""
    rules = []
    missing = [k for k in ("name", "code", "org_type", "area") if not f.get(k)]
    rules.append(rule("S1", "required_fields", "Required fields present", not missing,
                      "Organisation name, code, type and collection area are all present." if not missing else "Missing: " + ", ".join(missing) + ".", "reject"))
    dups = f.get("duplicates") or []
    rules.append(rule("S2", "no_duplicate_registration", "No duplicate registration", not dups,
                      "No other account uses this organisation name or code." if not dups else "; ".join(d["why"] for d in dups[:3]), "duplicate"))
    name = str(f.get("name") or "")
    tokens = norm(name).split()
    low_info = not tokens or all(t in PLACEHOLDER for t in tokens) or sum(c.isalpha() for c in name) < 3
    rules.append(rule("S3", "organisation_information", "Organisation information is valid", not low_info,
                      "The name and collection area are plausible organisation details." if not low_info
                      else "The organisation name carries no identifying information.", "flag"))
    issues = []
    if f.get("org_type") == "individual" and ORG_WORDS.search(name):
        issues.append("registered as an individual but the name reads like an organisation")
    if norm(name) and norm(name) == norm(f.get("area")):
        issues.append("the organisation name is identical to its collection area")
    en = f.get("enrolment") or {"state": "none"}
    if en["state"] == "valid" and en.get("org_name") and norm(en["org_name"]) != norm(name):
        issues.append(f"the declared name differs from the verified organisation \"{en['org_name']}\"")
    rules.append(rule("S4", "consistent_record", "The record is consistent", not issues,
                      "The type, name, area and enrolment agree." if not issues else "Inconsistent: " + "; ".join(issues) + ".", "flag"))
    state = en["state"]
    detail = {
        "valid": f"The enrolment code from a Duty Officer is valid and belongs to the independently verified organisation \"{en.get('org_name', '')}\".",
        "none": "No enrolment code was supplied. A matching or self-declared organisation name is not proof, so this organisation is not independently verified.",
        "invalid": "The enrolment code is not recognised.",
        "expired": "The enrolment code has expired.",
        "used": "The enrolment code was already used.",
        "org_revoked": "The organisation's verification was withdrawn by a Duty Officer.",
    }[state]
    rules.append(rule("S5", "verified_organisation", "Linked to an independently verified organisation", state == "valid", detail, "pending"))
    return rules


# ------------------------------------------------------------------ 2. volunteer registration
def volunteer_rules(f, now):
    """f: name, area, vehicle, capacity, availability, typical (min, max) for the vehicle, contact {verified, available, channel},
    duplicates [{id, why}], blocked [{status, why}]."""
    rules = []
    missing = [k for k in ("name", "area", "vehicle", "availability") if not f.get(k)] + ([] if type(f.get("capacity")) is int and f["capacity"] >= 1 else ["capacity"])
    rules.append(rule("V1", "valid_registration", "Registration information is valid", not missing,
                      "Name, service area, vehicle, capacity and availability are all valid." if not missing else "Missing or invalid: " + ", ".join(missing) + ".", "reject"))
    c = f.get("contact") or {}
    if c.get("verified"):
        det = f"The {c.get('channel', 'email')} address was confirmed with a one-time code."
    elif c.get("available"):
        det = f"The one-time code sent to the {c.get('channel', 'email')} address has not been entered yet."
    else:
        det = "No contact-verification channel is configured on this installation, so the contact details cannot be confirmed automatically."
    rules.append(rule("V2", "contact_verified", "Contact verification completed", bool(c.get("verified")), det, "pending"))
    dups = f.get("duplicates") or []
    rules.append(rule("V3", "no_duplicate_identity", "No duplicate identity", not dups,
                      "No other account matches this name, code or email address." if not dups else "; ".join(d["why"] for d in dups[:3]), "duplicate"))
    blocked = f.get("blocked") or []
    rules.append(rule("V4", "not_suspended", "No suspended or rejected identity", not blocked,
                      "No suspended or rejected account matches." if not blocked else "; ".join(b["why"] for b in blocked[:3]), "flag"))
    cap, lo_hi = f.get("capacity"), f.get("typical") or (1, 100000)
    cap_ok = type(cap) is int and 1 <= cap <= lo_hi[1] * VOLUNTEER_CAPACITY_SLACK
    rules.append(rule("V5", "capacity_plausible", "Capacity matches the vehicle", cap_ok,
                      f"Declared capacity {cap} is within what a {f.get('vehicle_label') or f.get('vehicle')} typically carries." if cap_ok
                      else f"Declared capacity {cap} is more than {VOLUNTEER_CAPACITY_SLACK:g} times the typical maximum ({lo_hi[1]}) for this vehicle.", "flag"))
    within = type(cap) is int and cap <= VOLUNTEER_AUTO_MAX_CAPACITY
    rules.append(rule("V6", "eligibility_tier", "Eligible for self-service activation", within,
                      f"Capacity {cap} is within the self-service limit of {VOLUNTEER_AUTO_MAX_CAPACITY} blankets." if within
                      else f"Carrying more than {VOLUNTEER_AUTO_MAX_CAPACITY} blankets at a time needs an officer to confirm the volunteer first.", "pending"))
    return rules


# ------------------------------------------------------------------ 3. shelter blanket requests
def request_rules(f, now):
    """f: ref, source, invite {valid, code, created_by}, code, code_checked, name, official_name, area, people, usable, incoming,
    requested, urgency, needed_by (iso), duplicates [{ref, why}], board {outstanding, reserved, in_transit}, prior [{ref, delivered, hours}]."""
    rules = []
    bad = [k for k in ("requested", "name", "area") if not f.get(k)]
    rules.append(rule("R1", "required_fields", "Required fields are valid", not bad and type(f.get("requested")) is int and f["requested"] >= 1,
                      "The request was validated when it was submitted." if not bad else "Missing: " + ", ".join(bad) + ".", "reject"))
    code = str(f.get("code") or "")
    official = bool(f.get("code_checked")) and bool(code)
    same = official and (not f.get("official_name") or norm(f["official_name"]) == norm(f.get("name")))
    rules.append(rule("R2", "official_shelter", "Official shelter code and identity", official and same,
                      f"Code {code} is in the DUSIB directory as \"{f.get('official_name') or f.get('name')}\"." if official and same
                      else "The request does not carry an official DUSIB shelter code." if not code else f"Code {code} was not confirmed against the DUSIB directory." if not official
                      else "The shelter name differs from the DUSIB record.", "pending"))
    inv = f.get("invite") or {}
    channel_ok = f.get("source") == "shelter_link" and bool(inv.get("valid")) and str(inv.get("code")) == code and bool(code)
    rules.append(rule("R3", "authorised_requester", "Requester is authorised", channel_ok,
                      "Submitted through a single-use link that a Duty Officer issued to this shelter, which is an independently verified channel." if channel_ok
                      else "Submitted through the public form. Nothing proves who the requester is, so an officer must contact the shelter through its official channel.", "pending"))
    dups = f.get("duplicates") or []
    rules.append(rule("R4", "no_duplicate_request", "No duplicate request", not dups,
                      "No similar open request exists." if not dups else "; ".join(d["why"] for d in dups[:3]), "duplicate"))
    prior = [p for p in (f.get("prior") or []) if p["delivered"] > 0 and p["hours"] <= REQUEST_REPEAT_HOURS and (f.get("requested") or 0) >= p["delivered"]]
    rules.append(rule("R5", "previously_fulfilled", "Not a repeat of a recent delivery", not prior,
                      "No delivery to this shelter in the last %d hours is repeated by this request." % REQUEST_REPEAT_HOURS if not prior
                      else f"{prior[0]['delivered']} blankets were delivered {prior[0]['hours']:.0f} hours ago (request {prior[0]['ref']}); this asks for at least as many again.", "pending"))
    b = f.get("board") or {}
    clash = (b.get("outstanding") or 0) > 0 or (b.get("reserved") or 0) > 0 or (b.get("in_transit") or 0) > 0
    rules.append(rule("R6", "existing_reservations", "No existing requirement or reservation", not clash,
                      "The board holds no outstanding requirement, reservation or load in transit for this shelter." if not clash
                      else f"The board already records {b.get('outstanding') or 0} outstanding, {b.get('reserved') or 0} reserved and {b.get('in_transit') or 0} in transit for this shelter. "
                           "An officer must decide whether this replaces or adds to it.", "pending"))
    try:
        lead = (datetime.fromisoformat(f["needed_by"]) - now).total_seconds() / 60
    except (KeyError, TypeError, ValueError):
        lead = None
    ok_lead = lead is not None and REQUEST_MIN_LEAD_MIN <= lead <= REQUEST_MAX_LEAD_DAYS * 1440
    rules.append(rule("R7", "expiry", "Needed-by time is workable", ok_lead,
                      f"Needed in {lead / 60:.1f} hours, which can be planned." if ok_lead and lead is not None
                      else "The needed-by time is missing or invalid." if lead is None
                      else f"Needed in {lead:.0f} minutes, too soon to organise." if lead < REQUEST_MIN_LEAD_MIN
                      else f"Needed more than {REQUEST_MAX_LEAD_DAYS} days ahead; confirm closer to the date.", "pending"))
    q, people = f.get("requested") or 0, f.get("people") or 0
    inconsistent = []
    if people and q > people * REQUEST_PER_PERSON_MAX:
        inconsistent.append(f"{q} blankets for {people} people is more than {REQUEST_PER_PERSON_MAX} per person")
    if people and (f.get("usable") or 0) >= people * REQUEST_PER_PERSON_MAX:
        inconsistent.append("the shelter already reports enough usable blankets")
    big = q > REQUEST_AUTO_MAX_QTY
    rules.append(rule("R8", "quantity_consistency", "Quantity is consistent", not inconsistent and not big,
                      f"{q} blankets as stated by the requester (never calculated from occupancy) is plausible for {people} people." if not inconsistent and not big
                      else ("Inconsistent: " + "; ".join(inconsistent) + ".") if inconsistent else f"{q} is above the automatic limit of {REQUEST_AUTO_MAX_QTY}; an officer confirms large requests.", "flag" if inconsistent else "pending"))
    return rules


def request_is_urgent(f):
    return f.get("urgency") in ("high", "critical")


# ------------------------------------------------------------------ 4. citizen reports
URGENCY_WORDS = ("child", "children", "infant", "baby", "elderly", "old man", "old woman", "injured", "sick", "unwell", "pregnant", "cold", "freezing", "shivering")
EXPOSED = ("pavement", "transport", "bridge", "park")
LEVELS = (("critical", 5), ("high", 3), ("normal", 1), ("low", 0))


def report_urgency(f, now):
    """Transparent points. Returns {level, points, total}. A person can add the points up and get the same level."""
    pts = []
    n = f.get("people") or 0
    if n >= 10:
        pts.append(("people", 2, f"{n} people reported (10 or more)"))
    elif n >= 5:
        pts.append(("people", 1, f"{n} people reported (5 to 9)"))
    if f.get("assistance") in ("blankets", "both"):
        pts.append(("assistance", 1, "blankets are needed"))
    elif f.get("assistance") == "shelter":
        pts.append(("assistance", 1, "shelter assistance is needed"))
    seen = f.get("observed_at")
    try:
        t = datetime.fromisoformat(seen)
        age = (now - t).total_seconds() / 3600
        if 0 <= age <= 3:
            pts.append(("recent", 1, "seen within the last 3 hours"))
        if t.hour >= 20 or t.hour < 7:
            pts.append(("night", 1, "seen between 20:00 and 07:00"))
    except (TypeError, ValueError):
        pass
    if f.get("location_type") in EXPOSED:
        pts.append(("exposed", 1, "outdoors in an exposed place"))
    text = norm(f.get("notes"))
    hits = [w for w in URGENCY_WORDS if re.search(r"\b" + re.escape(w) + r"\b", text)]
    if hits:
        pts.append(("vulnerable", min(len(hits), 2), "the notes mention " + ", ".join(hits[:3])))
    total = sum(p[1] for p in pts)
    level = next(name for name, floor in LEVELS if total >= floor)
    return {"level": level, "total": total, "points": [{"rule": a, "points": b, "why": c} for a, b, c in pts]}


def report_rules(f, now):
    """f: ref, area, landmark, people, assistance, location_type, observed_at, notes, duplicates [{ref, why}], locality {name, source}|None,
    shelters [{code, name, km}]. A report is never demand: its decision is at best 'pending verification'."""
    rules = []
    rules.append(rule("C1", "valid_submission", "Submission is valid", True, "The report passed field validation (area, landmark, number of people, assistance, time).", "reject"))
    dups = f.get("duplicates") or []
    rules.append(rule("C2", "possible_duplicate", "Not a duplicate of another report", not dups,
                      "No other report from the same area and landmark in the last %d hours." % REPORT_DUPLICATE_HOURS if not dups else "; ".join(d["why"] for d in dups[:3]), "duplicate"))
    loc = f.get("locality")
    rules.append(rule("C3", "location_identified", "Location identified", bool(loc),
                      f"Area matched to {loc['name']} ({loc['source']})." if loc else "The area could not be matched to a known Delhi locality; an officer must locate it.", "info"))
    sh = f.get("shelters") or []
    rules.append(rule("C4", "nearby_shelter", "A known shelter is nearby", bool(sh),
                      f"{len(sh)} known shelter(s) within {REPORT_NEAR_SHELTER_KM:g} km, nearest {sh[0]['name']} ({sh[0]['km']:.1f} km)." if sh
                      else "No known shelter was matched near this place.", "info"))
    # A citizen report is an unverified lead. This rule is always failing on purpose: it can never become blanket demand by itself.
    rules.append(rule("C5", "demand_not_established", "Demand established by an authorised party", False,
                      "A citizen report is a lead, never blanket demand. It needs verification by a shelter or other authorised party.", "pending"))
    return rules


# ------------------------------------------------------------------ 5. supplier inventory updates
def inventory_rules(f, now):
    """f: hub, qty, prev (int|None), until, history [{qty, time, until, by}] newest first, committed, first_count (bool)."""
    rules = []
    qty = f.get("qty")
    ok_qty = type(qty) is int and 0 <= qty
    rules.append(rule("I1", "valid_quantity", "Quantity is a non-negative whole number", ok_qty,
                      f"{qty} blankets." if ok_qty else "The quantity must be a whole number of blankets, zero or more. Nothing can be negative.", "reject"))
    hist = f.get("history") or []
    dup = None
    if ok_qty and hist:
        last = hist[0]
        try:
            gap = (now - datetime.fromisoformat(last["time"])).total_seconds() / 60
        except (KeyError, TypeError, ValueError):
            gap = 1e9
        if last["qty"] == qty and last.get("until") == f.get("until") and gap <= STOCK_DUPLICATE_MINUTES:
            dup = f"The same count of {qty} with the same expiry was recorded {gap:.0f} minutes ago."
    rules.append(rule("I2", "no_duplicate_submission", "Not a duplicate submission", dup is None, dup or "No identical count was recorded in the last %d minutes." % STOCK_DUPLICATE_MINUTES, "duplicate"))
    conflict = None
    if ok_qty and hist:
        last = hist[0]
        try:
            gap = (now - datetime.fromisoformat(last["time"])).total_seconds() / 60
        except (KeyError, TypeError, ValueError):
            gap = 1e9
        big = max(last["qty"], qty)
        if gap <= STOCK_CONFLICT_MINUTES and big and abs(last["qty"] - qty) / big > STOCK_CONFLICT_RATIO and last["qty"] != qty:
            conflict = f"A count of {last['qty']} was recorded {gap:.0f} minutes ago; this count of {qty} differs by more than {STOCK_CONFLICT_RATIO:.0%}."
    rules.append(rule("I3", "no_conflicting_recount", "No conflicting recount", conflict is None, conflict or "No other count of this collection point was recorded in the last %d minutes that disagrees." % STOCK_CONFLICT_MINUTES, "flag"))
    prev = f.get("prev")
    sus = []
    if ok_qty:
        if qty > STOCK_SANITY_MAX:
            sus.append(f"{qty} is above the sanity limit of {STOCK_SANITY_MAX}")
        if prev is not None and prev > 0 and qty >= prev * STOCK_JUMP_FACTOR and qty - prev >= STOCK_JUMP_MIN_ABS:
            sus.append(f"the count rose from {prev} to {qty} (at least {STOCK_JUMP_FACTOR:g} times and {STOCK_JUMP_MIN_ABS} more)")
        if prev is None and qty > STOCK_FIRST_COUNT_MAX:
            sus.append(f"the first count of a new collection point is {qty}, above {STOCK_FIRST_COUNT_MAX}")
        if qty == 0 and (f.get("committed") or 0) > 0:
            sus.append(f"a count of zero while {f['committed']} blankets are reserved there")
    rules.append(rule("I4", "no_suspicious_change", "The change is not suspicious", not sus,
                      "The count is within the usual range for this collection point." if not sus else "Unusual: " + "; ".join(sus) + ".", "flag"))
    return rules


# ------------------------------------------------------------------ 6. delivery confirmations
STAGE_LABEL = {"handover": "Supplier handover", "collection": "Volunteer collection", "receipt": "Shelter receipt", "return": "Return to the collection point"}


def delivery_rules(f, now):
    """f: stage, unit, token {state: ok|none|expired|locked|used|wrong}, attempts, qty, lo, hi, other {qty}|None, dispute (bool), party_ok (bool)."""
    rules = []
    t = (f.get("token") or {}).get("state", "none")
    det = {"ok": "The one-time code is valid, unexpired and unused.", "none": "No active code exists for this step.", "expired": "The one-time code has expired.",
           "locked": f"The code is locked after {OTP_MAX_ATTEMPTS} wrong attempts.", "used": "The one-time code was already used.", "wrong": "The code does not match."}[t]
    if f.get("stage") == "collection":  # the volunteer's own confirmation does not use a code: it is bound to their signed-in account
        rules.append(rule("D1", "party_authenticated", "Confirmed by the signed-in volunteer who holds the delivery", bool(f.get("party_ok")),
                          "The volunteer is signed in and the delivery is assigned to them." if f.get("party_ok") else "The delivery is not assigned to this account.", "reject"))
    else:
        rules.append(rule("D1", "one_time_code", "One-time code is valid", t == "ok", det, "reject" if t in ("expired", "used", "none") else "flag"))
    rules.append(rule("D2", "right_party", "Confirmed by the right party", bool(f.get("party_ok")),
                      "The confirming account is the one this step belongs to." if f.get("party_ok") else "This account is not a party to this step.", "reject"))
    lo, hi, q = f.get("lo", 1), f.get("hi"), f.get("qty")
    ok_q = type(q) is int and lo <= q <= (hi if hi is not None else 10 ** 9)
    rules.append(rule("D3", "quantity_within_bounds", "Quantity is within bounds", ok_q,
                      f"{q} blankets (allowed {lo} to {hi})." if ok_q else f"The quantity must be a whole number from {lo} to {hi}.", "reject"))
    other = f.get("other")
    agree = other is None or other.get("qty") == q
    rules.append(rule("D4", "parties_agree", "Both parties agree on the quantity", agree,
                      "The other party's confirmation agrees (or none is needed yet)." if agree else f"The other party confirmed {other.get('qty')}, this confirmation says {q}.", "flag"))
    rules.append(rule("D5", "no_open_dispute", "No open dispute", not f.get("dispute"),
                      "No dispute is open for this delivery." if not f.get("dispute") else "A dispute is open for this delivery; an officer must resolve it first.", "flag"))
    return rules
