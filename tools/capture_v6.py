"""Capture the Phase 5B.1 screenshots into UI_Audit_V6_Screenshots/ and write UI_Audit_V6.zip.

These screenshots show DEMO MODE on a TEMPORARY demonstration folder that is deleted afterwards. Every supplier, volunteer, requirement,
pickup, delivery, position and travel time shown is SIMULATED; the Demo Mode banner is visible in every application screen. The user's live
databases and demo folder are never opened. Map tiles are switched off, so the browser contacts no outside service. Sign-in passwords are
generated for the run, typed into the real form and never displayed.

Four passes, each on its own fresh demonstration:
  1. estimate   the whole officer, supplier and volunteer set at 1440 px and 390 px (travel times from the labelled estimate model)
  2. road graph the same demonstration routed on the local OpenStreetMap road graph (only when data/roads/delhi-roads.graph exists)
  3. harness    the screens produced by tools/browser_phase5b1.py (multi-stop trip, volunteer trip, reallocation, traffic, scenario U),
                run as a subprocess and copied here under numbered names
  4. benchmark  the Phase 5B vs Phase 5B.1 tables from tools/benchmark_5b1.py, rendered as a plain HTML page (NOT an application screen)

usage: py -3.12 -X utf8 -B tools\\capture_v6.py [--out DIR] [--zip FILE] [--browser PATH] [--skip-road] [--skip-harness]
"""
import argparse
import html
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
from capture_audit import READY, Capture, title_is  # noqa: E402
import capture_v5 as v5  # noqa: E402

SIZES = v5.SIZES
BANNER_UP = v5.BANNER_UP
GRAPH = ROOT / "data" / "roads" / "delhi-roads.graph"

README = """UI audit screenshots, Phase 5B.1 (advanced routing, algorithm optimisation, dynamic reallocation, predictive demand audit).
DEMONSTRATION ONLY.

How these were made: tools/capture_v6.py built throwaway demonstrations, started  run.py --demo  on them, signed in through the real
sign-in form and photographed each screen at 1440 px (desktop) and 390 px (mobile). The temporary folders were deleted afterwards. The
project's live databases and the demo folder on this computer were not opened. Map tiles were switched off for the capture.

SIMULATED: every supplier, volunteer, requirement, pickup, delivery, position and travel time, and every traffic condition. The Demo Mode
banner is visible in every application screen. Real: the DUSIB shelter names and codes (built-in snapshot; this run used --offline), and, in
files named road-graph, the road geometry from OpenStreetMap (c) OpenStreetMap contributors, ODbL. DURATIONS ARE ESTIMATED, NOT LIVE TRAFFIC.

Files are named <device>-<number>-<screen>.png:
  01-19   estimate pass: Command Centre with the allocation strip, Route Intelligence, Allocation Optimisation, Backup Recommendations
          (analysis status), Demonstration Control (traffic card), supplier and volunteer dashboards. Mobile files exist at 390 px.
  20-29   road-graph pass: the same plan routed on OpenStreetMap roads (label "Road-network route"), the road-closure scenario.
  30-49   from tools/browser_phase5b1.py: multi-stop map, volunteer recommended trip and ordered stops, dynamic reallocation,
          simulated traffic, supplier trip handover, scenario U.
  90      benchmark comparison: the measured Phase 5B vs 5B.1 tables rendered as a web page. This is tool output, not an application screen,
          and it carries no Demo Mode banner.

NOT included: a demand-forecast panel. None was built, because the audit found the data insufficient for a validated model (see
docs/predictive-demand.md).
"""


def serve(folder, port, routing):
    args = ["--demo", "--demo-dir", str(folder), "--offline", "--map-tiles", "none", "--port", str(port)]
    env = {**os.environ, "WARMLINK_REGISTER_LIMIT": "200", "WARMLINK_ROUTING": routing}
    log = open(Path(folder).parent / f"{Path(folder).name}-server.log", "w", encoding="utf-8")  # kept until the run ends, so a dead server can be explained
    p = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), *args], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=env)
    for _ in range(300):
        try:
            get_json(f"http://127.0.0.1:{port}/api/public")
            return p
        except OSError:
            time.sleep(0.3)
    p.terminate()
    raise RuntimeError("the demonstration server did not start")


def alloc_ready():
    return "document.querySelectorAll('[data-alloc-strip] .as-tile').length === 5"


def estimate_pass(cap, device, who):
    s = v5.Session(cap, device)
    mobile = device == "mobile"
    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait("!document.getElementById('site').hidden && !!document.querySelector('#site h1')", 15)
    cap.wait(BANNER_UP, 8)

    cap.signed_in(who["officer"], "duty_officer")
    s.page(1, "#command", "officer-command-centre", title_is("Command Centre") + " && " + alloc_ready(), settle=2.5)
    s.focus(2, "[data-alloc-strip]", "unified-allocation-summary", settle=1.0)
    routes_ready = "!!document.querySelector('#riTable table') && document.querySelectorAll('#riMap path.rm-line').length > 0"
    s.page(3, "#routeintel", "route-intelligence", routes_ready + " && " + alloc_ready(), settle=2.0)
    s.focus(4, "#riRejections", "exclusion-reasons-per-pickup", settle=1.0)
    s.page(5, "#optimisation", "allocation-optimisation", "!!document.querySelector('#view .card') && !document.querySelector('#view .skeleton') && " + alloc_ready(), settle=2.5)
    s.page(6, "#backups", "backup-recommendations-phase4", "!!document.querySelector('#view .card') && !document.querySelector('#view .skeleton') && " + alloc_ready(), settle=2.5)
    cap.go("#routeintel")
    cap.wait(routes_ready, 30)
    time.sleep(1.0)
    if s.press("[data-ri-back]"):
        cap.wait("!!document.querySelector('#riBackups table') && document.querySelector('#riBackups [data-ri-status]')?.dataset.riStatus === 'completed'", 60)
    s.focus(16, "#riBackups", "backup-readiness-analysis-status", settle=1.0)
    if s.press("[data-ri-compare]"):
        cap.wait("!!document.querySelector('#riCompare table')", 30)
    s.focus(7, "#riCompare", "comparison-with-simpler-methods")
    s.page(8, "#demo", "demonstration-control-traffic-card", "!!document.getElementById('demoTraffic')", settle=1.5)
    s.focus(9, "#demoTraffic", "traffic-conditions-simulated")
    s.page(10, "#analytics", "operations-analytics", "document.querySelectorAll('#view .bar, #view svg').length > 3", settle=1.5)
    cap.sign_out()

    cap.signed_in(who["active"], "volunteer")
    s.page(11, "#active", "volunteer-active-delivery", "document.querySelectorAll('#view .vr-steps [data-vr-step]').length === 6 && !!document.querySelector('#vrMap .leaflet-container')", settle=1.5)
    cap.sign_out()

    cap.signed_in(who["eligible"], "volunteer")
    s.page(12, "#pickups", "volunteer-pickups-distance-bands", "document.querySelectorAll('.dl-card.pickup .vr-est').length > 0", settle=1.0)
    cap.sign_out()

    cap.signed_in(who["supplier"], "supplier")
    s.page(13, "#dashboard", "supplier-dashboard", READY, settle=1.2)
    cap.sign_out()
    if mobile:
        cap.signed_in(who["officer"], "duty_officer")
        s.page(14, "#command", "mobile-officer-command-centre", title_is("Command Centre") + " && " + alloc_ready(), settle=2.0)
        cap.drawer(device, 15, "mobile-navigation")
        cap.sign_out()


def road_pass(cap, device, who):
    s = v5.Session(cap, device)
    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait("!document.getElementById('site').hidden && !!document.querySelector('#site h1')", 90)
    cap.wait(BANNER_UP, 30)
    for _ in range(3):  # a server that is still loading the road graph can be slow to answer the first page loads
        cap.ws.call("Page.navigate", url=cap.app + "/#login/duty_officer")
        if cap.wait("!!document.getElementById('authForm') && !document.getElementById('site').hidden", 60):
            break
    cap.signed_in(who["officer"], "duty_officer")
    # the first matrix on a road graph is built in the background; the page shows "Analysis pending" until it exists
    road_ready = "!!document.querySelector('#riTable table') && document.querySelectorAll('#riMap path.rm-line').length > 0 && !!document.querySelector('[data-rm-credit]')"
    cap.go("#routeintel")
    if not cap.wait(road_ready, 120):
        cap.problems.append(f"{device}: the road-network route screen did not finish within 120 s")
    time.sleep(1.5)
    cap.snap(device, 20, "road-graph-route-intelligence", road_ready + " && " + BANNER_UP, viewport_only=True)
    s.focus(21, "#riMap", "road-graph-map-with-attribution")
    cap.go("#demo")
    cap.wait("!!document.getElementById('demoTraffic')", 20)
    if cap.ev("!document.querySelector('[data-demo-traffic=road_closure]').disabled"):
        cap.ev("document.querySelector('[data-demo-traffic=road_closure]').click()")
        cap.wait("(document.querySelector('#demoTraffic li.scn-on')?.innerText || '').includes('closure')", 120)
        time.sleep(1.0)
    else:
        cap.problems.append(f"{device}: road closure was unavailable on the road graph")
    s.focus(22, "#demoTraffic", "road-closure-simulated-in-force")
    cap.go("#routeintel")
    cap.wait(road_ready, 120)
    time.sleep(1.5)
    cap.snap(device, 23, "road-graph-route-after-closure", road_ready + " && " + BANNER_UP, viewport_only=True)
    cap.sign_out()


def with_browser(browser, fn):
    dbg = free_port()
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        return fn(ws)
    finally:
        chrome.terminate()
        try:
            chrome.wait(10)
        except subprocess.TimeoutExpired:
            chrome.kill()
        shutil.rmtree(profile, ignore_errors=True)


def run_pass(browser, out, work, routing, label, devices, body):
    saved, problems = [], []

    def go(ws):
        os.environ["WARMLINK_ROUTING"] = routing  # prepare_world() builds the demonstration in this process with the same provider
        for device in devices:
            folder = work / f"{label}-{device}"
            stores, who = v5.prepare_world(folder)
            port = free_port()
            server = serve(folder, port, routing)
            try:
                cap = Capture(f"http://127.0.0.1:{port}", ws, out)
                cap.view(SIZES[device])
                body(cap, device, who)
                saved.extend(cap.saved)
                problems.extend(cap.problems)
            except Exception:
                print(f"--- {label}/{device}: server exit code {server.poll()}; its output:")
                print((Path(folder).parent / f"{Path(folder).name}-server.log").read_text(encoding="utf-8", errors="replace")[-2500:])
                raise
            finally:
                v5.stop(server)
        errors = [c for c in ws.console if "401" not in c and "409" not in c and "403" not in c]
        if errors:
            problems.append(f"{label}: console errors: " + " | ".join(errors[:5]))

    with_browser(browser, go)
    return saved, problems


def harness_pass(browser, out, work):
    """Run tools/browser_phase5b1.py (its own temporary demonstration) and copy its screenshots here under numbered names."""
    tmp = work / "harness"
    tmp.mkdir()
    env = {**os.environ, "WARMLINK_ROUTING": "estimate"}
    r = subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT / "tools" / "browser_phase5b1.py"), "--out", str(tmp), "--browser", browser],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=1500)
    tail = (r.stdout or "").strip().splitlines()[-1:] or ["(no output)"]
    saved, problems = [], []
    if r.returncode != 0:
        problems.append("browser_phase5b1.py reported failures: " + tail[0])
    order = ["command-centre", "multistop-map", "volunteer-recommended-trip", "volunteer-trip", "dynamic-reallocation", "traffic-heavy-congestion",
             "supplier-trip-handover", "scenario-u-congestion"]
    n = 30
    for stem in order:
        for width, device in (("1440", "desktop"), ("390", "mobile")):
            src = tmp / f"{width}-{stem}.png"
            if src.exists():
                name = f"{device}-{n:02d}-{stem}.png"
                shutil.copy(src, out / name)
                saved.append(name)
                n += 1
    return saved, problems


def benchmark_pass(browser, out, work):
    """The measured benchmark tables, rendered as a page. This is tool output, not an application screen."""
    md = ROOT / "docs" / "benchmark-5b1.md"
    if not md.exists():
        return [], ["docs/benchmark-5b1.md is missing: run tools/benchmark_5b1.py --markdown first"]
    rows, table = [], []
    for line in md.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            table.append(line)
            continue
        if table:
            rows.append(("table", table))
            table = []
        rows.append(("text", line))
    if table:
        rows.append(("table", table))

    def render(tbl):
        cells = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in tbl if not re.match(r"^\|\s*:?-{2,}", ln)]
        head, body = cells[0], cells[1:]
        return ("<table><thead><tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in head) + "</tr></thead><tbody>" +
                "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in body) + "</tbody></table>")

    parts = []
    for kind, v in rows:
        if kind == "table":
            parts.append(render(v))
        elif v.startswith("#"):
            level = len(v) - len(v.lstrip("#"))
            parts.append(f"<h{level}>{html.escape(v.lstrip('# '))}</h{level}>")
        elif v.strip():
            parts.append(f"<p>{html.escape(v)}</p>")
    page = ("<!doctype html><meta charset=utf-8><title>Benchmark: Phase 5B vs Phase 5B.1</title><style>body{font:14px system-ui;margin:24px;max-width:1380px}"
            "table{border-collapse:collapse;margin:12px 0;font-size:12px}th,td{border:1px solid #bbb;padding:3px 7px;text-align:right}th{background:#eee}"
            "td:first-child,th:first-child{text-align:left}.note{background:#fff3cd;border:1px solid #d9b24c;padding:8px 12px}</style>"
            "<p class=note><b>Tool output, not an application screen.</b> Measured by tools/benchmark_5b1.py on simulated operations "
            "(fixed seeds and clock). Nothing here is a real delivery.</p>" + "\n".join(parts))
    path = work / "benchmark.html"
    path.write_text(page, encoding="utf-8")

    def go(ws):
        ws.call("Emulation.setDeviceMetricsOverride", width=1440, height=1000, deviceScaleFactor=1, mobile=False)
        ws.call("Page.navigate", url=path.as_uri())
        time.sleep(1.5)
        r = ws.call("Runtime.evaluate", expression="document.documentElement.scrollHeight", returnByValue=True)
        h = int(r["result"]["value"])
        import base64
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": 1440, "height": min(h, 5200), "scale": 1})["data"]
        (out / "desktop-90-benchmark-phase5b-vs-5b1.png").write_bytes(base64.b64decode(data))
        return ["desktop-90-benchmark-phase5b-vs-5b1.png"], []

    return with_browser(browser, go)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "UI_Audit_V6_Screenshots"))
    ap.add_argument("--zip", default=str(ROOT / "UI_Audit_V6.zip"))
    ap.add_argument("--browser")
    ap.add_argument("--skip-road", action="store_true")
    ap.add_argument("--skip-harness", action="store_true")
    ap.add_argument("--skip-estimate", action="store_true", help="keep the estimate-pass files already in the folder")
    ap.add_argument("--road-devices", default="desktop,mobile")
    args = ap.parse_args()
    browser = args.browser or next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        n = int(old.name.split("-")[1])
        if not args.skip_estimate or n >= 20:
            old.unlink()  # a partial re-run replaces only the passes it runs
    work = Path(tempfile.mkdtemp(prefix="warmlink-v6-"))
    saved, problems, notes = [], [], []
    try:
        if not args.skip_estimate:
            s, p = run_pass(browser, out, work, "estimate", "est", ("desktop", "mobile"), estimate_pass)
            saved += s
            problems += p
        else:
            saved += sorted(f.name for f in out.glob("*.png") if int(f.name.split("-")[1]) < 20)
        if GRAPH.exists() and not args.skip_road:
            s, p = run_pass(browser, out, work, "auto", "road", tuple(args.road_devices.split(",")), road_pass)
            saved += s
            problems += p
        else:
            notes.append("road-graph pass skipped: " + ("--skip-road" if args.skip_road else "no road graph is built on this computer (run tools/setup_road_network.py)"))
        if not args.skip_harness:
            s, p = harness_pass(browser, out, work)
            saved += s
            problems += p
        s, p = benchmark_pass(browser, out, work)
        saved += s
        problems += p
        (out / "README-DEMONSTRATION-ONLY.txt").write_text(README, encoding="utf-8")
        print(f"\n{len(saved)} screenshots saved to {out}")
        for n in notes:
            print(" note:", n)
        for p in problems:
            print(" -", p)
        if not problems:
            print("No problems: every screen rendered and nothing overflowed.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not problems:
        with zipfile.ZipFile(args.zip, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.iterdir()):
                z.write(f, f"{out.name}/{f.name}")
        print("wrote", args.zip)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
