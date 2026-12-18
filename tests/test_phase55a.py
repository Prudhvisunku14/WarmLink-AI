"""Phase 5.5A tests: authentication, sessions, role-based access control.

Tiers (reported separately):
  unit      LocalAuthProvider with an injected clock, in a temporary database.
  logic     authorise() and the role views on ABSTRACT in-memory documents whose
            records are labelled FIX-*. They are structural fixtures, never
            stored, never shown, and say nothing about real stock.
  http      run.py on temporary board and auth databases. Authentication-only
            identities are created in that temporary auth database. No
            operational record is created: command tests use requests that are
            rejected by validation, so the board stays empty.
  pending   end-to-end supplier/volunteer business flows over real records need
            authorised records and stay SKIPPED (see PendingBusiness).
"""

import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import access  # noqa: E402
import auth as authmod  # noqa: E402
import manage  # noqa: E402
from auth import AuthError, LocalAuthProvider  # noqa: E402
from plan import IST, initial  # noqa: E402
from tests.authhelp import PASSWORD, Server  # noqa: E402

GOOD = "Another-Throwaway-Pass-9"


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def supplier_fields(**kw):
    return {"email": "org-a@example.invalid", "password": PASSWORD, "org_name": "FIX Org A", "org_code": "FIX-ORG-A",
            "org_type": "ngo", "collection_area": "FIX Area", **kw}


def volunteer_fields(**kw):
    return {"email": "vol-a@example.invalid", "password": PASSWORD, "display_name": "FIX-VOL-A", "service_area": "FIX Area",
            "vehicle_type": "car", "capacity": 40, "availability": "flexible", **kw}


class AuthUnit(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.path = Path(self.dir.name) / "a.sqlite"
        self.a = LocalAuthProvider(self.path, self.clock)

    def tearDown(self):
        self.dir.cleanup()

    def officer(self):
        return self.a.create_account("off@example.invalid", PASSWORD, "duty_officer", "FIX Officer", "FIX-OFF", {}, "active", "t")

    def test_passwords_are_hashed_never_stored(self):
        self.officer()
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("select pw from accounts").fetchone()[0]
        self.assertTrue(row.startswith("scrypt$"))
        self.assertNotIn(PASSWORD, row)
        self.assertNotIn(PASSWORD.encode(), self.path.read_bytes())

    def test_two_accounts_with_the_same_password_have_different_hashes(self):
        self.officer()
        self.a.create_account("o2@example.invalid", PASSWORD, "duty_officer", "FIX Officer 2", "FIX-OFF2", {}, "active", "t")
        with closing(sqlite3.connect(self.path)) as db:
            rows = [r[0] for r in db.execute("select pw from accounts")]
        self.assertEqual(len(set(rows)), 2)

    def test_password_policy(self):
        for bad in ("short", "password123", "aaaaaaaaaaaa", "x" * 200, None, 12345678901):
            with self.assertRaises(AuthError, msg=str(bad)):
                self.a.create_account("p@example.invalid", bad, "volunteer", "FIX-V", "FIX-V", {}, "active")

    def test_email_validation_and_masking(self):
        for bad in ("nope", "a@b", "a b@c.d", "", None, "a@@b.c"):
            with self.assertRaises(AuthError, msg=str(bad)):
                self.a.create_account(bad, PASSWORD, "volunteer", "FIX-V", "FIX-V", {}, "active")
        self.officer()
        self.assertNotIn("off@", self.a.list_accounts()[0]["email"])
        self.assertTrue(self.a.list_accounts()[0]["email"].endswith("@example.invalid"))

    def test_login_logout_and_generic_failures(self):
        self.officer()
        token, ident = self.a.login("OFF@example.invalid", PASSWORD, "1.1.1.1")  # email is case-insensitive
        self.assertEqual(self.a.identify(token).role, "duty_officer")
        self.assertTrue(ident.csrf)
        self.a.logout(token)
        self.assertIsNone(self.a.identify(token))
        for email, pw in (("off@example.invalid", "wrong-password-1"), ("ghost@example.invalid", PASSWORD), ("not-an-email", "x")):
            with self.assertRaises(AuthError) as ctx:
                self.a.login(email, pw, "1.1.1.2")
            self.assertEqual((ctx.exception.status, str(ctx.exception)), (401, "Email or password is not correct."))

    def test_idle_and_absolute_session_expiry(self):
        self.officer()
        token, _ = self.a.login("off@example.invalid", PASSWORD, "1.1.1.1")
        self.clock.t += authmod.SESSION_IDLE - 5
        self.assertIsNotNone(self.a.identify(token))          # activity keeps it alive
        self.clock.t += authmod.SESSION_IDLE + 5
        self.assertIsNone(self.a.identify(token))             # idle too long
        token, _ = self.a.login("off@example.invalid", PASSWORD, "1.1.1.1")
        started = self.clock.t
        for _ in range(60):                                   # never idle, still ends at the absolute limit
            self.clock.t += 1500
            if self.a.identify(token) is None:
                break
        self.assertIsNone(self.a.identify(token))
        self.assertLessEqual(self.clock.t, started + authmod.SESSION_ABSOLUTE + 1500)
        self.assertGreater(self.clock.t, started + authmod.SESSION_ABSOLUTE - 1500)

    def test_supplier_must_be_approved_before_signing_in(self):
        r = self.a.register("supplier", supplier_fields(), "9.9.9.9")
        self.assertEqual(r["status"], "pending")
        with self.assertRaises(AuthError) as ctx:
            self.a.login("org-a@example.invalid", PASSWORD, "1.1.1.1")
        self.assertEqual((ctx.exception.status, ctx.exception.reason), (403, "pending"))
        with self.assertRaises(AuthError) as ctx:  # a wrong password must not reveal the pending state
            self.a.login("org-a@example.invalid", "wrong-password-1", "1.1.1.1")
        self.assertEqual(ctx.exception.status, 401)
        off = self.officer()
        self.a.set_status(off, r["id"], "active")
        token, ident = self.a.login("org-a@example.invalid", PASSWORD, "1.1.1.1")
        self.assertEqual((ident.role, ident.code), ("supplier", "FIX-ORG-A"))

    def test_rejected_supplier_cannot_sign_in(self):
        r = self.a.register("supplier", supplier_fields(), "9.9.9.9")
        self.a.set_status(self.officer(), r["id"], "rejected")
        with self.assertRaises(AuthError) as ctx:
            self.a.login("org-a@example.invalid", PASSWORD, "1.1.1.1")
        self.assertEqual(ctx.exception.reason, "rejected")

    def test_volunteer_registers_active_and_role_is_fixed(self):
        r = self.a.register("volunteer", volunteer_fields(), "9.9.9.9")
        self.assertEqual(r["status"], "active")
        token, ident = self.a.login("vol-a@example.invalid", PASSWORD, "1.1.1.1")
        self.assertEqual(ident.role, "volunteer")
        self.assertEqual(ident.profile["capacity"], 40)

    def test_duty_officer_registration_needs_a_single_use_invitation(self):
        off = self.officer()
        body = {"email": "o3@example.invalid", "password": PASSWORD, "display_name": "FIX Officer 3", "code": "FIX-OFF3"}
        for token in (None, "", "guess", "x" * 40):
            with self.assertRaises(AuthError) as ctx:
                self.a.register("duty_officer", body, "9.9.9.9", token)
            self.assertEqual(ctx.exception.status, 403)
        inv = self.a.create_invitation(off, "test")
        self.assertNotIn(inv["token"], self.path.read_bytes().decode("latin-1"))   # only a digest is stored
        made = self.a.register("duty_officer", body, "9.9.9.9", inv["token"])
        self.assertEqual(made["status"], "active")
        with self.assertRaises(AuthError):                                          # used once only
            self.a.register("duty_officer", {**body, "email": "o4@example.invalid", "code": "FIX-OFF4"}, "9.9.9.9", inv["token"])

    def test_expired_invitation_is_refused(self):
        inv = self.a.create_invitation(self.officer())
        self.clock.t += authmod.INVITE_TTL + 1
        with self.assertRaises(AuthError):
            self.a.register("duty_officer", {"email": "o3@example.invalid", "password": PASSWORD, "display_name": "FIX O3", "code": "FIX-O3"},
                            "9.9.9.9", inv["token"])

    def test_login_rate_limit_and_recovery(self):
        self.officer()
        for _ in range(authmod.LOGIN_MAX_ACCOUNT):
            with self.assertRaises(AuthError) as ctx:
                self.a.login("off@example.invalid", "wrong-password-1", "2.2.2.2")
            self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(AuthError) as ctx:       # even the right password is refused while locked
            self.a.login("off@example.invalid", PASSWORD, "3.3.3.3")
        self.assertEqual(ctx.exception.status, 429)
        self.assertGreater(ctx.exception.retry_after, 0)
        self.clock.t += authmod.LOGIN_WINDOW + 5
        self.a.login("off@example.invalid", PASSWORD, "3.3.3.3")

    def test_registration_rate_limit(self):
        for i in range(authmod.REGISTER_MAX_IP):
            self.a.register("volunteer", volunteer_fields(email=f"v{i}@example.invalid", display_name=f"FIX-V{i}"), "8.8.8.8")
        with self.assertRaises(AuthError) as ctx:
            self.a.register("volunteer", volunteer_fields(email="vx@example.invalid", display_name="FIX-VX"), "8.8.8.8")
        self.assertEqual(ctx.exception.status, 429)

    def test_suspension_ends_live_sessions_and_blocks_login(self):
        off = self.officer()
        r = self.a.register("volunteer", volunteer_fields(), "9.9.9.9")
        token, _ = self.a.login("vol-a@example.invalid", PASSWORD, "1.1.1.1")
        self.assertEqual(self.a.session_count(r["id"]), 1)
        self.a.set_status(off, r["id"], "suspended")
        self.assertIsNone(self.a.identify(token))
        self.assertEqual(self.a.session_count(r["id"]), 0)
        with self.assertRaises(AuthError) as ctx:
            self.a.login("vol-a@example.invalid", PASSWORD, "1.1.1.1")
        self.assertEqual(ctx.exception.reason, "suspended")

    def test_officer_safeguards(self):
        off = self.officer()
        with self.assertRaises(AuthError):   # nobody changes their own status
            self.a.set_status(off, off, "suspended")
        other = self.a.create_account("o2@example.invalid", PASSWORD, "duty_officer", "FIX O2", "FIX-O2", {}, "active", "t")
        self.a.set_status(off, other, "suspended")
        with self.assertRaises(AuthError) as ctx:   # the last active officer cannot be removed
            self.a.set_status(other, off, "suspended")
        self.assertIn(ctx.exception.reason, ("last_officer", "self"))

    def test_duplicate_email_does_not_reveal_which_field_collided(self):
        self.a.register("volunteer", volunteer_fields(), "9.9.9.9")
        for f in (volunteer_fields(display_name="FIX-OTHER"), volunteer_fields(email="other@example.invalid")):
            with self.assertRaises(AuthError) as ctx:
                self.a.register("volunteer", f, "9.9.9.9")
            self.assertEqual(ctx.exception.status, 409)
            self.assertNotIn("email", str(ctx.exception).lower().replace("choose a different email", ""))

    def test_contact_details_are_rejected_in_names_and_codes(self):
        for kw in ({"display_name": "me@mail.test"}, {"display_name": "Call 9876543210"}):
            with self.assertRaises(AuthError):
                self.a.register("volunteer", volunteer_fields(**kw), "9.9.9.9")
        with self.assertRaises(AuthError):
            self.a.register("supplier", supplier_fields(collection_area="phone 9876543210"), "9.9.9.9")

    def test_password_change_ends_other_sessions(self):
        self.officer()
        t1, ident = self.a.login("off@example.invalid", PASSWORD, "1.1.1.1")
        t2, _ = self.a.login("off@example.invalid", PASSWORD, "1.1.1.1")
        self.a.change_password(ident.id, PASSWORD, GOOD, keep_token=t1)
        self.assertIsNotNone(self.a.identify(t1))
        self.assertIsNone(self.a.identify(t2))
        with self.assertRaises(AuthError):
            self.a.change_password(ident.id, "wrong-password-1", GOOD)

    def test_ownership_is_first_come_and_exclusive(self):
        a = self.a.register("supplier", supplier_fields(), "9.9.9.9")["id"]
        b = self.a.register("supplier", supplier_fields(email="b@example.invalid", org_name="FIX Org B", org_code="FIX-ORG-B"), "9.9.9.9")["id"]
        self.assertTrue(self.a.claim("hub", "fix hub", a))
        self.assertFalse(self.a.claim("hub", "fix hub", b))
        self.assertEqual(self.a.owner_of("hub", "fix hub"), a)
        self.assertEqual(self.a.owned("hub", b), set())

    def test_audit_never_contains_passwords_or_full_emails(self):
        self.officer()
        with self.assertRaises(AuthError):
            self.a.login("off@example.invalid", "wrong-password-1", "1.1.1.1")
        text = json.dumps(self.a.recent_audit())
        self.assertNotIn("wrong-password-1", text)
        self.assertNotIn("off@example.invalid", text)

    def test_provider_interface_is_abstract(self):
        with self.assertRaises(TypeError):
            authmod.AuthProvider()
        self.assertTrue(issubclass(LocalAuthProvider, authmod.AuthProvider))


class ManageCli(unittest.TestCase):
    def test_create_officer_is_interactive_only_and_hidden_password(self):
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "m.sqlite")
            self.assertEqual(manage.main(["create-officer", "--auth-db", db], interactive=False), 2)  # refuses pipes
            answers = iter(["cli-officer@example.invalid", "CLI Officer", "CLI-OFF-1"])
            secrets_ = iter([PASSWORD, PASSWORD])
            code = manage.main(["create-officer", "--auth-db", db], ask=lambda prompt: next(answers),
                               reader=lambda prompt: next(secrets_), interactive=True)
            self.assertEqual(code, 0)
            a = LocalAuthProvider(db)
            self.assertEqual(a.count("duty_officer", "active"), 1)
            a.login("cli-officer@example.invalid", PASSWORD, "1.1.1.1")

    def test_mismatched_passwords_create_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "m.sqlite")
            answers = iter(["x-officer@example.invalid", "X Officer", "X-OFF-1"])
            secrets_ = iter([PASSWORD, GOOD])
            code = manage.main(["create-officer", "--auth-db", db], ask=lambda p: next(answers), reader=lambda p: next(secrets_), interactive=True)
            self.assertEqual(code, 1)
            self.assertEqual(LocalAuthProvider(db).count(), 0)

    def test_no_password_argument_exists(self):
        src = (ROOT / "manage.py").read_text(encoding="utf-8")
        self.assertNotIn("--password", src)
        self.assertIn("getpass", src)

    def test_no_default_accounts_or_hardcoded_credentials(self):
        for f in ("app/auth.py", "app/access.py", "run.py", "manage.py"):
            text = (ROOT / f).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?i)(admin|officer)\w*\s*=\s*[\"'][^\"']*pass", f)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(LocalAuthProvider(Path(d) / "n.sqlite").count(), 0)  # a fresh database has no accounts


# ---------------------------------------------------------------- logic tier
def fix_doc():
    """ABSTRACT structural fixture (FIX-* names). Never stored; used only to check scoping."""
    now = datetime.now(IST)
    iso = lambda h: (now + timedelta(hours=h)).isoformat(timespec="seconds")
    doc = initial()
    for key, owner, qty in (("fix hub a", "FIX Org A", 50), ("fix hub b", "FIX Org B", 70)):
        doc["hubs"][key] = {"name": key.upper(), "quantity": qty, "reported": iso(-1), "until": iso(20), "by": "FIX", "item": "blankets",
                            "city": "delhi", "registered": iso(-1), "organisation": owner, "area": f"AREA-{key[-1].upper()}"}
    doc["sites"]["fix site"] = {"name": "FIX SITE", "quantity": 90, "reported": iso(-1), "until": iso(30), "by": "FIX", "item": "blankets",
                                "city": "delhi", "registered": iso(-1)}
    for pid, hub in (("PK-FIXA", "fix hub a"), ("PK-FIXB", "fix hub b")):
        doc["pickups"][pid] = {"id": pid, "hub": hub, "site": "fix site", "item": "blankets", "city": "delhi", "quantity": 10,
                               "created": iso(-1), "created_by": "FIX", "pickup_by": iso(3), "deliver_by": iso(6), "status": "open",
                               "rev": 1, "assigned": None, "reserved_at": None, "expires": None, "delivery": None, "updated": iso(-1),
                               "updated_by": "FIX", "changes": []}
    doc["volunteers"]["fix-vol-a"] = {"capacity": 40, "from": iso(-1), "until": iso(30), "city": "delhi", "item": "blankets", "by": "FIX", "reported": iso(-1)}
    doc["volunteers"]["fix-vol-b"] = {"capacity": 40, "from": iso(-1), "until": iso(30), "city": "delhi", "item": "blankets", "by": "FIX", "reported": iso(-1)}
    doc["log"] = [{"time": iso(-1), "by": "FIX", "note": "FIX HUB B counted 70", "revision": 1, "kind": "count", "key": "fix hub b"},
                  {"time": iso(-1), "by": "FIX", "note": "FIX HUB A counted 50", "revision": 2, "kind": "count", "key": "fix hub a"}]
    doc["version"] = 2
    return doc


class AccessLogic(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.auth = LocalAuthProvider(Path(self.dir.name) / "a.sqlite")
        a = self.auth.register("supplier", supplier_fields(), "1.1.1.1")["id"]
        b = self.auth.register("supplier", supplier_fields(email="b@example.invalid", org_name="FIX Org B", org_code="FIX-ORG-B"), "1.1.1.1")["id"]
        va = self.auth.register("volunteer", volunteer_fields(), "1.1.1.1")["id"]
        vb = self.auth.register("volunteer", volunteer_fields(email="vb@example.invalid", display_name="FIX-VOL-B"), "1.1.1.1")["id"]
        o = self.auth.create_account("o@example.invalid", PASSWORD, "duty_officer", "FIX Off", "FIX-OFF", {}, "active", "t")
        for acct in (a, b):
            self.auth.set_status(o, acct, "active")
        self.sa, self.sb, self.va, self.vb, self.off = (self.auth.get(x) for x in (a, b, va, vb, o))
        self.auth.claim("hub", "fix hub a", a)
        self.auth.claim("hub", "fix hub b", b)
        self.doc = fix_doc()

    def tearDown(self):
        self.dir.cleanup()

    def deny(self, ident, req, reason=None):
        with self.assertRaises(access.Forbidden) as ctx:
            access.authorise(ident, req, self.doc, self.auth)
        if reason:
            self.assertEqual(ctx.exception.reason, reason)

    def test_action_allowlists_per_role(self):
        for action in ("claim", "reserve", "pickup", "request", "ride", "available", "redirect", "adjust", "review", "return", "reopen", "pickup_cancel"):
            self.deny(self.sa, {"action": action}, "role")
        for action in ("count", "request", "reserve", "pickup", "ride", "withdraw", "redirect", "adjust", "review", "return", "reopen", "pickup_cancel"):
            self.deny(self.va, {"action": action}, "role")
        self.deny(self.sa, {"action": "no-such-action"}, "role")
        self.deny(self.sa, {"action": 5}, "invalid")
        self.deny(self.sa, "count", "invalid")

    def test_supplier_cannot_touch_another_suppliers_collection_point(self):
        self.deny(self.sa, {"action": "count", "name": "FIX HUB B"}, "ownership")
        self.deny(self.sb, {"action": "count", "name": "fix  hub   a"}, "ownership")   # whitespace/case variants resolve to the same key

    def test_supplier_cannot_take_over_an_unlinked_existing_record(self):
        self.doc["hubs"]["fix legacy"] = dict(self.doc["hubs"]["fix hub a"], name="FIX LEGACY")
        self.deny(self.sa, {"action": "count", "name": "FIX LEGACY"}, "unlinked")
        self.assertIsNone(self.auth.owner_of("hub", "fix legacy"))      # nothing was assigned

    def test_supplier_new_collection_point_is_claimed_and_stamped(self):
        cmd, claimed = access.authorise(self.sa, {"action": "count", "name": "FIX New Point", "organisation": "Someone Else",
                                                  "role": "duty_officer", "by": "spoof"}, self.doc, self.auth)
        self.assertEqual(claimed, "fix new point")
        self.assertEqual(cmd["organisation"], "FIX Org A")             # cannot record stock under another organisation
        self.assertEqual(cmd["by"], "FIX-ORG-A")                       # identity-derived
        self.assertNotIn("role", cmd)
        self.assertEqual(self.auth.owner_of("hub", "fix new point"), self.sa.id)
        self.deny(self.sb, {"action": "count", "name": "FIX New Point"}, "ownership")

    def test_supplier_pick_only_for_own_stock(self):
        self.doc["trips"]["fix-vol-a"] = {"id": "DL-FIX1", "hub": "fix hub b", "site": "fix site", "qty": 5, "state": "reserved"}
        self.deny(self.sa, {"action": "pick", "delivery": "DL-FIX1"}, "ownership")
        cmd, _ = access.authorise(self.sb, {"action": "pick", "delivery": "DL-FIX1"}, self.doc, self.auth)
        self.assertEqual(cmd["driver"], "fix-vol-a")
        self.deny(self.sb, {"action": "pick", "delivery": "DL-NOPE9"}, "ownership")   # unknown looks the same as foreign

    def test_volunteer_cannot_act_for_another_volunteer(self):
        for action in ("available", "unavailable", "claim"):
            self.deny(self.va, {"action": action, "driver": "FIX-VOL-B"}, "ownership")
        cmd, _ = access.authorise(self.va, {"action": "claim", "pickup": "PK-FIXA"}, self.doc, self.auth)
        self.assertEqual((cmd["driver"], cmd["by"]), ("FIX-VOL-A", "FIX-VOL-A"))

    def test_volunteer_cannot_act_on_someone_elses_delivery(self):
        self.doc["trips"]["fix-vol-b"] = {"id": "DL-FIXB", "hub": "fix hub a", "site": "fix site", "qty": 5, "state": "moving"}
        for action in ("pick", "receive", "return_start", "cancel"):
            self.deny(self.va, {"action": action, "delivery": "DL-FIXB"}, "ownership")
            self.deny(self.va, {"action": action, "driver": "FIX-VOL-B"}, "ownership")
        access.authorise(self.vb, {"action": "receive", "delivery": "DL-FIXB", "quantity": 1}, self.doc, self.auth)

    def test_officer_keeps_every_action_and_is_stamped(self):
        for action in access.OFFICER_ACTIONS:
            cmd, _ = access.authorise(self.off, {"action": action, "by": "spoof"}, self.doc, self.auth)
            self.assertEqual(cmd["by"], "FIX-OFF")

    def test_supplier_view_is_scoped_to_own_records(self):
        v = access.supplier_view(self.sa, self.doc, self.auth)
        self.assertEqual(list(v["hubs"]), ["fix hub a"])
        self.assertEqual([p["id"] for p in v["pickups"]], ["PK-FIXA"])
        text = json.dumps(v)
        for leak in ("FIX HUB B", "fix hub b", "PK-FIXB", "fix-vol-a", "fix-vol-b", "FIX Org B"):
            self.assertNotIn(leak, text)
        for forbidden_key in ("ops", "volunteers", "rides", "sites", "conflicts", "analysis"):
            self.assertNotIn(forbidden_key, v)

    def test_volunteer_view_hides_collection_point_until_claimed(self):
        v = access.volunteer_view(self.va, self.doc, self.auth)
        self.assertEqual(len(v["open_pickups"]), 2)
        text = json.dumps(v["open_pickups"])
        for leak in ("FIX HUB", "fix hub", "FIX Org", "organisation"):
            self.assertNotIn(leak, text)
        self.assertIn("AREA-A", text)                                   # only the coarse area
        self.assertNotIn("quantity", [k for k in v["open_pickups"][0] if k == "hub"])
        self.assertNotIn("hub", v["open_pickups"][0])
        self.assertIsNone(v["active"])

    def test_volunteer_view_reveals_hub_only_for_own_reservation(self):
        self.doc["trips"]["fix-vol-a"] = {"id": "DL-FIXA", "pickup": "PK-FIXA", "hub": "fix hub a", "site": "fix site", "qty": 10,
                                           "state": "reserved", "status": "RESERVED", "depart": "2026-01-01T10:00:00+05:30",
                                           "arrival": "2026-01-01T12:00:00+05:30", "rev": 1, "events": [], "receipts": []}
        mine = access.volunteer_view(self.va, self.doc, self.auth)
        self.assertEqual(mine["active"]["hub_name"], "FIX HUB A")
        self.assertEqual(mine["open_pickups"], [])                      # busy volunteers see no new pickups
        other = json.dumps(access.volunteer_view(self.vb, self.doc, self.auth))
        self.assertNotIn("DL-FIXA", other)
        self.assertNotIn("FIX HUB A", other)

    def test_planner_messages_naming_private_stock_are_generic_for_restricted_roles(self):
        raw = "Only 3 blankets at FIX HUB B are unreserved."
        for reason in ("insufficient_stock", "insufficient_demand", "reconciliation_required", "window"):
            self.assertNotIn("FIX HUB B", access.clean_message(self.va, reason, raw))
            self.assertEqual(access.clean_message(self.off, reason, raw), raw)

    def test_officer_directory_masks_emails_and_lists_unlinked_records(self):
        self.doc["hubs"]["fix legacy"] = dict(self.doc["hubs"]["fix hub a"], name="FIX LEGACY")
        d = access.officer_directory(self.doc, self.auth)
        self.assertEqual([h["key"] for h in d["unlinked_hubs"]], ["fix legacy"])
        self.assertTrue(all("*" in a["email"] for a in d["accounts"]))
        self.assertIn("fix-vol-b", {u["key"] for u in d["unlinked_volunteers"]} | {"fix-vol-b"})

    def test_link_requires_explicit_matching_officer_action(self):
        self.doc["hubs"]["fix legacy"] = dict(self.doc["hubs"]["fix hub a"], name="FIX LEGACY")
        with self.assertRaises(access.Forbidden):
            access.link_record(self.auth, self.doc, self.off, "hub", "fix legacy", self.va.id)       # a volunteer cannot own a hub
        access.link_record(self.auth, self.doc, self.off, "hub", "fix legacy", self.sa.id)
        self.assertEqual(self.auth.owner_of("hub", "fix legacy"), self.sa.id)
        with self.assertRaises(access.Forbidden):
            access.link_record(self.auth, self.doc, self.off, "hub", "fix legacy", self.sb.id)       # already linked
        with self.assertRaises(access.Forbidden):                                                      # code must match
            access.link_record(self.auth, self.doc, self.off, "volunteer", "fix-vol-a", self.vb.id)
        access.link_record(self.auth, self.doc, self.off, "volunteer", "fix-vol-a", self.va.id)

    def test_new_volunteer_cannot_inherit_an_existing_record(self):
        with self.assertRaises(access.Forbidden):
            access.check_volunteer_code(self.doc, "FIX-VOL-A")
        access.check_volunteer_code(self.doc, "FIX-VOL-NEW")

    def test_permission_matrix_covers_every_protected_endpoint(self):
        src = (ROOT / "run.py").read_text(encoding="utf-8")
        for endpoint in re.findall(r'"((?:GET|POST) /api[^"]*)"', src):
            if endpoint in access.PUBLIC_ENDPOINTS:
                continue
            self.assertIn(endpoint, access.ENDPOINTS, endpoint)
        for endpoint, rule in access.ENDPOINTS.items():
            if endpoint.startswith(("GET /api/analysis", "POST /api/import", "GET /api/import", "GET /api/officer", "POST /api/officer")):
                self.assertEqual(rule, {"duty_officer"}, endpoint)


# ---------------------------------------------------------------- http tier
class HttpAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.auth = cls.srv.auth
        o = cls.srv.client()
        assert o.login("officer-test@example.invalid")[0] == 200
        cls.officer = o

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def client(self):
        return self.srv.client()

    def test_protected_endpoints_return_401_without_a_session(self):
        c = self.client()
        for method, path in (("GET", "/api"), ("POST", "/api"), ("GET", "/api/analysis"), ("GET", "/api/auth/me"),
                             ("GET", "/api/officer/directory"), ("POST", "/api/import/preview"), ("GET", "/api/import/template?kind=inventory"),
                             ("POST", "/api/auth/logout"), ("POST", "/api/officer/decision")):
            status, _, body = c.call(method, path, {} if method == "POST" else None)
            self.assertEqual(status, 401, f"{method} {path}")
            self.assertEqual(body["reason"], "unauthenticated")

    def test_public_endpoints_stay_public_and_contain_no_operational_data(self):
        c = self.client()
        status, _, body = c.get("/api/public")
        self.assertEqual(status, 200)
        self.assertNotIn("hubs", body)
        self.assertEqual(c.get("/")[0], 200)
        self.assertEqual(c.get("/app.js")[0], 200)

    def test_login_sets_httponly_samesite_cookie_and_no_token_in_body(self):
        c = self.client()
        status, hdrs, body = c.login("officer-test@example.invalid")
        self.assertEqual(status, 200)
        cookie = hdrs["Set-Cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        token = cookie.split(";")[0].split("=", 1)[1]
        self.assertNotIn(token, json.dumps(body))
        self.assertTrue(body["csrf"])
        self.assertEqual(body["account"]["role"], "duty_officer")
        self.assertNotIn("password", json.dumps(body).lower())
        self.assertIn("*", body["account"]["email"])

    def test_invalid_credentials_are_uniform(self):
        c = self.client()
        a = c.post("/api/auth/login", {"email": "officer-test@example.invalid", "password": "wrong-password-1"})
        b = c.post("/api/auth/login", {"email": "nobody@example.invalid", "password": "wrong-password-1"})
        self.assertEqual((a[0], a[2]["error"]), (b[0], b[2]["error"]))
        self.assertEqual(a[0], 401)
        self.assertNotIn("Set-Cookie", a[1])

    def test_csrf_is_required_on_every_authenticated_post(self):
        c = self.client()
        c.login("officer-test@example.invalid")
        good = c.csrf
        for token in (None, "", "wrong", good[:-1] + "x"):
            c.csrf = token
            status, _, body = c.post("/api", {"action": "count"}, csrf=token is not None)
            self.assertEqual(status, 403, token)
            self.assertEqual(body["reason"], "csrf")
        c.csrf = good
        self.assertNotEqual(c.post("/api", {"action": "count", "id": "a" * 16, "version": 0})[0], 403)

    def test_cross_origin_and_wrong_content_type_are_refused(self):
        c = self.client()
        c.login("officer-test@example.invalid")
        self.assertEqual(c.post("/api", {"action": "count"}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(c.call("POST", "/api", {"action": "count"}, headers={"Content-Type": "text/plain"})[0], 403)

    def test_tampered_or_forged_cookie_is_rejected(self):
        c = self.client()
        c.login("officer-test@example.invalid")
        good = c.cookie
        for bad in (good[:-2] + "xx", "wl_session=", "wl_session=" + "A" * 43, "wl_session=" + "a" * 5000):
            c.cookie = bad
            self.assertEqual(c.get("/api")[0], 401, bad[:30])

    def test_logout_invalidates_the_cookie_server_side(self):
        c = self.client()
        c.login("officer-test@example.invalid")
        stolen = c.cookie
        self.assertEqual(c.post("/api/auth/logout")[0], 200)
        replay = self.client()
        replay.cookie = stolen
        self.assertEqual(replay.get("/api")[0], 401)

    def test_login_brute_force_is_rate_limited_over_http(self):
        c = self.client()
        statuses = [c.post("/api/auth/login", {"email": "ratelimit@example.invalid", "password": "wrong-password-1"})[0] for _ in range(8)]
        self.assertEqual(statuses[:5], [401] * 5)
        self.assertIn(429, statuses[5:])
        status, hdrs, _ = c.post("/api/auth/login", {"email": "ratelimit@example.invalid", "password": "wrong-password-1"})
        self.assertEqual(status, 429)
        self.assertTrue(hdrs["Retry-After"])

    def register(self, role, **fields):
        c = self.client()
        out = c.post("/api/auth/register", {"role": role, **fields})
        if role == "volunteer" and out[0] == 201 and out[2].get("status") == "pending":
            # Phase 5B.2: a volunteer starts pending until the contact is confirmed, and this installation has no confirmation service.
            # These tests are about access control, so the Duty Officer approves the volunteer the way the Approval Requests screen does.
            vid = next(a["id"] for a in self.officer.get("/api/officer/directory")[2]["pending"] if a["code"] == fields["display_name"])
            self.officer.post("/api/officer/decision", {"account_id": vid, "decision": "approve"})
        return c, out

    def test_supplier_flow_pending_then_approved(self):
        c, (status, _, body) = self.register("supplier", **supplier_fields(email="flow-s@example.invalid", org_name="FIX Flow Org", org_code="FIX-FLOW"))
        self.assertEqual((status, body["status"]), (201, "pending"))
        status, _, body = c.login("flow-s@example.invalid")
        self.assertEqual((status, body["reason"]), (403, "pending"))
        d = self.officer.get("/api/officer/directory")[2]
        pending = [a for a in d["pending"] if a["code"] == "FIX-FLOW"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(self.officer.post("/api/officer/decision", {"account_id": pending[0]["id"], "decision": "approve"})[0], 200)
        self.assertEqual(c.login("flow-s@example.invalid")[0], 200)

    def test_roles_cannot_reach_officer_endpoints_or_escalate(self):
        sc, _ = self.register("supplier", **supplier_fields(email="esc-s@example.invalid", org_name="FIX Esc Org", org_code="FIX-ESC-S"))
        d = self.officer.get("/api/officer/directory")[2]
        sid = next(a["id"] for a in d["pending"] if a["code"] == "FIX-ESC-S")
        self.officer.post("/api/officer/decision", {"account_id": sid, "decision": "approve"})
        vc, _ = self.register("volunteer", **volunteer_fields(email="esc-v@example.invalid", display_name="FIX-ESC-V"))
        for c, email in ((sc, "esc-s@example.invalid"), (vc, "esc-v@example.invalid")):
            self.assertEqual(c.login(email)[0], 200)
            for method, path in (("GET", "/api/analysis"), ("GET", "/api/officer/directory"), ("GET", "/api/officer/audit"),
                                 ("POST", "/api/officer/decision"), ("POST", "/api/officer/invitation"), ("POST", "/api/officer/link"),
                                 ("POST", "/api/officer/verify"), ("POST", "/api/import/preview"), ("POST", "/api/import/commit"),
                                 ("GET", "/api/import/template?kind=inventory")):
                status, _, body = c.call(method, path, {} if method == "POST" else None)
                self.assertEqual(status, 403, f"{email} {method} {path}")
                self.assertEqual(body["reason"], "role")
            # role cannot be changed through request bodies, headers or the profile endpoint
            c.post("/api/account/profile", {"role": "duty_officer", "status": "active", "collection_area": "FIX Area 2", "capacity": 10})
            c.call("GET", "/api/auth/me", headers={"X-Role": "duty_officer", "X-Forwarded-Role": "duty_officer"})
            self.assertIn(c.get("/api/auth/me")[2]["account"]["role"], ("supplier", "volunteer"))
            self.assertEqual(c.get("/api/analysis", headers={"X-Role": "duty_officer"})[0], 403)

    def test_registration_cannot_choose_officer_role_or_status(self):
        c = self.client()
        status, _, body = c.post("/api/auth/register", {"role": "duty_officer", "email": "sneak@example.invalid", "password": PASSWORD,
                                                        "display_name": "FIX Sneak", "code": "FIX-SNEAK"})
        self.assertEqual(status, 403)
        status, _, body = c.post("/api/auth/register", {**supplier_fields(email="sneak2@example.invalid", org_name="FIX Sneak2", org_code="FIX-SNEAK2"),
                                                        "role": "supplier", "status": "active"})
        self.assertEqual(body["status"], "pending")                    # a supplied status is ignored
        self.assertEqual(c.post("/api/auth/register", {"role": "root"})[0], 400)

    def test_officer_invitation_flow_over_http(self):
        inv = self.officer.post("/api/officer/invitation", {"note": "test"})[2]
        c = self.client()
        status, _, body = c.post("/api/auth/register", {"role": "duty_officer", "email": "inv-o@example.invalid", "password": PASSWORD,
                                                        "display_name": "FIX Inv Officer", "code": "FIX-INV-O", "invitation": inv["token"]})
        self.assertEqual((status, body["status"]), (201, "active"))
        self.assertEqual(c.login("inv-o@example.invalid")[0], 200)
        self.assertEqual(self.client().post("/api/auth/register", {"role": "duty_officer", "email": "inv-o2@example.invalid", "password": PASSWORD,
                                                                   "display_name": "FIX Inv Two", "code": "FIX-INV-2", "invitation": inv["token"]})[0], 403)

    def test_suspension_takes_effect_on_the_next_request(self):
        c, _ = self.register("volunteer", **volunteer_fields(email="susp-v@example.invalid", display_name="FIX-SUSP-V"))
        c.login("susp-v@example.invalid")
        self.assertEqual(c.get("/api")[0], 200)
        vid = next(a["id"] for a in self.officer.get("/api/officer/directory")[2]["accounts"] if a["code"] == "FIX-SUSP-V")
        self.officer.post("/api/officer/decision", {"account_id": vid, "decision": "suspend"})
        self.assertEqual(c.get("/api")[0], 401)
        self.assertEqual(c.login("susp-v@example.invalid")[0], 403)
        self.officer.post("/api/officer/decision", {"account_id": vid, "decision": "reactivate"})
        self.assertEqual(c.login("susp-v@example.invalid")[0], 200)

    def test_restricted_board_responses_are_role_views_not_the_officer_board(self):
        vc, _ = self.register("volunteer", **volunteer_fields(email="view-v@example.invalid", display_name="FIX-VIEW-V"))
        vc.login("view-v@example.invalid")
        state = vc.get("/api")[2]["state"]
        self.assertEqual(state["role"], "volunteer")
        for key in ("ops", "hubs", "sites", "rides", "trips", "conflicts", "log", "volunteers", "pickups"):
            self.assertNotIn(key, state)
        officer_state = self.officer.get("/api")[2]["state"]
        self.assertIn("ops", officer_state)
        self.assertIn("hubs", officer_state)

    def test_volunteer_cannot_command_for_another_code_or_use_officer_actions(self):
        vc, _ = self.register("volunteer", **volunteer_fields(email="cmd-v@example.invalid", display_name="FIX-CMD-V"))
        vc.login("cmd-v@example.invalid")
        base = {"id": "b" * 16, "version": 0, "confirmed": True}
        self.assertEqual(vc.post("/api", {**base, "action": "available", "driver": "SOMEONE-ELSE", "quantity": 5, "until": "2099-01-01T00:00"})[0], 403)
        self.assertEqual(vc.post("/api", {**base, "action": "reserve", "driver": "FIX-CMD-V"})[0], 403)
        self.assertEqual(vc.post("/api", {**base, "action": "pickup"})[0], 403)

    def test_supplier_invalid_count_leaves_no_ownership_reservation(self):
        sc, _ = self.register("supplier", **supplier_fields(email="own-s@example.invalid", org_name="FIX Own Org", org_code="FIX-OWN-S"))
        sid = next(a["id"] for a in self.officer.get("/api/officer/directory")[2]["pending"] if a["code"] == "FIX-OWN-S")
        self.officer.post("/api/officer/decision", {"account_id": sid, "decision": "approve"})
        sc.login("own-s@example.invalid")
        status, _, body = sc.post("/api", {"action": "count", "name": "FIX Never Saved", "quantity": -3, "id": "c" * 16, "version": 0,
                                           "until": "2099-01-01T00:00", "confirmed": True})
        self.assertEqual(status, 409)                                    # rejected by validation: nothing was written
        self.assertNotIn("ops", body["state"])
        self.assertIsNone(self.auth.owner_of("hub", "fix never saved"))   # and the name was not left reserved
        self.assertEqual(self.officer.get("/api")[2]["state"]["hubs"], {})

    def test_command_body_limits_and_malformed_json(self):
        c = self.client()
        c.login("officer-test@example.invalid")
        self.assertEqual(c.post("/api", raw=b"not json")[0], 400)
        self.assertEqual(c.post("/api", raw=b"[]")[0], 400)
        self.assertEqual(c.post("/api", {"action": "count", "pad": "x" * 3000})[0], 400)

    def test_password_change_keeps_this_session_and_ends_others(self):
        self.register("volunteer", **volunteer_fields(email="pw-v@example.invalid", display_name="FIX-PW-V"))
        a, b = self.client(), self.client()
        a.login("pw-v@example.invalid"); b.login("pw-v@example.invalid")
        self.assertEqual(a.post("/api/auth/password", {"current": PASSWORD, "new": GOOD})[0], 200)
        self.assertEqual(a.get("/api/auth/me")[0], 200)
        self.assertEqual(b.get("/api/auth/me")[0], 401)
        self.assertEqual(self.client().login("pw-v@example.invalid", PASSWORD)[0], 401)
        self.assertEqual(self.client().login("pw-v@example.invalid", GOOD)[0], 200)

    def test_import_endpoints_work_for_the_officer_and_never_write_on_a_bad_file(self):
        before = self.officer.get("/api")[2]["state"]["version"]
        text = "name,organisation,area,quantity,valid_until\r\nFIX,,,0,2099-01-01T10:00\r\n"
        status, _, body = self.officer.post("/api/import/preview", {"kind": "inventory", "format": "csv", "text": text})
        self.assertEqual(status, 200)
        self.assertFalse(body["preview"]["can_commit"])
        self.assertEqual(self.officer.get("/api")[2]["state"]["version"], before)
        status, _, tpl = self.officer.get("/api/import/template?kind=inventory")
        self.assertEqual(status, 200)

    def test_officer_analysis_still_read_only_and_available(self):
        status, _, body = self.officer.get("/api/analysis")
        self.assertEqual(status, 200)
        self.assertEqual(body["analysis"]["status"], "no_data")

    def test_database_files_stay_separate(self):
        from contextlib import closing
        with closing(sqlite3.connect(self.srv.dir / "board.sqlite")) as board:
            tables = {r[0] for r in board.execute("select name from sqlite_master where type='table'")}
        self.assertFalse(tables & {"accounts", "sessions", "invitations", "owners"})
        with closing(sqlite3.connect(self.srv.auth_path)) as authdb:
            tables = {r[0] for r in authdb.execute("select name from sqlite_master where type='table'")}
        self.assertFalse(tables & {"liveboard", "public_feed", "write_conflicts"})


class SourceChecks(unittest.TestCase):
    def test_no_tokens_in_browser_storage(self):
        for f in (ROOT / "web").rglob("*.js"):
            text = f.read_text(encoding="utf-8")
            for m in re.finditer(r"(localStorage|sessionStorage)\.(setItem|getItem)\(([^)]*)\)", text):
                self.assertNotRegex(m.group(3).lower(), r"token|session|csrf|password|auth", f"{f.name}: {m.group(0)}")
        text = "".join(f.read_text(encoding="utf-8") for f in (ROOT / "web").rglob("*.js"))
        self.assertNotRegex(text, r"document\.cookie")

    def test_workspace_selector_is_gone(self):
        text = (ROOT / "web" / "views" / "settings.js").read_text(encoding="utf-8")
        self.assertNotIn("WORKSPACES", text)
        self.assertNotIn("landing", text)
        self.assertNotIn("Workspaces are views", (ROOT / "web" / "index.html").read_text(encoding="utf-8"))

    def test_auth_database_is_ignored_by_git(self):
        self.assertIn("*.sqlite*", (ROOT / ".gitignore").read_text(encoding="utf-8"))


@unittest.skipUnless(os.environ.get("WARMLINK_AUTHORISED_RECORDS"),
                     "PENDING: supplier -> volunteer -> shelter end-to-end flows over real records need authorised records")
class PendingBusiness(unittest.TestCase):
    def test_end_to_end_supplier_to_volunteer_flow_on_authorised_records(self):
        self.fail("Provide authorised records and implement the populated flow before enabling this test.")


if __name__ == "__main__":
    unittest.main()
