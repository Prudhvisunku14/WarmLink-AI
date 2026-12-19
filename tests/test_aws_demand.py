"""Phase 5C: the DynamoDB demand store against the SQLite one.

MOCK tests: `MemoryTable` stands in for DynamoDB (see tests/test_aws_tables.py for what that does and does not prove). Every request and report
here is a structural fixture in a temporary directory. Nothing is sent anywhere and no project database is opened.
"""

import inspect
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import demand as dm  # noqa: E402
from auth import AuthError  # noqa: E402
from aws import demand_repo  # noqa: E402
from aws.demand_repo import DynamoDemandStore  # noqa: E402
from aws.tables import MemoryTable, Throttled, Transient  # noqa: E402
from feeds import IST  # noqa: E402
from tests.test_aws_approvals import race  # noqa: E402
from tests.test_phase55b import report_body, request_body  # noqa: E402

# One controlled clock for the whole module. It is a constant: nothing here depends on when the module was imported, on the wall clock at the
# time a test runs, on test order or on how long the suite takes (the project's frozen demonstration clock is the same instant).
START = datetime(2026, 12, 18, 10, 0, tzinfo=IST)


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


def at(days=0, **kw):
    """A fixture time as the public forms send it, counted from the controlled clock (the shared helpers in tests.test_phase55b count from the wall clock)."""
    return (START.replace(tzinfo=None) + timedelta(days=days, **kw)).strftime("%Y-%m-%dT%H:%M")


def clean_request(**kw):
    kw.setdefault("needed_by", at(1))
    body = request_body(**kw)
    clean, contact = dm.validate_request(body, {"128": {"name": "FIX Shelter", "code": "128"}}, START, None)
    return body, clean, contact


def clean_report(**kw):
    kw.setdefault("observed_at", at(0))
    body = report_body(**kw)
    clean, contact = dm.validate_report(body, START)
    return body, clean, contact


class Pair(unittest.TestCase):
    """The same calls on both stores."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.limits = {"request": (500, 3600), "report": (500, 3600)}
        self.sql = dm.DemandStore(Path(self.tmp.name) / "d.sqlite", clock=self.clock, limits=self.limits)
        self.table = MemoryTable()
        self.ddb = DynamoDemandStore(self.table, clock=self.clock, limits=self.limits, secret="unit-test-secret")
        self.sql.rand = self.ddb.rand = lambda n, c=iter(range(10 ** 6)): f"{next(c):0{n * 2}x}"[-n * 2:]


class Coverage(unittest.TestCase):
    def test_every_public_method_is_ported_or_declared(self):
        public = {n for n, f in inspect.getmembers(dm.DemandStore, inspect.isfunction) if not n.startswith("_")}
        ported = set(demand_repo.PORTED) | {"purge_shift_locations"}
        self.assertEqual(sorted(public - ported - {"close"}), [], "a DemandStore method is neither ported nor declared")

    def test_ported_methods_exist_with_the_same_parameters(self):
        for name in demand_repo.PORTED:
            a, b = getattr(dm.DemandStore, name), getattr(DynamoDemandStore, name)
            pa = [p for p in inspect.signature(a).parameters][1:]
            pb = [p for p in inspect.signature(b).parameters][1:]
            self.assertEqual(pa, pb, name)


class RequestParity(Pair):
    def test_create_read_list_update_match(self):
        body, clean, contact = clean_request()
        a = self.sql.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        b = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        self.assertEqual((a[0]["status"], a[2]), (b[0]["status"], b[2]))
        self.assertEqual(len(b[1]), 36)
        ra, rb = self.sql.request(a[0]["ref"]), self.ddb.request(b[0]["ref"])
        for k in ("status", "source", "org_type", "name", "code", "area", "urgency", "needed_by", "requested", "people", "body", "verification"):
            self.assertEqual(ra[k], rb[k], k)
        self.assertEqual(self.ddb.contact(rb["id"]), self.sql.contact(ra["id"]))
        self.clock.advance(minutes=5)
        for s in (self.sql, self.ddb):
            s.update_request(s.request(s.by_sub(body["submission_id"])["ref"])["ref"], status="verified", verification={"valid_until": "2099-01-01T00:00", "site_key": "k"})
        self.assertEqual(self.sql.by_sub(body["submission_id"])["verification"], self.ddb.by_sub(body["submission_id"])["verification"])
        self.assertEqual([r["status"] for r in self.sql.requests(("verified",))], [r["status"] for r in self.ddb.requests(("verified",))])
        self.assertEqual(self.ddb.requests(("pending",)), [])

    def test_same_submission_id_gives_the_original_back(self):
        body, clean, contact = clean_request()
        first = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        again = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        self.assertTrue(first[2])
        self.assertFalse(again[2])
        self.assertEqual(first[0]["ref"], again[0]["ref"])
        self.assertEqual(first[1], again[1], "a lost reply can be repeated and gets the same token")
        self.assertEqual(len(self.ddb.requests()), 1)

    def test_identical_requests_from_different_submissions_are_duplicates(self):
        body, clean, contact = clean_request()
        first = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        twin = self.ddb.create_request(clean, contact, body["submission_id"] + "x", "public_form", "10.0.0.2")
        self.assertEqual((twin[0]["ref"], twin[1], twin[2]), (first[0]["ref"], None, False))
        self.clock.advance(hours=25)
        later = self.ddb.create_request(clean, contact, body["submission_id"] + "y", "public_form", "10.0.0.2")
        self.assertTrue(later[2], "after the duplicate window the same request is accepted as new")

    def test_a_closed_twin_does_not_block_a_new_request(self):
        body, clean, contact = clean_request()
        first = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        self.ddb.update_request(first[0]["ref"], status="rejected")
        again = self.ddb.create_request(clean, contact, body["submission_id"] + "z", "public_form", "10.0.0.1")
        self.assertTrue(again[2])
        self.assertNotEqual(again[0]["ref"], first[0]["ref"])

    def test_events_and_public_filter_match(self):
        body, clean, contact = clean_request()
        for s in (self.sql, self.ddb):
            ref = s.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")[0]["ref"]
            self.clock.advance(seconds=1)
            s.event(ref, "officer", "note", {"x": 1}, public=False)
        sa, sb = self.sql.requests()[0]["ref"], self.ddb.requests()[0]["ref"]
        self.assertEqual([(e["actor"], e["kind"]) for e in self.sql.events(sa)], [(e["actor"], e["kind"]) for e in self.ddb.events(sb)])
        self.assertEqual([e["kind"] for e in self.ddb.events(sb, public_only=True)], ["submitted"])

    def test_requests_are_listed_newest_first(self):
        refs = []
        for i in range(3):
            body, clean, contact = clean_request(requested=40 + i)
            refs.append(self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")[0]["ref"])
            self.clock.advance(minutes=1)
        self.assertEqual([r["ref"] for r in self.ddb.requests()], refs[::-1])


class ContactAndRetention(Pair):
    def test_contact_lives_in_its_own_item_with_a_ttl(self):
        body, clean, contact = clean_request()
        rec = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")[0]
        item = self.table.get(f"REQ#{rec['ref']}", "R")
        self.assertNotIn(contact["value"], str(item), "the request item never holds the private contact")
        rid = self.ddb.request(rec["ref"])["id"]
        c = self.table.get(f"CONTACT#{rid}", "C")
        self.assertGreater(c["ttl"], int(self.clock().timestamp()))

    def test_expired_contact_is_never_returned_even_before_the_table_deletes_it(self):
        body, clean, contact = clean_request()
        rec = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")[0]
        rid = self.ddb.request(rec["ref"])["id"]
        self.assertIsNotNone(self.ddb.contact(rid))
        self.clock.advance(days=dm.RETENTION["contact_max_days"] + 1)
        self.assertIsNotNone(self.table.get(f"CONTACT#{rid}", "C"), "the mock table has not swept it")
        self.assertIsNone(self.ddb.contact(rid))

    def test_closing_a_request_shortens_the_contact_retention(self):
        body, clean, contact = clean_request()
        rec = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")[0]
        rid = self.ddb.request(rec["ref"])["id"]
        before = self.table.get(f"CONTACT#{rid}", "C")["purge_after"]
        self.ddb.update_request(rec["ref"], status="rejected")
        self.assertLess(self.table.get(f"CONTACT#{rid}", "C")["purge_after"], before)

    def test_report_purge_matches_sqlite(self):
        for s in (self.sql, self.ddb):
            body, clean, contact = clean_report(follow_up=True, consent=True, contact_method="phone", contact="9123456789", notes="FIX-sensitive-note")
            ref, created = s.create_report(clean, contact, body["submission_id"])
            self.assertTrue(created)
        self.clock.advance(days=dm.RETENTION["report_max_days"] + 1)
        ra, rb = self.sql.purge(), self.ddb.purge()
        self.assertEqual(ra["reports"], rb["reports"])
        a, b = self.sql.reports()[0], self.ddb.reports()[0]
        self.assertEqual((a["purged"], a["body"]), (b["purged"], b["body"]))
        self.assertNotIn("FIX-sensitive-note", str(b))
        self.assertIsNone(self.ddb.contact(b["id"]))
        self.assertEqual(self.ddb.purge()["reports"], 0, "a second purge changes nothing")

    def test_reviewed_report_is_purged_after_the_closed_period(self):
        body, clean, contact = clean_report()
        ref, _ = self.ddb.create_report(clean, contact, body["submission_id"])
        self.ddb.set_report(ref, "reviewed")
        self.clock.advance(days=dm.RETENTION["report_closed_days"] + 1)
        self.assertEqual(self.ddb.purge()["reports"], 1)

    def test_sweep_expires_old_unverified_requests(self):
        body, clean, contact = clean_request()
        rec = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")[0]
        self.assertEqual(self.ddb.sweep(), [])
        self.clock.advance(days=3)
        self.assertEqual(self.ddb.sweep(), [rec["ref"]])
        self.assertEqual(self.ddb.request(rec["ref"])["status"], "expired")
        self.assertEqual(self.ddb.sweep(), [])


class ReportsAndLimits(Pair):
    def test_report_idempotent_on_submission_id(self):
        body, clean, contact = clean_report()
        a = self.ddb.create_report(clean, contact, body["submission_id"])
        b = self.ddb.create_report(clean, contact, body["submission_id"])
        self.assertEqual((a[1], b[1], a[0]), (True, False, b[0]))
        self.assertEqual(len(self.ddb.reports()), 1)
        self.assertEqual(self.ddb.report(a[0])["status"], "new")

    def test_rate_limit_blocks_then_resets_in_the_next_window(self):
        d = DynamoDemandStore(MemoryTable(), clock=self.clock, limits={"request": (2, 3600)}, secret="s")
        d.hit("ip1", "request")
        d.hit("ip1", "request")
        with self.assertRaises(AuthError) as ctx:
            d.hit("ip1", "request")
        self.assertEqual(ctx.exception.status, 429)
        self.assertFalse(d.check_free("ip1", "request"))
        d.hit("ip2", "request")           # another key is separate
        self.clock.advance(hours=1, minutes=1)
        self.assertTrue(d.check_free("ip1", "request"))
        d.hit("ip1", "request")

    def test_rate_limit_stores_a_hash_not_the_address(self):
        d = DynamoDemandStore(self.table, clock=self.clock, secret="s")
        d.hit("req:203.0.113.9", "request")
        self.assertFalse(any("203.0.113.9" in str(i) for i in self.table.scan_all()))

    def test_parallel_hits_cannot_pass_the_limit(self):
        d = DynamoDemandStore(self.table, clock=self.clock, limits={"request": (3, 3600)}, secret="s")
        out = race(10, lambda i: d.hit("shared", "request"), self.table)
        self.assertEqual(sum(1 for s, _ in out if s == "ok"), 3)
        self.assertTrue(all(isinstance(v, AuthError) for s, v in out if s == "err"))


class Concurrency(Pair):
    def test_one_submission_sent_many_times_at_once_creates_one_request(self):
        body, clean, contact = clean_request()
        out = race(8, lambda i: self.ddb.create_request(clean, contact, body["submission_id"], "public_form", f"10.0.0.{i}"), self.table)
        self.assertTrue(all(s == "ok" for s, _ in out), [v for s, v in out if s == "err"])
        self.assertEqual(sum(1 for _, v in out if v[2]), 1, "exactly one creator")
        self.assertEqual(len({v[0]["ref"] for _, v in out}), 1)
        self.assertEqual(len(self.ddb.requests()), 1)
        self.assertEqual(len([e for e in self.table.scan_all() if str(e["pk"]).startswith("EVT#")]), 1)

    def test_one_submission_id_with_different_bodies_at_once_still_creates_one(self):
        """The submission-id lock alone (the fingerprints differ), so removing its condition makes this fail."""
        variants = [clean_request(requested=40 + i)[1:] for i in range(6)]
        out = race(6, lambda i: self.ddb.create_request(variants[i][0], variants[i][1], "one-submission-id-0001", "public_form", "10.0.0.1"), self.table)
        self.assertTrue(all(s == "ok" for s, _ in out), [v for s, v in out if s == "err"])
        self.assertEqual(sum(1 for _, v in out if v[2]), 1)
        self.assertEqual(len(self.ddb.requests()), 1)

    def test_identical_requests_from_different_people_at_once_collapse_to_one(self):
        _, clean, contact = clean_request()
        out = race(6, lambda i: self.ddb.create_request(clean, contact, f"racer-submission-{i:04d}", "public_form", f"10.0.0.{i}"), self.table)
        self.assertTrue(all(s == "ok" for s, _ in out), [v for s, v in out if s == "err"])
        self.assertEqual(sum(1 for _, v in out if v[2]), 1)
        self.assertEqual(len(self.ddb.requests()), 1)

    def test_a_throttled_write_leaves_nothing_behind(self):
        body, clean, contact = clean_request()
        self.table.inject("transact", Throttled, times=10)
        with self.assertRaises(Throttled):
            self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        self.assertEqual(self.ddb.requests(), [])
        self.assertIsNone(self.ddb.by_sub(body["submission_id"]))

    def test_a_lost_reply_after_commit_is_not_applied_twice(self):
        body, clean, contact = clean_request()
        self.table.inject("transact", Transient, times=1, after_commit=True)
        out = self.ddb.create_request(clean, contact, body["submission_id"], "public_form", "10.0.0.1")
        self.assertEqual(len(self.ddb.requests()), 1)
        self.assertEqual(out[0]["status"], "pending")


class Invitations(Pair):
    def test_invite_lifecycle_matches(self):
        for s in (self.sql, self.ddb):
            iid, token = s.create_invite("128", "OFFICER-T1", 24, "FIX note")
            inv = s.invite_by_token(token)
            self.assertEqual((inv["code"], inv["status"], inv["created_by"]), ("128", "active", "OFFICER-T1"))
            self.assertIsNone(s.invite_by_token("x" * 40))
            self.assertEqual(len(s.invites()), 1)
            self.assertTrue(s.revoke_invite(iid))
            self.assertFalse(s.revoke_invite(iid), "a revoked link cannot be revoked again")
            self.assertEqual(s.invite_by_token(token)["status"], "revoked")

    def test_token_is_stored_only_as_a_hash(self):
        _, token = self.ddb.create_invite("128", "OFFICER-T1", 24, "")
        self.assertFalse(any(token in str(i) for i in self.table.scan_all()))

    def test_listed_invite_shows_expired(self):
        self.ddb.create_invite("128", "OFFICER-T1", 1, "")
        self.clock.advance(hours=2)
        self.assertEqual(self.ddb.invites()[0]["status"], "expired")

    def test_used_invite_is_marked_by_the_creating_transaction(self):
        iid, token = self.ddb.create_invite("128", "OFFICER-T1", 24, "")
        body, clean, contact = clean_request()
        rec = self.ddb.create_request(clean, contact, body["submission_id"], "shelter_link", "10.0.0.1", iid)[0]
        inv = self.ddb.invite_by_token(token)
        self.assertEqual((inv["status"], inv["used_ref"]), ("used", rec["ref"]))
        self.assertFalse(self.ddb.revoke_invite(iid))


class Hints(Pair):
    def test_coordinates_pairs_locations_and_meta_match(self):
        for s in (self.sql, self.ddb):
            s.set_coord("128", 28.61, 77.2, "officer", "FIX", "OFFICER-T1")
            s.mark_pair("a", "b", "separate", "FIX", "OFFICER-T1")
            s.loc_set("volunteer:v1", 28.6, 77.1, "reported", "self", "gps", "", "v1", {"until": "2026-12-18T10:00"})
            s.loc_set("shelter:128", 28.7, 77.2, "verified", "officer")
            s.meta_set("k", {"a": 1})
        self.assertEqual(self.sql.coords(), self.ddb.coords())
        self.assertEqual(self.sql.pairs(), self.ddb.pairs())
        self.assertEqual(self.sql.locations(), self.ddb.locations())
        self.assertEqual(self.sql.locations("volunteer:"), self.ddb.locations("volunteer:"))
        self.assertEqual(self.sql.meta_get("k"), self.ddb.meta_get("k"))
        self.assertEqual((self.sql.del_coord("128"), self.ddb.del_coord("128"), self.sql.del_coord("128"), self.ddb.del_coord("128")), (1, 1, 0, 0))

    def test_ended_shift_location_is_purged(self):
        self.ddb.loc_set("volunteer:v1", 28.6, 77.1, "reported", "self", "gps", "", "v1", {"until": dm.iso(START - timedelta(hours=1))})
        self.ddb.loc_set("volunteer:v2", 28.6, 77.1, "reported", "self", "gps", "", "v2", {"until": dm.iso(START + timedelta(hours=9))})
        self.assertEqual(self.ddb.purge_shift_locations(), 1)
        self.assertEqual(sorted(self.ddb.locations("volunteer:")), ["volunteer:v2"])

    def test_wipe_is_refused(self):
        with self.assertRaises(RuntimeError):
            self.ddb.wipe()

    def test_the_secret_key_cannot_be_read_or_replaced_through_meta(self):
        with self.assertRaises(ValueError):
            self.ddb.meta_set("secret", "x")

    def test_track_token_is_stable_and_secret_dependent(self):
        other = DynamoDemandStore(MemoryTable(), clock=self.clock, secret="another")
        self.assertEqual(self.ddb.track_token("sub-1"), self.ddb.track_token("sub-1"))
        self.assertNotEqual(self.ddb.track_token("sub-1"), other.track_token("sub-1"))
        generated = DynamoDemandStore(MemoryTable(), clock=self.clock)
        self.assertEqual(generated.track_token("a"), DynamoDemandStore(generated.table, clock=self.clock).track_token("a"), "a second instance reads the stored key")


class ClockIndependence(Pair):
    """Regression: three tests failed once, in a suite run that took 23 minutes, because this module froze "now" at import while the shared fixture
    (`tests.test_phase55b.stamp`) built report times from the wall clock when each test ran. The application allows a report time at most five minutes
    ahead of its clock, so a late test was refused. Nothing here may depend on how much time passed between import and execution; these tests make the
    wall clock the shared fixture reads jump by minutes, hours and days to prove it."""

    @staticmethod
    def wall_clock_ahead_by(offset):
        class Skewed(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + offset
        return mock.patch("tests.test_phase55b.datetime", Skewed)

    def test_the_skew_is_real_the_shared_fixture_follows_the_wall_clock(self):
        """Control: without the module's own times the fixture would drift, so the next test proves something."""
        with self.wall_clock_ahead_by(timedelta(0)):
            now = report_body()["observed_at"]
        with self.wall_clock_ahead_by(timedelta(minutes=30)):
            later = report_body()["observed_at"]
        self.assertNotEqual(now, later)

    def test_fixture_times_come_from_the_controlled_clock_not_the_wall_clock(self):
        expected_report, expected_needed = at(0), at(1)
        for offset in (timedelta(minutes=30), timedelta(hours=6), timedelta(days=3), -timedelta(days=3)):
            with self.subTest(wall_clock_ahead_by=str(offset)), self.wall_clock_ahead_by(offset):
                body, clean, _ = clean_report()
                self.assertEqual((body["observed_at"], clean["observed_at"]), (expected_report, dm.iso(START)))
                body, clean, _ = clean_request()
                self.assertEqual((body["needed_by"], clean["needed_by"]), (expected_needed, dm.iso(START + timedelta(days=1))))

    def test_a_report_is_stored_in_both_stores_whatever_the_wall_clock_says(self):
        with self.wall_clock_ahead_by(timedelta(hours=2)):
            body, clean, contact = clean_report()
        for s in (self.sql, self.ddb):
            ref, created = s.create_report(clean, contact, body["submission_id"])
            self.assertTrue(created)
        self.assertEqual(len(self.sql.reports()), len(self.ddb.reports()))
        self.assertEqual(len(self.ddb.reports()), 1)

    def test_the_five_minute_future_rule_is_unchanged(self):
        """Production validation is not weakened: exactly five minutes ahead is accepted, six is refused."""
        ok = report_body(observed_at=at(0, minutes=5))
        self.assertEqual(dm.validate_report(ok, START)[0]["observed_at"], dm.iso(START + timedelta(minutes=5)))
        with self.assertRaises(dm.Invalid) as ctx:
            dm.validate_report(report_body(observed_at=at(0, minutes=6)), START)
        self.assertIn("observed_at", ctx.exception.fields)

    def test_a_report_older_than_seven_days_is_still_refused(self):
        with self.assertRaises(dm.Invalid) as ctx:
            dm.validate_report(report_body(observed_at=at(-8)), START)
        self.assertIn("observed_at", ctx.exception.fields)


if __name__ == "__main__":
    unittest.main()
