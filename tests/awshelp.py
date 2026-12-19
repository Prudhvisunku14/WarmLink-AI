"""Test doubles for the AWS tests. EVERYTHING in this file is a stand-in: an RSA key made on the spot, and a fake Cognito that keeps users in a
dictionary. Passing tests against it prove the application's logic, not that a real user pool behaves the same."""

import base64
import hashlib
import json
import secrets
import threading
import time

_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _is_prime(n, rounds=24):
    if n < 4:
        return n in (2, 3)
    if n % 2 == 0:
        return False
    d, r = n - 1, 0
    while d % 2 == 0:
        d, r = d // 2, r + 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits):
    while True:
        c = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _is_prime(c):
            return c


class RsaKey:
    """A throwaway RSA key (2048 bit by default). Signs RS256 like Cognito does; only for tests."""
    _cache = {}

    def __init__(self, bits=2048, kid=None):
        e = 65537
        while True:
            p, q = _prime(bits // 2), _prime(bits // 2)
            if p != q and (p - 1) % e and (q - 1) % e:
                n = p * q
                if n.bit_length() == bits:
                    break
        self.n, self.e, self.d = n, e, pow(e, -1, (p - 1) * (q - 1))
        self.kid = kid or secrets.token_hex(6)

    @classmethod
    def shared(cls, name="a", bits=2048):
        if (name, bits) not in cls._cache:
            cls._cache[(name, bits)] = cls(bits)
        return cls._cache[(name, bits)]

    def sign(self, signing_input):
        k = (self.n.bit_length() + 7) // 8
        t = _SHA256_INFO + hashlib.sha256(signing_input).digest()
        em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
        return pow(int.from_bytes(em, "big"), self.d, self.n).to_bytes(k, "big")

    def jwks(self):
        b = lambda v: base64.urlsafe_b64encode(v.to_bytes((v.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()  # noqa: E731
        return {"keys": [{"kty": "RSA", "kid": self.kid, "use": "sig", "alg": "RS256", "n": b(self.n), "e": b(self.e)}]}

    def token(self, claims, header=None):
        enc = lambda o: base64.urlsafe_b64encode(json.dumps(o, separators=(",", ":")).encode()).rstrip(b"=").decode()  # noqa: E731
        head = {"alg": "RS256", "kid": self.kid, "typ": "JWT", **(header or {})}
        signing = f"{enc(head)}.{enc(claims)}"
        return signing + "." + base64.urlsafe_b64encode(self.sign(signing.encode())).rstrip(b"=").decode()


class ClientError(Exception):
    """Looks like botocore's ClientError closely enough for the code under test (it reads .response["Error"]["Code"])."""

    def __init__(self, code, message=""):
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class FakeCognito:
    """An in-memory stand-in for the boto3 "cognito-idp" client: only the calls the application makes."""

    def __init__(self, key, pool_id, client_id, region="ap-south-1", clock=time.time, ttl=3600):
        self.key, self.pool_id, self.client_id, self.region, self.clock, self.ttl = key, pool_id, client_id, region, clock, ttl
        self.users, self.calls, self.lock, self.codes = {}, [], threading.Lock(), {}
        self.fail_next = {}                      # method name -> exception to raise once

    def _note(self, name, **kw):
        # never keep passwords or codes in the call log, exactly what the application's own logging must also do
        self.calls.append((name, {k: v for k, v in kw.items() if k not in ("Password", "PreviousPassword", "ProposedPassword", "AuthParameters", "ConfirmationCode")}))
        err = self.fail_next.pop(name, None)
        if err:
            raise err

    def _user(self, username):
        u = self.users.get(str(username).lower())
        if not u:
            raise ClientError("UserNotFoundException")
        return u

    def issue(self, user, token_use="access"):
        now = int(self.clock())
        claims = {"sub": user["sub"], "iss": f"https://cognito-idp.{self.region}.amazonaws.com/{self.pool_id}", "token_use": token_use, "exp": now + self.ttl,
                  "iat": now, "jti": secrets.token_hex(8), "username": user["sub"], "cognito:groups": sorted(user["groups"])}
        claims["client_id" if token_use == "access" else "aud"] = self.client_id
        return self.key.token(claims)

    def admin_create_user(self, UserPoolId, Username, UserAttributes=(), MessageAction=None, **kw):
        self._note("admin_create_user", UserPoolId=UserPoolId, Username=Username, MessageAction=MessageAction)
        with self.lock:
            if Username.lower() in self.users:
                raise ClientError("UsernameExistsException")
            sub = "sub-" + secrets.token_hex(8)
            self.users[Username.lower()] = {"sub": sub, "password": None, "enabled": True, "groups": set(), "signed_out_before": 0}
        return {"User": {"Username": sub, "Attributes": [{"Name": "sub", "Value": sub}, *UserAttributes]}}

    def admin_set_user_password(self, UserPoolId, Username, Password, Permanent=False):
        self._note("admin_set_user_password", Username=Username, Permanent=Permanent, Password=Password)
        if len(Password) < 10:
            raise ClientError("InvalidPasswordException")
        self._user(Username)["password"] = Password

    def admin_initiate_auth(self, UserPoolId, ClientId, AuthFlow, AuthParameters):
        self._note("admin_initiate_auth", AuthFlow=AuthFlow, ClientId=ClientId, AuthParameters=AuthParameters)
        u = self.users.get(AuthParameters["USERNAME"].lower())
        if not u or u["password"] != AuthParameters["PASSWORD"] or not u["enabled"]:
            raise ClientError("NotAuthorizedException")
        return {"AuthenticationResult": {"AccessToken": self.issue(u), "IdToken": self.issue(u, "id"), "ExpiresIn": self.ttl, "TokenType": "Bearer"}}

    def admin_add_user_to_group(self, UserPoolId, Username, GroupName):
        self._note("admin_add_user_to_group", Username=Username, GroupName=GroupName)
        self._user(Username)["groups"].add(GroupName)

    def admin_remove_user_from_group(self, UserPoolId, Username, GroupName):
        self._note("admin_remove_user_from_group", Username=Username, GroupName=GroupName)
        self._user(Username)["groups"].discard(GroupName)

    def admin_disable_user(self, UserPoolId, Username):
        self._note("admin_disable_user", Username=Username)
        self._user(Username)["enabled"] = False

    def admin_enable_user(self, UserPoolId, Username):
        self._note("admin_enable_user", Username=Username)
        self._user(Username)["enabled"] = True

    def admin_user_global_sign_out(self, UserPoolId, Username):
        self._note("admin_user_global_sign_out", Username=Username)
        self._user(Username)["signed_out_before"] = self.clock()

    def admin_delete_user(self, UserPoolId, Username):
        self._note("admin_delete_user", Username=Username)
        self.users.pop(Username.lower(), None)

    def global_sign_out(self, AccessToken):
        self._note("global_sign_out")

    def change_password(self, PreviousPassword, ProposedPassword, AccessToken):
        self._note("change_password", PreviousPassword=PreviousPassword, ProposedPassword=ProposedPassword)
        sub = json.loads(base64.urlsafe_b64decode(AccessToken.split(".")[1] + "=="))["sub"]
        u = next(x for x in self.users.values() if x["sub"] == sub)
        if u["password"] != PreviousPassword:
            raise ClientError("NotAuthorizedException")
        u["password"] = ProposedPassword

    def forgot_password(self, ClientId, Username):
        self._note("forgot_password", ClientId=ClientId, Username=Username)
        self._user(Username)
        self.codes[Username.lower()] = "".join(secrets.choice("0123456789") for _ in range(6))      # a real pool would email this; nothing is sent

    def confirm_forgot_password(self, ClientId, Username, ConfirmationCode, Password):
        self._note("confirm_forgot_password", ClientId=ClientId, Username=Username, ConfirmationCode=ConfirmationCode, Password=Password)
        if self.codes.get(Username.lower()) != ConfirmationCode:
            raise ClientError("CodeMismatchException")
        self.codes.pop(Username.lower())
        self._user(Username)["password"] = Password
