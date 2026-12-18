"""Storage, commands and public context.

Two kinds of records live side by side and never mix:
- The operational board: one versioned JSON document holding only
  team-confirmed counts, requests, routes and trips (plan.py).
- Public context: one record per public source and city (feeds.py). These
  records are written by the refresh job only, carry no revision of the board
  and are never read by the stock ledger or the route planner.
"""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from cities import CITIES, DEFAULT_CITY, coverage
from feeds import IST, SOURCES, city_sources, freshness, next_check, refresh
from access import Forbidden, authorise, clean_message, view_for
from invariants import check
from monitoring import analyse
from optimise import analyse as backup_analysis
from operations import derive
from plan import REBASE, Conflict, apply, expiry_report, initial, stamp, upgrade, view

# Idempotency retention. A request ID is recognised while it is among the last
# RECEIPT_LIMIT accepted writes. After that, a replay is still rejected by the
# board or record revision it carries, so it can never apply twice.
RECEIPT_LIMIT = 128
LOG_LIMIT = 150
BOARD_BYTES = 340000  # DynamoDB items are limited to 400 KB
CONFLICT_LIMIT = 500  # rejected-write records kept for the Command Centre
REBASE_ATTEMPTS = 6  # conditional-write retries for record-revision commands

SOURCE_INFO = {
    "shelter": {
        "name": "DUSIB night shelter occupancy",
        "publisher": "Delhi Urban Shelter Improvement Board",
        "url": "https://delhishelterboard.in/occupancy-report/index-dt.php",
        "licence": "Public government report. Used for coordination context; figures may be revised by the publisher.",
        "cadence": "Every 6 hours",
        "retained": "Shelter code, name, type, listed capacity and published night attendance for the latest 14 nights. Day, Average and agency columns are not stored.",
    },
    "weather": {
        "name": "Open-Meteo forecast",
        "publisher": "Open-Meteo.com",
        "url": "https://open-meteo.com/en/docs",
        "licence": "Weather data by Open-Meteo.com, CC BY 4.0",
        "licence_url": "https://creativecommons.org/licenses/by/4.0/",
        "cadence": "Every hour",
        "retained": "Current and hourly air and apparent temperature for 19:00–06:00 IST at one city reference point.",
    },
}


def _public_key(city, key):
    return f"{city}:{key}"


class SQLiteStore:
    name = "Local SQLite"

    def __init__(self, path):
        self.path = path
        with self._db() as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS liveboard(id INTEGER PRIMARY KEY, ver INTEGER, body TEXT)"
            )
            db.execute(
                "INSERT OR IGNORE INTO liveboard VALUES(1,0,?)",
                (json.dumps(initial()),),
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS public_feed(key TEXT PRIMARY KEY, attempt TEXT, body TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS write_conflicts(n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, body TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS import_ledger(n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, body TEXT)")

    def note_conflict(self, entry):
        """Append-only record of rejected writes. Separate from the board, so it
        never changes the board revision."""
        with self._db() as db, db:
            db.execute("INSERT INTO write_conflicts(time, body) VALUES(?,?)", (entry["time"], json.dumps(entry)))
            db.execute("DELETE FROM write_conflicts WHERE n <= (SELECT MAX(n) FROM write_conflicts) - ?",
                       (CONFLICT_LIMIT,))

    def conflicts(self, since):
        with self._db() as db:
            rows = db.execute("SELECT body FROM write_conflicts WHERE time >= ? ORDER BY n DESC LIMIT 100",
                              (since,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def note_import(self, entry):
        """Append-only import ledger (file digests and counts only, no row content)."""
        with self._db() as db, db:
            db.execute("INSERT INTO import_ledger(time, body) VALUES(?,?)", (entry["time"], json.dumps(entry)))

    def imports(self):
        with self._db() as db:
            rows = db.execute("SELECT body FROM import_ledger ORDER BY n DESC LIMIT 200").fetchall()
        return [json.loads(r[0]) for r in rows]

    def _db(self):
        # closing() releases the file handle; a bare sqlite3 context manager only commits.
        return closing(sqlite3.connect(self.path, timeout=10))

    def get(self):
        with self._db() as db:
            return json.loads(
                db.execute("SELECT body FROM liveboard WHERE id=1").fetchone()[0]
            )

    def save(self, doc, expected):
        with self._db() as db, db:
            return (
                db.execute(
                    "UPDATE liveboard SET ver=?, body=? WHERE id=1 AND ver=?",
                    (doc["version"], json.dumps(doc), expected),
                ).rowcount
                == 1
            )

    def get_public(self, key):
        with self._db() as db:
            row = db.execute("SELECT body FROM public_feed WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else {}

    def put_public(self, key, item):
        """Never replace a record with one from an older attempt."""
        with self._db() as db, db:
            db.execute(
                "INSERT INTO public_feed(key, attempt, body) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET attempt=excluded.attempt, body=excluded.body "
                "WHERE excluded.attempt >= public_feed.attempt",
                (key, item.get("attempt", ""), json.dumps(item)),
            )


class DynamoStore:
    def __init__(self, table, endpoint=None):
        import boto3

        options = {}
        if endpoint:
            if not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", endpoint):
                raise ValueError("Local DynamoDB requires http://127.0.0.1:PORT")
            options = dict(
                endpoint_url=endpoint,
                region_name="ap-south-1",
                aws_access_key_id="localonly",
                aws_secret_access_key="localonly",
            )
        self.ddb = boto3.client("dynamodb", **options)
        self.name = "DynamoDB Local" if endpoint else "AWS Lambda + DynamoDB"
        self.table = table
        self.key = {"pk": {"S": "WARM#live-counts-v2"}}
        if endpoint:
            try:
                self.ddb.create_table(
                    TableName=table,
                    KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                    AttributeDefinitions=[
                        {"AttributeName": "pk", "AttributeType": "S"}
                    ],
                    BillingMode="PAY_PER_REQUEST",
                )
            except self.ddb.exceptions.ResourceInUseException:
                pass
            self.ddb.get_waiter("table_exists").wait(
                TableName=table, WaiterConfig={"Delay": 1, "MaxAttempts": 10}
            )

    def get(self):
        doc = self.ddb.get_item(
            TableName=self.table, Key=self.key, ConsistentRead=True
        ).get("Item")
        return json.loads(doc["body"]["S"]) if doc else initial()

    def save(self, doc, expected):
        try:
            self.ddb.put_item(
                TableName=self.table,
                Item={
                    **self.key,
                    "ver": {"N": str(doc["version"])},
                    "body": {"S": json.dumps(doc)},
                },
                ConditionExpression="attribute_not_exists(pk) OR ver = :old"
                if expected == 0
                else "ver = :old",
                ExpressionAttributeValues={":old": {"N": str(expected)}},
            )
            return True
        except self.ddb.exceptions.ConditionalCheckFailedException:
            return False

    def get_public(self, key):
        item = self.ddb.get_item(
            TableName=self.table, Key={"pk": {"S": f"PUBLIC#{key}"}}, ConsistentRead=True
        ).get("Item")
        return json.loads(item["body"]["S"]) if item else {}

    def put_public(self, key, item):
        try:
            self.ddb.put_item(
                TableName=self.table,
                Item={
                    "pk": {"S": f"PUBLIC#{key}"},
                    "attempt": {"S": item.get("attempt", "")},
                    "body": {"S": json.dumps(item)},
                },
                ConditionExpression="attribute_not_exists(pk) OR attempt <= :a",
                ExpressionAttributeValues={":a": {"S": item.get("attempt", "")}},
            )
        except self.ddb.exceptions.ConditionalCheckFailedException:
            pass  # a newer attempt is already stored

    def _conflict_key(self, day):
        return {"pk": {"S": f"CONFLICTS#{day}"}}

    def note_conflict(self, entry):
        """One item per IST day, appended with UpdateItem; bounded by a size condition."""
        try:
            self.ddb.update_item(
                TableName=self.table,
                Key=self._conflict_key(entry["time"][:10]),
                UpdateExpression="SET entries = list_append(if_not_exists(entries, :empty), :new)",
                ConditionExpression="attribute_not_exists(entries) OR size(entries) < :cap",
                ExpressionAttributeValues={
                    ":empty": {"L": []},
                    ":new": {"L": [{"S": json.dumps(entry)}]},
                    ":cap": {"N": str(CONFLICT_LIMIT)},
                },
            )
        except self.ddb.exceptions.ConditionalCheckFailedException:
            pass  # daily cap reached; the 409 itself is still returned

    def note_import(self, entry):
        self.ddb.update_item(
            TableName=self.table, Key={"pk": {"S": "IMPORTS#ledger"}},
            UpdateExpression="SET entries = list_append(if_not_exists(entries, :empty), :new)",
            ConditionExpression="attribute_not_exists(entries) OR size(entries) < :cap",
            ExpressionAttributeValues={":empty": {"L": []}, ":new": {"L": [{"S": json.dumps(entry)}]},
                                       ":cap": {"N": "500"}})

    def imports(self):
        item = self.ddb.get_item(TableName=self.table, Key={"pk": {"S": "IMPORTS#ledger"}}, ConsistentRead=True).get("Item")
        return [json.loads(x["S"]) for x in (item or {}).get("entries", {}).get("L", [])][::-1]

    def conflicts(self, since):
        out = []
        days = sorted({since[:10], datetime.now(IST).isoformat()[:10]})
        for day in days:
            item = self.ddb.get_item(TableName=self.table, Key=self._conflict_key(day), ConsistentRead=True).get("Item")
            out += [json.loads(x["S"]) for x in (item or {}).get("entries", {}).get("L", [])]
        return sorted((e for e in out if e["time"] >= since), key=lambda e: e["time"], reverse=True)[:100]


# ------------------------------------------------------------- public context
def sync(store, getter=None, now=None, city=DEFAULT_CITY):
    """Refresh due public sources. Writes public records only; the board is untouched."""
    keys = city_sources(city)
    old = {k: store.get_public(_public_key(city, k)) for k in keys}
    kwargs = {"now": now, "city": city}
    if getter:
        kwargs["getter"] = getter
    new = refresh(old, **kwargs)
    changed = [k for k in keys if new[k] != old[k]]
    for k in changed:
        store.put_public(_public_key(city, k), new[k])
    if not changed:
        return "Public sources already up to date"
    failed = [k for k in changed if new[k].get("error")]
    return "Refreshed " + ", ".join(changed) + (f" (failed: {', '.join(failed)})" if failed else "")


_analysis_cache = {}


def _analysis(city, item):
    stamp_ = item.get("fetched")
    hit = _analysis_cache.get(city)
    if hit and hit[0] == stamp_:
        return hit[1]
    result = analyse(item["value"])
    _analysis_cache[city] = (stamp_, result)
    return result


def public_view(store, now=None, city=DEFAULT_CITY):
    """Read-only monitoring payload for the dashboard. Never reads or writes the board."""
    now = now or datetime.now(IST)
    sources = {}
    for k in city_sources(city):
        item = store.get_public(_public_key(city, k))
        sources[k] = {
            **SOURCE_INFO[k],
            "refresh_every_h": SOURCES[k]["ttl"].total_seconds() / 3600,
            "attempt": item.get("attempt"),
            "fetched": item.get("fetched"),
            "error": item.get("error"),
            "detail": item.get("detail"),
            "next_check": next_check(k, item),
            "freshness": freshness(k, item, now),
            "_item": item,
        }
    shelter = sources.get("shelter", {}).pop("_item", {})
    weather = sources["weather"].pop("_item")
    if shelter.get("value"):
        v = shelter["value"]
        sources["shelter"].update(
            latest_night=v["latest_night"],
            window=[v["nights"][0], v["nights"][-1]],
            page_generated=v["page_generated"],
            checks=v["checks"],
            records=len(v["shelters"]),
        )
    if weather.get("value"):
        v = weather["value"]
        sources["weather"].update(point=v["point"], grid=v["grid"], night=[v["night"]["start"], v["night"]["end"]])
    usable_weather = weather.get("value") and sources["weather"]["freshness"]["level"] != "unavailable"
    return {
        "now": now.isoformat(timespec="seconds"),
        "city": {"id": city, **{k: CITIES[city][k] for k in ("name", "region")}},
        "coverage": coverage(),
        "sources": sources,
        "shelters": _analysis(city, shelter) if shelter.get("value") else None,
        "per_night": shelter["value"]["per_night"] if shelter.get("value") else None,
        "weather": weather["value"] if usable_weather else None,
    }


# --------------------------------------------------------- operational board
def board_state(doc):
    state = view(doc)
    state["ops"] = derive(state)
    return state


def analysis_view(store):
    """Phase 4 derived analysis. Strictly read-only: one store.get(), no save,
    no conflict-log write, no board revision change."""
    doc = store.get()
    out = backup_analysis(doc)
    return {"code": 200, "backend": store.name, "analysis": out}


def _official_codes(store):
    """Official DUSIB shelter codes from the stored public report; empty if unavailable."""
    try:
        sh = public_view(store).get("shelters")
    except Exception:
        return set()
    return {str(r["code"]) for r in (sh or {}).get("rows", [])}


def _import_args(store, body):
    import importer
    require_dict = isinstance(body, dict)
    kind, fmt, text, by = (body.get(k) if require_dict else None for k in ("kind", "format", "text", "by"))
    if not (isinstance(text, str) and isinstance(by, str)):
        return None
    return importer, kind, fmt, text, by


def import_preview(store, body):
    """Validate and simulate an import on a copy of the board. Never writes."""
    a = _import_args(store, body)
    if not a:
        return {"code": 400, "error": "Send kind, format, text and by."}
    importer, kind, fmt, text, by = a
    out = importer.preview(store.get(), kind, text, fmt, by, _official_codes(store) if kind == "requests" else set(),
                           store.imports() if hasattr(store, "imports") else [])
    return {"code": 200, "backend": store.name, "preview": out}


def import_commit(store, body):
    a = _import_args(store, body)
    if not a:
        return {"code": 400, "error": "Send kind, format, text and by."}
    importer, kind, fmt, text, by = a
    out = importer.commit(execute, store, store.get(), kind, text, fmt, by,
                          _official_codes(store) if kind == "requests" else set())
    return {"code": 200 if out.get("committed") or not out.get("can_commit") else 409, "backend": store.name, "result": out}


def _recent_conflicts(store):
    reader = getattr(store, "conflicts", None)
    if not reader:
        return []
    since = (datetime.now(IST) - timedelta(hours=24)).isoformat(timespec="seconds")
    try:
        return reader(since)
    except Exception as exc:  # the board must stay readable if this log is not
        print("Conflict log unavailable", type(exc).__name__, flush=True)
        return []


def _note_conflict(store, req, exc, revision):
    writer = getattr(store, "note_conflict", None)
    if not writer or not isinstance(req, dict):
        return
    entry = {"time": stamp(), "action": str(req.get("action"))[:20], "reason": getattr(exc, "reason", "rejected"),
             "revision": revision}
    for k in ("pickup", "delivery"):
        if isinstance(req.get(k), str) and re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,64}", req[k]):
            entry[k] = req[k]
    try:
        writer(entry)
    except Exception as e:
        print("Conflict log write failed", type(e).__name__, flush=True)


def find_request(doc, token):
    """Whether a request ID was committed: used by a browser that lost the
    response or was refreshed. Returns the stored note, or None."""
    for r in doc.get("receipts", []):
        if r[0] == token:
            return r[2]
    return None


SERVER_ATTACHED = ("gate_stamp", "gate_stamps")  # added by secure_execute from the board as it was a moment ago; never part of what the client asked for


def request_digest(req):
    """Fingerprint of what the CLIENT asked for. The server's own attachments (the revision stamps of the journey check and the
    derived list of unverified items) change when the board does, so they must not make a retried request look like a different one."""
    body = {k: v for k, v in req.items() if k not in SERVER_ATTACHED}
    mv = body.get("manual_verification")
    if isinstance(mv, dict) and "unverified" in mv:
        body["manual_verification"] = {k: v for k, v in mv.items() if k != "unverified"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def already_processed(doc, req):
    """True when this request id was committed before with this very request: a retry, which is answered from the receipt and needs no new check."""
    token = req.get("id")
    return any(r[0] == token and r[1] == request_digest(req) for r in doc.get("receipts", []))


def execute(store, req):
    def result(doc, note="", status=200, reason="ok"):
        state = board_state(doc)
        state["conflicts"] = _recent_conflicts(store)
        state["limits"] = {"receipts": RECEIPT_LIMIT, "log": LOG_LIMIT}
        return {
            "code": status,
            "state": state,
            "backend": store.name,
            "message": note,
            "reason": reason,
        }

    doc = store.get()
    if not req:
        return result(doc)
    try:
        token = req.get("id")
        if not isinstance(token, str) or not re.fullmatch("[a-zA-Z0-9_-]{8,64}", token):
            raise ValueError("Invalid request ID")
        digest = request_digest(req)
        if req.get("action") == "status":
            # Read-only: did an earlier write with this ID commit? Never applies anything.
            found = find_request(doc, req.get("request"))
            return result(doc, found or "", 200, "committed" if found is not None else "not_found")
        attempts = REBASE_ATTEMPTS if REBASE.get(req.get("action")) and type(req.get(REBASE[req["action"]])) is int else 2
        for _ in range(attempts):
            for r in doc["receipts"]:
                if r[0] == token:
                    if r[1] != digest:
                        raise Conflict("Request ID already used for a different operation.", "request_id_reused")
                    return result(doc, "Already processed. " + r[2], 200, "duplicate")
            note = apply(doc, req)
            event = doc.pop("_event", {})
            # Boards written before public context moved out may still carry it.
            doc.pop("feeds", None)
            problems = check(doc)
            if problems:
                raise Conflict("Rejected: this change would break an inventory rule (" + "; ".join(problems[:3]) + ").",
                               "invariant")
            doc["version"] += 1
            doc["receipts"] = (doc["receipts"] + [[token, digest, note, stamp()]])[-RECEIPT_LIMIT:]
            doc["log"] = [
                {
                    "time": stamp(),
                    "by": req["by"].strip(),
                    "note": note,
                    "revision": doc["version"],
                    "request": token,
                    **event,
                }
            ] + doc["log"][: LOG_LIMIT - 1]
            if len(json.dumps(doc).encode()) > BOARD_BYTES:
                raise Conflict("Board storage near limit. Archive this shift before adding records.", "storage_limit")
            if store.save(doc, doc["version"] - 1):
                return result(doc, note)
            doc = store.get()
        raise Conflict("Another update won. Check the new plan.", "contention")
    except Conflict as exc:
        latest = store.get()
        _note_conflict(store, req, exc, latest["version"])
        return result(latest, str(exc), 409, exc.reason)
    except (KeyError, ValueError, TypeError, AttributeError):
        return result(store.get(), "Invalid command", 400, "invalid")


GATED = ("claim", "assign", "journey_claim", "journey_assign", "reallocate")  # commands that reserve a pickup for a volunteer: every one passes the journey check first


def _verdict(gate, cmd, identity):
    """A gate may return the legacy refusal text (or None), or a verdict dict. Normalised to the dict."""
    try:
        import inspect
        takes_identity = "identity" in inspect.signature(gate).parameters
    except (TypeError, ValueError):
        takes_identity = False
    out = gate(cmd, identity=identity) if takes_identity else gate(cmd)
    if isinstance(out, dict):
        return out
    return {"ok": not out, "refusal": out or None, "reason": "journey_infeasible" if out else None, "manual": None, "stamp": None}


def secure_execute(store, auth, identity, req, gate=None):
    """Phase 5.5A: every board command from an authenticated account. Authorisation first, then the
    unchanged `execute`. Restricted roles get a role-scoped view and never the officer board.

    `gate` (Phase 5B) re-checks a volunteer's claim for travel distance and deadlines. It runs here, before
    `execute` opens its read-modify-write, so no routing work happens inside the inventory transaction."""
    try:
        cmd, claimed = authorise(identity, req, store.get(), auth)
    except Forbidden as exc:
        auth.audit(identity.id, "command_denied", str((req or {}).get("action"))[:20] if isinstance(req, dict) else "", exc.reason)
        return {"code": 403, "reason": exc.reason, "message": str(exc), "backend": store.name}
    cmd.pop("gate_stamp", None)  # only the server's own check may attach one
    cmd.pop("gate_stamps", None)
    if identity.role != "duty_officer":
        cmd.pop("manual_verification", None)
    checked = gate is not None and cmd["action"] in GATED and not already_processed(store.get(), cmd)
    for attempt in range(2):
        if checked:
            verdict = _verdict(gate, cmd, identity)
            if not verdict["ok"]:
                state = execute(store, {})["state"] if identity.role == "duty_officer" else view_for(identity, store.get(), auth)
                return {"code": 409, "reason": verdict["reason"] or "journey_infeasible", "message": verdict["refusal"], "backend": store.name,
                        "state": state}
            if verdict.get("stamp"):
                cmd["gate_stamp"] = verdict["stamp"]
            if verdict.get("stamps"):
                cmd["gate_stamps"] = verdict["stamps"]
            if verdict.get("manual"):
                cmd["manual_verification"] = verdict["manual"]
                auth.audit(identity.id, "manual_verification", str(cmd.get("pickup") or cmd.get("pickups"))[:40], str(verdict["manual"]["reason"])[:120])
        res = execute(store, cmd)
        if res["reason"] == "gate_stale" and checked and attempt == 0:
            cmd.pop("gate_stamp", None)  # something moved between the check and the write: check again against the new board
            cmd.pop("gate_stamps", None)
            continue
        break
    if claimed and res["code"] != 200 and claimed not in store.get()["hubs"]:
        auth.release("hub", claimed, identity.id)  # the write failed; do not keep a reservation on the name
    if identity.role == "duty_officer":
        return res
    message = clean_message(identity, res["reason"], res["message"])
    if cmd["action"] == "status" or res["reason"] == "duplicate":
        message = "Already processed." if res["reason"] == "duplicate" else ""
    return {"code": res["code"], "reason": res["reason"], "message": message, "backend": store.name,
            "state": view_for(identity, store.get(), auth)}


def secure_board(store, auth, identity):
    """GET /api for an authenticated account, filtered to its role."""
    if identity.role == "duty_officer":
        return execute(store, {})
    return {"code": 200, "reason": "ok", "message": "", "backend": store.name,
            "state": view_for(identity, store.get(), auth)}


_store = None


def handler(event, context):
    global _store
    if _store is None:
        _store = DynamoStore(os.environ["TABLE_NAME"])
    if event.get("scheduled") is True:
        # The one EventBridge schedule: refresh public data, then report (never
        # release) reservations whose pickup deadline passed.
        message = sync(_store)
        status = {k: v["freshness"]["level"] for k, v in public_view(_store)["sources"].items()}
        expired = expiry_report(_store.get())
        print(json.dumps({"sync": message, "status": status, "expiry_review": expired}))
        return {"status": message, "expiry_review": expired}
    if event.get("public") is True:
        city = event.get("city", DEFAULT_CITY)
        if city not in CITIES:
            return {"error": "Unsupported city"}
        return public_view(_store, city=city)
    if event.get("analysis") is True:
        return analysis_view(_store)
    reply = execute(_store, event.get("command", {}))
    print(
        json.dumps(
            {
                "action": event.get("command", {}).get("action", "read"),
                "status": reply["code"],
                "revision": reply["state"]["version"],
            }
        )
    )
    return reply
