"""Phase 5B.2 browser checks: the Approval Automation screen, officer review/override/revoke, the simulated scenarios, and the one-time-code
delivery flow in the volunteer and supplier screens, at 390, 768, 1024, 1440 and 1920 px.

Starts its OWN server in demo mode on a temporary demo folder (never the user's live files, never the repository's demo/ folder), with
--map-tiles none so no map tile is requested from any outside service, and WARMLINK_AUTO_DISPATCH left at the demo default. Drives headless
Chrome or Edge through the DevTools protocol (stdlib only). Everything exercised here is SIMULATED data: a pass says the interface works
against simulated operations. It is not a verification of real approvals, real deliveries or real notifications, and no message is sent.

usage:  py -3.12 -X utf8 -B tools\\browser_phase5b2.py [--out DIR] [--browser PATH]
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
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import browser_auth  # noqa: E402
import browser_check as bc  # noqa: E402
import demo  # noqa: E402
import bc_common  # noqa: E402
from bc_common import check, get_json, results  # noqa: E402
from browser_demo import credentials  # noqa: E402
from browser_routes import WIDTHS, all_credentials  # noqa: E402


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
        ev("(() => { const t = document.getElementById('toast'); if (t) t.hidden = true; })()")   # a leftover message would sit on top of the page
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
    count = lambda sel: ev(f"document.querySelectorAll({json.dumps(sel)}).length")  # noqa: E731
    doc = lambda: stores.store.get()  # noqa: E731
    version = lambda: doc()["version"]  # noqa: E731
    tab_click = lambda key: ev(f"document.querySelector('[data-au-tab={key}]').click()")  # noqa: E731

    def session(role_creds):
        bc_common.api_login(app, role_creds["email"], role_creds["password"])

    def api(path):
        return get_json(app + path)

    def scenario(key, timeout=120):
        """Run one simulated scenario from the screen and return the result panel text."""
        tab_click("scenarios")
        wait_for(f"!!document.querySelector('[data-au-scn={key}]')", 15)
        previous = text("#auScenarios [role=status] strong")
        click(f"[data-au-scn={key}]")
        ok = wait_for(f"(document.querySelector('#auScenarios [role=status] strong')?.innerText || '') !== {json.dumps(previous)} && !document.querySelector('#auScenarios [data-au-scn][disabled]')", timeout)
        return ok, text("#auScenarios")

    def submit_portal(values=None):
        ev("(() => { const f = document.getElementById('pentry'); const v = %s; for (const [k, x] of Object.entries(v)) f.elements[k].value = x; f.elements.confirmed.checked = true; f.requestSubmit(); })()" % json.dumps(values or {}))

    def overflow(label):
        ok, d = ui.overflow_ok()
        check(label, ok, json.dumps(d))

    ui.viewport(1440, 900)
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden", 15)
    ev("window.__errs = []; addEventListener('error', e => __errs.push(String(e.message))); addEventListener('unhandledrejection', e => __errs.push(String(e.reason)));")

    # ================================================================ officer: the Approval Automation screen
    check("officer signs in", ui.login("duty_officer", creds["duty_officer"]))
    ev("document.querySelectorAll('#nav .nav-grp').forEach(g => g.classList.add('open'))")
    check("the navigation lists Approval Automation", "Approval Automation" in ui.nav_labels())
    ui.goto("#automation")
    check("Approval Automation loads", wait_for("!!document.querySelector('nav.tabs')", 30))
    check("Demo Mode says everything here is simulated", "everything created here is simulated" in text("#view").lower() or "simulated" in text(".notice-card").lower())
    check("every section is a tab", count("nav.tabs .tab") >= 7 and "Simulated scenarios" in text("nav.tabs"), text("nav.tabs"))
    check("the outcome tiles show approved, pending, flagged, rejected, duplicate and escalated counts", count(".tile-btn") >= 6, str(count(".tile-btn")))
    check("the page shows no confidence percentage or probability", not re.search(r"\b\d+(\.\d+)?\s?%\s*(confidence|likely|probab)|probability|confidence score", text("#view"), re.I))
    check("the settings say the rules themselves are fixed", exists(".settings-card") and "rules themselves are fixed" in ev("document.querySelector('.settings-card').textContent").lower())
    shot("1440-approval-automation-empty")

    # ---------------------------------------------------------------- simulated scenarios, run from the screen
    ran = {}
    for key in ("auto_supplier", "unknown_supplier", "auth_request", "duplicate_volunteer", "pending_report", "urgent_escalation"):
        ok, body = scenario(key)
        ran[key] = body
        check(f"scenario {key} runs and is labelled SIMULATED", ok and "SIMULATED" in body, body[-300:])
    check("an unverified supplier is NOT approved automatically", "Pending verification" in ran["unknown_supplier"] or "pending" in ran["unknown_supplier"].lower())
    check("a verified, enrolled supplier IS approved automatically", "Automatically approved" in ran["auto_supplier"])
    check("a request through an officer-issued shelter link is verified automatically", "Automatically approved" in ran["auth_request"])
    check("a duplicate volunteer is held as a duplicate", "Duplicate" in ran["duplicate_volunteer"])
    check("a citizen report is never approved as demand", "Automatically approved" not in ran["pending_report"])
    check("an urgent unverified report is escalated, not rejected", "Urgent escalation" in ran["urgent_escalation"] and "Rejected" not in ran["urgent_escalation"], ran["urgent_escalation"][-300:])
    shot("1440-simulated-scenarios")
    session(creds["duty_officer"])
    summary = api("/api/automation/summary")
    check("the dashboard counts reflect the scenarios just run", summary["buckets"]["auto_approved"] >= 2 and summary["buckets"]["pending_verification"] >= 1 and summary["buckets"]["duplicate"] >= 1, json.dumps(summary["buckets"]))
    check("every stored evaluation from the scenarios is flagged simulated", all(e["simulated"] for e in api("/api/automation/evaluations?bucket=&kind=&q=")["items"]))
    check("the audit trail has entries for the evaluations", any(a["action"] == "evaluated" for a in api("/api/automation/audit")["audit"]))

    # ---------------------------------------------------------------- decisions: filter, read the rules, override, revoke
    tab_click("decisions")
    check("the Decisions tab lists the evaluations", wait_for("document.querySelectorAll('#view table tbody tr').length >= 4", 20))
    ev("document.querySelector('[data-au-bucket=pending_verification]').click()")
    check("choosing the Pending verification tile filters the list", wait_for("[...document.querySelectorAll('#view table tbody tr')].every(r => /Pending verification/.test(r.innerText)) && document.querySelectorAll('#view table tbody tr').length >= 1", 20))
    ev("[...document.querySelectorAll('#view table tbody tr')].find(r => /Supplier registration/.test(r.innerText)).querySelector('[data-au-open]').click()")
    check("Review shows the rule table with every rule and 'n of m rules passed'", wait_for("!!document.getElementById('auDetail') && /\\d+ of \\d+ rules passed/.test(document.getElementById('auDetail').innerText)", 20))
    detail = text("#auDetail")
    check("the detail gives the explanation and the required next action", "Next" in detail or "next action" in detail.lower())
    check("the detail shows pass and fail marks per rule", count("#auDetail table tbody tr") >= 5)
    eid = ev("document.querySelector('[data-au-act=approve]')?.dataset.id || ''")
    shot("1440-decision-detail")
    click("[data-au-act=approve]")
    check("override opens a form that requires a reason and an attestation", wait_for("document.getElementById('dmForm').open", 5) and exists("#dmEntry [name=reason]") and not ev("document.getElementById('dmAttestRow').hidden"))
    ev("document.getElementById('dmEntry').elements.reason.value = 'ok'; document.getElementById('dmEntry').elements.attested.checked = true; document.getElementById('dmEntry').requestSubmit()")
    check("a reason that is too short is refused", wait_for("document.getElementById('dmForm').open", 3) and api(f"/api/automation/evaluation?id={eid}")["state"] == "active")
    ui.fill("dmEntry", {"reason": "Called the registrar and checked the certificate during the browser check", "attested": True})
    ui.submit("dmEntry")
    check("the override is recorded", wait_for("!document.getElementById('dmForm').open", 15))
    after = api(f"/api/automation/evaluation?id={eid}")
    check("the evaluation is marked overridden with the officer and reason", after["state"] == "overridden" and "registrar" in after["review"]["reason"] and after["review"]["by"], json.dumps(after.get("review")))
    check("the original rule outcome is kept after the override", after["decision"] in ("pending_verification", "flagged", "duplicate", "escalated"), after["decision"])

    ev("document.querySelector('[data-au-bucket=auto_approved]').click()")
    wait_for("[...document.querySelectorAll('#view table tbody tr')].length >= 1 && [...document.querySelectorAll('#view table tbody tr')].every(r => /Automatically approved/.test(r.innerText))", 20)
    ev("[...document.querySelectorAll('#view table tbody tr')].find(r => /Supplier registration/.test(r.innerText))?.querySelector('[data-au-open]').click()")
    wait_for("!!document.getElementById('auDetail')", 20)
    has_revoke = wait_for("!!document.querySelector('[data-au-act=revoke]')", 10)
    check("an automatic approval can be revoked", has_revoke)
    if has_revoke:
        rid = ev("document.querySelector('[data-au-act=revoke]').dataset.id")
        click("[data-au-act=revoke]")
        wait_for("document.getElementById('dmForm').open", 5)
        ui.fill("dmEntry", {"reason": "Organisation could not be reached afterwards (browser check)", "attested": True})
        ui.submit("dmEntry")
        check("the revocation is recorded", wait_for("!document.getElementById('dmForm').open", 15))
        check("the evaluation is marked revoked", api(f"/api/automation/evaluation?id={rid}")["state"] == "revoked")

    # ---------------------------------------------------------------- organisations, stock provenance, dispatch, delivery, audit
    tab_click("orgs")
    check("Verified organisations lists the organisations with evidence", wait_for("!!document.querySelector('[data-au-enrol]')", 20) and "Registration" in text("#view"))
    click("[data-au-enrol]")
    check("an officer can issue a single-use enrolment code, shown once", wait_for("/ENR-[A-Z0-9]+/.test(document.getElementById('view').innerText)", 20))
    shot("1440-verified-organisations")
    tab_click("stock")
    check("Stock provenance distinguishes supplier-reported from physically verified stock", wait_for("!!document.querySelector('[data-au-verify-stock]')", 20) and "provenance" in text("#view").lower(), text("#view")[300:700])
    tab_click("dispatch")
    check("Dispatch states that it never claims a pickup for a volunteer", wait_for("(document.getElementById('view').innerText || '').includes('never claims a pickup')", 20))
    wait_for("!!document.querySelector('[data-au-dispatch]')", 20)
    click("[data-au-dispatch]")
    check("Re-plan now runs without error", wait_for("!document.querySelector('[data-au-dispatch][disabled]') && !document.querySelector('.inline-err')", 120))
    shot("1440-dispatch")
    tab_click("delivery")
    check("Delivery verification says codes are never shown to the officer and GPS never confirms", wait_for("(document.getElementById('view').innerText || '').includes('GPS never confirms')", 20))
    tab_click("audit")
    check("the Audit trail lists events and says entries are only ever added", wait_for("document.querySelectorAll('#view table tbody tr').length >= 5 && document.getElementById('view').innerText.toLowerCase().includes('only ever added')", 20), f"rows={count('#view table tbody tr')} view starts: " + text("#view")[:300].replace("\n", " | "))
    check("the audit trail shows no password or one-time code", not re.search(r"ENR-[A-Z0-9]{6,}|Test-only|password", text("#view"), re.I))

    # ---------------------------------------------------------------- Approval Requests shows the evaluation next to the pending account
    ui.goto("#approvals")
    check("Approval Requests still works", wait_for("!!document.querySelector('#view')", 20))

    # ---------------------------------------------------------------- widths
    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        for key in ("decisions", "scenarios"):
            ui.goto("#automation")
            wait_for("!!document.querySelector('nav.tabs')", 20)
            tab_click(key)
            time.sleep(0.5)
            overflow(f"Approval Automation ({key}) has no horizontal page overflow at {w}px")
        if w == 390:
            shot("390-approval-automation")
        if w == 768:
            shot("768-approval-automation")
    ui.viewport(1440, 900)
    check("no JavaScript errors on the officer pages", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
    ui.logout()

    # ================================================================ one-time-code delivery flow, volunteer and supplier screens
    bc_common.api_login(app, creds["duty_officer"]["email"], creds["duty_officer"]["password"])
    officer_code = creds["duty_officer"]["code"]
    volunteers = [c for c, v in by_code.items() if c.startswith("dv-") and c in doc()["volunteers"] and c not in doc()["trips"]]
    chosen = None
    tried = []
    for pid, p in sorted(doc()["pickups"].items()):
        if p["status"] != "open":
            continue
        owner = stores.auth.owner_of("hub", p["hub"])
        acct = stores.auth.get(owner) if owner else None
        if not acct or acct.role != "supplier" or acct.code.casefold() not in by_code:
            continue
        for who in volunteers:
            cmd = {"action": "assign", "pickup": pid, "driver": who, "id": str(uuid.uuid4()), "version": version(), "by": officer_code, "confirmed": True,
                   "item": "blankets", "city": "delhi", "reason": "Duty Officer decision during the browser check"}
            for verify in (False, True):
                body_ = {**cmd, "id": str(uuid.uuid4()), "manual_verification": {"confirmed": True, "reason": "Starting point confirmed by phone during the browser check"}} if verify else cmd
                try:
                    bc_common.officer_post(app, "/api", body_)
                    chosen = (pid, who, acct)
                    break
                except Exception as e:  # noqa: BLE001
                    text_ = e.read().decode("utf-8", "replace")[:200] if hasattr(e, "read") else ""
                    tried.append(f"{who}->{pid}: {text_[:90]}")
                    if "manual_verification_required" not in text_:
                        break
            if chosen:
                break
        if chosen:
            break
    check("an officer assigns a pickup to a volunteer who has an account, at a collection point that has a supplier account", chosen is not None, "; ".join(tried[:3]))
    if chosen:
        pid, who, sup_acct = chosen
        vol_creds, sup_creds = by_code[who], by_code[sup_acct.code.casefold()]
        trip = next(t for k, t in doc()["trips"].items() if t.get("pickup") == pid)
        unit, qty = trip["id"], trip["qty"]
        check("the delivery is reserved for the volunteer", trip["state"] == "reserved")

        check("the volunteer signs in", ui.login("volunteer", vol_creds))
        ui.goto("#active")
        check("the volunteer sees a six-digit single-use handover code", wait_for("/^\\d{6}$/.test((document.querySelector('[data-handover-code]')?.innerText || '').trim())", 30))
        shown = text("[data-handover-code]").strip()
        stored = [str(v) for r in stores.approvals.read("SELECT * FROM otp") for v in dict(r).values()]
        check("the code on screen is the live code for this delivery and is not stored in clear", stores.approvals.otp_code(stores.approvals.otp_ensure(unit, "handover")) == shown
              and shown not in stored)
        shot("1440-volunteer-handover-code")
        for w, h, mobile in WIDTHS:
            ui.viewport(w, h, mobile)
            ui.goto("#active")
            wait_for("!!document.querySelector('[data-handover-code]')", 20)
            time.sleep(0.4)
            overflow(f"the handover code card has no horizontal page overflow at {w}px")
            if w == 390:
                shot("390-volunteer-handover-code")
        ui.viewport(1440, 900)
        ui.goto("#active")
        wait_for("!!document.querySelector('[data-v=pick]')", 20)
        before = version()
        click("[data-v=pick]")
        check("collection opens a form and asks the volunteer for the quantity received", wait_for("document.getElementById('pform').open", 5) and exists("#pentry [name=quantity]"))
        submit_portal()
        check("the volunteer's confirmation alone does not move the goods", wait_for("!document.getElementById('pform').open", 15) and doc()["trips"].get(who, {}).get("state") == "reserved")
        check("nothing was written to the ledger yet", version() == before)
        ui.logout()

        check("the supplier signs in", ui.login("supplier", sup_creds))
        ui.goto("#handover")
        check("Handover Confirmation offers the code form", wait_for("!!document.querySelector('[data-p=handover]')", 30))
        view_text = text("#view")
        at = view_text.find(shown)
        where = ev("(() => { const e = document.querySelector('[data-handover-code]'); if (!e) return ''; let p = e, path = []; while (p && p.id !== 'view' && path.length < 6) { path.push(p.tagName + (p.id ? '#' + p.id : '')); p = p.parentElement; } return path.join('<') + ' text=' + (e.innerText || '').slice(0, 20); })()")
        body_text = ev("document.body.innerText")
        check("the supplier's screen does not show the volunteer's code", not exists("#view [data-handover-code]") and at < 0 and shown not in body_text,
              f"element: {where}; code in page text: {shown in body_text}")
        buttons = ev("JSON.stringify([...document.querySelectorAll('[data-p=handover],[data-p=trip-handover]')].map(b => b.dataset.p + ':' + b.dataset.id))")
        jid = trip.get("journey") or unit
        sel = f"[data-p=handover][data-id={json.dumps(unit)}], [data-p=trip-handover][data-id={json.dumps(jid)}]"
        check("the supplier's list has a confirm button for exactly this delivery", exists(sel), f"buttons {buttons}, wanted {unit} / {jid}")
        click(sel)
        wait_for("document.getElementById('pform').open", 5)
        check("the form asks for the volunteer's code and the quantity handed over", exists("#pentry [name=code]") and exists("#pentry [name=quantity]"))
        shot("1440-supplier-handover-form")
        wrong = "000000" if shown != "000000" else "111111"
        submit_portal({"code": wrong})
        check("a wrong code is refused with a plain message", wait_for("(document.getElementById('pformError')?.innerText || '').toLowerCase().includes('not correct')", 15), text("#pformError"))
        check("nothing moved after the wrong code", doc()["trips"].get(who, {}).get("state") == "reserved")
        submit_portal({"code": shown})
        check("the right code completes the handover", wait_for("!document.getElementById('pform').open", 20))
        time.sleep(1.0)
        rows = [dict(r) for r in stores.approvals.read("SELECT unit, stage, party, qty, result FROM stage")]
        check("the goods are now in transit", doc()["trips"].get(who, {}).get("state") == "moving", json.dumps({"trip": doc()["trips"].get(who), "stage": rows})[:500] + " | " + text("#pformError"))
        ui.logout()

        # shelter receipt code: shown on the requester's tracking page; the integration tests cover that page, here it is read from the store
        check("the volunteer signs in again", ui.login("volunteer", vol_creds))
        ui.goto("#active")
        wait_for("!!document.querySelector('[data-v=receive]')", 30)
        r1 = stores.approvals.otp_code(stores.approvals.otp_ensure(unit, "receipt"))
        part = max(1, qty // 2)
        click("[data-v=receive]")
        wait_for("document.getElementById('pform').open", 5)
        submit_portal({"code": r1, "quantity": part})
        check("a partial receipt is accepted", wait_for("!document.getElementById('pform').open", 20))
        left = qty - part
        t_now = next((t for t in doc()["trips"].values() if t["id"] == unit), None)
        check("the ledger shows exactly the partial quantity delivered and the rest still carried", t_now is not None and t_now.get("delivered") == part and t_now["state"] == "moving", json.dumps(t_now)[:200])
        r2 = stores.approvals.otp_code(stores.approvals.otp_ensure(unit, "receipt"))
        check("a partial receipt rotates the shelter's code", r2 != r1)
        ui.goto("#active")
        wait_for("!!document.querySelector('[data-v=receive]')", 20)
        time.sleep(1.0)
        click("[data-v=receive]")
        check("the receipt form opens again for the rest of the delivery", wait_for("document.getElementById('pform').open", 10), text("#view")[:300].replace("\n", " | "))
        formstate = lambda: ev("(() => { const f = document.getElementById('pentry'); return JSON.stringify({open: document.getElementById('pform').open, valid: f.checkValidity(), q: f.elements.quantity?.value, max: f.elements.quantity?.max, code: f.elements.code?.value, ok: f.elements.confirmed.checked, err: document.getElementById('pformError').innerText, save: document.getElementById('pformSave').innerText}); })()")  # noqa: E731
        # the same code with the same quantity is an idempotent retry (answered from the first outcome); a different quantity is not
        replay_qty = left - 1 if left > 1 else left
        check("the replay uses a different quantity from the first receipt", replay_qty != part, f"first {part}, replay {replay_qty}")
        submit_portal({"code": r1, "quantity": replay_qty})
        check("the spent first code cannot be replayed for the rest", wait_for("(document.getElementById('pformError')?.innerText || '').length > 0", 15), f"replay qty {replay_qty}; " + formstate() + " otp=" + json.dumps(stores.approvals.read("SELECT stage, seq, attempts, used_at IS NOT NULL AS used, locked FROM otp WHERE unit=?", (unit,))) + " audit=" + json.dumps([a["action"] for a in stores.approvals.read("SELECT action FROM audit ORDER BY rowid DESC LIMIT 4")]))
        check("the replay changed nothing", next((t for t in doc()["trips"].values() if t["id"] == unit), {}).get("delivered") == part)
        submit_portal({"code": r2, "quantity": left})
        check("the new code finishes the delivery", wait_for("!document.getElementById('pform').open", 20) and sum(h.get("delivered", 0) for h in doc()["history"] if h["id"] == unit) == qty,
              f"wanted qty {left}; " + formstate())
        check("the delivery is complete in the history, once", sum(1 for h in doc()["history"] if h["id"] == unit) == 1 and sum(h.get("delivered", 0) for h in doc()["history"] if h["id"] == unit) == qty)
        check("no JavaScript errors in the volunteer and supplier views", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
        ui.logout()
        check("officer signs in to see the delivery codes tab", ui.login("duty_officer", creds["duty_officer"]))
        ui.goto("#automation")
        wait_for("!!document.querySelector('nav.tabs')", 20)
        tab_click("audit")
        check("the audit trail records the handover and the receipts", wait_for("/handover confirmed by supplier/.test(document.getElementById('view').innerText) && /receipt/i.test(document.getElementById('view').innerText)", 20))
        shot("1440-audit-trail")
        ui.logout()
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "warmlink-browser-5b2"))
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in bc.BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="warmlink-5b2-check-"))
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
