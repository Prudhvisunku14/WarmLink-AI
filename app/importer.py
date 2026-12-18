"""Coordinator-only import of REAL, already-verified records (CSV or JSON).

Nothing here invents data. The templates are headers only. A file is validated
row by row, previewed without any write, and committed only through the same
`execute()` path as the forms, so every business rule, inventory invariant and
concurrency check still applies. A file that was already committed is refused.

Personal data: only the template columns are accepted (extra columns are
rejected, so a phone or email column cannot slip in) and every name or code goes
through the same filters as the forms, which reject emails and long digit runs.
"""

import copy
import csv
import hashlib
import io
import json
import re
from datetime import datetime

from invariants import check
from plan import IST, MAX_QTY, Conflict, apply, upgrade

MAX_ROWS = 100  # the board keeps the last 128 request receipts; stay below that
MAX_BYTES = 64 * 1024

TEMPLATES = {
    "inventory": ["name", "organisation", "area", "quantity", "valid_until"],
    "requests": ["shelter_code", "name", "quantity", "valid_until"],
    "volunteers": ["volunteer_code", "capacity", "available_from", "available_until"],
    "routes": ["volunteer_code", "collection_point", "shelter", "capacity", "depart", "arrival"],
}
REQUIRED = {
    "inventory": ["name", "quantity", "valid_until"],  # organisation and area are optional
    "requests": ["shelter_code", "name", "quantity", "valid_until"],
    "volunteers": ["volunteer_code", "capacity", "available_until"],  # available_from defaults to now
    "routes": ["volunteer_code", "collection_point", "shelter", "capacity", "depart", "arrival"],
}
KINDS = tuple(TEMPLATES)


def template_csv(kind):
    """Header row only. No example rows, so nothing can be mistaken for data."""
    return ",".join(TEMPLATES[kind]) + "\r\n"


def _norm(v):
    return " ".join(v.split()) if isinstance(v, str) else v


def parse(kind, text, fmt):
    """Return (rows, errors). Rows are dicts of stripped strings keyed by header."""
    cols = TEMPLATES[kind]
    errors = []
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        return [], [f"File is larger than {MAX_BYTES // 1024} KB."]
    try:
        if fmt == "json":
            data = json.loads(text)
            if isinstance(data, dict):
                if data.get("kind") not in (None, kind):
                    return [], [f"The file says kind '{data.get('kind')}', but '{kind}' was selected."]
                data = data.get("rows")
            if not isinstance(data, list):
                return [], ["JSON must be a list of rows, or an object with a 'rows' list."]
            raw = data
        else:
            reader = csv.reader(io.StringIO(text.lstrip("﻿"), newline=""))
            lines = [r for r in reader if any(c.strip() for c in r)]
            if not lines:
                return [], ["The file is empty."]
            header = [c.strip() for c in lines[0]]
            if header != cols:
                return [], ["The header row must be exactly: " + ",".join(cols)]
            raw = []
            for i, r in enumerate(lines[1:], 2):
                if len(r) != len(cols):
                    errors.append(f"Row {i - 1}: expected {len(cols)} columns, found {len(r)}.")
                    raw.append(None)
                else:
                    raw.append(dict(zip(cols, r)))
    except (ValueError, csv.Error) as exc:
        return [], [f"Could not read the file: {type(exc).__name__}."]
    rows = []
    for i, r in enumerate(raw, 1):
        if r is None:
            rows.append(None)
            continue
        if not isinstance(r, dict):
            errors.append(f"Row {i}: each row must be an object.")
            rows.append(None)
            continue
        extra = sorted(set(r) - set(cols))
        if extra:
            errors.append(f"Row {i}: unexpected column(s) {', '.join(map(str, extra))[:80]}. Only the template columns are accepted.")
            rows.append(None)
            continue
        rows.append({c: (_norm(r[c]) if isinstance(r.get(c), str) else r.get(c)) for c in cols if c in r})
    if not rows:
        errors.append("The file has a header but no rows.")
    if len(rows) > MAX_ROWS:
        errors.append(f"A file may contain at most {MAX_ROWS} rows. Split it.")
    return rows, errors


def _int(v, field):
    if isinstance(v, bool):
        raise Conflict(f"{field} must be a whole number.", "quantity")
    if isinstance(v, int):
        n = v
    elif isinstance(v, str) and re.fullmatch(r"[0-9]{1,7}", v.strip()):
        n = int(v)
    else:
        raise Conflict(f"{field} must be a positive whole number.", "quantity")
    if not 1 <= n <= MAX_QTY:
        raise Conflict(f"{field} must be between 1 and {MAX_QTY}.", "quantity")
    return n


def _time(v, field):
    if not isinstance(v, str) or not v.strip():
        raise Conflict(f"{field} is required (ISO time such as 2026-12-18T20:00, IST).", "window")
    try:
        t = datetime.fromisoformat(v.strip())
    except ValueError:
        raise Conflict(f"{field} is not a valid ISO time.", "window")
    if t.tzinfo is None:
        t = t.replace(tzinfo=IST)
    return t.astimezone(IST).isoformat(timespec="seconds")


def _req(kind, r, by, version, rid, codes):
    """One row -> the same command dict the forms send. Raises Conflict."""
    for f in REQUIRED[kind]:
        if r.get(f) in (None, ""):
            raise Conflict(f"{f} is required.", "invalid")
    base = {"by": by, "version": version, "confirmed": True, "id": rid}
    if kind == "inventory":
        return {**base, "action": "count", "name": r["name"], "organisation": r.get("organisation") or "",
                "area": r.get("area") or "", "quantity": _int(r["quantity"], "quantity"),
                "until": _time(r["valid_until"], "valid_until")}
    if kind == "requests":
        code = str(r["shelter_code"]).strip()
        if not code.isdigit() or code not in codes:
            raise Conflict("shelter_code is not in the official DUSIB shelter list.", "invalid")
        return {**base, "action": "request", "ref": code, "name": r["name"],
                "quantity": _int(r["quantity"], "quantity"), "until": _time(r["valid_until"], "valid_until")}
    if kind == "volunteers":
        out = {**base, "action": "available", "driver": r["volunteer_code"],
               "quantity": _int(r["capacity"], "capacity"), "until": _time(r["available_until"], "available_until")}
        if r.get("available_from"):
            out["from"] = _time(r["available_from"], "available_from")
        return out
    shelter = str(r["shelter"]).strip()
    return {**base, "action": "ride", "driver": r["volunteer_code"], "hub": " ".join(r["collection_point"].split()).casefold(),
            "site": f"ns-{shelter}" if shelter.isdigit() else " ".join(shelter.split()).casefold(),
            "quantity": _int(r["capacity"], "capacity"), "depart": _time(r["depart"], "depart"),
            "arrival": _time(r["arrival"], "arrival")}


def _key(kind, r):
    if kind == "inventory":
        return r.get("name", "").casefold()
    if kind == "requests":
        return str(r.get("shelter_code", ""))
    return r.get("volunteer_code", "").casefold()


def digest_of(kind, rows):
    body = json.dumps([kind, [{k: v for k, v in sorted(r.items())} if r else None for r in rows]], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def preview(doc, kind, text, fmt, by, codes, ledger=()):
    """Validate and simulate every row on a COPY of the board. Never writes."""
    out = {"kind": kind, "format": fmt, "ok": False, "can_commit": False, "file_errors": [], "rows": [],
           "counts": {"rows": 0, "valid": 0, "invalid": 0, "warnings": 0}, "digest": None, "duplicate": None,
           "writes": False}
    if kind not in KINDS:
        out["file_errors"] = ["Choose a record type."]
        return out
    if fmt not in ("csv", "json"):
        out["file_errors"] = ["The file must be CSV or JSON."]
        return out
    rows, errs = parse(kind, text, fmt)
    out["file_errors"] = errs
    out["counts"]["rows"] = len(rows)
    if kind == "requests" and not codes:
        out["file_errors"].append("The official shelter list is unavailable right now, so shelter codes cannot be checked. "
                                  "Nothing can be imported until the public report loads.")
    if not rows or len(rows) > MAX_ROWS or any(e for e in errs if not e.startswith("Row ")) or (
            kind == "requests" and not codes):
        return out
    out["digest"] = digest_of(kind, rows)
    seen = {}
    for e in ledger:
        if e.get("digest") == out["digest"] and e.get("status") == "complete":
            out["duplicate"] = {"time": e.get("time"), "rows": e.get("rows")}
    sim = copy.deepcopy(doc)
    upgrade(sim)
    for i, r in enumerate(rows, 1):
        row = {"n": i, "status": "ok", "errors": [], "warnings": [], "summary": ""}
        out["rows"].append(row)
        if r is None:
            row.update(status="error", errors=[next((e for e in errs if e.startswith(f"Row {i}:")), "Unreadable row.")])
            continue
        key = _key(kind, r)
        if key and key in seen:
            row.update(status="error", errors=[f"Duplicate of row {seen[key]} in this file."])
            continue
        seen[key] = i
        try:
            req = _req(kind, r, by, sim["version"], f"imp-{out['digest'][:16]}-{i:03d}", codes)
            _guard(kind, sim, req, row)
            apply(sim, req)
            ev = sim.pop("_event", {})
            if ev.get("affected"):
                row["warnings"].append("Falls below existing commitments: linked deliveries will need reconciliation.")
            if ev.get("prev") is not None:
                row["warnings"].append(f"Replaces the existing record (previous quantity {ev['prev']}).")
            row["summary"] = f"{kind[:-1] if kind.endswith('s') else kind} · {_key(kind, r)}"
        except Conflict as exc:
            row.update(status="error", errors=[str(exc)], reason=exc.reason)
        except (KeyError, ValueError, TypeError):
            row.update(status="error", errors=["The row could not be processed."], reason="invalid")
    problems = check(sim) if not any(r["status"] == "error" for r in out["rows"]) else []
    if problems:
        out["file_errors"].append("This file would break an inventory rule: " + "; ".join(problems[:3]))
    c = out["counts"]
    c["valid"] = sum(1 for r in out["rows"] if r["status"] == "ok")
    c["invalid"] = c["rows"] - c["valid"]
    c["warnings"] = sum(len(r["warnings"]) for r in out["rows"])
    out["ok"] = not c["invalid"] and not out["file_errors"]
    out["can_commit"] = out["ok"] and not out["duplicate"]
    return out


def _guard(kind, sim, req, row):
    """Checks the forms do not make but an import must: volunteer capacity and busy volunteers."""
    if kind == "routes":
        driver = " ".join(req["driver"].split()).casefold()
        v = sim["volunteers"].get(driver)
        if driver in sim["trips"]:
            raise Conflict("This volunteer already has a committed trip.", "volunteer_busy")
        if v is None:
            raise Conflict("No registered availability for this volunteer. Import volunteer availability first.", "volunteer_unavailable")
        if req["quantity"] > v["capacity"]:
            raise Conflict(f"Route capacity {req['quantity']} exceeds the volunteer's registered capacity {v['capacity']}.", "capacity")
    if kind == "volunteers":
        driver = " ".join(req["driver"].split()).casefold()
        if driver in sim["trips"]:
            row["warnings"].append("This volunteer has an active delivery; it is not changed.")


def commit(execute, store, doc, kind, text, fmt, by, codes):
    """Re-validate, then apply each row through `execute` (the same path as the forms)."""
    ledger = store.imports() if hasattr(store, "imports") else []
    pv = preview(doc, kind, text, fmt, by, codes, ledger)
    if not pv["can_commit"]:
        pv["committed"] = 0
        return pv
    rows, _ = parse(kind, text, fmt)
    done = 0
    failed = None
    for i, r in enumerate(rows, 1):
        for _ in range(3):
            current = store.get()
            req = _req(kind, r, by, current["version"], f"imp-{pv['digest'][:16]}-{i:03d}", codes)
            res = execute(store, req)
            if res["code"] == 200:
                done += 1
                break
            if res["reason"] != "stale_revision":
                failed = {"row": i, "reason": res["reason"], "message": res["message"]}
                break
        else:
            failed = {"row": i, "reason": "stale_revision", "message": "The board kept changing."}
        if failed:
            break
    entry = {"time": datetime.now(IST).isoformat(timespec="seconds"), "kind": kind, "digest": pv["digest"],
             "rows": len(rows), "committed": done, "by": by, "status": "complete" if not failed else "partial"}
    if hasattr(store, "note_import"):
        store.note_import(entry)
    pv.update(committed=done, failed=failed, ledger=entry, can_commit=False)
    return pv
