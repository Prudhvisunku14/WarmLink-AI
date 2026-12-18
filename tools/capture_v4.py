"""Capture the Phase 5A screenshots into UI_Audit_V4_Screenshots/ and write UI_Audit_V4.zip.

These screenshots show DEMO MODE: a server started with --demo on a TEMPORARY demonstration folder (deleted afterwards). Shelter
names and codes are the real DUSIB ones (built-in snapshot, --offline); every supplier, volunteer, requirement, pickup and delivery
shown is SIMULATED. The Demo Mode banner is visible in every image. The user's live databases are never opened. Map tiles are
switched off (--map-tiles none) so the browser contacts no outside service; the maps show the gridded fallback with locality
names. Sign-in passwords are generated for the run, typed into the real form and never displayed (password fields are masked).

usage: py -3.12 -X utf8 -B tools\\capture_v4.py [--out DIR] [--zip FILE] [--browser PATH]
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
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bc_common import get_json  # noqa: E402
from browser_check import BROWSERS, CDP, free_port  # noqa: E402
from capture_audit import DESKTOP, MOBILE, READY, Capture, title_is  # noqa: E402

BANNER = "DEMO MODE — Live public data with simulated relief operations."
README = """UI audit screenshots, Phase 5A (geographical intelligence and demonstration data). DEMONSTRATION ONLY.

How these were made: tools/capture_v4.py started a throwaway server with  run.py --demo  on a temporary demonstration
folder, signed in through the real sign-in form with demonstration accounts generated for this run, and photographed each
screen at 1440 px (desktop) and 390 px (mobile). The temporary folder was deleted afterwards. The project's live databases
(live-counts.sqlite, auth.sqlite, demand.sqlite) were not opened, and nothing here was written to them.

What is real: the DUSIB shelter names and codes, and the public occupancy and weather figures when the server could fetch them
(this run used --offline, so it used the built-in snapshot of shelter names and codes).
What is SIMULATED: every supplier, volunteer, shelter requirement, citizen report, pickup, delivery, stock level and history
entry. Simulated figures carry the label "Simulated" (a dashed marker ring with an S badge on the map). Nothing here is a real
delivery or real impact.
The Demo Mode banner ("DEMO MODE - Live public data with simulated relief operations.") is visible in every image.
Maps: tiles were switched off for the capture (--map-tiles none), so the map background is the plain gridded fallback with
locality names. With the default setting the browser would draw OpenStreetMap tiles under the same markers.
Screen 14 shows scenario D (a volunteer becomes unavailable) after pressing Load in Demonstration Control.

Files are named <device>-<number>-<screen>.png, numbered to match the Phase 5A screenshot list (1 to 20).
"""


def credentials(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active" and m.group(1) not in out:
            out[m.group(1)] = {"email": m.group(3), "password": m.group(4)}
    return out


SITE = "!document.getElementById('site').hidden && document.getElementById('app').hidden && !!document.querySelector('#site h1')"
BANNER_UP = "!document.getElementById('demoBanner').hidden"
MAP_READY = ("document.querySelectorAll('#omTiles .tile').length === 5 && !!document.querySelector('#omMap.leaflet-container') && "
             "document.querySelectorAll('#omMap .wl-marker, #omMap .wl-cluster').length > 3")


def pick(cap, word):
    """Search the map for `word`, choose the first result whose kind label matches, and wait for the details panel."""
    cap.ev("document.getElementById('omSearch').value = ''")
    cap.ev("(() => { const q = document.getElementById('omSearch'); q.focus(); q.value = %s; q.dispatchEvent(new Event('input', {bubbles: true})); })()" % json.dumps(word))
    cap.wait("document.querySelectorAll('#omResults button[data-om-select]').length > 0", 5)
    cap.ev("(() => { const b = document.querySelector('#omResults button[data-om-select]'); if (b) b.click(); })()")
    cap.wait("!!document.querySelector('#omRightBody .om-title')", 5)
    cap.ev("(() => { const q = document.getElementById('omSearch'); q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
    time.sleep(0.5)


def select_kind(cap, kind_label):
    """Click a located marker of one kind through the visible list of locations on the page (works with clusters)."""
    cap.ev("document.querySelector('details.om-list').open = true")
    ok = cap.ev("""(() => {
      const rows = [...document.querySelectorAll('#omList tbody tr')].filter(r => r.cells[0].textContent.trim() === %s);
      if (!rows.length) return false;
      const name = rows[0].cells[1].querySelector('b').textContent;
      const q = document.getElementById('omSearch'); q.focus(); q.value = name; q.dispatchEvent(new Event('input', {bubbles: true}));
      return true; })()""" % json.dumps(kind_label))
    if not ok:
        return False
    cap.wait("document.querySelectorAll('#omResults button[data-om-select]').length > 0", 5)
    cap.ev("(() => { const b = [...document.querySelectorAll('#omResults button[data-om-select]')].find(x => x.textContent.includes(%s)) || document.querySelector('#omResults button[data-om-select]'); if (b) b.click(); })()" % json.dumps(kind_label))
    cap.wait("!!document.querySelector('#omRightBody .om-title')", 5)
    cap.ev("(() => { const q = document.getElementById('omSearch'); q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
    cap.ev("document.querySelector('details.om-list').open = false")
    time.sleep(0.5)
    return True


def sequence(cap, size, device, creds):
    cap.view(size)
    mobile = size[2]

    def page(num, hash_, name, title=None, extra=None, settle=0.5):
        cap.go(hash_)
        if extra:
            cap.wait(extra, 14)
        time.sleep(settle)
        cap.snap(device, num, name, title_is(title) if title else READY)

    def signin(role):
        cap.signed_in(creds[role], role)
        cap.wait(BANNER_UP, 5)

    # 1. Landing page (public site, Demo Mode banner)
    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait(SITE, 15)
    cap.wait("!!document.querySelector('#livePanel .stat')", 10)
    cap.wait(BANNER_UP, 8)
    cap.snap(device, 1, "landing", SITE + " && " + BANNER_UP)

    # ------------------------------------------------------------ Duty Officer
    signin("duty_officer")
    cap.go("#command")
    cap.wait(title_is("Command Centre"), 10)
    cap.wait("!!document.querySelector('#mpMap.leaflet-container') && document.querySelectorAll('#mpMap .wl-marker, #mpMap .wl-cluster').length > 3", 15)
    time.sleep(2.5)  # the allocation and backup cards fill in after the analysis has run
    cap.snap(device, 2, "duty-officer-dashboard", title_is("Command Centre"))

    cap.go("#opsmap")
    cap.wait(MAP_READY, 20)
    time.sleep(0.6)
    cap.snap(device, 3, "live-operations-map", title_is("Live Operations Map") + " && " + MAP_READY)
    for num, label, name in ((4, "Shelter", "shelter-markers-and-details"), (5, "Supplier with stock", "supplier-markers-and-details"), (6, "Available volunteer", "volunteer-markers-and-details")):
        if not select_kind(cap, label):
            cap.problems.append(f"{device}-{num:02d}: no located {label} marker to select")
        cap.snap(device, num, name, title_is("Live Operations Map") + " && !!document.querySelector('#omRightBody .om-title')")

    page(7, "#verified", "verified-requirements", "Verified Requirements", "!!document.querySelector('#view table, #view .state-card')")
    page(10, "#pickups", "active-deliveries-and-pickups", "Pickup Coordination", "!!document.querySelector('#view table, #view .state-card')")
    page(11, "#deliveries", "delivery-tracking", "Delivery Tracking", "!!document.querySelector('#view table, #view .state-card, #view .card')")
    page(12, "#optimisation", "allocation-optimisation", "Allocation Optimisation", "!!document.querySelector('#view .card') && !document.querySelector('#view .skeleton')", settle=2.0)
    page(13, "#backups", "backup-recommendations", "Backup Recommendations", "!!document.querySelector('#view .card') && !document.querySelector('#view .skeleton')", settle=2.0)
    page(15, "#demand", "demand-intelligence", "Demand Overview", "!!document.getElementById('pnHead') || !!document.querySelector('#view .card')", settle=1.0)
    page(16, "#queue", "verification-queue", "Verification Queue", "!!document.querySelector('#view table, #view .state-card')")
    page(20, "#analytics", "analytics-and-reports", "Operations Analytics", "document.querySelectorAll('#view .bar, #view svg').length > 3", settle=1.0)

    # Notification centre (the bell menu)
    cap.go("#command")
    cap.wait(title_is("Command Centre"), 10)
    cap.ev("document.getElementById('bell').click()")
    cap.wait("!document.getElementById('notif').hidden", 4)
    time.sleep(0.4)
    cap.snap(device, 19, "notification-centre", "!document.getElementById('notif').hidden", viewport_only=True)
    cap.ev("document.getElementById('bell').click()")
    cap.wait("document.getElementById('notif').hidden", 4)

    # 14. Volunteer withdrawal scenario: load scenario D from Demonstration Control, then show the result.
    cap.go("#demo")
    cap.wait("document.querySelectorAll('#view [data-demo-scn]').length === 10", 12)
    cap.ev("document.querySelector('#view [data-demo-scn=D]').click()")
    loaded = cap.wait("/Scenario D|unavailable|withdr/i.test(document.getElementById('view').innerText) && !document.querySelector('#view [data-demo-scn][disabled]')", 40)
    if not loaded:
        cap.problems.append(f"{device}-14: scenario D did not finish loading")
    time.sleep(1.0)
    cap.snap(device, 14, "volunteer-withdrawal-scenario", title_is("Demonstration Control"))
    cap.sign_out()

    # ------------------------------------------------------------ Supplier
    signin("supplier")
    page(8, "#inventory", "supplier-inventory", "My Inventory", "!!document.querySelector('#view .card, #view table')")
    cap.go("#dashboard")
    cap.wait(READY, 10)
    time.sleep(1.0)
    cap.snap(device, 17, "supplier-dashboard", READY)
    if mobile:
        cap.drawer(device, 21, "mobile-navigation-supplier")
    cap.sign_out()

    # ------------------------------------------------------------ Volunteer
    signin("volunteer")
    page(9, "#pickups", "available-pickups", "Available Pickups", "!!document.querySelector('#view .card, #view table, #view .state-card')", settle=1.0)
    cap.go("#dashboard")
    cap.wait(READY, 10)
    time.sleep(1.0)
    cap.snap(device, 18, "volunteer-dashboard", READY)
    if mobile:
        cap.drawer(device, 22, "mobile-navigation-volunteer")
    cap.sign_out()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "UI_Audit_V4_Screenshots"))
    ap.add_argument("--zip", default=str(ROOT / "UI_Audit_V4.zip"))
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()

    work = Path(tempfile.mkdtemp(prefix="warmlink-v4-"))
    demo_dir = work / "demo"
    port, dbg = free_port(), free_port()
    cmd = [sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--demo-dir", str(demo_dir), "--offline", "--map-tiles", "none", "--port", str(port)]
    server = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200"})
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    app = f"http://127.0.0.1:{port}"
    code = 1
    try:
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
        tab = json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{dbg}/json/new?about:blank", method="PUT")))
        ws = CDP(tab["webSocketDebuggerUrl"])
        for domain in ("Page", "Runtime", "Network", "Log"):
            ws.call(f"{domain}.enable")
        cap = Capture(app, ws, out)
        for size, device in ((DESKTOP, "desktop"), (MOBILE, "mobile")):
            sequence(cap, size, device, creds)
            # The scenario changes the demonstration for the next pass, so put it back to the seeded state.
            if device == "desktop":
                cap.signed_in(creds["duty_officer"], "duty_officer")
                cap.go("#demo")
                cap.wait("document.querySelectorAll('#view [data-demo-scn]').length === 10", 12)
                cap.ev("document.querySelector('#view [data-demo-reset]').click()")
                cap.wait("document.getElementById('confirm').open", 5)
                cap.ev("document.getElementById('confirmYes').click()")
                time.sleep(2)
                if not cap.wait("document.querySelectorAll('#view [data-demo-scn]:not([disabled])').length === 10", 90):
                    cap.problems.append("the demonstration did not finish resetting between the desktop and mobile passes")
                cap.sign_out()
        outside = [u for u in ws.posts if "/api/auth/" not in u and "/api/demo/" not in u]
        if outside:
            cap.problems.append("unexpected POST requests: " + ", ".join(outside))
        errors = [c for c in ws.console if "401" not in c]
        if errors:
            cap.problems.append("console errors: " + " | ".join(errors[:5]))
        (out / "README-DEMONSTRATION-ONLY.txt").write_text(README, encoding="utf-8")
        print(f"\n{len(cap.saved)} screenshots saved to {out}")
        for p in cap.problems:
            print(" -", p)
        if not cap.problems:
            print("No problems: every screen rendered, nothing overflowed, no outside request was sent.")
        code = 1 if cap.problems else 0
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
    if code == 0:
        with zipfile.ZipFile(args.zip, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.iterdir()):
                z.write(f, f"{out.name}/{f.name}")
        print("wrote", args.zip)
    return code


if __name__ == "__main__":
    sys.exit(main())
