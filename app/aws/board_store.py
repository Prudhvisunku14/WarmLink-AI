"""The live board in DynamoDB: the same store contract as `service.SQLiteStore`, so `service.execute` and every business rule run unchanged.

Why the board stays ONE aggregate. Inventory counts, reservations, pickups, trips, custody and receipts are rules that span several records
at once (plan.apply, invariants.check). SQLite makes that safe with one conditional UPDATE of one version number. DynamoDB can make a
write to several items atomic with a transaction, but it cannot evaluate those rules; re-implementing them per item would be a second,
separate copy of the business logic. So the aggregate is kept whole and committed with the same optimistic version check:

    HEAD   item   ver, generation, chunk count, SHA-256 of the compressed body, size
    CHUNK  items  the compressed JSON, split into pieces below the 400 KB item limit

`save(doc, expected)` is ONE TransactWriteItems: put the new chunks, and replace HEAD with a condition `ver = expected`. If another writer
committed first the transaction is cancelled and `save` returns False, exactly as SQLiteStore does, and nothing is written. Readers never see
a half-written board: they read HEAD, then the chunks of HEAD's generation, and verify the hash.

Limits that matter (also in docs/aws-service-limitations.md): one transaction is at most 100 items and 4 MB, so the compressed board may be
at most about 3.5 MB (the Phase 5B.2 demonstration board is about 25 KB compressed); every save rewrites the whole board, so write cost and
latency grow with its size; and all writers contend on HEAD, which is the point (that is what makes claims atomic) but caps sustained
throughput at a few writes a second. That is ample for a relief-coordination desk and is not a design for thousands of writers.
"""

import json
import time
import zlib

from aws import common
from aws.tables import ConditionFailed, Put, TransactionCanceled, Update, absent, with_retries
from service import initial

CHUNK_BYTES = 300_000
MAX_CHUNKS = 11            # 11 x 300 KB stays under the 4 MB transaction limit with room for HEAD and the revision record
REVISION_TTL_DAYS = 30


class BoardTooLarge(Exception):
    pass


class BoardCorrupt(Exception):
    pass


class DynamoBoardStore:
    """Drop-in for SQLiteStore. `board` names the aggregate ("live" is the only one the application uses)."""

    def __init__(self, table, board="live", clock=time.time, sleep=time.sleep):
        self.table, self.board, self.clock, self.sleep = table, board, clock, sleep
        self.name = "DynamoDB (in-memory mock)" if getattr(table, "kind", "") == "memory-mock" else "AWS DynamoDB"
        self.pk = f"BOARD#{board}"

    # -- the board -------------------------------------------------------------------------------------------------------------------
    def _head(self):
        return with_retries(lambda: self.table.get(self.pk, "HEAD"), sleep=self.sleep)

    def get(self):
        for _ in range(4):                # a writer may retire the generation between our two reads; read HEAD again
            head = self._head()
            if head is None:
                return initial()
            rows = with_retries(lambda: self.table.query(self.pk, f"CHUNK#{head['gen']}#"), sleep=self.sleep)
            if len(rows) != head["n"]:
                continue
            blob = b"".join(r["data"] for r in rows)
            if common.sha(blob.hex()) != head["sha"]:
                raise BoardCorrupt("The stored board does not match its recorded hash.")
            return json.loads(zlib.decompress(blob))
        raise BoardCorrupt("The board could not be read consistently.")

    def save(self, doc, expected):
        """True when committed; False when another writer changed the board first (nothing was written)."""
        blob = zlib.compress(json.dumps(doc, separators=(",", ":")).encode("utf-8"), 6)
        pieces = [blob[i:i + CHUNK_BYTES] for i in range(0, len(blob), CHUNK_BYTES)] or [b""]
        if len(pieces) > MAX_CHUNKS:
            raise BoardTooLarge(f"The board is {len(blob)} bytes compressed; one transaction can carry about {MAX_CHUNKS * CHUNK_BYTES}.")
        gen = f"{doc['version']:010d}-{common.new_id('G', 3)}"
        now = self.clock()
        ops = [Put({"pk": self.pk, "sk": f"CHUNK#{gen}#{i:03d}", "data": p}, absent()) for i, p in enumerate(pieces)]
        old = self._head()
        cond = ("or", ("absent",), ("eq", "ver", expected)) if expected == 0 else ("eq", "ver", expected)
        head = {"pk": self.pk, "sk": "HEAD", "ver": doc["version"], "gen": gen, "n": len(pieces), "sha": common.sha(blob.hex()), "size": len(blob),
                "prev_gen": (old or {}).get("gen", ""), "updated": now}
        ops.append(Put(head, cond))
        ops.append(Put({"pk": self.pk, "sk": f"REV#{doc['version']:012d}", "ver": doc["version"], "gen": gen, "size": len(blob), "time": now,
                        "ttl": int(now) + REVISION_TTL_DAYS * 86400}, None))
        try:
            # The token makes a retry after a lost response harmless: DynamoDB acknowledges a repeated token without applying it twice.
            with_retries(lambda: self.table.transact(ops, token=gen[-36:]), sleep=self.sleep)
        except TransactionCanceled as exc:
            if exc.condition_failed:
                return False
            raise
        except ConditionFailed:
            return False
        self._retire(old)
        return True

    def _retire(self, old):
        """Delete the generation BEFORE the previous one (a reader that raced a writer may still be reading the previous one). Best effort:
        `collect_garbage` removes anything this misses."""
        if not old or not old.get("prev_gen"):
            return
        try:
            for r in self.table.query(self.pk, f"CHUNK#{old['prev_gen']}#"):
                self.table.delete(r["pk"], r["sk"])
        except Exception:
            pass

    @staticmethod
    def _gen_version(gen):
        """The board version a generation id starts with (`0000000042-G...`), or None for an id this code did not write."""
        head = (gen or "").split("-", 1)[0]
        return int(head) if head.isdigit() else None

    def collect_garbage(self):
        """Remove chunk items of generations OLDER than the previous one. Safe to run at any time, including while writers commit.

        The earlier version built a keep-list of exactly {current, previous} from one read of HEAD and deleted everything else. A writer that
        committed after that read made its brand-new generation 'everything else', so the collector deleted the live board (BoardCorrupt).
        A keep-list taken from a snapshot is unsafe because the snapshot goes stale. The rule here depends only on something that can never go
        wrong with staleness: generation ids begin with the board version, versions only ever increase (HEAD moves by a conditional write
        on `ver`), and a HEAD that has gone stale can only name an OLDER threshold. So the collector deletes a chunk only when its version is
        strictly below the version of the previous generation of the HEAD it read. A generation committed afterwards has a higher version and
        is never touched; the current and previous generations of any HEAD at or after the snapshot are never touched either. Chunks whose id
        cannot be classified are left alone (a leak, never a loss).
        """
        head = self._head()
        if not head:
            return 0
        floor = self._gen_version(head.get("prev_gen") or head["gen"])
        if floor is None:
            return 0
        gone = 0
        for r in self.table.query(self.pk, "CHUNK#"):
            version = self._gen_version(r["sk"].split("#")[1])
            if version is not None and version < floor:
                self.table.delete(r["pk"], r["sk"])
                gone += 1
        return gone

    def revisions(self, limit=20):
        return [{k: r[k] for k in ("ver", "gen", "size", "time")} for r in self.table.query(self.pk, "REV#", forward=False, limit=limit)]

    # -- public feed, conflicts, imports (the rest of the SQLiteStore contract) -----------------------------------------------------
    def get_public(self, key):
        item = self.table.get(f"PUBLIC#{key}", "CURRENT")
        if not item:
            return {}
        return json.loads(zlib.decompress(item["blob"])) if item.get("blob") else json.loads(item["body"])

    def put_public(self, key, item):
        """Never replace a record with one from an older attempt."""
        attempt = item.get("attempt", "")
        try:
            raw = json.dumps(item)
            body = {"body": raw} if len(raw) < CHUNK_BYTES // 2 else {"blob": zlib.compress(raw.encode("utf-8"), 6)}     # a long shelter list is compressed
            self.table.put({"pk": f"PUBLIC#{key}", "sk": "CURRENT", "attempt": attempt, **body},
                           ("or", ("absent",), ("attr_absent", "attempt"), ("lte", "attempt", attempt)))
        except ConditionFailed:
            pass      # a newer attempt is already stored

    def note_conflict(self, entry):
        day, tail = entry["time"][:10], common.new_id("C", 3)
        self.table.put({"pk": f"CONFLICT#{day}", "sk": f"{entry['time']}#{tail}", "body": json.dumps(entry), "ttl": int(self.clock()) + 30 * 86400})

    def conflicts(self, since):
        out = []
        for day in sorted({since[:10], time.strftime("%Y-%m-%d", time.gmtime(self.clock() + 19800))}):
            out += [json.loads(r["body"]) for r in self.table.query(f"CONFLICT#{day}")]
        return sorted((e for e in out if e["time"] >= since), key=lambda e: e["time"], reverse=True)[:100]

    def note_import(self, entry):
        self.table.put({"pk": "IMPORTS#ledger", "sk": f"{entry['time']}#{common.new_id('I', 3)}", "body": json.dumps(entry)})

    def imports(self):
        return [json.loads(r["body"]) for r in self.table.query("IMPORTS#ledger", forward=False, limit=200)]
