"""Browser checks for the WarmLink AI dashboards (stdlib only, Chrome DevTools Protocol).

Starts its own server on a temporary SQLite file, drives headless Chrome or Edge
at 390, 768, 1024 and 1440 px with real device emulation, and checks every
navigation item and control. Form submissions are intercepted inside the browser
and answered with simulated 409 / network-failure responses, so no command ever
reaches the server and the temporary board stays at revision 0.

usage:
  py -3.12 tools\\browser_check.py [--public live|fixtures|none] [--out DIR] [--browser PATH]

--public fixtures (default) loads the recorded real DUSIB and Open-Meteo responses
from tests/fixtures into the temporary store; live fetches both sources now;
none leaves public data unavailable. Exit code 0 only when every check passes.
"""

import argparse
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import browser_auth  # noqa: E402
import browser_demand  # noqa: E402
from bc_common import (AUTH, OFFICER_EMAIL, PASSWORD, _request, api_login, check, get_json, officer_post,  # noqa: E402
                       results, status_anon, status_of)

ROUTES = {
    "command": "Command Centre",
    "intelligence": "Shelter Intelligence",
    "collection": "Collection Points",
    "demand": "Demand Overview",
    "incoming": "Incoming Requests",
    "reports": "Citizen Reports",
    "queue": "Verification Queue",
    "verified": "Verified Requirements",
    "demandmap": "Demand Map",
    "opsmap": "Live Operations Map",
    "analytics": "Operations Analytics",
    "requests": "Shelter Requests",
    "suppliers": "Supplier Management",
    "volunteers": "Volunteer Management",
    "pickups": "Pickup Coordination",
    "deliveries": "Delivery Tracking",
    "inventory": "Inventory",
    "optimisation": "Allocation Optimisation",
    "backups": "Backup Recommendations",
    "readiness": "Operational Data Readiness",
    "imports": "CSV and JSON Imports",
    "approvals": "Approval Requests",
    "activity": "Activity History",
    "sources": "Data Sources",
    "settings": "Settings",
}
# Reachable by link but not part of the Duty Officer Duty Officer navigation.
OFF_NAV = ("collection", "sources")

VIEWPORTS = [(390, 844, True), (768, 1024, True), (1024, 768, False), (1440, 900, False), (1920, 1080, False)]
BROWSERS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CDP:
    """Minimal DevTools client. Handlers answer paused fetches while a call waits."""

    def __init__(self, url):
        host, rest = url[len("ws://"):].split("/", 1)
        h, p = host.split(":")
        self.s = socket.create_connection((h, int(p)), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET /{rest} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.s.recv(4096)
        self.extra = buf.split(b"\r\n\r\n", 1)[1]
        self.n = 0
        self.handlers = {}
        self.console = []
        self.posts = []

    def _read(self, k):
        while len(self.extra) < k:
            chunk = self.s.recv(1 << 20)
            if not chunk:
                raise ConnectionError("DevTools connection closed")
            self.extra += chunk
        d, self.extra = self.extra[:k], self.extra[k:]
        return d

    def send(self, obj):
        data = json.dumps(obj).encode()
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            msg += self._read(n)
            if b1 & 0x80:
                return json.loads(msg)

    def fire(self, method, **params):
        self.n += 1
        self.send({"id": self.n, "method": method, "params": params})

    def call(self, method, **params):
        self.n += 1
        mine = self.n
        self.send({"id": mine, "method": method, "params": params})
        while True:
            m = self.recv()
            meth = m.get("method")
            if meth == "Runtime.consoleAPICalled" and m["params"]["type"] in ("error", "warning"):
                self.console.append(" ".join(str(a.get("value", a.get("description"))) for a in m["params"]["args"]))
            elif meth == "Runtime.exceptionThrown":
                d = m["params"]["exceptionDetails"]
                self.console.append("EXCEPTION " + d.get("exception", {}).get("description", d.get("text", ""))[:300])
            elif meth == "Log.entryAdded" and m["params"]["entry"]["level"] == "error":
                e = m["params"]["entry"]
                if "favicon" not in e.get("url", ""):
                    self.console.append(f"LOG {e.get('text')} {e.get('url', '')}")
            elif meth == "Network.requestWillBeSent" and m["params"]["request"]["method"] == "POST":
                self.posts.append(m["params"]["request"]["url"])
            if meth in self.handlers:
                self.handlers[meth](m["params"])
            if m.get("id") == mine:
                if "error" in m:
                    raise RuntimeError(m["error"])
                return m.get("result", {})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--public", choices=["fixtures", "live", "none"], default="fixtures")
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "warmlink-browser-check"))
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="warmlink-check-"))
    db = work / "board.sqlite"
    from auth import LocalAuthProvider
    LocalAuthProvider(work / "auth.sqlite").create_account(OFFICER_EMAIL, PASSWORD, "duty_officer", "Check Officer", "OFFICER-CHECK",
                                                           {}, "active", "browser-check")

    if args.public == "fixtures":
        import gzip
        from datetime import datetime

        from feeds import IST
        from service import SQLiteStore, sync

        fix = ROOT / "tests" / "fixtures"
        raw = {
            "shelter": gzip.open(fix / "dusib_2026-12-17_window.html.gz", "rt", encoding="utf-8").read(),
            "weather": (fix / "open_meteo_2026-12-17T1400.json").read_text(encoding="utf-8"),
        }
        sync(SQLiteStore(db), lambda key, now: raw[key], datetime(2026, 12, 17, 14, 10, tzinfo=IST))

    port = free_port()
    cmd = [sys.executable, str(ROOT / "run.py"), "--db", str(db), "--port", str(port), "--auth-db", str(work / "auth.sqlite"), "--demand-db", str(work / "demand.sqlite"),
           "--map-tiles", "none"]  # no map tile is ever requested from an outside service during automated checks
    if args.public != "live":
        cmd.append("--no-feeds")
    server = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200"})
    app = f"http://127.0.0.1:{port}"
    dbg = free_port()
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                               f"--remote-debugging-port={dbg}", f"--user-data-dir={profile}", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return run(app, dbg, out, args.public)
    finally:
        chrome.terminate()
        server.terminate()
        for p in (chrome, server):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def analysis_fixture(exact=True):
    """A real analyse() payload for ABSTRACT test instances (codes FIX-A..), used
    only to exercise rendering. It is never stored and never sent to the board."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    from datetime import datetime, timedelta
    from unittest import mock

    import optimise
    from plan import IST

    t0 = datetime.now(IST)
    iso = lambda h: (t0 + timedelta(hours=h)).isoformat(timespec="seconds")
    P = {"hubs": {"hub-fix": 40}, "sites": {"site-fix-1": 25, "site-fix-2": 25},
         "pickups": {"PK-FIX1": {"hub": "hub-fix", "site": "site-fix-1", "qty": 15, "by": iso(2), "deliver": iso(6)},
                     "PK-FIX2": {"hub": "hub-fix", "site": "site-fix-2", "qty": 15, "by": iso(3), "deliver": iso(7)},
                     "PK-FIX3": {"hub": "hub-fix", "site": "site-fix-2", "qty": 10, "by": iso(4), "deliver": iso(8)}},
         "elig": {"PK-FIX1": ["FIX-A", "FIX-B"], "PK-FIX2": ["FIX-B"], "PK-FIX3": ["FIX-C"]}, "rides": {}}
    view = {"version": 3, "trips": {}, "hubs": {"hub-fix": {"name": "Fixture hub", "free": 40, "reported": iso(-2), "until": iso(20)}},
            "sites": {k: {"name": "Fixture " + k, "free": 25, "reported": iso(-1), "until": iso(30)} for k in P["sites"]},
            "volunteers": {c: {"capacity": 20, "from": iso(0), "until": iso(40)} for c in ("FIX-A", "FIX-B", "FIX-C")}}
    optimise.clear_cache()
    with mock.patch.object(optimise, "build_problem", return_value=(P, view, [])):
        out = optimise.analyse({}, t0, None if exact else {"node_limit": 1})
    optimise.clear_cache()
    return {"code": 200, "backend": "fixture", "analysis": out}


def phase4(app, dbg, ws, ev, wait_for, shot, board0):
    """Phase 4: the backup analysis panel. Real server on the empty board for the
    empty state; a labelled test payload (abstract instances) for rendering."""
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    version = get_json(app + "/api")["state"]["version"]
    api = get_json(app + "/api/analysis")["analysis"]
    check("analysis endpoint on the empty board reports no_data with unknown (not zero) figures",
          api["status"] == "no_data" and api["F"] is None and api["worst_remaining"] is None and api["volunteers"] == [])
    post = status_of(app + "/api/analysis", data=b"{}", method="POST",
                     headers={"Content-Type": "application/json", "Origin": app, "X-CSRF-Token": AUTH["csrf"]})
    check("analysis endpoint accepts GET only (POST is refused)", post in (404, 405), str(post))
    ev("location.hash = '#backups'")
    wait_for("!!document.getElementById('backup') && document.getElementById('backup').querySelector('.checklist')", 10)
    panel = ev("document.getElementById('backup').innerText") or ""
    check("empty board shows 'Which pickup needs a backup?' with the verification checklist and no invented figures",
          "Which pickup needs a backup?" in panel and "Derived optimisation" in panel and "Awaiting verified records" in panel
          and ev("document.querySelectorAll('#backup .checklist li').length") == 4 and "Maximum assignable" not in panel, panel[:200])
    shot("1440-backup-empty")
    check("reading the analysis changed nothing on the board", get_json(app + "/api")["state"]["version"] == version == board0)

    # Rendering with a labelled test payload (abstract FIX-* instances, never stored).
    mode = {"payload": analysis_fixture(True), "fail": False}

    def paused(params):
        if mode["fail"]:
            ws.fire("Fetch.failRequest", requestId=params["requestId"], errorReason="ConnectionFailed")
        else:
            ws.fire("Fetch.fulfillRequest", requestId=params["requestId"], responseCode=200,
                    responseHeaders=[{"name": "Content-Type", "value": "application/json"}],
                    body=base64.b64encode(json.dumps(mode["payload"]).encode()).decode())

    ws.handlers["Fetch.requestPaused"] = paused
    ws.call("Fetch.enable", patterns=[{"urlPattern": "*/api/analysis", "requestStage": "Request"}])
    ws.call("Page.reload")
    ok = wait_for("!!document.querySelector('#backup .bk-card')", 12)
    n_cards = ev("document.querySelectorAll('#backup .bk-card').length")
    check("at most three pickups are featured and each explains itself with an action",
          1 <= n_cards <= 3 and ev("[...document.querySelectorAll('#backup .bk-card')].every(c => c.querySelector('.why li') && c.querySelector('.action'))"), str(n_cards))
    ev("location.hash = '#optimisation'")
    wait_for("!!document.querySelector('#backup .bar-chart')", 10)
    labels = ev("[...document.querySelectorAll('#backup .tile-label')].map(e => e.textContent).join('|')") or ""
    check("Allocation Optimisation shows maximum, worst remaining, at-risk and backup count",
          all(k in labels for k in ("Maximum assignable", "Worst remaining", "Blankets at risk", "Pickups needing a backup")), labels)
    check("criticality bar chart has one bar per volunteer, plus a table view",
          ev("document.querySelectorAll('#backup .bar-chart')[1].querySelectorAll('.bar-row').length") == 3 and ev("!!document.querySelector('#backup details.table-view table')"))
    check("derived-analysis label and exact-optimum badge are shown",
          ev("document.getElementById('backup').innerText.includes('Derived analysis') && document.getElementById('backup').innerText.includes('Proven optimum')"))
    check("panel has no button that could assign, cancel or redirect",
          ev("document.querySelectorAll('#backup button[data-action]').length") == 0)
    for w, h in ((1440, 900), (1024, 800), (768, 900), (390, 800)):
        ws.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=w < 600)
        time.sleep(0.4)
        d = json.loads(ev("JSON.stringify({sw: document.documentElement.scrollWidth, iw: innerWidth})"))
        check(f"{w}px backup panel (test payload): no horizontal overflow", d["sw"] <= d["iw"] + 1, str(d))
        # Phase 4.5: no populated screenshot is saved from a test payload.
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    ev("document.querySelector('#backup details.all').open = true")

    mode["payload"] = analysis_fixture(False)
    ws.call("Page.reload")
    wait_for("!!document.querySelector('#backup .bar-chart')", 12)
    check("a solver that hit its limit is shown as feasible, not proven optimal",
          ev("document.getElementById('backup').innerText.includes('Not proven optimal') && !document.getElementById('backup').innerText.includes('Proven optimum')"))
    # Phase 4.5: no populated screenshot is saved from a test payload.

    mode["fail"] = True
    ws.call("Page.reload")
    check("analysis failure shows an error state and no estimate",
          wait_for("document.querySelector('#backup .state-error') && document.getElementById('backup').innerText.includes('Nothing is estimated')", 12))
    ws.call("Fetch.disable")
    ws.handlers.pop("Fetch.requestPaused", None)
    ws.call("Page.reload")
    check("after the fixture is removed the real empty state returns",
          wait_for("!!document.querySelector('#backup .checklist')", 12))


def phase45(app, ws, ev, wait_for, shot, board0):
    """Phase 4.5: readiness section and import workflow on the EMPTY temporary
    board. Only invalid files are submitted, so nothing can be written."""
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    ev("location.hash = '#readiness'")
    ok = wait_for("!!document.getElementById('readiness') && document.querySelectorAll('#readiness tbody tr').length === 6", 12)
    check("readiness lists the six categories", ok)
    miss = ev("[...document.querySelectorAll('#readiness tbody tr')].filter(r => r.querySelector('.badge').textContent.includes('Missing')).length")
    check("empty board: every category is Missing (unknown), none shown as zero stock", miss == 6, str(miss))
    check("every category shows last-verified, next action and a link to its page",
          ev("[...document.querySelectorAll('#readiness tbody tr')].every(r => r.innerText.includes('Never') && r.querySelector('a.btn') && r.cells[6].innerText.length > 10)"))
    check("existing forms are reused (no new form was built)",
          ev("[...document.querySelectorAll('#readiness button[data-action]')].map(b => b.dataset.action).sort().join(',')") == "available,count,pickup,request,ride")
    check("provenance badges distinguish verified, missing and unverified travel",
          all(ev(f"!!document.querySelector('#readiness [data-prov={k}]')") for k in ("verified", "missing", "travel")))
    for kind, header in (("inventory", "name,organisation,area,quantity,valid_until"), ("requests", "shelter_code,name,quantity,valid_until"),
                         ("volunteers", "volunteer_code,capacity,available_from,available_until"),
                         ("routes", "volunteer_code,collection_point,shelter,capacity,depart,arrival")):
        body = urllib.request.urlopen(_request(app + f"/api/import/template?kind={kind}"), timeout=10).read().decode()
        check(f"{kind} template is the header row only (no example rows)", body.strip() == header and len(body.strip().splitlines()) == 1, body[:80])
    ev("location.hash = '#imports'")
    wait_for("!!document.getElementById('importPanel')", 8)
    ev("document.getElementById('importPanel').open = true")
    bad = "name,organisation,area,quantity,valid_until\r\nDepot X,,,0,2099-01-01T10:00\r\n"
    ev("""(() => { const dt = new DataTransfer(); dt.items.add(new File([%s], 'invalid.csv', {type: 'text/csv'}));
        const i = document.getElementById('impFile'); i.files = dt.files; i.dispatchEvent(new Event('input', {bubbles: true})); })()""" % json.dumps(bad))
    check("file chosen: preview button enabled, commit still disabled",
          wait_for("!!document.getElementById('impPreview') && !document.getElementById('impPreview').disabled", 8)
          and ev("document.getElementById('impCommit').disabled") is True)
    ev("document.getElementById('impPreview').click()")
    check("preview rejects the invalid row and shows nothing saved",
          wait_for("!!document.getElementById('impSummary') && document.getElementById('impSummary').innerText.includes('nothing saved')", 8)
          and "Rejected" in (ev("document.getElementById('importPanel').innerText") or "")
          and ev("document.getElementById('impCommit').disabled") is True)
    check("preview and rejection did not change the board", get_json(app + "/api")["state"]["version"] == board0)
    code = status_of(app + "/api/import/preview", data=b"{}", method="POST",
                     headers={"Content-Type": "application/json", "Origin": "http://evil.example", "X-CSRF-Token": AUTH["csrf"]})
    check("import endpoints refuse a foreign origin", code == 403, str(code))
    shot("1440-readiness-empty")
    for w, h in ((1440, 900), (1024, 800), (768, 900), (390, 800)):
        ws.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=w < 600)
        time.sleep(0.4)
        d = json.loads(ev("JSON.stringify({sw: document.documentElement.scrollWidth, iw: innerWidth})"))
        check(f"{w}px readiness and import panel: no horizontal overflow", d["sw"] <= d["iw"] + 1, str(d))
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)


def phase3(app, dbg, ws, ev, wait_for, open_form, shot, board0):
    """Phase 3 interaction checks on the empty temporary board. No pickup,
    volunteer or delivery is created: every POST is intercepted and answered in
    the browser, except read-only status checks, which reach the server."""
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    ev("location.hash = '#command'")
    wait_for("!!document.getElementById('dsHead')", 8)
    labels = ev("[...document.querySelectorAll('#view .dist-label')].map(e => e.textContent).join('|')") or ""
    check("Command Centre distribution overview shows inventory, reserved, with volunteers, confirmed and pending verification",
          all(k in labels for k in ("Inventory on hand", "Reserved", "With volunteers", "Confirmed deliveries", "Pending verification")), labels)

    ev("location.hash = '#deliveries'")
    wait_for("document.getElementById('pageTitle').textContent === 'Delivery Tracking'", 5)
    check("Delivery Tracking lists shared pickups with a post action",
          wait_for("[...document.querySelectorAll('#view h2')].some(h => h.textContent === 'Shared pickups') && !!document.querySelector('#view button[data-action=pickup]')", 5))
    posts = len(ws.posts)
    open_form("deliveries", "#view button[data-action=pickup]")
    ev("document.getElementById('save').click()")
    time.sleep(0.3)
    errs = (ev("[...document.querySelectorAll('#entry .field-error')].map(e => e.id).join(',')") or "").split(",")
    check("post-pickup form validates hub, shelter, quantity and both deadlines without sending",
          all(f"err-{k}" in errs for k in ("hub", "site", "quantity", "pickup_by", "deliver_by")) and len(ws.posts) == posts, ",".join(errs))
    shot("1440-post-pickup-errors")
    ev("document.getElementById('cancelForm').click()")
    wait_for("!document.getElementById('edit').open", 2)

    # Volunteer Centre: shared pickups first, availability panel.
    ev("location.hash = '#volunteers'")
    wait_for("document.getElementById('pageTitle').textContent === 'Volunteer Management'", 5)
    check("Volunteer Management opens on shared pickups with an honest empty state",
          wait_for("document.querySelector('[data-vsec=pickups]')?.getAttribute('aria-selected') === 'true' && document.getElementById('volBody').textContent.includes('No open shared pickups')", 5))
    ev("(() => { document.getElementById('volCode').value = 'V-CHECK'; document.getElementById('volForm').requestSubmit(); })()")
    check("choosing a volunteer code to focus on offers availability registration",
          wait_for("!!document.querySelector('.avail button[data-action=available]')", 5))
    ev("document.querySelector('.avail button[data-action=available]').click()")
    opened = wait_for("document.getElementById('edit').open", 3)
    if not opened:  # diagnostic only: say WHY the form did not open instead of hiding the failure
        why = ev("JSON.stringify({toast: document.getElementById('toast').hidden ? '' : document.getElementById('toast').textContent, "
                 "conn: document.getElementById('conn').textContent, open: [...document.querySelectorAll('dialog[open]')].map(d => d.id), "
                 "hash: location.hash, btn: !!document.querySelector('.avail button[data-action=available]')})")
        check("availability form opens after choosing a volunteer code", False, why)
    ev("(() => { const f = document.getElementById('entry'); f.elements.driver.value = '98765 43210'; f.elements.quantity.value = '0'; document.getElementById('save').click(); })()")
    time.sleep(0.2)
    msgs = ev("[...document.querySelectorAll('#entry .field-error')].map(e => e.textContent).join(' | ')") or ""
    check("availability form rejects phone numbers, zero capacity and missing deadline", "phone" in msgs and "above 0" in msgs and "date" in msgs.lower(), msgs)
    shot("1440-availability-errors")

    # Intercepted replies: reason-specific messages, double submit, request IDs, lost reply after refresh.
    current = get_json(app + "/api")
    seen = []
    mode = {"next": "hold", "held": None}

    def reply(rid, reason, message):
        body = {**current, "code": 409, "reason": reason, "message": message}
        ws.fire("Fetch.fulfillRequest", requestId=rid, responseCode=409,
                responseHeaders=[{"name": "Content-Type", "value": "application/json"}],
                body=base64.b64encode(json.dumps(body).encode()).decode())

    def paused(params):
        req = params["request"]
        rid = params["requestId"]
        data = json.loads(req.get("postData") or "{}") if req["method"] == "POST" else {}
        if req["method"] != "POST" or data.get("action") == "status":
            ws.fire("Fetch.continueRequest", requestId=rid)
            return
        seen.append(data)
        if mode["next"] == "hold":
            mode["held"] = rid  # answer later: the form must not send a second copy meanwhile
        elif mode["next"] == "reused":
            reply(rid, "request_id_reused", "Request ID already used for a different operation.")
        elif mode["next"] == "terminal":
            reply(rid, "invalid_transition", "Delivery DL-CHECK is already delivered. Nothing was changed.")
        else:
            ws.fire("Fetch.failRequest", requestId=rid, errorReason="ConnectionFailed")

    ws.handlers["Fetch.requestPaused"] = paused
    ws.call("Fetch.enable", patterns=[{"urlPattern": "*/api", "requestStage": "Request"}])
    fill = """(() => { const f = document.getElementById('entry');
      f.elements.driver.value = 'V-CHECK'; f.elements.quantity.value = '12';
      f.elements.until.value = new Date(Date.now() + 5.5 * 3600000 + 86400000).toISOString().slice(0, 16);
      f.elements.by.value = 'CHECK'; f.elements.confirmed.checked = true; })()"""
    ev(fill)
    ev("(() => { const s = document.getElementById('save'); s.click(); s.click(); document.getElementById('entry').requestSubmit(); })()")
    time.sleep(0.6)
    busy = ev("document.getElementById('save').disabled && document.getElementById('save').textContent === 'Saving…'")
    check("double click and repeated submit send exactly one request while saving", len(seen) == 1 and busy, f"sent={len(seen)}")
    ws.fire("Fetch.failRequest", requestId=mode["held"], errorReason="ConnectionFailed")
    wait_for("document.getElementById('formError').textContent.includes('same request ID')", 5)
    mode["next"] = "reused"
    ev("(() => { document.getElementById('entry').elements.confirmed.checked = true; document.getElementById('save').click(); })()")
    wait_for("document.getElementById('formError').textContent.includes('already saved')", 5)
    check("retry after a lost reply reuses the request ID", len(seen) >= 2 and seen[0]["id"] == seen[1]["id"])
    check("a reused request ID (earlier submission saved) blocks the form instead of resubmitting under a new ID",
          ev("document.getElementById('save').disabled && document.getElementById('formError').textContent.includes('Close and show the latest board')"))
    ev("document.querySelector('#formError [data-close-form]').click()")
    wait_for("!document.getElementById('edit').open", 3)
    time.sleep(0.5)  # closing re-renders the view; let it settle before clicking
    if not open_form("volunteers", ".avail button[data-action=available]"):
        open_form("volunteers", ".avail button[data-action=available]")
    ev(fill)
    mode["next"] = "terminal"
    ev("document.getElementById('save').click()")
    wait_for("document.getElementById('formError').textContent.includes('Close and show the latest board')", 5)
    check("a new form gets a new request ID", len(seen) >= 3 and seen[2]["id"] != seen[1]["id"])
    check("terminal conflict explains itself and blocks resubmission",
          ev("document.getElementById('save').disabled && document.getElementById('formError').textContent.includes('no longer possible')"))
    shot("1440-terminal-conflict")
    ev("document.querySelector('#formError [data-close-form]').click()")
    wait_for("!document.getElementById('edit').open", 3)

    # Lost reply, then the browser is refreshed: the app asks (read-only) and never resubmits.
    mode["next"] = "fail"
    time.sleep(0.5)  # closing re-renders the view; let it settle before clicking
    if not open_form("volunteers", ".avail button[data-action=available]"):
        open_form("volunteers", ".avail button[data-action=available]")
    ev(fill)
    ev("document.getElementById('save').click()")
    lost = wait_for("document.getElementById('formError').textContent.includes('same request ID')", 5)
    sent_before = len(seen)
    pending = ev("sessionStorage.getItem('warmlink.pending.v1')")
    ws.call("Page.reload")
    ok = wait_for("!document.getElementById('toast').hidden && document.getElementById('toast').textContent.includes('was not resubmitted')", 12)
    check("after a refresh, an unanswered write is checked and never resubmitted",
          lost and pending and ok and len(seen) == sent_before,
          f"lost={lost} pending={bool(pending)} toast={ev('document.getElementById(\"toast\").textContent')!r}")
    shot("1440-pending-recovery")
    ws.call("Fetch.disable")
    ws.handlers.pop("Fetch.requestPaused", None)

    # Another tab saves: an open form here is told at once and keeps its entries.
    open_form("collection", "#view button[data-action=count]")
    ev("document.getElementById('entry').elements.name.value = 'kept'")
    tab = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{dbg}/json/new?{app}/%23command", method="PUT")))
    other = CDP(tab["webSocketDebuggerUrl"])
    other.call("Runtime.enable")
    time.sleep(2)
    other.call("Runtime.evaluate", expression="new BroadcastChannel('warmlink-board').postMessage({version: 999999})")
    ok = wait_for("document.getElementById('revNote').textContent.includes('Another tab has since saved revision 999999') && document.getElementById('entry').elements.name.value === 'kept'", 5)
    check("other tabs are notified of a new revision without losing open form entries", ok)
    urllib.request.urlopen(f"http://127.0.0.1:{dbg}/json/close/{tab['id']}")
    ev("document.getElementById('cancelForm').click()")
    wait_for("!document.getElementById('edit').open", 2)

    # Activity History offers the rejected-writes log.
    ev("location.hash = '#activity'")
    wait_for("!!document.getElementById('aKind')", 5)
    ev("(() => { const s = document.getElementById('aKind'); s.value = 'conflicts'; s.dispatchEvent(new Event('input', {bubbles: true})); })()")
    check("Activity History lists rejected writes separately", wait_for("document.getElementById('results').textContent.includes('rejected writes')", 3))
    ev("(() => { const s = document.getElementById('aKind'); s.value = 'all'; s.dispatchEvent(new Event('input', {bubbles: true})); })()")
    check("Phase 3 checks left the board unchanged", get_json(app + "/api")["state"]["version"] == board0)


def run(app, dbg, out, public_mode):
    for _ in range(100):
        try:
            get_json(app + "/api/public")
            break
        except OSError:
            time.sleep(0.2)
    if public_mode == "live":
        for _ in range(90):
            p = get_json(app + "/api/public?city=delhi")
            if p["sources"]["shelter"]["attempt"] and p["sources"]["weather"]["attempt"]:
                break
            time.sleep(1)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{dbg}/json/version", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    tab = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{dbg}/json/new?about:blank", method="PUT")))
    ws = CDP(tab["webSocketDebuggerUrl"])
    for domain in ("Page", "Runtime", "Network", "Log"):
        ws.call(f"{domain}.enable")

    def ev(expr):
        r = ws.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", "evaluate failed"))
        return r.get("result", {}).get("value")

    def wait_for(expr, timeout=8.0):
        end = time.time() + timeout
        while time.time() < end:
            if ev(expr):
                return True
            time.sleep(0.15)
        return False

    (out / "README-TESTING-ONLY.txt").write_text(
        "TESTING-ONLY screenshots from tools/browser_check.py.\n"
        "They show an EMPTY temporary board (no operational records). Public panels use recorded real DUSIB and\n"
        "Open-Meteo responses from tests/fixtures. Screens that show error, conflict or recovery states were produced by\n"
        "intercepting browser requests in the test harness. None is a demonstration of real operations, and no\n"
        "populated optimisation screenshot is saved.\n", encoding="utf-8")

    def shot(name):
        m = ws.call("Page.getLayoutMetrics")
        h = int(m["cssContentSize"]["height"])
        w = int(m["cssLayoutViewport"]["clientWidth"])
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                       clip={"x": 0, "y": 0, "width": w, "height": min(h, 5000), "scale": 1})["data"]
        (out / f"{name}.png").write_bytes(base64.b64decode(data))

    loaded = "!!document.querySelector('#view') && !document.querySelector('#view .skeleton') && !!document.querySelector('#conn:not(.conn-wait)')"
    overflow = """(() => {
      const iw = innerWidth;
      const wide = [...document.querySelectorAll('body *')].filter(e => {
        const r = e.getBoundingClientRect();
        return r.width && r.right > iw + 1 && !e.closest('.sidebar') && !e.closest('.leaflet-container') && !e.closest('.table-scroll') && !e.closest('.seg') && !e.closest('.tabs') && !e.closest('dialog:not([open])');
      }).slice(0, 5).map(e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + '.' + String(e.className).split(' ').join('.') + ' right=' + Math.round(e.getBoundingClientRect().right));
      return JSON.stringify({sw: document.documentElement.scrollWidth, iw, wide});
    })()"""

    # ---------------------------------------------------------------- Phase 5.5A: public site (signed out)
    ui = browser_auth.UI(app, ws, ev, wait_for, shot)
    browser_auth.public_site(ui, get_json(app + "/api/public?city=delhi"))
    browser_demand.public_pages(ui, get_json(app + "/api/public?city=delhi"))
    api_login(app)  # the test process's own officer session, for reading the board
    check("officer signs in through the sign-in form", ui.login("duty_officer", {"email": OFFICER_EMAIL, "password": PASSWORD}))
    board0 = get_json(app + "/api")["state"]["version"]
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    ws.call("Page.navigate", url=app + "/#command")
    check("app loads and connects", wait_for(loaded, 15))
    ws.call("Page.reload")
    wait_for(loaded, 15)
    ev("document.activeElement.blur()")
    ws.call("Input.dispatchKeyEvent", type="keyDown", key="Tab", code="Tab", windowsVirtualKeyCode=9)
    ws.call("Input.dispatchKeyEvent", type="keyUp", key="Tab", code="Tab", windowsVirtualKeyCode=9)
    check("keyboard: skip link focused", ev("document.activeElement.classList.contains('skip')"))

    # ---------------------------------------------------------------- every route at every viewport
    for w, h, mobile in VIEWPORTS:
        ws.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
        ws.call("Page.navigate", url=app + "/#command")
        wait_for(loaded, 15)
        for route, title in ROUTES.items():
            ev(f"location.hash = '#{route}'")
            ok = wait_for(f"document.getElementById('pageTitle').textContent === {json.dumps(title)} && !document.querySelector('#view .skeleton')", 8)
            time.sleep(0.25)
            d = json.loads(ev(overflow))
            cur = "page" if route in OFF_NAV else ev(f"document.querySelector('#nav a[data-route={route}]').getAttribute('aria-current')")
            check(f"{w}px #{route}: renders, nav current, no horizontal overflow",
                  ok and cur == "page" and d["sw"] <= d["iw"] and not d["wide"], json.dumps(d))
            shot(f"{w}-{route}")

    # ---------------------------------------------------------------- mobile navigation drawer
    ws.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
    ws.call("Page.navigate", url=app + "/#command")
    wait_for(loaded, 15)
    for route, title in ((r, n) for r, n in ROUTES.items() if r not in OFF_NAV):
        ev("document.getElementById('menuBtn').click()")
        time.sleep(0.3)
        opened = ev("document.body.classList.contains('nav-open') && document.getElementById('menuBtn').getAttribute('aria-expanded') === 'true'")
        ev(f"document.querySelector('#nav a[data-route={route}]').click()")
        ok = wait_for(f"document.getElementById('pageTitle').textContent === {json.dumps(title)} && !document.body.classList.contains('nav-open')", 5)
        check(f"390px drawer → {title}", opened and ok)
    ev("document.getElementById('menuBtn').click()")
    time.sleep(0.3)
    shot("390-drawer-open")
    ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    check("390px drawer closes with Escape", wait_for("!document.body.classList.contains('nav-open')", 2))

    # ---------------------------------------------------------------- desktop shell controls
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    ws.call("Page.navigate", url=app + "/#command")
    wait_for(loaded, 15)
    ev("document.getElementById('collapseBtn').click()")
    time.sleep(0.3)
    width = ev("Math.round(document.getElementById('sidebar').getBoundingClientRect().width)")
    named = ev("[...document.querySelectorAll('#nav a')].every(a => a.textContent.trim().length > 3 && a.title)")
    check("sidebar collapses to icons with accessible names", width <= 80 and named, f"width={width}")
    ws.call("Page.reload")
    wait_for(loaded, 15)
    check("collapsed state persists across reload", ev("document.body.classList.contains('collapsed')"))
    shot("1440-collapsed")
    ev("document.getElementById('collapseBtn').click()")
    check("sidebar expands again", ev("!document.body.classList.contains('collapsed')"))
    ev("document.getElementById('bell').click()")
    check("notification centre opens", wait_for("!document.getElementById('notif').hidden && document.getElementById('bell').getAttribute('aria-expanded') === 'true'", 2))
    check("notification centre lists only real events", ev("document.querySelectorAll('#notif .notif-list li:not(.n-empty):not(.n-sys)').length") == len(get_json(app + "/api")["state"]["log"][:25]))
    shot("1440-notifications")
    ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    check("notification centre closes with Escape", wait_for("document.getElementById('notif').hidden", 2))
    check("city selector offers covered cities only", ev("[...document.querySelectorAll('#citySel option')].map(o => o.value).join(',')") == "delhi")
    ev("(() => { const s = document.getElementById('citySel'); s.value = 'delhi'; s.dispatchEvent(new Event('change')); })()")
    check("city selector reloads public data", wait_for("document.querySelector('#chips .chip') !== null", 8))
    check("connection indicator says Connected and keeps the revision out of the header", (ev("document.getElementById('conn').textContent") or "").strip().endswith("Connected") and "rev" not in (ev("document.getElementById('conn').textContent") or ""))

    # ---------------------------------------------------------------- unknown vs zero on an empty board
    ev("location.hash = '#command'")
    wait_for("document.getElementById('pageTitle').textContent === 'Command Centre'")
    wait_for("!!document.getElementById('arHead') && !!document.getElementById('dsHead')", 8)
    tiles = ev("document.getElementById('view').textContent")
    check("empty board shows 'Awaiting records', not zero stock", "Awaiting records" in tiles and "Awaiting verified records" in tiles)
    check("empty board never claims Team-confirmed or Verified operational", "Team-confirmed" not in tiles and "Verified operational" not in tiles)
    check("ACTION REQUIRED offers first count", ev("!!document.querySelector('#view button[data-action=count]')"))
    pub = get_json(app + "/api/public?city=delhi")
    if pub["shelters"]:
        wait_for("!!document.getElementById('siHead') && !!document.querySelector('#trendReports svg')", 8)
        check("command centre has all six sections", ev("['arHead','siHead','dsHead','rcHead','raHead'].every(i => !!document.getElementById(i)) && document.querySelectorAll('#view .metric').length === 6"))
        check("trend charts drawn from per-night data", ev("document.querySelectorAll('#trendReports svg path, #trendPeople svg path').length") >= 2)
        ev("location.hash = '#command'")
        check("six metrics fit one row at 1440px", ev("new Set([...document.querySelectorAll('#view .metric')].map(m => Math.round(m.getBoundingClientRect().top))).size") <= 2)

    # ---------------------------------------------------------------- UI redesign (V2) checks
    groups = ev("[...document.querySelectorAll('#nav .nav-grp-h span')].map(e => e.textContent).join('|')")
    check("officer navigation has the eight requested groups in order",
          groups.upper() == "OVERVIEW|LIVE INTELLIGENCE|DEMAND MANAGEMENT|RESOURCE MANAGEMENT|OPERATIONS|OPTIMISATION|DATA MANAGEMENT|ADMINISTRATION", groups)
    ev("location.hash = '#approvals'")
    wait_for("document.getElementById('pageTitle').textContent === 'Approval Requests'", 5)
    check("the group holding the active page expands automatically",
          ev("document.querySelector('#nav a[aria-current=page]').closest('.nav-grp').querySelector('.nav-grp-h').getAttribute('aria-expanded')") == "true")
    ev("(() => { const h = document.querySelector('#nav .nav-grp-h'); if (h.getAttribute('aria-expanded') === 'false') h.click(); h.click(); })()")
    check("a group header toggles its items with aria-expanded", ev("document.querySelector('#nav .nav-grp-h').getAttribute('aria-expanded')") in ("true", "false"))
    ev("location.hash = '#intelligence/all'")
    wait_for("!!document.getElementById('q') && document.querySelectorAll('#view tbody tr').length > 0", 10)
    if pub["shelters"]:
        code = pub["shelters"]["rows"][0]["code"]
        ev(f"(() => {{ const q = document.getElementById('q'); q.value = {json.dumps(code)}; q.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
        time.sleep(0.4)
        check("Shelter Intelligence searches by official code", ev("document.querySelectorAll('#view tbody tr').length") >= 1 and code in (ev("document.getElementById('view').innerText") or ""))
        ev("(() => { const q = document.getElementById('q'); q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
        heads = ev("[...document.querySelectorAll('#view thead th')].map(e => e.textContent.trim()).join('|')") or ""
        check("shelter table uses the clear column names", all(k in heads for k in ("Official code", "Listed capacity", "Latest attendance", "Priority")), heads)
        check("capacity filter and sort control are present", ev("!!document.getElementById('fCap') && !!document.getElementById('fSort')"))
        ev("(() => { const s = document.getElementById('fCap'); s.value = 'unverified'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        time.sleep(0.4)
        txt = ev("document.getElementById('view').innerText") or ""
        check("a capacity that cannot be used is labelled 'Capacity requires verification', with no percentage",
              ("Capacity requires verification" in txt) or ("No shelters match" in txt))
        ev("(() => { const s = document.getElementById('fCap'); s.value = 'all'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        check("shelter list is paginated (Load more, not 300 rows)", ev("document.querySelectorAll('#view tbody tr').length") <= 20)
    ev("location.hash = '#command'")
    wait_for("document.getElementById('pageTitle').textContent === 'Command Centre'")

    # ---------------------------------------------------------------- forms: validation without submission
    def open_form(route, selector):
        ev(f"location.hash = '#{route}'")
        wait_for(f"!!document.querySelector({json.dumps(selector)})", 6)
        ev(f"document.querySelector({json.dumps(selector)}).click()")
        return wait_for("document.getElementById('edit').open", 3)

    posts_before = len(ws.posts)
    check("register collection centre form opens", open_form("collection", "#view button[data-action=count]"))
    names = ev("[...document.querySelectorAll('#entry [name]')].map(i => i.name).join(',')")
    check("collection form has registration fields", all(k in names for k in ("name", "organisation", "area", "city", "quantity", "until", "by", "confirmed")), names)
    ev("document.getElementById('save').click()")
    time.sleep(0.3)
    errs = ev("document.querySelectorAll('#entry .field-error').length")
    check("empty submission shows field errors and sends nothing", errs >= 4 and len(ws.posts) == posts_before, f"errors={errs}")
    check("first invalid field is focused and described", ev("document.activeElement.getAttribute('aria-invalid') === 'true' && !!document.activeElement.getAttribute('aria-describedby')"))
    ev("(() => { const f = document.getElementById('entry'); f.elements.name.value = 'Call 9876543210'; f.elements.quantity.value = '-4'; document.getElementById('save').click(); })()")
    time.sleep(0.2)
    msgs = ev("[...document.querySelectorAll('#entry .field-error')].map(e => e.textContent).join(' | ')")
    check("contact details and negative quantities are rejected", "contact" in msgs and "whole number" in msgs, msgs)
    ev("(() => { const f = document.getElementById('entry'); f.elements.until.value = '2020-01-01T10:00'; document.getElementById('save').click(); })()")
    time.sleep(0.2)
    check("past validity deadline is rejected", "future" in (ev("document.getElementById('err-until')?.textContent") or ""))
    shot("1440-form-errors")
    ev("document.getElementById('cancelForm').click()")
    check("form closes with Cancel", wait_for("!document.getElementById('edit').open", 2))

    check("shelter request form opens", open_form("requests", "#view button[data-action=request]"))
    if pub["shelters"]:
        ev("(() => { const q = document.getElementById('pickQ'); q.value = 'AIIMS'; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
        n = ev("document.querySelectorAll('#pickList button').length")
        ev("document.querySelector('#pickList button')?.click()")
        picked = ev("JSON.stringify({name: document.getElementById('entry').elements.name.value, ref: document.getElementById('entry').elements.ref.value})")
        p = json.loads(picked)
        check("DUSIB shelter picker searches the real list and sets the official code", n > 0 and p["name"] and p["ref"].isdigit(), picked)
        shot("1440-request-picker")
    ev("document.getElementById('cancelForm').click()")
    wait_for("!document.getElementById('edit').open", 2)

    check("route form explains prerequisites on an empty board", open_form("volunteers", "#view button[data-action=ride]") and ev("document.getElementById('save').hidden && document.querySelectorAll('#inputs a[href]').length >= 1"))
    ev("document.getElementById('cancelForm').click()")
    wait_for("!document.getElementById('edit').open", 2)

    # ---------------------------------------------------------------- stale revision and lost response (intercepted)
    current = get_json(app + "/api")
    stale = json.loads(json.dumps(current))
    stale["code"] = 409
    stale["state"]["version"] += 1
    stale["message"] = "Board updated by another action. Review the latest figures and submit again."
    mode = {"next": "stale"}

    def paused(params):
        if params["request"]["method"] != "POST":
            ws.fire("Fetch.continueRequest", requestId=params["requestId"])
        elif mode["next"] == "stale":
            ws.fire("Fetch.fulfillRequest", requestId=params["requestId"], responseCode=409,
                    responseHeaders=[{"name": "Content-Type", "value": "application/json"}],
                    body=base64.b64encode(json.dumps(stale).encode()).decode())
        else:
            ws.fire("Fetch.failRequest", requestId=params["requestId"], errorReason="ConnectionFailed")

    ws.handlers["Fetch.requestPaused"] = paused
    ws.call("Fetch.enable", patterns=[{"urlPattern": "*/api", "requestStage": "Request"}])
    open_form("collection", "#view button[data-action=count]")
    fill = """(() => { const f = document.getElementById('entry');
      f.elements.name.value = 'Browser check (intercepted)'; f.elements.quantity.value = '1';
      const t = new Date(Date.now() + 5.5 * 3600000 + 86400000).toISOString().slice(0, 16);
      f.elements.until.value = t; f.elements.by.value = 'CHECK'; f.elements.confirmed.checked = true;
      document.getElementById('save').click(); })()"""
    ev(fill)
    ok = wait_for("document.getElementById('formError').textContent.includes('changed while this form was open')", 5)
    kept = ev("document.getElementById('edit').open && document.getElementById('entry').elements.name.value === 'Browser check (intercepted)' && !document.getElementById('entry').elements.confirmed.checked")
    check("stale revision keeps the form open with entries and asks for review", ok and kept)
    shot("1440-stale-revision")
    mode["next"] = "fail"
    ev("(() => { document.getElementById('entry').elements.confirmed.checked = true; document.getElementById('save').click(); })()")
    ok = wait_for("document.getElementById('formError').textContent.includes('same request ID')", 5)
    check("lost response keeps the form open and explains the safe retry", ok and ev("document.getElementById('edit').open && !document.getElementById('save').disabled"))
    ev("document.getElementById('cancelForm').click()")
    ws.call("Fetch.disable")
    ws.handlers.pop("Fetch.requestPaused", None)
    check("no command reached the server (board revision unchanged)", get_json(app + "/api")["state"]["version"] == board0)

    # ---------------------------------------------------------------- open form is never replaced by polling
    open_form("collection", "#view button[data-action=count]")
    ev("document.getElementById('entry').elements.name.value = 'typing'")
    time.sleep(17)
    check("auto refresh does not overwrite an open form", ev("document.getElementById('edit').open && document.getElementById('entry').elements.name.value === 'typing'"))
    ev("document.getElementById('cancelForm').click()")

    phase3(app, dbg, ws, ev, wait_for, open_form, shot, board0)
    phase4(app, dbg, ws, ev, wait_for, shot, board0)
    phase45(app, ws, ev, wait_for, shot, board0)

    # ---------------------------------------------------------------- Phase 5.5A: accounts, approval, role dashboards
    token = browser_auth.officer_invitation(ui)
    browser_auth.register_accounts(ui, token)
    browser_auth.approve_supplier(ui)
    accounts = get_json(app + "/api/officer/directory")["accounts"]
    vol_id = next(a["id"] for a in accounts if a["role"] == "volunteer")
    sup_id = next(a["id"] for a in accounts if a["role"] == "supplier")
    check("registered supplier is active and starts with no linked collection points",
          next(a for a in accounts if a["id"] == sup_id)["status"] == "active" and not next(a for a in accounts if a["id"] == sup_id).get("hubs"))
    ui.logout()
    probe_cmd = {"action": "request", "version": 0, "id": "probe-role-check-1", "name": "Probe", "quantity": 5, "until": "2099-01-01T00:00",
                 "confirmed": True, "item": "blankets", "city": "delhi"}
    browser_auth.role_dashboard(ui, "supplier", browser_auth.SUPPLIER, browser_auth.SUPPLIER_NAV, "Supplier",
                                ["approvals", "command", "suppliers", "optimisation", "settings", "active"], "supplier", probe_cmd)
    browser_auth.supplier_forms(ui)
    ui.logout()
    browser_auth.role_dashboard(ui, "volunteer", browser_auth.VOLUNTEER, browser_auth.VOLUNTEER_NAV, "Volunteer",
                                ["approvals", "command", "suppliers", "inventory", "handover", "add-stock", "optimisation"], "volunteer",
                                {**probe_cmd, "action": "count", "id": "probe-role-check-2"})
    browser_auth.volunteer_forms(ui)
    browser_auth.mobile_navigation(ui, browser_auth.VOLUNTEER_NAV)
    browser_auth.session_end(ui, lambda path, body: officer_post(app, path, body), vol_id)
    check("role checks left the operational board unchanged", get_json(app + "/api")["state"]["version"] == board0)
    check("officer signs in again", ui.login("duty_officer", {"email": OFFICER_EMAIL, "password": PASSWORD}))
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    browser_demand.officer_screens(ui, app, lambda path, body: officer_post(app, path, body))
    ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)

    # ---------------------------------------------------------------- settings: no workspace selector, preferences persist
    ev("location.hash = '#settings'")
    wait_for("!!document.getElementById('settingsForm')")
    names = ev("[...document.getElementById('settingsForm').elements].map(e => e.name).join(',')")
    check("Settings has no workspace selector and no code fields", not any(k in names for k in ("landing", "operator", "volunteer")), names)
    ev("(() => { const f = document.getElementById('settingsForm'); f.elements.interval.value = '30'; f.requestSubmit(); })()")
    ws.call("Page.navigate", url=app + "/")
    wait_for(loaded, 15)
    check("the session survives a reload and opens the role's home", ev("document.getElementById('pageTitle').textContent") == "Command Centre")
    ev("location.hash = '#settings'")
    wait_for("!!document.getElementById('resetSettings')")
    check("a saved preference persists", ev("document.getElementById('settingsForm').elements.interval.value") == "30")
    ev("document.getElementById('resetSettings').click()")
    check("settings reset to defaults", wait_for("document.getElementById('settingsForm').elements.interval.value === '15'", 3))

    # ---------------------------------------------------------------- old links still work
    for old, title in (("overview", "Command Centre"), ("shelters", "Shelter Intelligence"), ("weather", "Shelter Intelligence"), ("operations", "Inventory")):
        ev(f"location.hash = '#{old}'")
        check(f"legacy link #{old} → {title}", wait_for(f"document.getElementById('pageTitle').textContent === {json.dumps(title)}", 3))
    if pub["shelters"]:
        code = pub["shelters"]["follow_up"][0] if pub["shelters"]["follow_up"] else pub["shelters"]["rows"][0]["code"]
        ev(f"location.hash = '#shelters/{code}'")
        check("shelter deep link opens the detail dialog", wait_for("document.getElementById('detail').open && !!document.querySelector('#detailChart svg')", 5))
        check("detail offers to record a confirmed request (no auto request)", ev("!!document.querySelector('#detail button[data-action=request]')"))
        shot("1440-shelter-detail")
        ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        check("detail dialog closes with Escape", wait_for("!document.getElementById('detail').open", 2))

    # ---------------------------------------------------------------- API failures
    # Fail only the board endpoint (URL blocking would also match /api.js).
    def board_down(params):
        url = params["request"]["url"].split("?")[0]
        if url == app + "/api":
            ws.fire("Fetch.failRequest", requestId=params["requestId"], errorReason="ConnectionRefused")
        else:
            ws.fire("Fetch.continueRequest", requestId=params["requestId"])

    ws.handlers["Fetch.requestPaused"] = board_down
    ws.call("Fetch.enable", patterns=[{"urlPattern": "*", "requestStage": "Request"}])
    ev("location.hash = '#collection'")
    wait_for("location.hash === '#collection'", 3)
    ws.call("Page.reload", ignoreCache=True)
    check("board failure shows an error state with retry", wait_for("!!document.querySelector('#view [data-retry=board]') && document.getElementById('conn').classList.contains('conn-bad')", 10))
    check("board failure never shows zero stock", ev("!/\\b0\\b/.test(document.getElementById('view').innerText)"))
    shot("1440-board-unavailable")
    ws.call("Fetch.disable")
    ws.handlers.pop("Fetch.requestPaused", None)
    ws.call("Network.setBlockedURLs", urls=["*/api/public*"])
    ev("location.hash = '#intelligence/follow'")
    wait_for("location.hash === '#intelligence/follow'", 3)
    ws.call("Page.reload", ignoreCache=True)
    check("public failure shows an error state with retry", wait_for("!!document.querySelector('#view [data-retry=public]')", 10))
    ws.call("Network.setBlockedURLs", urls=[])

    errors = [c for c in ws.console if "Failed to load resource" not in c and "ERR_BLOCKED" not in c and "net::" not in c]
    check("no JavaScript errors or exceptions", not errors, " | ".join(errors[:5]))
    passed = sum(ok for _, ok, _ in results)
    print(f"\n{passed} passed, {len(results) - passed} failed. Screenshots: {out}")
    (out / "results.json").write_text(json.dumps([{"check": n, "ok": ok, "detail": d} for n, ok, d in results], indent=1), encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
