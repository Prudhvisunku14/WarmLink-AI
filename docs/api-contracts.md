# API contracts

Phase 3 · updated for Phase 5.5A (authentication and roles) · 17 December 2026. `run.py` serves the following on 127.0.0.1 only (default port 8080). In `--cloud` mode only Duty Officers are served through the private Lambda; supplier and volunteer requests and the officer account tools return 501 `unsupported`.

**Phase 5.5A: everything under `/api` except `GET /api/public`, `POST /api/auth/login` and `POST /api/auth/register` needs a session** (see [Authentication and roles](#authentication-and-roles-phase-55a)). The examples in the later sections show what a **Duty Officer** receives; supplier and volunteer responses are role-scoped as described there.

Every response is sent with `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'`. A request whose `Host` is not `127.0.0.1:PORT` or `localhost:PORT` gets 403.

## Static files

| Request | Result |
|---|---|
| `GET /` | `web/index.html` |
| `GET /<path>.js`, `.css`, `.html` inside `web/` (including `web/views/`) | 200 with `text/javascript`, `text/css` or `text/html` |
| Anything else: traversal (`..`), backslashes, dot-files, folders, other suffixes, files outside `web/` | 404 |

Only `/api` and paths starting `/api/` are API routes. This matters because `/api.js` is a static file.

## Authentication and roles (Phase 5.5A)

The role always comes from the server-side session, never from the request. Error replies from these endpoints are `{"error": "<plain-language message>", "reason": "<code>"}`.

| Status | `reason` | Meaning |
|---|---|---|
| 401 | `unauthenticated` | No valid session (missing, expired, logged out, or the account was suspended or rejected) |
| 403 | `role` | Signed in, but the role is not allowed to call this endpoint or action |
| 403 | `ownership` | The record belongs to another account, or the acting code is not the caller's own |
| 403 | `unlinked` | The name or code already appears in operational records and is not linked to any account |
| 403 | `limit` | A supplier already has the maximum of 20 collection points |
| 403 | `csrf` | Missing or wrong `X-CSRF-Token` on a state-changing request. (A foreign `Origin` or a non-JSON content type is a plain 403 with no body) |
| 403 | `pending`, `rejected`, `suspended` | Sign-in with the correct password for an account that is not active |
| 403 | `invitation` | A Duty Officer registration without a valid, unused, unexpired invitation |
| 429 | `rate_limited` | Too many sign-in or registration attempts; `Retry-After` gives the seconds to wait |

### Public auth endpoints

| Method and path | Body (JSON, max 4 KB, same-origin) | Reply |
|---|---|---|
| `POST /api/auth/login` | `{email, password}` | 200 `{account, csrf}` and a `Set-Cookie: wl_session=…; HttpOnly; SameSite=Strict; Path=/` (plus `Secure` with `--secure-cookies`). A wrong email, a wrong password and an unknown account all return the same 401 `credentials`. A pending, rejected or suspended account is told so (403 with that status as the `reason`) only after the correct password |
| `POST /api/auth/register` | supplier: `{role: "supplier", org_name, org_type, org_code, collection_area, email, password}`; volunteer: `{role: "volunteer", display_name, service_area, vehicle_type, capacity, availability, email, password}`; Duty Officer: `{role: "duty_officer", display_name, code, invitation, email, password}` | 201 `{status: "pending"\|"active", message}`. Suppliers are `pending` until a Duty Officer approves; volunteers are `active`; a Duty Officer needs a valid invitation. 409 `exists` for a taken email or code (one message for both) |

### Session endpoints (any signed-in role)

| Method and path | Body | Reply |
|---|---|---|
| `GET /api/auth/me` | none | `{account, csrf}`. `account` = `{id, role, role_label, status, display_name, code, email (masked), profile}` |
| `POST /api/auth/logout` | `{}` + CSRF header | `{ok: true}`, session deleted server-side, cookie cleared |
| `POST /api/auth/password` | `{current, new}` + CSRF header | `{ok: true}`. Every other session of the account ends |
| `POST /api/account/profile` | allowed fields of the caller's role, + CSRF header | `{account}`. Supplier: `collection_area`, `collection_window`, `org_type`. Volunteer: `service_area`, `vehicle_type`, `capacity`, `availability`. Duty Officer: none. Other keys (including `role`, `status`, `email`) are ignored |

All `POST` requests need the `X-CSRF-Token` header (the `csrf` value from login or `/api/auth/me`), `Origin` equal to the server, and `Content-Type: application/json`.

### Role-scoped `GET /api` and `POST /api`

* **Duty Officer**: unchanged, the full board and derived operations as described below.
* **Supplier**: `{code, reason, message, backend, state}` where `state` is the supplier view: `role`, `version`, `now`, `organisation`, `hubs` (own collection points only), `pickups` and `deliveries` from own points, `history`, `log` (entries about own points), `totals` and `notifications`.
* **Volunteer**: the same envelope with the volunteer view: `role`, `version`, `now`, `profile`, `availability`, `open_pickups` (eligible pickups with the collection **area** only), `active` (the volunteer's own delivery; collection point details are included here because the volunteer holds the reservation), `history`, `contributions` and `notifications`.
* `POST /api` accepts only the actions the role may use (see [role permissions](role-permissions.md)); the server overwrites `by` (and a volunteer's `driver`) with the caller's code, strips `role`, `account` and `owner`, and checks ownership. A refused action is 403 with `reason` `role`, `ownership`, `unlinked` or `limit`. For supplier and volunteer callers, planner failure messages that could name another party's stock are replaced with generic text.

### Duty Officer only endpoints

Every one of these returns 403 `role` to a supplier or volunteer.

| Method and path | Body | Reply |
|---|---|---|
| `GET /api/officer/directory` | none | `{accounts[] (emails masked), pending[], unlinked_hubs[], unlinked_volunteers[], invitations[], verifications[], owners}` |
| `POST /api/officer/decision` | `{account_id, decision: "approve"\|"reject"\|"suspend"\|"reactivate"}` | `{ok}`. Ends the account's sessions unless it becomes active. 403 `self` for your own account, 409 `last_officer` for the only active officer |
| `POST /api/officer/invitation` | `{note?}` | 201 `{id, token, expires}`. The token is shown once and only its hash is stored. Valid 72 hours, single use |
| `POST /api/officer/link` | `{kind: "hub"\|"volunteer", key, account_id}` | `{ok}`. Explicitly links an existing record to an active account of the matching role |
| `POST /api/officer/verify` | `{kind: "receipt"\|"request", ref, note?}` | `{ok}`. Records a verification check; it does not change stock |
| `GET /api/officer/audit` | none | `{audit[]}` the latest 100 account and permission events |
| `GET /api/analysis`, `GET /api/import/template`, `POST /api/import/preview`, `POST /api/import/commit` | as below | as below; the import stamps `by` with the signed-in officer's code |

## GET /api: read the board

```json
{
  "code": 200,
  "backend": "Local SQLite",
  "message": "",
  "state": {
    "version": 0,
    "now": "2026-12-17T15:35:12+05:30",
    "hubs": {}, "sites": {}, "rides": {}, "trips": {},
    "history": [], "log": [],
    "supply": null, "need": null, "suggested": null,
    "advice": "Record a physical count at a collection point. No available stock has been reported.",
    "ops": {
      "totals": {
        "item": "blankets", "points": 0, "points_current": 0,
        "on_hand": null, "available": null, "reserved": null, "in_transit": null,
        "requests": 0, "requests_current": 0, "need": null,
        "routes": 0, "routes_open": 0, "active_deliveries": 0,
        "delivered_count": 0, "delivered_qty": 0, "suggested": null
      },
      "requests": {}, "points": {}, "deliveries": [],
      "actions": [{
        "severity": "info", "kind": "missing_inventory",
        "title": "No verified inventory yet",
        "reason": "No collection point has recorded a physical blanket count. Available stock stays unknown until one does.",
        "button": {"label": "Record first count", "action": "count"}, "key": "", "route": null
      }],
      "states": {"open": {"label": "Open", "backend": "…", "meaning": "…"}, "…": {}},
      "items": {"blankets": {"label": "Blankets", "unit": "blankets", "enabled": true}, "jackets": {"enabled": false}, "…": {}},
      "cities": [{"id": "delhi", "name": "Delhi", "region": "NCT of Delhi", "weather": true, "shelters": "dusib"}]
    }
  }
}
```

This is the empty-board response from Phase 2, shortened with `…`. `null` means unknown and is never zero. Since Phase 3 every reply also carries a top-level `reason` (`ok` for a read) and the state carries:

| Field | Shape |
|---|---|
| `state.pickups[PK-id]` | The stored pickup (see [database-schema.md](database-schema.md)) plus derived `lapsed` |
| `state.volunteers[code]` | `{capacity, from, until, city, item, by, reported}` |
| `state.trips[code]` | Adds `status`, `rev`, `reserved_qty`, `delivered`, `returned`, `expires`, `events`, `receipts`, `redirects?`, `exception?`, `pickup?` |
| `state.hubs[k]`, `state.sites[k]` | Add derived `posted` |
| `state.conflicts` | Up to 100 rejected writes from the last 24 h: `{time, action, reason, revision, pickup?, delivery?}` |
| `state.limits` | `{receipts: 128, log: 150}`. The idempotency retention, so the client can state it |

The `ops` fields are defined in `app/operations.py`:

| Field | Shape |
|---|---|
| `ops.totals` | Phase 2 keys, plus `active_reservations`, `expiring_reservations` (within 60 min), `expired_reservations`, `in_transit_count`, `partial_deliveries`, `awaiting_receipt`, `return_pending`, `reconciliation`, `returned_qty` (`null` with no deliveries), `recount_pending_qty`, `open_pickups`, `pickups`, `volunteers_available` |
| `ops.requests[key]` | `{status: open\|committed\|fulfilled\|expired\|reconcile, remaining, committed, reserved, in_transit, posted, received_qty, received_count, active: [delivery ids], routes, routable}` |
| `ops.points[key]` | `{status: current\|expired\|recount\|reconcile, physical, reserved, free, posted, returned_pending, pending_pickups, pickups, picked_qty, hours_left}` |
| `ops.deliveries[]` | Three row shapes:<br/>• Route offers: `kind: "route"`, with `eligible`.<br/>• Active deliveries: `{id, route?, pickup?, driver, hub, site, state, status, custody, backend, qty, reserved_qty, delivered, returned, remaining, capacity, depart, arrival, expires, expired, rev, events, receipts, redirects, exception, issue, next: [allowed actions], alternatives?: [{key, name, room, until, fits, hours_left}]}`.<br/>• Closed history entries: `closed_record: true`.<br/>`state` is a key of `ops.states`. `alternatives` appears only for a moving load whose destination has an issue. It lists at most 8 verified requests, and the ones that fit come first |
| `ops.pickups[]` | `{…pickup, hub_name, site_name, display (status or lapsed), claimable, blockers: [text], eligible: [volunteer codes], delivery_status, changes}` |
| `ops.transitions` | The server's `TRANSITIONS` table, for display |
| `ops.actions[]` | `{severity: critical\|warning\|info, kind, title, reason, button: {label, action?\|route?}, key, route}`. Phase 3 kinds: `reconcile_delivery`, `expired_reservation`, `return_pending`, `expiring`, `lapsed_pickup` |

## GET /api/public?city=delhi: public monitoring

`city` is optional (default `delhi`). An unknown city returns **400** `{"error": "Unsupported city"}`. A known city returns `{now, city: {id, name, region}, coverage, sources: {shelter, weather}, shelters, per_night, weather}`. The shape is unchanged from Phase 1 apart from `city` (see [data-pipeline.md](data-pipeline.md)). `shelters`, `per_night` and `weather` are `null` when the source has no usable value.

## POST /api: one command

Rules on the request:

- A valid session cookie is required (otherwise **401**), `Origin` must be the local server and `Content-Type: application/json` (otherwise **403**), and the `X-CSRF-Token` header must match the session (otherwise **403** `csrf`).
- The body must be 1–2 048 bytes and a JSON object with a string `action` (otherwise **400**, plain HTTP error).

Every command carries:

| Field | Rule |
|---|---|
| `id` | 8–64 of `[A-Za-z0-9_-]`. Reusing an ID with the same body returns 200 `duplicate` (`Already processed …`); with a different body, 409 `request_id_reused`. Recognised for the last 128 accepted writes |
| `version` | Integer equal to the current board revision. For commands that carry a record revision (below), it may be older, and the command is rebased |
| `pickup_rev` / `delivery_rev` | Optional record revision. When present, only that record must be unchanged (`pickup_changed` / `delivery_changed`) |
| `reason` | Free text ≤ 160 characters, place characters only. Required where marked |
| `by` | Team member code: 1–50 letters, digits, spaces and `. _ ( ) - /`, no run of 7+ digits |
| `confirmed` | Exactly `true` |
| `item` | Optional, default `"blankets"`; must be an enabled item |
| `city` | Optional, default `"delhi"`; must be in `CITIES` |

| `action` | Extra fields | Effect |
|---|---|---|
| `count` | `name`, `quantity` (int ≥ 0), `until` (future, IST), `organisation?`, `area?`, `reason?` | Register a centre or replace its count. Below reservations → linked deliveries flagged for reconciliation |
| `request` | `name`, `quantity` (int ≥ 0), `until`, `ref?` (1–6 digits, DUSIB code), `reason?` | Record or update a shelter's outstanding need. Below commitments → linked deliveries flagged |
| `ride` | `driver`, `hub`, `site`, `quantity` (int > 0), `depart`, `arrival` | Record or update a volunteer's route offer |
| `withdraw` | `driver` | Close an open route offer |
| `reserve` | `driver`, `quantity` (must equal the planner's current load) | Turn the offer into a reserved delivery |
| `available` *(P3)* | `driver`, `quantity` (capacity 1–100 000), `from?`, `until` | Register or replace a volunteer's availability |
| `unavailable` *(P3)* | `driver` | Remove availability. An active delivery is left unchanged |
| `pickup` *(P3)* | `hub`, `site`, `quantity` (int ≥ 1), `pickup_by`, `deliver_by` | Post a shared pickup. Checked against free − posted stock and demand, and both windows |
| `claim` *(P3)* | `pickup`, `driver`, `pickup_rev?` | Exclusive claim → delivery RESERVED. Order of checks in [concurrency-control.md](concurrency-control.md#claim-validation-order) |
| `pickup_cancel` *(P3)* | `pickup`, `reason`, `pickup_rev?` | Cancel a posted, reserved or expired pickup. A reservation on it is released |
| `reopen` *(P3)* | `pickup`, `pickup_by`, `deliver_by`, `reason`, `pickup_rev?` | Reopen an expired or lapsed pickup after a fresh check |
| `cancel` | `delivery` or `driver`, `reason?`, `delivery_rev?` | Release a reservation before pickup |
| `adjust` *(P3)* | `delivery`/`driver`, `quantity` (1 … qty − 1), `reason`, `delivery_rev?` | Reduce a reservation before pickup |
| `review` *(P3)* | `delivery`/`driver`, `outcome` (`not_collected` \| `collected`), `reason?`, `delivery_rev?` | Resolve an **expired** reservation after a custody check |
| `pick` | `delivery`/`driver`, `quantity?` (1 … qty), `delivery_rev?` | Record the physical pickup (→ IN_TRANSIT). Fewer than reserved leaves the rest unreserved |
| `receive` | `delivery`/`driver`, `quantity?` (1 … remaining, ≤ outstanding request), `delivery_rev?` | Shelter-confirmed receipt: → PARTIALLY_DELIVERED or DELIVERED |
| `redirect` *(P3)* | `delivery`/`driver`, `site`, `arrival`, `reason`, `delivery_rev?` | Coordinator-approved change of destination for the remaining load |
| `return_start` *(P3)* | `delivery`/`driver`, `reason`, `delivery_rev?` | Approve a return to the centre (→ RETURN_PENDING) |
| `return` | `delivery`/`driver`, `quantity?` (1 … remaining), `reason?`, `delivery_rev?` | Goods physically back: → RETURN_PENDING or RETURNED. The centre needs a recount |
| `status` *(P3, read-only)* | `request` (an earlier request ID) | `reason: committed` with the stored note, or `not_found`. Never applies anything and does not need `by` or `confirmed` |

`delivery` is a `DL-…` ID and is preferred. `driver` (volunteer code) is accepted for Phase 2 clients. The full transition table is in [delivery-state-machine.md](delivery-state-machine.md).

### Responses and reason codes

Every response includes the latest state, the backend name, `message` and `reason`:

| Status | `reason` | When | Client behaviour (`forms.js`) |
|---|---|---|---|
| 200 | `ok` | Applied | Close the form, refresh, notify other tabs |
| 200 | `duplicate` | Same ID and body as an applied command | As above, with "Already processed …" |
| 200 | `committed` / `not_found` | Answer to `status` | Toast: saved before the connection dropped, or not saved and **not resubmitted** |
| 409 | `stale_revision` | Board revision moved (non-rebasable command) | Keep entries, show *revision A → B*, untick confirmation |
| 409 | `pickup_changed`, `delivery_changed` | That record changed | Keep entries, show the new record revision, untick confirmation |
| 409 | `pickup_claimed`, `already_yours`, `invalid_transition`, `not_found`, `request_id_reused` | The same form cannot succeed | Block the form: "Close and show the latest board" |
| 409 | `insufficient_stock`, `insufficient_demand`, `reconciliation_required`, `volunteer_unavailable`, `volunteer_busy`, `capacity`, `window`, `expired`, `quantity`, `reason`, `outcome`, `unconfirmed` | A rule failed, and `message` says which and by how much | Keep the form open with the explanation |
| 409 | `invariant` | The change would break an inventory invariant | Nothing saved, show the message |
| 409 | `contention` | Six (or two) conditional writes in a row lost | Nothing saved, confirm again |
| 409 | `storage_limit`, `id_collision`, `unsupported` | Board near 340 KB, ID clash, unknown action | Show the message |
| 400 | `invalid` | Malformed command (missing field, bad ID, bad date) | Show the message |
| — | — | Network failure / response lost | Keep the form, *Confirm* retries with the same ID. On refresh or reconnect, `status` is asked once |

Every 409 is also appended to the rejected-write log (see [concurrency-control.md](concurrency-control.md#rejected-write-log)).

```mermaid
sequenceDiagram
    participant F as Form (revision 4, id X)
    participant S as Server
    F->>S: POST {version: 4, id: X, …}
    alt board still at 4
        S-->>F: 200, state.version 5
    else board moved to 5
        S-->>F: 409, state.version 5
        Note over F: keep entries, show 4 → 5,<br/>untick confirmation
        F->>S: POST {version: 5, id: X, …}
        S-->>F: 200, state.version 6
    else response lost
        Note over F: show "status unknown"
        F->>S: POST same body, id X
        S-->>F: 200 duplicate "Already processed …"
    else response lost, then page refreshed
        F->>S: POST {action: status, request: X}
        S-->>F: 200 committed | not_found
        Note over F: tell the user, never resubmit
    end
```

## GET /api/analysis: derived backup analysis (Phase 4)

Read-only. Returns `{code, backend, analysis}`. `analysis` carries `derived: true`, `label`, `revision`, `evaluated_at`, `status` (`ok` or `no_data`), `exact` (proven optimum or not), `F`, `worst_remaining`, `at_risk`, `volunteers[]` (rank, criticality, without, exact, assigned), `pickups[]` (severity, backup status, options with checks, reasons, action), `top[]`, `assignment[]`, `ride_loads[]`, `limiting`, `checklist[]`, `freshness`, `records`, `excluded`, `solves` and `cache`. With missing records, `status` is `no_data` and every figure is `null`, never 0. POST to this path returns 404. Lambda: `{"analysis": true}`.

### Phase 4.5 changes to `analysis`

`F` is now a proven lower bound with `F_upper` its proven upper bound (equal when `exact`). Volunteer rows carry `criticality` (an exact integer **only when proven**, else `null`), `criticality_lower`, `criticality_upper` (`null` upper means unavailable), `without`, `without_lower`, `without_upper`, `inferred` (answered without a re-solve) and `why`. `worst_remaining` and `at_risk` are `null` when inexact, with `worst_range` and `at_risk_range` `[lo, hi]` instead. Pickups carry `travel` (`{verified: false, label, straight_line_km}`) and `ineligible[]`; `registered[]` lists every registered volunteer with `eligible_for` and per-pickup ineligibility reasons. `unavailable` is `{why, needed[]}` when the analysis cannot run or is not fully proven. `travel_verified` is always `false`; `travel_note` is "Time-window eligible; travel feasibility unverified." `solves` adds `components` and `saved {inferred_unused, memo_hits}`.

## `state.ops.readiness` (Phase 4.5)

Six rows `{key, label, count, confirmed, verified_at, missing[], expired, next, form, route, status, note, origin}` with `status` one of `missing`, `expired`, `attention`, `ready`. Derived from board records; a missing category is never zero.

## Import endpoints (Phase 4.5, local coordinator only, absent in `--cloud` mode)

| Method and path | Body | Reply |
|---|---|---|
| `GET /api/import/template?kind=inventory\|requests\|volunteers\|routes` | none | CSV, header row only, as an attachment |
| `POST /api/import/preview` | `{kind, format: "csv"\|"json", text, by}` (same-origin JSON, up to 96 KB) | `{code, preview: {ok, can_commit, file_errors[], rows[{n, status, errors[], warnings[]}], counts, digest, duplicate, writes: false}}`. Never writes |
| `POST /api/import/commit` | same | `{code, result: {…preview, committed, failed, ledger}}`. 200 when rows were saved or nothing was committable, 409 if a row failed after others were saved |

Rows are applied through the normal command path. See [real-data-import.md](real-data-import.md).

## Lambda events (private function)

| Event | Reply |
|---|---|
| `{"command": {...}}` or `{"command": {}}` | Same as POST / GET `/api` |
| `{"public": true, "city": "delhi"}` | Same as `/api/public`; `{"error": "Unsupported city"}` for an unknown city |
| `{"scheduled": true}` | `{"status": "<sync message>", "expiry_review": [...]}`. Refreshes public records only. `expiry_review` is the read-only `plan.expiry_report()`: `{kind: reservation_expired, delivery, driver, pickup, hub, expires, custody}` and `{kind: pickup_lapsed, pickup, hub, expires}`. Nothing is released |

## Demand endpoints (Phase 5.5B)

Local server only; `--cloud` mode answers 501 `unsupported`.

### Public (no session)

`POST` only, JSON, same-origin (`Origin` must match the host, otherwise 403), body at most 6 KB. Not subject to CSRF because there is no session; protection is by origin check, honeypot (`website` must be empty), minimum fill time (`opened` = ms timestamp when the form was shown, at least 3 s before submission), required `submission_id` (16–64 URL-safe characters) for idempotent retry, and per-address rate limits (429 `rate_limited` with `Retry-After`). Validation errors are **422** `{error, reason: "invalid", fields: {name: message}}`; every other failure uses a generic message.

| Path | Body | Reply |
|---|---|---|
| `POST /api/public/request` | `org_type, code?, name?, area, city, people, usable, requested, incoming?, reason, needed_by, urgency, designation, contact_method, contact?, accurate, consent, submission_id, opened, website` | 201 `{reference, token, created, message}`. `token` is the private tracking code, returned to the submitter (the same value on an exact retry). `created: false` and no token when a same-shelter twin already exists |
| `POST /api/public/report` | `location_type, area, landmark, people, assistance, observed_at, notes?, geo? {lat, lon}, follow_up, contact_method?, contact?, consent?, submission_id, opened, website` | 201 `{reference, created, message}` |
| `POST /api/public/track` | `{reference, token}` | `{reference, status, status_label, organisation, area, official_code, submitted, requested, needed_by, timeline[], progress? {confirmed, outstanding, reserved, in_transit, delivered}, valid_until?, note}`. 404 `not_found` with one message for a wrong reference or code |
| `POST /api/public/invite` | `{token}` | `{code, name, expires}` for the shelter link, or 404 `invalid_link` |
| `POST /api/public/invite/submit` | request body plus `token` | 201 as `request`. The link fixes the shelter; it is consumed |

### Duty Officer only (`GET` need a session; `POST` also need `X-CSRF-Token`; 4 KB body)

| Path | Query or body | Reply |
|---|---|---|
| `GET /api/demand/summary` | none | `{now, counts{pending, reports_new, under_verification, verified, outstanding_blankets, allocated_blankets, fulfilled, expired, duplicates, urgent_verified, total_requests, total_reports}, notifications[], invites[]}`. `outstanding_blankets` and `allocated_blankets` are `null` when nothing is verified |
| `GET /api/demand/requests` | `status, urgency, org_type, area, source, q, submitted_from/to, due_before, sort, page` | `{total, page, pages, items[]}`; each item has `ref, status, name, code, area, urgency, needed_by, requested, confirmed, flags, operational`. No contact details |
| `GET /api/demand/request?ref=` | | detail: request, events, related (duplicate candidates with reasons), progress, valid transitions |
| `GET /api/demand/reports` | `status, q, page` | `{total, items[]}` without contact details |
| `GET /api/demand/priority` | | `{potential{items[], context, method}, verified{items[], method}, supply}` (see [demand prioritisation](demand-prioritisation.md)) |
| `GET /api/demand/map` | | `{markers[], unlocated[], coords[], box, counts}` |
| `POST /api/demand/act` | `{op: start\|attempt\|verify\|reject\|reconfirm\|expire\|duplicate\|separate, ref, ...}` | `{status}`; 409 `transition`, `existing_requirement`, or the board's reason when the board refuses |
| `POST /api/demand/contact` | `{ref}` (`BR-…` or `CR-…`) | the private contact; the view is recorded in the history |
| `POST /api/demand/report` | `{op: review\|follow_up\|dismiss, ref, note?}` | `{status}` |
| `POST /api/demand/invite` | `{code, hours?, note?}` | 201 `{id, token, path, code, shelter, hours}`; the token appears **only here** |
| `POST /api/demand/invite/revoke` | `{id}` | `{revoked}` |
| `POST /api/demand/coords` | `{kind: shelter\|hub, key, lat, lon, source, note, attested}` | `{key}` |
| `POST /api/demand/coords/remove` | `{key}` | `{removed}` |

`verify` body: `{ref, attested: true, method, confirmed_qty, valid_until: "YYYY-MM-DDTHH:MM" (IST, ≤ 30 days), urgency, note? (required when confirmed_qty differs from the request), replace_existing?}`.

## Geographical, analytics and demonstration endpoints (Phase 5A)

All need a session; `POST` also need `X-CSRF-Token`. Coordinates are finite numbers inside the Delhi box (numeric strings are refused). `--cloud` mode answers 501.

| Endpoint | Role | Purpose |
|---|---|---|
| `GET /api/geo/map` | Duty Officer | Markers (nine kinds), counts by kind, tiles, positions labelled verified / candidate / approximate / simulated; no citizen-report locations |
| `GET /api/analytics` | Duty Officer | Computed analytics with definitions; `simulated: true` and a label in Demo Mode |
| `GET /api/geo/mylocation` | Supplier, Volunteer | Own collection-point locations / own shift location |
| `POST /api/geo/mylocation` | Supplier, Volunteer | Set own location (`how`: browser, map or manual; supplier area and PIN `110xxx`; volunteer needs `confirm: true`, `max_km` 1–60 and `shift_hours` 0.5–14 and is stored rounded to about 100 m; `clear: true` removes the volunteer's location). Another supplier's hub: 403 `ownership` |
| `POST /api/geo/verify` | Duty Officer | Verify a stored position (`attested: true`, `source`, `note`, optional corrected `lat`/`lon`) |
| `POST /api/geo/locate` | Duty Officer | Place a shelter or collection point by hand as `candidate` or `approximate` |
| `POST /api/geo/geocode` | Duty Officer | One DUSIB shelter through the geocoding pipeline (`external: true` only if an external provider is enabled) |
| `GET /api/demo/status`, `GET /api/demo/changes` | Duty Officer, Demo Mode only | Counts, metrics, plan summary; scenario change history |
| `POST /api/demo/scenario`, `/recalculate`, `/reset` | Duty Officer, Demo Mode only | Load scenario A–J; run the real optimiser; rebuild the simulation (`{"confirm": true}`) |

`GET /api/public` carries `mode: {demo, banner}` and `map: {tiles, provider}`. Demonstration endpoints answer 404 in Live Mode.

## Routing, matching and simulation endpoints (Phase 5B)

All are read-only and served by the local server (live and `--demo`). Sessions and roles as above; `POST` needs `X-CSRF-Token`. With `--cloud` they answer `501 unsupported`.

| Endpoint | Role | Returns |
|---|---|---|
| `GET /api/routes/intelligence` | Duty Officer | `provider`, `revision`, `calculated_at`, `metrics`, `pickups[]`, `stages[]`, `unassigned[]`, `rejections[]`, `comparison`, `solver` |
| `GET /api/routes/pickup?id=PK-…` | Duty Officer | `recommended`, `candidates[]`, `closer`, `counts`, `hub`, `site`, `routes[]`, `backup`. `404` if the pickup is not open |
| `GET /api/routes/criticality` | Duty Officer | `F`, `rows[]` (`code`, `criticality` or `lower`/`upper`, `exact`, `rank`, `tied_with`, …) |
| `GET /api/routes/compare` | Duty Officer | `rows[]` for `first`, `nearest`, `warmlink` |
| `GET /api/routes/options` | Duty Officer | Choices for the simulator form |
| `POST /api/routes/simulate` | Duty Officer | Body `{"type": …}` as in [what-if-simulator.md](what-if-simulator.md). Returns `before`, `after`, `diff`, `changes[]`, `broken[]`, `affected`, `explanation[]`. `400 scenario` for invalid input |
| `GET /api/routes/mine` | Volunteer | Own `pickups{}` (rounded estimate, explanation, `claimable`; no positions), own `active` delivery (route, timeline) or `null`, own `completed[]` |

Changes to `POST /api`:

* New action `assign` (Duty Officer only): `pickup`, `pickup_rev`, `driver`, `reason` (required). Same board checks as `claim`.
* `claim` is no longer permitted to Duty Officers (`403 role`).
* A volunteer's `claim` can answer `409` with reason `journey_infeasible` when the distance, deadline, shift, vehicle or blocked-route rules fail. Nothing is reserved.

Changes to derived state: `state.ops.totals.demand` (the demand ledger) and `state.ops.totals.volunteers` (the volunteer counts); `GET /api/geo/map` carries the same as `ledger` and `volunteers`.

## Phase 5B.1 endpoints and changes

Same rules as Phase 5B: local server only (live and `--demo`), session required, `POST` needs `X-CSRF-Token`, `--cloud` answers `501 unsupported`. Responses that depend on a background analysis carry `analysis: {state, label, current, …}` where `state` is `pending`, `calculating`, `completed`, `partial`, `timed_out`, `stale` or `failed`. A `pending` reply returns what is known (never a guess) and the screen asks again.

| Endpoint | Role | Returns |
|---|---|---|
| `GET /api/routes/allocation` | Duty Officer | The canonical allocation: `primary` (`geographic` or `capacity_only`), `advice`, `metrics{capacity_only, geographic, committed, unallocated, needs_verification}` (each with its label and note), `difference{blankets, pickups_lost, blankets_lost, by_kind, reasons[], explanation}`, `reliability`, `pickups[]` (each with `state`, `geographic_volunteer`, `capacity_volunteer`, `eligible`, `to_verify`, `exclusions[]`), `consistency[]` (arithmetic checks, all `ok`), `solver`, `provider`, `snapshot` |
| `GET /api/routes/criticality` | Duty Officer | As Phase 5B, now computed as a background analysis: each row is exact or `not_calculated`; `analysis.state` says whether every volunteer was reached |
| `GET /api/routes/backups` | Duty Officer | `pickups{}` keyed by planned pickup (each with a `status`, which is `not_calculated` where the time budget ran out), `seconds`, `complete`, `tally{}`, `analysis` |
| `GET /api/routes/journeys` | Duty Officer | `proposal{trips[], multi[], totals{single, with_multi_stop, …}, …}` (`multi` holds the trips of two or more stops, with legs for the map), `active[]` (confirmed multi-stop trips and each stop's state), `digest` |
| `GET /api/routes/reallocation` | Duty Officer | `reference`, `current`, `proposal{events[], changes[], totals{lost_blankets, recovered_blankets}}`, `alerts[]` (confirmed commitments that need a decision), `has_changes`, `dismissed`, `decisions[]` (last five), `digest`. A burst of changes is answered once after about two seconds of quiet |
| `POST /api/routes/reallocation` | Duty Officer | Body `{decision: "approve" or "reject", digest}`. Records the decision and writes an audit entry; changes no reservation. `409 stale_proposal` if the records moved since the digest was issued |
| `GET /api/routes/traffic` | Duty Officer | `modes[]` (live traffic: inert, road network, simulated), `scenarios[]` with `available` and `why`, `current`, `closure` |
| `POST /api/routes/traffic` | Duty Officer | Body `{scenario, pickup?}` (`normal`, `morning_peak`, `evening_peak`, `heavy_congestion`, `road_closure`). **Demo Mode only**: `403 demo_only` in Live Mode, `409 no_travel_time` / `409 traffic_unsupported` / `409 closure_unavailable` when the provider cannot honestly do it. Writes nothing to the board; audited |
| `GET /api/routes/mine` | Volunteer | Before a claim each open pickup carries `km` (the upper edge of a band) and `km_band` (for example "5 to 10 km"), never an exact distance or any coordinate; `recommended_trip` likewise |

`POST /api` gains these actions: `journey_claim` (volunteer, own code), `journey_assign` (Duty Officer, `reason` required, optional `manual_verification: {confirmed: true, reason}`), `journey_pick` (Duty Officer, the owning supplier, the volunteer; records the handover of the whole trip), `journey_cancel` (Duty Officer, the volunteer; only while every stop is still reserved) and `reallocate` (Duty Officer; moves one reserved, uncollected delivery to another volunteer after the same eligibility check). Refusals use the Phase 5B reasons plus `journey_infeasible`, `gate_stale` (the records moved during the check; the server checks again once), `stale_proposal` and `manual_verification`.

`POST /api/geo/mylocation` as a volunteer is limited to six updates an hour: `429 location_rate` with `Retry-After`. `GET /api/geo/mylocation` returns `{expired: true, state: "expired", lat: null, lon: null}` after the shift ends and deletes the stored position.

Demonstration: `POST /api/demo/scenario` accepts scenarios A to Z and, for scenarios with a traffic condition (U and Z), returns `traffic` (what was applied, or `traffic_note` if the provider could not). `POST /api/demo/reset` also clears any simulated traffic.

## Phase 5B.2 endpoints and changes

Local server only. Every endpoint needs a session; `POST` needs `X-CSRF-Token` and a 4 KB body at most. Roles are enforced from the table in `app/access.py`; any other role gets `403 role`. Refusals use `{ok: false, message, reason}`; the reasons below are stable.

### Duty Officer: Approval Automation

| Endpoint | Returns or does |
|---|---|
| `GET /api/automation/summary` | `buckets{auto_approved, pending_verification, flagged, rejected, duplicate, escalated, overridden, total}`, `runs{evaluations, errors, dispatch_runs}`, `settings`, `mode{demo}`, `providers{contact, advisory}`, `tasks[]` (open officer tasks, urgent first), `urgent_tasks` |
| `GET /api/automation/evaluations?bucket=&kind=&q=&offset=` | `items[]`: `id, kind, record_id, subject, decision, decision_label, rule_outcome ("7 of 8 rules passed"), urgent, state, next_action, actor, simulated, review` |
| `GET /api/automation/evaluation?id=EV-000001` | The full evaluation: `validation, eligibility, risks[], rules[{id, label, passed, detail, on_fail}], explanation[], next_action, history[], audit[], advisory?, held, can[]` (the actions this officer may take now) |
| `POST /api/automation/decision` | `{id, action: approve\|reject\|revoke\|review\|dismiss\|resolve, reason (5 or more characters)}`. `409 state` when the action does not apply (for example revoking a record that was never auto-approved) |
| `GET /api/automation/orgs`, `POST /api/automation/org`, `POST /api/automation/org/revoke` | The verified-organisation register: add with `{name, org_type, registration_ref, evidence}`; withdraw with `{id, reason}` |
| `POST /api/automation/enrolment` | `{org}` returns an `ENR-` code **once**, valid for 7 days, single use |
| `POST /api/automation/settings` | `{supplier, volunteer, shelter_request, inventory, citizen_report (booleans), dispatch (off\|recommend\|post), delivery_verification (required\|optional)}` |
| `GET /api/automation/dispatch`, `POST /api/automation/dispatch/run`, `POST /api/automation/dispatch/post` | The last run and log; run now; post a recommended pickup `{id}` (unclaimed) |
| `GET /api/automation/stock`, `POST /api/automation/stock/verify` | Stock with provenance; `{hub, note, attested}` marks a count physically verified |
| `GET /api/automation/delivery`, `POST /api/automation/otp/reissue`, `POST /api/automation/dispute/resolve` | Waiting steps and open disputes (never a code); `{unit, stage, reason}`; `{id, reason}` |
| `GET /api/automation/audit` | Append-only audit entries |
| `POST /api/automation/ai/explain` | `{id}` returns advisory wording and its provider; never changes anything |
| `POST /api/demo/automation` | `{scenario}` runs one of the 13 simulated scenarios. Demo Mode only; `403` otherwise |

### Volunteer and supplier: one-time-code delivery steps

`GET /api/verify/mine` (volunteer), `GET /api/verify/supplier` (supplier), `POST /api/verify/collect|receipt|failed` (volunteer), `POST /api/verify/handover|return` (supplier), `POST /api/verify/dispute` (either). Bodies and reasons are in [delivery verification](delivery-verification.md). Reasons: `wrong_code` (400; never 401, which the page treats as a lost session), `code_expired` (410), `code_locked` (423), `code_used` (409), `disputed` (409), `ownership` (403), `invalid_transition` (409), `busy` (409).

### Public

| Endpoint | Purpose |
|---|---|
| `POST /api/auth/verify-contact` | `{email, code}` finishes volunteer registration. The same answer for an unknown email and a wrong code; 30 attempts per address per window |
| `POST /api/public/dispute` | `{reference, token, delivery, reason}` from a shelter's tracking page |

### Changes to existing endpoints

* `POST /api/auth/register` for a supplier accepts an optional `enrolment_code` and returns `status: active` only when the code is valid for a verified organisation; otherwise `pending`. For a volunteer it returns `pending` with a `contact` block (`required`, `available`, and in Demo Mode `shown_code` with a note that nothing was sent).
* `POST /api` `pick`, `journey_pick` and `receive` from a supplier or volunteer return `409 verification_required` while delivery verification is `required`. Duty Officers keep them.
* `POST /api` `count` from a supplier may return `200 duplicate` (same count within 10 minutes: nothing changed) or `409 held_for_review` (unusual count stored but not published).
* `POST /api/public/track` accepts `CR-` references for citizen reports and returns status only; a request's tracking now includes the receipt codes of loads on the way.
