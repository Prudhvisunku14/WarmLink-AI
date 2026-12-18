"""Phase 5B.2: the automated approval engine, tying the rules to the records they judge.

    verification_rules   pure rules (a pass or a fail and a sentence each; no probabilities)
    approvals            where evaluations, tasks, audit, codes and stock history are kept
    automation (this)    builds the facts for each kind of record, applies the decision through the SAME commands an officer would
                         use, opens tasks for what it cannot establish, and offers the officer review / override / revoke
    delivery_verify      single-use codes for handover, collection, receipt and return
    dispatch             pickup opportunities and volunteer recommendations from verified demand and usable stock

Principles that hold everywhere in this file
  * Fail closed. Any error while evaluating leaves the record exactly as it was (pending), writes an `automation_error` audit event and
    asks an officer. Nothing is ever approved because a check could not run.
  * The rules decide. The optional advisory text (ai_provider) is stored beside a record and shown as advisory; no rule reads it.
  * A decision is applied through an existing command: `set_status` for an account, `dm.act` for a request, the `count`/`pickup`
    commands for the board. So ownership, atomic writes and idempotency are the ones that already existed, and the acting identity
    is the rule engine (`AUTO-RULES`), never a real officer's.
  * Demonstration data is flagged `simulated` in the store and can never pass for a real approval.
"""

import copy
import hashlib
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

import access
import demand as dm
import geo
import plan
import service
import verification_rules as vr
from ai_provider import advise
from approvals import ApprovalStore, Refused, iso
from auth import VEHICLE_CAPACITY, VEHICLE_LABEL, AuthError, Identity, digest
from delivery_verify import DeliveryVerifier

TASKED = ("pending_verification", "flagged", "duplicate", "escalated")
ROUTE = "automation"

DEFAULTS = {"supplier": True, "volunteer": True, "shelter_request": True, "inventory": True, "citizen_report": True,
            "dispatch": "recommend", "delivery_verification": "required"}


@dataclass
class RuleEngineIdentity(Identity):
    """The acting identity of the automated rules. `automated` is what `demand._verify` checks before it accepts the automated method."""
    automated: bool = True


SYSTEM = RuleEngineIdentity(id="system-rules", role="duty_officer", status="active", display_name="Automated rules", code="AUTO-RULES",
                            email_masked="", profile={}, csrf="")


def _sha(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()


class Automation:
    def __init__(self, store, auth, demand, approvals, routes=None, demo=False, contact=None, advisory=None, background=True, env=None):
        import os
        self.store, self.auth, self.demand, self.ap, self.routes = store, auth, demand, approvals, routes
        self.demo, self.contact, self.advisory, self.background = demo, contact, advisory, background
        self.env = os.environ if env is None else env
        self.verify = DeliveryVerifier(store, auth, approvals, self.record_eval)
        self.verify.on_board_change = self.board_changed
        self._dlock = threading.Lock()
        self._plock = threading.Lock()
        self._pending = {}
        self._timer = None
        self._again = False
        self.last_dispatch = None

    # ================================================================== settings
    def settings(self):
        env = self.env
        s = dict(DEFAULTS)
        if self.demo:
            s["dispatch"] = "post"
        if (env.get("WARMLINK_AUTOMATION") or "on").strip().lower() == "off":
            s.update({k: False for k in ("supplier", "volunteer", "shelter_request", "inventory", "citizen_report")}, dispatch="off", delivery_verification="optional")
            s["master_off"] = True
            return s
        wanted = (env.get("WARMLINK_AUTO_DISPATCH") or "").strip().lower()
        if wanted in ("post", "recommend", "off"):
            s["dispatch"] = wanted
        s.update(self.ap.meta_get("settings", {}) or {})
        s["master_off"] = False
        return s

    def on(self, kind):
        return bool(self.settings().get(kind))

    def set_settings(self, officer, patch):
        cur = self.ap.meta_get("settings", {}) or {}
        allowed = {"supplier": bool, "volunteer": bool, "shelter_request": bool, "inventory": bool, "citizen_report": bool}
        for k, v in patch.items():
            if k in allowed and isinstance(v, bool):
                cur[k] = v
            elif k == "dispatch" and v in ("post", "recommend", "off"):
                cur[k] = v
            elif k == "delivery_verification" and v in ("required", "optional"):
                cur[k] = v
        self.ap.meta_set("settings", cur)
        self.ap.audit(officer.code, "settings_changed", "", "", "", {k: cur[k] for k in patch if k in cur})
        return self.settings()

    # ================================================================== recording
    def record_eval(self, verdict, actor="rule-engine", task=None):
        """Store the evaluation, then open (or close) the officer's task for it. `task=False` stores without a task."""
        ev = self.ap.record(verdict, actor)
        if task is False:
            return ev
        if task or ev["decision"] in TASKED:
            t = task if isinstance(task, dict) else {}
            urgent = ev["urgent"] or ev["decision"] == "escalated" or t.get("priority") == "urgent"
            lines = ev["explanation"]
            self.ap.open_task(ev["kind"], ev["record_id"], ev["id"], t.get("title") or f"{vr.KIND_LABEL[ev['kind']]}: {ev['subject']}"[:140],
                              (lines[1] if len(lines) > 1 else lines[0]), ev["next_action"], "urgent" if urgent else "normal", t.get("route") or ROUTE)
        elif ev["decision"] == "auto_approved":
            self.ap.close_tasks(ev["kind"], ev["record_id"], "rule-engine", "Approved automatically after re-evaluation.")
        return ev

    def _error(self, where, exc, kind="", record=""):
        self.ap.audit("rule-engine", "automation_error", kind, record, "", {"where": where, "error": type(exc).__name__, "text": str(exc)[:160]})

    def now(self):
        return plan.current()

    # ================================================================== 1+2. supplier registration
    def supplier_facts(self, aid, enrolment_code):
        ident = self.auth.get(aid)
        state, org, _ = self.ap.enrolment_state(enrolment_code)
        dups = self.auth.similar_accounts(aid)
        if state == "valid":   # another account of the SAME verified organisation (a second branch) is not a duplicate
            dups = [d for d in dups if (self.ap.org_of(d["id"]) or {}).get("id") != org["id"]]
        return ident, {"name": ident.display_name, "code": ident.code, "org_type": ident.profile.get("org_type"), "area": ident.profile.get("collection_area"),
                       "duplicates": dups, "enrolment": {"state": state, "org_name": org["name"] if org else None, "org_id": org["id"] if org else None}}

    def after_supplier_registration(self, aid, body):
        """Called right after a supplier account is created as pending. Returns {status, message, enrolment} for the applicant."""
        if not self.on("supplier"):
            return None
        code = body.get("enrolment_code")
        try:
            ident, facts = self.supplier_facts(aid, code)
            now = self.now()
            verdict = vr.finish("supplier_registration", aid, vr.supplier_rules(facts, now), now, subject=f"{ident.display_name} ({ident.code})")
            if verdict["decision"] == "auto_approved" and not self.ap.spend_enrolment(code, aid):
                facts["enrolment"]["state"] = "used"   # somebody spent the code between the check and now
                verdict = vr.finish("supplier_registration", aid, vr.supplier_rules(facts, now), now, subject=f"{ident.display_name} ({ident.code})")
            ev = self.record_eval(verdict)
            if ev["decision"] == "auto_approved":
                self.auth.set_status("system-rules", aid, "active")
                self.ap.audit("rule-engine", "supplier_activated", "supplier_registration", aid, ev["id"], {"org": facts["enrolment"]["org_id"]})
                return {"status": "active", "message": "Your organisation is verified and your account is approved. You can sign in now.", "enrolment": "valid", "evaluation": ev["id"]}
            enrol = facts["enrolment"]["state"]
            msg = {"invalid": "The enrolment code was not accepted, so a Duty Officer will review your application instead.",
                   "expired": "The enrolment code has expired, so a Duty Officer will review your application instead.",
                   "used": "The enrolment code was already used, so a Duty Officer will review your application instead.",
                   "org_revoked": "The enrolment code is no longer valid, so a Duty Officer will review your application instead."}.get(enrol)
            return {"status": "pending", "message": msg or "Application received. A Duty Officer must verify your organisation and approve it before you can sign in.",
                    "enrolment": enrol, "evaluation": ev["id"]}
        except Exception as exc:   # fail closed: the account stays pending
            self._error("supplier_registration", exc, "supplier_registration", aid)
            return {"status": "pending", "message": "Application received. A Duty Officer must approve it before you can sign in."}

    # ================================================================== 3. volunteer registration
    def volunteer_facts(self, aid):
        ident = self.auth.get(aid)
        prof = ident.profile
        sims = self.auth.similar_accounts(aid)
        blocked = [{"status": s["status"], "why": s["why"]} for s in sims if s["status"] in ("suspended", "rejected")]
        dups = [s for s in sims if s["status"] not in ("suspended", "rejected")]
        st = self.ap.contact_state(aid)
        c = {"verified": bool(st and st["verified_at"]), "available": bool(self.contact and self.contact.available), "channel": (st or {}).get("channel") or "email"}
        veh = prof.get("vehicle_type")
        return ident, {"name": ident.display_name, "area": prof.get("service_area"), "vehicle": veh, "vehicle_label": VEHICLE_LABEL.get(veh, veh),
                       "capacity": prof.get("capacity"), "availability": prof.get("availability"), "typical": VEHICLE_CAPACITY.get(veh, (1, 100000)),
                       "contact": c, "duplicates": dups, "blocked": blocked}

    def initial_status(self, role):
        """What `auth.register` should start a new account as. Volunteers start pending so the rules can decide; suppliers always did."""
        return "pending" if role == "volunteer" and self.on("volunteer") else None

    def after_volunteer_registration(self, aid):
        if not self.on("volunteer"):
            return None
        try:
            shown = {"required": True, "available": bool(self.contact and self.contact.available), "simulated": bool(self.contact and self.contact.simulated),
                     "channel": "email", "provider": self.contact.label if self.contact else "none"}
            if self.contact and self.contact.available:
                ident = self.auth.get(aid)
                code, _ = self.ap.contact_issue(aid, "email", self.contact.simulated)
                out = self.contact.deliver(ident.email_masked, code)
                if out.get("shown_code"):
                    shown["shown_code"], shown["note"] = out["shown_code"], out["note"]
            return {**self._evaluate_volunteer(aid, shown), "contact": shown}
        except Exception as exc:
            self._error("volunteer_registration", exc, "volunteer_registration", aid)
            return {"status": "pending", "message": "Registration received. A Duty Officer must approve it before you can sign in.", "contact": {"required": True, "available": False}}

    def _evaluate_volunteer(self, aid, contact_info=None):
        ident, facts = self.volunteer_facts(aid)
        now = self.now()
        verdict = vr.finish("volunteer_registration", aid, vr.volunteer_rules(facts, now), now, subject=f"{ident.display_name}")
        blocking = {r["id"] for r in verdict["rules"] if not r["passed"] and r["on_fail"] != "info"}
        waiting = blocking == {"V2"} and facts["contact"]["available"]   # only the volunteer's own code is missing: no officer task yet
        ev = self.record_eval(verdict, task=False if waiting else None)
        cur = self.auth.get(aid)
        if ev["decision"] == "auto_approved" and cur.status == "pending":
            self.auth.set_status("system-rules", aid, "active")
            self.ap.audit("rule-engine", "volunteer_activated", "volunteer_registration", aid, ev["id"], {})
            return {"status": "active", "message": "Your contact details are confirmed and your account is active. Register a shift to see pickups: registering does not yet mean you are available.", "evaluation": ev["id"]}
        if waiting:
            msg = "Registration received. Enter the confirmation code to finish."
        elif facts["contact"]["available"] or ev["decision"] != "pending_verification":
            msg = "Registration received. A Duty Officer must review it before you can sign in."
        else:
            msg = "Registration received. This installation cannot confirm contact details automatically, so a Duty Officer must approve it before you can sign in."
        return {"status": cur.status, "message": msg, "evaluation": ev["id"]}

    def verify_contact(self, email, code, ip):
        """Public endpoint: the volunteer types the code they were sent. Unknown email, wrong code and expired code look alike."""
        self.auth.rate_limit("vc:" + digest(str(ip)), 30)
        aid = self.auth.id_by_email(email)
        generic = AuthError("That code is not correct or has expired.", 400, "wrong_code")
        if not aid or not self.on("volunteer"):
            raise generic
        ident = self.auth.get(aid)
        if ident.role != "volunteer" or ident.status != "pending":
            raise generic
        try:
            self.ap.contact_verify(aid, code)
        except Refused as exc:
            if exc.reason == "rate_limited":
                raise AuthError(str(exc), 429, exc.reason, exc.retry_after)
            raise (AuthError("Too many wrong codes. Register again or ask a Duty Officer.", 429, "locked") if exc.reason == "locked" else generic)
        try:
            out = self._evaluate_volunteer(aid)
        except Exception as exc:
            self._error("verify_contact", exc, "volunteer_registration", aid)
            out = {"status": "pending", "message": "Your contact details are confirmed. A Duty Officer must approve the account."}
        return out

    # ================================================================== officer hooks on accounts
    def officer_decision(self, officer, account_id, decision, reason=""):
        """Called after an officer approved, rejected, suspended or reactivated an account in Approval Requests: the current evaluation of
        that account records the officer's decision and reason, so the history reads end to end."""
        ident = self.auth.get(account_id)
        if not ident:
            return
        kind = {"supplier": "supplier_registration", "volunteer": "volunteer_registration"}.get(ident.role)
        ev = self.ap.current(kind, account_id) if kind else None
        if not ev:
            return
        action = {"active": "approved" if ev["decision"] != "auto_approved" else "reactivated", "rejected": "rejected", "suspended": "suspended"}.get(decision)
        state = "revoked" if decision == "suspended" and ev["decision"] == "auto_approved" else "overridden" if ev["decision"] != "auto_approved" else "active"
        if action and state != "active":
            self.ap.set_review(ev["id"], state, officer.code, action, reason or "Decided in Approval Requests.")
        self.ap.close_tasks(kind, account_id, officer.code, f"Officer {action}.")

    # ================================================================== 4. shelter requests
    def request_facts(self, ref):
        d = self.demand
        r = d.request(ref)
        official = dm.official_shelters(self.store).get(r["code"]) if r["code"] else None
        inv = next((i for i in d.invites() if i["used_ref"] == ref), None)
        invite = {"valid": bool(inv) and inv["code"] == r["code"] and inv["status"] == "used", "code": inv["code"] if inv else None, "created_by": inv["created_by"] if inv else None}
        same = ("Same official shelter code", "Same organisation name and area")   # the same place asking twice; a similar description alone is only related
        related = [x for x in dm.related(d, r) if x["status"] in ("pending", "under_verification", "verified")
                   and (x["kind"] == "likely duplicate" or (x["overlap"] and any(w in x["reasons"] for w in same)))]
        dups = [{"ref": x["ref"], "why": f"{x['kind'].capitalize()}: {x['ref']} ({x['status']}, {x['requested']} requested). " + "; ".join(x["reasons"]) + "."} for x in related]
        doc = self.store.get()
        plan.upgrade(doc)
        key = f"ns-{r['code']}" if r["code"] and official else r["name"].casefold()
        state = service.board_state(doc)
        site = state["sites"].get(key)
        ops = state["ops"]["requests"].get(key) or {}
        board = {"outstanding": (site or {}).get("quantity") or 0, "reserved": ops.get("reserved", 0), "in_transit": ops.get("in_transit", 0)}
        now = self.now()
        prior = []
        for h in doc.get("history", []):
            if h.get("site") == key and (h.get("delivered") or 0) > 0 and h.get("closed"):
                hours = (now - datetime.fromisoformat(h["closed"])).total_seconds() / 3600
                if 0 <= hours <= vr.REQUEST_REPEAT_HOURS * 4:
                    prior.append({"ref": h.get("id"), "delivered": h["delivered"], "hours": hours})
        b = r["body"]
        return r, {"ref": ref, "source": r["source"], "invite": invite, "code": r["code"], "code_checked": bool(b.get("code_checked")), "name": r["name"],
                   "official_name": official["name"] if official else None, "area": r["area"], "people": r["people"], "usable": b.get("usable"), "incoming": b.get("incoming"),
                   "requested": r["requested"], "urgency": r["urgency"], "needed_by": r["needed_by"], "duplicates": dups, "board": board, "prior": prior}

    def after_request(self, ref, created=True):
        """Called after a request was stored through the public form or an officer-issued shelter link."""
        if not self.on("shelter_request"):
            return None
        try:
            if not created:   # the same details were sent again: one stored request, one note that the repeat was folded in
                n = len(self.ap.history_of("shelter_request", f"{ref}/repeat")) + 1
                now = self.now()
                v = vr.finish("shelter_request", f"{ref}/repeat-{n}", [vr.rule("R4", "no_duplicate_request", "No duplicate request", False,
                                                                              f"An identical submission was received again and folded into {ref}. Nothing new was created.", "duplicate")],
                              now, subject=f"Repeat of {ref}")
                self.record_eval(v, task=False)
                return {"decision": "duplicate"}
            r, f = self.request_facts(ref)
            now = self.now()
            verdict = vr.finish("shelter_request", ref, vr.request_rules(f, now), now, subject=f"{r['name']}: {r['requested']} blankets",
                                urgent=vr.request_is_urgent(f), escalate=True, extra={"quantity_source": "requester_stated", "channel": r["source"]})
            ev = self.record_eval(verdict)
            if ev["decision"] == "auto_approved":
                ev = self._auto_verify(r, ev)
            return {"decision": ev["decision"], "evaluation": ev["id"]}
        except Exception as exc:
            self._error("shelter_request", exc, "shelter_request", ref)
            return None

    def _auto_verify(self, r, ev):
        """Apply an approved request exactly as an officer's verification would, through `demand.act`. The quantity is the one the requester
        stated; it is never derived from occupancy or anything else."""
        ref = r["ref"]
        try:
            dm.act(self.demand, self.store, "start", {"ref": ref}, SYSTEM)
            dm.act(self.demand, self.store, "verify", {"ref": ref, "attested": True, "method": "automated_channel", "confirmed_qty": r["requested"], "urgency": r["urgency"],
                                                         "valid_until": r["needed_by"][:16], "note": f"Verified by the automated rules ({ev['id']})."}, SYSTEM)
        except AuthError as exc:   # the board or the lifecycle refused: leave it for an officer, never half-approved
            now = self.now()
            v = vr.finish("shelter_request", ref, [vr.rule("R6", "existing_reservations", "Applied to the board", False, f"The board did not accept it automatically: {exc}", "pending")], now,
                          subject=ev["subject"], urgent=ev["urgent"], escalate=True)
            return self.record_eval(v)
        self.ap.audit("rule-engine", "request_verified", "shelter_request", ref, ev["id"], {"qty": r["requested"], "method": "automated_channel"})
        self.board_changed("request")
        return ev

    # ================================================================== 5. citizen reports
    def _report_rows(self):
        rows = []
        for r in self.demand.reports():
            b = r["body"]
            rows.append({"ref": r["ref"], "status": r["status"], "area": b.get("area") or "", "landmark": b.get("landmark"), "observed_at": b.get("observed_at"), "purged": bool(r["purged"])})
        dm._flag_reports(rows)
        return rows

    def after_report(self, ref, token):
        if not self.on("citizen_report"):
            return None
        try:
            d = self.demand
            r = d.report(ref)
            b = r["body"]
            now = self.now()
            me = next((x for x in self._report_rows() if x["ref"] == ref), {"related": []})
            dups = [{"ref": x["ref"], "why": f"{x['ref']}: {x['reason']}."} for x in me["related"]]
            loc, matches = self._locate(b)
            f = {"ref": ref, "area": b.get("area"), "landmark": b.get("landmark"), "people": b.get("people"), "assistance": b.get("assistance"), "location_type": b.get("location_type"),
                 "observed_at": b.get("observed_at"), "notes": b.get("notes"), "duplicates": dups, "locality": loc, "shelters": matches}
            urgency = vr.report_urgency(f, now)
            urgent = urgency["level"] in ("high", "critical")
            verdict = vr.finish("citizen_report", ref, vr.report_rules(f, now), now, subject=f"{b.get('area')}: {b.get('people')} people near {b.get('landmark')}",
                                urgent=urgent, escalate=True, extra={"urgency": urgency, "nearby_shelters": matches[:3], "locality": loc})
            ev = self.record_eval(verdict, task={"title": ("URGENT: " if urgent else "") + f"Verify citizen report {ref}: {b.get('area')}", "priority": "urgent" if urgent else "normal", "route": "reports"})
            advice, who = advise(self.advisory, {**b})
            self.ap.advice_set(ref, who, advice["labels"], advice["summary"])
            self.ap.report_track_set(ref, token, urgency["level"], {"shelters": [m["code"] for m in matches[:3]]}, urgent)
            return {"decision": ev["decision"], "urgency": urgency["level"], "evaluation": ev["id"]}
        except Exception as exc:
            self._error("citizen_report", exc, "citizen_report", ref)
            try:
                self.ap.report_track_set(ref, token, "normal", {}, False)
            except Exception:
                pass
            return None

    def _locate(self, b):
        """(locality, shelters near it). Only coarse, officer-side facts: nothing here is shown to the public or plotted."""
        text = f"{b.get('area') or ''} {b.get('landmark') or ''}"
        point, loc = None, None
        hits = geo.locality_matches(text)
        if b.get("geo"):
            point = (b["geo"]["lat"], b["geo"]["lon"])
            near = min(geo.GAZETTEER, key=lambda g: geo.km(point, (g["lat"], g["lon"])))
            loc = {"name": near["name"], "source": "the shared location, rounded to about 1 km"}
        elif hits:
            point = (hits[0]["lat"], hits[0]["lon"])
            loc = {"name": hits[0]["name"], "source": "area name matched to the gazetteer; position approximate"}
        if not point:
            return None, []
        official = dm.official_shelters(self.store)
        pts = {**{k: v for k, v in self.demand.locations().items() if k.startswith("shelter:")}, **{k: v for k, v in self.demand.coords().items() if k.startswith("shelter:")}}
        out = []
        for k, v in pts.items():
            code = k.split(":", 1)[1]
            dist = geo.km(point, (v["lat"], v["lon"]))
            if dist <= vr.REPORT_NEAR_SHELTER_KM and code in official:
                out.append({"code": code, "name": official[code]["name"], "km": round(dist, 2)})
        return loc, sorted(out, key=lambda m: m["km"])[:5]

    def track_report(self, ref, token, ip):
        """What a citizen may see about their report: a status in plain words. No location, no matched shelter, no officer, no urgency level."""
        d = self.demand
        if not d.check_free(f"trk:{ip}", "track"):
            raise AuthError("Too many attempts. Try again later.", 429, "rate_limited", retry_after=300)
        row = self.ap.report_track_get(ref, token) if isinstance(ref, str) else None
        rep = d.report(ref) if row else None
        if not row or not rep:
            d.hit(f"trk:{ip}", "track")
            raise AuthError("We could not find a report with those details.", 404, "not_found")
        label = {"new": "Received. A Duty Officer will review it as an unverified lead.", "reviewed": "Reviewed by a Duty Officer.",
                 "follow_up": "A Duty Officer is following this up.", "dismissed": "Closed after review."}[rep["status"]]
        if row["escalated"] and rep["status"] == "new":
            label = "Received and marked for urgent review by a Duty Officer."
        steps = [{"label": "Report received", "time": rep["created"]}]
        if row["escalated"]:
            steps.append({"label": "Marked for urgent review", "time": rep["created"]})
        if rep["status"] != "new":
            steps.append({"label": {"reviewed": "Reviewed", "follow_up": "Follow-up started", "dismissed": "Closed"}[rep["status"]], "time": rep["updated"]})
        return {"reference": ref, "kind": "citizen_report", "status": rep["status"], "status_label": label, "submitted": rep["created"], "timeline": steps,
                "note": "A report is a lead, not a request for blankets. Nothing is dispatched until a shelter or another authorised party confirms demand."}

    def track_request(self, ref, token, ip):
        """The existing request tracking, plus (for a verified request) the receipt codes of loads on their way to this shelter and the
        option to report a problem with a delivery."""
        out = dm.track(self.demand, self.store, ref, token, ip)
        req = self.demand.request(ref)
        if req and req["status"] == "verified" and (req["verification"] or {}).get("site_key"):
            out["deliveries"] = self.verify.shelter_view(req["verification"]["site_key"])
            out["delivery_note"] = ("When a volunteer arrives, give them the code for their delivery only after you have counted what they hand over. "
                                    "Each code works once. If something is wrong, report a problem instead of giving the code.")
        return out

    def shelter_dispute(self, ref, token, delivery, reason, ip):
        dm.track(self.demand, self.store, ref, token, ip)   # same checks: right reference, right secret, rate limit
        req = self.demand.request(ref)
        site = (req["verification"] or {}).get("site_key") if req else None
        doc = self.store.get()
        t = next((x for x in doc["trips"].values() if x.get("id") == delivery), None)
        if not site or not t or t["site"] != site:
            raise AuthError("That delivery is not on its way to this shelter.", 404, "not_found")
        return self.verify.dispute("shelter", delivery, reason, f"shelter:{ref}")

    # ================================================================== 6. inventory updates
    def _supplier_view(self, ident):
        return access.view_for(ident, self.store.get(), self.auth)

    def guard_count(self, ident, req):
        """Before a supplier's `count` is executed. Returns None to let it proceed, or the reply to send instead (a duplicate, or a count held
        for an officer). Executing it is still the ordinary command, with every ownership and inventory check it always had."""
        if not self.on("inventory") or ident.role != "supplier" or not isinstance(req, dict) or req.get("action") != "count":
            return None
        try:
            name = plan.place(req.get("name"))
        except plan.Conflict:
            return None   # the board gives the proper message
        key = name.casefold()
        qty, until = req.get("quantity"), req.get("until")
        doc = self.store.get()
        plan.upgrade(doc)
        prev_row = doc["hubs"].get(key)
        hubs, _ = plan.numbers(doc, self.now())
        committed = hubs[key]["committed"] if key in hubs else 0
        hist = [{"qty": h["qty"], "time": h["time"], "until": h["until"]} for h in self.ap.stock_history(key, 3)]
        facts = {"hub": key, "qty": qty, "prev": prev_row["quantity"] if prev_row else None, "until": until, "history": hist, "committed": committed}
        now = self.now()
        verdict = vr.finish("inventory_update", f"{key}/{req.get('id', '')}", vr.inventory_rules(facts, now), now, subject=f"{name}: count {qty}")
        dec = verdict["decision"]
        if dec == "auto_approved":
            with self._plock:
                if len(self._pending) > 500:
                    self._pending.clear()
                self._pending[(ident.id, req.get("id"))] = (verdict, facts["prev"])
            return None
        ev = self.record_eval(verdict, actor=ident.code, task=False if dec in ("duplicate", "rejected") else None)
        if dec == "rejected":   # the board's own validation gives the supplier the same refusal it always did; the evaluation is kept for the audit trail
            return None
        view = self._supplier_view(ident)
        if dec == "duplicate":
            return {"code": 200, "reason": "duplicate", "message": "This is the same count you sent a moment ago. Nothing changed.", "backend": self.store.name, "state": view}
        cmd = {k: v for k, v in req.items() if not k.startswith("_")}
        self.ap.hold(ev["id"], "inventory_update", {**cmd, "by": ident.code, "name": name, "organisation": ident.display_name}, ident.id)
        self.ap.stock_add(key, qty if type(qty) is int else 0, facts["prev"], until, ident.code, "supplier_reported", req.get("id"), "held", ev["id"])
        return {"code": 409, "reason": "held_for_review", "backend": self.store.name, "state": view,
                "message": "This count is unusually different from the last one, so a Duty Officer will confirm it before it is used for planning. Nothing was changed on the board."}

    def after_count(self, ident, req, res):
        """After a supplier's `count` ran: keep the stock history with its provenance, and record the evaluation of what was published."""
        if not self.on("inventory") or ident.role != "supplier" or req.get("action") != "count":
            return
        with self._plock:
            verdict, prev = self._pending.pop((ident.id, req.get("id")), (None, None))
        try:
            key = plan.place(req.get("name")).casefold()
        except plan.Conflict:
            return
        if res.get("code") == 200 and res.get("reason") != "duplicate":
            self.ap.stock_add(key, req["quantity"], prev, req.get("until"), ident.code, "supplier_reported", req.get("id"), "published", verdict["record_id"] if verdict else "")
            if verdict:
                verdict["subject"] += " (published as supplier-reported stock)"
                self.record_eval(verdict, actor=ident.code, task=False)
            self.ap.stock_clear_verified(key)   # a newer supplier count is no longer the one an officer physically verified
            self.board_changed("stock")
        elif verdict:
            now = self.now()
            v = vr.finish("inventory_update", verdict["record_id"], [vr.rule("I1", "valid_quantity", "Accepted by the inventory rules", False,
                          f"The board refused this count: {res.get('message') or res.get('reason')}", "reject")], now, subject=verdict["subject"])
            self.record_eval(v, actor=ident.code, task=False)

    # ================================================================== officer actions
    def act(self, officer, eid, action, reason, payload=None):
        """Review, override or revoke a decision. `reason` is required and stored. Returns the updated evaluation."""
        ev = self.ap.evaluation(eid)
        if not ev:
            raise Refused("Evaluation not found.", "not_found", 404)
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise Refused("Give a reason of at least 5 characters. It is recorded with the decision.", "reason")
        if action not in ("approve", "reject", "revoke", "review", "dismiss", "resolve"):
            raise Refused("Unknown action.", "action")
        kind, rid = ev["kind"], ev["record_id"]
        handler = {"supplier_registration": self._act_account, "volunteer_registration": self._act_account, "shelter_request": self._act_request,
                   "citizen_report": self._act_report, "inventory_update": self._act_inventory, "delivery_confirmation": self._act_delivery}[kind]
        state = handler(officer, ev, action, reason, payload or {})
        out = self.ap.set_review(eid, state, officer.code, action, reason)
        self.ap.close_tasks(kind, rid, officer.code, f"{action}: {reason}"[:200])
        if action == "approve":
            self.board_changed("officer_approval")
        return out

    def _act_account(self, officer, ev, action, reason, payload):
        aid = ev["record_id"]
        if action == "approve":
            if ev["decision"] == "auto_approved":
                raise Refused("This was already approved automatically. Use revoke to withdraw it.", "state", 409)
            self.auth.set_status(officer.id, aid, "active")
            if ev["kind"] == "volunteer_registration":
                self.ap.contact_mark_verified(aid, officer.code, "officer")
            return "overridden"
        if action == "reject":
            self.auth.set_status(officer.id, aid, "rejected")
            return "overridden"
        if action == "revoke":
            if ev["decision"] != "auto_approved":
                raise Refused("Only an automatic approval can be revoked.", "state", 409)
            self.auth.set_status(officer.id, aid, "suspended")
            return "revoked"
        if action in ("review", "dismiss", "resolve"):
            return "resolved"

    def _act_request(self, officer, ev, action, reason, payload):
        ref = ev["record_id"].split("/")[0]
        if action == "reject":
            dm.act(self.demand, self.store, "reject", {"ref": ref, "note": reason}, officer)
            return "overridden"
        if action == "revoke":
            if ev["decision"] != "auto_approved":
                raise Refused("Only an automatic approval can be revoked.", "state", 409)
            dm.act(self.demand, self.store, "reconfirm", {"ref": ref, "note": f"Automatic approval revoked: {reason}", "public_note": "Please reconfirm this requirement."}, officer)
            return "revoked"
        if action == "approve":
            raise Refused("Approve a request in the Verification Queue, where you confirm the quantity and how you verified it.", "use_queue", 409)
        return "resolved"

    def _act_report(self, officer, ev, action, reason, payload):
        op = {"review": "review", "resolve": "review", "approve": "follow_up", "dismiss": "dismiss", "reject": "dismiss"}.get(action)
        if not op:
            raise Refused("A citizen report can be reviewed, followed up or dismissed.", "action")
        dm.act_report(self.demand, op, {"ref": ev["record_id"], "note": reason}, officer)
        return "resolved"

    def _act_inventory(self, officer, ev, action, reason, payload):
        held = self.ap.held(ev["id"])
        if action == "approve":
            if not held or held["status"] != "held":
                raise Refused("There is no held count to publish.", "state", 409)
            if not self.ap.held_take(ev["id"], "published"):
                raise Refused("This count was already decided.", "state", 409)
            cmd = held["command"]
            res = service.execute(self.store, {**{k: v for k, v in cmd.items() if not k.startswith("_")}, "version": self.store.get()["version"]})
            if res["code"] != 200:
                with self.ap.tx() as db:   # nothing was published: the count stays held for another decision
                    db.execute("UPDATE held SET status='held' WHERE id=?", (ev["id"],))
                raise Refused(res["message"] or "The board refused the count.", res["reason"] or "refused", 409)
            with self.ap.tx() as db:
                db.execute("UPDATE stock_history SET status='published' WHERE evaluation=?", (ev["id"],))
            self.board_changed("stock")
            return "overridden"
        if action in ("reject", "dismiss"):
            if held and self.ap.held_take(ev["id"], "dropped"):
                with self.ap.tx() as db:
                    db.execute("UPDATE stock_history SET status='dropped' WHERE evaluation=?", (ev["id"],))
            return "overridden"
        if action == "revoke":
            if ev["decision"] != "auto_approved":
                raise Refused("Only a published count can be revoked.", "state", 409)
            key = ev["record_id"].split("/")[0]
            rows = [r for r in self.ap.stock_history(key, 5) if r["status"] == "published"]
            doc = self.store.get()
            if key not in doc["hubs"]:
                raise Refused("That collection point is not on the board.", "not_found", 404)
            at = next((i for i, r in enumerate(rows) if r["evaluation"] in (ev["id"], ev["record_id"])), 0)   # the count being revoked
            if rows and rows[at]["prev"] is not None:
                restore = rows[at]["prev"]                       # the figure the board held before that count
            else:
                restore = rows[at + 1]["qty"] if len(rows) > at + 1 else 0
            name = doc["hubs"][key]["name"]
            until = (self.now() + timedelta(hours=12)).isoformat(timespec="seconds")
            cmd = {"action": "count", "name": name, "quantity": restore, "until": until, "confirmed": True, "by": officer.code, "item": "blankets", "city": "delhi",
                   "reason": f"Supplier count revoked by an officer: {reason}"[:160], "id": f"rv-{_sha(ev['id'], restore)[:20]}", "version": doc["version"]}
            res = service.execute(self.store, cmd)
            if res["code"] != 200 and res["reason"] != "duplicate":
                raise Refused(res["message"] or "The board refused the restored count.", res["reason"] or "refused", 409)
            self.ap.stock_add(key, restore, doc["hubs"][key]["quantity"], until, officer.code, "officer_restored", cmd["id"], "published", ev["id"])
            self.board_changed("stock")
            return "revoked"
        return "resolved"

    def _act_delivery(self, officer, ev, action, reason, payload):
        did = (ev["extra"] or {}).get("dispute")
        if did and action in ("resolve", "approve", "dismiss", "review"):
            self.verify.resolve_dispute(officer.code, did, reason)
        elif action in ("revoke", "reject"):
            raise Refused("A recorded delivery event cannot be rewritten. Use Delivery Tracking to redirect, return or reconcile the load.", "ledger", 409)
        return "resolved"

    # ================================================================== delivery verification: gate, disputes, explanation
    DIRECT = ("pick", "journey_pick", "receive")

    def verification_gate(self, ident, req, store_name=""):
        """Strict mode: a supplier or volunteer cannot confirm a handover or a receipt with a button. Those steps go through the one-time
        codes (`/api/verify/...`). Officers keep the direct commands (they are accountable and audited). Returns the refusal reply or None."""
        if ident.role == "duty_officer" or not isinstance(req, dict) or req.get("action") not in self.DIRECT:
            return None
        if self.settings().get("delivery_verification") != "required":
            return None
        return {"code": 409, "reason": "verification_required", "backend": store_name or self.store.name,
                "message": "This step is confirmed with a one-time code, not a button, so it cannot be done from a distance. "
                           "Use the code flow on your Deliveries screen.", "state": None}

    def dispute_by(self, ident, unit, reason):
        doc = self.store.get()
        plan.upgrade(doc)
        me, mine, ok = access.key_of(ident.code), (self.auth.owned("hub", ident.id) if ident.role == "supplier" else set()), False
        for key, t in doc["trips"].items():
            if unit in (t.get("id"), t.get("journey")):
                ok = ok or (ident.role == "volunteer" and plan.driver_of(key, t) == me) or (ident.role == "supplier" and t["hub"] in mine)
        if not ok:
            raise Refused("You can only report a problem with your own deliveries.", "ownership", 403)
        return self.verify.dispute(ident.role, unit, reason, ident.code)

    def explain_alert(self, eid):
        """Advisory plain-language text for an officer. Stored nowhere, read by no rule."""
        ev = self.ap.evaluation(eid)
        if not ev:
            raise Refused("Evaluation not found.", "not_found", 404)
        from ai_provider import RulesAdvisory, ProviderUnavailable
        try:
            if self.advisory is None:
                raise ProviderUnavailable("No advisory provider is configured.")
            out, who = self.advisory.explain_alert(ev), self.advisory.name
        except ProviderUnavailable:
            out, who = RulesAdvisory().explain_alert(ev), RulesAdvisory.name
        return {"text": out["summary"], "provider": who, "advisory": True, "note": "Advisory text only. The rules above decided; nothing here approved or changed anything."}

    # ================================================================== views for the officer dashboard
    def summary(self):
        counts = self.ap.counts()
        by = counts["by_decision"]
        tasks = self.ap.tasks("open", 50)
        return {"mode": {"demo": self.demo, "simulated": self.demo}, "settings": self.settings(), "counts": counts,
                "buckets": {"auto_approved": by.get("auto_approved", 0), "pending_verification": by.get("pending_verification", 0), "flagged": by.get("flagged", 0),
                            "rejected": by.get("rejected", 0), "duplicate": by.get("duplicate", 0), "escalated": by.get("escalated", 0)},
                "runs": self.ap.run_counts(), "tasks": tasks, "urgent_tasks": sum(1 for t in tasks if t["priority"] == "urgent"),
                "providers": {"contact": self.contact.label if self.contact else "none", "advisory": self.advisory.label if self.advisory else "none"},
                "dispatch": self.last_dispatch}

    def listing(self, query):
        bucket = query.get("bucket") or ""
        kw = {"kind": query.get("kind") or None, "q": query.get("q") or None}
        if bucket == "urgent":
            rows = self.ap.evaluations(urgent=True, state="active", limit=100, **kw)
            rows = [r for r in rows if r["decision"] not in ("auto_approved", "rejected")]
        elif bucket == "overridden":
            rows = self.ap.evaluations(state="overridden", limit=100, **kw) + self.ap.evaluations(state="revoked", limit=100, **kw)
        elif bucket in vr.DECISIONS:
            rows = self.ap.evaluations(decision=bucket, limit=100, **kw)
        else:
            rows = self.ap.evaluations(limit=100, **kw)
        return {"items": [self._brief(r) for r in rows], "bucket": bucket}

    def _brief(self, r):
        return {"id": r["id"], "kind": r["kind"], "kind_label": vr.KIND_LABEL[r["kind"]], "record_id": r["record_id"], "subject": r["subject"], "time": r["time"] if "time" in r else r["created"],
                "decision": r["decision"], "decision_label": vr.DECISION_LABEL[r["decision"]], "urgent": r["urgent"], "state": r["state"], "rule_outcome": r["rule_outcome"],
                "next_action": r["next_action"], "actor": r["actor"], "simulated": r["simulated"], "review": r["review"] or None}

    def detail(self, eid):
        ev = self.ap.evaluation(eid)
        if not ev:
            raise Refused("Evaluation not found.", "not_found", 404)
        history = [self._brief(h) for h in self.ap.history_of(ev["kind"], ev["record_id"])]
        advice = self.ap.advice_get(ev["record_id"]) if ev["kind"] == "citizen_report" else None
        held = self.ap.held(eid) if ev["kind"] == "inventory_update" else None
        return {**ev, "kind_label": vr.KIND_LABEL[ev["kind"]], "decision_label": vr.DECISION_LABEL[ev["decision"]], "history": history,
                "advisory": advice and {"provider": advice["provider"], "labels": advice["labels"], "summary": advice["summary"], "note": "Advisory text only. No rule used it."},
                "held": bool(held and held["status"] == "held"), "audit": self.ap.audit_rows(30, record_id=ev["record_id"]),
                "can": self._can(ev, held)}

    def _can(self, ev, held):
        k, d, s = ev["kind"], ev["decision"], ev["state"]
        if s != "active":
            return []
        if k in ("supplier_registration", "volunteer_registration"):
            return ["revoke"] if d == "auto_approved" else ["approve", "reject"]
        if k == "shelter_request":
            return ["revoke"] if d == "auto_approved" else ["reject"]
        if k == "citizen_report":
            return ["review", "dismiss"]
        if k == "inventory_update":
            return ["revoke"] if d == "auto_approved" else (["approve", "reject"] if held and held["status"] == "held" else [])
        if k == "delivery_confirmation":
            return ["resolve"] if (ev["extra"] or {}).get("dispute") else []
        return []

    def history(self, limit=100):
        return {"audit": self.ap.audit_rows(limit)}

    # ---- the verified-organisation register
    def orgs(self):
        return {"orgs": self.ap.orgs()}

    def add_org(self, officer, body):
        org = self.ap.add_org(body.get("name"), body.get("org_type"), body.get("registration_ref"), body.get("evidence"), officer.code)
        return {"org": org}

    def issue_enrolment(self, officer, body):
        return self.ap.create_enrolment(str(body.get("org") or ""), officer.code, body.get("note") or "")

    # ---- stock and its provenance
    def stock_overview(self):
        doc = self.store.get()
        plan.upgrade(doc)
        officers = {a["code"].casefold() for a in self.auth.list_accounts("duty_officer")}
        rows = []
        for key, h in sorted(doc["hubs"].items()):
            last = next(iter(self.ap.stock_history(key, 1)), None)
            ver = self.ap.stock_verified_row(key)
            by = h.get("by") or ""
            prov = last["provenance"] if last else ("officer_entered" if by.casefold() in officers else "supplier_reported" if by else "unrecorded")
            if ver and ver.get("reported") == h.get("reported"):
                prov = "physically_verified"
            rows.append({"hub": key, "name": h["name"], "organisation": h.get("organisation", ""), "on_hand": h["quantity"], "reported": h["reported"], "until": h["until"], "by": by,
                         "provenance": prov, "label": PROVENANCE[prov], "verified": ver and {"by": ver["by"], "time": ver["time"], "qty": ver["qty"], "note": ver["note"]} if prov == "physically_verified" else None,
                         "history": [{"qty": x["qty"], "time": x["time"], "by": x["by"], "provenance": x["provenance"], "status": x["status"]} for x in self.ap.stock_history(key, 5, False)]})
        return {"hubs": rows, "legend": PROVENANCE}

    def verify_stock(self, officer, body):
        key = access.key_of(body.get("hub") or "")
        doc = self.store.get()
        if key not in doc["hubs"]:
            raise Refused("Choose a collection point on the board.", "not_found", 404)
        if body.get("attested") is not True:
            raise Refused("Confirm that you checked this stock in person.", "attest")
        note = " ".join(str(body.get("note") or "").split())
        if len(note) < 5:
            raise Refused("Describe how it was checked (at least 5 characters).", "note")
        h = doc["hubs"][key]
        self.ap.stock_verify(key, h["quantity"], officer.code, note, h["reported"])
        return {"hub": key, "qty": h["quantity"], "provenance": "physically_verified"}

    # ================================================================== dispatch
    def board_changed(self, why):
        """Something that can change the plan happened. Re-plan shortly (debounced), unless dispatch is off."""
        if self.routes is None or self.settings().get("dispatch") == "off" or not self.background:
            return
        with self._dlock:
            if self._timer is not None:
                self._again = True
                return
            self._timer = threading.Timer(1.5, self._dispatch_job, args=(why,))
            self._timer.daemon = True
            self._timer.start()

    def _dispatch_job(self, why):
        try:
            self.run_dispatch(why)
        except Exception as exc:
            self._error("dispatch", exc)
        finally:
            with self._dlock:
                again, self._timer, self._again = self._again, None, False
            if again:
                self.board_changed("repeat")

    def run_dispatch(self, trigger="manual", actor="rule-engine", focus=None):
        import dispatch
        out = dispatch.run(self, trigger, actor, focus)
        self.last_dispatch = out
        return out

    def dispatch_view(self):
        return {"last": self.last_dispatch, "log": self.ap.dispatch_log(30), "mode": self.settings().get("dispatch")}

    # ================================================================== extras for the shell
    def extend_notifications(self, notes):
        """Open tasks appear in the Duty Officer's existing in-app notification list. Nothing is sent anywhere."""
        out = list(notes)
        tasks = self.ap.tasks("open", 30)
        urgent = [t for t in tasks if t["priority"] == "urgent"]
        for t in urgent[:5]:
            out.insert(0, {"severity": "critical", "title": t["title"], "detail": t["next_action"][:140], "route": "automation"})
        rest = [t for t in tasks if t["priority"] != "urgent"]
        if rest:
            out.append({"severity": "info", "title": f"{len(rest)} item{'s' if len(rest) != 1 else ''} waiting in Approval Automation", "detail": "Records the rules could not verify on their own.", "route": "automation"})
        return out

    def directory_extra(self, pending):
        """The current evaluation of each pending account, for the existing Approval Requests screen."""
        for a in pending:
            kind = {"supplier": "supplier_registration", "volunteer": "volunteer_registration"}.get(a["role"])
            ev = self.ap.current(kind, a["id"]) if kind else None
            a["evaluation"] = ev and {"id": ev["id"], "decision": ev["decision_label"] if "decision_label" in ev else vr.DECISION_LABEL[ev["decision"]], "explanation": ev["explanation"][:4], "next_action": ev["next_action"]}
        return pending


PROVENANCE = {
    "supplier_reported": "Supplier-reported: the supplier's own count, not independently checked",
    "physically_verified": "Physically verified: an officer checked this stock in person",
    "officer_entered": "Officer-entered: recorded by a Duty Officer",
    "officer_restored": "Officer-restored: a revoked count was reverted by an officer",
    "unrecorded": "Source not recorded",
}
