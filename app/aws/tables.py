"""A small table abstraction over DynamoDB, with two implementations.

  MemoryTable   an in-memory STAND-IN used by the tests and by local runs. It follows DynamoDB's documented rules for the operations it offers
                (conditional writes, atomic transactions of at most 100 items and 4 MB, a 400 KB item limit, one item per key, eventually
                deleted TTL items, throttling and transient errors on request). It is a mock: passing against it is NOT evidence that a real
                table behaves the same. See docs/aws-local-testing.md for what it does not model.
  DynamoTable   builds real DynamoDB requests (expressions, attribute encoding, error mapping) and sends them with a boto3 client that is
                imported lazily. Its request building is unit tested against recorded expectations; it has never been run against AWS.

Keys are always two strings, `pk` and `sk`. A global secondary index is addressed as index="gsi1", using the attributes `gsi1pk` and `gsi1sk`.

Conditions are plain tuples so that both implementations read the same description:
    ("absent",)  ("exists",)  ("attr_absent", a)  ("attr_exists", a)  ("eq"|"lt"|"lte"|"gt"|"gte", a, value)  ("and", c...)  ("or", c...)
A missing attribute never satisfies a comparison. `ne` is deliberately not offered: DynamoDB's treatment of a missing attribute in <> is easy to get wrong.
"""

import copy
import json
import re
import threading
import time
from collections import Counter, namedtuple

MAX_ITEM_BYTES = 400 * 1024
MAX_TX_ITEMS = 100
MAX_TX_BYTES = 4 * 1024 * 1024
INDEXES = {"gsi1": ("gsi1pk", "gsi1sk"), "gsi2": ("gsi2pk", "gsi2sk")}


class TableError(Exception):
    pass


class ConditionFailed(TableError):
    pass


class TransactionCanceled(TableError):
    def __init__(self, message, reasons=()):
        super().__init__(message)
        self.reasons = list(reasons)      # one entry per operation: None (it would have succeeded) or a short code

    @property
    def condition_failed(self):
        return any(r == "ConditionalCheckFailed" for r in self.reasons)


class ItemTooLarge(TableError):
    pass


class Throttled(TableError):
    """Retryable: the table is over its capacity right now."""


class Transient(TableError):
    """Retryable: a network or service hiccup."""


RETRYABLE = (Throttled, Transient)

Put = namedtuple("Put", "item cond", defaults=(None,))
Update = namedtuple("Update", "pk sk spec cond", defaults=(None,))
Delete = namedtuple("Delete", "pk sk cond", defaults=(None,))
Check = namedtuple("Check", "pk sk cond")


def exists():
    return ("exists",)


def absent():
    return ("absent",)


def eq(attr, value):
    return ("eq", attr, value)


def _size(value):
    if isinstance(value, bytes):
        return len(value)
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    if isinstance(value, dict):
        return sum(_size(k) + _size(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return sum(_size(v) for v in value) + 3
    return len(str(value)) or 1


def item_size(item):
    """Approximate stored size in bytes (names plus values). DynamoDB counts slightly differently; the limit it enforces is 400 KB."""
    return _size(item)


def check_condition(cond, item):
    """Evaluate a condition tuple (or a list of them, ANDed) against an item (None when the item does not exist)."""
    if cond is None:
        return True
    if isinstance(cond, list):
        return all(check_condition(c, item) for c in cond)
    op = cond[0]
    if op == "absent":
        return item is None
    if op == "exists":
        return item is not None
    if op == "and":
        return all(check_condition(c, item) for c in cond[1:])
    if op == "or":
        return any(check_condition(c, item) for c in cond[1:])
    attr = cond[1]
    if op == "attr_absent":
        return item is None or attr not in item
    if op == "attr_exists":
        return item is not None and attr in item
    if item is None or attr not in item:
        return False
    have, want = item[attr], cond[2]
    try:
        return {"eq": have == want, "lt": have < want, "lte": have <= want, "gt": have > want, "gte": have >= want}[op]
    except TypeError:
        return False


def apply_update(item, spec):
    """`spec` keys: set {attr: v}, add {attr: n} (numeric increment, an absent attribute counts as 0), remove [attr], if_absent {attr: v}."""
    out = dict(item)
    for a, v in (spec.get("if_absent") or {}).items():
        out.setdefault(a, copy.deepcopy(v))
    for a, v in (spec.get("set") or {}).items():
        out[a] = copy.deepcopy(v)
    for a, n in (spec.get("add") or {}).items():
        out[a] = out.get(a, 0) + n
    for a in spec.get("remove") or ():
        out.pop(a, None)
    return out


def _check_item(item):
    if not isinstance(item.get("pk"), str) or not isinstance(item.get("sk"), str) or not item["pk"] or not item["sk"]:
        raise TableError("Every item needs non-empty string keys pk and sk.")
    if item_size(item) > MAX_ITEM_BYTES:
        raise ItemTooLarge(f"Item is {item_size(item)} bytes; DynamoDB allows {MAX_ITEM_BYTES}.")


class MemoryTable:
    """The in-memory stand-in. Thread safe: every operation holds one lock, which is how it provides the atomicity DynamoDB provides."""
    kind = "memory-mock"

    def __init__(self, name="memory"):
        self.name = name
        self._items = {}
        self._lock = threading.RLock()
        self._faults = []              # [operation, exception factory, remaining, after_commit]
        self._tokens = {}              # ClientRequestToken -> True: a repeated token is a replay, not a second write
        self.calls = Counter()
        self.before_write = None       # test hook: called as before_write(operation) just before a write takes the table lock (to force interleavings)

    # -- fault injection (tests of retry and failure handling) ------------------------------------------------------------------
    def inject(self, operation, error=Throttled, times=1, after_commit=False):
        """The next `times` calls of `operation` ("get", "put", "update", "delete", "query", "transact" or "*") raise `error`.
        With after_commit=True a write is APPLIED first and the error is raised afterwards, which is what a lost response looks like."""
        self._faults.append([operation, error, times, after_commit])

    def _fault(self, op):
        """Raises an injected error before the operation. Returns a callable that raises an after-commit error, or None."""
        self.calls[op] += 1
        for f in self._faults:
            if f[0] in (op, "*") and f[2] > 0:
                f[2] -= 1
                if f[3]:
                    def late(f=f, op=op):
                        raise f[1](f"injected {f[1].__name__} after {op} was applied")
                    return late
                raise f[1](f"injected {f[1].__name__} on {op}")
        return None

    # -- single-item operations -------------------------------------------------------------------------------------------------
    def get(self, pk, sk):
        with self._lock:
            self._fault("get")
            return copy.deepcopy(self._items.get((pk, sk)))

    def put(self, item, cond=None):
        self.before_write and self.before_write("put")
        with self._lock:
            late = self._fault("put")
            _check_item(item)
            key = (item["pk"], item["sk"])
            if not check_condition(cond, self._items.get(key)):
                raise ConditionFailed(f"condition failed on {key[0]} / {key[1]}")
            self._items[key] = copy.deepcopy(item)
            if late:
                late()

    def update(self, pk, sk, spec, cond=None):
        """An upsert, like UpdateItem: a missing item is created from the keys and the update. Returns the new item."""
        self.before_write and self.before_write("update")
        with self._lock:
            late = self._fault("update")
            current = self._items.get((pk, sk))
            if not check_condition(cond, current):
                raise ConditionFailed(f"condition failed on {pk} / {sk}")
            new = apply_update(current if current is not None else {"pk": pk, "sk": sk}, spec)
            _check_item(new)
            self._items[(pk, sk)] = new
            if late:
                late()
            return copy.deepcopy(new)

    def delete(self, pk, sk, cond=None):
        self.before_write and self.before_write("delete")
        with self._lock:
            self._fault("delete")
            if not check_condition(cond, self._items.get((pk, sk))):
                raise ConditionFailed(f"condition failed on {pk} / {sk}")
            self._items.pop((pk, sk), None)

    def query(self, pk, sk_begins=None, index=None, forward=True, limit=None):
        with self._lock:
            self._fault("query")
            pk_attr, sk_attr = ("pk", "sk") if index is None else INDEXES[index]
            rows = [it for it in self._items.values() if it.get(pk_attr) == pk and sk_attr in it and (sk_begins is None or str(it[sk_attr]).startswith(sk_begins))]
            rows.sort(key=lambda it: str(it[sk_attr]), reverse=not forward)
            return copy.deepcopy(rows[:limit] if limit else rows)

    # -- transactions -----------------------------------------------------------------------------------------------------------
    def transact(self, ops, token=None):
        """All operations succeed together or none is applied. A key may appear once. At most 100 operations and 4 MB.
        A repeated `token` (DynamoDB's ClientRequestToken) is acknowledged without applying anything a second time."""
        self.before_write and self.before_write("transact")
        with self._lock:
            late = self._fault("transact")
            if token is not None and token in self._tokens:
                return
            ops = list(ops)
            if not 1 <= len(ops) <= MAX_TX_ITEMS:
                raise TableError(f"A transaction needs 1 to {MAX_TX_ITEMS} operations, got {len(ops)}.")
            keys = [(o.item["pk"], o.item["sk"]) if isinstance(o, Put) else (o.pk, o.sk) for o in ops]
            if len(set(keys)) != len(keys):
                raise TableError("A transaction may not touch the same item twice.")
            staged, reasons, total = {}, [], 0
            for op, key in zip(ops, keys):
                current = self._items.get(key)
                if not check_condition(op.cond, current):
                    reasons.append("ConditionalCheckFailed")
                    continue
                reasons.append(None)
                if isinstance(op, Put):
                    _check_item(op.item)
                    total += item_size(op.item)
                    staged[key] = copy.deepcopy(op.item)
                elif isinstance(op, Update):
                    new = apply_update(current if current is not None else {"pk": key[0], "sk": key[1]}, op.spec)
                    _check_item(new)
                    total += item_size(new)
                    staged[key] = new
                elif isinstance(op, Delete):
                    staged[key] = None
            if any(reasons):
                raise TransactionCanceled("transaction cancelled: a condition failed", reasons)
            if total > MAX_TX_BYTES:
                raise TableError(f"Transaction is {total} bytes; DynamoDB allows {MAX_TX_BYTES}.")
            for key, new in staged.items():
                if new is None:
                    self._items.pop(key, None)
                else:
                    self._items[key] = new
            if token is not None:
                self._tokens[token] = True
            if late:
                late()

    # -- helpers for tests ------------------------------------------------------------------------------------------------------
    def sweep_ttl(self, now=None):
        """Simulates DynamoDB's background TTL deletion (which in reality runs some time after expiry, so code must not rely on it)."""
        now = time.time() if now is None else now
        with self._lock:
            for key in [k for k, v in self._items.items() if isinstance(v.get("ttl"), (int, float)) and v["ttl"] <= now]:
                del self._items[key]

    def scan_all(self):
        with self._lock:
            return copy.deepcopy(list(self._items.values()))

    def count(self, pk_prefix=""):
        with self._lock:
            return sum(1 for k in self._items if k[0].startswith(pk_prefix))


# ======================================================================================================================================
# The AWS implementation. Request building is pure and unit tested; sending needs a boto3 client and real credentials.
# ======================================================================================================================================
_NAME = re.compile(r"[^A-Za-z0-9_]")


def encode(value):
    """Python value -> DynamoDB attribute value."""
    if value is None:
        return {"NULL": True}
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, (int, float)):
        return {"N": repr(value)}
    if isinstance(value, str):
        return {"S": value}
    if isinstance(value, (bytes, bytearray)):
        return {"B": bytes(value)}
    if isinstance(value, (list, tuple)):
        return {"L": [encode(v) for v in value]}
    if isinstance(value, dict):
        return {"M": {str(k): encode(v) for k, v in value.items()}}
    raise TypeError(f"cannot store {type(value).__name__}")


def decode(av):
    (kind, value), = av.items()
    if kind == "NULL":
        return None
    if kind == "N":
        number = float(value)
        return int(value) if number == int(number) and "." not in value and "e" not in value.lower() else number
    if kind in ("S", "BOOL"):
        return value
    if kind == "B":
        return bytes(value)
    if kind == "L":
        return [decode(v) for v in value]
    if kind == "M":
        return {k: decode(v) for k, v in value.items()}
    raise TypeError(f"unsupported attribute type {kind}")


class _Expr:
    """Collects #name and :value placeholders for one request."""

    def __init__(self):
        self.names, self.values, self._n = {}, {}, 0

    def name(self, attr):
        for k, v in self.names.items():
            if v == attr:
                return k
        key = f"#n{len(self.names)}"
        self.names[key] = attr
        return key

    def value(self, v):
        key = f":v{len(self.values)}"
        self.values[key] = encode(v)
        return key


def compile_condition(cond, expr):
    if isinstance(cond, list):
        cond = ("and", *cond)
    op = cond[0]
    if op == "absent":
        return f"attribute_not_exists({expr.name('pk')})"
    if op == "exists":
        return f"attribute_exists({expr.name('pk')})"
    if op in ("and", "or"):
        parts = [compile_condition(c, expr) for c in cond[1:]]
        return "(" + f" {op.upper()} ".join(parts) + ")"
    if op == "attr_absent":
        return f"attribute_not_exists({expr.name(cond[1])})"
    if op == "attr_exists":
        return f"attribute_exists({expr.name(cond[1])})"
    sym = {"eq": "=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[op]
    return f"{expr.name(cond[1])} {sym} {expr.value(cond[2])}"


def compile_update(spec, expr):
    sets, adds, removes = [], [], []
    for a, v in (spec.get("if_absent") or {}).items():
        sets.append(f"{expr.name(a)} = if_not_exists({expr.name(a)}, {expr.value(v)})")
    for a, v in (spec.get("set") or {}).items():
        sets.append(f"{expr.name(a)} = {expr.value(v)}")
    for a, n in (spec.get("add") or {}).items():
        adds.append(f"{expr.name(a)} {expr.value(n)}")
    for a in spec.get("remove") or ():
        removes.append(expr.name(a))
    out = []
    if sets:
        out.append("SET " + ", ".join(sets))
    if adds:
        out.append("ADD " + ", ".join(adds))
    if removes:
        out.append("REMOVE " + ", ".join(removes))
    return " ".join(out)


def _attach(request, expr, cond_expr=None, update_expr=None):
    if cond_expr:
        request["ConditionExpression"] = cond_expr
    if update_expr:
        request["UpdateExpression"] = update_expr
    if expr.names:
        request["ExpressionAttributeNames"] = expr.names
    if expr.values:
        request["ExpressionAttributeValues"] = expr.values
    return request


def _key(pk, sk):
    return {"pk": {"S": pk}, "sk": {"S": sk}}


def error_code(exc):
    return ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code", "")


def map_error(exc):
    code = error_code(exc)
    if code == "ConditionalCheckFailedException":
        return ConditionFailed(str(exc))
    if code == "TransactionCanceledException":
        reasons = [(r or {}).get("Code") if (r or {}).get("Code") not in (None, "None") else None for r in (getattr(exc, "response", {}) or {}).get("CancellationReasons", [])]
        return TransactionCanceled("transaction cancelled", reasons)
    if code in ("ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded", "TransactionConflictException"):
        return Throttled(code)
    if code in ("InternalServerError", "ServiceUnavailable", "RequestTimeout", "RequestTimeoutException"):
        return Transient(code)
    if code == "ValidationException" and "size" in str(exc).lower():
        return ItemTooLarge(str(exc))
    return None


class DynamoTable:
    """Talks to DynamoDB. NOT cloud-tested: no test has ever run it against AWS. It is constructed only when a configuration asks for it."""
    kind = "dynamodb"

    def __init__(self, name, client=None, region=None, endpoint=None):
        self.name = name
        if client is None:
            import boto3  # imported here so that nothing else in the application ever needs it

            client = boto3.client("dynamodb", region_name=region, endpoint_url=endpoint)
        self.client = client

    def _send(self, method, request):
        try:
            return getattr(self.client, method)(**request)
        except Exception as exc:
            mapped = map_error(exc)
            if mapped is None:
                raise
            raise mapped from exc

    # request builders (pure, unit tested) --------------------------------------------------------------------------------------------
    def build_get(self, pk, sk):
        return {"TableName": self.name, "Key": _key(pk, sk), "ConsistentRead": True}

    def build_put(self, item, cond=None):
        _check_item(item)
        expr = _Expr()
        request = {"TableName": self.name, "Item": {k: encode(v) for k, v in item.items()}}
        return _attach(request, expr, compile_condition(cond, expr) if cond else None)

    def build_update(self, pk, sk, spec, cond=None):
        expr = _Expr()
        update_expr = compile_update(spec, expr)
        request = {"TableName": self.name, "Key": _key(pk, sk), "ReturnValues": "ALL_NEW"}
        return _attach(request, expr, compile_condition(cond, expr) if cond else None, update_expr)

    def build_delete(self, pk, sk, cond=None):
        expr = _Expr()
        request = {"TableName": self.name, "Key": _key(pk, sk)}
        return _attach(request, expr, compile_condition(cond, expr) if cond else None)

    def build_query(self, pk, sk_begins=None, index=None, forward=True, limit=None):
        pk_attr, sk_attr = ("pk", "sk") if index is None else INDEXES[index]
        expr = _Expr()
        key = f"{expr.name(pk_attr)} = {expr.value(pk)}"
        if sk_begins is not None:
            key += f" AND begins_with({expr.name(sk_attr)}, {expr.value(sk_begins)})"
        request = {"TableName": self.name, "KeyConditionExpression": key, "ScanIndexForward": bool(forward),
                   "ExpressionAttributeNames": expr.names, "ExpressionAttributeValues": expr.values}
        if index:
            request["IndexName"] = index        # an index read is eventually consistent; callers needing certainty read the base item
        else:
            request["ConsistentRead"] = True
        if limit:
            request["Limit"] = limit
        return request

    def build_transact(self, ops, token=None):
        ops = list(ops)
        if not 1 <= len(ops) <= MAX_TX_ITEMS:
            raise TableError(f"A transaction needs 1 to {MAX_TX_ITEMS} operations, got {len(ops)}.")
        items = []
        for op in ops:
            if isinstance(op, Put):
                items.append({"Put": self.build_put(op.item, op.cond)})
            elif isinstance(op, Update):
                body = self.build_update(op.pk, op.sk, op.spec, op.cond)
                body.pop("ReturnValues", None)
                items.append({"Update": body})
            elif isinstance(op, Delete):
                items.append({"Delete": self.build_delete(op.pk, op.sk, op.cond)})
            else:
                expr = _Expr()
                items.append({"ConditionCheck": _attach({"TableName": self.name, "Key": _key(op.pk, op.sk)}, expr, compile_condition(op.cond, expr))})
        out = {"TransactItems": items}
        if token is not None:
            if not 1 <= len(token) <= 36:
                raise TableError("A transaction token is 1 to 36 characters.")
            out["ClientRequestToken"] = token
        return out

    # operations ------------------------------------------------------------------------------------------------------------------------
    def get(self, pk, sk):
        item = self._send("get_item", self.build_get(pk, sk)).get("Item")
        return {k: decode(v) for k, v in item.items()} if item else None

    def put(self, item, cond=None):
        self._send("put_item", self.build_put(item, cond))

    def update(self, pk, sk, spec, cond=None):
        out = self._send("update_item", self.build_update(pk, sk, spec, cond))
        return {k: decode(v) for k, v in out["Attributes"].items()}

    def delete(self, pk, sk, cond=None):
        self._send("delete_item", self.build_delete(pk, sk, cond))

    def query(self, pk, sk_begins=None, index=None, forward=True, limit=None):
        request, rows = self.build_query(pk, sk_begins, index, forward, limit), []
        while True:
            out = self._send("query", request)
            rows += [{k: decode(v) for k, v in it.items()} for it in out.get("Items", [])]
            if limit and len(rows) >= limit:
                return rows[:limit]
            if "LastEvaluatedKey" not in out:
                return rows
            request = {**request, "ExclusiveStartKey": out["LastEvaluatedKey"]}

    def transact(self, ops, token=None):
        self._send("transact_write_items", self.build_transact(ops, token))


def with_retries(fn, attempts=4, base_delay=0.05, sleep=time.sleep):
    """Retry a callable on throttling or a transient error, with exponential backoff. Condition failures are never retried here."""
    for n in range(attempts):
        try:
            return fn()
        except RETRYABLE:
            if n == attempts - 1:
                raise
            sleep(base_delay * (2 ** n))


def dump_for_debug(table):
    return json.dumps(table.scan_all(), default=lambda o: f"<{len(o)} bytes>" if isinstance(o, bytes) else str(o), sort_keys=True)
