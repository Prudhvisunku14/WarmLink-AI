"""Phase 5B.2 demonstration scenarios for the automated approval, verification and dispatch pipeline.

EVERYTHING HERE IS SIMULATED. These scenarios run only in Demo Mode, against the demonstration stores (demo/board.sqlite, demo/auth.sqlite,
demo/demand.sqlite, demo/approvals.sqlite). Nothing here can reach a live database: the server only offers them with --demo, the stores are the
guarded demonstration stores, and every evaluation they create carries the `simulated` flag.

They are not canned results. Each scenario drives the SAME code a real request would use (registration, the shelter invitation link, the
supplier count command, the dispatch planner, the claim command with its atomic gate, the one-time-code steps), so the outcome shown is what
the rules really decide on that input. When a scenario cannot be carried out on the current simulated world (for example no pickup can be
posted safely) it says so instead of pretending.

The accounts they create live only in the demonstration account store, use the reserved example domain, and have random passwords that are
never shown, so nobody can sign in as them.
"""

import secrets
from datetime import timedelta

import demand as dm
import demo
import plan
import service
from approvals import Refused
from auth import AuthError
from demo_seed import DEMO_DOMAIN, OFFICER, local

ORG_NAME = "Simulated Relief Foundation (Demo)"
PW_CHARS = secrets.token_urlsafe


def _entry(key, title, simulated_note, steps, evaluations, ok=True, extra=None):
    return {"key": key, "title": title, "simulated": True, "label": "SIMULATED", "ok": ok, "note": simulated_note, "steps": steps,
            "evaluations": evaluations, "time": plan.current().isoformat(timespec="seconds"), **(extra or {})}


def _ev(A, kind, record):
    ev = A.ap.current(kind, record)
    return None if not ev else {"id": ev["id"], "kind": kind, "decision": ev["decision"], "rule_outcome": ev["rule_outcome"], "subject": ev["subject"],
                                "explanation": ev["explanation"][:6], "next_action": ev["next_action"]}


def _email(tag, extra=""):
    return f"sim-{tag}{extra}@{DEMO_DOMAIN}"


def _password():
    return PW_CHARS(18) + "-Aa1"


def _org(A):
    row = next((o for o in A.ap.orgs() if o["name"] == ORG_NAME and o["status"] == "verified"), None)
    return row or A.ap.add_org(ORG_NAME, "ngo", "SIM/REG/0001", "Simulated registry check performed for Demo Mode. Not a real verification.", OFFICER.code)


def _supplier_body(tag, name, code=None):
    return {"email": _email(tag), "password": _password(), "org_name": name, "org_code": f"SIM-{tag.upper()}", "org_type": "ngo", "collection_area": "Karol Bagh",
            **({"enrolment_code": code} if code else {})}


def _volunteer_body(tag, email=None, name=None):
    return {"email": email or _email(tag), "password": _password(), "display_name": name or f"Sim Volunteer {tag.upper()}", "service_area": "Rohini",
            "vehicle_type": "two_wheeler", "capacity": 6, "availability": "flexible"}


def _ip():
    return "192.0.2." + str(secrets.randbelow(250) + 1)


# ------------------------------------------------------------------ scenarios
def s_auto_supplier(A, c, tag):
    org = _org(A)
    enrol = A.ap.create_enrolment(org["id"], OFFICER.code, "simulated scenario")
    body = _supplier_body(tag, org["name"], enrol["token"])
    made = A.auth.register("supplier", body, _ip())
    res = A.after_supplier_registration(made["id"], body)
    ev = _ev(A, "supplier_registration", made["id"])
    return _entry("auto_supplier", "Existing verified supplier is approved automatically",
                  "SIMULATED: the organisation is in the demonstration registry and the enrolment code was issued by the demonstration officer.",
                  [f"Registered a simulated supplier called \"{org['name']}\" with a single-use enrolment code.", f"Result for the applicant: {res['message']}",
                   f"Account status is now {A.auth.get(made['id']).status}."], [ev], ok=ev["decision"] == "auto_approved")


def s_unknown_supplier(A, c, tag):
    body = _supplier_body(tag, f"Unlisted Blanket Drive {tag.upper()} (Demo)")
    made = A.auth.register("supplier", body, _ip())
    res = A.after_supplier_registration(made["id"], body)
    ev = _ev(A, "supplier_registration", made["id"])
    return _entry("unknown_supplier", "Unknown supplier needs an officer's verification",
                  "SIMULATED: a self-declared organisation. Its name is not proof, so it waits for a Duty Officer.",
                  ["Registered a simulated supplier without an enrolment code.", f"Result for the applicant: {res['message']}", f"Account status stays {A.auth.get(made['id']).status}.",
                   "An open task now sits in the Duty Officer's Approval Automation list."], [ev], ok=ev["decision"] == "pending_verification")


def _register_volunteer(A, tag, email=None, name=None):
    body = _volunteer_body(tag, email, name)
    made = A.auth.register("volunteer", body, _ip(), initial_status=A.initial_status("volunteer"))
    A.auth.claim("volunteer", name_key(body["display_name"]), made["id"])
    return body, made, A.after_volunteer_registration(made["id"])


def name_key(text):
    return " ".join(str(text).split()).casefold()


def s_auto_volunteer(A, c, tag):
    body, made, res = _register_volunteer(A, tag)
    steps = ["Registered a simulated volunteer (two-wheeler, capacity 6).", f"Contact verification: {res['contact'].get('note', 'a code was issued')}"]
    shown = res["contact"].get("shown_code")
    if shown:
        out = A.verify_contact(body["email"], shown, _ip())
        steps += ["Entered the SIMULATED code on the volunteer's behalf.", out["message"]]
    ev = _ev(A, "volunteer_registration", made["id"])
    return _entry("auto_volunteer", "Eligible volunteer is activated automatically",
                  "SIMULATED: no email was sent; the code was shown on screen. Registering does not make the volunteer available: they still have to register a shift.",
                  steps + [f"Account status is now {A.auth.get(made['id']).status}."], [ev], ok=ev["decision"] == "auto_approved")


def s_duplicate_volunteer(A, c, tag):
    body1, made1, _ = _register_volunteer(A, tag)
    first_email = body1["email"]
    local_part, _, domain = first_email.partition("@")
    body2, made2, res2 = _register_volunteer(A, tag + "b", email=f"{local_part}+again@{domain}", name=f"Sim Volunteer {tag.upper()} Two")
    ev = _ev(A, "volunteer_registration", made2["id"])
    return _entry("duplicate_volunteer", "A duplicate volunteer registration is held, not discarded",
                  "SIMULATED: the second registration uses the same address with a +tag, which the engine treats as the same mailbox.",
                  ["Registered a first simulated volunteer.", "Registered a second one whose email differs only by a +tag.", f"Second account status: {A.auth.get(made2['id']).status}.",
                   "The second registration is kept for an officer; nothing was silently merged or deleted."], [ev], ok=ev["decision"] == "duplicate")


def _shelter_body(code, qty=30, **kw):
    now = plan.current()
    body = {"submission_id": "sim-" + secrets.token_hex(8), "org_type": "government_shelter", "code": code, "area": "Delhi", "city": "delhi", "people": max(10, qty), "usable": 0,
            "requested": qty, "incoming": 0, "reason": "SIMULATED scenario shortage. Not submitted by the shelter.", "needed_by": local(now + timedelta(days=2)), "urgency": "high",
            "designation": "Demonstration data (simulated)", "contact_method": "official_channel", "accurate": True, "consent": True}
    body.update(kw)
    return body


def _authorised_request(A, c, code, qty=30):
    inv = dm.make_invite(A.demand, A.store, {"code": code, "hours": 72, "note": "SIMULATED scenario link"}, OFFICER)
    out = dm.invite_submit(A.demand, A.store, {**_shelter_body(code, qty), "token": inv["token"]}, _ip())
    verdict = A.after_request(out["reference"], True)
    return out["reference"], verdict


def s_auth_request(A, c, tag):
    code = c.spare_shelters(count=1)[0]
    ref, verdict = _authorised_request(A, c, code, 30)
    ev = _ev(A, "shelter_request", ref)
    req = A.demand.request(ref)
    return _entry("auth_request", "Authenticated shelter request is approved automatically",
                  "SIMULATED: the request arrived through a single-use link the demonstration officer issued to this shelter, the independently verified channel the rules accept.",
                  [f"Created a single-use link for DUSIB shelter {code} and submitted a request through it.",
                   f"{ev['rule_outcome']}; request {ref} is now {req['status']}.", "The quantity on the board is exactly what the shelter stated (never calculated from occupancy)."],
                  [ev], ok=ev["decision"] == "auto_approved")


def s_pending_report(A, c, tag):
    now = plan.current()
    body = {"submission_id": "sim-" + secrets.token_hex(8), "location_type": "other", "area": "Rohini", "landmark": f"Near bus stop {tag.upper()}", "people": 3, "assistance": "other",
            "observed_at": local(now - timedelta(hours=6)), "notes": "SIMULATED scenario report.", "follow_up": False}
    out = dm.submit_report(A.demand, body, _ip())
    token = secrets.token_urlsafe(18)
    res = A.after_report(out["reference"], token)
    ev = _ev(A, "citizen_report", out["reference"])
    return _entry("pending_report", "A citizen report waits for verification",
                  "SIMULATED: a report is a lead, never demand. It creates a verification task and a public tracking status, and nothing is dispatched.",
                  [f"Submitted report {out['reference']}.", f"Urgency by the transparent rules: {res['urgency']}.", "A task was created for the Duty Officer; the board is unchanged."],
                  [ev], ok=ev["decision"] == "pending_verification", extra={"reference": out["reference"], "tracking_token_shown": False})


def s_duplicate_request(A, c, tag):
    code = c.spare_shelters(count=1)[0]
    first = dm.submit_request(A.demand, A.store, _shelter_body(code, 40), _ip())
    A.after_request(first["reference"], True)
    second = dm.submit_request(A.demand, A.store, _shelter_body(code, 42, reason="SIMULATED scenario shortage, second submission."), _ip())
    A.after_request(second["reference"], second["created"])
    ev = _ev(A, "shelter_request", second["reference"])
    return _entry("duplicate_request", "A duplicate blanket request is held, not counted twice",
                  "SIMULATED: two public submissions for the same shelter with the same details.",
                  [f"Submitted {first['reference']} and then {second['reference']} for the same shelter.", "The second is held as a probable duplicate; neither adds demand until an officer decides."],
                  [ev], ok=ev["decision"] == "duplicate")


def _sim_volunteer_account(A, code):
    owner = A.auth.owner_of("volunteer", code)
    if owner:
        return A.auth.get(owner)
    roster = next((v for v in demo.world(A.demand).get("volunteers", []) if v["code"].casefold() == code.casefold()), None)
    name = roster["name"] if roster else f"Sim {code}"
    aid = A.auth.create_account(_email(secrets.token_hex(4)), _password(), "volunteer", name, roster["code"] if roster else code,
                                {"service_area": "Rohini", "vehicle_type": (roster or {}).get("vehicle", "van"), "capacity": (roster or {}).get("capacity", 40), "availability": "flexible"},
                                "active", "demo-automation")
    A.auth.claim("volunteer", code.casefold(), aid, "demo-automation")
    return A.auth.get(aid)


def _sim_supplier_account(A, hub_key):
    owner = A.auth.owner_of("hub", hub_key)
    if owner:
        return A.auth.get(owner)
    aid = A.auth.create_account(_email(secrets.token_hex(4)), _password(), "supplier", f"Sim supplier {hub_key[:20]}", f"SIM-{secrets.token_hex(3).upper()}",
                                {"org_type": "ngo", "collection_area": "Delhi"}, "active", "demo-automation")
    A.auth.claim("hub", hub_key, aid, "demo-automation")
    return A.auth.get(aid)


def s_pickup_opportunity(A, c, tag):
    """A collection point with stock, a shelter with verified demand and a free volunteer: the planner posts an UNCLAIMED pickup."""
    key, loc, hub_name = demo._place(c, 20)
    code = demo._shelter_at(c, loc, 0, 8)
    # The simulated world already has more open pickups than free volunteers, so a new pickup is only sound when there is volunteer capacity
    # beyond them. Register a small simulated crew near the collection point (shifts only; nobody is assigned or reserved).
    crew = [demo._volunteer(c, "sim", "van", 60, demo._offset(loc, 1.0 + i * 0.4, 1.0 - i * 0.3), 25) for i in range(4)]
    code_vol = crew[0]
    ref, verdict = _authorised_request(A, c, code, 20)
    run = A.run_dispatch("scenario", focus=[f"ns-{code}"])
    made = run["created"]
    steps = [f"{hub_name} has unposted stock; shelter {code} has an automatically verified requirement; {len(crew)} simulated volunteers registered shifts near it.",
             f"Planning run: {len(made)} pickup(s) posted, {len(run['skipped'])} combination(s) declined with a reason."]
    if made:
        steps.append(f"Posted pickup {made[0]['pickup']} UNCLAIMED. Recommended volunteer {made[0]['volunteer']}; backups {made[0]['backups'] or 'none free'}. Nobody holds custody.")
    else:
        steps.append("No pickup could be posted safely on the current simulated world. Declined: " + "; ".join(f"{s['hub']} to {s['site']}: {s['reason']}" for s in run["skipped"][:2]))
    return _entry("pickup_opportunity", "Automatic pickup opportunity (unclaimed)", "SIMULATED world; the planner and its checks are the real ones.", steps,
                  [_ev(A, "shelter_request", ref)], ok=bool(made), extra={"dispatch": {"created": made, "skipped": run["skipped"][:4]}})


def s_volunteer_claim(A, c, tag):
    doc = A.store.get()
    pk = next((p for p in doc["pickups"].values() if p["status"] == "open" and p["created_by"] == "AUTO-RULES"), None)
    if not pk:
        return _entry("volunteer_claim", "A volunteer claims an automatic pickup", "Run \"Automatic pickup opportunity\" first: there is no unclaimed automatic pickup.",
                      ["No open pickup created by the automated rules exists."], [], ok=False)
    logged = next((r for r in A.ap.dispatch_log(50) if r["pickup"] == pk["id"]), None)
    code = (logged or {}).get("detail", {}).get("volunteer") or next(iter(service.board_state(doc)["volunteers"]), None)
    vol = _sim_volunteer_account(A, code)
    req = {"action": "claim", "pickup": pk["id"], "id": "sim-claim-" + secrets.token_hex(6), "version": doc["version"], "confirmed": True}
    res = service.secure_execute(A.store, A.auth, vol, req, gate=A.routes.gate)
    ok = res["code"] == 200
    return _entry("volunteer_claim", "A volunteer claims an automatic pickup", "SIMULATED volunteer account. The claim goes through the same atomic, server-validated command as always.",
                  [f"Volunteer {vol.code} sent a claim for {pk['id']}.", ("Reserved for the volunteer: custody is still with the supplier until the handover code is confirmed."
                                                                          if ok else f"The server refused the claim: {res['message']}")],
                  [], ok=ok, extra={"pickup": pk["id"], "reason": res["reason"]})


def _trip(A, state, exclude=()):
    doc = A.store.get()
    plan.upgrade(doc)
    for key, t in doc["trips"].items():
        if t["state"] == state and not t.get("journey") and t["id"] not in exclude:
            return key, t
    return None, None


def s_otp_delivery(A, c, tag):
    key, t = _trip(A, "reserved")
    if not t:
        return _entry("otp_delivery", "Delivery confirmed with one-time codes", "There is no reserved delivery in the simulated world.", [], [], ok=False)
    driver = plan.driver_of(key, t)
    vol, sup, V = _sim_volunteer_account(A, driver), _sim_supplier_account(A, t["hub"]), A.verify
    unit = t["id"]
    steps = []
    code = A.ap.otp_code(A.ap.otp_ensure(unit, "handover"))
    V.handover(sup, unit, code, t["qty"])
    steps.append(f"Supplier handed over {t['qty']} and typed the volunteer's code (shown on the volunteer's screen only).")
    V.collect(vol, unit, t["qty"])
    steps.append("Volunteer confirmed the same quantity. Custody moved: the load is now in transit.")
    rcode = A.ap.otp_code(A.ap.otp_ensure(unit, "receipt"))
    out = V.receipt(vol, unit, rcode, t["qty"])
    steps.append(f"Shelter gave its receipt code after counting; the volunteer typed it with {t['qty']}. Delivered: {out['complete']}.")
    try:
        V.receipt(vol, unit, rcode, t["qty"])
        steps.append("The same code was sent again: the answer was the same and nothing changed (replay is safe, never a second delivery).")
    except Refused as exc:
        steps.append(f"The same code was sent again and refused: {exc}")
    return _entry("otp_delivery", "Delivery confirmed with one-time codes", "SIMULATED accounts and a simulated delivery. The ledger and inventory changed through the ordinary commands.",
                  steps, [], extra={"delivery": unit})


def s_partial_delivery(A, c, tag):
    key, t = _trip(A, "moving")
    if not t:
        return _entry("partial_delivery", "Partial delivery", "There is no delivery in transit in the simulated world.", [], [], ok=False)
    vol = _sim_volunteer_account(A, plan.driver_of(key, t))
    unit = t["id"]
    part = max(1, plan.remaining(t) // 2)
    code = A.ap.otp_code(A.ap.otp_ensure(unit, "receipt"))
    out = A.verify.receipt(vol, unit, code, part)
    new = A.ap.otp_code(A.ap.otp_current(unit, "receipt"))
    return _entry("partial_delivery", "Partial delivery rotates the code", "SIMULATED delivery.",
                  [f"The shelter received {part} of {plan.remaining(t) + 0}; the ledger recorded exactly {part}.", f"{out['remaining']} blankets are still with the volunteer.",
                   f"The first code is spent; a new code was issued for the rest (old and new differ: {code != new})."], [], ok=not out["complete"] and code != new, extra={"delivery": unit})


def s_failed_verification(A, c, tag):
    key, t = _trip(A, "moving")
    if not t:
        return _entry("failed_verification", "Failed code verification", "There is no delivery in transit in the simulated world.", [], [], ok=False)
    vol = _sim_volunteer_account(A, plan.driver_of(key, t))
    unit = t["id"]
    A.ap.otp_ensure(unit, "receipt")
    tries = []
    for _ in range(5):
        try:
            A.verify.receipt(vol, unit, "000000", plan.remaining(t))
        except Refused as exc:
            tries.append(exc.reason)
    row = A.ap.otp_current(unit, "receipt")
    still = next((x for x in A.store.get()["trips"].values() if x["id"] == unit), None)
    return _entry("failed_verification", "Failed code verification locks the code", "SIMULATED delivery.",
                  [f"Five wrong codes were typed ({', '.join(sorted(set(tries)))}).", f"The code is {'locked' if row['locked'] else 'not locked'}; the ledger is unchanged (the load is still {still['state'] if still else 'recorded'}).",
                   "A Duty Officer can reissue the code from Delivery Verification after speaking to both parties."], [], ok=bool(row["locked"]), extra={"delivery": unit})


def s_urgent_escalation(A, c, tag):
    now = plan.current()
    body = {"submission_id": "sim-" + secrets.token_hex(8), "location_type": "pavement", "area": "Karol Bagh", "landmark": f"Under the flyover {tag.upper()}", "people": 14,
            "assistance": "both", "observed_at": local(now - timedelta(hours=1)), "notes": "SIMULATED: children and an elderly man, freezing.", "follow_up": False}
    out = dm.submit_report(A.demand, body, _ip())
    res = A.after_report(out["reference"], secrets.token_urlsafe(18))
    ev = _ev(A, "citizen_report", out["reference"])
    return _entry("urgent_escalation", "An urgent report is escalated, not rejected", "SIMULATED report. The points are shown so anyone can add them up.",
                  [f"Submitted report {out['reference']}.", f"Urgency {res['urgency']} from transparent points; decision {ev['decision']}.", "It appears at the top of the Duty Officer's notifications."],
                  [ev], ok=ev["decision"] == "escalated", extra={"reference": out["reference"]})


SCENARIOS = {
    "auto_supplier": ("Auto-approved existing supplier", s_auto_supplier),
    "unknown_supplier": ("Unknown supplier needing verification", s_unknown_supplier),
    "auto_volunteer": ("Auto-activated eligible volunteer", s_auto_volunteer),
    "duplicate_volunteer": ("Duplicate volunteer registration", s_duplicate_volunteer),
    "auth_request": ("Authenticated shelter request approved automatically", s_auth_request),
    "pending_report": ("Citizen report awaiting verification", s_pending_report),
    "duplicate_request": ("Duplicate blanket request", s_duplicate_request),
    "pickup_opportunity": ("Automatic pickup opportunity generation", s_pickup_opportunity),
    "volunteer_claim": ("Volunteer claiming a pickup", s_volunteer_claim),
    "otp_delivery": ("One-time-code delivery confirmation", s_otp_delivery),
    "partial_delivery": ("Partial delivery", s_partial_delivery),
    "failed_verification": ("Failed verification", s_failed_verification),
    "urgent_escalation": ("Urgent escalation", s_urgent_escalation),
}


def listing():
    return [{"key": k, "title": t, "simulated": True} for k, (t, _) in SCENARIOS.items()]


def apply(A, stores, key):
    """Run one simulated scenario against the demonstration stores. Refuses outside Demo Mode."""
    if not A.demo or not demo.inside_demo(stores.env.root):
        raise AuthError("Simulated scenarios exist only in Demo Mode.", 404, "not_found")
    if key not in SCENARIOS:
        raise AuthError("Unknown scenario.", 404, "not_found")
    c = demo.Ctx(stores)
    tag = secrets.token_hex(3)
    try:
        entry = SCENARIOS[key][1](A, c, tag)
    except (RuntimeError, Refused) as exc:
        raise AuthError(str(exc), 409, "scenario_unavailable")
    runs = (A.ap.meta_get("scenario_runs", []) or []) + [{k: entry[k] for k in ("key", "title", "time", "ok")}]
    A.ap.meta_set("scenario_runs", runs[-30:])
    A.ap.audit("demo-scenario", "simulated_scenario", "", key, "", {"ok": entry["ok"], "simulated": True})
    return entry
