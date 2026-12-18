"""Phase 5B.2: contact verification providers.

A volunteer's contact details are confirmed with a one-time code sent to the address they registered. This release NEVER sends a real
email, SMS or any other notification. A provider only decides what happens to the code:

    SimulatedOutbox   Demo Mode only. Nothing leaves the machine. The code is shown on screen, labelled as simulated, so a tester can
                      complete the step. It exists to demonstrate the flow, not to prove anybody's contact details.
    NotConfigured     the default for Live Mode. No code is generated, so contact verification cannot complete automatically and a
                      volunteer registration waits for a Duty Officer. This is the honest outcome for an installation that has no
                      email service.

A real provider (Amazon SES for email, SNS for SMS) belongs to the AWS phase. It would implement `send` and return `delivered=True`;
nothing else in the application would change.
"""

import os


class ProviderUnavailable(Exception):
    pass


class Provider:
    name = "none"
    label = "No contact-verification service"
    available = False
    simulated = False
    channel = "email"

    def deliver(self, destination_masked, code):
        """Hand `code` to the person. Returns what the interface may show: {delivered, shown_code?, note}."""
        raise ProviderUnavailable("No contact-verification service is configured.")


class NotConfigured(Provider):
    pass


class SimulatedOutbox(Provider):
    name = "simulated"
    label = "Simulated outbox (Demo Mode): no email is sent"
    available = True
    simulated = True

    def deliver(self, destination_masked, code):
        return {"delivered": False, "simulated": True, "shown_code": code,
                "note": f"SIMULATED: no email was sent to {destination_masked}. In a real installation this code would arrive by email."}


def choose(demo, env=None):
    """Demo Mode always uses the simulated outbox. Live Mode uses no provider unless one is configured; only 'none' exists in this release."""
    env = os.environ if env is None else env
    if demo:
        return SimulatedOutbox()
    wanted = (env.get("WARMLINK_CONTACT_PROVIDER") or "none").strip().lower()
    if wanted not in ("", "none"):
        print(f"WARMLINK_CONTACT_PROVIDER={wanted!r} is not available in this release. Contact verification stays with the Duty Officer.", flush=True)
    return NotConfigured()
