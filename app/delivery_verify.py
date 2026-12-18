"""Phase 5B.2: confirming a delivery with single-use one-time codes.

Why codes. A button press says "I did it". A code says "the other party was there": it is shown to one person and has to be typed by
the other, so a step cannot be confirmed from a distance, by the wrong party, or twice. GPS never decides anything here.

The four steps (each uses the ordinary board command, so ownership, atomic claims, idempotency and the inventory rules are the ones
that already exist)

    handover    the volunteer's screen shows a 6-digit code. The SUPPLIER who owns the stock types it with the quantity handed over.
    collection  the signed-in VOLUNTEER confirms the quantity they received. When both agree, `pick` (or `journey_pick`) runs once.
                If they disagree, nothing moves and an officer is asked.
    receipt     the SHELTER's tracking page (reference + tracking secret) shows a 6-digit code. The VOLUNTEER types it with the
                quantity the shelter received. A partial receipt issues a new code for the rest. `receive` runs once.
    return      the volunteer's screen shows a code when a load is being returned. The SUPPLIER types it with the quantity back.
                `return` runs once and the collection point is flagged for a fresh count, as it always was.

A code is derived from a server secret (never stored in clear), expires, is locked after five wrong attempts and can be used once. A
retry of an identical request that already succeeded gets the same answer and changes nothing; the same code with different details
is refused. A failed board command never spends a code.

No role is added. The shelter has no account: holding its tracking secret (given only to the requester) is what lets it see the code.
"""

from datetime import datetime

import plan
import service
import verification_rules as vr
from auth import Identity
from access import key_of
from approvals import OTP_MAX_ATTEMPTS, Refused

SYSTEM = Identity(id="system-rules", role="duty_officer", status="active", display_name="Automated rules", code="AUTO-RULES", email_masked="", profile={}, csrf="")


def _fail(message, reason="invalid", status=400):
    return Refused(message, reason, status)


class DeliveryVerifier:
    def __init__(self, store, auth, approvals, record, clock=plan.current):
        """`record(verdict, actor, task=None)` stores an evaluation (and optionally opens an officer task) and returns it."""
        self.store, self.auth, self.ap, self.record, self.clock = store, auth, approvals, record, clock

    # ------------------------------------------------------------------ units
    def unit(self, doc, unit, per_delivery=False):
        """Describe what `unit` is: a delivery (DL-…) or a whole multi-stop journey (JR-…). A stop of a journey is a unit of its own only for the
        steps that are per delivery (receipt, return); handover is confirmed once for the whole journey."""
        if not isinstance(unit, str):
            raise _fail("Unknown delivery.", "not_found", 404)
        if unit.startswith("JR-"):
            j = (doc.get("journeys") or {}).get(unit)
            stops = sorted(((k, t) for k, t in doc["trips"].items() if t.get("journey") == unit), key=lambda kt: kt[1].get("seq", 1))
            if not j or not stops:
                raise _fail("That journey is not active.", "not_found", 404)
            return {"type": "journey", "id": unit, "driver": j["driver"], "hub": j["hub"], "stops": stops, "state": stops[0][1]["state"],
                    "qty": sum(t["qty"] for _, t in stops), "remaining": sum(plan.remaining(t) for _, t in stops), "site": None}
        try:
            key, t = plan.find_trip(doc, {"delivery": unit})
        except plan.Conflict as exc:
            raise _fail(str(exc), "not_found", 404)
        if t.get("journey") and not per_delivery:
            raise _fail("This load belongs to a multi-stop trip. Handover is confirmed once for the whole trip; receipts are confirmed per shelter.", "journey", 409)
        return {"type": "delivery", "id": unit, "driver": plan.driver_of(key, t), "hub": t["hub"], "stops": [(key, t)], "state": t["state"], "qty": t["qty"],
                "remaining": plan.remaining(t), "site": t["site"], "trip": t, "key": key}

    def _receipt_trip(self, doc, did):
        try:
            key, t = plan.find_trip(doc, {"delivery": did})
        except plan.Conflict as exc:
            raise _fail(str(exc), "not_found", 404)
        return key, t

    # ------------------------------------------------------------------ evaluations
    def _evaluate(self, stage, unit, qty, token_state, party_ok, lo, hi, other, dispute, subject, actor, seq=0, escalate=False, task=None, extra=None):
        now = self.clock()
        facts = {"stage": stage, "unit": unit, "token": {"state": token_state}, "qty": qty, "lo": lo, "hi": hi, "other": other, "dispute": bool(dispute), "party_ok": party_ok}
        v = vr.finish("delivery_confirmation", f"{unit}/{stage}/{seq}", vr.delivery_rules(facts, now), now, subject=subject, urgent=escalate,
                      escalate=False, extra={"stage": stage, "unit": unit, **(extra or {})})
        return self.record(v, actor, task)

    # ------------------------------------------------------------------ what each person sees
    def volunteer_view(self, identity):
        """The codes this volunteer shows to others. A code is shown only to the volunteer who holds the delivery."""
        doc = self.store.get()
        me, out, seen = key_of(identity.code), [], set()
        for key, t in doc["trips"].items():
            if plan.driver_of(key, t) != me:
                continue
            unit = t.get("journey") or t["id"]
            if t["state"] == "reserved" and unit not in seen:
                seen.add(unit)
                out.append(self._unit_row(doc, unit, "handover"))
            elif t["state"] == "returning":
                out.append(self._unit_row(doc, t["id"], "return"))
        return {"codes": out, "ttl": "A code is single-use and expires. Show it only to the person handing over or receiving the goods."}

    def _unit_row(self, doc, unit, stage):
        u = self.unit(doc, unit, per_delivery=stage != "handover")
        row = self.ap.otp_ensure(unit, stage)
        spent = row["used_at"] is not None
        sup = self.ap.stage_get(unit, "handover", "supplier") if stage == "handover" else None
        vol = self.ap.stage_get(unit, "handover", "volunteer") if stage == "handover" else None
        d = self.ap.dispute_for(unit)
        return {"unit": unit, "kind": u["type"], "stage": stage, "label": vr.STAGE_LABEL[stage], "qty": u["remaining"] if stage == "return" else u["qty"],
                "code": None if spent or row["locked"] else self.ap.otp_code(row), "expires": row["expires"], "locked": bool(row["locked"]), "used": spent,
                "attempts_left": max(0, OTP_MAX_ATTEMPTS - row["attempts"]), "supplier_confirmed": sup and {"qty": sup["qty"], "time": sup["time"]},
                "volunteer_confirmed": vol and {"qty": vol["qty"], "time": vol["time"]}, "dispute": bool(d), "stops": len(u["stops"])}

    def supplier_view(self, identity):
        """Handovers and returns waiting at this supplier's collection points. The code is NOT shown here: the volunteer holds it."""
        doc = self.store.get()
        mine = self.auth.owned("hub", identity.id)
        rows, seen = [], set()
        for key, t in doc["trips"].items():
            if t["hub"] not in mine:
                continue
            stage = "handover" if t["state"] == "reserved" else "return" if t["state"] == "returning" else None
            unit = (t.get("journey") or t["id"]) if stage == "handover" else t["id"]
            if not stage or (unit, stage) in seen:
                continue
            seen.add((unit, stage))
            u = self.unit(doc, unit, per_delivery=stage != "handover")
            row = self.ap.otp_ensure(unit, stage)
            sup = self.ap.stage_get(unit, "handover", "supplier") if stage == "handover" else None
            vol = self.ap.stage_get(unit, "handover", "volunteer") if stage == "handover" else None
            rows.append({"unit": unit, "kind": u["type"], "stage": stage, "label": vr.STAGE_LABEL[stage], "volunteer": u["driver"], "hub": u["hub"],
                         "qty": u["remaining"] if stage == "return" else u["qty"], "locked": bool(row["locked"]), "expires": row["expires"],
                         "attempts_left": max(0, OTP_MAX_ATTEMPTS - row["attempts"]), "supplier_confirmed": sup and {"qty": sup["qty"]},
                         "volunteer_confirmed": vol and {"qty": vol["qty"]}, "dispute": bool(self.ap.dispute_for(unit)),
                         "stops": len(u["stops"])})
        return {"units": rows}

    def shelter_view(self, site_key):
        """For the requester's tracking page: the receipt code of each load in transit to this shelter."""
        doc = self.store.get()
        out = []
        for key, t in doc["trips"].items():
            if t["site"] != site_key or t["state"] != "moving":
                continue
            row = self.ap.otp_ensure(t["id"], "receipt")
            spent = row["used_at"] is not None
            out.append({"delivery": t["id"], "in_transit": plan.remaining(t), "received_so_far": t.get("delivered", 0),
                        "code": None if spent or row["locked"] else self.ap.otp_code(row), "locked": bool(row["locked"]), "expires": row["expires"],
                        "dispute": bool(self.ap.dispute_for(t["id"]))})
        return out

    # ------------------------------------------------------------------ board command, idempotent
    def _board(self, identity, cmd):
        cid = cmd["id"]
        if service.find_request(self.store.get(), cid) is not None:
            return {"code": 200, "reason": "duplicate", "message": "Already recorded."}
        res = None
        for _ in range(3):
            res = service.secure_execute(self.store, self.auth, identity, {**cmd, "version": self.store.get()["version"], "confirmed": True})
            if res["reason"] not in ("stale_revision", "contention"):
                break
        return {"code": res["code"], "reason": res["reason"], "message": res.get("message", "")}

    # ------------------------------------------------------------------ 1. supplier handover
    def handover(self, identity, unit, code, qty):
        if identity.role != "supplier":
            raise _fail("Only the supplier who holds the stock confirms a handover.", "role", 403)
        doc = self.store.get()
        u = self.unit(doc, unit)
        if u["hub"] not in self.auth.owned("hub", identity.id):
            raise _fail("You can only confirm handover of your own stock.", "ownership", 403)
        kind, outcome = self.ap.otp_replay(unit, "handover", code, identity.id, qty)
        if kind == "replay":   # the same supplier repeating the same confirmation: same answer, and the pickup is retried if it had not run yet
            again = self._finish_collection(unit, u, qty) if u["state"] == "reserved" else {"done": {"collected": True}}
            if again.get("error"):
                raise Refused(again["error"], again["reason"], 409)
            return {**outcome, **again["done"], "duplicate": True}
        if kind == "used":
            raise _fail("That code was already used.", "code_used", 409)
        if u["state"] != "reserved":
            raise _fail("This load is not waiting for collection.", "invalid_transition", 409)
        d = self.ap.dispute_for(unit)
        lo, hi = (1, u["qty"]) if u["type"] == "delivery" else (u["qty"], u["qty"])
        state, row = self.ap.otp_check(unit, "handover", code)
        subject = f"Handover {unit}"
        if state in ("none", "wrong"):
            raise _fail("That code is not correct." if state == "wrong" else "No code is active for this load.", "wrong_code" if state == "wrong" else "none", 400 if state == "wrong" else 409)
        if state in ("locked", "expired", "used"):
            self._evaluate("handover", unit, qty, state, True, lo, hi, None, d, subject + " (code refused)", identity.code, row["seq"] if row else 0, escalate=state == "locked",
                           task={"title": f"Handover code locked for {unit}", "priority": "urgent", "route": "deliveries"} if state == "locked" else None)
            raise Refused({"locked": f"The code is locked after {OTP_MAX_ATTEMPTS} wrong attempts. A Duty Officer can issue a new one.", "expired": "The code has expired. A Duty Officer can issue a new one.",
                           "used": "That code was already used."}[state], f"code_{state}", 423 if state == "locked" else 410 if state == "expired" else 409)
        vol = self.ap.stage_get(unit, "handover", "volunteer")
        other = {"qty": vol["qty"]} if vol and vol["result"] == "confirmed" else None
        mismatch = bool(other and other["qty"] != qty)
        ev = self._evaluate("handover", unit, qty, "ok", True, lo, hi, other, d, f"{subject}: {qty} handed over", identity.code, row["seq"],
                            task={"title": f"Handover quantities differ for {unit}", "priority": "normal", "route": "deliveries"} if mismatch else None)
        if ev["decision"] == "rejected":
            raise Refused("; ".join(r["detail"] for r in ev["rules"] if not r["passed"]) or "The quantity is not valid.", "invalid", 400)
        if ev["decision"] != "auto_approved":
            if mismatch and not d:
                self.ap.dispute_open(unit, "handover", identity.code, "supplier", f"Supplier says {qty}, volunteer says {other['qty']}.")
            raise Refused("The quantities do not agree, or a dispute is open. A Duty Officer has been asked to resolve it. Nothing was moved.", "disputed", 409)
        if not self.ap.otp_claim(row["id"], identity.id):
            raise _fail("This code is being used by another request. Try again in a moment.", "busy", 409)
        # The code has done its job: it proved that the volunteer was with the supplier. Spend it now; the pickup runs once both parties agree.
        self.ap.stage_set(unit, "handover", "supplier", qty, identity.code)
        out = {"unit": unit, "stage": "handover", "qty": qty, "evaluation": _short(ev), "collected": False}
        self.ap.otp_spend(row["id"], identity.id, qty, out)
        self.ap.audit(identity.code, "handover_confirmed_by_supplier", "delivery_confirmation", unit, ev["id"], {"qty": qty})
        res = self._finish_collection(unit, u, qty)
        if res.get("error"):
            raise Refused(res["error"], res["reason"], 409)
        return {**out, **res["done"]}

    # ------------------------------------------------------------------ 2. volunteer collection
    def collect(self, identity, unit, qty):
        if identity.role != "volunteer":
            raise _fail("Only the volunteer who carries the load confirms collection.", "role", 403)
        doc = self.store.get()
        u = self.unit(doc, unit)
        if u["driver"] != key_of(identity.code):
            raise _fail("You can only act on your own assignments.", "ownership", 403)
        mine = self.ap.stage_get(unit, "handover", "volunteer")
        if u["state"] != "reserved":
            if mine and mine["result"] == "confirmed":
                return {"unit": unit, "stage": "collection", "qty": mine["qty"], "duplicate": True, "collected": True}
            raise _fail("This load is not waiting for collection.", "invalid_transition", 409)
        lo, hi = (1, u["qty"]) if u["type"] == "delivery" else (u["qty"], u["qty"])
        d = self.ap.dispute_for(unit)
        sup = self.ap.stage_get(unit, "handover", "supplier")
        other = {"qty": sup["qty"]} if sup and sup["result"] == "confirmed" else None
        mismatch = bool(other and other["qty"] != qty)
        ev = self._evaluate("collection", unit, qty, "ok", True, lo, hi, other, d, f"Collection {unit}: {qty} received", identity.code, 0,
                            task={"title": f"Collection quantities differ for {unit}", "priority": "normal", "route": "deliveries"} if mismatch else None)
        if ev["decision"] == "rejected":
            raise Refused("; ".join(r["detail"] for r in ev["rules"] if not r["passed"]) or "The quantity is not valid.", "invalid", 400)
        if ev["decision"] != "auto_approved":
            if mismatch and not d:
                self.ap.dispute_open(unit, "handover", identity.code, "volunteer", f"Volunteer says {qty}, supplier says {other['qty']}.")
            raise Refused("The quantities do not agree, or a dispute is open. A Duty Officer has been asked to resolve it. Nothing was moved.", "disputed", 409)
        self.ap.stage_set(unit, "handover", "volunteer", qty, identity.code)
        self.ap.audit(identity.code, "collection_confirmed_by_volunteer", "delivery_confirmation", unit, ev["id"], {"qty": qty})
        base = {"unit": unit, "stage": "collection", "qty": qty, "evaluation": _short(ev)}
        if not other:
            return {**base, "collected": False, "waiting_for": "supplier", "message": "Recorded. The goods move when the supplier confirms the handover with your code."}
        res = self._finish_collection(unit, u, qty)
        if res.get("error"):
            raise Refused(res["error"], res["reason"], 409)
        return {**base, **res["done"]}

    def _finish_collection(self, unit, u, qty):
        """Both parties have confirmed the same quantity: run the board command once. The command ID is fixed per unit, so a retry, a second
        request arriving together or the other party's confirmation can never collect twice. Returns {'done': {...}} or {'error', 'reason'}."""
        vol = self.ap.stage_get(unit, "handover", "volunteer")
        sup = self.ap.stage_get(unit, "handover", "supplier")
        if not (vol and sup and vol["result"] == "confirmed" and sup["result"] == "confirmed"):
            return {"done": {"collected": False, "waiting_for": "volunteer" if sup and not vol else "supplier",
                             "message": "Recorded. The goods move when the " + ("volunteer confirms the quantity they received." if sup and not vol else "supplier confirms the handover with the volunteer's code.")}}
        if vol["qty"] != sup["qty"]:
            return {"error": "The quantities do not agree. A Duty Officer has been asked to resolve it.", "reason": "disputed"}
        who = self.auth.owner_of("hub", u["hub"])
        ident = self.auth.get(who) if who else None
        if ident is None or ident.role != "supplier":
            return {"error": "The collection point has no account that can confirm the handover.", "reason": "ownership"}
        if unit.startswith("JR-"):
            cmd = {"action": "journey_pick", "journey": unit, "id": f"vf-pick-{unit}"}
        else:
            cmd = {"action": "pick", "delivery": unit, "quantity": sup["qty"], "id": f"vf-pick-{unit}"}
        res = self._board(ident, cmd)
        if res["code"] != 200:
            return {"error": res["message"] or "The board did not accept the pickup.", "reason": res["reason"] or "refused"}
        self.ap.audit("rule-engine", "pickup_executed", "delivery_confirmation", unit, "", {"qty": sup["qty"], "command": cmd["id"], "board": res["reason"]})
        self._after_board()
        return {"done": {"collected": True, "board": res["reason"], "message": f"{sup['qty']} blankets are now with the volunteer."}}

    # ------------------------------------------------------------------ 3. shelter receipt
    def receipt(self, identity, delivery, code, qty):
        if identity.role != "volunteer":
            raise _fail("Only the volunteer carrying the load records a receipt.", "role", 403)
        doc = self.store.get()
        key, t = self._receipt_trip(doc, delivery)
        if plan.driver_of(key, t) != key_of(identity.code):
            raise _fail("You can only act on your own assignments.", "ownership", 403)
        if t["state"] != "moving":
            raise _fail("This load is not on its way to a shelter.", "invalid_transition", 409)
        kind, outcome = self.ap.otp_replay(delivery, "receipt", code, identity.id, qty)
        if kind == "replay":
            return {**outcome, "duplicate": True}
        if kind == "used":
            raise _fail("That code was already used.", "code_used", 409)
        left = plan.remaining(t)
        d = self.ap.dispute_for(delivery)
        state, row = self.ap.otp_check(delivery, "receipt", code)
        subject = f"Shelter receipt {delivery}"
        if state in ("none", "wrong"):
            raise _fail("That code is not correct." if state == "wrong" else "No code is active for this delivery.", "wrong_code" if state == "wrong" else "none", 400 if state == "wrong" else 409)
        if state in ("locked", "expired", "used"):
            self._evaluate("receipt", delivery, qty, state, True, 1, left, None, d, subject + " (code refused)", identity.code, row["seq"] if row else 0,
                           escalate=state == "locked", task={"title": f"Receipt code locked for {delivery}", "priority": "urgent", "route": "deliveries"} if state == "locked" else None)
            raise Refused({"locked": f"The code is locked after {OTP_MAX_ATTEMPTS} wrong attempts. A Duty Officer can issue a new one.", "expired": "The code has expired. A Duty Officer can issue a new one.",
                           "used": "That code was already used."}[state], f"code_{state}", 423 if state == "locked" else 410 if state == "expired" else 409)
        ev = self._evaluate("receipt", delivery, qty, "ok", True, 1, left, None, d, f"{subject}: {qty} of {t['qty']} received", identity.code, row["seq"],
                            extra={"remaining_before": left, "partial": qty < left})
        if ev["decision"] != "auto_approved":
            raise Refused("; ".join(r["detail"] for r in ev["rules"] if not r["passed"] and r["on_fail"] != "info") or "Not accepted.", "invalid" if ev["decision"] == "rejected" else "disputed", 400 if ev["decision"] == "rejected" else 409)
        if not self.ap.otp_claim(row["id"], identity.id):
            raise _fail("This code is being used by another request. Try again in a moment.", "busy", 409)
        res = self._board(identity, {"action": "receive", "delivery": delivery, "quantity": qty, "id": f"vf-rcv-{delivery}-{row['seq']}"})
        if res["code"] != 200:
            self.ap.otp_release(row["id"])
            self._evaluate("receipt", delivery, qty, "ok", True, 1, left, None, d, f"{subject}: board refused ({res['reason']})", "rule-engine", row["seq"] + 1000, extra={"board_refused": res["reason"]})
            raise Refused(res["message"] or "The board did not accept this receipt.", res["reason"] or "refused", 409)
        after = self.store.get()
        still = next((x for k, x in after["trips"].items() if x.get("id") == delivery), None)
        outcome = {"unit": delivery, "stage": "receipt", "qty": qty, "complete": still is None, "remaining": plan.remaining(still) if still else 0,
                   "evaluation": _short(ev), "board": res["reason"]}
        self.ap.otp_spend(row["id"], identity.id, qty, outcome)
        self.auth.verify("receipt", delivery, "rule-engine", "Shelter one-time code")
        if still is not None:
            self.ap.otp_rotate(delivery, "receipt", reason="partial receipt")
            outcome["next_code"] = True
        self.ap.audit(identity.code, "receipt_confirmed", "delivery_confirmation", delivery, ev["id"], {"qty": qty, "complete": outcome["complete"]})
        self._after_board()
        return outcome

    def failed(self, identity, delivery, reason):
        """The volunteer reports that the shelter could not or would not receive. Recorded and escalated; custody does not change. The
        volunteer then asks to return the load or an officer redirects it, as before."""
        if identity.role != "volunteer":
            raise _fail("Only the volunteer carrying the load reports a failed delivery.", "role", 403)
        doc = self.store.get()
        key, t = self._receipt_trip(doc, delivery)
        if plan.driver_of(key, t) != key_of(identity.code):
            raise _fail("You can only act on your own assignments.", "ownership", 403)
        if t["state"] != "moving":
            raise _fail("This load is not on its way to a shelter.", "invalid_transition", 409)
        text = " ".join(str(reason or "").split())
        if len(text) < 5 or len(text) > 160 or "@" in text:
            raise _fail("Say briefly what happened (5 to 160 characters, no contact details).", "reason")
        left = plan.remaining(t)
        n = len(self.ap.read("SELECT 1 FROM audit WHERE action='delivery_failed' AND record_id=?", (delivery,)))
        ev = self._evaluate("receipt", delivery, left, "ok", True, 1, left, None, self.ap.dispute_for(delivery), f"Failed delivery {delivery}: {text}", identity.code, 500 + n,
                            escalate=True, task={"title": f"Delivery failed: {delivery}", "priority": "urgent", "route": "deliveries"},
                            extra={"failed": True, "reason": text})
        self.ap.stage_set(delivery, "receipt", "volunteer", 0, identity.code, "failed")
        self.ap.audit(identity.code, "delivery_failed", "delivery_confirmation", delivery, ev["id"], {"reason": text, "in_transit": left})
        return {"unit": delivery, "stage": "receipt", "failed": True, "in_transit": left, "evaluation": _short(ev),
                "message": "Recorded and sent to the Duty Officer. The load is still with you: ask to return it, or wait for a redirect."}

    # ------------------------------------------------------------------ 4. return to the collection point
    def returned(self, identity, delivery, code, qty):
        if identity.role != "supplier":
            raise _fail("Only the supplier who receives the goods back confirms a return.", "role", 403)
        doc = self.store.get()
        key, t = self._receipt_trip(doc, delivery)
        if t["hub"] not in self.auth.owned("hub", identity.id):
            raise _fail("You can only confirm the return of your own stock.", "ownership", 403)
        if t["state"] != "returning":
            raise _fail("This load is not being returned.", "invalid_transition", 409)
        kind, outcome = self.ap.otp_replay(delivery, "return", code, identity.id, qty)
        if kind == "replay":
            return {**outcome, "duplicate": True}
        if kind == "used":
            raise _fail("That code was already used.", "code_used", 409)
        left = plan.remaining(t)
        d = self.ap.dispute_for(delivery)
        state, row = self.ap.otp_check(delivery, "return", code)
        subject = f"Return {delivery}"
        if state in ("none", "wrong"):
            raise _fail("That code is not correct." if state == "wrong" else "No code is active for this return.", "wrong_code" if state == "wrong" else "none", 400 if state == "wrong" else 409)
        if state in ("locked", "expired", "used"):
            raise Refused({"locked": f"The code is locked after {OTP_MAX_ATTEMPTS} wrong attempts. A Duty Officer can issue a new one.", "expired": "The code has expired. A Duty Officer can issue a new one.",
                           "used": "That code was already used."}[state], f"code_{state}", 423 if state == "locked" else 410 if state == "expired" else 409)
        ev = self._evaluate("return", delivery, qty, "ok", True, 1, left, None, d, f"{subject}: {qty} of {left} back", identity.code, row["seq"])
        if ev["decision"] != "auto_approved":
            raise Refused("; ".join(r["detail"] for r in ev["rules"] if not r["passed"] and r["on_fail"] != "info") or "Not accepted.", "invalid", 400)
        if not self.ap.otp_claim(row["id"], identity.id):
            raise _fail("This code is being used by another request. Try again in a moment.", "busy", 409)
        res = self._board(SYSTEM, {"action": "return", "delivery": delivery, "quantity": qty, "id": f"vf-ret-{delivery}-{row['seq']}",
                                   "reason": f"Return confirmed by supplier {identity.code} with a one-time code"})
        if res["code"] != 200:
            self.ap.otp_release(row["id"])
            raise Refused(res["message"] or "The board did not accept this return.", res["reason"] or "refused", 409)
        after = self.store.get()
        still = next((x for k, x in after["trips"].items() if x.get("id") == delivery), None)
        outcome = {"unit": delivery, "stage": "return", "qty": qty, "complete": still is None, "remaining": plan.remaining(still) if still else 0,
                   "recount": True, "evaluation": _short(ev), "message": "The goods are back. A fresh count of this collection point is now required."}
        self.ap.otp_spend(row["id"], identity.id, qty, outcome)
        if still is not None:
            self.ap.otp_rotate(delivery, "return", reason="partial return")
        self.ap.audit(identity.code, "return_confirmed", "delivery_confirmation", delivery, ev["id"], {"qty": qty})
        self._after_board()
        return outcome

    # ------------------------------------------------------------------ disputes
    def dispute(self, party, unit, reason, who):
        """`party` is supplier, volunteer or shelter; `who` the actor label. A dispute blocks further automatic confirmation of the unit."""
        did = self.ap.dispute_open(unit, "receipt", who, party, reason)
        now = self.clock()
        v = vr.finish("delivery_confirmation", f"{unit}/dispute/{did}", [vr.rule("D5", "no_open_dispute", "No open dispute", False, f"{party.capitalize()} reports a problem: {reason[:160]}", "flag")],
                      now, subject=f"Disputed delivery {unit}", extra={"stage": "dispute", "unit": unit, "dispute": did})
        ev = self.record(v, who, {"title": f"Disputed delivery {unit}", "priority": "urgent", "route": "deliveries"})
        return {"dispute": did, "evaluation": _short(ev), "message": "A Duty Officer has been asked to review this delivery. Automatic confirmation is paused for it."}

    # ------------------------------------------------------------------ officer overview and reissue
    def overview(self):
        doc = self.store.get()
        rows, seen = [], set()
        for key, t in doc["trips"].items():
            unit = t.get("journey") or t["id"]
            stage = {"reserved": "handover", "moving": "receipt", "returning": "return"}.get(t["state"])
            ukey = (unit, stage) if stage != "receipt" else (t["id"], stage)
            if not stage or ukey in seen:
                continue
            seen.add(ukey)
            uid = ukey[0]
            row = self.ap.otp_current(uid, stage)
            rows.append({"unit": uid, "stage": stage, "label": vr.STAGE_LABEL[stage], "volunteer": plan.driver_of(key, t), "hub": t["hub"], "site": t["site"],
                         "qty": plan.remaining(t) if stage != "handover" else t["qty"], "code_state": ("none" if not row else "used" if row["used_at"] else "locked" if row["locked"] else "active"),
                         "attempts": row["attempts"] if row else 0, "dispute": bool(self.ap.dispute_for(uid)),
                         "supplier_confirmed": bool(self.ap.stage_get(uid, "handover", "supplier")) if stage == "handover" else None,
                         "volunteer_confirmed": bool(self.ap.stage_get(uid, "handover", "volunteer")) if stage == "handover" else None})
        return {"units": rows, "disputes": self.ap.disputes("open")}

    def reissue(self, officer, unit, stage, reason):
        reason = " ".join(str(reason or "").split())
        if len(reason) < 5:
            raise _fail("Give a reason of at least 5 characters.", "reason")
        if stage not in ("handover", "receipt", "return"):
            raise _fail("Unknown step.", "stage")
        if stage == "handover":
            self.ap.stage_clear(unit, "handover")   # both parties confirm again with the new code
        row = self.ap.otp_rotate(unit, stage, reason=reason)
        self.ap.audit(officer, "otp_reissued", "delivery_confirmation", unit, "", {"stage": stage, "reason": reason[:200]})
        return {"unit": unit, "stage": stage, "reissued": True, "expires": row["expires"]}

    def resolve_dispute(self, officer, did, resolution):
        row = self.ap.one("SELECT unit, stage FROM disputes WHERE id=?", (did,))
        self.ap.dispute_resolve(did, officer, resolution)
        if row:
            self.ap.stage_clear(row["unit"], "handover")
            self.ap.close_tasks("delivery_confirmation", f"{row['unit']}/dispute/{did}", officer, resolution)
        return {"resolved": True}

    def _after_board(self):
        """Hook for the glue layer (dispatch debounce); set by the Automation object."""
        cb = getattr(self, "on_board_change", None)
        if cb:
            try:
                cb("delivery")
            except Exception:
                pass


def _short(ev):
    return {"id": ev["id"], "decision": ev["decision"], "rule_outcome": ev["rule_outcome"], "explanation": ev["explanation"][:3]}
