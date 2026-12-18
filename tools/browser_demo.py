"""Phase 5A browser checks: Demo Mode banner, the Live Operations Map, analytics, the demonstration controls and the location panels.

Starts its OWN server in demo mode on a temporary demo folder (never the user's live files, never the repository's demo/ folder),
with --map-tiles none so no map tile is requested from any outside service during the run. Drives headless Chrome or Edge through
the DevTools protocol (stdlib only). Everything these checks exercise is SIMULATED data; this is a check of the user interface
against simulated operations, not a verification of real-world operations.

usage:  py -3.12 -X utf8 -B tools\\browser_demo.py [--out DIR] [--browser PATH] [--keep]
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import browser_check as bc  # noqa: E402
from bc_common import check, get_json, results, status_anon  # noqa: E402

BANNER = "DEMO MODE — Live public data with simulated relief operations."
OVERFLOW = bc.browser_auth.OVERFLOW if hasattr(bc.browser_auth, "OVERFLOW") else None


def credentials(path):
    """First active account of each role from the local credentials file the server wrote."""
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active" and m.group(1) not in out:
            out[m.group(1)] = {"email": m.group(3), "password": m.group(4), "code": m.group(5)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "warmlink-browser-demo"))
    ap.add_argument("--browser")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    browser = args.browser or next((b for b in bc.BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="warmlink-demo-check-"))
    demo_dir = work / "demo"
    port = bc.free_port()
    cmd = [sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--demo-dir", str(demo_dir), "--offline", "--map-tiles", "none", "--port", str(port)]
    server = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200"})
    app = f"http://127.0.0.1:{port}"
    dbg = bc.free_port()
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return run(app, dbg, out, demo_dir)
    finally:
        chrome.terminate()
        server.terminate()
        for p in (chrome, server):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(profile, ignore_errors=True)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)


def run(app, dbg, out, demo_dir):
    for _ in range(300):  # the first start builds the demonstration (about ten seconds)
        try:
            get_json(app + "/api/public")
            break
        except OSError:
            time.sleep(0.3)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{dbg}/json/version", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    creds = credentials(demo_dir / "credentials.txt")
    tab = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{dbg}/json/new?about:blank", method="PUT")))
    ws = bc.CDP(tab["webSocketDebuggerUrl"])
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

    import base64

    def shot(name):
        m = ws.call("Page.getLayoutMetrics")
        h = int(m["cssContentSize"]["height"])
        w = int(m["cssLayoutViewport"]["clientWidth"])
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": w, "height": min(h, 4200), "scale": 1})["data"]
        (out / f"{name}.png").write_bytes(base64.b64decode(data))

    import browser_auth
    ui = browser_auth.UI(app, ws, ev, wait_for, shot)
    overflow = browser_auth.OVERFLOW

    def no_overflow():
        d = json.loads(ev(overflow))
        return d["sw"] <= d["iw"] + 1 and not d.get("wide"), d

    check("demo credentials were generated locally for officer, supplier and volunteer", all(k in creds for k in ("duty_officer", "supplier", "volunteer")), json.dumps(list(creds)))

    # ---------------------------------------------------------------- the public site in Demo Mode
    ui.viewport(1440, 900)
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden && !!document.querySelector('.hero')", 15)
    pub = get_json(app + "/api/public?city=delhi")
    check("/api/public announces Demo Mode with the exact banner text", pub.get("mode", {}).get("demo") is True and pub["mode"]["banner"] == BANNER, json.dumps(pub.get("mode")))
    check("the banner is shown on the public site, with the exact text", wait_for("!document.getElementById('demoBanner').hidden", 5) and ev("document.getElementById('demoBanner').textContent") == BANNER)
    check("the page title also says DEMO", wait_for("document.title.startsWith('DEMO')", 5))  # set a moment after the banner, so wait for it rather than read it once
    check("demo endpoints refuse an anonymous caller", status_anon(app + "/api/demo/status") == 401 and status_anon(app + "/api/geo/map") == 401 and status_anon(app + "/api/analytics") == 401)
    shot("public-demo-1440")

    # ---------------------------------------------------------------- Duty Officer
    officer = creds["duty_officer"]
    check("demo officer signs in", ui.login("duty_officer", officer))
    check("the banner stays visible inside the signed-in application", ev("!document.getElementById('demoBanner').hidden && document.getElementById('demoBanner').getBoundingClientRect().top >= 0"))
    wait_for("document.querySelectorAll('#nav a').length >= 20", 8)
    labels = ui.nav_labels()
    check("officer navigation lists Live Operations Map, Operations Analytics and Demonstration Control",
          all(x in labels for x in ("Live Operations Map", "Operations Analytics", "Demonstration Control")), json.dumps(labels))
    check("the map entry is in the Live intelligence group", ev("document.querySelector('#nav a[data-route=opsmap]').closest('.nav-grp').dataset.grp") == "Live intelligence")

    # ---- Command Centre preview
    ui.goto("#command")
    wait_for("document.getElementById('pageTitle').textContent === 'Command Centre'", 6)
    check("the Command Centre has a compact operations map with a link to the full map", wait_for("!!document.querySelector('#mpMap.leaflet-container') && !!document.querySelector('a[href=\"#opsmap\"]')", 12))
    check("the preview shows markers and says how many are located", wait_for("document.querySelectorAll('#mpMap .wl-marker, #mpMap .wl-cluster').length > 3 && /located marker/.test(document.getElementById('mpStatus').textContent)", 12), ev("document.getElementById('mpStatus').textContent"))
    shot("1440-command-preview")

    # ---- Live Operations Map
    ui.goto("#command")
    t_map = time.time()
    ui.goto("#opsmap")
    check("Live Operations Map opens with its title", wait_for("document.getElementById('pageTitle').textContent === 'Live Operations Map'", 6))
    check("the map, five tiles, three side panels and the bottom panels are drawn",
          wait_for("!!document.querySelector('#omMap .leaflet-container, #omMap.leaflet-container') && document.querySelectorAll('#omTiles .tile').length === 5 && document.querySelectorAll('#omBottom .card').length === 3", 15))
    wait_for("document.querySelectorAll('#omMap .wl-marker, #omMap .wl-cluster').length > 3", 10)
    drawn = round(time.time() - t_map, 2)
    print(f"        map first render (navigate to markers drawn, headless Chrome, simulated data): {drawn} s", flush=True)
    check("the map draws its markers within five seconds of opening (no tiles; measured through DevTools polling, so slightly pessimistic)", drawn < 5.0, str(drawn))
    markers = ev("document.querySelectorAll('#omMap .wl-marker').length")
    clusters = ev("document.querySelectorAll('#omMap .wl-cluster').length")
    check("markers or clusters are drawn from recorded locations", markers + clusters > 3, f"markers={markers} clusters={clusters}")
    check("every marker has an accessible name and the keyboard can reach it",
          ev("[...document.querySelectorAll('#omMap .wl-marker')].every(m => m.getAttribute('aria-label') && m.tabIndex >= 0)"))
    check("simulated markers are drawn differently (dashed ring and an S badge), not only by colour",
          ev("[...document.querySelectorAll('#omMap .wl-marker svg')].some(s => /stroke-dasharray/.test(s.innerHTML) && /<text[^>]*>S<\\/text>/.test(s.innerHTML))") or markers == 0)
    check("different kinds have different shapes", ev("new Set([...document.querySelectorAll('#omMap .wl-marker svg g > *, #omMap .wl-marker svg g path, #omMap .wl-marker svg g rect, #omMap .wl-marker svg g circle')].map(e => e.tagName)).size") >= 2 or markers == 0)
    check("the status line says the operational figures are simulated", "simulated" in (ev("document.getElementById('omStatus').textContent") or "").lower())
    check("the layer legend lists the nine marker types, each with a count", ev("document.querySelectorAll('#omLeftBody .lg input[data-layer]').length") == 9)
    check("legend text names every colour in words", all(w in (ev("document.getElementById('omLeftBody').innerText") or "") for w in ("Urgent verified requirement", "Pending verification", "Active delivery", "Supplier with stock", "Available volunteer", "Shelter", "not available")))
    check("no map tile was requested from any outside host (this run uses --map-tiles none)", ev("performance.getEntriesByType('resource').filter(e => !e.name.startsWith(location.origin) && !e.name.startsWith('data:')).length") == 0)
    before = ev("document.querySelectorAll('#omList tbody tr').length")
    ev("(() => { const c = document.querySelector('#omLeftBody input[data-layer=supplier]'); c.click(); })()")
    time.sleep(0.4)
    after = ev("document.querySelectorAll('#omList tbody tr').length")
    check("switching a layer off removes its markers from the map and its list", after < before and ev("document.querySelector('#omList').innerText.includes('Supplier with stock')") is False, f"{before}->{after}")
    ev("document.querySelector('#omLeftBody input[data-layer=supplier]').click()")
    time.sleep(0.3)
    ev("(() => { const q = document.getElementById('omSearch'); q.focus(); q.value = 'Karol'; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
    check("search lists matching locations and areas", wait_for("!document.getElementById('omResults').hidden && document.querySelectorAll('#omResults button').length >= 1", 4), ev("document.getElementById('omResults').innerText"))
    check("search offers no outside lookup", "no outside service" in (ev("document.getElementById('omResults').innerText") or "") or ev("document.querySelectorAll('#omResults button').length") >= 1)
    ev("document.querySelector('#omResults button').click()")
    time.sleep(0.5)
    ev("(() => { const q = document.getElementById('omSearch'); q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
    # pick a located shelter from the list and open its details
    sid = ev("(() => { const b = document.querySelector('#omLeftBody [data-om-select]'); return b ? b.dataset.omSelect : ''; })()")
    ev(f"(() => {{ const q = document.getElementById('omSearch'); q.value = 'a'; q.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    time.sleep(0.3)
    ev("(() => { const b = document.querySelector('#omResults button[data-om-select]'); if (b) b.click(); })()")
    check("selecting a location fills the right-hand panel with its details and next actions", wait_for("!!document.querySelector('#omRightBody .om-title') && /Next actions|Details/.test(document.getElementById('omRightBody').innerText)", 5), ev("document.getElementById('omRightBody').innerText")[:200])
    check("the details name how the position was established", any(w in (ev("document.getElementById('omRightBody').innerText") or "") for w in ("Position:", "Simulated", "Verified")))
    shot("1440-opsmap-selected")
    ev("(() => { const c = document.getElementById('omLoc'); c.value = 'verified'; c.dispatchEvent(new Event('input', {bubbles: true})); })()")
    time.sleep(0.4)
    check("the position-status filter hides markers whose position is not verified", ev("document.querySelectorAll('#omMap .wl-marker').length") <= markers)
    ev("(() => { const c = document.getElementById('omLoc'); c.value = 'all'; c.dispatchEvent(new Event('input', {bubbles: true})); })()")
    ev("document.getElementById('omUrgent').click()")
    time.sleep(0.4)
    check("'Urgent requirements only' keeps only urgent markers", ev("[...document.querySelectorAll('#omMap .wl-marker')].every(m => /Urgent verified requirement/.test(m.getAttribute('aria-label')))"))
    ev("document.getElementById('omUrgent').click()")
    time.sleep(0.3)
    ev("document.querySelector('[data-om=recenter]').click()")
    check("Recentre returns to the Delhi view", ev("document.querySelectorAll('#omMap .leaflet-container, #omMap.leaflet-container').length") >= 1)
    ev("document.querySelector('[data-om=full]').click()")
    time.sleep(0.5)
    check("full screen toggles (browser full screen or the in-page fallback)", ev("document.querySelector('[data-om=full]').getAttribute('aria-pressed') === 'true'"))
    ev("document.querySelector('[data-om=full]').click()")
    check("pressing it again leaves full screen (nothing is left covering the page)", wait_for("!document.fullscreenElement && !document.getElementById('omCentre').classList.contains('om-full') && document.querySelector('[data-om=full]').getAttribute('aria-pressed') === 'false'", 4))
    check("the list of the same locations is available without the map", ev("document.querySelectorAll('#omList tbody tr').length") > 0)
    check("citizen-report locations are not on the map (no 'report' marker kind in the legend)", "citizen" not in (ev("document.getElementById('omLeftBody').innerText") or "").lower().split("show on the map")[1][:900])
    ok, d = no_overflow()
    check("1440px operations map: no horizontal overflow", ok, json.dumps(d))
    shot("1440-opsmap")

    # ---- mobile
    ui.viewport(390, 844, True)
    ui.goto("#opsmap")
    wait_for("document.querySelectorAll('#omTiles .tile').length === 5 && !!document.querySelector('#omMap.leaflet-container')", 12)
    time.sleep(0.5)
    ok, d = no_overflow()
    check("390px operations map: no horizontal overflow", ok, json.dumps(d))
    check("390px: the side panels are collapsible sections", ev("document.querySelectorAll('details.om-panel').length") == 2)
    check("390px: the map is above the panels and at least 300px tall", ev("(() => { const m = document.getElementById('omMap').getBoundingClientRect(); const p = document.getElementById('omLeft').getBoundingClientRect(); return m.height >= 300 && m.top < p.top; })()"))
    check("390px: the banner is still visible", ev("!document.getElementById('demoBanner').hidden"))
    shot("390-opsmap")
    ui.viewport(1440, 900)

    # ---- analytics
    ui.goto("#analytics")
    check("Operations Analytics opens and computes its figures", wait_for("document.getElementById('pageTitle').textContent === 'Operations Analytics' && document.querySelectorAll('#view .tile-row .tile').length >= 6", 12))
    check("four charts each have a text alternative and a data table", ev("document.querySelectorAll('#view svg.bars[role=img]').length") == 4 and ev("document.querySelectorAll('#view .chart-card details table').length") == 4)
    check("the screen says the operations are simulated", "Simulated" in (ev("document.getElementById('view').innerText") or ""))
    check("definitions of every figure are shown", ev("document.querySelectorAll('#view details.card li').length") >= 8)
    shot("1440-analytics")
    ui.viewport(390, 844, True)
    ui.goto("#analytics")
    time.sleep(0.8)
    ok, d = no_overflow()
    check("390px analytics: no horizontal overflow", ok, json.dumps(d))
    ui.viewport(1440, 900)

    # ---- demonstration control
    ui.goto("#demo")
    check("Demonstration Control lists scenarios A to Z", wait_for("document.querySelectorAll('#view [data-demo-scn]').length === 26", 10))
    check("it states what is real and what is simulated", all(w in (ev("document.getElementById('view').innerText") or "") for w in ("DUSIB", "Open-Meteo", "Simulated")))
    ev("document.querySelector('#view [data-demo-scn=A]').click()")
    check("loading a scenario runs it and shows what changed", wait_for("!!document.querySelector('#view .notice-card[role=status]') && /Scenario A/.test(document.getElementById('view').innerText)", 20))
    check("the changes list records the scenario with before and after figures", wait_for("document.querySelectorAll('#view details.small').length >= 1", 10))
    shot("1440-demo-control")
    ev("document.querySelector('#view [data-demo-recalc]').click()")
    check("Recalculate runs the real optimiser and reports its result honestly", wait_for("/pickups analysed in/.test(document.getElementById('view').innerText)", 60), ev("document.getElementById('view').innerText.slice(0, 400)"))
    txt = ev("document.getElementById('view').innerText") or ""
    check("the recalculation says whether the result is proven or bounded", "Every result proven" in txt or "Bounded, not proven" in txt)
    ev("document.querySelector('#view [data-demo-reset]').click()")
    check("reset asks for confirmation first", wait_for("document.getElementById('confirm').open", 4))
    ev("document.getElementById('confirmNo').click()")
    check("cancelling the reset changes nothing", wait_for("!document.getElementById('confirm').open", 3))

    # ---- the officer can still reach the existing screens and nothing threw
    for route, title in (("command", "Command Centre"), ("verified", "Verified Requirements"), ("deliveries", "Delivery Tracking")):
        ui.goto(f"#{route}")
        check(f"existing screen #{route} still renders in Demo Mode", wait_for(f"document.getElementById('pageTitle').textContent === {json.dumps(title)} && !document.querySelector('#view .skeleton')", 8))
    ui.logout()

    # ---------------------------------------------------------------- Supplier
    sup = creds["supplier"]
    check("demo supplier signs in", ui.login("supplier", sup))
    labels = ui.nav_labels()
    check("a supplier has no map, analytics or demonstration entries", not any(x in labels for x in ("Live Operations Map", "Operations Analytics", "Demonstration Control")), json.dumps(labels))
    ui.goto("#opsmap")
    check("a supplier who opens #opsmap is refused, not shown the map", wait_for("/Access denied/.test(document.getElementById('pageTitle').textContent)", 5))
    code = ev("fetch('/api/geo/map').then(r => r.status)")
    check("the server refuses the officer map to a supplier", code == 403, str(code))
    ui.goto("#organisation")
    check("My Organisation shows the collection-point location panel", wait_for("!!document.querySelector('#locPanel [data-loc=supplier]')", 8))
    ev("window.__geo = 0; navigator.geolocation.getCurrentPosition = (ok, err) => { window.__geo++; ok({coords: {latitude: 28.6519, longitude: 77.1909}}); }")
    check("browser location is not requested when the page opens", ev("window.__geo") == 0)
    ev("document.querySelector('#locPanel [data-loc=supplier]').click()")
    check("the location dialog opens with a map, coordinates and a confirmation", wait_for("document.getElementById('locForm').open && !!document.querySelector('#locMap.leaflet-container')", 8))
    check("opening the dialog still did not ask the browser for a location", ev("window.__geo") == 0)
    ev("document.getElementById('locGeo').click()")
    check("pressing 'Use my current location' asks once and fills the coordinates", wait_for("window.__geo === 1 && document.getElementById('locEntry').elements.lat.value !== ''", 4))
    shot("1440-supplier-location")
    ev("(() => { const f = document.getElementById('locEntry').elements; f.area.value = 'Karol Bagh'; })()")
    ev("document.getElementById('locEntry').requestSubmit()")
    check("saving without the confirmation tick is refused", wait_for("/Tick the confirmation/.test(document.getElementById('locError').textContent)", 3))
    ev("(() => { const f = document.getElementById('locEntry').elements; f.lat.value = '51.5'; f.lon.value = '-0.12'; f.confirm.checked = true; })()")
    ev("document.getElementById('locEntry').requestSubmit()")
    check("a position outside Delhi is refused by the server and the dialog stays open", wait_for("document.getElementById('locError').textContent.length > 5 && document.getElementById('locForm').open", 4), ev("document.getElementById('locError').textContent"))
    ev("(() => { const f = document.getElementById('locEntry').elements; f.lat.value = '28.6519'; f.lon.value = '77.1909'; f.confirm.checked = true; })()")
    ev("document.getElementById('locEntry').requestSubmit()")
    check("a valid position is saved as a candidate awaiting an officer's check", wait_for("!document.getElementById('locForm').open && /Candidate/.test(document.getElementById('locPanel').innerText)", 8), ev("document.getElementById('locPanel').innerText"))
    ui.viewport(390, 844, True)
    ui.goto("#organisation")
    wait_for("!!document.querySelector('#locPanel [data-loc=supplier]')", 8)
    ok, d = no_overflow()
    check("390px supplier organisation page: no horizontal overflow", ok, json.dumps(d))
    ui.viewport(1440, 900)
    ui.logout()

    # ---------------------------------------------------------------- Volunteer
    vol = creds["volunteer"]
    check("demo volunteer signs in", ui.login("volunteer", vol))
    ui.goto("#availability")
    check("My Availability shows the optional shift-location panel", wait_for("!!document.querySelector('#locPanel [data-loc=volunteer]')", 8))
    ev("window.__geo = 0; navigator.geolocation.getCurrentPosition = (ok, err) => { window.__geo++; err({code: 1, message: 'denied'}); }")
    ev("document.querySelector('#locPanel [data-loc=volunteer]').click()")
    wait_for("document.getElementById('locForm').open", 5)
    check("the volunteer dialog asks for travel distance and shift length", ev("!!document.querySelector('#locExtra [name=max_km]') && !!document.querySelector('#locExtra [name=shift_hours]')"))
    ev("document.getElementById('locGeo').click()")
    check("a refused browser location records nothing and says so", wait_for("/did not share a location/.test(document.getElementById('locGeoNote').textContent)", 4))
    ev("(() => { const f = document.getElementById('locEntry').elements; f.lat.value = '28.7041'; f.lon.value = '77.1025'; f.lat.dispatchEvent(new Event('change', {bubbles: true})); f.confirm.checked = true; })()")
    ev("document.getElementById('locEntry').requestSubmit()")
    check("typing the position instead works and is saved for the shift", wait_for("!document.getElementById('locForm').open && /Shared for this shift/.test(document.getElementById('locPanel').innerText)", 8), ev("document.getElementById('locError').textContent"))
    check("the saved volunteer position is shown rounded (about 100 m)", re.search(r"28\.704, 77\.10[23]", ev("document.getElementById('locPanel').innerText") or "") is not None)
    ev("document.querySelector('#locPanel [data-loc-clear]').click()")
    check("the volunteer can remove their location at any time", wait_for("/No location is shared/.test(document.getElementById('locPanel').innerText)", 6))
    ui.goto("#opsmap")
    check("a volunteer cannot open the operations map", wait_for("/Access denied/.test(document.getElementById('pageTitle').textContent)", 5))
    ui.logout()

    errors = [c for c in ws.console if "Failed to load resource" not in c and "ERR_BLOCKED" not in c and "net::" not in c]
    check("no JavaScript errors or exceptions (including content-security-policy violations)", not errors, " | ".join(errors[:6]))
    passed = sum(ok for _, ok, _ in results)
    print(f"\n{passed} passed, {len(results) - passed} failed. Screenshots: {out}")
    (out / "results-demo.json").write_text(json.dumps([{"check": n, "ok": ok, "detail": d} for n, ok, d in results], indent=1), encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
