"""Shared helpers for the DynamoDB repositories."""

import hashlib
import json
import secrets
import time

from aws.tables import ConditionFailed, TransactionCanceled, with_retries


class Contention(Exception):
    """A write kept losing its race after several attempts. The caller may retry later; nothing was applied."""


def sha(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def canon(value):
    """Canonical JSON: the same value always gives the same text, so hashes and digests are stable."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def new_id(prefix, n=5):
    return f"{prefix}-{secrets.token_hex(n).upper()}"


def run_tx(table, build, attempts=6, sleep=time.sleep):
    """Optimistic transaction loop. `build()` reads current state and returns (ops, result) or raises; the ops are committed in ONE DynamoDB
    transaction. If any condition fails (someone else got there first) the state is read again and `build()` runs again, up to `attempts`
    times. Throttling and transient errors are retried with a backoff, re-sending the SAME transaction under the same client request token, so a commit whose
    answer was lost is recognised and not applied twice (DynamoDB honours a repeated token for ten minutes; the in-memory mock does the same)."""
    last = None
    for n in range(attempts):
        ops, result = build()
        if not ops:
            return result
        token = secrets.token_hex(16)     # one token per attempt: a retry after a lost response is acknowledged, not applied twice
        try:
            with_retries(lambda: table.transact(ops, token=token), sleep=sleep)
            return result
        except TransactionCanceled as exc:
            if not exc.condition_failed:
                raise
            last = exc
        except ConditionFailed as exc:   # defensive: a table that reports a single condition failure
            last = exc
        sleep(min(0.02 * (2 ** n), 0.4) * (0.5 + secrets.randbelow(100) / 100))
    raise Contention(f"gave up after {attempts} attempts") from last
