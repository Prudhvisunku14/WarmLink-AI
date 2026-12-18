"""Phase 5B.1: background analyses over frozen snapshots, with honest status and no stale overwrite. DERIVED, READ-ONLY.

The primary allocation is returned as soon as it exists. The slower questions asked about it (which volunteer is critical,
who could back up whom) are analyses: each is requested for ONE snapshot version, runs on a worker thread within a time
budget, and is reported with a status the screen can show as it is:

  pending      requested, waiting for a worker
  calculating  running now
  completed    finished, every part exact within its budget
  partial      finished the part it could; the rest is marked "not calculated" in the payload
  timed_out    the budget ran out before anything usable existed
  stale        finished or running, but a newer snapshot has been requested since; kept so a screen can say so, never served as current
  failed       the calculation raised an error (the message is kept; nothing is hidden)

A snapshot version is (board revision, evaluation minute). A result is stored under its own key, so a slow job for an old
snapshot can finish at any time without touching what a newer snapshot has already produced. Nothing here writes to the board.
"""

import threading
import time
from collections import OrderedDict

PENDING, CALCULATING, COMPLETED, PARTIAL, TIMED_OUT, STALE, FAILED = (
    "pending", "calculating", "completed", "partial", "timed_out", "stale", "failed")
LABEL = {PENDING: "Analysis pending", CALCULATING: "Calculating", COMPLETED: "Completed", PARTIAL: "Partially completed",
         TIMED_OUT: "Timed out", STALE: "Stale result", FAILED: "Calculation failed"}
ACTIVE = (PENDING, CALCULATING)


class _Job:
    def __init__(self, kind, key, version, budget):
        self.kind, self.key, self.version, self.budget = kind, key, version, budget
        self.state = PENDING
        self.requested = time.time()
        self.started = self.finished = None
        self.payload = None
        self.error = None
        self.note = ""
        self.done = threading.Event()


class Analyses:
    """Bounded background runner. `workers` analyses run at once; the rest wait in `pending`."""

    def __init__(self, workers=2, keep=24):
        self._lock = threading.Lock()
        self._jobs = OrderedDict()
        self._latest = {}  # kind -> (version, key): the newest snapshot asked about
        self._slots = threading.BoundedSemaphore(workers)
        self._keep = keep

    # ------------------------------------------------------------------ requests
    def request(self, kind, key, version, fn, budget=8.0, wait=None):
        """Start (or find) the analysis `kind` for snapshot `key`. `fn(budget)` returns (payload, state, note) where state is
        completed, partial or timed_out. Waits up to `wait` seconds for it (None waits for it to finish) and returns the
        record as it stands."""
        with self._lock:
            job = self._jobs.get((kind, key))
            fresh = job is None
            if fresh:
                job = _Job(kind, key, version, budget)
                self._jobs[(kind, key)] = job
                last = self._latest.get(kind)
                if last is None or version >= last[0]:
                    self._latest[kind] = (version, key)
                self._trim()
        if fresh:
            threading.Thread(target=self._run, args=(job, fn), name=f"analysis-{kind}", daemon=True).start()
        if wait is None:
            job.done.wait()
        elif wait > 0:
            job.done.wait(wait)
        return self.record(job)

    def _run(self, job, fn):
        with self._slots:
            job.state, job.started = CALCULATING, time.time()
            try:
                payload, state, note = fn(job.budget)
                job.payload, job.state, job.note = payload, state, note or ""
            except Exception as exc:  # the failure is the result: it is reported, not swallowed
                job.state, job.error = FAILED, f"{type(exc).__name__}: {exc}"
            finally:
                job.finished = time.time()
                job.done.set()

    def _trim(self):
        while len(self._jobs) > self._keep:
            for k, j in self._jobs.items():
                if j.state not in ACTIVE:
                    del self._jobs[k]
                    break
            else:
                break

    # ------------------------------------------------------------------ reading
    def current(self, kind):
        with self._lock:
            return self._latest.get(kind)

    def record(self, job):
        """What a screen is shown. A job for a snapshot older than the newest one requested is labelled stale."""
        with self._lock:
            last = self._latest.get(job.kind)
        newer = bool(last and last[1] != job.key and last[0] > job.version)
        state = STALE if newer and job.state not in (FAILED,) else job.state
        took = None if not job.started else round((job.finished or time.time()) - job.started, 3)
        return {"kind": job.kind, "state": state, "label": LABEL[state], "reported_state": job.state, "stale": newer,
                "snapshot": job.key[:16], "version": list(job.version), "seconds": took, "budget_s": job.budget,
                "message": job.error or job.note or "", "current": not newer,
                "payload": job.payload}

    def status(self):
        with self._lock:
            rows = [(j.kind, j.key[:12], j.state) for j in self._jobs.values()]
        return {"jobs": len(rows), "active": sum(1 for r in rows if r[2] in ACTIVE), "by_state": {s: sum(1 for r in rows if r[2] == s) for s in LABEL}}
