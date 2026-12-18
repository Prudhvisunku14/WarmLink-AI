"""Phase 5B.2 unit tests: the explicit approval rules (app/verification_rules.py).

Pure functions of plain facts, so no database, clock or network is involved. Every test names the rule it checks; none is an
always-true check, and each failing branch has its own test.
"""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import verification_rules as vr  # noqa: E402
from plan import IST  # noqa: E402

NOW = datetime(2026, 12, 18, 11, 0, tzinfo=IST)


def ids(rules, passed=None):
    return [r["id"] for r in rules if passed is None or r["passed"] == passed]


def by_id(rules, rid):
    return next(r for r in rules if r["id"] == rid)


def supplier(**kw):
    f = {"name": "Seva Trust", "code": "SEVA-1", "org_type": "ngo", "area": "Karol Bagh", "duplicates": [], "enrolment": {"state": "valid", "org_name": "Seva Trust"}}
    f.update(kw)
    return f


def volunteer(**kw):
    f = {"name": "Asha K", "area": "Rohini", "vehicle": "two_wheeler", "capacity": 6, "availability": "flexible", "typical": (1, 12),
         "contact": {"verified": True, "available": True, "channel": "email"}, "duplicates": [], "blocked": []}
    f.update(kw)
    return f


def request(**kw):
    f = {"ref": "BR-1", "source": "shelter_link", "invite": {"valid": True, "code": "129"}, "code": "129", "code_checked": True, "name": "Northern Ridge",
         "official_name": "Northern Ridge", "area": "Delhi", "people": 45, "usable": 5, "incoming": 0, "requested": 30, "urgency": "normal",
         "needed_by": (NOW + timedelta(hours=24)).isoformat(), "duplicates": [], "board": {"outstanding": 0, "reserved": 0, "in_transit": 0}, "prior": []}
    f.update(kw)
    return f


def inventory(**kw):
    f = {"hub": "h1", "qty": 40, "prev": 35, "until": "2026-12-19T11:00", "history": [], "committed": 0}
    f.update(kw)
    return f


class DecisionPrecedence(unittest.TestCase):
    def test_all_pass_is_auto_approved(self):
        self.assertEqual(vr.decide([vr.rule("X1", "a", "A", True, "ok")]), "auto_approved")

    def test_precedence_reject_over_duplicate_over_flag_over_pending(self):
        mk = lambda *fails: [vr.rule(f"X{i}", "n", "L", False, "d", f) for i, f in enumerate(fails)]  # noqa: E731
        self.assertEqual(vr.decide(mk("pending", "flag", "duplicate", "reject")), "rejected")
        self.assertEqual(vr.decide(mk("pending", "flag", "duplicate")), "duplicate")
        self.assertEqual(vr.decide(mk("pending", "flag")), "flagged")
        self.assertEqual(vr.decide(mk("pending")), "pending_verification")

    def test_info_rule_never_blocks(self):
        self.assertEqual(vr.decide([vr.rule("X1", "a", "A", False, "d", "info")]), "auto_approved")

    def test_urgent_non_approved_is_escalated_not_rejected(self):
        rules = [vr.rule("X1", "a", "A", False, "d", "pending")]
        self.assertEqual(vr.decide(rules, urgent=True, escalate=True), "escalated")
        self.assertEqual(vr.decide(rules, urgent=False, escalate=True), "pending_verification")

    def test_urgent_duplicate_stays_a_duplicate(self):
        self.assertEqual(vr.decide([vr.rule("X1", "a", "A", False, "d", "duplicate")], urgent=True, escalate=True), "duplicate")

    def test_urgency_never_turns_a_clean_record_into_an_escalation(self):
        self.assertEqual(vr.decide([vr.rule("X1", "a", "A", True, "d")], urgent=True, escalate=True), "auto_approved")


class Output(unittest.TestCase):
    def test_every_required_field_is_present_and_no_probability(self):
        out = vr.finish("supplier_registration", "7", vr.supplier_rules(supplier(), NOW), NOW, subject="Seva Trust")
        for key in ("record_id", "kind", "validation", "eligibility", "risks", "rule_outcome", "explanation", "decision", "next_action", "time", "rules"):
            self.assertIn(key, out)
        self.assertEqual(out["rule_outcome"], "5 of 5 rules passed")
        keys = set(out) | {k for r in out["rules"] for k in r}
        for banned in ("confidence", "probability", "likelihood", "score"):
            self.assertFalse([k for k in keys if banned in k.lower()], banned)
        self.assertFalse(any(isinstance(v, float) for v in out.values()))
        self.assertNotIn("%", " ".join(out["explanation"]))

    def test_explanation_lists_every_failed_rule_with_its_reason(self):
        out = vr.finish("supplier_registration", "7", vr.supplier_rules(supplier(enrolment={"state": "none"}), NOW), NOW)
        self.assertEqual(out["decision"], "pending_verification")
        self.assertTrue(any("not independently verified" in line for line in out["explanation"]))
        self.assertEqual(out["rule_outcome"], "4 of 5 rules passed")
        self.assertEqual(out["eligibility"], "unverifiable")

    def test_extra_is_kept_under_its_own_key(self):
        out = vr.finish("citizen_report", "CR-1", vr.report_rules({"area": "x"}, NOW), NOW, extra={"urgency": "high"})
        self.assertEqual(out["extra"], {"urgency": "high"})


class SupplierRules(unittest.TestCase):
    def test_verified_enrolled_supplier_is_auto_approved(self):
        self.assertEqual(vr.finish("supplier_registration", "1", vr.supplier_rules(supplier(), NOW), NOW)["decision"], "auto_approved")

    def test_missing_fields_are_rejected(self):
        self.assertEqual(vr.decide(vr.supplier_rules(supplier(code=""), NOW)), "rejected")

    def test_matching_name_is_not_proof(self):
        rules = vr.supplier_rules(supplier(name="Red Cross Society", enrolment={"state": "none"}), NOW)
        self.assertFalse(by_id(rules, "S5")["passed"])
        self.assertEqual(vr.decide(rules), "pending_verification")

    def test_every_invalid_enrolment_state_blocks_auto_approval(self):
        for state in ("none", "invalid", "expired", "used", "org_revoked"):
            with self.subTest(state=state):
                self.assertNotEqual(vr.decide(vr.supplier_rules(supplier(enrolment={"state": state}), NOW)), "auto_approved")

    def test_duplicate_registration(self):
        rules = vr.supplier_rules(supplier(duplicates=[{"id": "2", "why": "Same organisation code"}]), NOW)
        self.assertEqual(vr.decide(rules), "duplicate")

    def test_declared_name_must_equal_verified_organisation(self):
        rules = vr.supplier_rules(supplier(name="Seva Trust Delhi"), NOW)
        self.assertFalse(by_id(rules, "S4")["passed"])
        self.assertEqual(vr.decide(rules), "flagged")

    def test_placeholder_name_is_flagged(self):
        self.assertFalse(by_id(vr.supplier_rules(supplier(name="test"), NOW), "S3")["passed"])

    def test_individual_with_organisation_name_is_inconsistent(self):
        self.assertFalse(by_id(vr.supplier_rules(supplier(org_type="individual", name="Hope Foundation"), NOW), "S4")["passed"])


class VolunteerRules(unittest.TestCase):
    def test_valid_verified_volunteer_is_auto_approved(self):
        self.assertEqual(vr.decide(vr.volunteer_rules(volunteer(), NOW)), "auto_approved")

    def test_unverified_contact_stays_pending(self):
        rules = vr.volunteer_rules(volunteer(contact={"verified": False, "available": True, "channel": "email"}), NOW)
        self.assertEqual(vr.decide(rules), "pending_verification")
        self.assertIn("not been entered", by_id(rules, "V2")["detail"])

    def test_no_provider_is_reported_honestly(self):
        rules = vr.volunteer_rules(volunteer(contact={"verified": False, "available": False}), NOW)
        self.assertIn("No contact-verification channel", by_id(rules, "V2")["detail"])
        self.assertEqual(vr.decide(rules), "pending_verification")

    def test_duplicate_identity(self):
        self.assertEqual(vr.decide(vr.volunteer_rules(volunteer(duplicates=[{"id": "9", "why": "same email"}]), NOW)), "duplicate")

    def test_suspended_identity_is_flagged(self):
        self.assertEqual(vr.decide(vr.volunteer_rules(volunteer(blocked=[{"status": "suspended", "why": "suspended account"}]), NOW)), "flagged")

    def test_missing_or_non_integer_capacity_is_rejected(self):
        for cap in (0, -3, None, 2.5, True):
            with self.subTest(capacity=cap):
                self.assertEqual(vr.decide(vr.volunteer_rules(volunteer(capacity=cap), NOW)), "rejected")

    def test_capacity_far_above_vehicle_is_flagged(self):
        self.assertEqual(vr.decide(vr.volunteer_rules(volunteer(capacity=40), NOW)), "flagged")

    def test_large_capacity_needs_an_officer(self):
        rules = vr.volunteer_rules(volunteer(vehicle="truck", capacity=200, typical=(40, 400)), NOW)
        self.assertFalse(by_id(rules, "V6")["passed"])
        self.assertEqual(vr.decide(rules), "pending_verification")

    def test_registration_is_not_physical_availability(self):
        self.assertNotIn("available now", " ".join(r["detail"] for r in vr.volunteer_rules(volunteer(), NOW)).lower())


class RequestRules(unittest.TestCase):
    def test_authorised_invite_request_is_auto_approved(self):
        self.assertEqual(vr.decide(vr.request_rules(request(), NOW)), "auto_approved")

    def test_public_form_is_never_auto_approved(self):
        rules = vr.request_rules(request(source="public_form", invite={}), NOW)
        self.assertFalse(by_id(rules, "R3")["passed"])
        self.assertNotEqual(vr.decide(rules), "auto_approved")

    def test_invite_for_a_different_shelter_is_not_authorisation(self):
        self.assertFalse(by_id(vr.request_rules(request(invite={"valid": True, "code": "130"}), NOW), "R3")["passed"])

    def test_expired_or_used_invite_is_not_authorisation(self):
        self.assertFalse(by_id(vr.request_rules(request(invite={"valid": False, "code": "129"}), NOW), "R3")["passed"])

    def test_shelter_not_in_dusib_directory(self):
        rules = vr.request_rules(request(code_checked=False), NOW)
        self.assertFalse(by_id(rules, "R2")["passed"])
        self.assertNotEqual(vr.decide(rules), "auto_approved")

    def test_name_must_match_the_official_record(self):
        self.assertFalse(by_id(vr.request_rules(request(name="Another Shelter"), NOW), "R2")["passed"])

    def test_duplicate_request(self):
        self.assertEqual(vr.decide(vr.request_rules(request(duplicates=[{"ref": "BR-0", "why": "same shelter"}]), NOW)), "duplicate")

    def test_recent_delivery_of_the_same_size_is_a_possible_repeat(self):
        prior = [{"ref": "BR-0", "delivered": 30, "hours": 5}]
        self.assertFalse(by_id(vr.request_rules(request(prior=prior), NOW), "R5")["passed"])

    def test_old_delivery_is_not_a_repeat(self):
        self.assertTrue(by_id(vr.request_rules(request(prior=[{"ref": "BR-0", "delivered": 30, "hours": 90}]), NOW), "R5")["passed"])

    def test_existing_reservation_or_requirement_blocks_auto_approval(self):
        for key in ("outstanding", "reserved", "in_transit"):
            with self.subTest(key=key):
                board = {"outstanding": 0, "reserved": 0, "in_transit": 0, key: 10}
                self.assertFalse(by_id(vr.request_rules(request(board=board), NOW), "R6")["passed"])

    def test_needed_by_bounds(self):
        for hours, ok in ((0.1, False), (1, True), (24 * 8, False)):
            with self.subTest(hours=hours):
                r = vr.request_rules(request(needed_by=(NOW + timedelta(hours=hours)).isoformat()), NOW)
                self.assertEqual(by_id(r, "R7")["passed"], ok)

    def test_missing_needed_by(self):
        self.assertFalse(by_id(vr.request_rules(request(needed_by=None), NOW), "R7")["passed"])

    def test_quantity_comes_from_the_request_never_from_occupancy(self):
        small = vr.request_rules(request(people=45, requested=2), NOW)
        big = vr.request_rules(request(people=450, requested=2), NOW)
        for rules in (small, big):
            self.assertIn("never calculated from occupancy", by_id(rules, "R8")["detail"])
        self.assertTrue(by_id(small, "R8")["passed"])

    def test_more_than_three_per_person_is_inconsistent(self):
        self.assertFalse(by_id(vr.request_rules(request(people=10, requested=40), NOW), "R8")["passed"])

    def test_shelter_with_enough_usable_blankets_is_flagged(self):
        self.assertFalse(by_id(vr.request_rules(request(people=10, usable=30, requested=5), NOW), "R8")["passed"])

    def test_large_quantity_needs_an_officer(self):
        rules = vr.request_rules(request(people=400, requested=600), NOW)
        self.assertFalse(by_id(rules, "R8")["passed"])

    def test_urgency_flag(self):
        self.assertTrue(vr.request_is_urgent({"urgency": "critical"}))
        self.assertFalse(vr.request_is_urgent({"urgency": "normal"}))


class ReportRules(unittest.TestCase):
    def facts(self, **kw):
        f = {"people": 12, "assistance": "blankets", "location_type": "bridge", "notes": "two children and an elderly man, freezing",
             "observed_at": (NOW - timedelta(hours=1)).isoformat()}
        f.update(kw)
        return f

    def test_urgency_points_add_up_to_the_level(self):
        u = vr.report_urgency(self.facts(), NOW)
        self.assertEqual(u["total"], sum(p["points"] for p in u["points"]))
        self.assertEqual(u["level"], "critical")
        self.assertTrue(all(p["why"] for p in u["points"]))

    def test_calm_report_is_low(self):
        u = vr.report_urgency({"people": 1, "assistance": "none", "location_type": "home", "notes": "", "observed_at": (NOW - timedelta(hours=26)).isoformat()}, NOW)
        self.assertEqual(u["level"], "low")

    def test_night_time_adds_a_point(self):
        base = vr.report_urgency(self.facts(observed_at=datetime(2026, 12, 18, 14, 0, tzinfo=IST).isoformat()), datetime(2026, 12, 18, 15, 0, tzinfo=IST))
        night = vr.report_urgency(self.facts(observed_at=datetime(2026, 12, 18, 22, 0, tzinfo=IST).isoformat()), datetime(2026, 12, 18, 23, 0, tzinfo=IST))
        self.assertEqual(night["total"], base["total"] + 1)

    def test_word_match_is_whole_word_only(self):
        self.assertEqual(vr.report_urgency({"notes": "the cold-storage warehouse is closed"}, NOW)["total"], vr.report_urgency({"notes": "cold nights"}, NOW)["total"])
        self.assertEqual(vr.report_urgency({"notes": "scold"}, NOW)["total"], 0)

    def test_a_report_can_never_be_auto_approved_as_demand(self):
        for dup in ([], [{"ref": "CR-0", "why": "same landmark"}]):
            for shelters in ([], [{"code": "129", "name": "Northern Ridge", "km": 0.4}]):
                rules = vr.report_rules({"duplicates": dup, "locality": {"name": "Karol Bagh", "source": "built-in"}, "shelters": shelters}, NOW)
                self.assertFalse(by_id(rules, "C5")["passed"])
                self.assertNotEqual(vr.decide(rules), "auto_approved")

    def test_urgent_unverified_report_is_escalated_not_rejected(self):
        rules = vr.report_rules({"duplicates": [], "locality": None, "shelters": []}, NOW)
        self.assertEqual(vr.decide(rules, urgent=True, escalate=True), "escalated")

    def test_duplicate_report_is_held_as_duplicate(self):
        self.assertEqual(vr.decide(vr.report_rules({"duplicates": [{"ref": "CR-0", "why": "x"}]}, NOW)), "duplicate")

    def test_unlocated_report_is_a_risk_indicator_not_a_block(self):
        rules = vr.report_rules({"duplicates": [], "locality": None, "shelters": []}, NOW)
        self.assertEqual(by_id(rules, "C3")["on_fail"], "info")


class InventoryRules(unittest.TestCase):
    def test_normal_count_is_auto_approved(self):
        self.assertEqual(vr.decide(vr.inventory_rules(inventory(), NOW)), "auto_approved")

    def test_negative_and_non_integer_counts_are_rejected(self):
        for q in (-1, 2.5, "40", None, True):
            with self.subTest(q=q):
                self.assertEqual(vr.decide(vr.inventory_rules(inventory(qty=q), NOW)), "rejected")

    def test_zero_is_a_valid_count(self):
        self.assertTrue(by_id(vr.inventory_rules(inventory(qty=0), NOW), "I1")["passed"])

    def test_identical_recent_count_is_a_duplicate(self):
        hist = [{"qty": 40, "time": (NOW - timedelta(minutes=3)).isoformat(), "until": "2026-12-19T11:00"}]
        self.assertEqual(vr.decide(vr.inventory_rules(inventory(history=hist), NOW)), "duplicate")

    def test_identical_count_long_ago_is_not_a_duplicate(self):
        hist = [{"qty": 40, "time": (NOW - timedelta(hours=3)).isoformat(), "until": "2026-12-19T11:00"}]
        self.assertTrue(by_id(vr.inventory_rules(inventory(history=hist), NOW), "I2")["passed"])

    def test_same_count_with_a_different_expiry_is_not_a_duplicate(self):
        hist = [{"qty": 40, "time": (NOW - timedelta(minutes=3)).isoformat(), "until": "2026-12-20T11:00"}]
        self.assertTrue(by_id(vr.inventory_rules(inventory(history=hist), NOW), "I2")["passed"])

    def test_conflicting_recount_is_flagged(self):
        hist = [{"qty": 100, "time": (NOW - timedelta(minutes=10)).isoformat(), "until": "x"}]
        rules = vr.inventory_rules(inventory(qty=40, history=hist), NOW)
        self.assertFalse(by_id(rules, "I3")["passed"])
        self.assertEqual(vr.decide(rules), "flagged")

    def test_small_recount_difference_is_not_a_conflict(self):
        hist = [{"qty": 100, "time": (NOW - timedelta(minutes=10)).isoformat(), "until": "x"}]
        self.assertTrue(by_id(vr.inventory_rules(inventory(qty=95, history=hist), NOW), "I3")["passed"])

    def test_sudden_jump_is_held(self):
        self.assertFalse(by_id(vr.inventory_rules(inventory(prev=28, qty=5000), NOW), "I4")["passed"])

    def test_jump_needs_both_the_factor_and_the_absolute_step(self):
        self.assertTrue(by_id(vr.inventory_rules(inventory(prev=5, qty=20), NOW), "I4")["passed"])

    def test_count_above_sanity_limit_is_held(self):
        self.assertFalse(by_id(vr.inventory_rules(inventory(prev=40000, qty=60000), NOW), "I4")["passed"])

    def test_oversized_first_count_is_held(self):
        self.assertFalse(by_id(vr.inventory_rules(inventory(prev=None, qty=5000), NOW), "I4")["passed"])

    def test_zero_while_blankets_are_reserved_is_held(self):
        self.assertFalse(by_id(vr.inventory_rules(inventory(qty=0, committed=12), NOW), "I4")["passed"])


class DeliveryRules(unittest.TestCase):
    def facts(self, **kw):
        f = {"stage": "receipt", "unit": "T-1", "token": {"state": "ok"}, "qty": 10, "lo": 1, "hi": 23, "other": None, "dispute": False, "party_ok": True}
        f.update(kw)
        return f

    def test_valid_confirmation_is_approved(self):
        self.assertEqual(vr.decide(vr.delivery_rules(self.facts(), NOW)), "auto_approved")

    def test_every_non_ok_token_state_blocks(self):
        for state in ("none", "expired", "locked", "used", "wrong"):
            with self.subTest(state=state):
                self.assertNotEqual(vr.decide(vr.delivery_rules(self.facts(token={"state": state}), NOW)), "auto_approved")

    def test_expired_and_used_codes_are_rejected_outright(self):
        for state in ("expired", "used"):
            self.assertEqual(vr.decide(vr.delivery_rules(self.facts(token={"state": state}), NOW)), "rejected")

    def test_wrong_party(self):
        self.assertEqual(vr.decide(vr.delivery_rules(self.facts(party_ok=False), NOW)), "rejected")

    def test_quantity_out_of_bounds(self):
        for q in (0, 24, -1, 2.5):
            with self.subTest(q=q):
                self.assertEqual(vr.decide(vr.delivery_rules(self.facts(qty=q), NOW)), "rejected")

    def test_partial_quantity_is_within_bounds(self):
        self.assertTrue(by_id(vr.delivery_rules(self.facts(qty=7), NOW), "D3")["passed"])

    def test_disagreeing_parties_are_flagged(self):
        self.assertEqual(vr.decide(vr.delivery_rules(self.facts(other={"qty": 12}), NOW)), "flagged")

    def test_open_dispute_blocks_automatic_confirmation(self):
        self.assertEqual(vr.decide(vr.delivery_rules(self.facts(dispute=True), NOW)), "flagged")

    def test_a_location_is_never_an_input(self):
        self.assertFalse(any("gps" in r["name"] or "location" in r["name"] for r in vr.delivery_rules(self.facts(), NOW)))

    def test_volunteer_collection_uses_the_signed_in_account_not_a_code(self):
        rules = vr.delivery_rules(self.facts(stage="collection", token={"state": "none"}), NOW)
        self.assertEqual(by_id(rules, "D1")["name"], "party_authenticated")
        self.assertEqual(vr.decide(rules), "auto_approved")


if __name__ == "__main__":
    unittest.main()


class Independence(unittest.TestCase):
    """The rules read nothing but their facts: no database, clock, network, model or advisory text."""

    def test_the_rule_module_imports_no_io_or_model_code(self):
        src = (Path(__file__).resolve().parents[1] / "app" / "verification_rules.py").read_text(encoding="utf-8")
        imports = {line.split()[1].split(".")[0] for line in src.splitlines() if line.startswith(("import ", "from "))}
        self.assertEqual(imports, {"re", "datetime"})
        for word in ("ai_provider", "advisory", "urllib", "sqlite3", "socket", "requests"):
            self.assertNotIn(word, imports)

    def test_the_same_facts_always_give_the_same_decision(self):
        runs = {repr(vr.finish("shelter_request", "BR-1", vr.request_rules(request(), NOW), NOW)) for _ in range(5)}
        self.assertEqual(len(runs), 1)
