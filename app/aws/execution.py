"""Where a heavy computation runs: inline in the request, or as a queued job picked up by a worker.

The multi-stop optimiser and the whole-plan analysis are CPU-bound and, on a large road graph, can take longer than an API Gateway request is allowed to
(29 s by default for a Lambda behind HTTP API; the integration timeout is a hard limit). Lambda can run up to 15 minutes, but not behind a synchronous
API call. So two executors share one interface:

  InlineExecutor   runs the function now, if the remaining time budget allows; otherwise it reports "deferred" without starting.
  QueuedExecutor   records a job (idempotent by its id), puts a message on a queue, and returns "queued"; a worker runs it and stores the result.
                   The caller polls `status(job_id)`. Message delivery is at least once, so the worker takes a lease and a finished job is never run twice.

The functions run are the application's own (`route_api`, `dispatch`, ...). Nothing here knows an optimisation rule. The queued path is a DESIGN that is
implemented and tested with in-memory stand-ins; no worker function, queue or table for it is provisioned (infra/aws/template.yaml declares the queue and
the function, ready to deploy, and docs/aws-deployment-plan.md says when to switch it on). The default is inline with a budget, which suits the Delhi demo
data (hundreds of records, estimate-based routing).
"""

import json
import time

from aws.common import canon, sha
from aws.tables import ConditionFailed, absent

LEASE = 15 * 60 + 30          # a worker's lease outlives the longest Lambda run
RESULT_BYTES = 300_000


class Deferred(Exception):
    pass


def job_id(kind, params):
    """Deterministic: the same request is the same job, so a double submit does not run twice."""
    return "job-" + sha(kind, canon(params))[:32]


class InlineExecutor:
    kind = "inline"

    def __init__(self, remaining_ms=lambda: 25_000, floor_ms=3_000):
        self.remaining_ms, self.floor_ms = remaining_ms, floor_ms

    def submit(self, kind, params, fn, expected_ms=0):
        left = self.remaining_ms()
        if left - expected_ms < self.floor_ms:
            return {"state": "deferred", "reason": f"{left} ms left in this request; {expected_ms} ms expected. Use the queued executor for this size.", "result": None}
        return {"state": "done", "result": fn(params)}


class QueuedExecutor:
    kind = "queued"

    def __init__(self, table, queue, clock=time.time):
        self.table, self.queue, self.clock = table, queue, clock

    def submit(self, kind, params, fn=None, expected_ms=0):
        jid = job_id(kind, params)
        now = self.clock()
        try:
            self.table.put({"pk": f"JOB#{jid}", "sk": "J", "kind": kind, "params": canon(params), "state": "queued", "created": now, "ttl": int(now) + 86400}, absent())
            self.queue.send(json.dumps({"job": jid}))
            return {"state": "queued", "job": jid, "result": None}
        except ConditionFailed:
            return {**self.status(jid), "job": jid}

    def status(self, jid):
        item = self.table.get(f"JOB#{jid}", "J")
        if item is None:
            return {"state": "unknown", "result": None}
        return {"state": item["state"], "result": json.loads(item["result"]) if item.get("result") else None, "error": item.get("error", "")}


class Worker:
    """The consumer for the job queue. `functions` maps a job kind to the function that computes it."""

    def __init__(self, table, functions, clock=time.time):
        self.table, self.functions, self.clock = table, functions, clock

    def handle(self, jid):
        now = self.clock()
        item = self.table.get(f"JOB#{jid}", "J")
        if item is None:
            raise LookupError("unknown job")
        if item["state"] in ("done", "failed"):
            return item["state"]
        try:
            self.table.update(f"JOB#{jid}", "J", {"set": {"state": "running", "lease": now + LEASE}},
                              ("or", ("eq", "state", "queued"), ("and", ("eq", "state", "running"), ("lt", "lease", now))))
        except ConditionFailed:
            raise RuntimeError("the job is being run by another worker")
        fn = self.functions.get(item["kind"])
        try:
            if fn is None:
                raise KeyError(item["kind"])
            result = json.dumps(fn(json.loads(item["params"])), default=str)
            if len(result) > RESULT_BYTES:
                raise ValueError("result too large to store")
        except Exception as exc:
            self.table.update(f"JOB#{jid}", "J", {"set": {"state": "failed", "error": type(exc).__name__}, "remove": ["lease"]})
            return "failed"
        self.table.update(f"JOB#{jid}", "J", {"set": {"state": "done", "result": result}, "remove": ["lease"]})
        return "done"
