"""Capture the Phase 5B screenshots into UI_Audit_V5_Screenshots/ and write UI_Audit_V5.zip.

These screenshots show DEMO MODE: a server started with --demo on a TEMPORARY demonstration folder (deleted afterwards). Every
supplier, volunteer, requirement, pickup, delivery and travel time shown is SIMULATED. The claim, handover, collection and receipt
in the pictures are performed by clicking through the real interface against that temporary demonstration. The Demo Mode banner is
visible in every image. The user's live databases are never opened. Map tiles are switched off (--map-tiles none), so the browser
contacts no outside service. Sign-in passwords are generated for the run, typed into the real form and never displayed.

usage: py -3.12 -X utf8 -B tools\\capture_v5.py [--out DIR] [--zip FILE] [--browser PATH]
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

import demo  # noqa: E402
import plan  # noqa: E402
from bc_common import get_json  # noqa: E402
from browser_check import BROWSERS, CDP, free_port  # noqa: E402
from capture_audit import READY, Capture, title_is  # noqa: E402

SIZES = {"desktop": (1440, 1250, False), "mobile": (390, 1500, True)}
BANNER_UP = "!document.getElementById('demoBanner').hidden"

README = """UI audit screenshots, Phase 5B (intelligent routing, geographical optimisation, volunteer matching, what-if simulation).
DEMONSTRATION ONLY.

How these were made: tools/capture_v5.py built a throwaway demonstration, started  run.py --demo  on it, signed in through the
real sign-in form and photographed each screen at 1440 px (desktop) and 390 px (mobile). The claim (10), supplier handover (11),
collection (12) and shelter receipt (20) were performed by clicking through the real interface. The temporary folder was deleted
afterwards. The project's live databases were not opened.

SIMULATED: every supplier, volunteer, requirement, pickup, delivery, position, distance and travel time. Distances are
straight-line distance x 1.35 and times use configured average speeds. NO road-network routing was run; route lines are dashed
for that reason. Nothing here is a real delivery or real impact.
Real: the DUSIB shelter names and codes (built-in snapshot, this run used --offline).
Maps: tiles were switched off for the capture (--map-tiles none), so the background is the plain gridded fallback.

Screen 24 (bounded result): on the normal demonstration every plan is solved to proven optimality in milliseconds, so there is
nothing bounded to photograph. For this one screen the capture reduced a collection point's stock below the blankets posted from
it and started the server with the solver's search limit set to ONE node. It shows how an unfinished search is reported.

Files are named <device>-<number>-<screen>.png. Numbers follow the Phase 5B screenshot list (1 to 24). Screens 22 and 23 are
mobile screens and exist only at 390 px.
"""


def parse_credentials(path):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active":
            rows.append({"role": m.group(1), "email": m.group(3), "password": m.group(4), "code": m.group(5)})
    return rows


def prepare_world(folder):
    """Build a fresh demonstration. Returns who to sign in as, including a supplier with a handover due."""
    env = demo.prepare(folder)
    stores = demo.Stores(env)
    out = demo.build(stores, offline=True, log=lambda *_: None)
    demo.write_credentials(env, out["credentials"])
    rows = parse_credentials(env.credentials)
    by_code = {r["code"].casefold(): r for r in rows}
    show = {r["state"]: r["code"].casefold() for r in stores.demand.meta_get("demo_showcase", [])}
    who = {"officer": next(r for r in rows if r["role"] == "duty_officer"), "eligible": by_code[show["eligible"]], "active": by_code[show["active"]]}

    suppliers = []
    for r in rows:
        if r["role"] != "supplier":
            continue
        acct = next(a for a in stores.auth.list_accounts() if a.get("code") == r["code"])
        suppliers.append((r, set(stores.auth.owned("hub", acct["id"]))))
    doc = stores.store.get()
    for r, hubs in suppliers:
        if any(t["state"] == "reserved" and t["hub"] in hubs for t in doc["trips"].values()):
            who["supplier"] = r
            break
    else:
        r, hubs = next((r, h) for r, h in suppliers if h)
        c = demo.Ctx(stores)
        nums, _ = c.numbers()
        hub = max((k for k in hubs if k in nums and not nums[k]["issue"]), key=lambda k: nums[k]["free"] - nums[k]["posted"])
        code = c.spare_shelters()[0]
        c.requirement(code, 8, "high")
        pid = c.pickup(hub, code, 5, 8, 14)
        state = c.state()
        free = next(k for k, v in state["volunteers"].items() if k not in state["trips"] and v["capacity"] >= 5 and v["until"] > state["now"] and k not in (show["eligible"], show["active"]))
        c.run("assign", c.officer.code, "assign", pickup=pid, pickup_rev=c.store.get()["pickups"][pid].get("rev", 0), driver=free, reason="Prepared for the handover screenshot (simulated)")
        who["supplier"] = r
    import geo_optimise as go
    import route_api
    api = route_api.Routes(stores.store, stores.demand, stores.auth, demo=True, roster=lambda: demo.roster_profile(stores.demand))
    crit = api.criticality()
    who["withdraw"] = next((x["code"] for x in crit["rows"] if x["criticality"]), None)
    return stores, who


def make_contested(stores):
    """For screen 24 only: two pickups from one collection point, then a recount that only covers one of them."""
    c = demo.Ctx(stores)
    hub, hp, name = demo._place(c, 60)
    code = demo._shelter_at(c, hp, 1, 15)
    c.requirement(code, 60, "critical")
    for _ in range(2):
        c.pickup(hub, code, 30, 6, 10)
    demo._volunteer(c, "T", "van", 60, demo._offset(hp, 0.4, 0.3), 80)
    demo._volunteer(c, "T", "van", 60, demo._offset(hp, -0.6, 0.5), 80)
    nums, _ = c.numbers()
    h = nums[hub]
    reserved = h.get("reserved", c.state()["hubs"][hub]["quantity"] - h["free"])
    c.run("count", c.officer.code, "recount", name=name, quantity=reserved + 40, until=(plan.current() + timedelta_days(2)).isoformat(timespec="seconds"),
          reason="Recount found fewer blankets than were posted (simulated)")


def timedelta_days(n):
    from datetime import timedelta
    return timedelta(days=n)


class Session:
    def __init__(self, cap, device):
        self.cap, self.device = cap, device
        cap.view(SIZES[device])

    def page(self, num, hash_, name, ready, settle=0.8):
        self.cap.go(hash_)
        self.cap.wait(ready, 30)
        time.sleep(settle)
        self.cap.snap(self.device, num, name, ready + " && " + BANNER_UP, viewport_only=True)

    def focus(self, num, selector, name, settle=0.8):
        self.cap.wait(f"!!document.querySelector({json.dumps(selector)})", 30)
        self.cap.wait("document.getElementById('toast').hidden", 10)
        self.cap.ev("""(() => { const e = document.querySelector(%s);
            const bar = document.querySelector('.topbar'), b = document.getElementById('demoBanner');
            const off = Math.max(b ? b.getBoundingClientRect().height : 0, bar && getComputedStyle(bar).position === 'sticky' ? bar.getBoundingClientRect().height + (b ? b.getBoundingClientRect().height : 0) : 0) + 10;
            window.scrollTo(0, e.getBoundingClientRect().top + scrollY - off); })()""" % json.dumps(selector))
        time.sleep(settle)
        self.cap.snap(self.device, num, name, f"!!document.querySelector({json.dumps(selector)}) && " + BANNER_UP, viewport_only=True)

    def confirm(self):
        self.cap.ev("(() => { document.querySelector('#pentry [name=confirmed]').checked = true; document.getElementById('pentry').requestSubmit(); })()")
        if not self.cap.wait("!document.getElementById('pform').open", 15):
            self.cap.problems.append(f"{self.device}: a confirmation was not accepted: " + str(self.cap.ev("document.getElementById('pformError').innerText")))
            self.cap.ev("document.getElementById('pform').close()")

    def press(self, selector):
        if not self.cap.wait(f"!!document.querySelector({json.dumps(selector)})", 15):
            self.cap.problems.append(f"{self.device}: {selector} was not on the page")
            return False
        self.cap.ev(f"document.querySelector({json.dumps(selector)}).click()")
        return True


def sequence(cap, device, who):
    s = Session(cap, device)
    mobile = device == "mobile"
    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait("!document.getElementById('site').hidden && !!document.querySelector('#site h1')", 15)
    cap.wait(BANNER_UP, 8)

    # ---------------------------------------------------------------- Duty Officer: before anything is claimed
    cap.signed_in(who["officer"], "duty_officer")
    s.page(1, "#command", "officer-dashboard", title_is("Command Centre"), settle=2.5)
    s.page(2, "#opsmap", "delhi-operations-map", "document.querySelectorAll('#omMap .wl-marker, #omMap .wl-cluster').length > 3", settle=1.2)
    routes_ready = "!!document.querySelector('#riTable table') && document.querySelectorAll('#riMap path.rm-line').length > 0"
    s.page(3, "#routeintel", "route-intelligence", routes_ready, settle=1.5)
    cap.ev("[...document.querySelectorAll('#riList .ri-item')].find(x => x.innerText.includes('Planned'))?.click()")
    cap.wait("!!document.querySelector('#riSel [data-ri-recommended]')", 20)
    s.focus(4, ".ri-right" if mobile else ".ri-centre", "selected-volunteer-route", settle=1.2)
    s.focus(5, "#riTable", "recommendation-table")
    s.focus(6, "#riRejections", "rejection-reasons")
    s.page(13, "#optimisation", "allocation-optimisation", "!!document.querySelector('#view .card') && !document.querySelector('#view .skeleton')", settle=2.5)
    s.page(15, "#backups", "backup-recommendations", "!!document.querySelector('#view .card') && !document.querySelector('#view .skeleton')", settle=2.5)
    cap.go("#routeintel")
    cap.wait(routes_ready, 30)
    time.sleep(1.0)
    if s.press("[data-ri-crit]"):
        cap.wait("!!document.querySelector('#riCrit table')", 30)
    s.focus(14, "#riCrit", "criticality-ranking")
    if s.press("[data-ri-compare]"):
        cap.wait("!!document.querySelector('#riCompare table')", 30)
    s.focus(19, "#riCompare", "algorithm-comparison")
    if mobile:
        cap.go("#command")
        cap.wait(title_is("Command Centre"), 10)
        s.page(22, "#routeintel", "mobile-route-dashboard", routes_ready, settle=1.5)

    cap.go("#whatif")
    cap.wait("document.querySelectorAll('#wiType option').length === 7", 20)
    if who["withdraw"]:
        cap.ev("(() => { const e = document.getElementById('wi-volunteer'); e.value = %s; e.dispatchEvent(new Event('input', {bubbles: true})); })()" % json.dumps(who["withdraw"]))
    s.press("[data-wi-run]")
    cap.wait("!!document.querySelector('.wi-table')", 90)
    s.press("[data-wi-compare]")
    cap.wait("document.querySelectorAll('.wi-before .leaflet-container, .wi-after .leaflet-container').length === 2", 15)
    time.sleep(1.5)
    s.focus(16, ".wi-before", "what-if-before-withdrawal")
    s.focus(17, ".wi-after", "what-if-after-withdrawal")
    s.focus(18, ".wi-result", "recalculated-allocation")
    cap.sign_out()

    # ---------------------------------------------------------------- Volunteer holding a reservation, before collection
    cap.signed_in(who["active"], "volunteer")
    s.page(9, "#active", "volunteer-active-delivery", "document.querySelectorAll('#view .vr-steps [data-vr-step]').length === 6 && !!document.querySelector('#vrMap .leaflet-container')", settle=1.5)
    cap.sign_out()

    # ---------------------------------------------------------------- Supplier: handover
    cap.signed_in(who["supplier"], "supplier")
    s.page(7, "#dashboard", "supplier-dashboard", READY, settle=1.2)
    cap.go("#handover")
    if s.press("#view [data-p=handover]"):
        cap.wait("document.getElementById('pform').open", 6)
        time.sleep(0.6)
        cap.snap(device, 11, "supplier-handover", "document.getElementById('pform').open && " + BANNER_UP, viewport_only=True)
        s.confirm()
    cap.sign_out()

    # ---------------------------------------------------------------- Volunteer with open pickups: the claim
    cap.signed_in(who["eligible"], "volunteer")
    s.page(8, "#pickups", "volunteer-available-pickups", "document.querySelectorAll('.dl-card.pickup .vr-est').length > 0", settle=1.0)
    if mobile:
        s.page(23, "#dashboard", "mobile-volunteer-experience", READY, settle=1.2)
        cap.go("#pickups")
        cap.wait("document.querySelectorAll('.dl-card.pickup .vr-est').length > 0", 15)
    if s.press(".dl-card.pickup [data-v=claim]:not([disabled])"):
        cap.wait("document.getElementById('pform').open", 6)
        time.sleep(0.6)
        cap.snap(device, 10, "pickup-confirmation", "document.getElementById('pform').open && " + BANNER_UP, viewport_only=True)
        s.confirm()
    cap.sign_out()

    # ---------------------------------------------------------------- Volunteer mid-delivery: collect, then deliver
    cap.signed_in(who["active"], "volunteer")
    cap.go("#active")
    cap.wait("document.querySelectorAll('#view .vr-steps [data-vr-step]').length === 6", 20)
    time.sleep(0.8)
    if cap.ev("!!document.querySelector('#view [data-v=pick]')"):  # the supplier's handover may already have recorded it
        s.press("#view [data-v=pick]")
        cap.wait("document.getElementById('pform').open", 6)
        s.confirm()
    moving = "document.querySelector('#view .vr-steps [data-vr-step=transit]')?.getAttribute('aria-current') === 'step'"
    s.page(12, "#active", "delivery-progress", moving, settle=1.5)
    if s.press("#view [data-v=receive]"):
        cap.wait("document.getElementById('pform').open", 6)
        time.sleep(0.6)
        cap.snap(device, 20, "receipt-confirmation", "document.getElementById('pform').open && " + BANNER_UP, viewport_only=True)
        s.confirm()
    cap.sign_out()

    # ---------------------------------------------------------------- Duty Officer: the figures after all of that
    cap.signed_in(who["officer"], "duty_officer")
    s.page(21, "#analytics", "updated-analytics", "document.querySelectorAll('#view .bar, #view svg').length > 3", settle=1.5)
    cap.sign_out()


def bounded(cap, device, who):
    s = Session(cap, device)
    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait("!document.getElementById('site').hidden && !!document.querySelector('#site h1')", 15)
    cap.wait(BANNER_UP, 8)
    cap.signed_in(who["officer"], "duty_officer")
    cap.go("#routeintel")
    cap.wait("!!document.querySelector('#riSolver')", 40)
    if not cap.wait("/Bounded result|Timed out/.test(document.getElementById('riSolver').innerText)", 5):
        cap.problems.append(f"{device}-24: the solver status did not show a bounded result")
    s.focus(24, "#riSolver", "solver-bounded-result")
    cap.sign_out()


def serve(folder, port, one_node=False):
    args = ["--demo", "--demo-dir", str(folder), "--offline", "--map-tiles", "none", "--port", str(port)]
    if one_node:
        code = ("import runpy, sys; sys.path.insert(0, 'app'); import geo_optimise as g; g.solve.__defaults__ = ((), None, 2.0, 1); "
                "sys.argv = ['run.py'] + sys.argv[1:]; runpy.run_path('run.py', run_name='__main__')")
        cmd = [sys.executable, "-X", "utf8", "-B", "-c", code, *args]
    else:
        cmd = [sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), *args]
    p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "WARMLINK_REGISTER_LIMIT": "200"})
    for _ in range(300):
        try:
            get_json(f"http://127.0.0.1:{port}/api/public")
            return p
        except OSError:
            time.sleep(0.3)
    p.terminate()
    raise RuntimeError("the demonstration server did not start")


def stop(p):
    if p is None:
        return
    p.terminate()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "UI_Audit_V5_Screenshots"))
    ap.add_argument("--zip", default=str(ROOT / "UI_Audit_V5.zip"))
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

    work = Path(tempfile.mkdtemp(prefix="warmlink-v5-"))
    dbg = free_port()
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server, saved, problems = None, [], []
    code = 1
    try:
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
        for device in ("desktop", "mobile"):
            folder = work / device  # a fresh demonstration each time: the sequence claims, collects and delivers
            stores, who = prepare_world(folder)
            port = free_port()
            server = serve(folder, port)
            cap = Capture(f"http://127.0.0.1:{port}", ws, out)
            sequence(cap, device, who)
            stop(server)
            make_contested(stores)
            port = free_port()
            server = serve(folder, port, one_node=True)
            cap.app = f"http://127.0.0.1:{port}"
            bounded(cap, device, who)
            stop(server)
            server = None
            saved += cap.saved
            problems += cap.problems
        errors = [c for c in ws.console if "401" not in c and "409" not in c]
        if errors:
            problems.append("console errors: " + " | ".join(errors[:5]))
        (out / "README-DEMONSTRATION-ONLY.txt").write_text(README, encoding="utf-8")
        print(f"\n{len(saved)} screenshots saved to {out}")
        for p in problems:
            print(" -", p)
        if not problems:
            print("No problems: every screen rendered and nothing overflowed.")
        code = 1 if problems else 0
    finally:
        chrome.terminate()
        stop(server)
        try:
            chrome.wait(10)
        except subprocess.TimeoutExpired:
            chrome.kill()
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
