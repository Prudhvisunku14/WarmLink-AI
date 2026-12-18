"""Phase 5.5A browser checks: public site, sign-in, registration, role dashboards and
access control, driven through the real UI.

Imported by tools/browser_check.py. Accounts created here exist only in the temporary
authentication database of that run. No command that writes operational records is ever
sent: forms are opened and validated, then cancelled.
"""

import json
import time

from bc_common import OFFICER_EMAIL, PASSWORD, check, status_anon

SUPPLIER = {"email": "supplier-check@example.invalid", "password": "Supplier-Test-Pass-1"}
VOLUNTEER = {"email": "volunteer-check@example.invalid", "password": "Volunteer-Test-Pass-1"}
OFFICER2 = {"email": "officer2-check@example.invalid", "password": "Officer2-Test-Pass-1"}

CARDS = {
    "DUTY OFFICER": "Monitor shelters, coordinate relief and optimise blanket distribution.",
    "SUPPLIER": "Register blanket inventory and coordinate handovers.",
    "VOLUNTEER": "Discover pickups and deliver blankets.",
}
SUPPLIER_NAV = ["Dashboard", "My Organisation", "My Inventory", "Add Blanket Stock", "Pickup Requests", "Scheduled Collections",
                "Handover Confirmation", "Donation History", "Notifications", "Profile"]
VOLUNTEER_NAV = ["Dashboard", "Available Pickups", "My Availability", "My Assignments", "Active Delivery", "Delivery History",
                 "My Contributions", "Notifications", "Profile"]
OFFICER_NAV = ["Command Centre", "Live Shelter Intelligence", "Weather Monitoring", "Live Operations Map", "Operations Analytics", "Demand Overview", "Incoming Requests", "Citizen Reports",
               "Verification Queue", "Verified Requirements", "Demand Map", "Shelter Requirements", "Supplier Management",
               "Inventory Overview", "Volunteer Management", "Pickup Coordination", "Delivery Tracking", "Approval Requests", "Approval Automation",
               "Allocation Optimisation", "Route Intelligence", "Backup Recommendations", "What-If Simulator", "Operational Data Readiness", "CSV and JSON Imports",
               "Activity History", "Settings"]
VIEWPORTS = [(390, 844, True), (768, 1024, True), (1024, 768, False), (1440, 900, False), (1920, 1080, False)]
APP_READY = ("!document.getElementById('app').hidden && document.querySelectorAll('#nav a').length > 0 && "
             "!document.querySelector('#view .skeleton') && !!document.querySelector('#conn:not(.conn-wait)')")
OVERFLOW = "JSON.stringify({sw: document.documentElement.scrollWidth, iw: innerWidth})"


class UI:
    def __init__(self, app, ws, ev, wait_for, shot):
        self.app, self.ws, self.ev, self.wait_for, self.shot = app, ws, ev, wait_for, shot

    def viewport(self, w, h, mobile=False):
        self.ws.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=mobile)
        time.sleep(0.25)

    def fill(self, form, values):
        self.ev("(() => { const f = document.getElementById(%s); const v = %s; for (const [k, x] of Object.entries(v)) { const el = f.elements[k];"
                " if (!el) throw new Error('no field ' + k); if (el.type === 'checkbox') el.checked = x; else el.value = x; } })()"
                % (json.dumps(form), json.dumps(values)))

    def submit(self, form):
        self.ev(f"document.getElementById({json.dumps(form)}).requestSubmit()")

    def overflow_ok(self):
        d = json.loads(self.ev(OVERFLOW))
        return d["sw"] <= d["iw"] + 1, d

    def goto(self, hash_):
        self.ev(f"location.hash = {json.dumps(hash_)}")
        time.sleep(0.3)

    def login(self, role, creds, expect_app=True):
        self.goto(f"#login/{role}")
        self.wait_for("!!document.getElementById('authForm') && !document.getElementById('site').hidden", 8)
        self.fill("authForm", {"email": creds["email"], "password": creds["password"]})
        self.submit("authForm")
        if expect_app:
            return self.wait_for(APP_READY, 15)
        time.sleep(0.8)
        return True

    def logout(self):
        self.ev("document.getElementById('profileBtn').click()")
        self.wait_for("!document.getElementById('profileMenu').hidden", 3)
        self.ev("document.getElementById('logoutBtn').click()")
        return self.wait_for("!document.getElementById('site').hidden && document.getElementById('app').hidden", 8)

    def nav_labels(self):
        return self.ev("[...document.querySelectorAll('#nav a')].map(a => a.querySelector('.nav-label').textContent.trim())")


def public_site(ui, pub):
    """Signed out: landing page, protected endpoints, sign-in and registration forms."""
    app, ev, wait_for = ui.app, ui.ev, ui.wait_for
    ui.viewport(1440, 900)
    ui.ws.call("Page.navigate", url=app + "/")
    check("signed out: the public landing page opens, the dashboard shell stays hidden",
          wait_for("!document.getElementById('site').hidden && !!document.querySelector('.hero') && document.getElementById('app').hidden", 15))
    cards = ev("Object.fromEntries([...document.querySelectorAll('.role-card')].map(c => [c.querySelector('h3').textContent, c.querySelector('p').textContent]))")
    check("landing page has the three role cards with the specified wording", cards == CARDS, json.dumps(cards))
    text = ev("document.getElementById('site').innerText") or ""
    check("landing page states the mission and explains how WarmLink works",
          "WarmLink AI helps duty officers, suppliers and volunteers" in text and ev("document.querySelectorAll('#how li').length") == 4)
    check("landing page has no testimonials, impact claims or invented operational figures",
          not any(w in text.lower() for w in ("testimonial", "lives saved", "families helped", "blankets delivered", "trusted by")))
    check("landing page offers log in and register",
          ev("!!document.querySelector('.site-head a[href=\"#login\"]') && !document.querySelector('.site-head a[href=\"#register\"]') && !!document.querySelector('.hero a[href=\"#roles\"]')"))
    check("officer card offers log in only (no self-registration)",
          ev("[...document.querySelectorAll('.role-card')].map(c => c.querySelectorAll('a').length).join(',')") == "1,2,2")
    if pub.get("shelters"):
        wait_for("!!document.querySelector('#livePanel .stat')", 8)
        want = str(pub["shelters"]["counts"]["shelters"])
        got = (ev("document.querySelector('#livePanel .stat-value').textContent") or "").replace(",", "")
        check("live public shelter summary shows the real DUSIB figure", got == want, f"{got} vs {want}")
        check("data-freshness indicators are shown for both public sources",
              ev("document.querySelectorAll('#livePanel .chip').length") == 2
              and ev("[...document.querySelectorAll('#livePanel .chip .badge')].every(b => b.textContent.trim().length > 3)"))
        check("live weather is shown",
              wait_for("[...document.querySelectorAll('#livePanel .stat-label')].some(l => l.textContent.includes('Coldest hour'))", 3))
    else:
        check("with no public data the live panel says so and shows no figures", ev("document.getElementById('livePanel').innerText.includes('Unavailable')"))
    ui.shot("1440-landing")

    for path in ("/api", "/api/analysis", "/api/officer/directory", "/api/officer/audit", "/api/import/template?kind=inventory", "/api/auth/me"):
        c = status_anon(app + path)
        check(f"signed out: GET {path.split('?')[0]} is 401", c == 401, str(c))
    c = status_anon(app + "/api", data=b'{"action":"count"}', method="POST", headers={"Content-Type": "application/json", "Origin": app})
    check("signed out: POST /api is 401", c == 401, str(c))
    check("public endpoint stays public", status_anon(app + "/api/public") == 200)
    ui.goto("#command")
    check("signed out: opening a dashboard link shows the public site, not the dashboard",
          ev("!document.getElementById('site').hidden && document.getElementById('app').hidden && document.getElementById('view').innerHTML === ''"))
    ui.goto("#home")

    ui.goto("#login")
    check("log in offers the three roles", ev("document.querySelectorAll('.role-pick').length") == 3)
    ui.goto("#register")
    check("register offers supplier and volunteer only (Duty Officers join by invitation)",
          ev("[...document.querySelectorAll('.role-pick')].map(a => a.getAttribute('href')).join(',')") == "#register/supplier,#register/volunteer")
    ui.goto("#login/duty_officer")
    wait_for("!!document.getElementById('authForm')", 5)
    check("login form: labelled email and password with the right autocomplete hints",
          ev("(() => { const f = document.getElementById('authForm'); return f.elements.email.autocomplete === 'username' && "
             "f.elements.password.autocomplete === 'current-password' && f.querySelectorAll('label').length >= 2 && f.elements.password.type === 'password'; })()"))
    ev("document.getElementById('showPw').click()")
    check("show-password toggle works", ev("document.getElementById('authForm').elements.password.type") == "text")
    ev("document.getElementById('showPw').click()")
    ui.shot("1440-login-officer")
    ui.fill("authForm", {"email": OFFICER_EMAIL, "password": "definitely-wrong-password"})
    ui.submit("authForm")
    wait_for("document.getElementById('authError').textContent.length > 0", 5)
    wrong = ev("document.getElementById('authError').textContent")
    ui.fill("authForm", {"email": "nobody-here@example.invalid", "password": "definitely-wrong-password"})
    ui.submit("authForm")
    # Wait for the reply itself: sign-in deliberately hashes a password even for an unknown address, so the
    # time to answer varies with machine load, and the form clears the old message while it waits.
    wait_for("document.getElementById('authError').textContent.length > 0", 10)
    unknown = ev("document.getElementById('authError').textContent")
    check("wrong password and unknown email give the same generic message", wrong and wrong == unknown and "not correct" in wrong, f"{wrong!r} / {unknown!r}")
    check("a failed login keeps the dashboard hidden", ev("document.getElementById('app').hidden"))

    ui.goto("#register/supplier")
    wait_for("!!document.getElementById('authForm')", 5)
    names = ev("[...document.getElementById('authForm').elements].map(e => e.name).filter(Boolean).join(',')")
    check("supplier registration asks for organisation, type, code, area, email and password",
          all(k in names for k in ("org_name", "org_type", "org_code", "collection_area", "email", "password")), names)
    ui.shot("1440-register-supplier")
    ui.fill("authForm", {"org_name": "Check Org", "org_code": "9876543210", "collection_area": "Test Locality",
                         "email": SUPPLIER["email"], "password": SUPPLIER["password"]})
    ui.submit("authForm")
    wait_for("document.getElementById('authError').textContent.length > 0", 5)
    check("a phone number as an organisation code is refused and the field is focused",
          "phone" in (ev("document.getElementById('authError').textContent") or "") and ev("document.activeElement.name") == "org_code")
    ui.fill("authForm", {"org_code": "CHK-SUP", "password": "short"})
    ui.submit("authForm")
    time.sleep(0.5)
    check("a short password is refused before any account exists",
          ev("!document.getElementById('authForm').elements.password.validity.valid || document.getElementById('authError').textContent.length > 0"))
    ui.goto("#register/volunteer")
    wait_for("!!document.getElementById('authForm')", 5)
    names = ev("[...document.getElementById('authForm').elements].map(e => e.name).filter(Boolean).join(',')")
    check("volunteer registration asks for name, area, vehicle, capacity, availability, email and password",
          all(k in names for k in ("display_name", "service_area", "vehicle_type", "capacity", "availability", "email", "password")), names)
    ui.shot("1440-register-volunteer")
    ui.goto("#register/duty_officer")
    wait_for("!!document.getElementById('authForm')", 5)
    ui.fill("authForm", {"display_name": "Mallory Officer", "code": "MAL-1", "invitation": "not-a-real-invitation",
                         "email": "mallory@example.invalid", "password": "Mallory-Test-Pass-1"})
    ui.submit("authForm")
    wait_for("document.getElementById('authError').textContent.length > 0", 5)
    check("a Duty Officer cannot register without a valid invitation", "invitation" in (ev("document.getElementById('authError').textContent") or "").lower())

    for hash_ in ("#home", "#login/volunteer", "#register/supplier", "#register/volunteer"):
        for w, h, mobile in VIEWPORTS:
            ui.viewport(w, h, mobile)
            ui.goto(hash_)
            time.sleep(0.2)
            ok, d = ui.overflow_ok()
            check(f"{w}px public {hash_}: no horizontal overflow", ok, json.dumps(d))
    ui.viewport(390, 844, True)
    ui.goto("#home")
    time.sleep(0.4)
    check("390px landing: header actions stay reachable and the page has a single h1",
          ev("getComputedStyle(document.querySelector('.site-nav')).display") == "none" and ev("document.querySelectorAll('#site h1').length") == 1
          and ev("[...document.querySelectorAll('.site-actions a')].every(a => a.getBoundingClientRect().width > 40)"))
    ui.shot("390-landing")
    ui.goto("#login/duty_officer")
    time.sleep(0.3)
    ui.shot("390-login-officer")
    ui.viewport(1440, 900)


def officer_invitation(ui):
    """Duty Officer: Approval Requests, then an invitation for a second officer."""
    ev, wait_for = ui.ev, ui.wait_for
    ui.viewport(1440, 900)
    ui.goto("#approvals")
    check("Approval Requests lists pending suppliers, invitations, unlinked records and audit",
          wait_for("!!document.getElementById('pendingCard') && document.getElementById('view').innerText.includes('Invite a Duty Officer')", 10)
          and "Existing records without an owner" in (ev("document.getElementById('view').innerText") or ""))
    text = (ev("document.getElementById('view').innerText") or "").lower()
    check("no default or demo accounts exist: the only officer is the temporary test account",
          "check officer" in text and "admin" not in text)
    ev("document.getElementById('newInvite').click()")
    ok = wait_for("!!document.getElementById('inviteLink')", 8)
    link = ev("document.getElementById('inviteLink') && document.getElementById('inviteLink').value") or ""
    check("an invitation link is created and shown once", ok and "#register/duty_officer?token=" in link, link[:60])
    return link.split("token=")[-1] if "token=" in link else ""


def register_accounts(ui, token):
    ev, wait_for = ui.ev, ui.wait_for
    ui.logout()
    ui.goto("#register/supplier")
    wait_for("!!document.getElementById('authForm')", 5)
    ui.fill("authForm", {"org_name": "Check Org", "org_type": "ngo", "org_code": "CHK-SUP", "collection_area": "Test Locality",
                         "email": SUPPLIER["email"], "password": SUPPLIER["password"]})
    ui.submit("authForm")
    check("supplier registration succeeds and waits for approval",
          wait_for("document.getElementById('site').innerText.includes('Application received')", 8))
    ui.shot("1440-register-supplier-done")
    ui.login("supplier", SUPPLIER, expect_app=False)
    wait_for("!!document.getElementById('authError') && document.getElementById('authError').textContent.length > 0", 6)
    msg = ev("document.getElementById('authError').textContent") or ""
    check("an unapproved supplier cannot sign in and is told why", "approv" in msg.lower() and ev("document.getElementById('app').hidden"), msg)
    ui.goto("#register/volunteer")
    wait_for("!!document.getElementById('authForm')", 5)
    ui.fill("authForm", {"display_name": "CHK-VOL", "service_area": "Test Locality", "vehicle_type": "car", "capacity": "30",
                         "availability": "flexible", "email": VOLUNTEER["email"], "password": VOLUNTEER["password"]})
    ui.submit("authForm")
    check("volunteer registration succeeds", wait_for("document.getElementById('site').innerText.includes('Account created')", 8))
    ui.goto("#register/duty_officer")
    wait_for("!!document.getElementById('authForm')", 5)
    ui.fill("authForm", {"display_name": "Second Officer", "code": "OFFICER-2", "invitation": token,
                         "email": OFFICER2["email"], "password": OFFICER2["password"]})
    ui.submit("authForm")
    check("an invited Duty Officer can register", wait_for("document.getElementById('site').innerText.includes('Account created')", 8))
    ui.goto("#home")
    ui.goto("#register/duty_officer")
    wait_for("!!document.getElementById('authForm')", 5)
    ui.fill("authForm", {"display_name": "Third Officer", "code": "OFFICER-3", "invitation": token,
                         "email": "officer3-check@example.invalid", "password": "Officer3-Test-Pass-1"})
    ui.submit("authForm")
    wait_for("document.getElementById('authError').textContent.length > 0", 6)
    check("an invitation can be used only once", "invitation" in (ev("document.getElementById('authError').textContent") or "").lower())


def approve_by_name(ui, name):
    ui.ev("document.querySelector('#pendingCard [data-decide=approve][data-name=\"%s\"]').click()" % name)
    check(f"approval of {name} asks for confirmation first", ui.wait_for("document.getElementById('confirm').open", 3))
    ui.ev("document.getElementById('confirmYes').click()")


def approve_supplier(ui):
    ev, wait_for = ui.ev, ui.wait_for
    check("officer signs in through the form", ui.login("duty_officer", {"email": OFFICER_EMAIL, "password": PASSWORD}))
    check("the Duty Officer navigation has the twenty-six sections of earlier phases plus Approval Automation (Demonstration Control appears only in Demo Mode)", ui.nav_labels() == OFFICER_NAV, json.dumps(ui.nav_labels()))
    ui.goto("#approvals")
    wait_for("!!document.querySelector('#pendingCard [data-decide=approve]')", 10)
    row = ev("document.getElementById('pendingCard').innerText") or ""
    check("the pending supplier is listed with a masked login email", "Check Org" in row and "supplier-check@" not in row, row[:120])
    ui.shot("1440-approvals-pending")
    # a volunteer's registration also waits for an officer now, so each decision names the person it is about
    approve_by_name(ui, "Check Org")
    check("approving removes the supplier from the pending list", wait_for("!document.querySelector('#pendingCard [data-decide=approve][data-name=\"Check Org\"]')", 8))
    check("the volunteer is still waiting: approving one account decided only that account", ev("!!document.querySelector('#pendingCard [data-decide=approve][data-name=\"CHK-VOL\"]')"))
    approve_by_name(ui, "CHK-VOL")
    check("approving removes the volunteer from the pending list", wait_for("!document.querySelector('#pendingCard [data-decide=approve]')", 8))
    ui.goto("#suppliers")
    check("Supplier Management shows the approved supplier as active with no collection points",
          wait_for("document.getElementById('view').innerText.includes('Check Org') && document.getElementById('view').innerText.includes('Active')", 8)
          and "No collection points yet" in (ev("document.getElementById('view').innerText") or ""))


def role_dashboard(ui, role, creds, nav, label, denied_routes, shot_prefix, forbidden_probe):
    """Sign in as a supplier or volunteer and check the dashboard, empty states and refusals."""
    ev, wait_for = ui.ev, ui.wait_for
    ui.viewport(1440, 900)
    check(f"{label} signs in and the dashboard opens", ui.login(role, creds))
    check(f"{label} sees only their own role label and navigation",
          ev("document.getElementById('roleLabel').textContent") == label and ui.nav_labels() == nav, json.dumps(ui.nav_labels()))
    check(f"{label} navigation has no Duty Officer links",
          ev("![...document.querySelectorAll('#nav a')].some(a => /approvals|suppliers|optimisation|imports|readiness/.test(a.getAttribute('href')))"))
    check(f"{label} dashboard shows no Duty Officer controls",
          ev("document.querySelectorAll('#view button[data-action]').length") == 0 and ev("document.querySelector('.statusbar .city').hidden"))
    ui.shot(f"1440-{shot_prefix}-dashboard")
    hrefs = ev("[...document.querySelectorAll('#nav a')].map(a => a.getAttribute('href'))")
    for w, h, mobile in VIEWPORTS:
        ui.viewport(w, h, mobile)
        bad = []
        for href, name in zip(hrefs, nav):
            ev(f"location.hash = {json.dumps(href)}")
            wait_for("!document.querySelector('#view .skeleton') && !!document.getElementById('pageTitle').textContent", 6)
            time.sleep(0.15)
            ok, d = ui.overflow_ok()
            if not ok:
                bad.append((name, d))
            if not ev(f"document.querySelector('#nav a[href={json.dumps(href)}]').getAttribute('aria-current') === 'page'"):
                bad.append((name, "nav not current"))
            if not (ev("document.getElementById('view').innerText.trim().length") or 0) > 20:
                bad.append((name, "empty view"))
        check(f"{w}px {label}: all {len(nav)} screens render with current nav and no horizontal overflow", not bad, json.dumps(bad)[:300])
    ui.viewport(1440, 900)
    for route in denied_routes:
        ev(f"location.hash = '#{route}'")
        wait_for("document.getElementById('pageTitle').textContent === 'Access denied'", 4)
        check(f"{label}: #{route} shows Access denied and no data",
              ev("document.getElementById('pageTitle').textContent") == "Access denied"
              and ev("document.querySelectorAll('#view table, #view .tiles').length") == 0, route)
    ui.shot(f"1440-{shot_prefix}-access-denied")
    probe = ev("""(async () => {
      const me = await (await fetch('/api/auth/me')).json();
      const hdr = {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf};
      const post = (u, body) => fetch(u, {method: 'POST', headers: hdr, body: JSON.stringify(body)}).then(r => r.status);
      const get = (u) => fetch(u).then(r => r.status);
      return JSON.stringify({role: me.account.role,
        directory: await get('/api/officer/directory'), analysis: await get('/api/analysis'), audit: await get('/api/officer/audit'),
        template: await get('/api/import/template?kind=inventory'), forbidden: await post('/api', %s),
        approve: await post('/api/officer/decision', {account_id: 'x', decision: 'approve'}),
        nocsrf: await fetch('/api', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'status'})}).then(r => r.status)});
    })()""" % json.dumps(forbidden_probe))
    p = json.loads(probe)
    check(f"{label}: officer endpoints are 403 for this session",
          p["directory"] == p["analysis"] == p["audit"] == p["template"] == p["approve"] == 403, probe)
    check(f"{label}: a command outside the role is 403 and a command without a CSRF token is refused", p["forbidden"] == 403 and p["nocsrf"] == 403, probe)
    check(f"{label}: the server reports the role from the account, not from the browser", p["role"] == role)
    storage = ev("JSON.stringify([localStorage, sessionStorage]) + '|' + document.cookie")
    check(f"{label}: no session token, CSRF token or password is in browser storage or readable cookies",
          not any(k in storage.lower() for k in ("csrf", "wl_session", "token", "password", "session")), storage[:200])


def supplier_forms(ui):
    ev, wait_for = ui.ev, ui.wait_for
    ui.goto("#add-stock")
    wait_for("!!document.querySelector('#view [data-p=count]')", 5)
    ev("document.querySelector('#view [data-p=count]').click()")
    check("Supplier: Add Blanket Stock opens the count form", wait_for("document.getElementById('pform').open", 3))
    names = ev("[...document.querySelectorAll('#pentry [name]')].map(i => i.name).join(',')")
    check("the count form has name, quantity, validity and the confirmation (no organisation field)",
          all(k in names for k in ("name", "quantity", "until", "confirmed")) and "organisation" not in names, names)
    posts = len(ui.ws.posts)
    ev("(() => { const f = document.getElementById('pentry'); f.elements.name.value = 'Check Point'; f.elements.quantity.value = '5'; "
       "f.elements.until.value = new Date(Date.now() + 5.5 * 3600000 + 86400000).toISOString().slice(0, 16); document.getElementById('pformSave').click(); })()")
    time.sleep(0.4)
    check("the form refuses to send without the physical-count confirmation",
          "confirmation" in (ev("document.getElementById('pformError').textContent") or "").lower() and len(ui.ws.posts) == posts)
    ui.shot("1440-supplier-count-form")
    ev("document.getElementById('pformCancel').click()")
    check("the form closes with Cancel and nothing was sent", wait_for("!document.getElementById('pform').open", 2) and len(ui.ws.posts) == posts)
    ui.goto("#organisation")
    wait_for("!!document.getElementById('orgForm')", 5)
    ui.fill("orgForm", {"collection_area": "Updated Locality", "collection_window": "Weekdays 10:00-18:00"})
    ui.submit("orgForm")
    check("My Organisation saves collection availability to the account",
          wait_for("!document.getElementById('toast').hidden && document.getElementById('toast').textContent.includes('saved')", 6))
    ui.goto("#profile")
    wait_for("!!document.getElementById('pwForm')", 5)
    ui.fill("pwForm", {"current": "not-my-password-1", "next": "Another-Test-Pass-9", "again": "Another-Test-Pass-9"})
    ui.submit("pwForm")
    check("changing the password needs the current password", wait_for("document.getElementById('pwMsg').textContent.includes('not correct')", 6))
    ui.goto("#dashboard")
    check("Supplier dashboard shows genuine empty states and unknown (not zero) stock",
          wait_for("document.getElementById('view').innerText.includes('No activity yet')", 6)
          and "Not counted yet" in (ev("document.getElementById('view').innerText") or ""))
    ui.goto("#handover")
    check("Handover Confirmation has an honest empty state", wait_for("document.getElementById('view').innerText.includes('No handovers due')", 5))


def volunteer_forms(ui):
    ev, wait_for = ui.ev, ui.wait_for
    ui.goto("#pickups")
    check("Volunteer: Available Pickups asks for availability first (no invented pickups)",
          wait_for("document.getElementById('view').innerText.includes('Set your availability first')", 6))
    ui.goto("#availability")
    wait_for("!!document.querySelector('#view [data-v=avail]')", 5)
    ev("document.querySelector('#view [data-v=avail]').click()")
    check("My Availability opens the availability form", wait_for("document.getElementById('pform').open", 3))
    posts = len(ui.ws.posts)
    ev("(() => { const f = document.getElementById('pentry'); f.elements.quantity.value = '5'; f.elements.confirmed.checked = true; "
       "f.elements.until.value = ''; document.getElementById('pformSave').click(); })()")
    time.sleep(0.4)
    check("the availability form validates before sending", len(ui.ws.posts) == posts and ev("document.getElementById('pform').open"))
    ui.shot("1440-volunteer-availability-form")
    ev("document.getElementById('pformCancel').click()")
    wait_for("!document.getElementById('pform').open", 2)
    ui.goto("#active")
    check("Active Delivery has an honest empty state", wait_for("document.getElementById('view').innerText.includes('No active delivery')", 5))
    ui.goto("#contributions")
    check("My Contributions shows confirmed figures only", wait_for("document.getElementById('view').innerText.includes('Confirmed by shelters')", 5))
    ui.goto("#profile")
    check("volunteer profile shows registered service details",
          wait_for("!!document.getElementById('volProfile')", 5) and ev("document.getElementById('volProfile').elements.service_area.value") == "Test Locality")


def mobile_navigation(ui, nav):
    ev, wait_for = ui.ev, ui.wait_for
    ui.viewport(390, 844, True)
    ui.goto("#dashboard")
    time.sleep(0.4)
    ev("document.getElementById('menuBtn').click()")
    time.sleep(0.3)
    check("390px: the menu button opens the navigation drawer with every item",
          ev("document.body.classList.contains('nav-open')") and ui.nav_labels() == nav)
    ui.shot("390-drawer")
    ui.ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    check("390px: the drawer closes with Escape", wait_for("!document.body.classList.contains('nav-open')", 2))
    ev("document.getElementById('profileBtn').click()")
    check("390px: the profile menu opens with sign out", wait_for("!document.getElementById('profileMenu').hidden && !!document.getElementById('logoutBtn')", 3))
    ev("document.getElementById('profileBtn').click()")
    ui.viewport(1440, 900)


def session_end(ui, post, volunteer_account_id):
    """Expiry and suspension take effect on the very next request."""
    ev, wait_for = ui.ev, ui.wait_for
    ui.ws.call("Network.clearBrowserCookies")
    ev("document.getElementById('reload').click()")
    check("a cleared or expired session returns to sign-in with a notice",
          wait_for("!document.getElementById('site').hidden && document.getElementById('app').hidden", 8)
          and wait_for("document.getElementById('site').innerText.includes('session ended')", 4))
    check("volunteer signs in again", ui.login("volunteer", VOLUNTEER))
    post("/api/officer/decision", {"account_id": volunteer_account_id, "decision": "suspend"})
    ev("document.getElementById('reload').click()")
    check("a suspended account loses its session on the next request",
          wait_for("!document.getElementById('site').hidden && document.getElementById('app').hidden", 8))
    ui.login("volunteer", VOLUNTEER, expect_app=False)
    wait_for("!!document.getElementById('authError') && document.getElementById('authError').textContent.length > 0", 6)
    check("a suspended account cannot sign in and is told why", "suspend" in (ev("document.getElementById('authError').textContent") or "").lower())
