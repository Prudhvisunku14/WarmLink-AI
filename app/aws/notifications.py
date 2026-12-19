"""Notifications: one `Notifier`, interchangeable providers, and nothing that can send a real message by accident.

Providers
  in_app   the default. An item the person sees in the application (a DynamoDB item with a 30-day ttl). Sends nothing anywhere.
  mock     a recording stand-in for email and SMS. Stores a hash of the destination and the message text, so a test (or a person demonstrating the
           flow) can see what WOULD have been sent. Sends nothing anywhere.
  ses      Amazon SES, email.   \\  built lazily, from request builders that are unit tested against a fake client. Never run against AWS.
  sns      Amazon SNS, SMS.     //  Refused at construction unless BOTH WARMLINK_AWS_ENABLE and WARMLINK_NOTIFY_LIVE are on, and refused again at send.

What the Notifier enforces whichever provider is behind it
  * a person is only messaged on a channel they opted in to, and email/SMS only to a contact that has been VERIFIED;
  * one message per (event, person, channel): a redelivered event cannot send twice (conditional write before the send);
  * a per-person, per-channel rate limit (fixed window), so a flood of events cannot flood a person;
  * messages carry a title and a short plain sentence built from identifiers and counts, never a code, token, password or coordinates (`safe_text`);
  * every attempt, sent or refused, is audited in the "notifications" stream by account id, channel and outcome, never by address or message body.

SES and SNS also need things only the account owner can provide (a verified sender identity, SMS sandbox exit, an origination number). Those are listed
in docs/aws-service-limitations.md; none is created by this code.
"""

import hashlib
import json
import re
import secrets
import time

from aws.audit import AuditLog
from aws.tables import ConditionFailed, absent

CHANNELS = ("in_app", "email", "sms")
LIMITS = {"in_app": (60, 3600), "email": (5, 3600), "sms": (3, 3600)}
IN_APP_TTL = 30 * 86400
DEFAULT_PREFS = {"in_app": True, "email": False, "sms": False}
_SECRETISH = re.compile(r"(?i)(\b\d{4,8}\b|bearer\s+\S+|eyJ[A-Za-z0-9_\-]{10,}|password\s*[:=]\s*\S+|[\w.+-]+@[\w-]+\.[\w.]+|\b\d{10,}\b)")


class SendRefused(Exception):
    pass


def safe_text(text, limit=240):
    """Removes anything that looks like a one-time code, a token, an email address or a phone number from a message before it is stored or sent."""
    return _SECRETISH.sub("[removed]", str(text or ""))[:limit]


def mask(address):
    h = hashlib.sha256(str(address).encode()).hexdigest()
    return h[:12]


class Message:
    def __init__(self, kind, title, body="", severity="info", ref="", correlation_id="", event_id=""):
        self.kind, self.severity, self.ref, self.correlation_id, self.event_id = str(kind)[:40], severity if severity in ("info", "warning", "critical") else "info", str(ref)[:80], str(correlation_id)[:40], str(event_id)[:80]
        self.title, self.body = safe_text(title, 100), safe_text(body, 300)

    def as_dict(self):
        return {"kind": self.kind, "title": self.title, "body": self.body, "severity": self.severity, "ref": self.ref}


# ======================================================================================================================================
# Providers
# ======================================================================================================================================
class InAppProvider:
    channel, live, name = "in_app", False, "in-app"

    def __init__(self, table, clock=time.time):
        self.table, self.clock = table, clock

    def send(self, recipient, destination, message):
        now = self.clock()
        sk = f"{int(now * 1000):015d}-{secrets.token_hex(3)}"
        self.table.put({"pk": f"NOTIF#{recipient}", "sk": sk, **message.as_dict(), "time": now, "read": 0, "ttl": int(now) + IN_APP_TTL})
        return {"delivered": True, "simulated": False, "id": sk}

    def list(self, recipient, limit=50, unread_only=False):
        rows = self.table.query(f"NOTIF#{recipient}", forward=False, limit=limit)
        return [{"id": r["sk"], **{k: r[k] for k in ("kind", "title", "body", "severity", "ref", "time", "read")}} for r in rows if not (unread_only and r["read"])]

    def mark_read(self, recipient, note_id):
        try:
            self.table.update(f"NOTIF#{recipient}", note_id, {"set": {"read": 1}}, ("exists",))
            return True
        except ConditionFailed:
            return False


class MockProvider:
    """Records what would have been sent. Nothing leaves the process."""
    live = False
    simulated = True

    def __init__(self, channel, table, clock=time.time):
        self.channel, self.table, self.clock, self.name = channel, table, clock, f"mock-{channel}"

    def send(self, recipient, destination, message):
        now = self.clock()
        sk = f"{int(now * 1000):015d}-{secrets.token_hex(3)}"
        self.table.put({"pk": f"MOCKOUT#{self.channel}", "sk": sk, "recipient": recipient, "destination_hash": mask(destination), **message.as_dict(), "time": now,
                        "ttl": int(now) + 7 * 86400})
        return {"delivered": False, "simulated": True, "id": sk}

    def outbox(self, limit=50):
        return self.table.query(f"MOCKOUT#{self.channel}", forward=False, limit=limit)


class _Live:
    live, simulated = True, False

    def __init__(self, config, client=None):
        if not (config.aws_enabled and config.notify_live):
            raise SendRefused(f"{type(self).__name__} sends real messages. It needs WARMLINK_AWS_ENABLE=yes and WARMLINK_NOTIFY_LIVE=yes, which only an approved deployment sets.")
        self.config, self._client = config, client

    def client(self, service):
        if self._client is None:
            import boto3
            self._client = boto3.client(service, region_name=self.config.region)
        return self._client


class SesProvider(_Live):
    channel, name = "email", "ses"

    def __init__(self, config, sender, client=None, configuration_set=""):
        super().__init__(config, client)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", sender or ""):
            raise SendRefused("SES needs a verified sender address.")
        self.sender, self.configuration_set = sender, configuration_set

    def request(self, destination, message):
        req = {"Source": self.sender, "Destination": {"ToAddresses": [destination]},
               "Message": {"Subject": {"Data": message.title, "Charset": "UTF-8"}, "Body": {"Text": {"Data": message.body or message.title, "Charset": "UTF-8"}}}}
        if self.configuration_set:
            req["ConfigurationSetName"] = self.configuration_set
        return req

    def send(self, recipient, destination, message):
        out = self.client("ses").send_email(**self.request(destination, message))
        return {"delivered": True, "simulated": False, "id": out.get("MessageId", "")}


class SnsProvider(_Live):
    channel, name = "sms", "sns"

    def request(self, destination, message):
        if not re.fullmatch(r"\+\d{8,15}", destination or ""):
            raise SendRefused("SNS needs a phone number in international format.")
        return {"PhoneNumber": destination, "Message": f"{message.title}. {message.body}"[:140],
                "MessageAttributes": {"AWS.SNS.SMS.SMSType": {"DataType": "String", "StringValue": "Transactional"}}}

    def send(self, recipient, destination, message):
        out = self.client("sns").publish(**self.request(destination, message))
        return {"delivered": True, "simulated": False, "id": out.get("MessageId", "")}


def providers_for(config, table, sender="", clients=None, clock=time.time):
    """The providers for a configuration. `in_app` and `mock` can never send anything; `ses` and `sns` refuse unless live sending is switched on."""
    clients = clients or {}
    out = {"in_app": InAppProvider(table, clock)}
    if config.notify_provider == "mock":
        out["email"], out["sms"] = MockProvider("email", table, clock), MockProvider("sms", table, clock)
    elif config.notify_provider == "ses":
        out["email"] = SesProvider(config, sender, clients.get("ses"))
        out["sms"] = MockProvider("sms", table, clock)
    elif config.notify_provider == "sns":
        out["sms"] = SnsProvider(config, clients.get("sns"))
        out["email"] = MockProvider("email", table, clock)
    return out


# ======================================================================================================================================
# The notifier
# ======================================================================================================================================
class Notifier:
    def __init__(self, table, providers, contacts=None, clock=time.time, limits=None):
        """`contacts(account_id, channel)` returns (destination, verified) or (None, False). It is the only place an address is read, and it is not stored."""
        self.table, self.providers, self.contacts, self.clock = table, providers, contacts or (lambda a, c: (None, False)), clock
        self.limits = {**LIMITS, **(limits or {})}
        self.log = AuditLog(table, "notifications", clock=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock())))

    # -- preferences
    def preferences(self, account_id):
        item = self.table.get(f"NPREF#{account_id}", "P")
        return {**DEFAULT_PREFS, **(json.loads(item["prefs"]) if item else {})}

    def set_preferences(self, account_id, patch):
        prefs = self.preferences(account_id)
        for k, v in patch.items():
            if k in CHANNELS and isinstance(v, bool):
                prefs[k] = v
        prefs["in_app"] = True                       # the in-application list is how a person always sees what concerns them
        self.table.put({"pk": f"NPREF#{account_id}", "sk": "P", "prefs": json.dumps(prefs)})
        self.log.append(account_id, "preferences_changed", "notifications", account_id, "", {k: prefs[k] for k in patch if k in prefs})
        return prefs

    # -- sending
    def _within_limit(self, account_id, channel):
        n, window = self.limits[channel]
        start = int(self.clock() // window) * window
        try:
            self.table.update(f"NLIMIT#{account_id}#{channel}", f"W#{start}", {"add": {"n": 1}, "set": {"ttl": start + 2 * window}}, ("or", ("attr_absent", "n"), ("lt", "n", n)))
            return True
        except ConditionFailed:
            return False

    def _record(self, account_id, channel, outcome, message, provider=""):
        self.log.append("notifier", "notification_" + outcome, "notifications", account_id,
                        "", {"channel": channel, "kind": message.kind, "event": message.event_id, "provider": provider})

    def notify(self, account_id, message, channels=("in_app",)):
        """Try each requested channel. Returns {channel: outcome} where outcome is one of
        sent, simulated, duplicate, not_opted_in, no_verified_contact, rate_limited, no_provider, failed."""
        out = {}
        prefs = self.preferences(account_id)
        for channel in channels:
            provider = self.providers.get(channel)
            if provider is None:
                out[channel] = "no_provider"
                continue
            if not prefs.get(channel):
                out[channel] = "not_opted_in"
                self._record(account_id, channel, "not_opted_in", message)
                continue
            destination = None
            if channel != "in_app":
                destination, verified = self.contacts(account_id, channel)
                if not destination or not verified:
                    out[channel] = "no_verified_contact"
                    self._record(account_id, channel, "no_verified_contact", message)
                    continue
            key = sha_key(message.event_id or message.ref or message.title, account_id, channel)
            try:
                self.table.put({"pk": f"NSENT#{key}", "sk": "S", "ttl": int(self.clock()) + 7 * 86400, "state": "claimed"}, absent())
            except ConditionFailed:
                out[channel] = "duplicate"
                continue
            if not self._within_limit(account_id, channel):
                self.table.delete(f"NSENT#{key}", "S")
                out[channel] = "rate_limited"
                self._record(account_id, channel, "rate_limited", message)
                continue
            try:
                result = provider.send(account_id, destination, message)
            except Exception as exc:
                self.table.delete(f"NSENT#{key}", "S")           # release, so a redelivery can try again
                out[channel] = "failed"
                self._record(account_id, channel, "failed", message, provider.name)
                if isinstance(exc, SendRefused):
                    out[channel] = "no_provider"
                continue
            out[channel] = "simulated" if result.get("simulated") else "sent"
            self._record(account_id, channel, out[channel], message, provider.name)
        return out


def sha_key(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:40]
