"""Event-driven automation: versioned events, a transactional outbox, an event bus, queues with dead-letter queues, idempotent consumers.

Delivery model, stated plainly: AT LEAST ONCE. EventBridge and SQS can deliver an event more than once and out of order, a consumer can crash
half way, and a response can be lost. Nothing here assumes otherwise:

  * every event has a deterministic id, built from the thing that happened (a request id, an evaluation id), so a retry or a reconciliation
    run produces the SAME event and not a second one;
  * producers write an event to an OUTBOX (a DynamoDB item, in the same transaction as the change when the change is a repository write)
    and a relay publishes pending events to the bus; if the relay dies the event stays pending and goes out on the next run;
  * consumers take a lease on `(consumer, event id)` before acting and record completion, so a duplicate is acknowledged without acting twice,
    a crash releases the lease, and a message that keeps failing lands in the dead-letter queue instead of being retried for ever.

Events carry identifiers and counts only. They never carry names, emails, phone numbers, coordinates, codes or tokens: `validate` refuses
a payload with such a key. Consumers re-read what they need from the stores, under the current permissions.

No consumer can change custody or create verified demand. Consumers receive recommendation functions only; the tests assert that processing
every event type never writes to the board.

MemoryBus and MemoryQueue are in-memory stand-ins for EventBridge and SQS (used by every test). EventBridgeBus and SqsQueue build real requests
with a lazily imported boto3 client; they are unit tested for request shape only and have never been run against AWS.
"""

import json
import re
import secrets
import time
import uuid
from collections import defaultdict

from aws.common import canon, sha
from aws.tables import ConditionFailed, Put, Update, absent

SPEC = "warmlink.event/1"
MAX_EVENT_BYTES = 200_000      # EventBridge allows 256 KB per entry; SQS 256 KB per message
MAX_DEPTH = 4

# type -> {schema version -> required data keys}. A new version is added beside the old one; consumers read the version they know.
SCHEMAS = {
    "supplier.registered": {1: ("account_id", "decision")},
    "volunteer.verified": {1: ("account_id", "decision")},
    "shelter_request.verified": {1: ("request_ref", "decision")},
    "inventory.updated": {1: ("hub", "qty", "revision")},
    "report.escalated": {1: ("report_ref", "urgency")},
    "pickup.created": {1: ("pickup", "qty", "revision")},
    "volunteer.withdrew": {1: ("key", "revision")},
    "delivery.confirmed": {1: ("unit", "stage", "qty")},
    "backup.required": {1: ("pickup", "spare_backups")},
    "reconciliation.gap": {1: ("expected_from", "found_from")},
}
# A key is refused when any of its underscore-separated words is one of these. "code" is refused everywhere: a volunteer code is an identifier
# but a one-time code is a credential, and a key cannot tell them apart.
FORBIDDEN_WORDS = {"email", "phone", "mobile", "password", "passwd", "secret", "token", "otp", "code", "lat", "lon", "latitude", "longitude", "address", "name",
                   "coordinate", "coordinates", "authorization", "cookie", "csrf", "session"}


class EventError(ValueError):
    pass


class PermanentFailure(Exception):
    """A consumer raises this when retrying cannot help (a rule says no). The message is acknowledged and recorded as failed, not retried."""


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


def event_id(type_, *parts):
    """Deterministic: the same thing happening twice (a retry, a reconciliation run) gives the same id."""
    return "ev-" + sha(type_, *parts)[:32]


def make_event(type_, subject, data, *, id=None, correlation_id=None, causation_id=None, actor="system", version=1, time_iso=None, source="warmlink.app"):
    event = {"spec": SPEC, "id": id or "ev-" + uuid.uuid4().hex, "type": type_, "version": version, "time": time_iso or now_iso(), "source": source,
             "correlation_id": correlation_id or "cor-" + uuid.uuid4().hex[:16], "causation_id": causation_id or "", "actor": actor, "subject": str(subject)[:80], "data": data}
    return validate(event)


def _scan(value, path="data", depth=0):
    if depth > MAX_DEPTH:
        raise EventError(f"{path} is nested too deeply")
    if isinstance(value, dict):
        for k, v in value.items():
            if FORBIDDEN_WORDS & set(str(k).lower().split("_")):
                raise EventError(f"{path}.{k}: events carry identifiers and counts only, never personal details or credentials")
            _scan(v, f"{path}.{k}", depth + 1)
    elif isinstance(value, list):
        for i, v in enumerate(value[:50]):
            _scan(v, f"{path}[{i}]", depth + 1)
    elif isinstance(value, str) and len(value) > 200:
        raise EventError(f"{path} is too long for an identifier")
    elif isinstance(value, float) and not (-1e12 < value < 1e12):
        raise EventError(f"{path} is out of range")


def validate(event):
    if not isinstance(event, dict) or event.get("spec") != SPEC:
        raise EventError("not a WarmLink event")
    for k in ("id", "type", "version", "time", "correlation_id", "subject", "data", "actor"):
        if k not in event:
            raise EventError(f"missing {k}")
    schema = SCHEMAS.get(event["type"])
    if schema is None:
        raise EventError(f"unknown event type {event['type']}")
    required = schema.get(event["version"])
    if required is None:
        raise EventError(f"unsupported version {event['version']} of {event['type']}")
    if not isinstance(event["data"], dict) or any(k not in event["data"] for k in required):
        raise EventError(f"{event['type']} v{event['version']} needs {', '.join(required)}")
    if not re.fullmatch(r"[A-Za-z0-9_.\-:]{8,80}", str(event["id"])):
        raise EventError("bad event id")
    _scan(event["data"])
    if len(json.dumps(event)) > MAX_EVENT_BYTES:
        raise EventError("event too large")
    return event


# ======================================================================================================================================
# Outbox and relay
# ======================================================================================================================================
class Outbox:
    """Events waiting to be published. Written as DynamoDB items so that a producer can include the write in its own transaction."""

    def __init__(self, table, clock=time.time):
        self.table, self.clock = table, clock

    def ops(self, event):
        """A conditional Put for a transaction. Writing the same event id twice is a no-op for the caller to ignore (the condition fails)."""
        validate(event)
        return Put({"pk": f"OUTBOX#{event['id']}", "sk": "E", "event": canon(event), "state": "pending", "created": self.clock(), "gsi1pk": "OUTBOX#pending",
                    "gsi1sk": f"{event['time']}#{event['id']}"}, absent())

    def add(self, event):
        """Write one event on its own. Returns True when it was new, False when this event id was already recorded."""
        try:
            self.table.put(self.ops(event).item, absent())
            return True
        except ConditionFailed:
            return False

    def pending(self, limit=50):
        return [json.loads(i["event"]) for i in self.table.query("OUTBOX#pending", index="gsi1", limit=limit)]

    def mark_sent(self, eid):
        self.table.update(f"OUTBOX#{eid}", "E", {"set": {"state": "sent", "sent": self.clock(), "ttl": int(self.clock()) + 7 * 86400}, "remove": ["gsi1pk", "gsi1sk"]}, ("exists",))

    def depth(self):
        return len(self.table.query("OUTBOX#pending", index="gsi1"))


class Relay:
    """Publishes pending outbox events. Run it on a schedule (and after a write). Safe to run twice at once: a duplicate publish is harmless."""

    def __init__(self, outbox, bus, batch=10):
        self.outbox, self.bus, self.batch = outbox, bus, batch

    def run(self, limit=100):
        sent = failed = 0
        events = self.outbox.pending(limit)
        for i in range(0, len(events), self.batch):
            chunk = events[i:i + self.batch]
            try:
                bad = set(self.bus.publish_batch(chunk))
            except Exception:
                failed += len(chunk)
                continue
            for e in chunk:
                if e["id"] in bad:
                    failed += 1
                else:
                    self.outbox.mark_sent(e["id"])
                    sent += 1
        return {"sent": sent, "failed": failed, "pending": self.outbox.depth()}


# ======================================================================================================================================
# Bus and queues (stand-ins) and their AWS counterparts
# ======================================================================================================================================
class MemoryQueue:
    """An in-memory stand-in for an SQS standard queue: at-least-once, visibility timeout, receive counts, redrive to a dead-letter queue."""
    kind = "memory-mock"

    def __init__(self, name, dlq=None, max_receives=3, visibility=30, clock=time.time):
        self.name, self.dlq, self.max_receives, self.visibility, self.clock = name, dlq, max_receives, visibility, clock
        self.messages = {}          # message id -> dict(body, receives, invisible_until, handle)

    def send(self, body, message_id=None):
        mid = message_id or "m-" + secrets.token_hex(6)
        self.messages[mid] = {"body": body, "receives": 0, "invisible_until": 0.0, "handle": None}
        return mid

    def receive(self, max_messages=10):
        out, now = [], self.clock()
        for mid, m in list(self.messages.items()):
            if len(out) >= max_messages:
                break
            if m["invisible_until"] > now:
                continue
            if m["receives"] >= self.max_receives and self.dlq is not None:       # SQS moves it on the NEXT receive attempt after maxReceiveCount
                self.dlq.send(m["body"], mid)
                del self.messages[mid]
                continue
            m["receives"] += 1
            m["invisible_until"] = now + self.visibility
            m["handle"] = secrets.token_hex(4)
            out.append({"messageId": mid, "receiptHandle": m["handle"], "body": m["body"], "receiveCount": m["receives"]})
        return out

    def delete(self, message_id, handle):
        m = self.messages.get(message_id)
        if m and m["handle"] == handle:
            del self.messages[message_id]
            return True
        return False

    def depth(self):
        return len(self.messages)


class MemoryBus:
    """An in-memory stand-in for an EventBridge bus: rules route an event type to queues. Publishing the same id twice delivers twice (as AWS may)."""
    kind = "memory-mock"

    def __init__(self):
        self.rules = []                # (predicate, queue)
        self.published = []
        self.fail_for = set()          # event ids that fail to publish (test hook)

    def add_rule(self, types, queue):
        self.rules.append((set(types) if types else None, queue))

    def publish_batch(self, events):
        """Returns the ids that could not be published (like FailedEntryCount)."""
        failed = []
        for e in events:
            if e["id"] in self.fail_for:
                failed.append(e["id"])
                continue
            validate(e)
            self.published.append(e)
            for types, q in self.rules:
                if types is None or e["type"] in types:
                    q.send(json.dumps(e), message_id=None)
        return failed

    def publish(self, event):
        if self.publish_batch([event]):
            raise RuntimeError("publish failed")


class EventBridgeBus:
    """Publishes to a real bus with PutEvents. Request building is unit tested; this class has never been run against AWS."""
    kind = "eventbridge"

    def __init__(self, bus_name, client=None, region=None):
        if client is None:
            import boto3
            client = boto3.client("events", region_name=region)
        self.bus_name, self.client = bus_name, client

    def entries(self, events):
        if not 1 <= len(events) <= 10:
            raise EventError("PutEvents takes 1 to 10 entries")
        return [{"EventBusName": self.bus_name, "Source": e["source"], "DetailType": e["type"], "Detail": json.dumps(validate(e))} for e in events]

    def publish_batch(self, events):
        entries = self.entries(events)
        out = self.client.put_events(Entries=entries)
        if not out.get("FailedEntryCount"):
            return []
        return [events[i]["id"] for i, r in enumerate(out["Entries"]) if r.get("ErrorCode")]


class SqsQueue:
    kind = "sqs"

    def __init__(self, url, client=None, region=None):
        if client is None:
            import boto3
            client = boto3.client("sqs", region_name=region)
        self.url, self.client = url, client

    def send(self, body, message_id=None):
        self.client.send_message(QueueUrl=self.url, MessageBody=body)

    def receive(self, max_messages=10):
        out = self.client.receive_message(QueueUrl=self.url, MaxNumberOfMessages=max_messages, WaitTimeSeconds=0, AttributeNames=["ApproximateReceiveCount"])
        return [{"messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"],
                 "receiveCount": int(m.get("Attributes", {}).get("ApproximateReceiveCount", 1))} for m in out.get("Messages", [])]

    def delete(self, message_id, handle):
        self.client.delete_message(QueueUrl=self.url, ReceiptHandle=handle)
        return True


# ======================================================================================================================================
# Idempotent consumer
# ======================================================================================================================================
LEASE_SECONDS = 60
DONE_TTL = 7 * 86400


class Consumer:
    """Runs `handlers[event type](event)` once per event id, however many times the event is delivered.

    Per (consumer, event id) there is one item with a state: `processing` (with a lease), `done` or `failed`. A delivery that finds `done` or
    `failed` is acknowledged without acting; one that finds a live lease is left for later; one that finds an expired lease takes it over (the earlier
    run died). A handler that raises is retried by the queue until its receive count is exhausted, then the message goes to the dead-letter queue."""

    def __init__(self, name, table, handlers, clock=time.time, log=None):
        self.name, self.table, self.handlers, self.clock = name, table, handlers, clock
        self.log = log or (lambda record: None)
        self.stats = defaultdict(int)

    def _key(self, eid):
        return f"IDEM#{self.name}#{eid}", "S"

    def _lease(self, eid):
        now = self.clock()
        pk, sk = self._key(eid)
        try:
            self.table.put({"pk": pk, "sk": sk, "state": "processing", "lease": now + LEASE_SECONDS, "attempts": 1, "ttl": int(now) + DONE_TTL},
                           ("or", ("absent",), ("and", ("eq", "state", "processing"), ("lt", "lease", now))))
            return "acquired"
        except ConditionFailed:
            item = self.table.get(pk, sk) or {}
            return item.get("state", "busy") if item.get("state") in ("done", "failed") else "busy"

    def _finish(self, eid, state, error=""):
        pk, sk = self._key(eid)
        self.table.update(pk, sk, {"set": {"state": state, "finished": self.clock(), "error": error[:120], "ttl": int(self.clock()) + DONE_TTL}, "remove": ["lease"]})

    def _release(self, eid):
        pk, sk = self._key(eid)
        self.table.delete(pk, sk, ("eq", "state", "processing"))

    def handle(self, event):
        """One event. Returns "done", "duplicate", "busy" or "failed"; raises when the delivery should be retried."""
        validate(event)
        self.stats["received"] += 1
        got = self._lease(event["id"])
        if got in ("done", "failed"):
            self.stats["duplicates"] += 1
            return "duplicate"
        if got == "busy":
            self.stats["busy"] += 1
            raise RuntimeError("another delivery of this event is being processed; retry later")
        handler = self.handlers.get(event["type"])
        try:
            if handler is not None:
                handler(event)
        except PermanentFailure as exc:
            self._finish(event["id"], "failed", str(exc))
            self.stats["permanent_failures"] += 1
            self.log({"event": "consumer_failed_permanently", "consumer": self.name, "event_id": event["id"], "type": event["type"], "correlation_id": event["correlation_id"]})
            return "failed"
        except Exception:
            self._release(event["id"])
            self.stats["retryable_failures"] += 1
            raise
        self._finish(event["id"], "done")
        self.stats["processed"] += 1
        return "done"

    def drain(self, queue, max_messages=10):
        """Receive and handle a batch from a queue, acknowledging what succeeded. Returns SQS-style partial-batch failures."""
        failures = []
        for m in queue.receive(max_messages):
            try:
                self.handle(json.loads(m["body"]))
                queue.delete(m["messageId"], m["receiptHandle"])
            except EventError:
                failures.append({"itemIdentifier": m["messageId"]})      # a malformed message can never succeed: it goes to the DLQ after its receives
                self.stats["invalid"] += 1
            except Exception:
                failures.append({"itemIdentifier": m["messageId"]})
        return failures


def unwrap(body):
    """The application's event from an SQS message body. The template's rule target passes only `$.detail`, so the body already IS the event; if a delivery ever
    carries EventBridge's full wrapper (detail-type, source, account, detail ...), the event is taken out of `detail`. Anything else is returned unchanged and
    `validate` decides."""
    if isinstance(body, dict) and "detail" in body and "detail-type" in body and "type" not in body and isinstance(body["detail"], dict):
        return body["detail"]
    return body


def sqs_handler(consumer):
    """A Lambda handler for an SQS event source with ReportBatchItemFailures: only the failed messages are retried."""
    def handler(event, context=None):
        failures = []
        for rec in event.get("Records", []):
            try:
                consumer.handle(unwrap(json.loads(rec["body"])))
            except Exception:
                failures.append({"itemIdentifier": rec["messageId"]})
        return {"batchItemFailures": failures}
    return handler


# ======================================================================================================================================
# Deriving events from what the application already records
# ======================================================================================================================================
# (evaluation kind, decisions that count (None = any), event type). An evaluation announces a decision; it never carries the reasons or any personal detail.
EVALUATION_EVENTS = (
    ("supplier_registration", None, "supplier.registered"),
    ("volunteer_registration", ("auto_approved",), "volunteer.verified"),
    ("shelter_request", ("auto_approved",), "shelter_request.verified"),
    ("citizen_report", ("escalated",), "report.escalated"),
    ("delivery_confirmation", ("auto_approved",), "delivery.confirmed"),
)


def from_evaluation(ev):
    """The event an evaluation implies, or None."""
    for kind, decisions, type_ in EVALUATION_EVENTS:
        if ev["kind"] != kind or (decisions is not None and ev["decision"] not in decisions):
            continue
        base = {"decision": ev["decision"], "evaluation": ev["id"]}
        data = {"supplier.registered": {**base, "account_id": ev["record_id"]}, "volunteer.verified": {**base, "account_id": ev["record_id"]},
                "shelter_request.verified": {**base, "request_ref": ev["record_id"]},
                "report.escalated": {**base, "report_ref": ev["record_id"], "urgency": "urgent" if ev.get("urgent") else "normal"},
                "delivery.confirmed": {**base, "unit": ev["record_id"], "stage": str((ev.get("extra") or {}).get("stage") or "receipt"), "qty": int((ev.get("extra") or {}).get("qty") or 0)}}[type_]
        return make_event(type_, ev["record_id"], data, id=event_id(type_, ev["id"]), correlation_id="cor-" + sha(ev["kind"], ev["record_id"])[:16], actor="rule-engine")
    return None


BOARD_EVENTS = {"pickup": "pickup.created", "count": "inventory.updated", "unavailable": "volunteer.withdrew", "withdraw": "volunteer.withdrew"}


def from_board_log(entry):
    """The event implied by one board log entry (the board's own record of a committed command), or None. The id comes from the request id,
    so reading the same entry twice, or an entry the client retried, yields the same event."""
    kind = entry.get("kind")
    type_ = BOARD_EVENTS.get(kind)
    if not type_:
        return None
    rev, req = entry.get("revision"), entry.get("request") or f"rev{entry.get('revision')}"
    if type_ == "pickup.created":
        data = {"pickup": str(entry.get("pickup") or entry.get("id") or ""), "qty": int(entry.get("qty") or 0), "revision": rev}
    elif type_ == "inventory.updated":
        data = {"hub": str(entry.get("key") or ""), "qty": int(entry.get("qty") or 0), "revision": rev}
    else:
        data = {"key": str(entry.get("key") or ""), "revision": rev}
    return make_event(type_, data.get("pickup") or data.get("hub") or data.get("key"), data, id=event_id(type_, req), correlation_id="cor-" + sha(req)[:16],
                      causation_id=req, actor="board", time_iso=str(entry["time"]) if entry.get("time") else None)


class BoardEventReconciler:
    """Turns new board log entries into outbox events. The board log is written in the same transaction as the change it describes, so it is
    a record that cannot be missing; this is the safety net that makes event publication independent of whether the request that made the change
    survived long enough to publish. Run after every write and on a schedule. If it falls so far behind that log entries were dropped, it says so."""

    CURSOR = ("EVENTCURSOR#board", "C")

    def __init__(self, store, outbox, table):
        self.store, self.outbox, self.table = store, outbox, table

    def run(self):
        doc = self.store.get()
        cur = self.table.get(*self.CURSOR) or {"revision": 0}
        log = [e for e in doc.get("log", []) if isinstance(e.get("revision"), int) and e["revision"] > cur["revision"]]
        made, gap = 0, False
        if log and min(e["revision"] for e in log) > cur["revision"] + 1 and cur["revision"] > 0:
            # entries between the cursor and the oldest kept entry were trimmed from the board log before we saw them
            oldest = min(e["revision"] for e in log)
            gap = True
            self.outbox.add(make_event("reconciliation.gap", f"rev{cur['revision']}", {"expected_from": cur["revision"] + 1, "found_from": oldest},
                                       id=event_id("reconciliation.gap", cur["revision"], oldest), actor="system"))
        for entry in sorted(log, key=lambda e: e["revision"]):
            ev = from_board_log(entry)
            if ev and self.outbox.add(ev):
                made += 1
        top = max([e["revision"] for e in log] + [cur["revision"]])
        if top > cur["revision"]:
            try:
                self.table.update(*self.CURSOR, {"set": {"revision": top}}, ("or", ("absent",), ("lt", "revision", top)))
            except ConditionFailed:
                pass                      # another run advanced it further; nothing is lost either way, because event ids are deterministic
        return {"new_events": made, "cursor": top, "gap": gap}
