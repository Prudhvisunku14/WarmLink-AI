"""Phase 5.5B browser checks: public request / report / tracking pages and the Demand Management screens.

Imported by tools/browser_check.py. Everything is created in the TEMPORARY demand database of that run.
Submissions made here carry the FIX- prefix, are destroyed with the temp directory and are never used
as screenshots of real need. No request is ever verified, so the temporary board stays untouched.
"""

import json
import time

from bc_common import check, get_json
import browser_auth

OVERFLOW = browser_auth.OVERFLOW
VIEWPORTS = browser_auth.VIEWPORTS
DEMAND_ROUTES = {"demand": "Demand Overview", "incoming": "Incoming Requests", "reports": "Citizen Reports",
                 "queue": "Verification Queue", "verified": "Verified Requirements", "demandmap": "Demand Map"}
STATE = {}


def _posts(ev, path):
    return ev(f"performance.getEntriesByType('resource').filter(e => e.name.includes({json.dumps(path)}) && e.initiatorType === 'fetch').length")


def _fill(ui, values):
    ui.ev("(() => { const f = document.getElementById('pubForm'); const v = %s; for (const [k, x] of Object.entries(v)) { const el = f.elements[k];"
          " if (!el) throw new Error('no field ' + k); if (el.type === 'checkbox') el.checked = x; else { el.value = x; el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); } } })()"
          % json.dumps(values))


def _future(days):
    return time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + days * 86400))


def public_pages(ui, pub):
    ev, wait_for = ui.ev, ui.wait_for
    ui.viewport(1440, 900)
    ui.goto("#home")
    wait_for("!!document.getElementById('help')", 5)
    text = ev("document.getElementById('help').innerText") or ""
    check("landing page has the 'Need blankets or know someone who does?' section with two cards",
          "Need blankets or know someone who does?" in text and "Request Blankets" in text and "Report Someone in Need" in text, text[:120])
    check("the two public cards link to the request and report forms",
          ev("[...document.querySelectorAll('#help a')].map(a => a.getAttribute('href')).filter(h => ['#request', '#report'].includes(h)).sort().join(',')") == "#report,#request")
    check("the three role cards are still present", ev("document.querySelectorAll('.role-card').length") == 3)
    check("header nav reaches the public forms",
          ev("['#request', '#report'].every(h => !!document.querySelector('.site-nav a[href=\"' + h + '\"]'))"))
    text = ev("document.getElementById('site').innerText") or ""
    check("the public forms say they give no dashboard access",
          "no account" in text.lower() or "does not create an account" in text.lower() or "no sign" in text.lower() or "no dashboard" in text.lower(), "")

    # ---- Request Blankets
    ui.goto("#request")
    wait_for("!!document.getElementById('pubForm')", 6)
    names = ev("[...document.getElementById('pubForm').elements].map(e => e.name).filter(Boolean).join(',')")
    need = ("org_type", "area", "people", "usable", "requested", "incoming", "reason", "needed_by", "urgency", "designation",
            "contact_method", "accurate", "consent")
    check("request form has the organisation, requirement and verification fields", all(k in names for k in need), names)
    check("request form shows sections A, B and C", all(s in (ev("document.getElementById('site').innerText") or "").lower() for s in ("a. organisation", "b. requirement", "c. verification")))
    check("request form has a hidden honeypot and no pre-filled operational figures",
          ev("!!document.querySelector('#pubForm .hp input[name=website]')") and ev("['people','usable','requested','incoming'].every(n => document.getElementById('pubForm').elements[n].value === '')"))
    ev("(() => { const s = document.getElementById('pubForm').elements.org_type; s.value = 'government_shelter'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    wait_for("!document.getElementById('govBlock').hidden", 3)
    code = None
    if pub.get("shelters") and pub["shelters"]["rows"]:
        code = str(pub["shelters"]["rows"][0]["code"])
        ev(f"(() => {{ const q = document.getElementById('shelterQ'); q.focus(); q.value = {json.dumps(code)}; q.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
        check("the DUSIB picker searches the real shelter list by code",
              wait_for("document.querySelectorAll('#shelterList li').length >= 1 && !document.getElementById('shelterList').hidden", 4))
        ui.shot("1440-request-shelter-search")
        ev("document.querySelector('#shelterList button[data-pick]').click()")
        check("choosing a shelter shows its official name and code", wait_for(f"!document.getElementById('picked').hidden && document.getElementById('picked').textContent.includes({json.dumps(code)})", 3))
    else:
        check("with no public shelter list the picker is disabled and says so", ev("document.getElementById('shelterQ').disabled"))
    ev("(() => { const s = document.getElementById('pubForm').elements.org_type; s.value = 'ngo_shelter'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    check("a non-DUSIB organisation is asked for a name and told it is unverified",
          wait_for("!document.getElementById('manualBlock').hidden && !document.getElementById('unverifiedNote').hidden", 3))
    posts = _posts(ev, "/api/public/request")
    ev("document.getElementById('pubSubmit').click()")
    time.sleep(0.4)
    errs = ev("[...document.querySelectorAll('#pubForm .field-err')].filter(e => e.textContent.trim()).length")
    check("empty request shows field errors and sends nothing", errs >= 6 and _posts(ev, "/api/public/request") == posts, f"errors={errs}")
    check("the first invalid field receives focus", ev("document.activeElement && document.activeElement.getAttribute('aria-invalid') === 'true'"))
    _fill(ui, {"people": "40", "usable": "5", "requested": "9999", "reason": "Call me on 9876543210", "designation": "FIX-caretaker"})
    ev("document.getElementById('pubSubmit').click()")
    time.sleep(0.4)
    msgs = ev("[...document.querySelectorAll('#pubForm .field-err')].map(e => e.textContent).join(' | ')") or ""
    check("phone numbers in free text and absurd quantities are refused in the browser", "phone" in msgs.lower() and "ten blankets" in msgs.lower(), msgs[:200])
    ui.shot("1440-request-errors")
    ui.viewport(390, 844, True)
    ui.goto("#request")
    wait_for("!!document.getElementById('pubForm')", 5)
    ok, d = ui.overflow_ok()
    check("390px request form: no horizontal overflow", ok, json.dumps(d))
    check("390px request form: the primary button spans the form width",
          ev("(() => { const b = document.getElementById('pubSubmit').getBoundingClientRect(); return b.width > 200 && b.right <= innerWidth; })()"))
    ui.shot("390-request")
    ui.viewport(1440, 900)

    # ---- Report Someone in Need
    ui.ws.call("Page.navigate", url=ui.app + "/#report")
    wait_for("!!document.getElementById('pubForm') && document.getElementById('pubForm').dataset.kind === 'report'", 8)
    ev("window.__geo = 0; navigator.geolocation.getCurrentPosition = (ok, err) => { window.__geo++; err({code: 1, message: 'denied'}); }")
    names = ev("[...document.getElementById('pubForm').elements].map(e => e.name).filter(Boolean).join(',')")
    check("report form has location, people, assistance, time, notes and optional follow-up",
          all(k in names for k in ("location_type", "area", "landmark", "people", "assistance", "observed_at", "notes", "follow_up")), names)
    check("the report form has no photo, name or identity upload fields", ev("!document.querySelector('#pubForm input[type=file], #pubForm input[name*=name i], #pubForm input[name*=photo i]')"))
    check("the report page says it is not an emergency service", "emergency" in (ev("document.getElementById('site').innerText") or "").lower())
    time.sleep(0.5)
    check("geolocation is never requested automatically", ev("window.__geo") == 0)
    ev("document.getElementById('geoBtn').click()")
    check("geolocation is requested only after pressing the button, and a refusal falls back to typing",
          wait_for("window.__geo === 1 && document.getElementById('geoMsg').textContent.length > 5", 3), ev("document.getElementById('geoMsg').textContent"))
    ui.shot("1440-report-geo-fallback")
    ev("document.getElementById('pubSubmit').click()")
    time.sleep(0.4)
    check("empty report shows field errors and sends nothing",
          ev("[...document.querySelectorAll('#pubForm .field-err')].filter(e => e.textContent.trim()).length") >= 4 and _posts(ev, "/api/public/report") == 0)
    ev("document.getElementById('followUp').click()")
    check("follow-up contact fields appear only when requested", wait_for("!document.getElementById('followBlock').hidden", 2))
    ev("document.getElementById('followUp').click()")
    time.sleep(4)  # the server refuses a form submitted less than three seconds after it was opened
    _fill(ui, {"location_type": "bridge", "area": "FIX Area", "landmark": "FIX Landmark", "people": "4", "assistance": "blankets",
               "observed_at": time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() - 3600))})
    ev("document.getElementById('pubSubmit').click()")
    check("a valid report is accepted with a reference and the 'unverified lead' wording",
          wait_for("document.getElementById('site').innerText.includes('Report received')", 8))
    body = ev("document.getElementById('site').innerText") or ""
    ref = next((w for w in body.replace("\n", " ").split() if w.startswith("CR-")), "")
    check("the report confirmation shows a reference and states it is unverified", bool(ref) and "unverified" in body.lower(), ref)
    STATE["report"] = ref
    check("nothing about the submission is kept in browser storage",
          ev("JSON.stringify([localStorage, sessionStorage]) === '[{},{}]'") and "BR-" not in (ev("JSON.stringify({...localStorage})") or ""))

    # ---- submit one request, then track it
    ui.ws.call("Page.navigate", url=ui.app + "/#request")
    wait_for("!!document.getElementById('pubForm') && document.getElementById('pubForm').dataset.kind === 'request'", 8)
    time.sleep(4)
    ev("(() => { const s = document.getElementById('pubForm').elements.org_type; s.value = 'ngo_shelter'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    wait_for("!document.getElementById('manualBlock').hidden", 3)
    _fill(ui, {"name": "FIX Relief Trust", "area": "FIX Area", "people": "40", "usable": "5", "requested": "30", "incoming": "0",
               "reason": "FIX cold nights and worn blankets", "needed_by": _future(1), "urgency": "high", "designation": "FIX-caretaker",
               "contact_method": "phone", "contact": "9876543210", "accurate": True, "consent": True})
    ev("document.getElementById('pubSubmit').click()")
    check("a valid request is accepted", wait_for("document.getElementById('site').innerText.includes('Request received')", 8))
    body = ev("document.getElementById('site').innerText") or ""
    ref = next((w for w in body.replace("\n", " ").split() if w.startswith("BR-")), "")
    token = ev("(document.getElementById('trk') || {}).textContent") or ""
    check("the confirmation shows a reference and a private tracking code once",
          bool(ref) and len(token) >= 24 and "awaiting verification" in body.lower() and "does not guarantee" in body.lower(), ref)
    check("the confirmation does not repeat the contact detail", "9876543210" not in body)
    check("the tracking code is not kept in browser storage or the address bar",
          token not in (ev("JSON.stringify({...localStorage, ...sessionStorage})") or "") and token not in ev("location.href"))
    STATE["request"], STATE["token"] = ref, token
    ui.shot("1440-request-received")

    ui.goto("#track")
    wait_for("!!document.getElementById('trackForm')", 5)
    ui.fill("trackForm", {"reference": ref, "token": "wrong-code-wrong-code-wrong"})
    ui.submit("trackForm")
    wait_for("document.getElementById('pubError').textContent.length > 0", 4)
    wrong = ev("document.getElementById('pubError').textContent")
    ui.fill("trackForm", {"reference": "BR-00000000", "token": token})
    ui.submit("trackForm")
    time.sleep(0.8)
    other = ev("document.getElementById('pubError').textContent")
    check("a wrong code and a wrong reference give the same generic answer", wrong and wrong == other and "could not find" in wrong.lower(), f"{wrong!r}/{other!r}")
    ui.fill("trackForm", {"reference": ref, "token": token})
    ui.submit("trackForm")
    check("tracking with the reference and private code shows the status",
          wait_for("document.getElementById('trackResult').innerText.includes('Submitted')", 5))
    shown = ev("document.getElementById('trackResult').innerText") or ""
    check("tracking shows no contact details, officer names or internal notes", "9876543210" not in shown and "OFFICER" not in shown.upper().replace("OFFICERS", ""), shown[:160])
    ui.shot("1440-track-request")

    for hash_ in ("#request", "#report", "#track"):
        for w, h, mobile in VIEWPORTS:
            ui.viewport(w, h, mobile)
            ui.goto(hash_)
            time.sleep(0.25)
            ok, d = ui.overflow_ok()
            check(f"{w}px public {hash_}: no horizontal overflow", ok, json.dumps(d))
    ui.viewport(390, 844, True)
    ui.goto("#home")
    wait_for("!!document.getElementById('siteMenu')", 4)
    ev("document.getElementById('siteMenu').open = true")
    time.sleep(0.2)
    check("390px mobile menu offers both public forms and tracking, with Log in still in the header",
          ev("!!document.querySelector('.site-actions > a[href=\"#login\"]')") and ev("['#request', '#report', '#track'].every(h => !!document.querySelector('#siteMenu a[href=\"' + h + '\"]'))"))
    ui.shot("390-landing-menu")
    ev("document.getElementById('siteMenu').open = false")
    ui.viewport(1440, 900)

    # ---- the public endpoints give a signed-out visitor nothing else
    check("signed out: the officer demand endpoints are 401",
          all(browser_auth.status_anon(ui.app + "/api/demand/" + p) == 401 for p in ("summary", "requests", "reports", "priority", "map")))


def officer_screens(ui, app, post):
    ev, wait_for = ui.ev, ui.wait_for
    ui.viewport(1440, 900)
    if STATE.get("request"):
        r = post("/api/demand/act", {"op": "start", "ref": STATE["request"]})
        check("a Duty Officer starts verification (server-enforced lifecycle)", r.get("status") == "under_verification", json.dumps(r)[:120])
    for route, title in DEMAND_ROUTES.items():
        ui.goto("#" + route)
        check(f"Demand Management: #{route} opens '{title}'", wait_for(f"document.getElementById('pageTitle').textContent === {json.dumps(title)}", 6))
        wait_for("!document.querySelector('#view .skeleton, #view .loading')", 8)
        for w, h, mobile in VIEWPORTS:
            ui.viewport(w, h, mobile)
            time.sleep(0.25)
            ok, d = ui.overflow_ok()
            check(f"{w}px {title}: no horizontal overflow", ok, json.dumps(d))
        ui.viewport(1440, 900)

    ui.goto("#demand")
    wait_for("document.querySelectorAll('#view .dm-metrics .metric').length > 0", 8)
    check("Demand Overview shows its eleven metrics, including committed and remaining unallocated demand", ev("document.querySelectorAll('#view .dm-metrics .metric').length") == 11, str(ev("document.querySelectorAll('#view .dm-metrics .metric').length")))
    check("Demand Overview states that nothing is demand until verified", "verif" in (ev("document.getElementById('view').innerText") or "").lower())
    ui.shot("1440-demand-overview")

    ui.goto("#incoming")
    wait_for("!!document.querySelector('#view .dm-table, #view .dm-cards')", 8)
    page = ev("document.getElementById('view').innerText") or ""
    check("Incoming Requests lists the submitted request, unverified", STATE.get("request", "?") in page and "Under verification" in page, STATE.get("request", ""))
    check("Incoming Requests never shows the private contact detail", "9876543210" not in page)
    ui.shot("1440-incoming")

    ui.goto("#reports")
    wait_for("document.getElementById('view').innerText.includes('CR-')", 8)
    page = ev("document.getElementById('view').innerText") or ""
    check("Citizen Reports lists the report as an unverified lead", STATE.get("report", "?") in page and "unverified" in page.lower(), STATE.get("report", ""))
    ui.shot("1440-citizen-reports")

    ui.goto("#queue")
    wait_for("document.getElementById('view').innerText.includes('BR-')", 8)
    check("Verification Queue lists the request under verification", STATE.get("request", "?") in (ev("document.getElementById('view').innerText") or ""))
    ui.goto("#queue/" + STATE.get("request", ""))
    check("the verification workspace opens with the verify action",
          wait_for("[...document.querySelectorAll('#view button')].some(b => /verify/i.test(b.textContent))", 8))
    page = ev("document.getElementById('view').innerText") or ""
    check("the verification workspace keeps contact details hidden until an audited reveal", "9876543210" not in page)
    ui.shot("1440-verification-workspace")

    ui.goto("#verified")
    wait_for("document.getElementById('view').innerText.length > 50", 6)
    check("Verified Requirements shows an honest empty state (nothing verified yet)",
          ev("!!document.querySelector('#view .empty, #view .empty-state')") or "no verified" in (ev("document.getElementById('view').innerText") or "").lower())

    ui.goto("#demandmap")
    wait_for("document.getElementById('view').innerText.includes('Location not verified') || !!document.querySelector('#view .empty, #view .empty-state')", 8)
    page = ev("document.getElementById('view').innerText") or ""
    check("Demand Map shows no invented markers and says locations are not verified",
          ev("document.querySelectorAll('#view .map-marker, #view circle.mk').length") == 0 and "not verified" in page.lower(), page[:160])
    check("Demand Map offers the shelter list and a legend", "shelter list" in page.lower() and "legend" in page.lower() or ev("!!document.querySelector('#view .legend')"))
    ui.shot("1440-demand-map")

    ev("document.getElementById('bell').click()")
    time.sleep(0.5)
    check("the notification centre reflects real demand events", "verif" in (ev("document.getElementById('notif').innerText") or "").lower())
    ev("document.getElementById('bell').click()")

    ui.viewport(390, 844, True)
    ui.goto("#demand")
    wait_for("document.querySelectorAll('#view .dm-metrics .metric').length > 0", 6)
    ui.shot("390-demand-overview")
    ev("document.getElementById('menuBtn').click()")
    time.sleep(0.4)
    check("390px mobile navigation lists the Demand Management group",
          "DEMAND MANAGEMENT" in (ev("document.getElementById('nav').innerText") or "").upper())
    ui.shot("390-nav-demand")
    ev("document.getElementById('navClose').click()")
    ui.viewport(1440, 900)
    ui.goto("#requests")
    wait_for("document.getElementById('pageTitle').textContent === 'Shelter Requests'", 5)
    check("Shelter Requests explains that verified demand arrives via Demand Management",
          "demand management" in (ev("document.getElementById('view').innerText") or "").lower())
    ui.viewport(390, 844, True)
    ui.goto("#backups")
    wait_for("document.getElementById('pageTitle').textContent === 'Backup Recommendations'", 6)
    wait_for("document.querySelectorAll('#view .chk-main').length > 0", 6)
    ok, d = ui.overflow_ok()
    stacked = ev("[...document.querySelectorAll('#view .chk-main')].every(m => { const row = m.parentElement; const b = row.querySelector('a.btn, button.btn'); return !b || b.getBoundingClientRect().top >= m.getBoundingClientRect().bottom - 2; })")
    check("390px Backup Recommendations: no overflow and checklist buttons sit below their descriptions", ok and stacked, json.dumps(d))
    ui.shot("390-backups-checklist")
    ui.viewport(1440, 900)
