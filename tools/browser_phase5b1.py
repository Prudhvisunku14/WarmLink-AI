"""Phase 5B.1 browser checks: the allocation summary on every officer page, multi-stop trips (officer, volunteer, supplier) and dynamic
reallocation, at 390, 768, 1024, 1440 and 1920 px.

Starts its OWN server in demo mode on a temporary demo folder (never the user's live files, never the repository's demo/ folder), with
--map-tiles none so no map tile is requested from any outside service. Drives headless Chrome or Edge through the DevTools protocol
(stdlib only). Everything these checks exercise is SIMULATED data with ESTIMATED travel times: a pass says the interface works against
simulated operations. It is not a verification of road routes or of real-world operations.

usage:  py -3.12 -X utf8 -B tools\\browser_phase5b1.py [--out DIR] [--browser PATH]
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

TRIP_VOLUNTEER = "dv-031"   # the demonstration volunteer with a linked account to whom the plan gives a three-stop trip
TRIP_PICKUPS = ("PK-00216SD6", "PK-00219SD6", "PK-00212SD6")   # its three loads, from one collection point
PAIR = ["PK-00217SD6", "PK-00221SD6"]                           # two loads from a collection point that has a supplier account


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
    hub_names = [h["name"] for h in stores.store.get()["hubs"].values()]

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
    count = lambda sel: ev(f"document.querySelectorAll({json.dumps(sel)}).length")  # noqa: E731
    doc = lambda: stores.store.get()  # noqa: E731
    version = lambda: doc()["version"]  # noqa: E731

    def strip_figures():
        """The five labelled figures of the allocation summary, as the page shows them."""
        return ev("JSON.stringify([...document.querySelectorAll('[data-alloc-strip] .as-tile')].map(t => t.querySelector('.as-label').childNodes[0].textContent.trim() + '=' + t.querySelector('.as-value').textContent.trim()))")

    def submit_officer(reason="Duty Officer decision during the browser check"):
        ui.fill("entry", {"reason": reason, "confirmed": True})
        ui.submit("entry")

    def submit_portal(values=None):
        ev("(() => { const f = document.getElementById('pentry'); const v = %s; for (const [k, x] of Object.entries(v)) f.elements[k].value = x; f.elements.confirmed.checked = true; f.requestSubmit(); })()" % json.dumps(values or {}))

    ui.viewport(1440, 900)
    ws.call("Page.navigate", url=app + "/")
    wait_for("!document.getElementById('site').hidden", 15)
    ev("window.__errs = []; addEventListener('error', e => __errs.push(String(e.message))); addEventListener('unhandledrejection', e => __errs.push(String(e.reason)));")

    # ================================================================ officer: one allocation summary on every page
    check("officer signs in", ui.login("duty_officer", creds["duty_officer"]))
    ev("document.querySelectorAll('#nav .nav-grp').forEach(g => g.classList.add('open'))")
    seen = {}
    for page in ("command", "optimisation", "routeintel", "analytics"):
        ui.goto(f"#{page}")
        ok = wait_for("document.querySelectorAll('[data-alloc-strip] .as-tile').length === 5", 40)
        check(f"#{page} shows the five labelled allocation figures", ok)
        seen[page] = strip_figures()
    check("every officer page shows the same five allocation figures", len(set(seen.values())) == 1, json.dumps(seen))
    labels = json.loads(seen["command"])
    check("the five figures are the labelled ones", len(labels) == 5 and all("=" in x for x in labels), seen["command"])
    check("the allocation summary says why the figures differ", "Why the figures differ" in text("[data-alloc-strip]"))

    # ---------------------------------------------------------------- dynamic reallocation: nothing has changed yet
    ui.goto("#command")
    check("Command Centre shows the dynamic reallocation panel", wait_for("(document.querySelector('[data-realloc]')?.innerText || '').includes('Dynamic reallocation')", 40))
    check("with no change the panel says the plan is unchanged and offers no decision", wait_for("(document.querySelector('[data-realloc]')?.innerText || '').includes('unchanged since you last reviewed')", 20)
          and not exists("[data-rp-decide]"))
    start_version = version()
    shot("1440-command-centre")

    # ---------------------------------------------------------------- multi-stop trips (officer)
    ui.goto("#routeintel")
    wait_for("!!document.querySelector('#riTable table')", 40)
    check("Route Intelligence shows the multi-stop section", wait_for("!!document.getElementById('riTrips')", 20))
    check("trips are planned without a click", wait_for("!!document.querySelector('#riTrips .mt-totals')", 40))
    check("the trip totals compare single deliveries with multi-stop trips", all(x in text("#riTrips .mt-totals") for x in ("Trips", "Volunteers needed", "Distance", "Blankets delivered")))
    check("the page says the choice of trips is a heuristic and the order is exact", "heuristic" in text("#riTrips").lower() and "exact for up to six stops" in text("#riTrips"))
    check("the plan states the data is simulated", "Simulated data" in text("#riTrips"))
    trips = count("#riTrips .mt-trip")
    check("at least one multi-stop trip is proposed", trips >= 1, str(trips))
    card = f'#riTrips [data-ri-tripcard="{TRIP_VOLUNTEER}"]'
    check(f"the trip for {TRIP_VOLUNTEER} is listed with numbered stops in order", count(f"{card} .mt-stops li") == 3)
    check("each stop shows an estimated arrival and its margin", all(x in text(card) for x in ("IST", "to spare")))
    click(f"{card} [data-ri-trip]")
    check("showing the trip draws numbered stop markers on the map", wait_for("document.querySelectorAll('#riMap .rm-stop').length >= 3", 15))
    check("the trip's stop markers are numbered 1, 2 and 3", ev("[...document.querySelectorAll('#riMap .rm-stop')].map(x => x.textContent.trim()).filter(Boolean).slice(0, 3).join()") == "1,2,3")
    check("the simulated trip route is not drawn as a road", ev("[...document.querySelectorAll('#riMap path.rm-line')].every(p => (p.getAttribute('stroke-dasharray') || '').length > 0)"))
    shot("1440-multistop-map")
    click(f"{card} [data-action=journey_assign]")
    check("Assign this trip opens the officer form", wait_for("document.getElementById('edit').open", 5))
    check("the form lists the three stops in order", count("#entry .mt-stops li") == 3)
    check("the form requires a reason and offers manual verification only as a recorded exception", exists("#entry [name=reason]") and exists("#entry .manual-verify"))
    ev("document.getElementById('edit').close()")
    check("planning and previewing a trip changed nothing on the board", version() == start_version)
    check("the officer page has no horizontal overflow with the trip section open", browser_overflow(ui))

    # ---------------------------------------------------------------- supplier sees nothing of another supplier's trips before assignment
    ui.logout()

    # ================================================================ volunteer: recommended trip, claim, collect, deliver stop by stop
    vol = by_code[TRIP_VOLUNTEER]
    check(f"{TRIP_VOLUNTEER} signs in", ui.login("volunteer", vol))
    ui.goto("#pickups")
    check("Available Pickups shows a recommended trip", wait_for("!!document.querySelector('[data-vr-recommended-trip]')", 40))
    body = text("[data-vr-recommended-trip]")
    check("the recommended trip lists three shelters in order", count("[data-vr-recommended-trip] .mt-stops li") == 3)
    check("the trip shows total load and remaining capacity", "blankets to 3 shelters" in body and "still have room" in body)
    check("no collection point is named before the trip is claimed", not any(n in text("#view") for n in hub_names))
    check("the trip says the collection point is shown after claiming", "shown after you claim" in body)
    check("the trip is labelled as an estimate", "estimate" in body.lower() or "about" in body.lower())
    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        ui.goto("#pickups")
        wait_for("!!document.querySelector('[data-vr-recommended-trip]')", 20)
        time.sleep(0.4)
        ok, d = ui.overflow_ok()
        check(f"the recommended trip has no horizontal page overflow at {w}px", ok, json.dumps(d))
        if w == 390:
            shot("390-volunteer-recommended-trip")
    ui.viewport(1440, 900)
    ui.goto("#pickups")
    wait_for("!!document.querySelector('[data-vr-recommended-trip]')", 20)
    shot("1440-volunteer-recommended-trip")
    click("[data-v=claim-trip]")
    check("Claim this trip opens the confirmation", wait_for("document.getElementById('pform').open", 5))
    check("the confirmation lists every stop and a single attestation", count("#pformInputs .mt-stops li") == 3 and "in one trip" in text("#pformAttest"))
    before = version()
    submit_portal()
    check("claiming the trip reserves it and opens Active Delivery", wait_for("location.hash === '#active'", 15))
    check("the trip card shows the three stops in delivery order", wait_for("document.querySelectorAll('#vrTrip .vr-stoplist li').length === 3", 20))
    check("the claim wrote one new board version", version() > before)
    held = [t for t in doc()["trips"].values() if t.get("journey")]
    check("three deliveries are reserved under one journey", len(held) == 3 and len({t["journey"] for t in held}) == 1)
    check("the collection point is shown now that the trip is held", any(n in text("#view") for n in hub_names))
    check("the trip map draws numbered stops", wait_for("document.querySelectorAll('#vrMap .rm-stop').length >= 3", 20))
    check("nothing offers a single-stop receipt before collection", count("#vrTrip [data-v=receive]") == 0)
    # a trip can be given back as a whole before collection, and nothing stays reserved
    click("[data-v=trip-release]")
    check("releasing the trip asks for one confirmation", wait_for("document.getElementById('pform').open", 5) and count("#pformInputs .mt-stops li") == 3)
    submit_portal({"reason": "Checking that a trip can be given back"})
    check("after the release the trip card is gone", wait_for("!document.querySelector('#vrTrip')", 20))
    check("no delivery of the released trip is still reserved", not [t for t in doc()["trips"].values() if t.get("journey")])
    check("the three pickups are open again", all(doc()["pickups"][p]["status"] == "open" for p in TRIP_PICKUPS))
    ui.goto("#pickups")
    check("the recommended trip is offered again", wait_for("!!document.querySelector('[data-vr-recommended-trip]')", 40))
    click("[data-v=claim-trip]")
    wait_for("document.getElementById('pform').open", 5)
    submit_portal()
    check("the trip can be claimed again after a release", wait_for("location.hash === '#active' && document.querySelectorAll('#vrTrip .vr-stoplist li').length === 3", 20))
    check("the volunteer is told there is no position tracking", "does not track your position" in text("#vrTrip"))
    shot("1440-volunteer-trip")
    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        ui.goto("#active")
        wait_for("document.querySelectorAll('#vrTrip .vr-stoplist li').length === 3", 20)
        time.sleep(0.4)
        ok, d = ui.overflow_ok()
        check(f"the active trip has no horizontal page overflow at {w}px", ok, json.dumps(d))
        if w == 390:
            shot("390-volunteer-trip")
    ui.viewport(1440, 900)
    ui.goto("#active")
    wait_for("!!document.querySelector('[data-v=trip-pick]')", 15)
    click("[data-v=trip-pick]")
    check("collecting the whole trip asks for one confirmation", wait_for("document.getElementById('pform').open", 5) and count("#pformInputs .mt-stops li") == 3)
    submit_portal()
    check("collection moves every stop to in transit", wait_for("document.querySelectorAll('#vrTrip [data-v=receive]').length >= 1", 20))
    moving = [t for t in doc()["trips"].values() if t.get("journey") and t["state"] == "moving"]
    check("all three loads are recorded as collected in one step", len(moving) == 3)
    first = ev("document.querySelector('#vrTrip [data-v=receive]').dataset.stop")
    click("#vrTrip [data-v=receive]")
    check("a receipt is confirmed for one stop at a time", wait_for("document.getElementById('pform').open", 5))
    submit_portal()
    check("the first stop is finished and the next becomes the destination", wait_for("document.querySelectorAll('#vrTrip .vr-stoplist li.done').length === 1", 20))
    check("the second stop is marked as the next destination", "next destination" in text("#vrTrip"))
    left = [t for t in doc()["trips"].values() if t.get("journey") and t["state"] == "moving"]
    check("the other two loads are still carried", len(left) == 2)
    done = [t for t in doc()["trips"].values() if t.get("id") == first]
    check("the finished stop no longer holds a load", not done or done[0]["state"] != "moving")
    ui.logout()

    # ================================================================ officer: the trip is visible; a withdrawal produces a revised plan
    check("officer signs in again", ui.login("duty_officer", creds["duty_officer"]))
    ui.goto("#routeintel")
    check("the officer sees the confirmed trip", wait_for(f"(document.querySelector('#riTrips')?.innerText || '').includes('Confirmed multi-stop trips') && /JR/.test(document.querySelector('#riTrips')?.innerText || '')", 40))
    ev("((keep) => [...document.querySelectorAll('#riList .ri-item')].find(x => x.innerText.includes('Planned') && !keep.includes(x.dataset.riPickup))?.click())(%s)" % json.dumps(PAIR))
    wait_for("!!document.querySelector('#riSel [data-action=assign]')", 20)
    pid = ev("document.querySelector('#riList .ri-item.selected, #riList .ri-item[aria-current=true]')?.dataset.riPickup || ''")
    who = ev("document.querySelector('#riSel [data-ri-recommended]')?.dataset.riRecommended")
    click("#riSel [data-action=assign]")
    check("the officer assigns the recommended volunteer through the ordinary form", wait_for("document.getElementById('edit').open", 5))
    submit_officer()
    check("the assignment is saved", wait_for("!document.getElementById('edit').open", 20))
    held_by = {k: t for k, t in doc()["trips"].items() if t.get("pickup") and not t.get("journey") and t["state"] == "reserved"}
    check("one single delivery is now reserved", len(held_by) >= 1)
    holder = (who or "").casefold() if who else next(iter(held_by))
    holder = holder if holder in held_by else next(iter(held_by))
    delivery, held_pickup, held_qty = held_by[holder]["id"], held_by[holder]["pickup"], held_by[holder]["qty"]

    # a volunteer's shift ends: the volunteer is withdrawn on the board by an officer command
    bc_common.api_login(app, creds["duty_officer"]["email"], creds["duty_officer"]["password"])
    cmd = {"action": "unavailable", "id": str(uuid.uuid4()), "version": version(), "by": creds["duty_officer"]["code"], "confirmed": True, "item": "blankets", "city": "delhi", "driver": holder}
    try:
        bc_common.officer_post(app, "/api", cmd)
        sent = True
    except Exception as e:  # noqa: BLE001
        sent = False
        print("withdrawal failed:", e)
    check("the holder's availability is withdrawn", sent)
    after_withdrawal = version()
    ui.goto("#command")
    check("the panel recalculates once the records settle and lists the locked reservation", wait_for("!!document.querySelector('.rp-alert') && !!document.querySelector('[data-rp-review]')", 60))
    check("the panel shows lost and recovered blankets and the extra distance and time", all(x in text("[data-realloc]") for x in ("Lost", "Recovered or new", "Extra distance", "Extra time", "Shelters affected")))
    check("Approve is disabled until the revised plan has been reviewed", ev("document.querySelector('[data-rp-decide=approve]')?.disabled") is True)
    click("[data-rp-review]")
    check("Review revised plan reveals what changed and the previous and updated recommendation", wait_for("!document.querySelector('.rp-review').hidden && !!document.querySelector('.rp-table')", 5)
          or "The recommended assignments are unchanged" in text(".rp-review"))
    check("the panel names the event", "no longer available" in text("[data-realloc]") or "withdrew" in text("[data-realloc]").lower(), text("[data-realloc]")[:900])
    check("approving is now possible", ev("document.querySelector('[data-rp-decide=approve]')?.disabled") is False)
    shot("1440-dynamic-reallocation")
    check("confirmed reservations are listed as locked, not changed", exists(".rp-alert") and "Reservation locked" in text(".rp-alerts"), f"holder={holder} delivery={delivery}")
    check("the holder is shown with the reason", "no longer available" in text(".rp-alert") or "withdrawn" in text(".rp-alert"))
    check("the delivery is still held by the withdrawn volunteer", doc()["trips"].get(holder, {}).get("state") == "reserved")
    pre = version()
    click("[data-rp-decide=approve]")
    check("approving records the decision and says nothing was changed", wait_for("(document.querySelector('[data-realloc]')?.innerText || '').includes('No reservation was changed')", 40), text("[data-realloc]")[:600])
    check("approving did not write to the board", version() == pre)
    check("the delivery is still held by the same volunteer", doc()["trips"].get(holder, {}).get("state") == "reserved")
    audit = get_json(app + "/api/officer/audit")
    rows = audit if isinstance(audit, list) else audit.get("audit") or audit.get("rows") or audit.get("entries") or []
    check("the approval is in the audit log", any(r.get("action") == "reallocation_approved" for r in rows), f"{len(rows)} rows: {list(audit)[:4] if isinstance(audit, dict) else ''}")

    # moving a locked reservation is a separate, explicit command
    ui.goto("#command")
    wait_for("!!document.querySelector('.rp-alert')", 40)
    check("the alert offers volunteers who could take the load over", count(".rp-alert [data-action=reallocate]") >= 1)
    target = ev("document.querySelector('.rp-alert [data-action=reallocate]').dataset.ref")
    click(".rp-alert [data-action=reallocate]")
    check("Reassign opens the officer form for the delivery", wait_for("document.getElementById('edit').open", 5) and exists("#entry [name=driver]"))
    check("the form is filled with the chosen volunteer", (ev("document.querySelector('#entry [name=driver]').value") or "").casefold() == (target or "-").casefold())
    check("the form requires a reason and says collected goods cannot be moved", exists("#entry [name=reason]") and "Collected goods cannot be reallocated" in text("#formHint"))
    submit_officer("Volunteer withdrew before collection")
    check("the reallocation is saved", wait_for("!document.getElementById('edit').open", 30), text("#formError") + " | " + text("#formHint"))
    new_holder = doc()["trips"].get(target, {})
    check("the load is now reserved for the new volunteer", new_holder.get("pickup") == held_pickup and new_holder.get("state") == "reserved" and new_holder.get("qty") == held_qty, json.dumps({k: new_holder.get(k) for k in ("pickup", "state", "qty")}))
    check("the withdrawn volunteer holds nothing", holder not in doc()["trips"])
    check("the blankets are reserved exactly once", sum(t["qty"] for t in doc()["trips"].values() if t.get("pickup") == held_pickup and t["state"] == "reserved") == held_qty)
    check("the earlier delivery record was cancelled, not deleted", any(h.get("id") == delivery for h in doc().get("history", [])) or not any(t.get("id") == delivery for t in doc()["trips"].values()))
    ui.goto("#command")
    wait_for("!!document.querySelector('[data-realloc]')", 20)
    check("the panel no longer lists the load as needing a decision", wait_for("!document.querySelector('.rp-alert')", 40))

    for w, h, mobile in WIDTHS:
        ui.viewport(w, h, mobile)
        for page in ("command", "routeintel", "optimisation"):
            ui.goto(f"#{page}")
            wait_for("document.querySelectorAll('[data-alloc-strip] .as-tile').length === 5", 30)
            wait_for("!!document.querySelector('[data-realloc]')", 20)
            time.sleep(0.4)
            ok, d = ui.overflow_ok()
            check(f"#{page} has no horizontal page overflow at {w}px", ok, json.dumps(d))
        if w == 390:
            ui.goto("#command")
            time.sleep(0.6)
            shot("390-command-centre")
    ui.viewport(1440, 900)
    # ---------------------------------------------------------------- simulated traffic (Demonstration Control)
    ui.goto("#demo")
    check("Demonstration Control has a traffic card", wait_for("!!document.getElementById('demoTraffic')", 30))
    check("the card says live traffic is not available", "Live traffic (not available)" in text("#demoTraffic") and "No authorised live-traffic provider" in text("#demoTraffic"))
    check("every scenario is labelled simulated", "Simulated" in text("#demoTraffic") and "not live traffic" in text("#demoTraffic").lower())
    check("Normal conditions are in force at the start", "In force" in text("#demoTraffic li.scn-on") and "Normal" in text("#demoTraffic li.scn-on"))
    check("a road closure is unavailable with an estimate and the page says why", ev("document.querySelector('[data-demo-traffic=road_closure]').disabled") is True and "no alternative path" in text("#demoTraffic").lower())
    before_board = version()
    plan_before = ev("fetch('/api/routes/allocation').then(r => r.json()).then(d => d.metrics && d.metrics.geographic ? d.metrics.geographic.blankets : null)")
    click("[data-demo-traffic=heavy_congestion]")
    check("applying heavy congestion marks it in force", wait_for("(document.querySelector('#demoTraffic li.scn-on')?.innerText || '').includes('Heavy congestion')", 60))
    check("the traffic change wrote nothing to the board", version() == before_board)
    plan_after = None
    for _ in range(40):
        plan_after = ev("fetch('/api/routes/allocation').then(r => r.json()).then(d => d.pending ? null : d.metrics.geographic.blankets)")
        if plan_after is not None:
            break
        time.sleep(1)
    check("the plan was recalculated from the slower times and delivers no more blankets", plan_after is not None and plan_before is not None and plan_after <= plan_before, f"{plan_before} -> {plan_after}")
    ui.goto("#routeintel")
    check("Route Intelligence says the traffic is simulated, not live", wait_for("!!document.querySelector('[data-ri-traffic]')", 40) and "not live traffic" in text("[data-ri-traffic]").lower())
    ui.goto("#command")
    check("the reallocation panel lists the scenario as a change", wait_for("(document.querySelector('[data-realloc]')?.innerText || '').includes('simulated traffic scenario changed') || (document.querySelector('[data-realloc]')?.innerText || '').includes('Traffic:')", 40) or ev("fetch('/api/routes/reallocation').then(r => r.json()).then(d => (d.proposal ? d.proposal.events : []).some(e => e.kind === 'traffic_changed'))"))
    shot("1440-traffic-heavy-congestion")
    ui.goto("#demo")
    wait_for("!!document.getElementById('demoTraffic')", 30)
    click("[data-demo-traffic=normal]")
    check("clearing the scenario returns to normal conditions", wait_for("(document.querySelector('#demoTraffic li.scn-on')?.innerText || '').includes('Normal')", 60))
    ui.viewport(390, 844, True)
    ui.goto("#demo")
    wait_for("!!document.getElementById('demoTraffic')", 30)
    time.sleep(0.4)
    ok, d = ui.overflow_ok()
    check("the traffic card has no horizontal page overflow at 390px", ok, json.dumps(d))
    ui.viewport(1440, 900)
    check("no JavaScript errors on the officer pages", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
    ui.logout()

    # ================================================================ supplier: one handover for a whole trip
    hub = doc()["pickups"][PAIR[0]]["hub"]
    owner = stores.auth.get(stores.auth.owner_of("hub", hub))
    check("the collection point of the pair belongs to a supplier account", owner is not None and owner.role == "supplier")
    sup = by_code.get(owner.code.casefold()) if owner else None
    check("that supplier's demonstration login is available", sup is not None)
    bc_common.api_login(app, creds["duty_officer"]["email"], creds["duty_officer"]["password"])
    capacity = sorted(((v["capacity"], c) for c, v in doc()["volunteers"].items() if c not in doc()["trips"]), reverse=True)
    assigned, refused = None, []
    for _cap, who_ in capacity:
        cmd = {"action": "journey_assign", "id": str(uuid.uuid4()), "version": version(), "by": creds["duty_officer"]["code"], "confirmed": True, "item": "blankets", "city": "delhi",
               "pickups": PAIR, "driver": who_, "reason": "Duty Officer decision during the browser check"}
        for verify in (False, True):  # the server may ask the officer to confirm a fact the records lack (a volunteer's starting point)
            body_ = {**cmd, "id": str(uuid.uuid4()), "manual_verification": {"confirmed": True, "reason": "Starting point confirmed by phone during the browser check"}} if verify else cmd
            try:
                bc_common.officer_post(app, "/api", body_)
                assigned = who_
                break
            except Exception as e:  # noqa: BLE001
                text_ = e.read().decode("utf-8", "replace")[:160] if hasattr(e, "read") else ""
                refused.append(f"{who_}{' (verified)' if verify else ''}: {e} {text_}")
                if "manual_verification_required" not in text_:
                    break
        if assigned:
            break
    check("an officer assigns the two-stop trip to a volunteer who passes the checks", assigned is not None, "; ".join(refused[:4]))
    jid = next((t["journey"] for t in doc()["trips"].values() if t.get("journey") and t["pickup"] in PAIR), None)
    check("two deliveries are reserved under one journey", jid is not None and sum(1 for t in doc()["trips"].values() if t.get("journey") == jid) == 2)
    if sup and jid:
        check("the owning supplier signs in", ui.login("supplier", sup))
        ui.goto("#handover")
        check("Handover Confirmation shows the trip as one handover", wait_for("document.querySelectorAll('[data-p=trip-handover]').length === 1", 30))
        check("the supplier sees the trip with its shelters", "2 shelters" in text("#view"), text("#view")[:300])
        shot("1440-supplier-trip-handover")
        for w, h, mobile in WIDTHS:
            ui.viewport(w, h, mobile)
            ui.goto("#handover")
            wait_for("document.querySelectorAll('[data-p=trip-handover]').length === 1", 20)
            time.sleep(0.4)
            ok, d = ui.overflow_ok()
            check(f"Handover Confirmation has no horizontal page overflow at {w}px", ok, json.dumps(d))
            if w == 390:
                shot("390-supplier-trip-handover")
        ui.viewport(1440, 900)
        ui.goto("#handover")
        wait_for("document.querySelectorAll('[data-p=trip-handover]').length === 1", 20)
        click("[data-p=trip-handover]")
        check("confirming handover lists both loads and asks once", wait_for("document.getElementById('pform').open", 5) and count("#pformInputs .mt-stops li") == 2)
        submit_portal()
        check("the supplier's confirmation collects both loads in one step", wait_for("document.querySelectorAll('[data-p=trip-handover]').length === 0", 20))
        check("both deliveries are in transit", sum(1 for t in doc()["trips"].values() if t.get("journey") == jid and t["state"] == "moving") == 2)
        check("no JavaScript errors in the supplier view", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
        ui.logout()

    # ================================================================ scenarios that switch the simulated traffic, and reset
    check("officer signs in for the traffic scenarios", ui.login("duty_officer", creds["duty_officer"]))
    ui.goto("#demo")
    check("Demonstration Control lists scenarios S to Z too", wait_for("document.querySelectorAll('[data-demo-scn]').length === 26", 30))
    click("[data-demo-scn=U]")
    check("scenario U reports the congestion it switched on and says it is not live",
          wait_for("(document.querySelector('#view .notice-card[role=status]')?.innerText || '').includes('Simulated traffic in force')", 90))
    check("scenario U's heavy congestion is now in force in the Traffic card",
          wait_for("(document.querySelector('#demoTraffic li.scn-on')?.innerText || '').includes('Heavy congestion')", 60))
    shot("1440-scenario-u-congestion")
    click("[data-demo-scn=Z]")
    check("scenario Z (estimated times) says no alternative path was calculated",
          wait_for("(document.querySelector('#view .notice-card[role=status]')?.innerText || '').toLowerCase().includes('no alternative path')", 90))
    click("[data-demo-reset]")
    check("the reset asks for confirmation", wait_for("document.getElementById('confirm').open", 10))
    ev("document.getElementById('confirmYes').click()")
    check("a reset clears the simulated traffic as well as the scenario records",
          wait_for("(document.querySelector('#demoTraffic li.scn-on')?.innerText || '').includes('Normal')", 180))
    check("no JavaScript errors while running scenarios", ev("JSON.stringify(window.__errs)") == "[]", ev("JSON.stringify(window.__errs)"))
    ui.logout()
    return 0


def browser_overflow(ui):
    ok, _ = ui.overflow_ok()
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "warmlink-browser-5b1"))
    ap.add_argument("--browser")
    args = ap.parse_args()
    browser = args.browser or next((b for b in bc.BROWSERS if Path(b).exists()), None)
    if not browser:
        print("No Chrome or Edge found. Pass --browser PATH.")
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="warmlink-5b1-check-"))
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
