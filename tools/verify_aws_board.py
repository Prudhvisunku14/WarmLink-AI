"""End-to-end check of the AWS-persisted demonstration board, through the real web API and an INDEPENDENT read of DynamoDB.

    py -3.12 tools/verify_aws_board.py --base http://127.0.0.1:8080 [--credentials demo/credentials.txt] [--no-write]

What it does (simulated demonstration data only):
  1. Signs in as the demonstration Duty Officer and reads GET /api/aws/board (the application's own read-back of the stored board).
  2. Signs in as a demonstration Supplier and submits a real blanket recount through POST /api (the same command the Supplier form sends).
  3. Reads DynamoDB DIRECTLY with boto3 (not through the application): the HEAD record, the chunks, their SHA-256, the decompressed board.
     It checks that the new count and the new revision are really stored, and that the Duty Officer's view shows the same revision.
  4. With --no-write it only checks that the stored board is intact and equals what the application serves (use it after a restart).

Passwords are read from the demonstration credentials file and are never printed. Exit status 0 only when every check passed.
Configuration is the application's own: WARMLINK_AWS_REGION, WARMLINK_TABLE_PREFIX (default warmlink-demo), WARMLINK_DDB_ENDPOINT (DynamoDB Local).
"""

import argparse
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
LOCAL_CREDENTIALS = {"aws_access_key_id": "local", "aws_secret_access_key": "local"}      # DynamoDB Local ignores them; never used for AWS cloud
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
    return ok


class Client:
    def __init__(self, base):
        self.base, self.csrf = base.rstrip("/"), ""
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Origin": self.base, "Content-Type": "application/json", "X-CSRF-Token": self.csrf}
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=60) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"raw": raw[:200].decode("utf-8", "replace")}

    def login(self, email, password):
        status, out = self.call("POST", "/api/auth/login", {"email": email, "password": password})
        if status != 200:
            raise SystemExit(f"Sign-in failed ({status}).")
        self.csrf = out["csrf"]
        return out["account"]


def credentials(path, role):
    """The first ACTIVE demonstration account of a role: (email, password, code). The password is never printed."""
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(1) == role and m.group(2) == "active":
            return m.group(3), m.group(4), m.group(5)
    raise SystemExit(f"No active {role} in {path}.")


def read_dynamodb_directly(table, region, endpoint, board="demo"):
    """The stored board, read with the AWS SDK and nothing from this repository: HEAD -> chunks -> SHA-256 -> decompress."""
    import boto3
    options = {"region_name": region}
    if endpoint:
        options.update(endpoint_url=endpoint, **LOCAL_CREDENTIALS)
    client = boto3.client("dynamodb", **options)
    status = client.describe_table(TableName=table)["Table"]["TableStatus"]
    head = client.get_item(TableName=table, Key={"pk": {"S": f"BOARD#{board}"}, "sk": {"S": "HEAD"}}, ConsistentRead=True).get("Item")
    if not head:
        return status, None, None
    gen = head["gen"]["S"]
    rows = client.query(TableName=table, ConsistentRead=True, KeyConditionExpression="pk = :p AND begins_with(sk, :s)",
                        ExpressionAttributeValues={":p": {"S": f"BOARD#{board}"}, ":s": {"S": f"CHUNK#{gen}#"}})["Items"]
    blob = b"".join(r["data"]["B"] for r in rows)
    meta = {"ver": int(head["ver"]["N"]), "chunks": len(rows), "expected_chunks": int(head["n"]["N"]),
            "sha_ok": hashlib.sha256(blob.hex().encode()).hexdigest() == head["sha"]["S"]}
    return status, meta, json.loads(zlib.decompress(blob))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--credentials", default=str(Path(__file__).resolve().parents[1] / "demo" / "credentials.txt"))
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()
    region = os.environ.get("WARMLINK_AWS_REGION", "ap-south-1")
    endpoint = os.environ.get("WARMLINK_DDB_ENDPOINT", "")
    table = f"{os.environ.get('WARMLINK_TABLE_PREFIX', 'warmlink-demo')}-data"
    print(f"Target: {args.base}   DynamoDB table {table} in {region}" + ("  [DynamoDB Local emulator]" if endpoint else "  [AWS cloud]"))

    officer = Client(args.base)
    email, password, _ = credentials(args.credentials, "duty_officer")
    officer.login(email, password)
    status, before = officer.call("GET", "/api/aws/board")
    check("Application reports the board is persisted in DynamoDB", status == 200 and before.get("service") == "Amazon DynamoDB" and before.get("persisted"), f"revision {before.get('revision')}")
    check("Application's read-back verified the stored hash", before.get("verified") is True)
    check("Records are labelled simulated", before.get("data") == "SIMULATED relief data")

    ddb_status, meta, stored = read_dynamodb_directly(table, region, endpoint)
    check("DynamoDB table is ACTIVE", ddb_status == "ACTIVE", ddb_status)
    check("Independent read: HEAD, chunks and SHA-256 are consistent", bool(meta) and meta["sha_ok"] and meta["chunks"] == meta["expected_chunks"])
    check("Independent read: stored revision equals the application's", bool(meta) and meta["ver"] == before.get("revision"), f"{meta and meta['ver']}")

    if not args.no_write:
        supplier = Client(args.base)
        email, password, code = credentials(args.credentials, "supplier")
        supplier.login(email, password)
        status, board = supplier.call("GET", "/api")
        hubs = (board.get("state") or {}).get("hubs") or {}
        if not hubs:
            raise SystemExit("This supplier owns no collection point in the demonstration world.")
        hub = next(iter(hubs.values()))
        quantity = int(hub["quantity"]) + 7
        until = (datetime.now(IST) + timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M")
        command = {"action": "count", "version": board["state"]["version"], "id": "verify-" + str(int(time.time() * 1000)), "by": code, "confirmed": True,
                   "item": "blankets", "city": hub.get("city", "delhi"), "name": hub["name"], "organisation": hub.get("organisation", ""), "area": hub.get("area", ""),
                   "quantity": quantity, "until": until, "reason": "AWS persistence verification (simulated data)"}
        status, out = supplier.call("POST", "/api", command)
        check("Supplier recount accepted by the business rules", status == 200 and out.get("reason") == "ok", f"HTTP {status} {out.get('reason')} {out.get('message', '')[:60]}")
        new_revision = (out.get("state") or {}).get("version")
        check("Response names the AWS store as the backend", "DynamoDB" in str(out.get("backend")), str(out.get("backend")))
        ddb_status, meta, stored = read_dynamodb_directly(table, region, endpoint)
        check("Independent read: new revision is stored in DynamoDB", bool(meta) and meta["ver"] == new_revision == before["revision"] + 1, f"{meta and meta['ver']}")
        key = hub["name"].casefold()
        held = ((stored or {}).get("hubs") or {}).get(key) or next((h for h in ((stored or {}).get("hubs") or {}).values() if h.get("name") == hub["name"]), {})
        check("Independent read: the new blanket count is in the stored record", held.get("quantity") == quantity, f"{hub['name']}: {hub['quantity']} -> {held.get('quantity')}")
        check("Independent read: the stored record's SHA-256 matches", bool(meta) and meta["sha_ok"])
        status, after = officer.call("GET", "/api/aws/board")
        check("Duty Officer's persistence panel shows the new revision and history", after.get("revision") == new_revision and after["history"][0]["revision"] == new_revision)
        status, state = officer.call("GET", "/api")
        seen = ((state.get("state") or {}).get("hubs") or {}).get(key) or {}
        check("Duty Officer's dashboard shows the stored count", status == 200 and seen.get("quantity") == quantity, f"{seen.get('quantity')}")
        status, stale = supplier.call("POST", "/api", {**command, "id": "verify-stale-" + str(int(time.time() * 1000)), "quantity": quantity + 1})
        check("A stale revision is refused by the conditional write (409) and nothing changes", status == 409, f"HTTP {status}")
        _, meta2, _ = read_dynamodb_directly(table, region, endpoint)
        check("Refused write did not move the stored revision", bool(meta2) and meta2["ver"] == new_revision)
    else:
        status, state = officer.call("GET", "/api")
        check("Application serves the board that DynamoDB holds", status == 200 and (state.get("state") or {}).get("version") == (meta or {}).get("ver"))

    failed = RESULTS.count(False)
    print(f"\n{len(RESULTS) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
