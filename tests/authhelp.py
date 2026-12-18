"""Test helpers for the authenticated server (Phase 5.5A).

Accounts created here exist only in a temporary auth database (never in
auth.sqlite, never in live-counts.sqlite) and carry a throwaway password that
exists only in the test process.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from auth import LocalAuthProvider  # noqa: E402

PASSWORD = "Test-only-Passphrase-1"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """run.py on temporary board and auth databases, with public refresh off."""

    def __init__(self, *extra):
        self.folder = tempfile.TemporaryDirectory()
        self.dir = Path(self.folder.name)
        self.auth_path = self.dir / "auth.sqlite"
        self.auth = LocalAuthProvider(self.auth_path)
        self.officer_id = self.auth.create_account("officer-test@example.invalid", PASSWORD, "duty_officer", "Test Officer",
                                                   "OFFICER-T1", {}, "active", "test")
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "run.py"), "--no-feeds", "--port", str(self.port), "--db", str(self.dir / "board.sqlite"),
             "--auth-db", str(self.auth_path), "--demand-db", str(self.dir / "demand.sqlite"), *extra], env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200"}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                urlopen(self.base + "/api/public", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        self.folder.cleanup()

    def client(self):
        return Client(self.base)


class Client:
    def __init__(self, base):
        self.base, self.cookie, self.csrf = base, None, None

    def call(self, method, path, body=None, headers=None, csrf=True, origin=True, raw=None):
        h = {"Host": self.base.split("//")[1], **(headers or {})}
        data = None
        if body is not None or raw is not None:
            data = raw if raw is not None else json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        if method == "POST" and origin and "Origin" not in h:
            h["Origin"] = self.base
        if self.cookie:
            h["Cookie"] = self.cookie
        if csrf and self.csrf and method == "POST":
            h["X-CSRF-Token"] = self.csrf
        req = Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urlopen(req, timeout=10) as res:
                status, hdrs, text = res.status, res.headers, res.read()
        except HTTPError as e:
            status, hdrs, text = e.code, e.headers, e.read()
        try:
            payload = json.loads(text)
        except ValueError:
            payload = text
        return status, hdrs, payload

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, {} if body is None else body, **kw)

    def login(self, email, password=PASSWORD):
        status, hdrs, body = self.post("/api/auth/login", {"email": email, "password": password})
        if status == 200:
            raw = hdrs.get("Set-Cookie", "")
            self.cookie = raw.split(";")[0]
            self.csrf = body["csrf"]
        return status, hdrs, body
