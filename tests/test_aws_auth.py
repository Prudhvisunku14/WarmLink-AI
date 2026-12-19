"""Phase 5C: accounts in DynamoDB and sign-in with Cognito. MOCK TESTS.

Stand-ins used here: MemoryTable (DynamoDB) and tests/awshelp.FakeCognito (a user pool that signs tokens with a throwaway 2048-bit key).
They prove the application's decisions: who is let in, in what state, with which role. They do not prove Cognito's own behaviour.
"""

import base64
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tests", "."):
    sys.path.insert(0, str(ROOT / sub))
import automation as am  # noqa: E402
import contact  # noqa: E402
import demand as dm  # noqa: E402
import demo  # noqa: E402
import plan  # noqa: E402
from auth import AuthError, LocalAuthProvider  # noqa: E402
from aws import accounts_repo as AR  # noqa: E402
from aws import approvals_repo as R  # noqa: E402
from aws import board_store as B  # noqa: E402
from aws import cognito as C  # noqa: E402
from aws import tables as T  # noqa: E402
from awshelp import FakeCognito, RsaKey  # noqa: E402
from test_aws_approvals import race  # noqa: E402

PW = "Test-only-Passphrase-1"
POOL, CLIENT, REGION = "ap-south-1_TestPool1", "testclientid123", "ap-south-1"


def tamper(token, **changes):
    head, body, sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    claims.update(changes)
    return head + "." + base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode() + "." + sig


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class World(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.key = RsaKey.shared("a")
        self.table = T.MemoryTable()
        self.accounts = AR.DynamoAccountStore(self.table, clock=self.clock)
        self.cognito = FakeCognito(self.key, POOL, CLIENT, REGION, clock=self.clock)
        self.keys = C.JwksCache(lambda: self.key.jwks(), clock=self.clock)
        self.auth = C.CognitoAuthProvider(self.accounts, self.cognito, POOL, CLIENT, REGION, self.keys, "c" * 32, clock=self.clock)

    def officer(self, n=1):
        return self.auth.create_account(f"officer{n}@example.invalid", PW, "duty_officer", f"Officer {n}", f"OFF-{n}", {}, "active", "bootstrap")

    def supplier(self, n=1, status="pending"):
        return self.auth.create_account(f"s{n}@example.invalid", PW, "supplier", f"Seva Trust {n}", f"SEVA-{n}", {"org_type": "ngo", "collection_area": "Karol Bagh"}, status, None)


class TokenVerification(World):
    def claims(self, **kw):
        now = int(self.clock())
        base = {"sub": "sub-1", "iss": C.issuer_of(REGION, POOL), "token_use": "access", "client_id": CLIENT, "exp": now + 600, "iat": now, "jti": "j1"}
        return {**base, **kw}

    def check(self, token, **kw):
        return C.verify_token(token, self.keys, C.issuer_of(REGION, POOL), CLIENT, now=self.clock(), **kw)

    def refused(self, token, reason, **kw):
        with self.assertRaises(C.TokenError) as ctx:
            self.check(token, **kw)
        self.assertEqual(ctx.exception.reason, reason)

    def test_a_valid_token_is_accepted(self):
        self.assertEqual(self.check(self.key.token(self.claims()))["sub"], "sub-1")

    def test_every_way_of_forging_or_misusing_a_token_is_refused(self):
        good = self.key.token(self.claims())
        self.refused(tamper(good, sub="someone-else"), "signature")
        self.refused(RsaKey.shared("b").token(self.claims(), header={"kid": self.key.kid}), "signature")                 # signed with another key
        self.refused(self.key.token(self.claims(), header={"alg": "none"}), "algorithm")
        self.refused(self.key.token(self.claims(), header={"alg": "HS256"}), "algorithm")
        self.refused(good.rsplit(".", 1)[0] + ".", "signature")                                                          # signature removed
        self.refused(self.key.token(self.claims(), header={"kid": "unknown"}), "unknown_key")
        self.refused(self.key.token(self.claims(iss="https://cognito-idp.ap-south-1.amazonaws.com/other_Pool")), "issuer")
        self.refused(self.key.token(self.claims(client_id="another-client")), "client")
        self.refused(self.key.token(self.claims(token_use="id")), "token_use")
        self.refused(self.key.token(self.claims(exp=int(self.clock()) - 100)), "expired")
        self.refused(self.key.token(self.claims(exp="soon")), "expired")
        self.refused(self.key.token(self.claims(iat=int(self.clock()) + 3600)), "issued_in_future")
        self.refused(self.key.token(self.claims(sub="")), "subject")

    def test_malformed_tokens_are_refused(self):
        for junk in ("", "a.b", "a.b.c.d", "x" * 5000, None, 42, "not-a-jwt-at-all-but-long-enough", "aaaaaaaaaa.bbbbbbbbbb.cccccccccc"):
            self.refused(junk, "malformed")

    def test_the_id_token_is_not_accepted_as_an_access_token_and_vice_versa(self):
        idt = self.key.token(self.claims(token_use="id", aud=CLIENT, client_id=None))
        self.refused(idt, "token_use")
        self.assertEqual(self.check(idt, token_use="id")["sub"], "sub-1")

    def test_weak_keys_are_refused(self):
        weak = RsaKey(1024)
        keys = C.JwksCache(lambda: weak.jwks())
        token = weak.token(self.claims())
        with self.assertRaises(C.TokenError):
            C.verify_token(token, keys, C.issuer_of(REGION, POOL), CLIENT, now=self.clock())
        self.assertEqual(C.verify_token(token, keys, C.issuer_of(REGION, POOL), CLIENT, now=self.clock(), min_bits=1024)["sub"], "sub-1")

    def test_signature_padding_must_be_exact(self):
        signing = b"a.b"
        sig = self.key.sign(signing)
        self.assertTrue(C.verify_rs256(signing, sig, self.key.n, self.key.e))
        self.assertFalse(C.verify_rs256(b"a.c", sig, self.key.n, self.key.e))
        self.assertFalse(C.verify_rs256(signing, bytes([sig[0] ^ 1]) + sig[1:], self.key.n, self.key.e))
        self.assertFalse(C.verify_rs256(signing, sig[:-1], self.key.n, self.key.e))
        self.assertFalse(C.verify_rs256(signing, b"\x00" * len(sig), self.key.n, self.key.e))

    def test_key_cache_reloads_once_for_a_rotated_key_and_not_on_a_stream_of_bad_tokens(self):
        loads = []
        other = RsaKey.shared("b")

        def loader():
            loads.append(1)
            return self.key.jwks() if len(loads) == 1 else other.jwks()

        cache = C.JwksCache(loader, ttl=3600, min_reload=300, clock=self.clock)
        self.assertIsNotNone(cache.get(self.key.kid))
        for _ in range(50):
            self.assertIsNone(cache.get("junk"))
        self.assertEqual(len(loads), 1, "a flood of unknown key ids must not become a flood of downloads")
        self.clock.now += 301
        self.assertIsNotNone(cache.get(other.kid), "after the minimum interval a rotated key is picked up")
        self.assertEqual(len(loads), 2)

    def test_the_key_download_only_ever_uses_the_pools_own_https_address(self):
        calls = []

        class Opener:
            def open(self, url, timeout=0):
                import io
                calls.append(url)
                return io.BytesIO(json.dumps(RsaKey.shared("a").jwks()).encode())

        out = C.fetch_jwks(REGION, POOL, Opener())
        self.assertTrue(out["keys"])
        self.assertEqual(calls, [f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}/.well-known/jwks.json"])


class AccountStore(World):
    def test_create_and_read(self):
        aid = self.supplier()
        ident = self.accounts.get(aid)
        self.assertEqual((ident.role, ident.status, ident.code), ("supplier", "pending", "SEVA-1"))
        self.assertNotIn("s1@example", json.dumps(ident.public()), "an email is only ever shown masked")
        self.assertTrue(self.accounts.code_taken("supplier", "seva-1"))
        self.assertEqual(self.accounts.id_by_email("S1@example.invalid"), aid)

    def test_duplicates_are_refused_with_one_message_that_does_not_reveal_which(self):
        self.supplier()
        for email, code in (("s1@example.invalid", "OTHER-1"), ("fresh@example.invalid", "SEVA-1")):
            with self.assertRaises(AuthError) as e:
                self.accounts.create_account(email, PW, "supplier", "Another Org", code, {}, "pending")
            self.assertEqual((e.exception.status, str(e.exception)), (409, "Those details cannot be used. Choose a different email or code."))

    def test_the_same_email_registered_twice_at_once_makes_one_account(self):
        out = race(6, lambda i: self.accounts.create_account("same@example.invalid", PW, "volunteer", f"Volunteer Number {i}", f"VOL-{i}", {}, "pending"), self.table)
        self.assertEqual(sum(1 for o in out if o[0] == "ok"), 1)
        self.assertEqual(self.accounts.count(), 1)

    def test_there_is_always_one_active_duty_officer_even_when_two_suspend_each_other_at_once(self):
        a, b = self.officer(1), self.officer(2)

        def go(i):
            me, other = ((a, b), (b, a))[i]
            try:
                self.accounts.set_status(me, other, "suspended")
                return "suspended"
            except AuthError as exc:
                return exc.reason

        out = race(2, go, self.table)
        self.assertEqual(sorted(o[1] for o in out), ["last_officer", "suspended"], out)
        self.assertEqual(self.accounts.count("duty_officer", "active"), 1)

    def test_an_officer_cannot_change_their_own_status(self):
        a = self.officer(1)
        self.officer(2)
        with self.assertRaises(AuthError) as e:
            self.accounts.set_status(a, a, "suspended")
        self.assertEqual(e.exception.reason, "self")

    def test_ownership_is_claimed_by_one_account_only(self):
        a, b = self.supplier(1), self.supplier(2)
        out = race(2, lambda i: self.accounts.claim("hub", "hub-1", (a, b)[i]), self.table)
        self.assertEqual(sorted(o[1] for o in out), [False, True])
        owner = self.accounts.owner_of("hub", "hub-1")
        self.assertEqual(self.accounts.owned("hub", owner), {"hub-1"})
        self.assertEqual(self.accounts.all_owned("hub"), {"hub-1": owner})
        self.accounts.release("hub", "hub-1", b if owner == a else a)
        self.assertEqual(self.accounts.owner_of("hub", "hub-1"), owner, "only the owner can release")
        self.accounts.release("hub", "hub-1", owner)
        self.assertIsNone(self.accounts.owner_of("hub", "hub-1"))

    def test_an_invitation_is_used_once(self):
        officer = self.officer(1)
        token = self.accounts.create_invitation(officer)["token"]
        self.assertTrue(self.accounts.invitation_ok(token))
        out = race(5, lambda i: self.accounts.take_invitation(token, f"A{i}"), self.table)
        self.assertEqual(sum(1 for o in out if o[0] == "ok"), 1)
        self.assertFalse(self.accounts.invitation_ok(token))
        self.assertEqual([i["state"] for i in self.accounts.list_invitations()], ["used"])
        fresh = self.accounts.create_invitation(officer)["token"]
        self.clock.now += 80 * 3600
        self.assertFalse(self.accounts.invitation_ok(fresh), "an invitation expires")
        with self.assertRaises(AuthError):
            self.accounts.take_invitation(fresh, "A9")

    def test_rate_limit_counts_in_a_window_and_resets_in_the_next(self):
        for _ in range(3):
            self.accounts.rate_limit("k", 3)
        with self.assertRaises(AuthError) as e:
            self.accounts.rate_limit("k", 3)
        self.assertEqual((e.exception.status, e.exception.reason), (429, "rate_limited"))
        self.assertGreater(e.exception.retry_after, 0)
        self.clock.now += 15 * 60
        self.accounts.rate_limit("k", 3)

    def test_similar_accounts_and_verifications(self):
        a = self.supplier(1)
        b = self.auth.create_account("s.1+x@example.invalid", PW, "supplier", "Seva-Trust 9", "SEVA-9", {"org_type": "ngo", "collection_area": "Rohini"}, "pending", None)
        self.assertTrue(any(s["id"] == a for s in self.accounts.similar_accounts(b)))
        self.accounts.verify("receipt", "T-1", "OFF-1", "checked")
        self.assertEqual(self.accounts.verifications("receipt")[("receipt", "T-1")]["by"], "OFF-1")
        self.assertIn("verified_receipt", [r["action"] for r in self.accounts.recent_audit()])

    def test_the_audit_chain_covers_account_changes(self):
        self.officer(1)
        self.supplier()
        self.assertEqual(self.accounts.log.verify()[0], True)


class Parity(unittest.TestCase):
    """The same operations through LocalAuthProvider (SQLite) and DynamoAccountStore: the application-visible results match."""

    def test_status_ownership_and_listing_match(self):
        with tempfile.TemporaryDirectory() as d:
            local = LocalAuthProvider(Path(d) / "auth.sqlite")
            dyn = AR.DynamoAccountStore(T.MemoryTable())
            seen = []
            for s in (local, dyn):
                o = s.create_account("o@example.invalid", PW, "duty_officer", "Officer One", "OFF-1", {}, "active", "t")
                o2 = s.create_account("o2@example.invalid", PW, "duty_officer", "Officer Two", "OFF-2", {}, "active", "t")
                sup = s.create_account("s@example.invalid", PW, "supplier", "Seva Trust", "SEVA-1", {"org_type": "ngo", "collection_area": "Rohini"}, "pending")
                s.set_status(o, sup, "active")
                s.set_status(o, o2, "suspended")
                with self.assertRaises(AuthError) as last:
                    s.set_status(o2, o, "suspended")
                with self.assertRaises(AuthError) as dup:
                    s.create_account("S@example.invalid", PW, "supplier", "X Org", "SEVA-2", {}, "pending")
                s.claim("hub", "hub-1", sup)
                s.update_profile(sup, {"collection_area": "Karol Bagh"})
                seen.append(([(a["role"], a["status"], a["code"]) for a in sorted(s.list_accounts(), key=lambda a: a["code"])], s.get(sup).profile, s.owned("hub", sup),
                             s.count("duty_officer", "active"), last.exception.reason, dup.exception.status, s.id_by_email("s@example.invalid") == sup,
                             s.code_taken("supplier", "seva-1")))
            self.assertEqual(seen[0], seen[1])
            self.assertEqual(seen[0][4], "last_officer")


class SignIn(World):
    def sign_in(self, email, password=PW, client="9.9.9.9"):
        return self.auth.login(email, password, client)

    def test_pending_account_is_told_so_after_a_correct_password_and_gets_no_token(self):
        aid = self.supplier()
        with self.assertRaises(AuthError) as e:
            self.sign_in("s1@example.invalid")
        self.assertEqual((e.exception.status, e.exception.reason), (403, "pending"))
        self.assertIn(("global_sign_out", {}), self.cognito.calls, "any token Cognito issued was signed out")
        with self.assertRaises(AuthError) as bad:
            self.sign_in("s1@example.invalid", "wrong-password-1")
        self.assertEqual((bad.exception.status, bad.exception.reason), (401, "credentials"))
        self.assertEqual(self.accounts.get(aid).status, "pending")

    def test_wrong_password_and_unknown_email_are_indistinguishable(self):
        self.supplier()
        with self.assertRaises(AuthError) as ea:
            self.sign_in("s1@example.invalid", "wrong-password-1")
        with self.assertRaises(AuthError) as eb:
            self.sign_in("nobody@example.invalid", "wrong-password-1")
        self.assertEqual((ea.exception.status, str(ea.exception), ea.exception.reason), (eb.exception.status, str(eb.exception), eb.exception.reason))

    def test_approval_activates_the_account_and_the_token_then_works(self):
        officer, sup = self.officer(1), self.supplier()
        self.auth.set_status(officer, sup, "active")
        token, ident = self.sign_in("s1@example.invalid")
        self.assertEqual((ident.role, ident.status, ident.id), ("supplier", "active", sup))
        again = self.auth.identify(token)
        self.assertEqual((again.id, again.csrf), (ident.id, ident.csrf), "the csrf token is stable for one session")
        self.assertIn("suppliers", self.cognito.users["s1@example.invalid"]["groups"])

    def test_suspension_takes_effect_on_the_next_request_not_at_token_expiry(self):
        officer, sup = self.officer(1), self.supplier(status="active")
        token, _ = self.sign_in("s1@example.invalid")
        self.assertIsNotNone(self.auth.identify(token))
        self.auth.set_status(officer, sup, "suspended")
        self.assertIsNone(self.auth.identify(token))
        self.assertFalse(self.cognito.users["s1@example.invalid"]["enabled"])
        self.assertEqual(self.cognito.users["s1@example.invalid"]["groups"], set())
        with self.assertRaises(AuthError) as e:
            self.sign_in("s1@example.invalid")
        self.assertIn(e.exception.reason, ("credentials", "suspended"))
        self.auth.set_status(officer, sup, "active")
        token2, _ = self.sign_in("s1@example.invalid")
        self.assertIsNotNone(self.auth.identify(token2))

    def test_status_is_enforced_here_even_when_cognito_cannot_be_reached(self):
        officer, sup = self.officer(1), self.supplier(status="active")
        token, _ = self.sign_in("s1@example.invalid")
        self.cognito.fail_next["admin_user_global_sign_out"] = RuntimeError("cognito unavailable")
        self.cognito.fail_next["admin_remove_user_from_group"] = RuntimeError("cognito unavailable")
        self.auth.set_status(officer, sup, "suspended")
        self.assertIsNone(self.auth.identify(token), "the suspension holds locally")
        self.assertIn("cognito_sync_failed", [r["action"] for r in self.accounts.recent_audit()])
        self.cognito.fail_next.clear()                      # Cognito is reachable again
        self.assertEqual(self.auth.reconcile(), 0)
        self.assertEqual(self.cognito.users["s1@example.invalid"]["groups"], set())
        self.assertFalse(self.cognito.users["s1@example.invalid"]["enabled"])

    def test_a_user_made_in_cognito_outside_the_application_cannot_get_in(self):
        self.cognito.admin_create_user(POOL, "ghost@example.invalid")
        self.cognito.admin_set_user_password(POOL, "ghost@example.invalid", PW)
        self.cognito.admin_add_user_to_group(POOL, "ghost@example.invalid", "duty-officers")
        token = self.cognito.admin_initiate_auth(POOL, CLIENT, "ADMIN_USER_PASSWORD_AUTH", {"USERNAME": "ghost@example.invalid", "PASSWORD": PW})["AuthenticationResult"]["AccessToken"]
        self.assertIsNone(self.auth.identify(token), "a valid token without an account record opens nothing, even in the officers' group")
        with self.assertRaises(AuthError) as e:
            self.sign_in("ghost@example.invalid")
        self.assertEqual(e.exception.reason, "credentials")

    def test_a_group_that_does_not_match_the_role_is_refused(self):
        self.officer(1)
        self.supplier(status="active")
        self.sign_in("s1@example.invalid")
        self.cognito.admin_add_user_to_group(POOL, "s1@example.invalid", "duty-officers")          # someone tampers with Cognito groups
        token = self.cognito.admin_initiate_auth(POOL, CLIENT, "ADMIN_USER_PASSWORD_AUTH", {"USERNAME": "s1@example.invalid", "PASSWORD": PW})["AuthenticationResult"]["AccessToken"]
        self.assertIsNone(self.auth.identify(token), "the role is the application's record, never a token claim alone")
        self.assertIn("role_group_mismatch", [r["action"] for r in self.accounts.recent_audit()])

    def test_logout_ends_that_token_at_once(self):
        self.supplier(status="active")
        token, _ = self.sign_in("s1@example.invalid")
        self.auth.logout(token)
        self.assertIsNone(self.auth.identify(token))

    def test_an_expired_token_is_refused(self):
        self.supplier(status="active")
        token, _ = self.sign_in("s1@example.invalid")
        self.clock.now += 3601
        self.assertIsNone(self.auth.identify(token))

    def test_repeated_wrong_passwords_are_limited(self):
        self.supplier(status="active")
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.sign_in("s1@example.invalid", "wrong-password-1")
        with self.assertRaises(AuthError) as e:
            self.sign_in("s1@example.invalid")
        self.assertEqual(e.exception.status, 429)

    def test_no_password_or_token_reaches_the_audit_trail_or_the_call_log(self):
        sup = self.supplier(status="active")
        token, _ = self.sign_in("s1@example.invalid")
        self.auth.change_password(sup, PW, "Another-Passphrase-2", token)
        blob = json.dumps(self.table.scan_all(), default=str) + json.dumps(self.cognito.calls, default=str)
        for secret in (PW, "Another-Passphrase-2", token):
            self.assertNotIn(secret, blob)

    def test_change_password_and_recovery(self):
        sup = self.supplier(status="active")
        token, _ = self.sign_in("s1@example.invalid")
        with self.assertRaises(AuthError) as e:
            self.auth.change_password(sup, "not-my-password", "Another-Passphrase-2", token)
        self.assertEqual(e.exception.reason, "password")
        with self.assertRaises(AuthError):
            self.auth.change_password(sup, PW, "short", token)
        self.auth.change_password(sup, PW, "Another-Passphrase-2", token)
        self.sign_in("s1@example.invalid", "Another-Passphrase-2")
        known = self.auth.request_password_reset("s1@example.invalid")
        unknown = self.auth.request_password_reset("nobody@example.invalid")
        self.assertEqual(known, unknown, "recovery never reveals whether an address is registered")
        code = self.cognito.codes["s1@example.invalid"]
        with self.assertRaises(AuthError):
            self.auth.confirm_password_reset("s1@example.invalid", "000000" if code != "000000" else "000001", "Recovered-Passphrase-3")
        self.auth.confirm_password_reset("s1@example.invalid", code, "Recovered-Passphrase-3")
        self.sign_in("s1@example.invalid", "Recovered-Passphrase-3")

    def test_a_failed_cognito_step_leaves_no_half_made_account_blocking_the_address(self):
        self.cognito.fail_next["admin_set_user_password"] = RuntimeError("boom")
        with self.assertRaises(AuthError) as e:
            self.supplier()
        self.assertEqual(e.exception.status, 503)
        self.assertIsNone(self.accounts.id_by_email("s1@example.invalid"))
        self.assertFalse(self.accounts.code_taken("supplier", "SEVA-1"))
        self.supplier()                         # the person can simply try again

    def test_an_existing_cognito_user_is_reported_like_any_duplicate(self):
        self.cognito.admin_create_user(POOL, "s1@example.invalid")
        with self.assertRaises(AuthError) as e:
            self.supplier()
        self.assertEqual((e.exception.status, e.exception.reason), (409, "exists"))
        self.assertIsNone(self.accounts.id_by_email("s1@example.invalid"))

    def test_duty_officer_registration_needs_a_valid_single_use_invitation(self):
        first = self.officer(1)
        body = {"email": "new@example.invalid", "password": PW, "display_name": "New Officer", "code": "OFF-9"}
        for bad in (None, "", "forged"):
            with self.assertRaises(AuthError) as e:
                self.auth.register("duty_officer", body, "1.1.1.1", bad)
            self.assertEqual(e.exception.reason, "invitation")
        invite = self.auth.create_invitation(first)["token"]
        made = self.auth.register("duty_officer", body, "1.1.1.1", invite)
        self.assertEqual(made["status"], "active")
        with self.assertRaises(AuthError):
            self.auth.register("duty_officer", {**body, "email": "second@example.invalid", "code": "OFF-10"}, "1.1.1.1", invite)
        self.assertIn("duty-officers", self.cognito.users["new@example.invalid"]["groups"])
        self.assertIsNone(self.accounts.id_by_email("second@example.invalid"))

    def test_registration_rejects_a_status_that_would_skip_approval(self):
        with self.assertRaises(AuthError):
            self.auth.register("supplier", {"email": "x@example.invalid", "password": PW}, "1.1.1.1", None, initial_status="active")


class Outbox(contact.Provider):
    name, label, available, simulated = "test", "Test outbox", True, False

    def __init__(self):
        self.last = None

    def deliver(self, destination_masked, code):
        self.last = code
        return {"delivered": True}


class ApprovalEngineOverCognitoAndDynamo(unittest.TestCase):
    """The Phase 5B.2 engine, unchanged, with Cognito sign-in, DynamoDB accounts, DynamoDB approval records and the DynamoDB board.
    Cognito registration cannot skip the engine: every account starts pending and becomes active only through `set_status`."""

    def setUp(self):
        self.clock = Clock()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.table = T.MemoryTable()
        self.accounts = AR.DynamoAccountStore(self.table, clock=self.clock)
        key = RsaKey.shared("a")
        self.cognito = FakeCognito(key, POOL, CLIENT, REGION, clock=self.clock)
        self.auth = C.CognitoAuthProvider(self.accounts, self.cognito, POOL, CLIENT, REGION, C.JwksCache(lambda: key.jwks(), clock=self.clock), "c" * 32, clock=self.clock)
        self.board = B.DynamoBoardStore(self.table)
        demo.ensure_public(self.board, True, log=lambda *_: None)
        self.demand = dm.DemandStore(Path(self.dir.name) / "demand.sqlite", clock=plan.current)
        self.ap = R.DynamoApprovalStore(self.table, clock=plan.current)
        self.outbox = Outbox()
        self.A = am.Automation(self.board, self.auth, self.demand, self.ap, None, demo=False, contact=self.outbox, background=False, env={})
        self.officer = self.auth.get(self.auth.create_account("off@example.invalid", PW, "duty_officer", "Officer", "OFF-1", {}, "active", "test"))

    def enrol(self):
        org = self.ap.add_org("Seva Trust", "ngo", "REG/123", "Checked the certificate at the registrar's office", self.officer.code)
        return self.ap.create_enrolment(org["id"], self.officer.code)["token"]

    def register_supplier(self, n, enrol=None):
        body = {"email": f"s{n}@example.invalid", "password": PW, "org_name": "Seva Trust", "org_code": f"SEVA-{n}", "org_type": "ngo", "collection_area": "Karol Bagh"}
        if enrol:
            body["enrolment_code"] = enrol
        made = self.auth.register("supplier", body, f"1.1.1.{n}")
        return made, self.A.after_supplier_registration(made["id"], body)

    def test_a_supplier_with_a_valid_enrolment_is_approved_by_the_engine_and_can_then_sign_in(self):
        made, out = self.register_supplier(1, self.enrol())
        self.assertEqual((made["status"], out["status"]), ("pending", "active"), "created pending; only the engine made it active")
        ev = self.ap.current("supplier_registration", made["id"])
        self.assertEqual((ev["decision"], ev["rule_outcome"]), ("auto_approved", "5 of 5 rules passed"))
        token, ident = self.auth.login("s1@example.invalid", PW, "5.5.5.5")
        self.assertEqual((ident.role, ident.status), ("supplier", "active"))
        self.assertEqual(self.ap.log.verify()[0], True)

    def test_an_unverified_supplier_stays_pending_and_cannot_sign_in(self):
        made, out = self.register_supplier(2)
        self.assertEqual(out["status"], "pending")
        with self.assertRaises(AuthError) as e:
            self.auth.login("s2@example.invalid", PW, "5.5.5.5")
        self.assertEqual(e.exception.reason, "pending")
        self.assertEqual(self.cognito.users["s2@example.invalid"]["groups"], set(), "no role group until approved")

    def test_a_used_enrolment_code_cannot_approve_a_second_supplier(self):
        code = self.enrol()
        _, first = self.register_supplier(1, code)
        _, second = self.register_supplier(2, code)
        self.assertEqual((first["status"], second["status"]), ("active", "pending"))
        self.assertEqual(self.accounts.count("supplier", "active"), 1)

    def test_a_volunteer_starts_pending_and_is_activated_only_by_the_rules_after_contact_verification(self):
        body = {"email": "v1@example.invalid", "password": PW, "display_name": "Asha Kumar 1x", "service_area": "Rohini", "vehicle_type": "two_wheeler", "capacity": 6, "availability": "flexible"}
        made = self.auth.register("volunteer", body, "2.2.2.2", initial_status=self.A.initial_status("volunteer"))
        self.assertEqual(made["status"], "pending")
        self.assertEqual(self.A.after_volunteer_registration(made["id"])["status"], "pending")
        with self.assertRaises(AuthError):
            self.auth.login("v1@example.invalid", PW, "5.5.5.5")
        self.A.verify_contact("v1@example.invalid", self.outbox.last, "2.2.2.2")
        self.assertEqual(self.accounts.get(made["id"]).status, "active")
        token, ident = self.auth.login("v1@example.invalid", PW, "5.5.5.5")
        self.assertEqual(ident.role, "volunteer")

    def test_an_officer_can_suspend_an_auto_approved_account_and_the_token_dies(self):
        made, _ = self.register_supplier(1, self.enrol())
        token, _ = self.auth.login("s1@example.invalid", PW, "5.5.5.5")
        self.auth.set_status(self.officer.id, made["id"], "suspended")
        self.assertIsNone(self.auth.identify(token))


if __name__ == "__main__":
    unittest.main()
