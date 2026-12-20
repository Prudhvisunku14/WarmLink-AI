"""Responsive-layout audit of every screen of every role, in headless Chrome or Edge.

    py -3.12 -X utf8 -B tools\\browser_responsive.py [--widths 1440,1024,768,390] [--out DIR] [--shots] [--browser PATH]

Starts its own Demo Mode server on a temporary folder (--offline, no map tiles, local SQLite: no AWS involved), signs in as the demonstration Duty Officer,
Supplier and Volunteer, opens every screen in each role's menu at each width, and fails when
  * the page scrolls sideways (document wider than the window), or
  * an element pokes out of the window without sitting inside its own scroll container (a `.table-scroll` or any overflow:auto/scroll box), or
  * the console reports an error or an uncaught exception.
Also checks that a malformed address hash (a stray "%") does not throw and falls back to a safe screen.
Everything is SIMULATED demonstration data.
"""

import argparse
import base64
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

import browser_auth  # noqa: E402
import browser_check as bc  # noqa: E402
from bc_common import check, get_json, results  # noqa: E402

FIND_OVERFLOW = r"""(() => {
  const iw = innerWidth, out = [];
  const scrolls = (el) => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') return true; } return false; };
  for (const el of document.querySelectorAll('#view *, header *, .statusbar *, main *')) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.right > iw + 1 && !scrolls(el)) {
      const cs = getComputedStyle(el); if (cs.position === 'fixed' || cs.visibility === 'hidden' || cs.display === 'none') continue;
      out.push((el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '')) + ' right=' + Math.round(r.right));
    }
  }
  return JSON.stringify({ sw: document.documentElement.scrollWidth, iw, bad: [...new Set(out)].slice(0, 6) });
})()"""


def credentials(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active" and m.group(1) not in out:
            out[m.group(1)] = {"email": m.group(3), "password": m.group(4), "code": m.group(5)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--widths", default="1440,1024,768,390")
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "warmlink-responsive"))
    ap.add_argument("--shots", action="store_true", help="save a screenshot of every screen that fails")
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in bc.BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="warmlink-resp-"))
    port, dbg = bc.free_port(), bc.free_port()
    app = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--demo-dir", str(work / "demo"), "--offline", "--no-feeds",
                               "--map-tiles", "none", "--port", str(port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200", "PYTHONUTF8": "1"})
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return run(app, dbg, out, work / "demo", [int(w) for w in args.widths.split(",")], args.shots)
    finally:
        for p in (chrome, server):
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def run(app, dbg, out, demo_dir, widths, shots):
    for _ in range(400):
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

    def shot(name):
        m = ws.call("Page.getLayoutMetrics")
        h, w = int(m["cssContentSize"]["height"]), int(m["cssLayoutViewport"]["clientWidth"])
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": w, "height": min(h, 3500), "scale": 1})["data"]
        (out / f"{name}.png").write_bytes(base64.b64decode(data))

    ui = browser_auth.UI(app, ws, ev, wait_for, shot)
    ev_install = "window.__errs = []; addEventListener('error', e => __errs.push(String(e.message))); addEventListener('unhandledrejection', e => __errs.push('rejection: ' + String(e.reason)));"
    failures = 0
    ui.viewport(1440, 900)
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden", 15)
    ev(ev_install)

    # a malformed hash must never throw
    for bad in ("#%", "#%E0%A4%A", "#inventory/%zz", "#login/%"):
        ev(f"location.hash = {json.dumps(bad)}")
        time.sleep(0.3)
        errs = ev("JSON.stringify(window.__errs || [])")
        check(f"signed out: malformed address {bad!r} does not throw", "URI" not in (errs or ""), errs)
    ev("window.__errs = []")

    for role in ("duty_officer", "supplier", "volunteer"):
        ev(ev_install)
        if not ui.login(role, creds[role]):
            check(f"{role} signs in", False)
            failures += 1
            continue
        ev(ev_install)
        links = json.loads(ev("JSON.stringify([...new Set([...document.querySelectorAll('#nav a')].map(a => a.getAttribute('href')))])"))
        print(f"-- {role}: {len(links)} screens x {len(widths)} widths")
        for bad in ("#%", "#dashboard/%E0%A4%A"):
            ev(f"location.hash = {json.dumps(bad)}")
            time.sleep(0.4)
            errs = ev("JSON.stringify(window.__errs || [])")
            check(f"{role}: malformed address {bad!r} falls back without throwing", "URI" not in (errs or "") and bool(ev("document.getElementById('view').innerText.length > 20")), errs)
            ev("window.__errs = []")
        for width in widths:
            ui.viewport(width, 900, mobile=width < 500)
            for href in links:
                ev(f"location.hash = {json.dumps(href)}")
                time.sleep(0.5)
                wait_for("document.getElementById('view').innerText.length > 10", 6)
                time.sleep(0.5)
                d = json.loads(ev(FIND_OVERFLOW))
                errs = ev("JSON.stringify(window.__errs || [])")
                ok = d["sw"] <= d["iw"] + 1 and not d["bad"] and errs == "[]"
                check(f"{role} {width}px {href}", ok, f"scrollWidth {d['sw']} > {d['iw']}; " + "; ".join(d["bad"]) + (f"; errors {errs}" if errs != "[]" else ""))
                if not ok:
                    failures += 1
                    if shots:
                        shot(f"{role}-{width}-{href.strip('#').replace('/', '_')}")
                ev("window.__errs = []")
                # every form this screen can open (buttons with data-action): each dialog must fit the window too
                actions = json.loads(ev("JSON.stringify([...new Set([...document.querySelectorAll('#view button[data-action]')].map(b => b.dataset.action))])") or "[]")
                for action in actions[:6]:
                    ev(f"(() => {{ const b = document.querySelector('#view button[data-action=\"{action}\"]'); if (b) b.click(); }})()")
                    if not wait_for("!!document.querySelector('dialog[open]')", 2.5):
                        continue
                    time.sleep(0.4)
                    d = json.loads(ev("""(() => { const dlg = document.querySelector('dialog[open]'); const r = dlg.getBoundingClientRect();
                        return JSON.stringify({sw: document.documentElement.scrollWidth, iw: innerWidth, dw: dlg.scrollWidth, dc: dlg.clientWidth, right: Math.round(r.right), left: Math.round(r.left)}); })()"""))
                    ok = d["sw"] <= d["iw"] + 1 and d["dw"] <= d["dc"] + 1 and d["right"] <= d["iw"] + 1 and d["left"] >= -1
                    check(f"{role} {width}px {href} form '{action}' fits", ok, json.dumps(d))
                    if not ok:
                        failures += 1
                        if shots:
                            shot(f"{role}-{width}-{href.strip('#').replace('/', '_')}-form-{action}")
                    ev("(() => { const d = document.querySelector('dialog[open]'); if (d) d.close(); })()")
                    time.sleep(0.2)
        ui.viewport(1440, 900)
        ui.logout()
        ev(ev_install)
    bad = sum(1 for r in results if not r[1])
    print(f"\nresponsive audit: {len(results) - bad} passed, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
