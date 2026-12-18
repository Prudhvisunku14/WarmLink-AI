"""Capture the UI redesign (V2) screenshots into UI_Audit_V2_Screenshots/ and write UI_Audit_V2.zip.

Same rules as tools/capture_audit.py: temporary storage only, real public data, genuine empty
operational states, test-only identities in a temporary authentication database, no operational write.
usage: py -3.12 -X utf8 -B tools\\capture_v2.py [--public live|fixtures]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import capture_audit as ca  # noqa: E402
from capture_audit import MOBILE, OFFICER, READY, SUPPLIER, VOLUNTEER, DESKTOP, title_is  # noqa: E402

README = ca.README.replace("UI audit screenshots, Phase 5.5A. TESTING ONLY.", "UI audit screenshots, UI redesign (V2). TESTING ONLY.") \
    + "\nVery long pages are split into numbered sections (-part1of3 ...) so that the bottom of the page is included.\n" \
      "Form dialogs (add stock, availability) are opened and photographed, never submitted.\n"
SITE = "!document.getElementById('site').hidden && document.getElementById('app').hidden && !!document.querySelector('#site h1')"
FORM = "!!document.getElementById('authForm')"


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
    cap.ev("document.getElementById('roles').scrollIntoView()")
    time.sleep(0.4)
    cap.snap(device, nxt(), "role-selection", SITE, viewport_only=True)
    page("#login/duty_officer", "duty-officer-login", ready=SITE + " && " + FORM)
    page("#login/supplier", "supplier-login", ready=SITE + " && " + FORM)
    page("#login/volunteer", "volunteer-login", ready=SITE + " && " + FORM)
    page("#register/supplier", "supplier-registration", ready=SITE + " && " + FORM)
    page("#register/volunteer", "volunteer-registration", ready=SITE + " && " + FORM)

    # ---------------- Duty Officer
    cap.signed_in(OFFICER, "duty_officer")
    page("#command", "duty-officer-dashboard", "Command Centre")
    page("#intelligence/follow", "shelter-intelligence", "Shelter Intelligence")
    page("#intelligence/all", "shelter-list", "Shelter Intelligence", wait_extra="!!document.querySelector('table.shelters')")
    cap.go("#intelligence/follow")
    cap.wait(title_is("Shelter Intelligence") + " && !!document.querySelector('[data-shelter]')", 8)
    cap.ev("document.querySelector('[data-shelter]').click()")
    cap.wait("document.getElementById('detail').open", 5)
    time.sleep(0.5)
    cap.snap(device, nxt(), "shelter-details", "document.getElementById('detail').open", viewport_only=True)
    cap.ev("document.getElementById('detail').close()")
    page("#intelligence/weather", "weather-monitoring", "Shelter Intelligence")
    page("#inventory", "inventory-overview", "Inventory")
    page("#suppliers", "supplier-management", "Supplier Management")
    page("#volunteers", "volunteer-management", "Volunteer Management")
    page("#pickups", "pickup-coordination", "Pickup Coordination")
    page("#deliveries", "delivery-tracking", "Delivery Tracking")
    page("#optimisation", "optimisation-dashboard", "Allocation Optimisation")
    page("#backups", "backup-recommendations", "Backup Recommendations")
    page("#readiness", "data-readiness", "Operational Data Readiness")
    if mobile:
        cap.go("#command")
        cap.wait(title_is("Command Centre"), 8)
        cap.drawer(device, nxt(), "mobile-navigation-duty-officer")
    cap.sign_out()

    # ---------------- Supplier
    cap.signed_in(SUPPLIER, "supplier")
    cap.snap(device, nxt(), "supplier-dashboard", READY)
    cap.ev("document.querySelector('.hero-card [data-p=count]').click()")
    cap.wait("document.getElementById('pform').open", 5)
    time.sleep(0.4)
    cap.snap(device, nxt(), "add-stock-form", "document.getElementById('pform').open", viewport_only=True)
    cap.ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    cap.wait("!document.getElementById('pform').open", 3)
    if mobile:
        cap.go("#dashboard")
        cap.wait(READY, 8)
        cap.drawer(device, nxt(), "mobile-navigation-supplier")
    cap.sign_out()

    # ---------------- Volunteer
    cap.signed_in(VOLUNTEER, "volunteer")
    cap.snap(device, nxt(), "volunteer-dashboard", READY)
    cap.go("#availability")
    cap.wait(title_is("My Availability"), 8)
    cap.ev("document.querySelector('#view [data-v=avail]').click()")
    cap.wait("document.getElementById('pform').open", 5)
    time.sleep(0.4)
    cap.snap(device, nxt(), "availability-form", "document.getElementById('pform').open", viewport_only=True)
    cap.ws.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    cap.wait("!document.getElementById('pform').open", 3)
    page("#pickups", "available-pickups", "Available Pickups")
    if mobile:
        cap.go("#dashboard")
        cap.wait(READY, 8)
        cap.drawer(device, nxt(), "mobile-navigation-volunteer")
    cap.sign_out()


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    sys.exit(ca.main(sequence, root / "UI_Audit_V2_Screenshots", root / "UI_Audit_V2.zip", README))
