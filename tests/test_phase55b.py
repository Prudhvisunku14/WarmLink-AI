"""Phase 5.5B tests: demand intelligence, blanket requests, citizen reports, verification.

Tiers:
  unit   DemandStore + dm.* functions on temporary databases. The DUSIB shelter list is the recorded
         public fixture; every request/report below is a FIX-* structural fixture that lives only in the
         temp directory and says nothing about real need.
  http   run.py on temporary board/auth/demand databases: public endpoints, origin checks, role limits.
No live-counts.sqlite, auth.sqlite or demand.sqlite of the project is ever opened.
"""

import gzip
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import demand as dm  # noqa: E402
import prioritise  # noqa: E402
from auth import AuthError  # noqa: E402
from feeds import IST  # noqa: E402
from service import SQLiteStore, board_state, sync  # noqa: E402
from tests.authhelp import PASSWORD, Server  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
OFFICER = SimpleNamespace(code="OFFICER-T1", id="x")
_n = [0]


def sid():
    _n[0] += 1
    return f"fixsub{_n[0]:012d}"


def stamp(days=1):
    return (datetime.now(IST).replace(tzinfo=None) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")


def request_body(**kw):
    b = dict(submission_id=sid(), opened=0, org_type="government_shelter", code="128", area="FIX Area", city="delhi",
             people=60, usable=10, requested=40, incoming=0, reason="FIX-reason cold nights", needed_by=stamp(1), urgency="high",
             designation="FIX-designation", contact_method="phone", contact="9876543210", accurate=True, consent=True)
    b.update(kw)
    return b


def report_body(**kw):
    b = dict(submission_id=sid(), opened=0, location_type="bridge", area="FIX Area", landmark="FIX landmark", people=5,
             assistance="blankets", observed_at=stamp(0), notes="", follow_up=False)
    b.update(kw)
    return b


def verify_body(ref, **kw):
    b = {"ref": ref, "attested": True, "method": "telephone", "confirmed_qty": 40, "valid_until": stamp(3), "urgency": "high"}
    b.update(kw)
    return b


def fresh_board(path):
    store = SQLiteStore(path)
    raw = {"shelter": gzip.open(FIX / "dusib_2026-12-17_window.html.gz", "rt", encoding="utf-8").read(),
           "weather": (FIX / "open_meteo_2026-12-17T1400.json").read_text(encoding="utf-8")}
    sync(store, lambda k, n: raw[k], datetime(2026, 12, 17, 14, 10, tzinfo=IST))
    return store


def dump(path):
    with closing(sqlite3.connect(path)) as db:
        return "\n".join(db.iterdump())


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        _n[0] += 1
        n = _n[0]
        self.d = dm.DemandStore(self.dir / f"d{n}.sqlite", limits={"request": (500, 3600), "report": (500, 3600)})
        self.board = fresh_board(self.dir / f"b{n}.sqlite")

    def submit(self, **kw):
        return dm.submit_request(self.d, self.board, request_body(**kw), "10.0.0.1")

    def verified(self, **kw):
        r = self.submit(**kw)
        dm.act(self.d, self.board, "start", {"ref": r["reference"]}, OFFICER)
        dm.act(self.d, self.board, "verify", verify_body(r["reference"]), OFFICER)
        return r


class PublicValidation(Base):
    def test_valid_request_gets_reference_token_and_pending(self):
        r = self.submit()
        self.assertTrue(r["reference"].startswith("BR-"))
        self.assertGreaterEqual(len(r["token"]), 24)
        self.assertEqual(self.d.request(r["reference"])["status"], "pending")
        self.assertIn("awaiting verification", r["message"])
        self.assertIn("does not guarantee", r["message"])

    def test_required_and_range_validation(self):
        for bad in ({"people": 0}, {"requested": 0}, {"requested": 700}, {"urgency": "now"}, {"accurate": False}, {"consent": False},
                    {"designation": ""}, {"reason": "x"}, {"needed_by": "2001-01-01T10:00"}, {"org_type": "bank"}, {"code": "999999"},
                    {"city": "mumbai"}, {"contact": ""}):
            with self.assertRaises(dm.Invalid, msg=str(bad)):
                dm.submit_request(self.d, self.board, request_body(**bad), "10.0.0.1")
        self.assertEqual(self.d.requests(), [])

    def test_manual_organisation_is_unverified(self):
        r = self.submit(org_type="ngo_shelter", code="", name="FIX Relief Trust")
        rec = self.d.request(r["reference"])
        self.assertFalse(rec["body"]["code_checked"])
        self.assertEqual(rec["code"], "")

    def test_dusib_code_resolves_official_name(self):
        r = self.submit(code="128", name="Typed Name That Is Ignored")
        rec = self.d.request(r["reference"])
        self.assertTrue(rec["body"]["code_checked"])
        self.assertNotEqual(rec["name"], "Typed Name That Is Ignored")

    def test_free_text_rejects_contact_details_and_markup(self):
        with self.assertRaises(dm.Invalid):
            self.submit(reason="call me on 9876543210 please")
        with self.assertRaises(dm.Invalid):
            self.submit(area="<script>alert(1)</script>")

    def test_honeypot_and_too_fast(self):
        with self.assertRaises(AuthError):
            self.submit(website="http://spam.example.invalid")
        with self.assertRaises(AuthError) as c:
            self.submit(opened=int(datetime.now(IST).timestamp() * 1000))
        self.assertEqual(c.exception.reason, "too_fast")

    def test_bad_submission_id_rejected(self):
        with self.assertRaises(AuthError):
            self.submit(submission_id="short")

    def test_rate_limit_per_address(self):
        d = dm.DemandStore(self.dir / "rl.sqlite", limits={"request": (2, 3600)})

        def go(ip):
            return dm.submit_request(d, self.board, request_body(org_type="other_authorised", code="", name="FIX Org " + "abcdefghij"[_n[0] % 10] * 4), ip)
        go("9.9.9.9")
        go("9.9.9.9")
        with self.assertRaises(AuthError) as c:
            go("9.9.9.9")
        self.assertEqual(c.exception.status, 429)
        go("9.9.9.8")  # another address is unaffected

    def test_exact_retry_is_idempotent_and_returns_same_token(self):
        body = request_body()
        a = dm.submit_request(self.d, self.board, body, "10.0.0.1")
        b = dm.submit_request(self.d, self.board, body, "10.0.0.1")
        self.assertTrue(a["created"])
        self.assertFalse(b["created"])
        self.assertEqual((a["reference"], a["token"]), (b["reference"], b["token"]))
        self.assertEqual(len(self.d.requests()), 1)

    def test_citizen_report_valid_and_validation(self):
        r = dm.submit_report(self.d, report_body(), "10.0.0.2")
        self.assertTrue(r["reference"].startswith("CR-"))
        self.assertIn("unverified lead", r["message"])
        for bad in ({"people": 0}, {"assistance": "cash"}, {"location_type": "moon"}, {"landmark": ""},
                    {"geo": {"lat": 10, "lon": 10}},
                    {"follow_up": True, "consent": False, "contact_method": "phone", "contact": "9876543210"},
                    {"observed_at": stamp(5)}):
            with self.assertRaises(dm.Invalid, msg=str(bad)):
                dm.submit_report(self.d, report_body(**bad), "10.0.0.2")

    def test_report_never_creates_demand_or_dispatch(self):
        before = json.dumps(board_state(self.board.get())["sites"])
        dm.submit_report(self.d, report_body(), "10.0.0.2")
        self.assertEqual(self.d.requests(), [])
        self.assertEqual(json.dumps(board_state(self.board.get())["sites"]), before)

    def test_report_geolocation_is_coarsened(self):
        r = dm.submit_report(self.d, report_body(geo={"lat": 28.613939, "lon": 77.209021}), "10.0.0.2")
        geo = self.d.report(r["reference"])["body"]["geo"]
        self.assertEqual((geo["lat"], geo["lon"]), (28.61, 77.21))

    def test_report_without_geo_has_none(self):
        r = dm.submit_report(self.d, report_body(), "10.0.0.2")
        self.assertIsNone(self.d.report(r["reference"])["body"]["geo"])


class Privacy(Base):
    def test_track_requires_token_and_hides_private_data(self):
        r = self.submit()
        with self.assertRaises(AuthError) as c1:
            dm.track(self.d, self.board, r["reference"], "wrong", "1.2.3.4")
        with self.assertRaises(AuthError) as c2:
            dm.track(self.d, self.board, "BR-00000000", r["token"], "1.2.3.4")
        self.assertEqual(str(c1.exception), str(c2.exception))
        self.assertEqual(c1.exception.status, 404)
        t = dm.track(self.d, self.board, r["reference"], r["token"], "1.2.3.4")
        text = json.dumps(t)
        self.assertEqual(t["status_label"], "Submitted")
        for secret in ("9876543210", "FIX-designation", "OFFICER"):
            self.assertNotIn(secret, text)

    def test_tracking_does_not_leak_officer_notes(self):
        r = self.submit()
        dm.act(self.d, self.board, "start", {"ref": r["reference"]}, OFFICER)
        dm.act(self.d, self.board, "attempt", {"ref": r["reference"], "method": "telephone", "outcome": "reached", "attested": True,
                                               "note": "FIX-private-officer-note"}, OFFICER)
        dm.act(self.d, self.board, "verify", verify_body(r["reference"], confirmed_qty=30, note="FIX-private-adjust-note"), OFFICER)
        text = json.dumps(dm.track(self.d, self.board, r["reference"], r["token"], "1.2.3.4"))
        self.assertNotIn("FIX-private", text)
        self.assertNotIn(OFFICER.code, text)

    def test_tokens_stored_only_as_hashes(self):
        r = self.submit()
        self.assertNotIn(r["token"], dump(self.d.path))

    def test_contact_in_separate_table_and_not_in_lists(self):
        r = self.submit()
        text = (json.dumps(dm.list_requests(self.d, {}, self.board)) + json.dumps(dm.request_detail(self.d, self.board, r["reference"]))
                + json.dumps(dm.summary(self.d, self.board)))
        self.assertNotIn("9876543210", text)
        c = dm.contact_for(self.d, r["reference"], OFFICER)
        self.assertIn("9876543210", json.dumps(c))
        self.assertIn("contact_viewed", [e["kind"] for e in self.d.events(r["reference"])])

    def test_report_contact_hidden_until_audited_reveal(self):
        r = dm.submit_report(self.d, report_body(follow_up=True, consent=True, contact_method="phone", contact="9123456789"), "10.0.0.2")
        self.assertNotIn("9123456789", json.dumps(dm.list_reports(self.d, {})))
        self.assertIn("9123456789", json.dumps(dm.report_contact(self.d, r["reference"], OFFICER)))
        self.assertIn("contact_viewed", [e["kind"] for e in self.d.events(r["reference"])])

    def test_reports_never_plotted(self):
        dm.submit_report(self.d, report_body(geo={"lat": 28.61, "lon": 77.21}), "10.0.0.2")
        m = dm.demand_map(self.d, self.board)
        self.assertEqual(m["markers"], [])
        self.assertNotIn("28.61", json.dumps(m))

    def test_retention_purges_report_details_and_contact(self):
        clock = [datetime.now(IST)]
        d = dm.DemandStore(self.dir / "ret.sqlite", clock=lambda: clock[0], limits={"report": (50, 3600)})
        observed = clock[0].replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M")
        r = dm.submit_report(d, report_body(notes="FIX-sensitive-note", follow_up=True, consent=True, contact_method="phone",
                                            contact="9123456789", observed_at=observed), "10.0.0.2")
        subject = d.report(r["reference"])["id"]
        clock[0] += timedelta(days=dm.RETENTION["report_max_days"] + 1)
        d.purge()
        self.assertNotIn("FIX-sensitive-note", json.dumps(d.report(r["reference"])["body"]))
        self.assertIsNone(d.contact(subject))


class Lifecycle(Base):
    def test_start_verify_flow_writes_board_once(self):
        ref = self.submit()["reference"]
        dm.act(self.d, self.board, "start", {"ref": ref}, OFFICER)
        self.assertEqual(self.d.request(ref)["status"], "under_verification")
        dm.act(self.d, self.board, "verify", verify_body(ref, confirmed_qty=35, note="caretaker confirmed 35"), OFFICER)
        rec = self.d.request(ref)
        self.assertEqual(rec["status"], "verified")
        self.assertEqual(rec["verification"]["confirmed_qty"], 35)
        self.assertEqual(rec["verification"]["officer"], OFFICER.code)
        self.assertEqual(self.board.get()["sites"]["ns-128"]["quantity"], 35)
        self.assertIn("verified", [e["kind"] for e in self.d.events(ref)])

    def test_cannot_verify_without_start_attestation_method_or_reason(self):
        ref = self.submit()["reference"]
        with self.assertRaises(AuthError):
            dm.act(self.d, self.board, "verify", verify_body(ref), OFFICER)  # still pending
        dm.act(self.d, self.board, "start", {"ref": ref}, OFFICER)
        for bad in ({"attested": False}, {"method": "psychic"}, {"confirmed_qty": 0}, {"valid_until": stamp(-1)},
                    {"valid_until": stamp(90)}, {"confirmed_qty": 10}):  # an adjusted quantity needs a reason
            with self.assertRaises(AuthError, msg=str(bad)):
                dm.act(self.d, self.board, "verify", verify_body(ref, **bad), OFFICER)
        self.assertNotIn("ns-128", self.board.get()["sites"])

    def test_repeat_verification_does_not_double_count(self):
        ref = self.verified()["reference"]
        dm.act(self.d, self.board, "verify", verify_body(ref), OFFICER)
        dm.act(self.d, self.board, "verify", verify_body(ref), OFFICER)
        self.assertEqual(self.board.get()["sites"]["ns-128"]["quantity"], 40)

    def test_second_request_for_same_shelter_needs_explicit_replace(self):
        self.verified()
        r2 = self.submit(requested=41)["reference"]
        dm.act(self.d, self.board, "start", {"ref": r2}, OFFICER)
        with self.assertRaises(AuthError) as c:
            dm.act(self.d, self.board, "verify", verify_body(r2, confirmed_qty=40, note="FIX adjusted"), OFFICER)
        self.assertEqual(c.exception.reason, "existing_requirement")
        dm.act(self.d, self.board, "verify", verify_body(r2, replace_existing=True, confirmed_qty=40, note="FIX adjusted"), OFFICER)
        self.assertEqual(self.board.get()["sites"]["ns-128"]["quantity"], 40)  # replaced, never 80

    def test_illegal_transitions_blocked(self):
        ref = self.submit()["reference"]
        dm.act(self.d, self.board, "reject", {"ref": ref, "note": "FIX reason"}, OFFICER)
        for op, extra in (("start", {}), ("verify", verify_body(ref)), ("expire", {}), ("reconfirm", {"note": "x"})):
            with self.assertRaises(AuthError, msg=op):
                dm.act(self.d, self.board, op, {**extra, "ref": ref}, OFFICER)
        self.assertEqual(self.d.request(ref)["status"], "rejected")

    def test_reject_needs_reason_and_never_touches_board(self):
        ref = self.submit()["reference"]
        with self.assertRaises(AuthError):
            dm.act(self.d, self.board, "reject", {"ref": ref}, OFFICER)
        dm.act(self.d, self.board, "reject", {"ref": ref, "note": "FIX reason"}, OFFICER)
        self.assertNotIn("ns-128", self.board.get()["sites"])

    def test_unverified_states_never_reach_optimiser_inputs(self):
        self.submit()
        rejected = self.submit(code="129")["reference"]
        dm.act(self.d, self.board, "reject", {"ref": rejected, "note": "FIX"}, OFFICER)
        under = self.submit(code="130")["reference"]
        dm.act(self.d, self.board, "start", {"ref": under}, OFFICER)
        self.assertEqual(self.board.get()["sites"], {})
        self.assertEqual(board_state(self.board.get())["sites"], {})
        self.assertEqual(dm.priority(self.d, self.board)["verified"]["items"], [])

    def test_verified_shelter_enters_board_sites(self):
        self.verified()
        self.assertIn("ns-128", board_state(self.board.get())["sites"])
        items = dm.priority(self.d, self.board)["verified"]["items"]
        self.assertEqual(len(items), 1)

    def test_expiry_excludes_from_active_demand(self):
        ref = self.verified()["reference"]
        dm.act(self.d, self.board, "expire", {"ref": ref, "note": "closed"}, OFFICER)
        self.assertEqual(self.d.request(ref)["status"], "expired")
        self.assertEqual(dm.priority(self.d, self.board)["verified"]["items"], [])

    def test_reconfirm_returns_to_verification(self):
        ref = self.verified()["reference"]
        dm.act(self.d, self.board, "reconfirm", {"ref": ref, "note": "check again"}, OFFICER)
        self.assertEqual(self.d.request(ref)["status"], "under_verification")

    def test_duplicate_flagged_not_merged_then_resolved(self):
        a = self.submit()["reference"]
        b = self.submit(requested=41)["reference"]  # same shelter, different figures: flagged, not merged
        self.assertEqual(len(self.d.requests()), 2)
        rows = dm.list_requests(self.d, {}, self.board)
        self.assertTrue(all(r["flags"] for r in rows["items"]), "same-shelter twins should both be flagged")
        with self.assertRaises(AuthError):
            dm.act(self.d, self.board, "duplicate", {"ref": b, "other": a}, OFFICER)  # a reason is required
        dm.act(self.d, self.board, "duplicate", {"ref": b, "other": a, "note": "same shelter, same night"}, OFFICER)
        self.assertEqual(self.d.request(b)["status"], "duplicate")
        self.assertEqual(self.d.request(a)["status"], "pending")  # original preserved
        self.assertTrue(self.d.events(b))

    def test_keep_separate_records_reason(self):
        a = self.submit()["reference"]
        b = self.submit(requested=41)["reference"]
        dm.act(self.d, self.board, "separate", {"ref": b, "other": a, "note": "different wing"}, OFFICER)
        self.assertEqual(self.d.request(b)["status"], "pending")
        self.assertIn("kept_separate", [e["kind"] for e in self.d.events(b)])


class Fulfilment(Base):
    def test_fulfilment_derived_from_ledger(self):
        ref = self.verified()["reference"]
        f = dm.fulfilment(self.d.request(ref), board_state(self.board.get()))
        self.assertEqual(f["state"], "verified")
        self.assertEqual((f["confirmed"], f["outstanding"], f["delivered"]), (40, 40, 0))

    def test_partial_fulfilment_after_receipt(self):
        ref = self.verified()["reference"]
        rec = self.d.request(ref)
        st = board_state(self.board.get())  # derived copy; the stored board is not modified
        st["ops"]["requests"]["ns-128"]["received_qty"] = 15
        st["sites"]["ns-128"]["quantity"] = 25
        f = dm.fulfilment(rec, st)
        self.assertEqual((f["state"], f["delivered"], f["outstanding"]), ("partially_fulfilled", 15, 25))
        st["ops"]["requests"]["ns-128"]["received_qty"] = 40
        st["sites"]["ns-128"]["quantity"] = 0
        self.assertEqual(dm.fulfilment(rec, st)["state"], "fulfilled")

    def test_requester_view_stays_pending_without_officer(self):
        r = self.submit()
        self.assertEqual(dm.track(self.d, self.board, r["reference"], r["token"], "1.1.1.1")["status"], "pending")


class Invites(Base):
    def test_invite_lifecycle_and_replay(self):
        inv = dm.make_invite(self.d, self.board, {"code": "128", "hours": 24}, OFFICER)
        self.assertGreaterEqual(len(inv["token"]), 30)
        self.assertEqual(dm.invite_info(self.d, inv["token"], "5.5.5.5", self.board)[1]["code"], "128")
        first = request_body(token=inv["token"], org_type="other_authorised", code="999")
        out = dm.invite_submit(self.d, self.board, first, "5.5.5.5")
        rec = self.d.request(out["reference"])
        self.assertEqual(rec["code"], "128")  # the link decides the shelter, not the form
        self.assertEqual(rec["status"], "pending")
        again = dm.invite_submit(self.d, self.board, first, "5.5.5.5")  # lost reply, same submission id
        self.assertEqual(again["reference"], out["reference"])
        with self.assertRaises(AuthError):  # a new submission through the same link is a replay
            dm.invite_submit(self.d, self.board, request_body(token=inv["token"]), "5.5.5.5")
        self.assertEqual(len(self.d.requests()), 1)

    def test_revoked_and_expired_invites(self):
        inv = dm.make_invite(self.d, self.board, {"code": "128", "hours": 1}, OFFICER)
        dm.revoke_invite(self.d, {"id": inv["id"]}, OFFICER)
        with self.assertRaises(AuthError):
            dm.invite_info(self.d, inv["token"], "5.5.5.5", self.board)
        clock = [datetime.now(IST)]
        d = dm.DemandStore(self.dir / "inv.sqlite", clock=lambda: clock[0])
        i2 = dm.make_invite(d, self.board, {"code": "128", "hours": 1}, OFFICER)
        clock[0] += timedelta(hours=2)
        with self.assertRaises(AuthError):
            dm.invite_info(d, i2["token"], "5.5.5.5", self.board)

    def test_invite_for_unknown_shelter_and_unknown_token(self):
        with self.assertRaises(AuthError):
            dm.make_invite(self.d, self.board, {"code": "999999", "hours": 24}, OFFICER)
        with self.assertRaises(AuthError):
            dm.invite_info(self.d, "x" * 40, "5.5.5.5", self.board)

    def test_invite_tokens_hashed_and_not_in_summary(self):
        inv = dm.make_invite(self.d, self.board, {"code": "128", "hours": 24}, OFFICER)
        self.assertNotIn(inv["token"], dump(self.d.path))
        self.assertNotIn(inv["token"], json.dumps(dm.summary(self.d, self.board)))

    def test_invite_guessing_is_rate_limited(self):
        for _ in range(20):
            with self.assertRaises(AuthError):
                dm.invite_info(self.d, "y" * 40, "6.6.6.6", self.board)
        with self.assertRaises(AuthError) as c:
            dm.invite_info(self.d, "y" * 40, "6.6.6.6", self.board)
        self.assertEqual(c.exception.status, 429)


class Coordinates(Base):
    GOOD = {"kind": "shelter", "key": "128", "lat": 28.6139, "lon": 77.2090, "source": "field_survey", "attested": True, "note": "FIX survey"}

    def test_empty_map_has_no_invented_markers(self):
        m = dm.demand_map(self.d, self.board)
        self.assertEqual(m["markers"], [])
        self.assertEqual(m["counts"]["recorded_locations"], 0)
        self.assertGreater(m["counts"]["shelters"], 0)

    def test_missing_coordinates_reported_as_unlocated(self):
        self.submit()
        m = dm.demand_map(self.d, self.board)
        self.assertEqual(m["markers"], [])
        self.assertEqual(m["unlocated"][0]["reason"], "Location not verified")

    def test_coordinates_validated_and_attested(self):
        for bad in ({"lat": 10}, {"lon": 200}, {"lat": "28.6"}, {"source": "guess"}, {"attested": False}, {"note": ""},
                    {"key": "999999"}, {"kind": "moon"}):
            with self.assertRaises(AuthError, msg=str(bad)):
                dm.set_coordinates(self.d, self.board, {**self.GOOD, **bad}, OFFICER)
        dm.set_coordinates(self.d, self.board, self.GOOD, OFFICER)
        m = dm.demand_map(self.d, self.board)
        self.assertEqual([x["key"] for x in m["markers"]], ["shelter:128"])
        self.assertEqual(m["markers"][0]["verified_by"], OFFICER.code)
        dm.remove_coordinates(self.d, {"key": "shelter:128"}, OFFICER)
        self.assertEqual(dm.demand_map(self.d, self.board)["markers"], [])

    def test_urgent_marker_only_with_verified_coordinates(self):
        self.verified()
        self.assertEqual(dm.demand_map(self.d, self.board)["markers"], [])
        dm.set_coordinates(self.d, self.board, self.GOOD, OFFICER)
        kinds = {m["key"]: m["kind"] for m in dm.demand_map(self.d, self.board)["markers"]}
        self.assertEqual(kinds["shelter:128"], "urgent")


class Prioritisation(Base):
    def test_summary_counts(self):
        self.verified()
        self.submit(code="129")
        dm.submit_report(self.d, report_body(), "10.0.0.2")
        c = dm.summary(self.d, self.board)["counts"]
        self.assertEqual(c["verified"], 1)
        self.assertEqual(c["pending"], 1)
        self.assertEqual(c["outstanding_blankets"], 40)

    def test_priority_is_deterministic(self):
        a = dm.priority(self.d, self.board)
        b = dm.priority(self.d, self.board)
        self.assertEqual(json.dumps(a["potential"]["items"]), json.dumps(b["potential"]["items"]))
        self.assertTrue(a["potential"].get("method"))

    def test_potential_list_excludes_shelters_with_verified_request(self):
        self.verified()
        codes = {str(i.get("code")) for i in dm.priority(self.d, self.board)["potential"]["items"]}
        self.assertNotIn("128", codes)

    def test_public_data_never_creates_requests(self):
        dm.priority(self.d, self.board)
        dm.summary(self.d, self.board)
        self.assertEqual(self.d.requests(), [])
        self.assertEqual(self.board.get()["sites"], {})

    def test_config_is_documented_and_not_ml(self):
        self.assertIsInstance(prioritise.CONFIG, dict)
        self.assertTrue(prioritise.method_text("potential"))


class HttpTier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.officer = cls.srv.client()
        cls.officer.login("officer-test@example.invalid", PASSWORD)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def test_public_post_needs_same_origin(self):
        c = self.srv.client()
        self.assertEqual(c.post("/api/public/report", report_body(), origin=False)[0], 403)
        self.assertEqual(c.post("/api/public/report", report_body(), headers={"Origin": "http://evil.example.invalid"})[0], 403)

    def test_public_validation_error_is_422_with_fields_only(self):
        s, _, body = self.srv.client().post("/api/public/report", report_body(people=0))
        self.assertEqual(s, 422)
        self.assertIn("people", body["fields"])
        self.assertNotIn("Traceback", json.dumps(body))

    def test_oversized_public_body_rejected(self):
        s, _, _ = self.srv.client().post("/api/public/report", report_body(notes="x" * 9000))
        self.assertIn(s, (400, 413))

    def test_public_report_reaches_officers_only(self):
        s, _, out = self.srv.client().post("/api/public/report", report_body(area="FIX HTTP Area"))
        self.assertEqual(s, 201)
        self.assertEqual(self.srv.client().get("/api/demand/reports")[0], 401)
        s, _, rows = self.officer.get("/api/demand/reports")
        self.assertEqual(s, 200)
        self.assertIn(out["reference"], json.dumps(rows))

    def test_demand_endpoints_require_sign_in(self):
        anon = self.srv.client()
        for path in ("summary", "requests", "reports", "priority", "map"):
            self.assertEqual(anon.get("/api/demand/" + path)[0], 401, path)
        self.assertEqual(anon.post("/api/demand/act", {"op": "start"})[0], 401)

    def test_officer_endpoints_respond(self):
        for path in ("summary", "requests", "reports", "priority", "map"):
            self.assertEqual(self.officer.get("/api/demand/" + path)[0], 200, path)

    def test_track_endpoint_generic_404(self):
        s, _, body = self.srv.client().post("/api/public/track", {"reference": "BR-ABCDEF12", "token": "nope"})
        self.assertEqual(s, 404)
        self.assertIn("could not find", body["error"])

    def test_demand_endpoints_are_officer_only_in_role_map(self):
        from access import ENDPOINTS
        found = [ep for ep in ENDPOINTS if "/api/demand/" in ep]
        self.assertTrue(found)
        for ep in found:
            self.assertEqual(tuple(ENDPOINTS[ep]), ("duty_officer",), ep)

    def test_server_created_no_project_demand_database(self):
        self.assertFalse((ROOT / "demand.sqlite").exists())


class PendingBusiness(unittest.TestCase):
    @unittest.skip("PENDING: end-to-end allocation of a verified request to real supplier stock and real volunteers needs authorised records")
    def test_end_to_end_with_real_stock(self):
        pass


if __name__ == "__main__":
    unittest.main()
