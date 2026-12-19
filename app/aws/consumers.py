"""What happens when an event arrives. Consumers RECOMMEND and NOTIFY. They never move custody, never create verified demand, never post a pickup.

  * Every handler re-reads what it needs from the stores under the current rules. The event only says that something happened.
  * Dispatch runs through the existing `dispatch.run`, with the automation settings forced to "recommend": in an AWS deployment a pickup is never
    posted by an event, whatever the stored setting says. An officer posts a recommended opportunity through the ordinary, checked command.
  * The board handed to a consumer is a `GuardedBoard`: reads work, `save` raises. A bug cannot write the board from here.
  * A report that escalates produces an in-app alert for Duty Officers and nothing else. It is untrusted; it never becomes verified demand.
  * "Duty Officers" are found from the account store at the moment of the event, so a suspended officer is not notified.
"""

from aws import notifications as N
from aws.events import PermanentFailure


class BoardWriteRefused(RuntimeError):
    pass


class GuardedBoard:
    """Read-only view of a board store."""

    def __init__(self, store):
        self._store = store
        self.name = getattr(store, "name", "board") + " (read-only for event consumers)"

    def __getattr__(self, name):
        if name in ("save", "put_public", "note_conflict", "note_import"):
            def refuse(*a, **k):
                raise BoardWriteRefused("Event consumers recommend; they never write the board.")
            return refuse
        return getattr(self._store, name)


class RecommendOnly:
    """The automation object as the dispatch engine sees it, with dispatch capped at "recommend"."""

    def __init__(self, auto, board):
        self._auto, self.store = auto, board

    def settings(self):
        s = dict(self._auto.settings())
        if s.get("dispatch") == "post":
            s["dispatch"] = "recommend"
        return s

    def __getattr__(self, name):
        return getattr(self._auto, name)


ALERTS = {
    "report.escalated": ("A citizen report was escalated", "A report needs a Duty Officer's review. It is unverified and has not created any demand.", "critical"),
    "reconciliation.gap": ("Event reconciliation found a gap", "Some board changes may not have produced events. Run reconciliation from the console.", "critical"),
    "backup.required": ("A pickup needs a backup volunteer", "A claimed pickup has no spare backup volunteer.", "warning"),
    "volunteer.withdrew": ("A volunteer withdrew", "A volunteer withdrew from the board. The plan was re-checked; see the recommendations.", "info"),
    "delivery.confirmed": ("A delivery was confirmed", "A delivery stage was confirmed and recorded.", "info"),
    "shelter_request.verified": ("A shelter request was verified", "A verified request is waiting. Check the recommendations.", "info"),
}
DISPATCH_ON = ("pickup.created", "inventory.updated", "volunteer.withdrew", "backup.required", "shelter_request.verified", "delivery.confirmed")
REVIEW_ON = ("supplier.registered", "volunteer.verified")


class Handlers:
    """Build with the stores the application already has. `officers()` returns the active Duty Officer account ids."""

    def __init__(self, auto, notifier, officers, log=None):
        self.auto, self.notifier, self.officers = auto, notifier, officers
        self.log = log or (lambda record: None)
        self.board = GuardedBoard(auto.store)
        self.guarded = RecommendOnly(auto, self.board)

    # -- shared
    def alert_officers(self, event, title, body, severity):
        sent = 0
        for oid in self.officers():
            msg = N.Message(event["type"], title, body, severity, ref=event["subject"], correlation_id=event["correlation_id"], event_id=event["id"])
            out = self.notifier.notify(oid, msg, ("in_app",))
            sent += out.get("in_app") == "sent"
        return sent

    def recommend(self, event):
        import dispatch
        out = dispatch.run(self.guarded, trigger=event["type"], actor="event-consumer")
        if out.get("created"):                        # cannot happen with the cap in place; if it ever does, stop loudly
            raise PermanentFailure("dispatch created pickups from an event")
        return out

    # -- one handler per event type
    def on_event(self, event):
        t = event["type"]
        audit = getattr(self.auto.ap, "audit", None)
        if t in DISPATCH_ON:
            out = self.recommend(event)
            if audit:
                audit("event-consumer", "event_dispatch_recommended", "event", event["id"], "", {"type": t, "opportunities": len(out.get("opportunities", [])), "error": bool(out.get("error"))})
        if t in ALERTS:
            self.alert_officers(event, *ALERTS[t])
        if t in REVIEW_ON:
            decision = event["data"].get("decision")
            if decision in ("pending_verification", "flagged", "escalated"):
                self.alert_officers(event, "An account needs review", "A new registration is waiting for a Duty Officer.", "warning")
        if audit and t not in DISPATCH_ON:
            audit("event-consumer", "event_handled", "event", event["id"], "", {"type": t})
        self.log({"event": "event_handled", "type": t, "event_id": event["id"], "correlation_id": event["correlation_id"]})

    def table(self):
        from aws.events import SCHEMAS
        return {t: self.on_event for t in SCHEMAS}
