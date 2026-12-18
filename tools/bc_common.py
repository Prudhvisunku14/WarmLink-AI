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


def test_volunteer_account(stores, code):
    """A sign-in account for one named demonstration volunteer, made in the TEMPORARY demonstration store a browser check started (never the
    live databases), unless that volunteer already has one. The password is random, lives only in the returned dictionary and is never
    written to a file, a log or a report. Returns {"email", "password", "code"} in the shape the sign-in helpers use."""
    import secrets
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
    import demo
    from demo_seed import DEMO_DOMAIN
    if stores.auth.owner_of("volunteer", code):
        raise RuntimeError(f"{code} already has an account; use its generated login instead")
    v = next(x for x in demo.world(stores.demand)["volunteers"] if x["code"].casefold() == code.casefold())
    email, password = f"check-{code}@{DEMO_DOMAIN}", secrets.token_urlsafe(14)
    aid = stores.auth.create_account(email, password, "volunteer", v["name"], v["code"],
                                     {"service_area": v["area"].split(",")[0], "vehicle_type": v["vehicle"], "capacity": v["capacity"], "availability": "flexible"},
                                     "active", "browser-check")
    stores.auth.claim("volunteer", code, aid, "browser-check")
    return {"email": email, "password": password, "code": v["code"]}


def test_supplier_account(stores, hub_key):
    """A sign-in account that owns one collection point, made in the TEMPORARY demonstration store, for a collection point that has no
    supplier account of its own. Same rules as test_volunteer_account: random password, kept only in the returned dictionary."""
    import secrets
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
    from demo_seed import DEMO_DOMAIN
    owner = stores.auth.owner_of("hub", hub_key)
    if owner:
        raise RuntimeError(f"{hub_key} already belongs to account {owner}; use its generated login instead")
    slug = "".join(c for c in hub_key.upper() if c.isalnum())[:10] or "HUB"
    email, password, code = f"check-sup-{slug.lower()}@{DEMO_DOMAIN}", secrets.token_urlsafe(14), f"CHK-{slug}"
    aid = stores.auth.create_account(email, password, "supplier", f"Check supplier {slug}", code, {"org_type": "ngo", "collection_area": "Delhi"}, "active", "browser-check")
    stores.auth.claim("hub", hub_key, aid, "browser-check")
    return {"email": email, "password": password, "code": code}
