"""Structured logging, correlation ids and CloudWatch metrics for the Lambda deployment.

* One JSON object per line on stdout (Lambda ships stdout to CloudWatch Logs). Fields: time, level, event, correlation_id, plus the keys the caller passes.
* Nothing sensitive is written. `redact` runs on every record: keys that name a credential, a contact detail or a position are replaced; string values
  are scrubbed for tokens, one-time codes, email addresses, phone numbers and coordinates. A log line carries identifiers, counts and outcomes.
* The correlation id comes from the caller's `X-Correlation-Id` header when it is well formed, otherwise from the API Gateway request id, otherwise it is
  generated. It is returned in the response and carried into events, so one action can be followed from the browser through the queue.
* Metrics use CloudWatch's Embedded Metric Format: a log line with an `_aws` block. No API call is made and no metric is published by this code; with the
  log group in place CloudWatch extracts the metrics. Metrics are published WITHOUT dimensions by the Lambda adapter: each distinct dimension value is a separately billed custom metric, so `emf` supports
  dimensions (never an identifier) but the application does not use them. With dimensions given, the metric is also published as a plain total.
"""

import contextvars
import json
import re
import sys
import time
import uuid

NAMESPACE = "WarmLink"
_CID = contextvars.ContextVar("warmlink_correlation_id", default="")
_VALID_CID = re.compile(r"^[A-Za-z0-9_.\-]{8,64}$")

SENSITIVE_WORDS = {"password", "passwd", "secret", "token", "otp", "authorization", "cookie", "csrf", "session", "email", "phone", "mobile", "lat", "lon",
                   "latitude", "longitude", "address", "code", "jti", "refresh", "access", "id_token", "credential", "credentials", "contact", "name"}
_PATTERNS = (
    (re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*"), "[jwt]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-~+/=]+"), "[bearer]"),
    (re.compile(r"(?i)(wl_session|wl_demo_session|session|csrf|token|password|passwd|secret|otp|code)\s*[=:]\s*[^\s;,&\"']+"), r"\1=[redacted]"),
    (re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+"), "[email]"),
    (re.compile(r"(?<![\w.:\-])\+?(?:\d[\s\-]?){9,14}\d(?![\w.:\-])"), "[number]"),
    (re.compile(r"(?<![\w.])-?\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}"), "[position]"),
)


def correlation_id():
    return _CID.get()


def set_correlation_id(value=None, fallback=None):
    """Adopt a well-formed id from the caller, else the platform's request id, else a new one. Returns the id in effect."""
    for candidate in (value, fallback):
        if isinstance(candidate, str) and _VALID_CID.match(candidate):
            _CID.set(candidate)
            return candidate
    cid = "cor-" + uuid.uuid4().hex[:20]
    _CID.set(cid)
    return cid


def scrub(text):
    out = str(text)
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact(value, depth=0):
    """A copy of `value` that is safe to log."""
    if depth > 6:
        return "[deep]"
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:60]:
            words = set(str(k).lower().replace("-", "_").split("_"))
            out[str(k)[:60]] = "[redacted]" if words & SENSITIVE_WORDS else redact(v, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [redact(v, depth + 1) for v in list(value)[:30]]
    if isinstance(value, bytes):
        return f"[{len(value)} bytes]"
    if isinstance(value, str):
        return scrub(value)[:300]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return scrub(repr(value))[:200]


LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}


class Logger:
    def __init__(self, level="INFO", stream=None, clock=time.time, component="warmlink"):
        self.level, self.stream, self.clock, self.component = LEVELS.get(str(level).upper(), 20), stream, clock, component

    def log(self, level, event, **fields):
        if LEVELS[level] < self.level:
            return None
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock())), "level": level, "component": self.component, "event": str(event)[:80],
                  "correlation_id": correlation_id(), **redact(fields)}
        line = json.dumps(record, separators=(",", ":"), default=str)
        (self.stream or sys.stdout).write(line + "\n")
        return record

    def debug(self, event, **f):
        return self.log("DEBUG", event, **f)

    def info(self, event, **f):
        return self.log("INFO", event, **f)

    def warning(self, event, **f):
        return self.log("WARNING", event, **f)

    def error(self, event, **f):
        return self.log("ERROR", event, **f)


# Metric names the alarms and the dashboard in infra/aws/template.yaml refer to. Dimensions: Route (a route template, never a path with ids) and Outcome.
METRICS = ("Requests", "ClientErrors", "ServerErrors", "LatencyMs", "AuthFailures", "ApprovalFailures", "DispatchFailures", "EventsProcessed", "EventsFailed",
           "OutboxPending", "ConditionConflicts", "Throttles", "AuditChainBroken")


def emf(metric, value, unit="Count", dimensions=None, now=None):
    """One Embedded Metric Format record (a dict to be written as a log line)."""
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric}")
    dims = {k: str(v)[:60] for k, v in (dimensions or {}).items()}
    return {"_aws": {"Timestamp": int((now or time.time()) * 1000),
                     "CloudWatchMetrics": [{"Namespace": NAMESPACE, "Dimensions": [sorted(dims), []] if dims else [[]], "Metrics": [{"Name": metric, "Unit": unit}]}]},
            **dims, metric: value}


def put_metric(metric, value, unit="Count", dimensions=None, stream=None, now=None):
    (stream or sys.stdout).write(json.dumps(emf(metric, value, unit, dimensions, now), separators=(",", ":")) + "\n")


def route_template(method, path):
    """A low-cardinality label for a request path: ids and tokens are collapsed, so metrics and logs never hold them."""
    parts = []
    for seg in path.split("?")[0].strip("/").split("/")[:6]:
        parts.append("{id}" if re.search(r"\d", seg) or len(seg) > 24 else seg[:24])
    return f"{method} /" + "/".join(parts)
