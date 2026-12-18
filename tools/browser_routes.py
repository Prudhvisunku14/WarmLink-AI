"""Phase 5B browser checks: Route Intelligence, the What-If Simulator and the volunteer's route view, at 390, 768, 1024, 1440 and 1920 px.

Starts its OWN server in demo mode on a temporary demo folder (never the user's live files, never the repository's demo/ folder),
with --map-tiles none so no map tile is requested from any outside service. Drives headless Chrome or Edge through the DevTools
protocol (stdlib only). Everything these checks exercise is SIMULATED data with ESTIMATED travel times: a pass says the interface
works against simulated operations. It is not a verification of road routes or of real-world operations.

usage:  py -3.12 -X utf8 -B tools\\browser_routes.py [--out DIR] [--browser PATH]
"""

import argparse
import base64
import json
import os
import shutil
import sqlite3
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
import browser_check as bc  # noqa: E402
import demo  # noqa: E402
from bc_common import check, get_json, results  # noqa: E402
from browser_demo import credentials  # noqa: E402

WIDTHS = ((390, 844, True), (768, 1024, True), (1024, 768, False), (1440, 900, False), (1920, 1080, False))


def all_credentials(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 7 and parts[1] == "active" and parts[3] == "password:":
            out[parts[6].casefold()] = {"email": parts[2], "password": parts[4], "code": parts[6]}
    return out


def run(app, dbg, out, demo_dir):
    for _ in range(300):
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
    by_code = all_credentials(demo_dir / "credentials.txt")
    stores = demo.Stores(demo.prepare(demo_dir))
    showcase = {r["state"]: r["code"] for r in stores.demand.meta_get("demo_showcase", [])}

    tab = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{dbg}/json/new?about:blank", method="PUT")))
    ws = bc.CDP(tab["webSocketDebuggerUrl"])
    for domain in ("Page", "Runtime", "Network", "Log"):
        ws.call(f"{domain}.enable")

    def ev(expr):
        r = ws.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", "evaluate failed"))
        return r.get("result", {}).get("value")

    def wait_for(expr, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            if ev(expr):
                return True
            time.sleep(0.15)
        return False

    def shot(name):
        ev("window.scrollTo(0, 0)")
        time.sleep(0.2)
        m = ws.call("Page.getLayoutMetrics")
        h, w = int(m["cssContentSize"]["height"]), int(m["cssLayoutViewport"]["clientWidth"])
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": w, "height": min(h, 4200), "scale": 1})["data"]
        (out / f"{name}.png").write_bytes(base64.b64decode(data))

    ui = browser_auth.UI(app, ws, ev, wait_for, shot)
    click = lambda sel: ev(f"document.querySelector({json.dumps(sel)}).click()")  # noqa: E731
    text = lambda sel: ev(f"(document.querySelector({json.dumps(sel)})?.innerText || '')")  # noqa: E731
    exists = lambda sel: ev(f"!!document.querySelector({json.dumps(sel)})")  # noqa: E731
    version = lambda: stores.store.get()["version"]  # noqa: E731

    ui.viewport(1440, 900)
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden", 15)
    ev("window.__errs = []; addEventListener('error', e => __errs.push(String(e.message))); addEventListener('unhandledrejection', e => __errs.push(String(e.reason)));")

    # ---------------------------------------------------------------- Duty Officer: Route Intelligence
    check("officer signs in", ui.login("duty_officer", creds["duty_officer"]))
    ev("document.querySelectorAll('#nav .nav-grp').forEach(g => g.classList.add('open'))")
    labels = ui.nav_labels()
    check("navigation has Route Intelligence in the Optimisation group", "Route Intelligence" in labels)
    check("navigation has the What-If Simulator", "What-If Simulator" in labels)
    start_version = version()
    ui.goto("#routeintel")
    check("Route Intelligence shows its seven headline figures", wait_for("document.querySelectorAll('#riMetrics .tile').length === 7", 30))
    check("the page says the times are from the simulation model", "Estimated travel time — simulation model" in text("#riProvider"))
    check("the page says no road-network routing has been run", "No road-network routing has been run" in text("#riProvider"))
    check("open pickups are listed", wait_for("document.querySelectorAll('#riList .ri-item').length > 0"))
    check("a pickup is selected and its recommendation table is drawn", wait_for("!!document.querySelector('#riTable table') && !document.getElementById('riTable').hidden", 20))
    check("a recommended volunteer is named with an explanation", "Recommended because this volunteer can carry the complete load" in text("#riSel"))
    check("T1 to T5 are shown", all(f"T{i} ·" in text("#riSel") for i in range(1, 6)))
    check("D1 and D2 are shown", "D1 to collection point" in text("#riSel") and "D2 to shelter" in text("#riSel"))
    check("alternatives and the withdrawal outcome are shown", "Alternatives" in text("#riSel") and "If the volunteer withdraws" in text("#riSel"))
    heads = (ev("[...document.querySelectorAll('#riTable thead th')].map(x => x.textContent.trim().toLowerCase()).join('|')") or "")
    check("the recommendation table has every required column", all(h in heads for h in ("volunteer", "vehicle", "capacity", "to supplier", "supplier to shelter", "total", "est. time", "margin", "available until", "free backups", "reason")), heads)
    check("the table separates individually eligible from assignable", "Individually eligible" in text("#riTable"))
    check("no confidence percentage is shown", "confidence" not in text("#riRoot").lower())
    check("route lines are drawn on the map", wait_for("document.querySelectorAll('#riMap path.rm-line').length >= 2", 10))
    check("every simulated route line is dashed", ev("[...document.querySelectorAll('#riMap path.rm-line')].every(p => (p.getAttribute('stroke-dasharray') || '').length > 0)"))
    check("the recommended route has its own colour", ev("document.querySelector('#riMap path.rm-recommended')?.getAttribute('stroke') === '#15803d'"))
    check("the legend explains the dashed lines", "Not a road route" in text("#riMap [data-rm-legend]"))
    check("the legend names start, collection point and shelter", all(x in text("#riMap [data-rm-legend]") for x in ("Starting point", "Collection point", "Shelter")))
    check("the map has fit, recentre, full screen and search controls", ev("['fit','recenter','full'].every(k => !!document.querySelector(`#riMap [data-rm=${k}]`)) && !!document.querySelector('#riMap [data-rm-search]')"))
    check("no tile is requested with --map-tiles none", ev("!document.querySelector('#riMap img.leaflet-tile')"))
    check("solver status lists five objectives", ev("document.querySelectorAll('#riSolver [data-ri-stage]').length") == 5)
    check("the last calculation time is shown", "Last calculated" in text("#riSolver"))
    check("rejection reasons are counted", ev("document.querySelectorAll('#riRejections .ri-bars li').length") > 0)
    check("the allocation comparison shows both plans", "Time windows and capacity only".lower() in text("#riComparison").lower() and "With distance, vehicle and journey time".lower() in text("#riComparison").lower())
    check("unassigned pickups are explained", exists("#riUnassigned"))
    click("[data-ri-crit]")
    check("geographical criticality is calculated on request", wait_for("!!document.querySelector('#riCrit table')", 25))
    click("[data-ri-compare]")
    check("the three allocation methods are compared on request", wait_for("document.querySelectorAll('#riCompare [data-ri-algo]').length === 3", 25))
    check("the comparison is labelled as simulated", "Simulated data" in text("#riCompare"))
    shot("1440-route-intelligence")

    ev("(() => { const s = document.querySelector('[data-ri-filter=priority]'); s.value = 'unplanned'; s.dispatchEvent(new Event('input', {bubbles: true})); })()")
    check("the priority filter narrows the list to pickups outside the plan", ev("[...document.querySelectorAll('#riList .ri-item')].every(x => !x.innerText.includes('✓ Planned'))"))
    ev("(() => { const s = document.querySelector('[data-ri-filter=priority]'); s.value = 'all'; s.dispatchEvent(new Event('input', {bubbles: true})); })()")
    second = ev("[...document.querySelectorAll('#riList .ri-item')][1]?.dataset.riPickup")
    if second:
        click(f'[data-ri-pickup="{second}"]')
        check("selecting another pickup loads its recommendations", wait_for(f"(document.querySelector('#riTable h2')?.textContent || '').includes({json.dumps(second)})", 15))

    ev("[...document.querySelectorAll('#riList .ri-item')].find(x => x.innerText.includes('Planned'))?.click()")
    wait_for("!!document.querySelector('#riSel [data-action=assign]')", 15)
    who = ev("document.querySelector('#riSel [data-ri-recommended]')?.dataset.riRecommended")
    click("#riSel [data-action=assign]")
    check("Assign opens the officer assignment form", wait_for("document.getElementById('edit').open", 5))
    check("the form is pre-filled with the recommended volunteer", (ev("document.querySelector('#entry [name=driver]')?.value") or "").casefold() == (who or "-").casefold())
    check("the form requires a reason", exists("#entry [name=reason]"))
    ev("document.getElementById('edit').close()")
    check("nothing on Route Intelligence changed the board", version() == start_version)

    ui.goto("#pickups")
    wait_for("document.getElementById('pageTitle').textContent.length > 0")
    time.sleep(0.8)
    check("Pickup Coordination offers the officer no Claim button", not ev("[...document.querySelectorAll('#view button')].some(b => b.textContent.trim() === 'Claim pickup')"))
    check("Pickup Coordination offers Assign volunteer", ev("[...document.querySelectorAll('#view button')].some(b => b.textContent.trim() === 'Assign volunteer')"))

    ui.goto("#demand")
    check("Demand Overview shows total outstanding, committed and remaining unallocated demand",
          wait_for("['Total outstanding demand', 'Committed demand', 'Remaining unallocated demand'].every(t => document.getElementById('view').innerText.includes(t))", 15))
    ui.goto("#opsmap")
    check("the operations map explains how volunteers are counted", wait_for("!!document.getElementById('omVolCounts')", 20))
    chips = text("#chips").lower()
    check("a cached or expired public source is not labelled as live", "live public" not in chips or not any(x in chips for x in ("cached", "expired", "offline")), chips)

    ui.goto("#demo")
    check("Demonstration Control lists twenty-six scenarios", wait_for("document.querySelectorAll('[data-demo-scn]').length === 26", 15))
    check("Demonstration Control lists the five volunteer states", wait_for("document.querySelectorAll('#demoShowcase [data-showcase]').length === 5", 10))
    check("no password is displayed on the page", not any(c["password"] in text("#view") for c in by_code.values()))

    # ---------------------------------------------------------------- Duty Officer: What-If Simulator
    ui.goto("#whatif")
    check("the simulator loads its scenario list", wait_for("document.querySelectorAll('#wiType option').length === 7", 15))
    check("the page is marked as hypothetical", "Hypothetical. This page changes nothing." in text("#wiRoot"))
    check("Compare Results is disabled until a simulation has run", ev("document.querySelector('[data-wi-compare]').disabled"))
    click("[data-wi-run]")
    check("Run Simulation produces a before and after table", wait_for("document.querySelectorAll('.wi-table [data-wi-metric]').length === 8", 60))
    click("[data-wi-compare]")
    check("Compare Results shows both plans side by side", wait_for("!!document.querySelector('.wi-before') && !!document.querySelector('.wi-after')", 10))
    check("both plans are drawn on a map", wait_for("document.querySelectorAll('.wi-before .leaflet-container, .wi-after .leaflet-container').length === 2", 10))
    time.sleep(0.8)
    shot("1440-what-if")
    click("[data-wi-reset]")
    check("Reset Simulation clears the result", wait_for("!document.querySelector('.wi-table') && document.getElementById('wiOut').innerText.includes('No simulation has been run')", 8))
    for kind in ("supplier_stock", "demand_increase", "deadline_shorter", "supplier_unavailable", "route_unavailable", "backup_available"):
        wait_for("!!document.getElementById('wiType')", 8)
        ev(f"(() => {{ const s = document.getElementById('wiType'); s.value = {json.dumps(kind)}; s.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
        if kind == "deadline_shorter":
            ev("(() => { const i = document.getElementById('wi-minutes'); i.value = '15'; i.dispatchEvent(new Event('input', {bubbles: true})); })()")
        click("[data-wi-run]")
        check(f"scenario {kind.replace('_', ' ')} runs from the form", wait_for(f"document.querySelector('[data-wi-type-ran]')?.dataset.wiTypeRan === {json.dumps(kind)}", 60), text("#wiForm .inline-err"))
    check("seven simulations later the board is unchanged", version() == start_version)

    # ---------------------------------------------------------------- officer pages at five widths
    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        ui.goto("#routeintel")
        wait_for("!!document.querySelector('#riTable table')", 30)
        time.sleep(0.6)
        ok, d = ui.overflow_ok()
        check(f"Route Intelligence has no horizontal page overflow at {w}px", ok, json.dumps(d))
        check(f"Route Intelligence map is visible at {w}px", ev("document.querySelector('#riMap .rm-map')?.getBoundingClientRect().height > 250"))
        if w == 390:
            shot("390-route-intelligence")
            check("on a phone the recommendation table becomes cards", ev("getComputedStyle(document.querySelector('.ri-table thead')).display === 'none'"))
            check("on a phone the map controls are at least 40px high", ev("[...document.querySelectorAll('#riMap [data-rm]')].every(b => b.getBoundingClientRect().height >= 40)"))
        ui.goto("#whatif")
        wait_for("!!document.getElementById('wiType')", 15)
        time.sleep(0.4)
        ok, d = ui.overflow_ok()
        check(f"What-If Simulator has no horizontal page overflow at {w}px", ok, json.dumps(d))
    ui.viewport(1440, 900)
    check("no JavaScript errors on the officer pages", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
    ui.logout()

    # ---------------------------------------------------------------- supplier: no access
    check("supplier signs in", ui.login("supplier", creds["supplier"]))
    for page in ("routeintel", "whatif"):
        ui.goto(f"#{page}")
        check(f"a supplier opening #{page} gets Access denied", wait_for("document.getElementById('pageTitle').textContent === 'Access denied'", 6))
    for path in ("/api/routes/intelligence", "/api/routes/mine"):
        check(f"the server refuses a supplier {path}", ev(f"fetch({json.dumps(path)}).then(r => r.status)") == 403)
    ui.logout()

    # ---------------------------------------------------------------- volunteer with eligible pickups
    check("volunteer with eligible pickups signs in", ui.login("volunteer", by_code[showcase["eligible"].casefold()]))
    ui.goto("#pickups")
    check("eligible pickup cards are shown", wait_for("document.querySelectorAll('.dl-card.pickup').length > 0", 15))
    check("cards carry an estimate and an explanation", wait_for("document.querySelectorAll('.dl-card.pickup .vr-est').length > 0", 15))
    body = text("#view")
    check("the estimate is labelled as a simulation", "Estimated travel time — simulation model" in body)
    check("a claimable card offers Claim pickup", ev("[...document.querySelectorAll('.dl-card.pickup [data-v=claim]')].some(b => !b.disabled)"))
    hub_names = [h["name"] for h in stores.store.get()["hubs"].values()]
    check("no collection point is named before a claim", not any(n in body for n in hub_names))
    check("no route map is shown before a claim", not exists("#view .rm"))
    for page in ("routeintel", "whatif"):
        ui.goto(f"#{page}")
        check(f"a volunteer opening #{page} gets Access denied", wait_for("document.getElementById('pageTitle').textContent === 'Access denied'", 6))
    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        ui.goto("#pickups")
        wait_for("document.querySelectorAll('.dl-card.pickup .vr-est').length > 0", 15)
        time.sleep(0.4)
        ok, d = ui.overflow_ok()
        check(f"Available Pickups has no horizontal page overflow at {w}px", ok, json.dumps(d))
        if w == 390:
            shot("390-volunteer-pickups")
    ui.viewport(1440, 900)
    ui.logout()

    # ---------------------------------------------------------------- volunteer mid-delivery
    check("volunteer with a delivery in progress signs in", ui.login("volunteer", by_code[showcase["active"].casefold()]))
    ui.goto("#active")
    check("the six-step timeline is shown", wait_for("document.querySelectorAll('#view .vr-steps [data-vr-step]').length === 6", 20))
    check("the steps are the specified ones, in order", ev("[...document.querySelectorAll('#view .vr-steps [data-vr-step]')].map(x => x.dataset.vrStep).join()") == "confirmed,awaiting,collected,transit,reported,verified")
    check("receipt verification is a separate, later step", "A Duty Officer verifies the shelter receipt separately" in text("#view"))
    check("the volunteer is told there is no position tracking", "WarmLink does not track your position" in text("#view"))
    check("the route map of their own delivery is drawn", wait_for("!!document.querySelector('#vrMap .leaflet-container') && document.querySelectorAll('#vrMap path.rm-line').length > 0", 15))
    check("the route card gives distances", "km" in text("#vrRoute"))
    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        ui.goto("#active")
        wait_for("document.querySelectorAll('#view .vr-steps [data-vr-step]').length === 6", 15)
        time.sleep(0.5)
        ok, d = ui.overflow_ok()
        check(f"Active Delivery has no horizontal page overflow at {w}px", ok, json.dumps(d))
        if w == 390:
            shot("390-volunteer-active")
    ui.viewport(1440, 900)
    check("no JavaScript errors in any role", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "warmlink-browser-routes"))
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in bc.BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="warmlink-routes-check-"))
    demo_dir = work / "demo"
    port = bc.free_port()
    server = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--demo-dir", str(demo_dir), "--offline", "--map-tiles", "none", "--port", str(port)],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200"})
    dbg = bc.free_port()
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        run(f"http://127.0.0.1:{port}", dbg, out, demo_dir)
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
    passed = sum(1 for r in results if (r[1] if isinstance(r, (tuple, list)) else r.get("ok")))
    print(f"\n{passed}/{len(results)} browser checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
