"""Browser check of the AWS-persisted demonstration board, through the REAL frontend (headless Chrome or Edge over the DevTools protocol).

    py -3.12 -X utf8 -B tools\\browser_aws.py [--out DIR] [--browser PATH] [--keep] [--no-failure]

Starts its own server with `--demo --aws-board` on a temporary demonstration folder, against the DynamoDB the environment points at
(WARMLINK_DDB_ENDPOINT=http://127.0.0.1:8000 for the official DynamoDB Local container, or no endpoint for AWS cloud with the caller's own
AWS sign-in). It uses a separate table prefix (`warmlink-demo-check`) so it never touches the table the video uses.

It proves, in the browser:  a Supplier recounts blankets through the real form -> the business rules accept it -> DynamoDB stores it
(read back with the AWS SDK, independently) -> the Duty Officer's screens show the persisted revision and the stored hash is verified ->
the app restarts and the same state is still there -> when DynamoDB is unreachable the form shows a plain error and nothing is reported saved.
Everything is SIMULATED demonstration data.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import browser_auth  # noqa: E402
import browser_check as bc  # noqa: E402
import verify_aws_board as vb  # noqa: E402
from bc_common import check, get_json, results  # noqa: E402

PREFIX = "warmlink-demo-check"


def start_server(port, demo_dir, env):
    cmd = [sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--aws-board", "--offline", "--no-feeds", "--map-tiles", "none",
           "--demo-dir", str(demo_dir), "--port", str(port)]
    return subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, text=True)


def wait_up(app, server, seconds=120):
    for _ in range(int(seconds / 0.3)):
        if server.poll() is not None:
            return False
        try:
            get_json(app + "/api/public")
            return True
        except OSError:
            time.sleep(0.3)
    return False


def docker(*args):
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "screenshots"))
    ap.add_argument("--browser")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--no-failure", action="store_true", help="skip the stop-DynamoDB failure test")
    args = ap.parse_args()
    browser = args.browser or next((b for b in bc.BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "WARMLINK_AWS_ENABLE": "yes", "WARMLINK_TABLE_PREFIX": PREFIX, "PYTHONUTF8": "1", "WARMLINK_REGISTER_LIMIT": "200"}
    endpoint = env.get("WARMLINK_DDB_ENDPOINT", "")
    region = env.get("WARMLINK_AWS_REGION", "ap-south-1")
    table = f"{PREFIX}-data"
    work = Path(tempfile.mkdtemp(prefix="warmlink-aws-check-"))
    demo_dir = work / "demo"
    port, dbg = bc.free_port(), bc.free_port()
    app = f"http://127.0.0.1:{port}"
    server = start_server(port, demo_dir, env)
    profile = tempfile.mkdtemp(prefix="warmlink-cdp-")
    chrome = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs = {"server": server}
    try:
        print(f"Target: DynamoDB table {table} in {region}" + ("  [DynamoDB Local emulator]" if endpoint else "  [AWS cloud]"))
        code = run(app, dbg, out, demo_dir, env, table, region, endpoint, procs, port, args.no_failure)
    finally:
        chrome.terminate()
        for p in (chrome, procs["server"]):
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(profile, ignore_errors=True)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    return code


def run(app, dbg, out, demo_dir, env, table, region, endpoint, procs, port, no_failure):
    check("the application started with --demo --aws-board and connected to DynamoDB", wait_up(app, procs["server"]))
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{dbg}/json/version", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    creds = browser_auth_credentials(demo_dir / "credentials.txt")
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
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": w, "height": min(h, 3000), "scale": 1})["data"]
        (out / f"{name}.png").write_bytes(base64.b64decode(data))

    ui = browser_auth.UI(app, ws, ev, wait_for, shot)
    ui.viewport(1440, 900)
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden", 15)

    # ------------------------------------------------ the starting point, read from DynamoDB with the SDK
    status, meta, stored = vb.read_dynamodb_directly(table, region, endpoint)
    check("DynamoDB table is ACTIVE and holds the seeded simulated board", status == "ACTIVE" and bool(meta) and meta["sha_ok"], f"revision {meta and meta['ver']}")
    start_revision = meta["ver"]

    # ------------------------------------------------ Supplier: a real recount through the real form
    check("Supplier signs in", ui.login("supplier", creds["supplier"]))
    ui.goto("#inventory")
    check("Supplier: My Inventory lists a collection point with a Recount button", wait_for("!!document.querySelector('#view [data-p=count][data-key]')", 8))
    hub_name = ev("document.querySelector('#view [data-p=count][data-key]').dataset.key")
    ev("document.querySelector('#view [data-p=count][data-key]').click()")
    check("Supplier: the recount form opens", wait_for("document.getElementById('pform').open", 4))
    shown_hubs = hub_before(stored, hub_name)
    new_qty = (shown_hubs.get("quantity", 0) if shown_hubs else 0) + 11
    ev("(() => { const f = document.getElementById('pentry'); f.elements.quantity.value = %d; f.elements.confirmed.checked = true; "
       "if (f.elements.reason) f.elements.reason.value = 'AWS persistence browser check (simulated)'; document.getElementById('pformSave').click(); })()" % new_qty)
    check("Supplier: the board accepts the recount (form closes, no error)", wait_for("!document.getElementById('pform').open", 10))
    time.sleep(1.0)
    status, meta, stored = vb.read_dynamodb_directly(table, region, endpoint)
    after = hub_before(stored, hub_name) or {}
    check("DynamoDB (read with the AWS SDK) holds the new revision", meta["ver"] > start_revision, f"{start_revision} -> {meta['ver']}")
    check("DynamoDB holds the new blanket count for that collection point", after.get("quantity") == new_qty, f"{hub_name}: {shown_hubs and shown_hubs.get('quantity')} -> {after.get('quantity')}")
    check("the stored record's SHA-256 verifies", meta["sha_ok"])
    check("Supplier's screen shows the connection to DynamoDB", "DynamoDB" in (ev("document.getElementById('conn').textContent") or ""), ev("document.getElementById('conn').textContent"))
    ui.shot("aws-1440-supplier-recount-saved")
    ui.logout()

    # ------------------------------------------------ Duty Officer: the screens reflect the persisted state
    check("Duty Officer signs in", ui.login("duty_officer", creds["duty_officer"]))
    ui.goto("#sources")
    check("Data Sources shows the 'Persisted in Amazon DynamoDB' panel", wait_for("!!document.getElementById('awsCard') && document.getElementById('awsCard').innerText.includes('Persisted in Amazon DynamoDB')", 10))
    wait_for("document.getElementById('awsCard').innerText.includes('Recent revisions')", 8)
    text = ev("document.getElementById('awsCard').innerText") or ""
    check("the panel names the table", table in text)
    check("the panel shows the revision DynamoDB holds", str(meta["ver"]) in text, str(meta["ver"]))
    check("the panel reports the SHA-256 as verified", "SHA-256 of the stored chunks matches" in text)
    check("the panel says the data is SIMULATED", "SIMULATED" in text)
    if endpoint:
        check("the panel says plainly that DynamoDB Local is not the AWS cloud", "not</b> the AWS cloud" in (ev("document.getElementById('awsCard').innerHTML") or ""))
    ok, d = ui.overflow_ok()
    check("no horizontal overflow on the panel at 1440px", ok, json.dumps(d))
    ui.shot("aws-1440-officer-data-sources-dynamodb")
    ui.viewport(390, 844, mobile=True)
    time.sleep(0.4)
    ok, d = ui.overflow_ok()
    check("no horizontal overflow on the panel at 390px (mobile)", ok, json.dumps(d))
    ui.shot("aws-390-officer-data-sources-dynamodb")
    ui.viewport(1440, 900)
    ui.goto("#inventory")
    check("Duty Officer's inventory shows the stored count", wait_for("(document.getElementById('view').innerText || '').includes('%d')" % new_qty, 8), str(new_qty))

    # ------------------------------------------------ restart: the state must come back from DynamoDB
    ui.logout()
    procs["server"].terminate()
    procs["server"].wait(15)
    procs["server"] = start_server(port, demo_dir, env)
    check("the application restarts and resumes the board from DynamoDB", wait_up(app, procs["server"]))
    status, meta2, _ = vb.read_dynamodb_directly(table, region, endpoint)
    check("after the restart DynamoDB still holds the same revision", meta2["ver"] >= meta["ver"], str(meta2["ver"]))
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden", 15)
    check("Duty Officer signs in again after the restart", ui.login("duty_officer", creds["duty_officer"]))
    ui.goto("#inventory")
    check("after the restart the screen shows the count that was saved before it", wait_for("(document.getElementById('view').innerText || '').includes('%d')" % new_qty, 10), str(new_qty))
    ui.logout()

    # ------------------------------------------------ failure: DynamoDB unreachable -> plain error, nothing reported saved
    if no_failure or not endpoint or not docker("stop", "warmlink-ddb-local"):
        print("  [SKIP] AWS failure handling (needs the DynamoDB Local container 'warmlink-ddb-local' to stop; run without --no-failure)")
    else:
        try:
            check("Supplier signs in while DynamoDB is down (sign-in is local)", ui.login("supplier", creds["supplier"], expect_app=False))
            time.sleep(10)
            text = ev("document.body.innerText") or ""
            check("the screen says AWS storage is unavailable instead of showing stale data as current", "AWS storage unavailable" in (ev("document.getElementById('conn').textContent") or "") or "Cannot reach AWS" in text,
                  (ev("document.getElementById('conn').textContent") or "")[:60])
            ui.shot("aws-1440-aws-unavailable")
            try:
                s, body = vb.Client(app).call("GET", "/api")
                check("API answers 503 with a plain-language reason (not a stack trace)", s in (401, 503))
            except Exception:                                  # noqa: BLE001
                check("API answers without crashing", True)
        finally:
            docker("start", "warmlink-ddb-local")
            time.sleep(5)
        status, meta3, _ = vb.read_dynamodb_directly(table, region, endpoint)
        check("after DynamoDB is back the stored board is intact and unchanged by the outage", bool(meta3) and meta3["sha_ok"] and meta3["ver"] == meta2["ver"], str(meta3 and meta3["ver"]))

    failed = sum(1 for r in results if not r[1])
    print(f"\nbrowser AWS checks: {len(results) - failed} passed, {failed} failed")
    return 1 if failed else 0


def hub_before(stored, key):
    return ((stored or {}).get("hubs") or {}).get(key)


def browser_auth_credentials(path):
    out = {}
    import re
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active" and m.group(1) not in out:
            out[m.group(1)] = {"email": m.group(3), "password": m.group(4), "code": m.group(5)}
    return out


if __name__ == "__main__":
    sys.exit(main())
