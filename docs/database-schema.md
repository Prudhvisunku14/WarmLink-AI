# Database schema

Phase 3 · 17 December 2026. WarmLink stores three kinds of records side by side: one versioned **operational board** document, one **public record** per city and source, and (since Phase 3) a **rejected-write log** that sits outside the board. They never mix.

## Physical storage

| Record | SQLite | DynamoDB (single table, key `pk`) | Versioning |
|---|---|---|---|
| Operational board | table `liveboard`, row `id = 1`, columns `ver INTEGER`, `body TEXT` (JSON) | item `pk = "WARM#live-counts-v2"`, attributes `ver (N)`, `body (S)` | Compare-and-swap: `UPDATE … WHERE ver = ?` / `ConditionExpression: ver = :old` |
| Public record | table `public_feed`, columns `key TEXT PRIMARY KEY` (`city:source`), `attempt TEXT`, `body TEXT` | item `pk = "PUBLIC#city:source"`, `attempt (S)`, `body (S)` | A write is ignored if its `attempt` is older than the stored one |
| Rejected writes (Phase 3) | table `write_conflicts`, columns `n INTEGER PRIMARY KEY AUTOINCREMENT`, `time TEXT`, `body TEXT` (JSON), newest 500 kept | item `pk = "CONFLICTS#YYYY-MM-DD"` (IST day), attribute `entries (L)`, at most 500 per day | Not versioned. `UpdateItem … list_append` with `size(entries) < :cap`. Never touches the board revision |

```sql
CREATE TABLE IF NOT EXISTS liveboard(id INTEGER PRIMARY KEY, ver INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS public_feed(key TEXT PRIMARY KEY, attempt TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS write_conflicts(n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, body TEXT);  -- Phase 3
```

A rejected-write entry is `{time, action, reason, revision, pickup?, delivery?}`. It has no team code, no free text and no request body. The `write_conflicts` table is created on start-up with `IF NOT EXISTS`, so an existing database file gains it without a migration step. The IAM policy in `template.yaml` adds `dynamodb:UpdateItem` for the DynamoDB form.

Every other Phase 3 field lives inside the board JSON and is optional for older documents (see *Migration*).

```mermaid
erDiagram
    BOARD ||--o{ HUB : "hubs{key}"
    BOARD ||--o{ SITE : "sites{key}"
    BOARD ||--o{ VOLUNTEER : "volunteers{code} (Phase 3)"
    BOARD ||--o{ PICKUP : "pickups{PK-id} (Phase 3)"
    BOARD ||--o{ RIDE : "rides{volunteer}"
    BOARD ||--o{ TRIP : "trips{volunteer}"
    BOARD ||--o{ HISTORY : "history[]"
    BOARD ||--o{ LOG : "log[]"
    BOARD ||--o{ RECEIPT : "receipts[]"
    HUB ||--o{ PICKUP : "hub"
    SITE ||--o{ PICKUP : "site"
    PICKUP |o--o| TRIP : "delivery / pickup (one claim)"
    VOLUNTEER ||--o| TRIP : "at most one active"
    HUB ||--o{ RIDE : "pickup"
    SITE ||--o{ RIDE : "destination"
    HUB ||--o{ TRIP : "pickup"
    SITE ||--o{ TRIP : "destination"
    SITE }o--o| DUSIB_SHELTER : "ref.code (display only)"
    PUBLIC_RECORD ||--|| DUSIB_SHELTER : "value.shelters[]"
    CONFLICT_LOG }o..o| PICKUP : "pickup id (no FK)"
```

The `SITE → DUSIB_SHELTER` link is a reference for display and search only. Public attendance never flows into a site's quantity.

## Board document

```jsonc
{
  "version": 0,            // increments on every confirmed command
  "hubs": {},              // collection centres, keyed by casefolded name
  "sites": {},             // shelter requests, keyed "ns-<code>" or casefolded name
  "rides": {},             // open volunteer route offers, keyed by casefolded volunteer code
  "trips": {},             // active deliveries (reserved, moving, returning), keyed by volunteer code
  "pickups": {},           // shared pickups, keyed "PK-…" (Phase 3)
  "volunteers": {},        // registered availability, keyed by casefolded volunteer code (Phase 3)
  "history": [],           // closed deliveries and withdrawn routes, newest first, max 200 (Phase 2)
  "receipts": [],          // [request id, sha256 of command, note, time], last 128 (Phase 3; was 64)
  "log": []                // audit entries, newest first, max 150
}
```

### hubs[key]: collection centre

| Field | Type | Since | Notes |
|---|---|---|---|
| `name` | string ≤ 120 | Phase 1 | Place characters only, no contact details |
| `quantity` | int ≥ 0 | Phase 1 | Physically on hand at the last count. Replaced by a recount, reduced by a pickup |
| `reported` | ISO time IST | Phase 1 | Last physical verification |
| `until` | ISO time IST | Phase 1 | Validity deadline; after it the centre is excluded |
| `by` | code ≤ 50 | Phase 1 | Team member code |
| `recount` | bool | Phase 1 | Set after a return; cleared by the next count |
| `returned_pending` | int ≥ 0 | Phase 3 | Blankets confirmed back since the last count. Display only, never added to `quantity`; cleared by the next count |
| `reason` | string ≤ 160 | Phase 3 | Optional reason for the latest count change |
| `item` | `"blankets"` | Phase 2 | One item per record; quantities of different items are never added |
| `city` | city id | Phase 2 | Must be in `CITIES` |
| `registered` | ISO time | Phase 2 | First count, preserved across recounts |
| `organisation` | string ≤ 80 | Phase 2 | Optional; only if authorised to name it |
| `area` | string ≤ 80 | Phase 2 | Optional collection area |

Derived on read (not stored): `committed` (reserved, not collected), `free = quantity − committed`, `posted` (open shared pickups not yet claimed, Phase 3) and `issue` (*Recount after return*, *Reported below commitments*, *Confirmation expired*). When there is an issue, `free` is `null`.

### sites[key]: shelter request

The fields match `hubs`, minus `organisation`, `area` and `recount`, plus:

| Field | Type | Since | Notes |
|---|---|---|---|
| `ref` | `{city, source: "dusib", code}` | Phase 2 | Present when picked from the DUSIB list; key becomes `ns-<code>` |

`quantity` is the confirmed outstanding need, and a receipt reduces it. Derived: `committed` (the remaining quantity of reserved and moving deliveries to this site; returning loads are excluded), `posted`, `free` (remaining unassigned) and `issue`. Phase 3 adds an optional `reason`.

### volunteers[code]: registered availability (Phase 3)

| Field | Type | Notes |
|---|---|---|
| `capacity` | int 1–100 000 | Carrying capacity in blankets |
| `from`, `until` | ISO time IST | Availability window; `until` must be in the future |
| `city`, `item` | ids | As elsewhere |
| `by`, `reported` | code, time | Who registered it and when |

Volunteers are identified by code only. No name, phone or address is stored. `unavailable` deletes the record. An active delivery is left unchanged.

### pickups[PK-id]: shared pickup (Phase 3)

| Field | Type | Notes |
|---|---|---|
| `id` | `PK-XXXXXXXX` | From the posting command's request ID |
| `hub`, `site` | keys | Collection centre (source) and shelter request (destination) |
| `item`, `city` | ids | |
| `quantity` | int ≥ 1 | Blankets in this pickup. Lowered by `adjust` on its delivery |
| `created`, `created_by` | time, code | |
| `pickup_by`, `deliver_by` | ISO time IST | Pickup deadline and delivery deadline. `pickup_by < deliver_by`, both within the count and request windows |
| `status` | `open` \| `reserved` \| `collected` \| `closed` \| `cancelled` \| `expired` | Pickup status, separate from the delivery's lifecycle status |
| `rev` | int | Record revision (`pickup_rev`), bumped on every change |
| `assigned` | volunteer code \| null | The single volunteer holding it |
| `reserved_at`, `expires` | time \| null | Claim time and reservation expiry (= `pickup_by`) |
| `delivery` | `DL-…` \| null | The delivery created by the claim |
| `updated`, `updated_by` | time, code | |
| `changes[]` | `{time, by, change, status, reason?}` | Last 30 changes with reasons |

Derived on read: `lapsed` (open but past `pickup_by`). Finished pickups (closed, cancelled, expired) beyond the newest 200 are pruned. The delivery keeps its own copy in history.

### rides[volunteer]: route offer

`id` (`RT-XXXXXXXX`, stable across edits), `hub`, `site`, `depart`, `arrival`, `quantity` (carrying capacity), `item`, `city`, `by`, `reported`. Derived: `issue`, plus `load` (the max-flow suggested load).

### trips[volunteer]: active delivery

| Field | Since | Notes |
|---|---|---|
| `id` | Phase 2 | `DL-XXXXXXXX`, unique across active and closed deliveries |
| `route` | Phase 2 | Ride ID for route-offer deliveries |
| `pickup` | Phase 3 | `PK-…` for a claimed shared pickup |
| `hub`, `site`, `item`, `city`, `depart`, `arrival`, `quantity` (capacity) | Phase 2 | `site` and `arrival` change on an approved redirect |
| `qty` | Phase 2 | Reserved load; after pickup, **the quantity actually collected** |
| `reserved_qty` | Phase 3 | The quantity originally reserved |
| `delivered`, `returned` | Phase 3 | Sums of confirmed receipts and returns. `qty = delivered + remaining + returned` |
| `state` | Phase 2 | Custody: `reserved` \| `moving` \| `returning` (Phase 3 adds `returning`) |
| `status` | Phase 3 | Lifecycle status, see [delivery-state-machine.md](delivery-state-machine.md) |
| `rev` | Phase 3 | Record revision (`delivery_rev`), bumped on every transition |
| `expires` | Phase 3 | Reservation expiry: the pickup deadline, or the arrival for route deliveries |
| `exception` | Phase 3 | `{kind: stock_below \| demand_reduced, table, key, raised, by, cause}` while reconciliation is required |
| `events[]` | Phase 3 | `{time, by, from, to, note, qty?, reason?}`, last 30 |
| `receipts[]` | Phase 3 | `{time, by, site, qty}` per confirmed (partial) receipt, last 30 |
| `redirects[]` | Phase 3 | `{time, by, from, to, qty, reason}` |
| `claimed`, `operator`, `picked`, `picked_by` | Phase 2 | `picked_late: true` when recorded through an expiry review |

### history[]: closed items

`{id, route, pickup, driver, hub, site, hub_name, site_name, item, qty, reserved_qty, delivered, returned, receipts, events, redirects, capacity, depart, arrival, claimed, picked, closed, closed_by, state, status}`. `state` is one of `delivered`, `cancelled`, `withdrawn` or `returned`, and `status` is the final lifecycle status. Names are copied at closing so the entry stays readable after the centre or request changes. Phase 2 entries without `delivered` or `status` are read as before: a `delivered` entry counts its `qty` as delivered.

### receipts[]: idempotency records

`[request id, sha256 of the canonical command JSON, note, time]` for the last **128** accepted writes. Phase 2 entries have three elements and are still matched. See [concurrency-control.md](concurrency-control.md#idempotency).

### log[]: audit entry

`{time, by, note, revision}`. Since Phase 2 an entry also carries the structured event `kind` (the action) and `key`, plus, where relevant, `id`, `item`, `qty`, `prev` (the previous quantity for counts and requests), `hub` and `site`. Phase 3 adds:

- `request`: the request ID
- `pickup`
- `from_state` and `to_state`
- `reason`
- `affected`: deliveries flagged by a count or request
- `cleared`: exceptions reconciled
- `from_site`: on a redirect

Older entries without `kind` are classified from their note text in Activity History.

## Public record body

```jsonc
{
  "attempt": "2026-12-17T14:10:00+05:30",  // last try
  "fetched": "2026-12-17T14:10:00+05:30",  // last success
  "error": null, "detail": null,
  "value": { /* parse_dusib or parse_open_meteo output, see data-pipeline.md */ }
}
```

## Identifiers

| Entity | Identifier | Stability |
|---|---|---|
| Collection centre | casefolded, whitespace-collapsed name | Stable while the name is unchanged; the UI offers *Recount* instead of retyping |
| Shelter request | `ns-<DUSIB code>`, or casefolded name | Code-based keys survive DUSIB name edits |
| Volunteer | casefolded code | Codes only, never names |
| Route | `RT-` + first 8 characters of the command ID | Kept when the route is edited |
| Shared pickup | `PK-` + characters of the posting command ID (lengthened on collision) | Fixed for life |
| Delivery | `DL-` + characters of the claim or reserve command ID (lengthened on collision) | Fixed for life, kept in `history` |
| Public shelter | `(city, "dusib", code)` | As published |

## Migration

Phase 3 needs no migration step either:

- `plan.upgrade(doc)` adds the empty `pickups` and `volunteers` containers when a Phase 2 board is read. It is called by `view()`, `apply()` and `expiry_report()`.
- Existing trips without `status`, `delivered`, `returned` or `rev` are read through `status_of()` (derived from custody) and default to 0. A Phase 2 reserved or moving trip can therefore still be picked up, received, cancelled or returned.
- `operations._closed_qty()` reads Phase 2 history entries that have no `delivered` field.
- A rejected command still never rewrites the stored document. `LegacyAndScheduler` in `tests/test_phase3.py` covers this.

Phase 2 needed no migration step:

- `plan.view()` and `operations.derive()` read `doc.get("history", [])` and default `item` to `"blankets"`.
- `apply()` calls `doc.setdefault("history", [])` before its first write, and `execute()` drops a legacy `feeds` key on that write.
- A rejected command never rewrites the stored document. This is covered by `LegacyBoardAndPersistence` in `tests/test_phase2.py`.

## Limits

| Limit | Value | Enforced in |
|---|---|---|
| Board JSON size | 340 KB | `service.execute` (refuses the write) |
| Public record | 300 KB | `feeds.parse` |
| History | 200 entries | `plan.close` |
| Finished pickups | 200 | `plan.prune_pickups` |
| Events, receipts and changes per delivery or pickup | 30 each | `plan.move`, `_lifecycle`, `_pickup` |
| Log | 150 entries | `service.execute` |
| Receipts (idempotency) | 128 | `service.execute` (`RECEIPT_LIMIT`) |
| Rejected-write log | 500 (SQLite) / 500 per day (DynamoDB) | `SQLiteStore.note_conflict` / `DynamoStore.note_conflict` |
| Quantities | whole numbers, 0 … 2 147 483 647 | `plan.whole`, `MAX_QTY` |
| Reasons | 160 characters, place characters only | `plan.reason_text` |
| POST body | 2 048 bytes | `run.py` |

## Demand storage (Phase 5.5B): `demand.sqlite`

A **separate file** (`--demand-db`, ignored by git through `*.sqlite*`). It is never merged into the board document, so the board stays authoritative and within its size limit. Created with `IF NOT EXISTS` on start-up; no existing file is altered. The class is `DemandStore` in `app/demand.py`; its methods are the storage interface (a DynamoDB implementation would provide the same methods, one table per entity below keyed by `pk`/`sk`; no AWS resource is created in this phase).

| Table | Key | Columns | Notes |
|---|---|---|---|
| `meta` | `key` | `value` | Holds the server secret that derives tracking codes. Never exported |
| `requests` | `id`, unique `ref` (`BR-XXXXXXXX`) | `created, updated, status, source, org_type, name, code, area, urgency, needed_by, requested, people, tok_hash, sub_hash (unique), fp, body (JSON), verification (JSON)` | `status` ∈ pending, under_verification, verified, rejected, duplicate, expired. `tok_hash` = SHA-256 of the tracking code; `sub_hash` makes exact retries idempotent; `fp` finds same-shelter twins. `verification` = method, officer, times, confirmed quantity, validity, adjustment reason, `site_key` (request → requirement link), `baseline_received`, `command` id, `count` |
| `reports` | `id`, unique `ref` (`CR-…`) | `created, updated, status, assistance, area, sub_hash, body (JSON), purged` | Status new, reviewed, follow_up, dismissed. Details removed by retention |
| `contacts` | `subject` (request or report id) | `kind, body (JSON), created, purge_after` | Private contact, separate from the rows above |
| `events` | `n` autoincrement | `subject, time, actor, kind, body (JSON), public` | Append-only verification and review history. `public = 1` rows feed the tracking timeline |
| `invites` | `id`, unique `tok_hash` | `code, created, expires, created_by, status, used_ref, note` | Shelter verification links. Status active, used, revoked. Only the hash of the token is stored |
| `dups` | `(a, b)` | `state, reason, by, time` | Officer decisions: `duplicate` or `separate` |
| `coords` | `key` (`shelter:CODE` or `hub:key`) | `lat, lon, source, note, by, time` | Officer-verified coordinates only |
| `limits` | `n` | `key, time` | Sliding-window rate limit hits (address-keyed, pruned) |

Request → requirement link: `requests.verification.site_key` names the board `sites` entry written by verification; `events` records the board command id (`dv-<ref>-<n>`). The board itself gains **no new field** from this phase.

Backward compatibility: a deployment without `demand.sqlite` simply creates it on first start; an older board file needs no migration. In `--cloud` mode (no local store) demand endpoints return 501 `unsupported`.

## Location storage (Phase 5A)

`demand.sqlite` (and `demo/demand.sqlite`) gain `locations(key PRIMARY KEY, lat, lon, state, source, method, note, by, time, extra)`. Keys: `shelter:<code>`, `hub:<key>`, `volunteer:<code>`. `state` is `candidate`, `approximate`, `simulated`, `reported` (owner-given) or `unavailable`; **verified** positions stay in the Phase 5.5B `coords` table. `extra` is JSON (original and normalised names, provider terms, locality, supplier area and PIN, volunteer `until` and `max_km`). Created automatically; older databases migrate in place. Demo Mode stores `demo_info` metadata (seed, build time, public-data source, last scenario) in the demonstration database only.

## Phase 5B

No new database, table or migration. Routing, matching, criticality, backups and simulations are computed on request from existing records and are not stored.

Additive fields only:

| Where | Field | Meaning |
|---|---|---|
| `trips[code]` | `assigned_by` | Code of the Duty Officer who assigned the delivery. Absent when the volunteer claimed it |
| `log[]` | event kind `assign` | An officer assignment, with `reason` |
| demonstration `demand.sqlite`, `meta` | `demo_showcase` | Which simulated volunteer is in which showcase state |
| demonstration `demand.sqlite`, `meta` | `demo_blocked` | Simulated route closures from scenario M, as `[pickup, leg]`. Never read in Live Mode |

## Phase 5B.1

No new database and no migration. Boards and `demand.sqlite` files from Phase 5B load unchanged; `plan.upgrade()` adds the empty `journeys` container the first time an older board is read. Allocation, criticality, backups, the benchmark, reallocation proposals and the road graph are computed on request and are not stored. The only additions are below.

Board document (`live-counts.sqlite` or the demonstration board), additive:

| Where | Field | Meaning |
|---|---|---|
| `doc["journeys"][id]` | `{id, driver, hub, created, by, load, stops[], reason?, closed?}` | A multi-stop trip. `stops` is the ordered list `{pickup, delivery, site, qty, seq}`. One collection hub, 2 to 4 stops. `reason` is present when an officer assigned it. Closed journeys are pruned beyond a small window |
| `trips[code]` | `journey`, `seq` | The journey a delivery belongs to and its place in the order. Absent on single deliveries |
| `trips[code]` | `manual_verification` | Only on an officer assignment made over a failed or unverifiable eligibility check: `{confirmed: true, reason, by, at, unverified[]}`. The record revisions the server's check rested on (`gate_stamp`) are compared inside the write and are not stored |
| `log[]` | event kinds `journey_claim`, `journey_assign`, `journey_cancel` | One entry per journey command, with the number of stops and the load |

`demand.sqlite` (and `demo/demand.sqlite`), table `meta`, additive keys:

| Key | Mode | Meaning |
|---|---|---|
| `demo_traffic` | Demo only | The simulated traffic scenario in force: `{key, segments}` (`segments` lists closed road segments, empty otherwise). Never read in Live Mode |
| `realloc_reference` | both | The plan summary reallocation proposals are compared against; replaced when an officer approves a proposal. Until the first approval the reference is held in memory only |
| `realloc_decisions` | both | The last decisions: `{time, officer, decision, digest, revision, events, changes, lost, recovered}`. Capped |
| `realloc_dismissed` | both | The identifier of a proposal an officer rejected, so it is not offered again unchanged |
| `loc_rate:<code>` | both | `{start, n}`: how many location updates a volunteer has made this hour. A counter only; no position and no history |

`locations` table: no new columns. A volunteer-reported location (`state = reported`) whose `until` (shift end, in `extra`) has passed is now deleted, on the volunteer's next read and by the purge job, so no past position is kept.

Files outside the databases (not for Git): `data/roads/NewDelhi.osm.pbf` and `data/roads/delhi-roads.graph`, created by `py -3.12 tools\setup_road_network.py`. The application starts and works without them.
