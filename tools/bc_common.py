"""Shared state and helpers for the browser checks (results list, authenticated HTTP).

Kept in its own module so tools/browser_check.py (run as a script) and
tools/browser_auth.py share one results list and one API session.
"""

import os as _os
_os.environ.setdefault("WARMLINK_ROUTING", "estimate")  # browser checks stay deterministic; road-network checks opt in
import json
import urllib.request
from urllib.error import HTTPError

PASSWORD = "Test-only-Passphrase-1"
OFFICER_EMAIL = "officer-check@example.invalid"
AUTH = {"cookie": "", "csrf": ""}
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""), flush=True)


def _request(url, data=None, method=None, headers=None):
    h = dict(headers or {})
    if AUTH["cookie"]:
        h.setdefault("Cookie", AUTH["cookie"])
    return urllib.request.Request(url, data=data, method=method, headers=h)


def get_json(url):
    return json.load(urllib.request.urlopen(_request(url), timeout=10))


def api_login(app, email=OFFICER_EMAIL, password=PASSWORD):
    """A separate API session for the test process itself (not the browser's)."""
    req = urllib.request.Request(app + "/api/auth/login", data=json.dumps({"email": email, "password": password}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Origin": app})
    res = urllib.request.urlopen(req, timeout=10)
    AUTH["cookie"] = res.headers["Set-Cookie"].split(";")[0]
    AUTH["csrf"] = json.load(res)["csrf"]


def officer_post(app, path, body):
    req = _request(app + path, data=json.dumps(body).encode(), method="POST",
                   headers={"Content-Type": "application/json", "Origin": app, "X-CSRF-Token": AUTH["csrf"]})
    return json.load(urllib.request.urlopen(req, timeout=10))


def status_of(url, **kw):
    """HTTP status of a request made with the test process's own session (if any)."""
    try:
        urllib.request.urlopen(_request(url, **kw), timeout=5)
        return 200
    except HTTPError as e:
        return e.code


def status_anon(url, **kw):
    """HTTP status of a request with no session at all."""
    try:
        urllib.request.urlopen(urllib.request.Request(url, **kw), timeout=5)
        return 200
    except HTTPError as e:
        return e.code
