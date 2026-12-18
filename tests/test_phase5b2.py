"""Phase 5B.2 integration tests: automated verification, approval and dispatch intelligence.

Three worlds, all temporary and all on a frozen clock (2026-12-18 11:00 IST):
  LiveWorld  a Live-style installation (no demo data, no contact provider unless a test installs one)
  DemoWorld  a copy of a built demonstration world (board, volunteers, shelters, pickups)
  HTTP       run.py as a subprocess on temporary databases

Nothing here touches live-counts.sqlite, the project's auth/demand/approvals databases or the demo/ folder.
"""

import json
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))
import automation as am  # noqa: E402
import contact  # noqa: E402
import demand as dm  # noqa: E402
import demo  # noqa: E402
import demo_automation  # noqa: E402
import plan  # noqa: E402
import route_api  # noqa: E402
import service  # noqa: E402
from approvals import ApprovalStore, Refused  # noqa: E402
from auth import AuthError, LocalAuthProvider  # noqa: E402
from plan import IST  # noqa: E402
from service import SQLiteStore  # noqa: E402
from tests.authhelp import PASSWORD, Server  # noqa: E402
from tests.test_multistop import FROZEN, ensure_account  # noqa: E402

_TMP = None
MASTER = None
_N = [0]
PW = "Test-only-Passphrase-1"


def setUpModule():
    global _TMP, MASTER
    _TMP = tempfile.TemporaryDirectory()
    MASTER = Path(_TMP.name) / "master"
    plan.set_clock(lambda: FROZEN)
    env = demo.prepare(MASTER)
    stores = demo.Stores(env)
    demo.build(stores, now=FROZEN, offline=True, log=lambda *_: None)
    plan.set_clock(None)


def tearDownModule():
    plan.set_clock(None)
    if _TMP is not None:
        _TMP.cleanup()


class Outbox(contact.Provider):
    """A contact-verification provider for tests: remembers the last code instead of sending anything."""
    name, label, available, simulated = "test", "Test outbox", True, False

    def __init__(self):
        self.last = None

    def deliver(self, destination_masked, code):
        self.last = code
        return {"delivered": True}


def stamp(hours):
    return (FROZEN + timedelta(hours=hours)).replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M")


class Base(unittest.TestCase):
    def setUp(self):
        plan.set_clock(lambda: FROZEN)
        self.addCleanup(plan.set_clock, None)
        _N[0] += 1
        self.k = _N[0]
        self.sub = 0

    def sid(self):
        self.sub += 1
        return f"t{self.k:03d}s{self.sub:03d}x{'0' * 8}"

    def request_body(self, **kw):
        b = dict(submission_id=self.sid(), opened=0, org_type="government_shelter", code="128", area="Test Area", city="delhi", people=60, usable=10, requested=40,
                 incoming=0, reason="cold nights", needed_by=stamp(24), urgency="high", designation="Warden", contact_method="phone", contact="9876543210",
                 accurate=True, consent=True)
        b.update(kw)
        return b

    def report_body(self, **kw):
        b = dict(submission_id=self.sid(), opened=0, location_type="bridge", area="Karol Bagh", landmark=f"Under the flyover {self.k}", people=12, assistance="blankets",
                 observed_at=(FROZEN - timedelta(hours=1)).replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M"), notes="two children and an elderly man, freezing", follow_up=False)
        b.update(kw)
        return b


class LiveWorld(Base):
    """A Live-style installation: everything in this class runs with demo=False and a provider that is either absent or an in-memory outbox."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory(dir=_TMP.name)
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        self.store = SQLiteStore(d / "board.sqlite")
        self.auth = LocalAuthProvider(d / "auth.sqlite")
        self.demand = dm.DemandStore(d / "demand.sqlite", clock=plan.current)
        demo.ensure_public(self.store, True, log=lambda *_: None)
        self.ap = ApprovalStore(d / "approvals.sqlite", clock=plan.current)
        self.outbox = Outbox()
        self.A = am.Automation(self.store, self.auth, self.demand, self.ap, None, demo=False, contact=self.outbox, background=False, env={})
        self.officer = self.auth.get(self.auth.create_account("off@example.invalid", PW, "duty_officer", "Officer", "OFF-1", {}, "active", "test"))
        self.n = 0

    # ---- helpers
    def org(self, name="Seva Trust"):
        return self.ap.add_org(name, "ngo", "REG/123", "Checked the certificate at the registrar's office", self.officer.code)

    def code_for(self, org):
        return self.ap.create_enrolment(org["id"], self.officer.code)["token"]

    def register_supplier(self, n, name="Seva Trust", code=None, area="Karol Bagh", enrol=None):
        body = {"email": f"s{n}@example.invalid", "password": PW, "org_name": name, "org_code": code or f"SEVA-{n}", "org_type": "ngo", "collection_area": area}
        if enrol is not None:
            body["enrolment_code"] = enrol
        made = self.auth.register("supplier", body, f"1.1.1.{n}")
        out = self.A.after_supplier_registration(made["id"], body)
        return made["id"], out

    def register_volunteer(self, n, **kw):
        body = {"email": f"v{n}@example.invalid", "password": PW, "display_name": kw.pop("display_name", f"Asha Kumar {n}x"), "service_area": "Rohini",
                "vehicle_type": "two_wheeler", "capacity": 6, "availability": "flexible", **kw}
        made = self.auth.register("volunteer", body, f"2.2.2.{n}", initial_status=self.A.initial_status("volunteer"))
        return made["id"], body, self.A.after_volunteer_registration(made["id"])

    def current(self, kind, rid):
        return self.ap.current(kind, rid)

    def status(self, aid):
        return self.auth.get(aid).status

    # ================================================================== 1. suppliers
    def test_supplier_with_a_valid_enrolment_for_a_verified_organisation_is_auto_approved(self):
        code = self.code_for(self.org())
        aid, out = self.register_supplier(1, enrol=code)
        ev = self.current("supplier_registration", aid)
        self.assertEqual((ev["decision"], ev["rule_outcome"]), ("auto_approved", "5 of 5 rules passed"))
        self.assertEqual((out["status"], self.status(aid)), ("active", "active"))
        self.assertEqual(self.ap.org_of(aid)["name"], "Seva Trust")

    def test_unverified_supplier_is_not_auto_approved_and_stays_pending(self):
        aid, out = self.register_supplier(1)
        ev = self.current("supplier_registration", aid)
        self.assertEqual(ev["decision"], "pending_verification")
        self.assertEqual(ev["rule_outcome"], "4 of 5 rules passed")
        self.assertEqual((out["status"], self.status(aid)), ("pending", "pending"))
        self.assertTrue([r for r in ev["rules"] if r["id"] == "S5" and not r["passed"]])
        self.assertIn("not independently verified", " ".join(ev["explanation"]))
        with self.assertRaises(AuthError):
            self.auth.login("s1@example.invalid", PW, "1.1.1.1")

    def test_a_name_that_matches_a_verified_organisation_is_not_proof(self):
        self.org("Seva Trust")
        aid, _ = self.register_supplier(1, name="Seva Trust")   # same name, no code
        self.assertEqual(self.current("supplier_registration", aid)["decision"], "pending_verification")
        self.assertEqual(self.status(aid), "pending")

    def test_declared_name_must_equal_the_verified_organisation(self):
        code = self.code_for(self.org("Seva Trust"))
        aid, _ = self.register_supplier(1, name="Seva Trust Delhi", enrol=code)
        self.assertEqual(self.current("supplier_registration", aid)["decision"], "flagged")
        self.assertEqual(self.status(aid), "pending")
        self.assertEqual(self.ap.enrolment_state(code)[0], "valid")   # the code was not consumed by a refused application

    def test_invalid_code_is_pending(self):
        aid, out = self.register_supplier(1, enrol="ENR-NOTAREALCODE")
        self.assertEqual(self.current("supplier_registration", aid)["decision"], "pending_verification")
        self.assertIn("not accepted", out["message"])

    def test_expired_code_is_pending(self):
        code = self.code_for(self.org())
        plan.set_clock(lambda: FROZEN + timedelta(days=8))
        aid, out = self.register_supplier(1, enrol=code)
        self.assertEqual(self.current("supplier_registration", aid)["decision"], "pending_verification")
        self.assertEqual(self.status(aid), "pending")
        self.assertIn("expired", out["message"])

    def test_a_code_works_once(self):
        code = self.code_for(self.org())
        first, _ = self.register_supplier(1, enrol=code)
        second, out = self.register_supplier(2, enrol=code, name="Seva Trust", code="SEVA-9")
        self.assertEqual(self.status(first), "active")
        self.assertEqual(self.status(second), "pending")
        self.assertIn("already used", out["message"])

    def test_a_withdrawn_organisation_invalidates_its_codes(self):
        org = self.org()
        code = self.code_for(org)
        self.ap.revoke_org(org["id"], self.officer.code, "Registration lapsed")
        aid, _ = self.register_supplier(1, enrol=code)
        self.assertEqual(self.status(aid), "pending")
        self.assertEqual(self.current("supplier_registration", aid)["decision"], "pending_verification")

    def test_concurrent_registrations_spend_a_code_exactly_once(self):
        code = self.code_for(self.org())
        ids = []
        for i in range(6):
            body = {"email": f"c{i}@example.invalid", "password": PW, "org_name": "Seva Trust", "org_code": f"SEVA-C{i}", "org_type": "ngo", "collection_area": "Karol Bagh"}
            ids.append(self.auth.register("supplier", body, f"3.3.3.{i}")["id"])
        wins, gate = [], threading.Barrier(len(ids))

        def spend(aid):
            gate.wait()
            wins.append(self.ap.spend_enrolment(code, aid))
        threads = [threading.Thread(target=spend, args=(a,)) for a in ids]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(wins), [False] * 5 + [True])
        self.assertEqual(len([a for a in ids if self.ap.org_of(a)]), 1)

    def test_duplicate_supplier_is_held_not_approved(self):
        code = self.code_for(self.org())
        self.register_supplier(1, name="Hope Foundation", code="HOPE-1", enrol=None)
        aid, _ = self.register_supplier(2, name="Hope Foundation", code="HOPE-2", enrol=code)
        ev = self.current("supplier_registration", aid)
        self.assertIn(ev["decision"], ("duplicate", "flagged"))
        self.assertEqual(self.status(aid), "pending")

    def test_a_second_branch_of_one_verified_organisation_is_not_a_duplicate(self):
        org = self.org()
        a, _ = self.register_supplier(1, enrol=self.code_for(org), code="SEVA-A")
        b, _ = self.register_supplier(2, enrol=self.code_for(org), code="SEVA-B", area="Saket")
        self.assertEqual((self.status(a), self.status(b)), ("active", "active"))

    def test_missing_enrolment_never_activates_even_when_every_other_rule_passes(self):
        aid, _ = self.register_supplier(1, name="Completely Genuine Charitable Trust", code="CGCT-1", area="Dwarka")
        rules = {r["id"]: r["passed"] for r in self.current("supplier_registration", aid)["rules"]}
        self.assertEqual([k for k, v in rules.items() if not v], ["S5"])
        self.assertEqual(self.status(aid), "pending")

    # ================================================================== 2. volunteers
    def test_volunteer_is_activated_only_after_the_contact_code(self):
        aid, body, out = self.register_volunteer(1)
        self.assertEqual((out["status"], self.status(aid)), ("pending", "pending"))
        self.assertTrue(self.outbox.last)
        self.assertNotIn("shown_code", out["contact"])   # a real provider never echoes the code to the page
        done = self.A.verify_contact(body["email"], self.outbox.last, "2.2.2.1")
        self.assertEqual((done["status"], self.status(aid)), ("active", "active"))
        self.assertEqual(self.current("volunteer_registration", aid)["decision"], "auto_approved")

    def test_wrong_contact_codes_lock_after_five_attempts(self):
        aid, body, _ = self.register_volunteer(1)
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.A.verify_contact(body["email"], "000000", "2.2.2.1")
        with self.assertRaises(AuthError) as ctx:
            self.A.verify_contact(body["email"], self.outbox.last, "2.2.2.1")   # even the right code is refused once locked
        self.assertEqual(ctx.exception.status, 429)
        self.assertEqual(self.status(aid), "pending")

    def test_unknown_email_and_wrong_code_look_alike(self):
        _, body, _ = self.register_volunteer(1)
        errs = []
        for email, code in (("nobody@example.invalid", "123456"), (body["email"], "123456")):
            with self.assertRaises(AuthError) as ctx:
                self.A.verify_contact(email, code, "9.9.9.9")
            errs.append((ctx.exception.status, str(ctx.exception)))
        self.assertEqual(errs[0], errs[1])

    def test_no_provider_leaves_volunteers_for_the_officer(self):
        self.A.contact = contact.NotConfigured()
        aid, body, out = self.register_volunteer(1)
        self.assertEqual(self.status(aid), "pending")
        self.assertFalse(out["contact"]["available"])
        ev = self.current("volunteer_registration", aid)
        self.assertEqual(ev["decision"], "pending_verification")
        self.assertIn("No contact-verification channel", " ".join(ev["explanation"]))
        self.assertTrue([t for t in self.ap.tasks() if t["record_id"] == aid])   # an officer task exists

    def test_registering_a_volunteer_does_not_create_availability(self):
        before = json.dumps(self.store.get().get("shifts"), sort_keys=True, default=str)
        aid, body, _ = self.register_volunteer(1)
        self.A.verify_contact(body["email"], self.outbox.last, "2.2.2.1")
        self.assertEqual(json.dumps(self.store.get().get("shifts"), sort_keys=True, default=str), before)
        self.assertNotIn("available now", self.current("volunteer_registration", aid)["explanation"][0].lower())

    def test_duplicate_volunteer_identity_is_held(self):
        self.register_volunteer(1, display_name="Meera Singh")  # email v1@example.invalid
        aid, body, _ = self.register_volunteer(2, display_name="Meera S", email="v1+again@example.invalid")
        self.assertEqual(self.current("volunteer_registration", aid)["decision"], "duplicate")
        done = self.A.verify_contact(body["email"], self.outbox.last, "2.2.2.2")   # the code is right, but a duplicate is never activated
        self.assertEqual((done["status"], self.status(aid)), ("pending", "pending"))
        self.assertEqual(self.current("volunteer_registration", aid)["decision"], "duplicate")

    def test_suspended_identity_is_flagged_not_activated(self):
        first, body1, _ = self.register_volunteer(1, display_name="Ravi Teja")
        self.A.verify_contact(body1["email"], self.outbox.last, "2.2.2.1")
        self.auth.set_status(self.officer.id, first, "suspended")
        aid, body2, _ = self.register_volunteer(2, display_name="Ravi T", email="v1+second@example.invalid")
        self.assertEqual(self.current("volunteer_registration", aid)["decision"], "flagged")
        self.assertEqual(self.status(aid), "pending")

    def test_capacity_beyond_self_service_needs_an_officer_even_after_contact_verification(self):
        aid, body, _ = self.register_volunteer(1, vehicle_type="truck", capacity=120)
        try:
            self.A.verify_contact(body["email"], self.outbox.last, "2.2.2.1")
        except AuthError:
            pass
        self.assertEqual(self.status(aid), "pending")
        self.assertIn(self.current("volunteer_registration", aid)["decision"], ("pending_verification", "flagged"))

    def test_the_kill_switch_restores_manual_handling(self):
        off = am.Automation(self.store, self.auth, self.demand, self.ap, None, demo=False, contact=self.outbox, background=False, env={"WARMLINK_AUTOMATION": "off"})
        self.assertIsNone(off.initial_status("volunteer"))
        self.assertIsNone(off.after_supplier_registration("x", {}))
        self.assertIsNone(off.after_request("BR-NOPE"))
        self.assertTrue(off.settings()["master_off"])
        self.assertEqual(off.settings()["dispatch"], "off")

    # ================================================================== 3. shelter requests
    def authorised(self, code="129", **kw):
        inv = dm.make_invite(self.demand, self.store, {"code": code, "hours": 72}, self.officer)
        body = self.request_body(**{**dict(code=code, area="Northern Ridge", people=45, usable=5, requested=30, reason="blankets worn out"), **kw})
        out = dm.invite_submit(self.demand, self.store, {**body, "token": inv["token"]}, "10.0.0.2")
        return out["reference"], out, inv

    def test_request_through_an_officer_issued_shelter_link_is_auto_verified_with_the_stated_quantity(self):
        ref, out, _ = self.authorised()
        res = self.A.after_request(ref, out["created"])
        ev = self.current("shelter_request", ref)
        self.assertEqual((res["decision"], ev["rule_outcome"]), ("auto_approved", "8 of 8 rules passed"))
        r = self.demand.request(ref)
        self.assertEqual(r["verification"]["method"], "automated_channel")
        self.assertEqual(r["verification"]["confirmed_qty"], 30)

    def test_quantity_is_what_the_requester_stated_never_derived_from_occupancy(self):
        seen = []
        for code, people in (("129", 45), ("130", 450)):
            ref, out, _ = self.authorised(code=code, **({} if code == "129" else {"people": people, "usable": 0, "requested": 30}))
            self.A.after_request(ref, out["created"])
            seen.append((people, self.demand.request(ref)["verification"]["confirmed_qty"]))
        self.assertEqual({q for _, q in seen}, {30})
        self.assertNotEqual(seen[0][0], seen[1][0])

    def test_public_form_request_is_not_auto_approved(self):
        out = dm.submit_request(self.demand, self.store, self.request_body(urgency="normal"), "10.0.0.1")
        res = self.A.after_request(out["reference"], out["created"])
        self.assertNotEqual(res["decision"], "auto_approved")
        ev = self.current("shelter_request", out["reference"])
        self.assertFalse([r for r in ev["rules"] if r["id"] == "R3"][0]["passed"])
        self.assertNotEqual(self.demand.request(out["reference"])["status"], "verified")

    def test_urgent_unauthorised_request_is_escalated_not_rejected(self):
        out = dm.submit_request(self.demand, self.store, self.request_body(urgency="critical"), "10.0.0.1")
        self.A.after_request(out["reference"], out["created"])
        ev = self.current("shelter_request", out["reference"])
        self.assertEqual(ev["decision"], "escalated")
        self.assertTrue([t for t in self.ap.tasks() if t["record_id"] == out["reference"] and t["priority"] == "urgent"])

    def test_the_same_request_sent_twice_is_one_request_and_a_duplicate_note(self):
        body = self.request_body()
        first = dm.submit_request(self.demand, self.store, body, "10.0.0.1")
        again = dm.submit_request(self.demand, self.store, dict(body), "10.0.0.1")
        self.assertEqual(first["reference"], again["reference"])
        self.A.after_request(first["reference"], first["created"])
        res = self.A.after_request(again["reference"], again["created"])
        self.assertEqual(res["decision"], "duplicate")

    def test_an_authorised_link_for_one_shelter_cannot_approve_another(self):
        inv = dm.make_invite(self.demand, self.store, {"code": "129", "hours": 72}, self.officer)
        out = dm.invite_submit(self.demand, self.store, {**self.request_body(code="130", area="Elsewhere", urgency="normal"), "token": inv["token"]}, "10.0.0.2")
        self.assertEqual(self.demand.request(out["reference"])["code"], "129")   # the link decides the shelter; the body cannot choose another one
        self.A.after_request(out["reference"], out["created"])
        self.assertEqual(self.demand.request(out["reference"])["verification"]["confirmed_qty"], 40)
        self.assertEqual(self.demand.request(out["reference"])["code"], "129")

    def test_a_single_use_link_cannot_authorise_a_second_request(self):
        ref, out, inv = self.authorised()
        with self.assertRaises(Exception):
            dm.invite_submit(self.demand, self.store, {**self.request_body(code="129", area="Northern Ridge", reason="another try", requested=35), "token": inv["token"]}, "10.0.0.3")

    def test_an_outstanding_requirement_blocks_automatic_approval(self):
        ref, out, _ = self.authorised()
        self.A.after_request(ref, out["created"])
        inv = dm.make_invite(self.demand, self.store, {"code": "129", "hours": 72}, self.officer)
        second = dm.invite_submit(self.demand, self.store, {**self.request_body(code="129", area="Northern Ridge", people=45, usable=5, requested=20, reason="needs more"), "token": inv["token"]}, "10.0.0.5")
        self.A.after_request(second["reference"], second["created"])
        ev = self.current("shelter_request", second["reference"])
        self.assertNotEqual(ev["decision"], "auto_approved")

    # ================================================================== 4. citizen reports
    def test_an_urgent_report_is_escalated_located_and_trackable_but_never_becomes_demand(self):
        before = (self.store.get()["version"], len(self.demand.requests()) if hasattr(self.demand, "requests") else None)
        out = dm.submit_report(self.demand, self.report_body(), "10.0.0.4")
        token = "tok" + "a1b2c3d4e5f6a7b8c9d0"
        self.A.after_report(out["reference"], token)
        ev = self.current("citizen_report", out["reference"])
        self.assertEqual(ev["decision"], "escalated")
        self.assertTrue(ev["urgent"])
        self.assertEqual(ev["extra"]["urgency"]["level"], "critical")
        self.assertEqual(sum(p["points"] for p in ev["extra"]["urgency"]["points"]), ev["extra"]["urgency"]["total"])
        self.assertEqual(self.store.get()["version"], before[0])   # nothing was put on the board
        self.assertTrue([t for t in self.ap.tasks() if t["record_id"] == out["reference"] and t["priority"] == "urgent"])
        t = self.A.track_report(out["reference"], token, "9.9.9.9")
        self.assertEqual(t["kind"], "citizen_report")
        with self.assertRaises(Exception):
            self.A.track_report(out["reference"], "wrong-token-000000000", "9.9.9.9")

    def test_a_calm_report_is_pending_verification_never_approved(self):
        out = dm.submit_report(self.demand, self.report_body(people=1, assistance="other", location_type="building", notes="", observed_at=stamp(-20)), "10.0.0.4")
        self.A.after_report(out["reference"], "tok" + "b" * 20)
        ev = self.current("citizen_report", out["reference"])
        self.assertEqual(ev["decision"], "pending_verification")
        self.assertFalse([r for r in ev["rules"] if r["id"] == "C5"][0]["passed"])

    def test_a_second_report_of_the_same_place_is_a_duplicate_with_its_task_kept_urgent(self):
        a = dm.submit_report(self.demand, self.report_body(landmark="Same Flyover"), "10.0.0.4")
        self.A.after_report(a["reference"], "tok" + "c" * 20)
        b = dm.submit_report(self.demand, self.report_body(landmark="Same Flyover"), "10.0.0.5")
        self.A.after_report(b["reference"], "tok" + "d" * 20)
        self.assertEqual(self.current("citizen_report", b["reference"])["decision"], "duplicate")

    def test_the_duty_officer_is_notified_in_the_app_and_nothing_is_sent_outside(self):
        out = dm.submit_report(self.demand, self.report_body(), "10.0.0.4")
        self.A.after_report(out["reference"], "tok" + "e" * 20)
        notes = self.A.extend_notifications([])
        self.assertTrue([n for n in notes if out["reference"] in json.dumps(n)])
        self.assertTrue(all(not n.get("sent_externally") for n in notes))

    # ================================================================== 5. officer override, revoke, audit
    def test_override_needs_a_reason_and_is_recorded_with_the_officer(self):
        aid, _ = self.register_supplier(1)
        ev = self.current("supplier_registration", aid)
        with self.assertRaises(Refused):
            self.A.act(self.officer, ev["id"], "approve", "ok")
        out = self.A.act(self.officer, ev["id"], "approve", "Called the registrar and checked the certificate")
        self.assertEqual((out["state"], self.status(aid)), ("overridden", "active"))
        self.assertEqual(out["review"]["by"], self.officer.code)
        self.assertIn("checked the certificate", out["review"]["reason"])
        self.assertEqual(self.ap.history_of("supplier_registration", aid)[-1]["decision"], "pending_verification")   # the original verdict is kept

    def test_an_automatic_approval_can_be_revoked_and_the_account_loses_access(self):
        aid, _ = self.register_supplier(1, enrol=self.code_for(self.org()))
        ev = self.current("supplier_registration", aid)
        out = self.A.act(self.officer, ev["id"], "revoke", "Organisation could not be reached afterwards")
        self.assertEqual((out["state"], self.status(aid)), ("revoked", "suspended"))
        with self.assertRaises(AuthError):
            self.auth.login("s1@example.invalid", PW, "1.1.1.1")

    def test_only_an_automatic_approval_can_be_revoked(self):
        aid, _ = self.register_supplier(1)
        with self.assertRaises(Refused) as ctx:
            self.A.act(self.officer, self.current("supplier_registration", aid)["id"], "revoke", "Not approved in the first place")
        self.assertEqual(ctx.exception.status, 409)

    def test_an_approved_account_cannot_be_approved_again(self):
        aid, _ = self.register_supplier(1, enrol=self.code_for(self.org()))
        with self.assertRaises(Refused):
            self.A.act(self.officer, self.current("supplier_registration", aid)["id"], "approve", "Approve again please")

    def test_revoking_an_automatic_request_approval_sends_it_back_for_reconfirmation(self):
        ref, out, _ = self.authorised()
        self.A.after_request(ref, out["created"])
        ev = self.current("shelter_request", ref)
        res = self.A.act(self.officer, ev["id"], "revoke", "The warden says the figure was wrong")
        self.assertEqual(res["state"], "revoked")
        self.assertNotEqual(self.demand.request(ref)["status"], "verified")

    def test_every_decision_leaves_an_audit_entry(self):
        aid, _ = self.register_supplier(1)
        ev = self.current("supplier_registration", aid)
        self.A.act(self.officer, ev["id"], "approve", "Verified by phone with the registrar")
        actions = [(r["action"], r["actor"]) for r in self.ap.audit_rows(100, record_id=aid)]
        self.assertIn(("evaluated", "rule-engine"), actions)
        self.assertIn(("officer_approve", self.officer.code), actions)

    def test_audit_entries_cannot_be_updated_or_deleted(self):
        self.register_supplier(1)
        with self.assertRaises(Exception):
            with self.ap.tx() as db:
                db.execute("UPDATE audit SET actor='x'")
        with self.assertRaises(Exception):
            with self.ap.tx() as db:
                db.execute("DELETE FROM audit")

    def test_a_failure_in_the_rules_leaves_the_account_pending(self):
        body = {"email": "boom@example.invalid", "password": PW, "org_name": "Boom Trust", "org_code": "BOOM-1", "org_type": "ngo", "collection_area": "Rohini"}
        made = self.auth.register("supplier", body, "1.1.1.1")
        with mock.patch.object(am.vr, "supplier_rules", side_effect=RuntimeError("simulated rule failure")):
            out = self.A.after_supplier_registration(made["id"], body)
        self.assertEqual((out["status"], self.status(made["id"])), ("pending", "pending"))
        self.assertEqual(self.ap.run_counts()["errors"], 1)   # the failure is counted, not hidden

    def test_the_evaluation_has_every_field_the_specification_names(self):
        aid, _ = self.register_supplier(1)
        ev = self.current("supplier_registration", aid)
        for key in ("record_id", "validation", "eligibility", "risks", "rule_outcome", "explanation", "decision", "next_action", "created", "audit", "rules"):
            self.assertIn(key, ev)
            self.assertTrue(ev[key] not in (None, "") , key)
        self.assertEqual(ev["record_id"], aid)
        self.assertFalse(ev["simulated"])

    # ================================================================== 6. Live/Demo isolation (Live side)
    def test_live_evaluations_are_never_marked_simulated_and_demo_scenarios_refuse_to_run(self):
        self.register_supplier(1)
        self.assertEqual([e["simulated"] for e in self.ap.evaluations()], [False])
        with self.assertRaises(Exception):
            demo_automation.apply(self.A, None, "auto_supplier")

    def test_live_mode_has_no_simulated_outbox_and_codes_are_not_echoed(self):
        self.assertFalse(contact.choose(False, {}).available)
        self.assertTrue(contact.choose(True, {}).simulated)


# ====================================================================== demonstration world
def clone():
    _N[0] += 1
    target = Path(_TMP.name) / f"d{_N[0]}"
    shutil.copytree(MASTER, target)
    return demo.Stores(demo.prepare(target))


class DemoWorld(Base):
    def setUp(self):
        super().setUp()
        self.st = clone()
        self.routes = route_api.Routes(self.st.store, self.st.demand, self.st.auth, demo=True, roster=lambda: demo.roster_profile(self.st.demand))
        self.A = am.Automation(self.st.store, self.st.auth, self.st.demand, self.st.approvals, self.routes, demo=True, contact=contact.SimulatedOutbox(), background=False, env={})
        self.V = self.A.verify
        self.ap = self.st.approvals
        self.officer = self.st.auth.get(next(a["id"] for a in self.st.auth.list_accounts() if a["role"] == "duty_officer"))

    def board(self):
        return self.st.store.get()

    # ---- a reserved trip with its volunteer and supplier accounts
    def trip(self, state="reserved", exclude=()):
        doc = self.board()
        plan.upgrade(doc)
        for key, t in doc["trips"].items():
            if t["state"] == state and not t.get("journey") and t["id"] not in exclude:
                return key, t
        self.skipTest(f"the demonstration world has no single-stop {state} trip")

    def people(self, key, trip):
        drv = plan.driver_of(key, trip)
        ensure_account(self.st, drv)
        vol = self.st.auth.get(self.st.auth.owner_of("volunteer", drv))
        sid = self.st.auth.create_account(f"sup{key}@example.invalid", PW, "supplier", "Weavers Test", f"WEAV-{self.k}", {"org_type": "ngo", "collection_area": "Shahdara"}, "active", "test")
        self.st.auth.claim("hub", trip["hub"], sid, "test")
        return vol, self.st.auth.get(sid)

    def code(self, unit, stage):
        return self.ap.otp_code(self.ap.otp_ensure(unit, stage))   # what the party's own screen shows

    # ================================================================== delivery verification
    def test_handover_collection_and_receipt_with_single_use_codes(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        with self.assertRaises(Refused):
            self.V.handover(sup, unit, "000000", qty)
        got = self.V.handover(sup, unit, self.code(unit, "handover"), qty)
        self.assertTrue(got)
        self.V.collect(vol, unit, qty)
        self.assertEqual([x["state"] for x in self.board()["trips"].values() if x["id"] == unit], ["moving"])
        out = self.V.receipt(vol, unit, self.code(unit, "receipt"), qty)
        self.assertTrue(out)
        self.assertEqual([h for h in self.board()["history"] if h["id"] == unit][-1].get("delivered"), qty)
        self.assertEqual(self.ap.otp_current(unit, "receipt")["used_at"] is not None or self.ap.otp_current(unit, "receipt") is None, True)

    def test_a_handover_code_cannot_be_replayed_to_move_stock_twice(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        code = self.code(unit, "handover")
        first = self.V.handover(sup, unit, code, qty)
        version = self.board()["version"]
        again = self.V.handover(sup, unit, code, qty)
        self.assertEqual(self.board()["version"], version)   # the ledger was not touched again
        self.assertTrue(again.get("duplicate"))   # the same answer, marked as a replay
        strip = lambda r: json.dumps({k: v for k, v in r.items() if k != "duplicate"}, sort_keys=True, default=str)  # noqa: E731
        self.assertEqual(strip(first), strip(again))

    def test_replay_with_a_different_quantity_is_refused(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        code = self.code(unit, "handover")
        self.V.handover(sup, unit, code, qty)
        with self.assertRaises(Refused):
            self.V.handover(sup, unit, code, qty - 1)

    def test_six_simultaneous_uses_of_one_handover_code_are_recorded_once(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        code = self.code(unit, "handover")
        results, gate = [], threading.Barrier(6)

        def attempt():
            plan.set_clock(lambda: FROZEN)        # the test clock is per thread
            gate.wait()
            try:
                results.append(("ok", self.V.handover(sup, unit, code, qty)))
            except Refused as exc:
                results.append(("refused", exc.reason))

        threads = [threading.Thread(target=attempt) for _ in range(6)]
        [x.start() for x in threads]
        [x.join() for x in threads]
        first = [r for kind, r in results if kind == "ok" and not r.get("duplicate")]
        self.assertEqual(len(first), 1, results)                          # exactly one request did the work
        for kind, r in results:                                            # everyone else saw the same answer replayed, or was told to retry
            self.assertTrue((kind == "ok" and (r.get("duplicate") or r is first[0])) or (kind, r) in (("refused", "busy"), ("refused", "code_used")), results)
        self.assertEqual(len(self.ap.read("SELECT 1 FROM stage WHERE unit=? AND stage='handover' AND party='supplier'", (unit,))), 1)

    def test_codes_expire(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit = t["id"]
        code = self.code(unit, "handover")
        plan.set_clock(lambda: FROZEN + timedelta(hours=7))
        with self.assertRaises(Refused) as ctx:
            self.V.handover(sup, unit, code, t["qty"])
        self.assertEqual(ctx.exception.reason, "code_expired")
        self.assertEqual([x["state"] for x in self.board()["trips"].values() if x["id"] == unit], [t["state"]])

    def test_five_wrong_codes_lock_the_step_and_the_right_code_no_longer_works(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit = t["id"]
        right = self.code(unit, "handover")
        for attempt in range(1, 6):
            with self.assertRaises(Refused) as wrong:
                self.V.handover(sup, unit, "000000" if right != "000000" else "111111", t["qty"])
            # never 401: the page treats a 401 as a lost session and signs the person out; the fifth wrong code locks the step
            self.assertEqual((wrong.exception.reason, wrong.exception.status), ("wrong_code", 400) if attempt < 5 else ("code_locked", 423))
        with self.assertRaises(Refused) as ctx:
            self.V.handover(sup, unit, right, t["qty"])
        self.assertEqual(ctx.exception.reason, "code_locked")
        reissued = self.V.reissue(self.officer, unit, "handover", "Spoke to both parties and checked their identity")
        self.assertTrue(reissued)
        self.assertNotEqual(self.code(unit, "handover"), right)

    def test_a_code_for_one_delivery_does_not_open_another(self):
        key, t = self.trip()
        key2, t2 = self.trip(exclude=(t["id"],))
        vol, sup = self.people(key, t)
        other = self.code(t2["id"], "handover")
        with self.assertRaises(Refused):
            self.V.handover(sup, t["id"], other, t["qty"])

    def test_partial_receipt_updates_the_ledger_once_and_rotates_the_code(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        self.V.handover(sup, unit, self.code(unit, "handover"), qty)
        self.V.collect(vol, unit, qty)
        first_code = self.code(unit, "receipt")
        part = max(1, qty // 2)
        self.V.receipt(vol, unit, first_code, part)
        version = self.board()["version"]
        self.V.receipt(vol, unit, first_code, part)   # replay: same answer, no second ledger entry
        self.assertEqual(self.board()["version"], version)
        second = self.code(unit, "receipt")
        self.assertNotEqual(second, first_code)
        self.V.receipt(vol, unit, second, qty - part)
        delivered = [h for h in self.board()["history"] if h["id"] == unit]
        self.assertEqual(delivered[-1].get("delivered"), qty)

    def test_receipt_cannot_exceed_what_is_on_the_vehicle(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        self.V.handover(sup, unit, self.code(unit, "handover"), qty)
        self.V.collect(vol, unit, qty)
        with self.assertRaises(Refused):
            self.V.receipt(vol, unit, self.code(unit, "receipt"), qty + 1)

    def test_a_failed_delivery_is_recorded_without_inventing_a_receipt(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit, qty = t["id"], t["qty"]
        self.V.handover(sup, unit, self.code(unit, "handover"), qty)
        self.V.collect(vol, unit, qty)
        self.V.failed(vol, unit, "Shelter was closed when I arrived")
        self.assertFalse([h for h in self.board()["history"] if h["id"] == unit and h.get("delivered")])

    def test_only_the_assigned_volunteer_and_the_owning_supplier_are_parties(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        stranger = self.st.auth.get(self.st.auth.create_account("str@example.invalid", PW, "supplier", "Other Org", f"OTH-{self.k}", {"org_type": "ngo", "collection_area": "Rohini"}, "active", "test"))
        with self.assertRaises(Refused):
            self.V.handover(stranger, t["id"], self.code(t["id"], "handover"), t["qty"])

    def test_a_dispute_blocks_automatic_confirmation_until_an_officer_resolves_it(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        unit = t["id"]
        self.A.dispute_by(vol, unit, "The supplier counted fewer blankets than were loaded")
        disputes = self.ap.disputes()
        self.assertEqual(len(disputes), 1)
        self.V.resolve_dispute(self.officer.code, disputes[0]["id"], "Recounted the stock together on a video call")
        self.assertEqual(self.ap.disputes(), [])

    def test_a_party_cannot_dispute_somebody_elses_delivery(self):
        key, t = self.trip()
        stranger = self.st.auth.get(self.st.auth.create_account("str2@example.invalid", PW, "supplier", "Other Org", f"OTH2-{self.k}", {"org_type": "ngo", "collection_area": "Rohini"}, "active", "test"))
        with self.assertRaises(Refused):
            self.A.dispute_by(stranger, t["id"], "This is not mine but I am complaining")

    def test_strict_mode_refuses_button_confirmations_from_suppliers_and_volunteers_but_not_officers(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        req = {"action": "pick", "id": "pick-0001-xx", "version": self.board()["version"]}
        for ident in (vol, sup):
            r = self.A.verification_gate(ident, req, "x")
            self.assertEqual((r["code"], r["reason"]), (409, "verification_required"))
        self.assertIsNone(self.A.verification_gate(self.officer, req, "x"))
        self.A.set_settings(self.officer, {"delivery_verification": "optional"})
        self.assertIsNone(self.A.verification_gate(vol, req, "x"))

    def test_gps_alone_never_confirms_anything(self):
        key, t = self.trip()
        vol, sup = self.people(key, t)
        with self.assertRaises(Exception):
            self.V.receipt(vol, t["id"], "", 1)
        r = self.A.verification_gate(vol, {"action": "receive", "lat": 28.6, "lon": 77.2, "id": "rcv-000001"}, "x")
        self.assertEqual(r["reason"], "verification_required")

    # ================================================================== inventory
    def hub_info(self):
        key, t = self.trip()
        doc = self.board()
        name = doc["hubs"][t["hub"]]["name"]
        sid = self.st.auth.create_account(f"inv{key}@example.invalid", PW, "supplier", "Weavers Test", f"WEAV-I{self.k}", {"org_type": "ngo", "collection_area": "Shahdara"}, "active", "test")
        self.st.auth.claim("hub", t["hub"], sid, "test")
        return t["hub"], name, self.st.auth.get(sid)

    def count(self, ident, name, qty, until_h=12):
        self.sub += 1
        req = {"action": "count", "name": name, "quantity": qty, "until": stamp(until_h), "confirmed": True, "item": "blankets", "city": "delhi",
               "id": f"count-{self.k:03d}{self.sub:03d}", "version": self.board()["version"]}
        held = self.A.guard_count(ident, req)
        if held:
            return held
        out = service.secure_execute(self.st.store, self.st.auth, ident, {**req, "version": self.board()["version"]}, gate=self.routes.gate)
        self.A.after_count(ident, req, out)
        return out

    def test_a_normal_count_is_published_exactly_as_reported_with_supplier_reported_provenance(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        out = self.count(sup, name, cur + 5)
        self.assertEqual(out["code"], 200)
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur + 5)
        rows = self.ap.stock_history(hub, 5)
        self.assertEqual((rows[0]["qty"], rows[0]["provenance"], rows[0]["status"]), (cur + 5, "supplier_reported", "published"))
        over = [h for h in self.A.stock_overview()["hubs"] if h["hub"] == hub][0]
        self.assertEqual(over["provenance"], "supplier_reported")   # never presented as physically verified

    def test_negative_counts_are_refused_and_change_nothing(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        out = self.count(sup, name, -5)
        self.assertNotEqual(out["code"], 200)
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur)

    def test_a_duplicate_count_is_a_no_op(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        self.count(sup, name, cur + 3)
        version = self.board()["version"]
        again = self.count(sup, name, cur + 3)
        self.assertEqual(again["reason"], "duplicate")
        self.assertEqual(self.board()["version"], version)
        self.assertEqual(len([r for r in self.ap.stock_history(hub, 10) if r["status"] == "published"]), 1)

    def test_a_suspicious_jump_is_held_and_the_board_keeps_the_old_quantity(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        out = self.count(sup, name, cur + 5000)
        self.assertEqual((out["code"], out["reason"]), (409, "held_for_review"))
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur)
        self.assertFalse([r for r in self.ap.stock_history(hub, 10) if r["status"] == "published"])   # published history excludes held counts
        ev = self.ap.evaluations(kind="inventory_update", decision="flagged")[0]
        self.assertEqual(self.A.detail(ev["id"])["can"].count("approve"), 1)

    def test_an_officer_can_publish_a_held_count_once(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        self.count(sup, name, cur + 5000)
        ev = self.ap.evaluations(kind="inventory_update", decision="flagged")[0]
        self.A.act(self.officer, ev["id"], "approve", "Phoned the supplier and they confirmed the delivery")
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur + 5000)
        with self.assertRaises(Refused):
            self.A.act(self.officer, ev["id"], "approve", "Approving the same held count again")
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur + 5000)

    def test_an_officer_can_reject_a_held_count_and_the_board_is_untouched(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        self.count(sup, name, cur + 5000)
        ev = self.ap.evaluations(kind="inventory_update", decision="flagged")[0]
        self.A.act(self.officer, ev["id"], "reject", "The supplier made a typing mistake")
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur)
        self.assertEqual(self.ap.held(ev["id"])["status"], "dropped")

    def test_concurrent_approvals_of_one_held_count_publish_it_exactly_once(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        self.count(sup, name, cur + 5000)
        ev = self.ap.evaluations(kind="inventory_update", decision="flagged")[0]
        results, gate = [], threading.Barrier(6)

        def approve():
            plan.set_clock(lambda: FROZEN)     # the test clock is per thread: without it this thread reads the machine clock
            gate.wait()
            try:
                self.A.act(self.officer, ev["id"], "approve", "Confirmed with the supplier by phone")
                results.append("ok")
            except Refused as exc:
                results.append(exc.reason)
        threads = [threading.Thread(target=approve) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur + 5000)
        self.assertEqual(len([r for r in self.ap.stock_history(hub, 10) if r["status"] == "published"]), 1)

    def test_revoking_a_published_count_restores_the_previous_figure(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        self.count(sup, name, cur + 5)
        ev = self.ap.evaluations(kind="inventory_update", decision="auto_approved")[0]
        self.A.act(self.officer, ev["id"], "revoke", "The supplier miscounted the stock")
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur)

    def test_physically_verified_stock_is_recorded_separately_and_a_newer_supplier_count_clears_it(self):
        hub, name, sup = self.hub_info()
        cur = self.board()["hubs"][hub]["quantity"]
        self.A.verify_stock(self.officer, {"hub": hub, "note": "Counted the bales in person", "attested": True})
        over = [h for h in self.A.stock_overview()["hubs"] if h["hub"] == hub][0]
        self.assertEqual(over["provenance"], "physically_verified")
        self.count(sup, name, cur + 2)
        over = [h for h in self.A.stock_overview()["hubs"] if h["hub"] == hub][0]
        self.assertEqual(over["provenance"], "supplier_reported")

    def test_stock_is_conserved_a_count_never_creates_blankets_on_other_shelves(self):
        hub, name, sup = self.hub_info()
        before = {k: h["quantity"] for k, h in self.board()["hubs"].items()}
        self.count(sup, name, before[hub] + 7)
        after = {k: h["quantity"] for k, h in self.board()["hubs"].items()}
        self.assertEqual({k for k in after if after[k] != before.get(k)}, {hub})
        self.assertEqual(after[hub] - before[hub], 7)

    def test_only_a_supplier_that_owns_the_point_can_count_it(self):
        hub, name, sup = self.hub_info()
        other = self.st.auth.get(self.st.auth.create_account("oth@example.invalid", PW, "supplier", "Other Org", f"OTH3-{self.k}", {"org_type": "ngo", "collection_area": "Rohini"}, "active", "test"))
        cur = self.board()["hubs"][hub]["quantity"]
        out = self.count(other, name, cur + 1)
        self.assertNotEqual(out["code"], 200)
        self.assertEqual(self.board()["hubs"][hub]["quantity"], cur)

    # ================================================================== dispatch
    def test_dispatch_recommends_and_posts_unclaimed_pickups_only(self):
        res = demo_automation.apply(self.A, self.st, "pickup_opportunity")
        self.assertTrue(res["ok"], res)
        log = [d for d in self.ap.dispatch_log() if d["status"] == "posted"]
        self.assertTrue(log)
        doc = self.board()
        for entry in log:
            p = doc["pickups"][entry["pickup"]]
            self.assertEqual((p["status"], p["created_by"], p["assigned"]), ("open", "AUTO-RULES", None))   # posted, not claimed, nobody assigned
            self.assertIsNone(p["reserved_at"])
            self.assertTrue(entry["detail"]["volunteer"])            # a recommendation is recorded...
        self.assertFalse([t for t in doc["trips"].values() if t.get("pickup") in {e["pickup"] for e in log}])   # ...but no trip (no custody) exists for it

    def test_running_dispatch_again_does_not_duplicate_pickups(self):
        demo_automation.apply(self.A, self.st, "pickup_opportunity")
        self.A.run_dispatch("manual", self.officer.code)     # the first unfocused run may post other genuine opportunities
        settled = json.dumps(self.board()["pickups"], sort_keys=True, default=str)
        ids = {d["pickup"] for d in self.ap.dispatch_log(200) if d["status"] == "posted"}
        for _ in range(2):
            again = self.A.run_dispatch("manual", self.officer.code)
            self.assertEqual(again["created"], [])           # the same situation is never posted twice
        self.assertEqual(json.dumps(self.board()["pickups"], sort_keys=True, default=str), settled)
        self.assertEqual({d["pickup"] for d in self.ap.dispatch_log(200) if d["status"] == "posted"}, ids)
        mine = [(p["hub"], p["site"], p["quantity"]) for p in self.board()["pickups"].values() if p["created_by"] == "AUTO-RULES" and p["status"] == "open"]
        self.assertEqual(len(mine), len(set(mine)))

    def test_concurrent_dispatch_runs_post_each_pickup_at_most_once(self):
        demo_automation.apply(self.A, self.st, "pickup_opportunity")
        known = {t["id"] for t in self.board()["trips"].values()}
        gate = threading.Barrier(4)

        def run():
            plan.set_clock(lambda: FROZEN)
            gate.wait()
            self.A.run_dispatch("manual", self.officer.code)
        threads = [threading.Thread(target=run) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        ids = [t["id"] for t in self.board()["trips"].values()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), len(known))

    def test_dispatch_off_does_nothing(self):
        self.A.set_settings(self.officer, {"dispatch": "off"})
        before = json.dumps(self.board()["trips"], sort_keys=True, default=str)
        out = self.A.run_dispatch("manual", self.officer.code)
        self.assertEqual(json.dumps(self.board()["trips"], sort_keys=True, default=str), before)
        self.assertEqual(out.get("mode"), "off")

    def test_dispatch_in_recommend_mode_does_not_post(self):
        self.A.set_settings(self.officer, {"dispatch": "recommend"})
        before = len(self.board()["trips"])
        self.A.run_dispatch("manual", self.officer.code)
        self.assertEqual(len(self.board()["trips"]), before)

    def test_a_volunteer_claim_of_an_auto_posted_pickup_is_atomic_and_never_made_by_the_rules(self):
        res = demo_automation.apply(self.A, self.st, "pickup_opportunity")
        self.assertTrue(res["ok"])
        log = [d for d in self.ap.dispatch_log() if d["status"] == "posted"]
        self.assertTrue(log)
        pk = log[0]["pickup"]
        vols = []
        for acct in self.st.auth.list_accounts(role="volunteer", status="active"):
            ident = self.st.auth.get(acct["id"])
            if self.board()["volunteers"].get(ident.code.casefold()):
                vols.append(ident)
            if len(vols) == 4:
                break
        self.assertGreaterEqual(len(vols), 2)
        outcomes, gate = [], threading.Barrier(len(vols))

        def claim(v):
            plan.set_clock(lambda: FROZEN)
            doc = self.board()
            req = {"action": "claim", "id": f"claim-{v.code}-{self.k}", "version": doc["version"], "confirmed": True, "pickup": pk}
            gate.wait()
            out = service.secure_execute(self.st.store, self.st.auth, v, req, gate=self.routes.gate)
            outcomes.append(out["code"])
        threads = [threading.Thread(target=claim, args=(v,)) for v in vols]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertLessEqual(outcomes.count(200), 1, outcomes)
        holders = [p for p in self.board()["pickups"].values() if p["id"] == pk and p["assigned"]]
        self.assertLessEqual(len(holders), 1)

    # ================================================================== demo scenarios
    def test_every_simulated_scenario_runs_and_labels_its_records_as_simulated(self):
        listing = demo_automation.listing()
        self.assertEqual(len(listing), 13)
        for item in listing:
            with self.subTest(scenario=item["key"]):
                out = demo_automation.apply(self.A, self.st, item["key"])
                self.assertTrue(out["ok"], out)
                self.assertTrue(out["simulated"])
        self.assertTrue(all(e["simulated"] for e in self.ap.evaluations(limit=500)))

    def test_the_scenarios_show_the_decisions_they_claim(self):
        expect = {"auto_supplier": "auto_approved", "unknown_supplier": "pending_verification", "auto_volunteer": "auto_approved", "duplicate_volunteer": "duplicate",
                  "auth_request": "auto_approved", "duplicate_request": "duplicate", "urgent_escalation": "escalated"}
        for key, decision in expect.items():
            with self.subTest(scenario=key):
                out = demo_automation.apply(self.A, self.st, key)
                self.assertIn(decision, [e["decision"] for e in out["evaluations"]], out)

    def test_a_pending_report_scenario_never_creates_demand(self):
        before = (self.board()["version"], json.dumps(self.board()["sites"], sort_keys=True, default=str), sorted(r["ref"] for r in self.st.demand.requests()))
        out = demo_automation.apply(self.A, self.st, "pending_report")
        self.assertTrue(out["ok"])
        self.assertEqual(out["evaluations"][0]["decision"] in ("pending_verification", "escalated"), True)
        after = (self.board()["version"], json.dumps(self.board()["sites"], sort_keys=True, default=str), sorted(r["ref"] for r in self.st.demand.requests()))
        self.assertEqual(before, after)

    def test_demo_credentials_cannot_authenticate_against_a_live_auth_database(self):
        live = tempfile.TemporaryDirectory(dir=_TMP.name)
        self.addCleanup(live.cleanup)
        other = LocalAuthProvider(Path(live.name) / "auth.sqlite")
        for acct in self.st.auth.list_accounts()[:5]:
            with self.assertRaises(AuthError):
                other.login(acct["email"], PW, "1.1.1.1")

    def test_demo_approvals_are_stored_in_the_demo_folder_and_flagged(self):
        self.assertTrue(self.ap.simulated)
        self.assertTrue(str(self.ap.path).startswith(str(_TMP.name)))
        demo_automation.apply(self.A, self.st, "auto_supplier")
        self.assertTrue(self.ap.evaluations())
        self.assertTrue(all(e["simulated"] for e in self.ap.evaluations()))

    # ================================================================== advisory AI
    def test_the_advisory_text_never_changes_a_decision(self):
        out = demo_automation.apply(self.A, self.st, "unknown_supplier")
        ev = out["evaluations"][0]
        before = self.ap.evaluation(ev["id"])
        note = self.A.explain_alert(ev["id"])
        after = self.ap.evaluation(ev["id"])
        self.assertTrue(note["advisory"])
        self.assertEqual((before["decision"], before["rules"]), (after["decision"], after["rules"]))

    def test_the_application_works_with_no_ai_provider(self):
        a = am.Automation(self.st.store, self.st.auth, self.st.demand, self.st.approvals, self.routes, demo=True, contact=contact.SimulatedOutbox(), advisory=None, background=False, env={})
        out = demo_automation.apply(a, self.st, "auto_supplier")
        self.assertTrue(out["ok"])
        self.assertEqual(out["evaluations"][0]["decision"], "auto_approved")   # every decision was made by the rules alone
        note = a.explain_alert(out["evaluations"][0]["id"])
        self.assertTrue(note["advisory"])
        self.assertIn("rules", note["provider"].lower())   # the built-in, deterministic wording, not a paid service


# ====================================================================== over HTTP
class HttpAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server()
        cls.officer = cls.server.client()
        assert cls.officer.login("officer-test@example.invalid")[0] == 200

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def active(self, role, email, **profile):
        fields = {"supplier": ("Test Org " + email[:3], f"T-{email[:6].upper()}", {"org_type": "ngo", "collection_area": "Rohini"}),
                  "volunteer": ("Test Volunteer " + email[:3], f"V-{email[:6].upper()}", {"service_area": "Rohini", "vehicle_type": "two_wheeler", "capacity": 6, "availability": "flexible"})}[role]
        self.server.auth.create_account(email, PASSWORD, role, fields[0], fields[1], fields[2], "active", "test")
        c = self.server.client()
        self.assertEqual(c.login(email)[0], 200)
        return c

    def test_anonymous_callers_cannot_read_or_change_automation(self):
        c = self.server.client()
        for path in ("/api/automation/summary", "/api/automation/evaluations", "/api/automation/audit", "/api/verify/mine"):
            self.assertIn(c.get(path)[0], (401, 403), path)
        for path in ("/api/automation/decision", "/api/automation/settings", "/api/automation/dispatch/run", "/api/automation/org"):
            self.assertIn(c.post(path, {})[0], (401, 403), path)

    def test_suppliers_and_volunteers_cannot_reach_officer_automation(self):
        sup, vol = self.active("supplier", "perm-s@example.invalid"), self.active("volunteer", "perm-v@example.invalid")
        for c in (sup, vol):
            for path in ("/api/automation/summary", "/api/automation/evaluations", "/api/automation/orgs", "/api/automation/audit", "/api/automation/dispatch"):
                self.assertEqual(c.get(path)[0], 403, path)
            for path, body in (("/api/automation/decision", {"id": "EV-000001", "action": "approve", "reason": "Trying to approve myself"}), ("/api/automation/settings", {"supplier": False}),
                               ("/api/automation/org", {"name": "Fake Org"}), ("/api/automation/enrolment", {"org": "x"}), ("/api/automation/dispatch/run", {}),
                               ("/api/automation/dispute/resolve", {"id": "x", "reason": "nope nope"})):
                self.assertEqual(c.post(path, body)[0], 403, path)

    def test_a_volunteer_cannot_use_supplier_code_steps_and_a_supplier_cannot_use_volunteer_ones(self):
        sup, vol = self.active("supplier", "perm2-s@example.invalid"), self.active("volunteer", "perm2-v@example.invalid")
        self.assertEqual(vol.post("/api/verify/handover", {"unit": "x", "code": "123456", "qty": 1})[0], 403)
        self.assertEqual(sup.post("/api/verify/receipt", {"delivery": "x", "code": "123456", "qty": 1})[0], 403)
        self.assertEqual(sup.post("/api/verify/collect", {"unit": "x", "qty": 1})[0], 403)

    def test_an_officer_can_read_the_dashboard_and_there_are_still_exactly_three_roles(self):
        status, _, body = self.officer.get("/api/automation/summary")
        self.assertEqual(status, 200)
        for key in ("buckets", "settings", "runs", "mode", "providers", "tasks"):
            self.assertIn(key, body)
        self.assertFalse(body["mode"]["demo"])
        from auth import ROLES
        self.assertEqual(ROLES, ("duty_officer", "supplier", "volunteer"))

    def test_live_mode_has_no_simulated_scenario_endpoint(self):
        self.assertIn(self.officer.post("/api/demo/automation", {"scenario": "auto_supplier"})[0], (403, 404, 409))

    def test_supplier_registration_over_http_without_a_code_stays_pending_and_cannot_sign_in(self):
        c = self.server.client()
        status, _, body = c.post("/api/auth/register", {"role": "supplier", "email": "reg-s@example.invalid", "password": PASSWORD, "org_name": "Reg Trust Test",
                                                          "org_code": "REG-T1", "org_type": "ngo", "collection_area": "Rohini", "accept_terms": True, "consent": True})
        self.assertEqual(status, 201, body)
        self.assertEqual(body["status"], "pending")
        self.assertEqual(c.login("reg-s@example.invalid")[0], 403)
        listing = self.officer.get("/api/automation/evaluations?kind=supplier_registration")[2]
        self.assertTrue([e for e in listing["items"] if e["decision"] == "pending_verification"])

    def test_officer_override_over_http_needs_a_reason_and_is_listed_in_history(self):
        c = self.server.client()
        c.post("/api/auth/register", {"role": "supplier", "email": "reg2-s@example.invalid", "password": PASSWORD, "org_name": "Override Trust", "org_code": "REG-T2",
                                      "org_type": "ngo", "collection_area": "Rohini", "accept_terms": True, "consent": True})
        eid = next(e["id"] for e in self.officer.get("/api/automation/evaluations?kind=supplier_registration&q=Override")[2]["items"])
        self.assertEqual(self.officer.post("/api/automation/decision", {"id": eid, "action": "approve", "reason": "ok"})[0], 400)
        self.assertEqual(self.officer.post("/api/automation/decision", {"id": eid, "action": "approve", "reason": "Checked the registration certificate with the registrar"})[0], 200)
        self.assertEqual(c.login("reg2-s@example.invalid")[0], 200)
        detail = self.officer.get(f"/api/automation/evaluation?id={eid}")[2]
        self.assertEqual(detail["state"], "overridden")
        self.assertIn("registrar", detail["review"]["reason"])

    def test_settings_changes_are_officer_only_and_audited(self):
        self.assertEqual(self.officer.post("/api/automation/settings", {"supplier": False})[0], 200)
        self.assertFalse(self.officer.get("/api/automation/summary")[2]["settings"]["supplier"])
        self.assertEqual(self.officer.post("/api/automation/settings", {"supplier": True})[0], 200)
        audit = self.officer.get("/api/automation/audit")[2]["audit"]
        self.assertTrue([a for a in audit if a["action"] == "settings_changed"])

    def test_the_audit_trail_never_contains_passwords_or_one_time_codes(self):
        audit = json.dumps(self.officer.get("/api/automation/audit")[2])
        self.assertNotIn(PASSWORD, audit)
        self.assertNotIn("ENR-", audit)

    def test_live_approvals_database_is_created_beside_the_temporary_auth_database(self):
        self.assertTrue((self.server.dir / "approvals.sqlite").exists())
        import argparse
        import run
        ns = argparse.Namespace(approvals_db=None, auth_db=str(self.server.dir / "auth.sqlite"), demand_db=None, db=None)
        self.assertEqual(run.approvals_path(ns), self.server.dir / "approvals.sqlite")
        ns = argparse.Namespace(approvals_db=None, auth_db=None, demand_db=None, db=str(self.server.dir / "board.sqlite"))
        self.assertEqual(run.approvals_path(ns), self.server.dir / "approvals.sqlite")


if __name__ == "__main__":
    unittest.main()
