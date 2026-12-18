"""Capture the Phase 5.5A UI audit screenshots (stdlib only, Chrome DevTools Protocol).

Starts its own server on TEMPORARY storage (a board database and an authentication
database in a temporary folder, both deleted afterwards), signs in through the real
sign-in form, and saves desktop (1440 px) and mobile (390 px) screenshots into
UI_Audit_Screenshots/. The project's own databases are never opened.

What the screenshots contain, and nothing else:
  * real public data: the recorded real DUSIB shelter report and Open-Meteo forecast from
    tests/fixtures (--public fixtures, default), or both sources fetched now (--public live);
  * genuine empty operational states: the temporary board has no collection points, requests,
    pickups, volunteers or deliveries, and nothing in this script writes any;
  * three test-only sign-in identities that exist only in the temporary authentication database,
    so the three dashboards can be shown.

usage:
  py -3.12 -X utf8 -B tools\\capture_audit.py [--public fixtures|live] [--out DIR] [--zip FILE]
"""

import argparse
import base64
import json
import os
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

OFFICER = {"email": "audit-officer@example.invalid", "password": "Audit-Officer-Passphrase-1"}
SUPPLIER = {"email": "audit-supplier@example.invalid", "password": "Audit-Supplier-Passphrase-1"}
VOLUNTEER = {"email": "audit-volunteer@example.invalid", "password": "Audit-Volunteer-Passphrase-1"}
DESKTOP, MOBILE = (1440, 900, False), (390, 844, True)
READY = ("!document.getElementById('app').hidden && document.querySelectorAll('#nav a').length > 0 && "
         "!document.querySelector('#view .skeleton') && !!document.querySelector('#conn:not(.conn-wait)')")

README = """UI audit screenshots, Phase 5.5A. TESTING ONLY.

How these were made: tools/capture_audit.py started a throwaway server on temporary storage, signed in through
the real sign-in form, and photographed each screen at 1440 px (desktop) and 390 px (mobile). The temporary
storage was deleted afterwards. The project's own database files were not opened.

What is real:
  * The public shelter figures, freshness chips and weather are {public}.
What is empty on purpose:
  * The operational board. The temporary board starts with no collection points, requests, pickups, volunteers,
    deliveries or allocations, and nothing was loaded or written, so every screen shows its genuine empty state.
    The optimisation and backup panels show that they are waiting for verified operational data.
What is test-only:
  * The three sign-in identities (a Duty Officer, a Supplier and a Volunteer, labelled "Audit ...") existed only
    in the temporary authentication database so the three dashboards could be photographed. They are not real
    people or organisations, and no operational record was attached to them.

No screenshot here is a demonstration of real operations. Nothing was written to the operational board.

Files are named <device>-<number>-<screen>.png.
"""


def _shot(ws, path, viewport_only=False, clip_y=0, clip_h=None):
    m = ws.call("Page.getLayoutMetrics")
    w = int(m["cssLayoutViewport"]["clientWidth"])
    h = int(m["cssLayoutViewport"]["clientHeight"]) if viewport_only else (clip_h or min(int(m["cssContentSize"]["height"]), 5000))
    data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=not viewport_only,
                   clip={"x": 0, "y": clip_y, "width": w, "height": h, "scale": 1})["data"]
    Path(path).write_bytes(base64.b64decode(data))


class Capture:
    def __init__(self, app, ws, out):
        self.app, self.ws, self.out, self.saved, self.problems = app, ws, Path(out), [], []

    def ev(self, expr):
        r = self.ws.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", "evaluate failed"))
        return r.get("result", {}).get("value")

    def wait(self, expr, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            if self.ev(expr):
                return True
            time.sleep(0.15)
        return False

    def view(self, size):
        w, h, mobile = size
        self.ws.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
        time.sleep(0.3)

    def go(self, hash_):
        self.ev(f"location.hash = {json.dumps(hash_)}")
        time.sleep(0.4)

    def snap(self, device, number, name, ready, viewport_only=False, chunk=2400):
        ok = self.wait(ready, 12)
        # A confirmation toast from the previous step (for example "signed out") must not appear in a screenshot.
        self.wait("document.getElementById('toast').hidden", 10)
        if not viewport_only:
            self.ev("window.scrollTo(0, 0)")  # a sticky header must not be painted mid-page in a full-page capture
        time.sleep(0.5)
        fname = f"{device}-{number:02d}-{name}.png"
        if not ok:
            self.problems.append(f"{fname}: expected content did not appear")
        # A screen must never overflow sideways at this width.
        sw, iw = self.ev("document.documentElement.scrollWidth"), self.ev("innerWidth")
        if sw > iw + 1:
            self.problems.append(f"{fname}: horizontal overflow {sw} > {iw}")
        full = self.ev("document.documentElement.scrollHeight")
        if viewport_only or full <= chunk + 300:
            _shot(self.ws, self.out / fname, viewport_only, clip_y=self.ev("scrollY") if viewport_only else 0)
            self.saved.append(fname)
            print("saved", fname)
            return
        # Very long page: numbered sections so the bottom is included.
        parts = -(-full // chunk)
        for i in range(parts):
            part = f"{fname[:-4]}-part{i + 1}of{parts}.png"
            _shot(self.ws, self.out / part, False, clip_y=i * chunk, clip_h=min(chunk, full - i * chunk))
            self.saved.append(part)
            print("saved", part)

    def signed_in(self, who, role):
        self.go(f"#login/{role}")
        self.wait("!!document.getElementById('authForm') && !document.getElementById('site').hidden", 10)
        self.ev("(() => { const f = document.getElementById('authForm'); f.elements.email.value = %s; f.elements.password.value = %s; f.requestSubmit(); })()"
                % (json.dumps(who["email"]), json.dumps(who["password"])))
        if not self.wait(READY, 20):
            self.problems.append(f"sign-in as {role} did not open the dashboard")

    def sign_out(self):
        self.ev("document.getElementById('profileBtn').click()")
        self.wait("!document.getElementById('profileMenu').hidden", 3)
        self.ev("document.getElementById('logoutBtn').click()")
        if not self.wait("!document.getElementById('site').hidden && document.getElementById('app').hidden", 10):
            self.problems.append("sign-out did not return to the public site")

    def drawer(self, device, number, name):
        """Mobile navigation: open the menu and photograph the viewport."""
        self.ev("document.getElementById('menuBtn').click()")
        self.wait("document.body.classList.contains('nav-open')", 4)
        time.sleep(0.4)
        self.snap(device, number, name, "document.body.classList.contains('nav-open')", viewport_only=True)
        self.ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        self.wait("!document.body.classList.contains('nav-open')", 3)


def title_is(text):
    return f"document.getElementById('pageTitle').textContent === {json.dumps(text)} && !document.querySelector('#view .skeleton')"


def sequence(cap, size, device):
    """Every requested screen at one device size. Order = file number."""
    cap.view(size)
    site = "!document.getElementById('site').hidden && document.getElementById('app').hidden && !!document.querySelector('#site h1')"
    n = 0

    def nxt():
        nonlocal n
        n += 1
        return n

    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait(site, 15)
    cap.wait("!!document.querySelector('#livePanel .stat')", 10)
    cap.snap(device, nxt(), "landing", site)
    cap.go("#login/duty_officer")
    cap.snap(device, nxt(), "duty-officer-login", site + " && !!document.getElementById('authForm')")
    cap.go("#register/supplier")
    cap.snap(device, nxt(), "supplier-registration", site + " && !!document.getElementById('authForm')")
    cap.go("#register/volunteer")
    cap.snap(device, nxt(), "volunteer-registration", site + " && !!document.getElementById('authForm')")
    cap.go("#denied")
    cap.snap(device, nxt(), "access-denied-signed-out", site)

    # Duty Officer
    cap.signed_in(OFFICER, "duty_officer")
    cap.go("#command")
    cap.snap(device, nxt(), "duty-officer-dashboard", title_is("Command Centre"))
    cap.go("#intelligence")
    cap.snap(device, nxt(), "shelter-intelligence", title_is("Shelter Intelligence"))
    cap.go("#optimisation")
    cap.snap(device, nxt(), "optimisation-panel", title_is("Allocation Optimisation"))
    cap.go("#add-stock")
    cap.snap(device, nxt(), "access-denied-duty-officer", title_is("Access denied"))
    if size[2]:
        cap.go("#command")
        cap.wait(title_is("Command Centre"), 8)
        cap.drawer(device, nxt(), "mobile-navigation-duty-officer")
    cap.sign_out()

    # Supplier
    cap.signed_in(SUPPLIER, "supplier")
    cap.snap(device, nxt(), "supplier-dashboard", READY)
    cap.go("#approvals")
    cap.snap(device, nxt(), "access-denied-supplier", title_is("Access denied"))
    if size[2]:
        cap.go("#dashboard")
        cap.wait(READY, 8)
        cap.drawer(device, nxt(), "mobile-navigation-supplier")
    cap.sign_out()

    # Volunteer
    cap.signed_in(VOLUNTEER, "volunteer")
    cap.snap(device, nxt(), "volunteer-dashboard", READY)
    if size[2]:
        cap.drawer(device, nxt(), "mobile-navigation-volunteer")
    cap.sign_out()


def main(run_sequence=None, out_dir=None, zip_file=None, readme=None, sizes=None):
    run_sequence = run_sequence or sequence
    sizes = sizes or ((DESKTOP, "desktop"), (MOBILE, "mobile"))
    ap = argparse.ArgumentParser()
    ap.add_argument("--public", choices=["fixtures", "live"], default="fixtures")
    ap.add_argument("--out", default=str(out_dir or ROOT / "UI_Audit_Screenshots"))
    ap.add_argument("--zip", default=str(zip_file or ROOT / "UI_Audit.zip"))
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    if out.exists():
        for old in out.glob("*.png"):
            old.unlink()
    out.mkdir(parents=True, exist_ok=True)

    work = Path(tempfile.mkdtemp(prefix="warmlink-audit-"))
    db, authdb = work / "board.sqlite", work / "auth.sqlite"
    from auth import LocalAuthProvider
    auth = LocalAuthProvider(authdb)
    auth.create_account(OFFICER["email"], OFFICER["password"], "duty_officer", "Audit Officer", "AUDIT-OFFICER", {}, "active", "audit")
    auth.create_account(SUPPLIER["email"], SUPPLIER["password"], "supplier", "Audit Supplier", "AUDIT-SUP",
                        {"org_type": "other", "collection_area": "Audit locality"}, "active", "audit")
    auth.create_account(VOLUNTEER["email"], VOLUNTEER["password"], "volunteer", "Audit Volunteer", "AUDIT-VOL",
                        {"service_area": "Audit locality", "vehicle_type": "none", "capacity": 10, "availability": "flexible"}, "active")

    if args.public == "fixtures":
        import gzip
        from datetime import datetime

        from feeds import IST
        from service import SQLiteStore, sync

        fix = ROOT / "tests" / "fixtures"
        raw = {"shelter": gzip.open(fix / "dusib_2026-12-17_window.html.gz", "rt", encoding="utf-8").read(),
               "weather": (fix / "open_meteo_2026-12-17T1400.json").read_text(encoding="utf-8")}
        sync(SQLiteStore(db), lambda key, now: raw[key], datetime(2026, 12, 17, 14, 10, tzinfo=IST))
        public_note = ("the recorded real DUSIB shelter report and Open-Meteo forecast saved in tests/fixtures "
                       "(captured 17 December 2026), loaded into the temporary store")
    else:
        public_note = "the real DUSIB shelter report and Open-Meteo forecast, fetched when the screenshots were taken"

    port, dbg = free_port(), free_port()
    cmd = [sys.executable, str(ROOT / "run.py"), "--db", str(db), "--auth-db", str(authdb), "--demand-db", str(Path(authdb).with_name("demand.sqlite")), "--port", str(port)]
    if args.public != "live":
        cmd.append("--no-feeds")
    server = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ))
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                               f"--remote-debugging-port={dbg}", f"--user-data-dir={profile}", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    app = f"http://127.0.0.1:{port}"
    code = 1
    try:
        for _ in range(100):
            try:
                get_json(app + "/api/public")
                break
            except OSError:
                time.sleep(0.2)
        if args.public == "live":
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
        cap = Capture(app, ws, out)
        for size, device in sizes:
            run_sequence(cap, size, device)
        bad_posts = [u for u in ws.posts if "/api/auth/" not in u]
        if bad_posts:
            cap.problems.append("unexpected POST requests: " + ", ".join(bad_posts))
        errors = [c for c in ws.console if "401" not in c]
        if errors:
            cap.problems.append("console errors: " + " | ".join(errors[:5]))
        (out / "README-TESTING-ONLY.txt").write_text((readme or README).format(public=public_note), encoding="utf-8")
        print(f"\n{len(cap.saved)} screenshots saved to {out}")
        if cap.problems:
            print("PROBLEMS:")
            for p in cap.problems:
                print(" -", p)
        else:
            print("No problems: every screen rendered, nothing overflowed, no operational request was sent.")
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
        zip_path = Path(args.zip)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.iterdir()):
                z.write(f, f"{out.name}/{f.name}")
        print("wrote", zip_path)
    return code


if __name__ == "__main__":
    sys.exit(main())
