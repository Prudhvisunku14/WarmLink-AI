# Real data import (Phase 4.5)

A private, local, coordinator-only way to load **real, already-verified** records from a CSV or JSON file. It is not a data generator: the templates are headers only, and no example rows or sample files ship with the project.

> Trust model: no authentication exists yet. The import endpoints are served only by the local server on `127.0.0.1`, require a same-origin JSON POST, and are **disabled in `--cloud` mode**. Do not expose the server.

## Templates (headers only)

Download from the Command Centre, or `GET /api/import/template?kind=<kind>`:

| kind | Columns | Required |
|---|---|---|
| `inventory` | name, organisation, area, quantity, valid_until | name, quantity, valid_until |
| `requests` | shelter_code, name, quantity, valid_until | all |
| `volunteers` | volunteer_code, capacity, available_from, available_until | volunteer_code, capacity, available_until (available_from defaults to now) |
| `routes` | volunteer_code, collection_point, shelter, capacity, depart, arrival | all |

Times are ISO 8601 (`2026-12-18T20:00`), interpreted as IST when no zone is given. `shelter` is an official shelter code or the exact name of an existing request. `collection_point` is the name of an existing counted collection point. Import volunteers before their routes, and inventory and requests before routes.

JSON: `{"kind": "...", "rows": [ {column: value} ]}` or a bare list, with exactly the same keys.

## Validation

Header must match exactly (a leading byte-order mark is tolerated). Extra or renamed columns are rejected, so a phone or email column cannot be imported. Then, per row, using the same business rules as the forms:

- required fields present; quantities and capacities positive whole numbers (not 0, not decimals, not negative);
- timestamps parse; expiry or availability end must be in the future; departure before arrival and inside the count and request windows;
- names and codes reject emails and runs of seven or more digits;
- `requests`: `shelter_code` must be in the official DUSIB list from the stored public report. If that report is unavailable nothing is imported;
- duplicates inside a file are rejected;
- existing commitments: a count or request that falls below blankets already reserved is reported as a warning and, on commit, flags linked deliveries for reconciliation exactly as the form does; replacing an existing record is reported with the previous quantity;
- volunteer capacity: a route larger than the volunteer's registered capacity, a route for an unregistered volunteer, or a volunteer with an active delivery is rejected;
- the simulated result must pass the inventory invariants (`invariants.check`).

Limits: 100 rows and 64 KB per file (the board keeps the last 128 request receipts).

## Preview, then commit

`POST /api/import/preview {kind, format, text, by}` validates and simulates every row on a **deep copy** of the board. It never writes (the preview test hashes the SQLite file before and after). The response lists each row as valid or rejected with reasons, notes, a SHA-256 digest of the normalised rows, and whether the file was already imported.

`POST /api/import/commit` repeats the preview, refuses if any row is rejected or the file was already imported, then sends each row through `service.execute` (the same code path as the forms: revision checks, idempotency receipts, invariant check, conflict log). Request IDs are derived from the file digest and row number, so a retry after a partial failure reuses the same IDs and is deduplicated. The commit is not atomic across rows; a partial result is reported with the failing row and recorded in the ledger as `partial`, which does not block a retry.

## Duplicate protection

An import ledger (`import_ledger` table in SQLite, an `IMPORTS#ledger` item in DynamoDB) stores only the time, kind, digest, row counts, team code and status. It holds no row content. A file whose digest is recorded as `complete` is refused. The ledger is outside the board, so it does not change the board revision.

## Privacy

Only template columns are read. No phone numbers or contact details are accepted or stored. Imported text passes the same filters as the forms. The file text is held in browser memory during preview and not persisted by the page.

## Tests

`tests/test_phase45.py` covers header and column rejection, per-row validation, the unknown shelter code, unavailable public list, unregistered volunteers, in-file duplicates, the row limit, BOM, that preview and a rejected commit leave the database file byte-identical, the duplicate ledger, and cloud-mode disabling. Tests that commit real rows (`ImportAuthorised`) are **pending** until `WARMLINK_AUTHORISED_IMPORT_DIR` points to a folder of authorised `inventory.csv`, `requests.csv`, `volunteers.csv`, `routes.csv`.
