"""Amazon Cognito as the credential store, with the application still deciding who may do what.

Division of labour (docs/aws-security.md):

  Cognito       holds the email and password, enforces its own sign-in throttling, issues signed tokens, sends no email (the user pool has self
                sign-up OFF and messages suppressed: only this server, through its IAM role, can create a user).
  Application   holds the role, the approval status, the profile and the ownership links (DynamoAccountStore). It decides on EVERY request:
                a valid token for an account that is not `active`, or whose Cognito group does not match its role, is refused.

Cognito registration cannot bypass the Phase 5B.2 approval engine because there is no Cognito registration: `CognitoAuthProvider.register`
is the only way a user is created, and it creates the account in the status the engine asked for (`initial_status`) before it creates the
Cognito user. A Cognito user created some other way (the console, a script) has no account record, so `identify` refuses its tokens.
The Cognito user is added to its role group only when the account becomes `active`, and removed from it (and signed out) on suspension.

Tokens: the ACCESS token is verified here (RS256, issuer, client id, token_use, expiry) against the pool's published keys. It travels in the
same HttpOnly session cookie as before, so the browser code never sees or stores a token. A logged-out or suspended session is refused
at once (revoked token ids and the status check), not when the token happens to expire.

NOT cloud-tested: nothing here has talked to a real user pool. The tests use an in-memory fake Cognito that signs tokens with a throwaway key.
"""

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request

import os

from auth import ROLES, AuthError, AuthProvider, _profile, check_password_policy, digest, normalise_email

ROLE_GROUP = {"duty_officer": "duty-officers", "supplier": "suppliers", "volunteer": "volunteers"}
GROUP_ROLE = {v: k for k, v in ROLE_GROUP.items()}
MAX_TOKEN = 4096
_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")   # DER prefix of a SHA-256 DigestInfo (RFC 8017, section 9.2)


class TokenError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _b64i(text):
    return int.from_bytes(_b64d(text), "big")


def issuer_of(region, pool_id):
    return f"https://cognito-idp.{region}.amazonaws.com/{pool_id}"


def jwks_url(region, pool_id):
    return issuer_of(region, pool_id) + "/.well-known/jwks.json"


def parse_jwks(document):
    """{kid: (n, e)} for the RSA signing keys in a JWKS document. Any other key type is ignored."""
    keys = {}
    for k in (document or {}).get("keys", []):
        if k.get("kty") == "RSA" and k.get("kid") and k.get("use", "sig") == "sig" and k.get("alg", "RS256") == "RS256":
            keys[k["kid"]] = (_b64i(k["n"]), _b64i(k["e"]))
    return keys


class JwksCache:
    """Keys by id. A `loader` returns the JWKS document. An unknown key id triggers ONE reload (at most every `min_reload` seconds), so a
    rotated key is picked up without letting a stream of bad tokens turn into a stream of requests to AWS."""

    def __init__(self, loader, ttl=3600, min_reload=300, clock=time.time):
        self.loader, self.ttl, self.min_reload, self.clock = loader, ttl, min_reload, clock
        self.keys, self.loaded = {}, 0.0

    def _load(self):
        self.keys, self.loaded = parse_jwks(self.loader()), self.clock()

    def get(self, kid):
        now = self.clock()
        if not self.keys or now - self.loaded > self.ttl:
            self._load()
        elif kid not in self.keys and now - self.loaded >= self.min_reload:
            self._load()
        return self.keys.get(kid)


def fetch_jwks(region, pool_id, opener=None, timeout=3.0):
    """Download the pool's public keys. Only ever the pool's own https address; never a URL taken from a token."""
    url = jwks_url(region, pool_id)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname.endswith(".amazonaws.com"):
        raise TokenError("jwks_url")
    opener = opener or urllib.request.build_opener()
    with opener.open(url, timeout=timeout) as resp:
        return json.loads(resp.read(200_000))


def verify_rs256(signing_input, signature, n, e, min_bits=2048):
    """RSASSA-PKCS1-v1_5 with SHA-256 (RFC 8017). The encoded message is rebuilt and compared whole, so no padding is ever parsed."""
    if n.bit_length() < min_bits or e < 3 or e % 2 == 0:
        return False
    k = (n.bit_length() + 7) // 8
    s = int.from_bytes(signature, "big")
    if len(signature) != k or s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = _SHA256_INFO + hashlib.sha256(signing_input).digest()
    want = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, want)


def verify_token(token, keys, issuer, client_id, token_use="access", now=None, leeway=30, min_bits=2048):
    """The verified claims of a Cognito token, or TokenError(reason). `keys` has a `get(kid) -> (n, e)` method."""
    now = time.time() if now is None else now
    if not isinstance(token, str) or not 20 <= len(token) <= MAX_TOKEN or token.count(".") != 2:
        raise TokenError("malformed")
    head_b64, body_b64, sig_b64 = token.split(".")
    try:
        header, claims, signature = json.loads(_b64d(head_b64)), json.loads(_b64d(body_b64)), _b64d(sig_b64)
    except (ValueError, UnicodeDecodeError):
        raise TokenError("malformed")
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise TokenError("malformed")
    if header.get("alg") != "RS256":
        raise TokenError("algorithm")                       # never "none", never HS256 with the public key as a secret
    key = keys.get(header.get("kid")) if isinstance(header.get("kid"), str) else None
    if key is None:
        raise TokenError("unknown_key")
    if not verify_rs256(f"{head_b64}.{body_b64}".encode("ascii"), signature, key[0], key[1], min_bits):
        raise TokenError("signature")
    if claims.get("iss") != issuer:
        raise TokenError("issuer")
    if claims.get("token_use") != token_use:
        raise TokenError("token_use")
    if (claims.get("client_id") if token_use == "access" else claims.get("aud")) != client_id:
        raise TokenError("client")
    exp, iat = claims.get("exp"), claims.get("iat")
    if not isinstance(exp, (int, float)) or exp <= now:       # no grace after expiry; the leeway is only for a clock a little ahead on `iat`
        raise TokenError("expired")
    if isinstance(iat, (int, float)) and iat - leeway > now:
        raise TokenError("issued_in_future")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise TokenError("subject")
    return claims


def error_code(exc):
    return ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code", "")


class CognitoAuthProvider(AuthProvider):
    """The AuthProvider contract implemented over Cognito and DynamoAccountStore. `client` is a boto3 "cognito-idp" client (or the test fake)."""

    def __init__(self, accounts, client, pool_id, client_id, region, keys, csrf_key, clock=time.time, min_bits=2048):
        if not isinstance(csrf_key, (bytes, str)) or len(csrf_key) < 16:
            raise ValueError("csrf_key must be a secret of at least 16 characters (from Secrets Manager in AWS).")
        self.accounts, self.client, self.pool_id, self.client_id, self.region = accounts, client, pool_id, client_id, region
        self.keys, self.clock, self.min_bits = keys, clock, min_bits
        self.csrf_key = csrf_key.encode() if isinstance(csrf_key, str) else csrf_key
        self.issuer = issuer_of(region, pool_id)

    # ------------------------------------------------------------------ delegation: everything that is not about credentials
    def __getattr__(self, name):
        if name in ("get", "code_taken", "list_accounts", "update_profile", "id_by_email", "email_of", "similar_accounts", "rate_limit", "create_invitation",
                    "list_invitations", "claim", "release", "owner_of", "owned", "all_owned", "verify", "verifications", "audit", "recent_audit", "count"):
            return getattr(self.accounts, name)
        raise AttributeError(name)

    # ------------------------------------------------------------------ tokens
    def _csrf(self, claims):
        return hmac.new(self.csrf_key, ("csrf|" + str(claims.get("jti") or claims["sub"]) + "|" + str(claims.get("exp"))).encode(), hashlib.sha256).hexdigest()[:32]

    def _claims(self, token):
        return verify_token(token, self.keys, self.issuer, self.client_id, "access", self.clock(), min_bits=self.min_bits)

    def identify(self, token):
        """Identity for a verified access token, else None. Re-reads the account on every request, so a status change takes effect at once."""
        try:
            claims = self._claims(token)
        except TokenError:
            return None
        except Exception:
            return None
        if self.accounts.table.get(f"REVOKED#{claims.get('jti') or claims['sub']}", "R"):
            return None
        item = self.accounts.by_sub(claims["sub"])
        if not item or item["status"] != "active":
            return None
        groups = claims.get("cognito:groups") or []
        if ROLE_GROUP[item["role"]] not in groups or any(g in GROUP_ROLE and g != ROLE_GROUP[item["role"]] for g in groups):
            self.accounts.audit("system", "role_group_mismatch", item["id"], item["role"])
            return None
        return self.accounts._identity(item, self._csrf(claims))

    def _revoke(self, claims):
        self.accounts.table.put({"pk": f"REVOKED#{claims.get('jti') or claims['sub']}", "sk": "R", "ttl": int(claims.get("exp", self.clock())) + 3600})

    # ------------------------------------------------------------------ login / logout
    def login(self, email, password, client):
        """Returns (access token, Identity). Wrong email and wrong password look identical; a correct password for an account that is not active
        is told its status (as with the local provider) and receives NO token: any token Cognito issued is signed out and discarded."""
        ip = digest("ip:" + str(client))
        try:
            email = normalise_email(email)
        except AuthError:
            email = ""
        self.accounts.rate_limit("login-acct:" + email, 5, 15 * 60)
        self.accounts.rate_limit("login-ip:" + ip, 20, 15 * 60)
        if not email or not isinstance(password, str) or not password:
            self.accounts.audit("anonymous", "login_failed", digest(email)[:12])
            raise AuthError("Email or password is not correct.", 401, "credentials")
        try:
            out = self.client.admin_initiate_auth(UserPoolId=self.pool_id, ClientId=self.client_id, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                                                  AuthParameters={"USERNAME": email, "PASSWORD": password})
        except Exception as exc:
            if error_code(exc) in ("NotAuthorizedException", "UserNotFoundException", "UserNotConfirmedException", "PasswordResetRequiredException", "InvalidParameterException"):
                self.accounts.audit("anonymous", "login_failed", digest(email)[:12])
                raise AuthError("Email or password is not correct.", 401, "credentials")
            raise
        result = out.get("AuthenticationResult")
        if not result or not result.get("AccessToken"):
            raise AuthError("This sign-in needs a step that is not supported here.", 401, "challenge")     # NEW_PASSWORD_REQUIRED, MFA: not offered
        token = result["AccessToken"]
        claims = self._claims(token)
        item = self.accounts.by_sub(claims["sub"])
        if not item:
            self._discard(token, claims)
            self.accounts.audit("anonymous", "login_no_account", claims["sub"][:12])
            raise AuthError("Email or password is not correct.", 401, "credentials")
        if item["status"] != "active":
            self._discard(token, claims)
            self.accounts.audit(item["id"], "login_blocked", item["status"])
            raise AuthError({"pending": "Your account is waiting for approval by a Duty Officer.", "rejected": "This account application was not approved.",
                             "suspended": "This account is suspended. Contact a Duty Officer."}[item["status"]], 403, item["status"])
        self.accounts.note_login(item["id"])
        self.accounts.audit(item["id"], "login", item["role"])
        ident = self.identify(token)
        if ident is None:       # e.g. the Cognito group does not match the role: refuse rather than guess
            self._discard(token, claims)
            raise AuthError("This account cannot sign in right now. Contact a Duty Officer.", 403, "role")
        return token, ident

    def _discard(self, token, claims):
        try:
            self.client.global_sign_out(AccessToken=token)
        except Exception:
            pass
        self._revoke(claims)

    def logout(self, token):
        if not token:
            return
        try:
            claims = self._claims(token)
        except Exception:
            return
        self._revoke(claims)
        try:
            self.client.global_sign_out(AccessToken=token)
        except Exception:
            pass       # the token id is already refused here; Cognito's own record is best effort

    # ------------------------------------------------------------------ registration
    def register(self, role, fields, client, invitation=None, initial_status=None):
        """Self-registration, exactly as LocalAuthProvider.register: suppliers wait for approval, volunteers are active unless the approval engine
        asks for `pending`, Duty Officers need a single-use invitation. The account record comes first and decides the status; only then is a
        Cognito user created. Returns {id, status}."""
        if role not in ROLES:
            raise AuthError("Choose a role.", 400, "role")
        if initial_status not in (None, "pending"):
            raise AuthError("Unknown status.", 400, "status")
        self.accounts.rate_limit("reg:" + digest(str(client)), int(os.environ.get("WARMLINK_REGISTER_LIMIT", "10")), 15 * 60)
        f = fields if isinstance(fields, dict) else {}
        email, password = f.get("email"), f.get("password")
        if role == "duty_officer":
            if not self.accounts.invitation_ok(invitation):
                raise AuthError("This invitation is not valid, was already used, or has expired.", 403, "invitation")
            status, profile, name, code = "active", {}, f.get("display_name"), f.get("code")
            decided_by = "invitation"
        else:
            profile = _profile(role, f)
            status = initial_status or ("pending" if role == "supplier" else "active")
            name = f.get("org_name") if role == "supplier" else f.get("display_name")
            code = f.get("org_code") if role == "supplier" else f.get("display_name")
            decided_by = None
        aid = self.create_account(email, password, role, name, code, profile, status, decided_by, invitation=invitation if role == "duty_officer" else None)
        if role == "duty_officer":
            self.accounts.audit(aid, "officer_registered", "invitation")
        return {"id": aid, "status": status}

    def create_account(self, email, password, role, display_name, code, profile=None, status="active", decided_by=None, invitation=None):
        """Account record, then Cognito user, then group. If a later step fails the earlier ones are undone, so no half-made account is left
        behind to block the email address. Used by registration and to bootstrap the first Duty Officer."""
        aid = self.accounts.create_account(email, password, role, display_name, code, profile, status, decided_by)
        email = normalise_email(email)
        try:
            if invitation is not None:
                self.accounts.take_invitation(invitation, aid)
            made = self.client.admin_create_user(UserPoolId=self.pool_id, Username=email, MessageAction="SUPPRESS",
                                                 UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}])
            sub = next(a["Value"] for a in made["User"]["Attributes"] if a["Name"] == "sub")
            self.client.admin_set_user_password(UserPoolId=self.pool_id, Username=email, Password=password, Permanent=True)
            self.accounts.link_cognito(aid, sub)
            if status == "active":
                self.client.admin_add_user_to_group(UserPoolId=self.pool_id, Username=email, GroupName=ROLE_GROUP[role])
        except Exception as exc:
            self._undo(aid, email)
            if isinstance(exc, AuthError):
                raise
            if error_code(exc) == "UsernameExistsException":
                raise AuthError("Those details cannot be used. Choose a different email or code.", 409, "exists")
            if error_code(exc) == "InvalidPasswordException":
                raise AuthError("That password is too easy to guess. Choose another.", 400, "password")
            self.accounts.audit("system", "cognito_create_failed", aid, type(exc).__name__)
            raise AuthError("The account could not be created right now. Try again later.", 503, "unavailable")
        return aid

    def _undo(self, aid, email):
        try:
            self.client.admin_delete_user(UserPoolId=self.pool_id, Username=email)
        except Exception:
            pass
        self.accounts.discard(aid)

    # ------------------------------------------------------------------ approval status -> Cognito
    def set_status(self, actor, account_id, status):
        """Approve, reject, suspend or reactivate. The application record changes first (and is what is enforced); Cognito follows. If Cognito
        cannot be reached the account stays correctly blocked or unblocked HERE, and `reconcile()` finishes the job."""
        self.accounts.set_status(actor, account_id, status)
        try:
            self._sync(account_id)
        except Exception as exc:
            self.accounts.audit("system", "cognito_sync_failed", account_id, type(exc).__name__)

    def _sync(self, account_id):
        item = self.accounts.table.get(f"ACCT#{account_id}", "A")
        if not item:
            return
        email, group = item["email"], ROLE_GROUP[item["role"]]
        if item["status"] == "active":
            self.client.admin_enable_user(UserPoolId=self.pool_id, Username=email)
            self.client.admin_add_user_to_group(UserPoolId=self.pool_id, Username=email, GroupName=group)
        else:
            try:
                self.client.admin_remove_user_from_group(UserPoolId=self.pool_id, Username=email, GroupName=group)
            except Exception as exc:
                if error_code(exc) != "ResourceNotFoundException":
                    raise
            self.client.admin_user_global_sign_out(UserPoolId=self.pool_id, Username=email)
            if item["status"] in ("suspended", "rejected"):
                self.client.admin_disable_user(UserPoolId=self.pool_id, Username=email)

    def reconcile(self):
        """Re-apply every account's status to Cognito (idempotent). Returns the number of accounts that could not be synchronised."""
        failed = 0
        for item in self.accounts._all():
            try:
                self._sync(item["id"])
            except Exception:
                failed += 1
        return failed

    # ------------------------------------------------------------------ passwords
    def change_password(self, account_id, current, new, keep_token=None):
        email = self.accounts.email_of(account_id)
        check_password_policy(new, email or "")
        if not keep_token:
            raise AuthError("Sign in again to change your password.", 401, "unauthenticated")
        try:
            self.client.change_password(PreviousPassword=current if isinstance(current, str) else "", ProposedPassword=new, AccessToken=keep_token)
        except Exception as exc:
            if error_code(exc) in ("NotAuthorizedException", "InvalidParameterException"):
                raise AuthError("The current password is not correct.", 403, "password")
            if error_code(exc) == "InvalidPasswordException":
                raise AuthError("That password is too easy to guess. Choose another.", 400, "password")
            raise
        self.accounts.audit(account_id, "password_changed")

    def request_password_reset(self, email, client="unknown"):
        """Ask Cognito to send a reset code. The answer is always the same, whether or not the address is registered."""
        self.accounts.rate_limit("reset-ip:" + digest(str(client)), 5, 15 * 60)
        try:
            e = normalise_email(email)
            if self.accounts.id_by_email(e):
                self.client.forgot_password(ClientId=self.client_id, Username=e)
                self.accounts.audit("anonymous", "password_reset_requested", digest(e)[:12])
        except AuthError:
            pass
        except Exception as exc:
            if error_code(exc) not in ("UserNotFoundException", "InvalidParameterException", "LimitExceededException", "NotAuthorizedException"):
                raise
        return {"ok": True, "message": "If that address has an account, a reset code is on its way."}

    def confirm_password_reset(self, email, code, new, client="unknown"):
        self.accounts.rate_limit("reset-confirm-ip:" + digest(str(client)), 10, 15 * 60)
        e = normalise_email(email)
        check_password_policy(new, e)
        try:
            self.client.confirm_forgot_password(ClientId=self.client_id, Username=e, ConfirmationCode=str(code or "").strip(), Password=new)
        except Exception as exc:
            if error_code(exc) in ("CodeMismatchException", "ExpiredCodeException", "UserNotFoundException", "NotAuthorizedException"):
                raise AuthError("That reset code is not valid or has expired.", 400, "code")
            if error_code(exc) == "InvalidPasswordException":
                raise AuthError("That password is too easy to guess. Choose another.", 400, "password")
            raise
        aid = self.accounts.id_by_email(e)
        if aid:
            try:
                self.client.admin_user_global_sign_out(UserPoolId=self.pool_id, Username=e)
            except Exception:
                pass
            self.accounts.audit(aid, "password_reset")
        return {"ok": True}
