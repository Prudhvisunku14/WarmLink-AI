"""Capture the Phase 5.5B screenshots into UI_Audit_V3_Screenshots/ and write UI_Audit_V3.zip.

Same rules as tools/capture_audit.py: temporary storage (board, accounts and demand databases), real public data,
genuine empty operational states, test-only identities in a temporary authentication database. No request, report,
token, contact detail or operational record is created: public forms are photographed but never submitted.
usage: py -3.12 -X utf8 -B tools\\capture_v3.py [--public live|fixtures]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import capture_audit as ca  # noqa: E402
from capture_audit import OFFICER, READY, SUPPLIER, VOLUNTEER, title_is  # noqa: E402

README = ca.README.replace("UI audit screenshots, Phase 5.5A. TESTING ONLY.", "UI audit screenshots, Phase 5.5B (demand intelligence). TESTING ONLY.") \
    + "\nPublic forms are photographed but never submitted. No private contact detail, tracking token or invitation token appears.\n" \
      "Demand screens show genuine empty states: no request, report or verified requirement was created.\n"
SITE = "!document.getElementById('site').hidden && document.getElementById('app').hidden && !!document.querySelector('#site h1')"
FORM = "!!document.getElementById('pubForm') || !!document.getElementById('trackForm')"


def sequence(cap, size, device):
    cap.view(size)
    mobile = size[2]
    n = 0

    def nxt():
        nonlocal n
        n += 1
        return n

    def page(hash_, name, title=None, ready=None, wait_extra=None):
        cap.go(hash_)
        if wait_extra:
            cap.wait(wait_extra, 8)
        cap.snap(device, nxt(), name, ready or (title_is(title) if title else READY))

    cap.ws.call("Page.navigate", url=cap.app + "/#home")
    cap.wait(SITE, 15)
    cap.wait("!!document.querySelector('#livePanel .stat')", 10)
    cap.snap(device, nxt(), "landing", SITE)
    cap.ev("document.getElementById('help').scrollIntoView()")
    time.sleep(0.4)
    cap.snap(device, nxt(), "request-and-report-cards", SITE, viewport_only=True)
    if mobile:
        cap.ev("document.getElementById('siteMenu').open = true")
        time.sleep(0.3)
        cap.ev("window.scrollTo(0, 0)")
        cap.snap(device, nxt(), "landing-mobile-menu", SITE, viewport_only=True)
        cap.ev("document.getElementById('siteMenu').open = false")
    page("#request", "request-blankets-portal", ready=SITE + " && " + FORM)
    # Shelter selection: choose the government-shelter type, search the real DUSIB list by name, pick one.
    cap.ev("(() => { const s = document.querySelector('#pubForm [name=org_type]'); s.value = 'government_shelter'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    cap.wait("!document.getElementById('govBlock').hidden", 4)
    cap.ev("(() => { const q = document.getElementById('shelterQ'); q.focus(); q.value = 'AIIMS'; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
    cap.wait("document.querySelectorAll('#shelterList [data-pick]').length > 0", 5)
    time.sleep(0.3)
    cap.snap(device, nxt(), "shelter-selection", "document.querySelectorAll('#shelterList [data-pick]').length > 0", viewport_only=True)
    cap.ev("document.querySelector('#shelterList [data-pick]').click()")
    time.sleep(0.3)
    cap.snap(device, nxt(), "shelter-selected", "!document.getElementById('picked').hidden")
    page("#report", "citizen-report-form", ready=SITE + " && " + FORM)
    page("#track", "request-tracking", ready=SITE + " && " + FORM)

    # ---------------- Duty Officer
    cap.signed_in(OFFICER, "duty_officer")
    page("#command", "duty-officer-dashboard", "Command Centre")
    page("#demand", "demand-overview", "Demand Overview", wait_extra="!!document.getElementById('pnHead')")
    page("#incoming", "incoming-requests", "Incoming Requests", wait_extra="!!document.querySelector('#results, .state-card')")
    page("#reports", "citizen-reports", "Citizen Reports", wait_extra="!!document.querySelector('.state-card')")
    page("#queue", "verification-queue", "Verification Queue", wait_extra="!!document.querySelector('.state-card')")
    page("#verified", "verified-requirements", "Verified Requirements", wait_extra="!!document.querySelector('.state-card')")
    page("#demandmap", "demand-map", "Demand Map", wait_extra="!!document.querySelector('.state-card')")
    page("#optimisation", "allocation-optimisation", "Allocation Optimisation")
    page("#backups", "backup-recommendations", "Backup Recommendations")
    if mobile:
        cap.go("#command")
        cap.wait(title_is("Command Centre"), 8)
        cap.drawer(device, nxt(), "mobile-navigation-duty-officer")
    cap.sign_out()

    # ---------------- Supplier
    cap.signed_in(SUPPLIER, "supplier")
    cap.snap(device, nxt(), "supplier-dashboard", READY)
    if mobile:
        cap.drawer(device, nxt(), "mobile-navigation-supplier")
    cap.sign_out()

    # ---------------- Volunteer
    cap.signed_in(VOLUNTEER, "volunteer")
    cap.snap(device, nxt(), "volunteer-dashboard", READY)
    if mobile:
        cap.drawer(device, nxt(), "mobile-navigation-volunteer")
    cap.sign_out()


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    sys.exit(ca.main(sequence, root / "UI_Audit_V3_Screenshots", root / "UI_Audit_V3.zip", README))
