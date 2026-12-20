"""The Demo Mode relief board, persisted in Amazon DynamoDB (`run.py --demo --aws-board`).

What is stored in AWS. The operational board of the SIMULATED demonstration world: supplier blanket inventory, shelter requirements, pickups and who
claimed them, handovers, receipts and the activity log, as ONE versioned aggregate (see board_store.py). Every Duty Officer, Supplier and Volunteer
action goes through the unchanged business rules (`service.execute`, `plan.apply`, `invariants.check`) and is committed to DynamoDB with a
conditional write on the board revision; the next screen is read back from DynamoDB, not from a local copy.

What stays local. Sign-in accounts, incoming citizen reports and approval records of the demonstration stay in the local, clearly simulated SQLite
files under demo/. They are not moved to AWS.

Isolation. The table name MUST start with `warmlink-demo` and the board key is `demo`, so these records can never share a table or a key with
`warmlink-dev-*`, `warmlink-prod-*` or the live board. Everything written is simulated; real shelter/weather public data is the only non-simulated
content (and it is public).

Failure. Any AWS failure (no credentials, no network, throttling, missing table, a table that fails its integrity hash) is raised as
`StorageUnavailable` with a plain message. The web layer answers 503 and the screen shows it. A write is never reported as saved unless
DynamoDB confirmed the conditional transaction.

Local emulator. With `WARMLINK_DDB_ENDPOINT=http://127.0.0.1:8000` the SAME code runs against the official DynamoDB Local (Docker). That is an
emulator, not AWS cloud: the store reports it as such everywhere (`mode`: "local-emulator").
"""

import json
import re
import sqlite3
import time
import zlib
from contextlib import closing

from aws import common
from aws import config as cfgmod
from aws.board_store import BoardCorrupt, BoardTooLarge, DynamoBoardStore
from aws.tables import DynamoTable, TableError, with_retries
from service import initial
from storage_errors import StorageUnavailable  # noqa: F401  (re-exported: the web layer and tests import it from here too)

BOARD = "demo"
LINEAGE_PK, LINEAGE_SK = "BOARD#demo-meta", "LINEAGE"
TABLE_NAME = re.compile(r"^warmlink-demo[a-z0-9\-]*-data$")
LOCAL_CREDENTIALS = {"aws_access_key_id": "local", "aws_secret_access_key": "local"}      # DynamoDB Local ignores them; never used for AWS cloud
STAMP_LABEL = "SIMULATED relief data"


def _aws_error(exc, action):
    """Turn any SDK or table exception into one StorageUnavailable with a human message. The text never contains credentials or account numbers.
    Returns None for an exception this module does not recognise (the caller re-raises it unchanged)."""
    if isinstance(exc, StorageUnavailable):
        return exc
    name = type(exc).__name__
    code = ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code", "")
    if name in ("NoCredentialsError", "PartialCredentialsError") or code in ("UnrecognizedClientException", "InvalidSignatureException", "ExpiredTokenException", "ExpiredToken"):
        return StorageUnavailable(f"AWS refused the request: no valid AWS sign-in is configured on this computer. {action} Nothing was saved. Sign in with the AWS CLI and retry.", "aws_credentials", code or name)
    if code in ("AccessDeniedException", "AccessDenied"):
        return StorageUnavailable(f"AWS denied permission to use the demonstration table. {action} Nothing was saved.", "aws_denied", code)
    if code == "ResourceNotFoundException":
        return StorageUnavailable(f"The demonstration DynamoDB table does not exist in this region. {action} Deploy infra/aws/demo/template.yaml first.", "aws_table_missing", code)
    if isinstance(exc, BoardCorrupt):
        return StorageUnavailable("The board stored in DynamoDB failed its integrity check, so it was not shown. Nothing was changed.", "aws_integrity", str(exc))
    if isinstance(exc, BoardTooLarge):
        return StorageUnavailable("The board is larger than one DynamoDB transaction can hold. Nothing was saved.", "aws_too_large", "")
    if name in ("EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError", "ConnectionClosedError", "SSLError", "ProxyConnectionError"):
        return StorageUnavailable(f"Cannot reach AWS DynamoDB (network or endpoint down). {action} Nothing was saved.", "aws_unreachable", name)
    if name in ("Throttled", "Transient") or code in ("ThrottlingException", "ProvisionedThroughputExceededException", "RequestLimitExceeded"):
        return StorageUnavailable(f"AWS DynamoDB is busy or temporarily failing. {action} The result of the last attempt could not be confirmed; reload to see the stored state.", "aws_busy", code or name)
    if isinstance(exc, TableError) or type(exc).__module__.split(".")[0] in ("botocore", "boto3"):
        return StorageUnavailable(f"AWS DynamoDB returned an error ({code or name}). {action} Nothing was shown as saved.", "aws_error", code or name)
    return None


def _guarded(method, action):
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:                                    # noqa: BLE001 - classified below; anything unknown is re-raised unchanged
            mapped = _aws_error(exc, action)
            if mapped is None:
                raise
            raise mapped from exc
    wrapper.__name__ = method.__name__
    return wrapper


class AwsBoardStore(DynamoBoardStore):
    """DynamoBoardStore for the demonstration board, with failures made explicit and a read-back description for the screen."""

    def __init__(self, table, region, endpoint="", board=BOARD, **kw):
        super().__init__(table, board=board, **kw)
        self.region, self.endpoint = region, endpoint
        self.mode = "local-emulator" if endpoint else "aws-cloud"
        self.name = (f"DynamoDB Local emulator ({table.name})" if endpoint else f"Amazon DynamoDB ({table.name}, {region})")
        self._cache = {}          # generation -> decompressed board JSON. A generation is immutable, so a hit needs only the one-item HEAD read to be current.

    def _read(self):
        """DynamoBoardStore.get with a one-entry cache: HEAD is ALWAYS read from DynamoDB (that is what makes the answer current); the chunks are
        fetched, hash-verified and decompressed only when the generation changed."""
        for _ in range(4):
            head = self._head()
            if head is None:
                return initial()
            raw = self._cache.get(head["gen"])
            if raw is None:
                rows = with_retries(lambda: self.table.query(self.pk, f"CHUNK#{head['gen']}#"), sleep=self.sleep)
                if len(rows) != head["n"]:
                    continue
                blob = b"".join(r["data"] for r in rows)
                if common.sha(blob.hex()) != head["sha"]:
                    raise BoardCorrupt("The stored board does not match its recorded hash.")
                raw = zlib.decompress(blob)
                self._cache = {head["gen"]: raw}
            return json.loads(raw)
        raise BoardCorrupt("The board could not be read consistently.")

    # every contract method of the store, with failures raised as StorageUnavailable ------------------------------------------------
    head = _guarded(DynamoBoardStore._head, "The stored record could not be read.")
    get = _guarded(_read, "The board could not be read.")
    save = _guarded(DynamoBoardStore.save, "The change could not be written.")
    get_public = _guarded(DynamoBoardStore.get_public, "Public data could not be read.")
    put_public = _guarded(DynamoBoardStore.put_public, "Public data could not be written.")
    note_conflict = _guarded(DynamoBoardStore.note_conflict, "A conflict note could not be written.")
    conflicts = _guarded(DynamoBoardStore.conflicts, "Recent conflicts could not be read.")
    note_import = _guarded(DynamoBoardStore.note_import, "The import record could not be written.")
    imports = _guarded(DynamoBoardStore.imports, "Import records could not be read.")
    revisions = _guarded(DynamoBoardStore.revisions, "The revision history could not be read.")
    collect_garbage = _guarded(DynamoBoardStore.collect_garbage, "Cleanup could not run.")

    # -- what the screen shows ----------------------------------------------------------------------------------------------------
    def describe(self, history=8):
        """Read the board's record and chunks back from DynamoDB (consistent reads), verify the SHA-256 and the revision, and describe the result.

        This is an independent read of the stored bytes: it does not use any copy held by this process."""
        head = self.head()
        out = {"service": "Amazon DynamoDB", "mode": self.mode, "region": self.region, "table": self.table.name, "board_key": self.pk,
               "data": STAMP_LABEL, "persisted": bool(head), "verified": False}
        if not head:
            return {**out, "revision": 0, "history": [], "message": "Nothing has been written to this table yet."}
        rows = _guarded(lambda s, gen: s.table.query(s.pk, f"CHUNK#{gen}#"), "The stored chunks could not be read.")(self, head["gen"])
        blob = b"".join(r["data"] for r in rows)
        intact = len(rows) == head["n"] and common.sha(blob.hex()) == head["sha"]
        revision = json.loads(zlib.decompress(blob))["version"] if intact else None
        history = [{"revision": r["ver"], "bytes": r["size"], "written": _utc(r["time"])} for r in self.revisions(history)]
        return {**out, "revision": head["ver"], "verified": bool(intact and revision == head["ver"]), "chunks": head["n"], "bytes": head["size"],
                "sha256": head["sha"][:16] + "…", "generation": head["gen"], "written": _utc(head["updated"]), "history": history}


def _utc(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


# ======================================================================================================================================
# Connecting
# ======================================================================================================================================
def configure(env):
    """Validate the environment for the AWS demonstration board. Raises cfgmod.ConfigError with an actionable message."""
    config = cfgmod.load(env)
    config.require_aws("The AWS demonstration board")
    prefix = (env.get("WARMLINK_TABLE_PREFIX") or "warmlink-demo").strip()
    table = f"{prefix}-data"
    if not TABLE_NAME.match(table):
        raise cfgmod.ConfigError(f"The demonstration table is '{table}'. Its name must start with 'warmlink-demo' and end with '-data' so simulated records can never share "
                                 "a table with development or production data. Set WARMLINK_TABLE_PREFIX=warmlink-demo.")
    return config, table


def open_table(config, table_name, create_local=True):
    """A DynamoTable for the demonstration table. In the cloud the table must already exist (created by infra/aws/demo/template.yaml): this
    function never creates a paid resource. Against DynamoDB Local it creates the table when missing."""
    import boto3
    from botocore.config import Config
    options = {"region_name": config.region, "config": Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=15)}
    if config.ddb_endpoint:
        options.update(endpoint_url=config.ddb_endpoint, **LOCAL_CREDENTIALS)
    client = boto3.client("dynamodb", **options)
    try:
        status = client.describe_table(TableName=table_name)["Table"]["TableStatus"]
    except Exception as exc:                                         # noqa: BLE001
        code = ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code", "")
        if code == "ResourceNotFoundException" and config.ddb_endpoint and create_local:
            _create_local_table(client, table_name)
            status = "ACTIVE"
        else:
            raise _aws_error(exc, "The table could not be opened.") or exc
    if status != "ACTIVE":
        raise StorageUnavailable(f"The DynamoDB table {table_name} is {status}, not ACTIVE. Wait for it to finish and retry.", "aws_table_status", status)
    return DynamoTable(table_name, client=client)


def _create_local_table(client, name):
    keys = ("pk", "sk", "gsi1pk", "gsi1sk", "gsi2pk", "gsi2sk")
    client.create_table(
        TableName=name, BillingMode="PAY_PER_REQUEST", AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in keys],
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        GlobalSecondaryIndexes=[{"IndexName": g, "KeySchema": [{"AttributeName": g + "pk", "KeyType": "HASH"}, {"AttributeName": g + "sk", "KeyType": "RANGE"}],
                                 "Projection": {"ProjectionType": "ALL"}} for g in ("gsi1", "gsi2")])
    client.get_waiter("table_exists").wait(TableName=name, WaiterConfig={"Delay": 1, "MaxAttempts": 30})


# ======================================================================================================================================
# Moving the simulated world into DynamoDB, and resuming it after a restart
# ======================================================================================================================================
def _public_rows(path):
    with closing(sqlite3.connect(path)) as db:
        return [(key, json.loads(body)) for key, body in db.execute("SELECT key, body FROM public_feed").fetchall()]


def _lineage(stores):
    """Identifies the simulated world the local demo/ folder was built as. A different value means demo/ was rebuilt since the table was seeded."""
    info = stores.demand.meta_get("demo_info") or {}
    return f"{info.get('built', '')}|{info.get('seed', '')}"


def attach(stores, env, reseed=False, log=print):
    """Make the DynamoDB board the demonstration's board. Returns the store (also set as `stores.store`; the SQLite board stays as `stores.local_store`).

    * First run, or demo/ was rebuilt, or `reseed`: the freshly built simulated board and its public context are written to DynamoDB (one transaction).
    * Otherwise: the board already in DynamoDB is resumed as it was left. That is the persistence across restarts.
    """
    config, table_name = configure(env)
    ddb = AwsBoardStore(open_table(config, table_name), config.region, config.ddb_endpoint)
    stores.local_store = stores.store
    want = _lineage(stores)
    head = ddb.head()
    held = _guarded(lambda s: s.table.get(LINEAGE_PK, LINEAGE_SK), "The seeding record could not be read.")(ddb)
    if head and held and held.get("lineage") == want and not reseed:
        log(f"AWS board: resumed revision {head['ver']} from {ddb.name} (the state left by the previous run).")
    else:
        push(stores, ddb, want, log)
    stores.store = ddb
    return ddb


def push(stores, ddb, lineage, log=print):
    """Write the local simulated board (and public context) over whatever the demonstration table held. One transactional write of the board."""
    doc = stores.local_store.get()
    head = ddb.head()
    expected = head["ver"] if head else 0
    if head and doc["version"] <= expected:
        doc = {**doc, "version": expected + 1}                       # versions only increase: garbage collection and the revision history rely on it
    if not ddb.save(doc, expected):
        raise StorageUnavailable("Another process changed the demonstration board while it was being seeded. Retry.", "aws_conflict")
    for key, item in _public_rows(stores.env.paths["board"]):
        ddb.put_public(key, item)
    _guarded(lambda s: s.table.put({"pk": LINEAGE_PK, "sk": LINEAGE_SK, "lineage": lineage, "seeded": _utc(time.time()), "label": STAMP_LABEL}),
             "The seeding record could not be written.")(ddb)
    log(f"AWS board: wrote the simulated demonstration board (revision {doc['version']}) to {ddb.name}.")


def rebuild(stores, build, log=print):
    """Demo Mode 'reset': rebuild the simulated world locally (fast), then replace the DynamoDB board with it in one write."""
    ddb = stores.store
    stores.store = stores.local_store
    try:
        built = build()
    finally:
        stores.store = ddb
    push(stores, ddb, _lineage(stores), log)
    return built


# ======================================================================================================================================
# The audit Lambda (app/aws/audit_lambda.py), invoked through the AWS SDK
# ======================================================================================================================================
FUNCTION_NAME = re.compile(r"^[A-Za-z0-9\-_]{1,64}$")


def audit_function(env):
    """The Lambda function name from WARMLINK_AUDIT_FUNCTION ('' when not configured). A bare name only: an ARN or anything else is refused."""
    name = (env.get("WARMLINK_AUDIT_FUNCTION") or "").strip()
    if name and not FUNCTION_NAME.match(name):
        raise cfgmod.ConfigError("WARMLINK_AUDIT_FUNCTION must be the bare name of the Lambda function (letters, digits, dash, underscore).")
    return name


def invoke_audit(store, function, client=None):
    """Run the audit in AWS Lambda and return its verdict. A failure is raised as StorageUnavailable, never reported as a pass."""
    if client is None:
        import boto3
        from botocore.config import Config
        options = {"region_name": store.region, "config": Config(retries={"max_attempts": 2, "mode": "standard"}, connect_timeout=5, read_timeout=60)}
        if store.endpoint:
            raise StorageUnavailable("The audit runs in AWS Lambda, which the DynamoDB Local emulator does not provide.", "aws_lambda_unavailable")
        client = boto3.client("lambda", **options)
    try:
        response = client.invoke(FunctionName=function, InvocationType="RequestResponse", Payload=b"{}")
        payload = json.loads(response["Payload"].read() or b"{}")
    except Exception as exc:                                         # noqa: BLE001
        raise _aws_error(exc, "The audit function could not be invoked.") or exc
    if response.get("FunctionError"):
        raise StorageUnavailable(f"The audit function failed inside AWS Lambda ({payload.get('errorType', 'error')}). Details are in its CloudWatch log.", "aws_lambda_error", payload.get("errorType", ""))
    return payload


def recent_audits(store, count=5):
    from aws import audit_lambda
    return _guarded(lambda s: audit_lambda.last(s.table, count), "Recent audits could not be read.")(store)
