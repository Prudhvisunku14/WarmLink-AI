# Role permissions (Phase 5.5A)

Rules, in force on the server for every request:

1. The role comes from the signed-in account (`Identity.role`), read from `auth.sqlite` on each request. It is never read from the URL, body, header, cookie value or browser storage.
2. No session is **401** (`unauthenticated`). A signed-in account that is not allowed is **403** (`role`, `ownership`, `csrf`, `unlinked`, `limit`).
3. Restricted roles never receive the officer board. Their `GET /api` and `POST /api` responses are built from allowlists (`supplier_view`, `volunteer_view` in `app/access.py`); a field that is not listed cannot leak.
4. Hiding a screen in the interface is a convenience. Removing it from the interface grants nothing, and showing it would grant nothing either.

## Endpoint matrix

| Endpoint | Public | Duty Officer | Supplier | Volunteer |
|---|---|---|---|---|
| Static site (`/`, JS, CSS) | yes | yes | yes | yes |
| `GET /api/public` (public shelter and weather data) | yes | yes | yes | yes |
| `POST /api/auth/login`, `POST /api/auth/register` | yes | n/a | n/a | n/a |
| `GET /api/auth/me`, `POST /api/auth/logout`, `POST /api/auth/password` | 401 | yes | yes | yes |
| `POST /api/account/profile` (own allowed fields only) | 401 | no fields | collection area, collection window, organisation type | service area, vehicle type, capacity, usual availability |
| `GET /api` | 401 | full board and derived operations | own supplier view | own volunteer view |
| `POST /api` (board command) | 401 | all commands | `count`, `pick`, `status` (ownership-checked) | `available`, `unavailable`, `claim`, `pick`, `receive`, `return_start`, `cancel`, `status` (ownership-checked) |
| `GET /api/analysis` (criticality, backups) | 401 | yes | 403 | 403 |
| `GET /api/import/template`, `POST /api/import/preview`, `POST /api/import/commit` | 401 | yes | 403 | 403 |
| `GET /api/officer/directory`, `GET /api/officer/audit` | 401 | yes | 403 | 403 |
| `POST /api/officer/decision` (approve, reject, suspend, reactivate) | 401 | yes | 403 | 403 |
| `POST /api/officer/invitation`, `POST /api/officer/link`, `POST /api/officer/verify` | 401 | yes | 403 | 403 |

The authoritative map is `ENDPOINTS` in `app/access.py`; one test asserts that every `/api` endpoint named in `run.py` appears in it and that analysis, import and officer endpoints are officer-only; another asserts that nine representative endpoints (board read and write, analysis, import, officer, session) return 401 to an anonymous caller.

## Board commands by role

| Command | Officer | Supplier | Volunteer |
|---|---|---|---|
| `count` (record a physical count) | any collection point | only points the account owns, or a new name (claimed on first write); organisation forced to the account's organisation; at most 20 points; an existing unlinked record is refused (`unlinked`) | no |
| `request` (shelter requirement) | yes | no | no |
| `ride`, `withdraw`, `reserve` (routes and reservations) | yes | no | no |
| `pickup`, `pickup_cancel`, `reopen` (shared pickups) | yes | no | no |
| `available`, `unavailable` (volunteer availability) | any code | no | own code only (driver forced to the account's code; another code is `ownership`) |
| `claim` (atomic pickup claim) | on behalf of an eligible volunteer | no | own code only; the Phase 3 conditional write decides a race, first claim wins |
| `pick` (physical collection confirmed) | any delivery | handover of a delivery whose collection point the account owns | collection of the volunteer's own delivery |
| `receive` (shelter receipt) | any delivery | no | own delivery |
| `return_start` | any delivery | no | own delivery |
| `cancel` (release a reservation before pickup) | any delivery | no | own delivery |
| `adjust`, `review`, `redirect`, `return` (exceptions and reconciliation) | yes | no | no |
| `status` (look up a request receipt by its random request ID) | yes | yes | yes |

A volunteer action on an unknown delivery and on someone else's delivery both return the same 403, so delivery IDs cannot be probed. The server stamps the acting code (`by`) from the account; a `by` sent by the browser is overwritten.

## What each role can see

| Data | Duty Officer | Supplier | Volunteer |
|---|---|---|---|
| Public shelter report, weather, freshness | yes | landing page only | landing page only |
| Every collection point and its stock | yes | own points only | no |
| Shelter requests and outstanding demand | yes | no (only destination names on their own pickups) | no (only the destination name of an eligible pickup) |
| Open pickups | all | own points' pickups | eligible pickups only (capacity, availability and windows fit), showing quantity, **area**, destination and deadlines. The collection point's name, organisation and exact place are hidden until the volunteer claims it |
| Active delivery | all | deliveries from own points (volunteer by code) | own delivery, with collection point details revealed because the volunteer holds the reservation |
| History | all | closed deliveries from own points | own closed deliveries |
| Activity log | all, plus rejected writes | log entries about own points | no |
| Optimisation, criticality, backups | yes | no | no |
| Other suppliers' inventory | yes | never | never |
| Volunteer accounts and administration | yes | no | no |
| Account emails | masked to officers (`o***@example.org`) | own account only, masked | own account only, masked |
| Planner failure messages | full text | generic text for reasons that could name private stock | same |

## Ownership

Ownership is stored in `auth.sqlite` (`owners` table), outside the board.

* A supplier acquires a collection point only by recording its **first count** under a new name, or by an explicit Duty Officer **link**.
* A volunteer account owns the volunteer code it registered with. Registration is refused if that code already appears in operational records (`unlinked`), and a successful registration claims the code at once. A Duty Officer can later link an ownerless record only to an active account with the identical code.
* **Existing operational records are never assigned automatically.** Records that exist without an owner (for example on a board created before accounts existed) are visible only to Duty Officers, listed under Approval Requests → Existing records without an owner, and linked one at a time by an explicit officer action recorded in the audit trail.
* Ownership of a collection point name cannot be taken over: a second supplier trying the same name gets `ownership`.

## Duty Officer powers

Approve or reject suppliers; suspend and reactivate any account except their own, and never the last active officer; invite further officers; link existing records; review volunteers and see their availability and assignments; verify shelter requirements and final shelter receipts (a recorded check, which does not change stock); monitor inventory; post, reopen and cancel pickups and reserve routes (approving distribution plans); handle exceptions and reconciliation (`adjust`, `review`, `redirect`, `return`); run the read-only optimisation and backup analysis; import verified records from CSV or JSON; read the audit history.

## Role escalation checks (covered by tests)

Registration cannot set a role other than `supplier` or `volunteer`, and `duty_officer` needs a valid single-use invitation. A `role`, `account` or `owner` field in a command body is stripped, and `by` is overwritten with the signed-in account's code. `POST /api/account/profile` accepts only the whitelisted profile fields of the caller's own role (`PROFILE_KEYS` in `run.py`) and ignores `role`, `status`, name and code, so a supplier cannot change an organisation name or code, and nobody can change their own approval status. See `tests/test_phase55a.py`.

## Demand management (Phase 5.5B)

| Endpoint | Public | Duty Officer | Supplier | Volunteer |
|---|---|---|---|---|
| `POST /api/public/request`, `report`, `track`, `invite`, `invite/submit` | yes (same-origin, rate limited, no session read) | yes | yes | yes |
| `GET /api/demand/summary`, `requests`, `request`, `reports`, `priority`, `map` | 401 | yes | 403 | 403 |
| `POST /api/demand/act`, `contact`, `report`, `invite`, `invite/revoke`, `coords`, `coords/remove` | 401 | yes | 403 | 403 |

* Public forms grant **no** dashboard access and create no account.
* **Only a Duty Officer can verify, reject, expire, mark duplicates, view private contact details, issue shelter links or record coordinates.** Suppliers and volunteers cannot see requests, reports, contacts or the map.
* Suppliers and volunteers receive only generic in-app counts that come from existing data ("N pickups posted from your stock", "N eligible pickups available").
* A requester can read exactly one request, and only with its reference and private tracking code.
* The tests assert every `/api/demand/` entry in `ENDPOINTS` is `duty_officer` only.

## Geographical intelligence and demonstration controls (Phase 5A)

| Endpoint | Public | Duty Officer | Supplier | Volunteer |
|---|---|---|---|---|
| `GET /api/geo/map`, `GET /api/analytics` | 401 | yes | 403 | 403 |
| `POST /api/geo/verify`, `locate`, `geocode` | 401 | yes | 403 | 403 |
| `GET`/`POST /api/geo/mylocation` | 401 | 403 | own collection points only | own shift location only |
| `/api/demo/*` | 401 (404 in Live Mode) | Demo Mode only | 403 | 403 |

Suppliers and volunteers never see the map or other people's positions. A volunteer's position is shift-scoped and expires. Demonstration accounts exist only in `demo/auth.sqlite`; Live Mode cannot authenticate them. Covered by `tests/test_phase5a.py` (`TestLocationManagement`, `TestMapPayload`, `TestDemoServer`, `TestIsolation`).

## Phase 5B.2 additions

No role was added; there are still exactly Duty Officer, Supplier and Volunteer.

| Endpoint group | Duty Officer | Supplier | Volunteer |
|---|---|---|---|
| `/api/automation/*` (summary, decisions, override, revoke, organisations, enrolment codes, settings, dispatch, audit, disputes) | Yes | No (403) | No (403) |
| `POST /api/verify/handover`, `/api/verify/return` | No | Own collection points only | No (403) |
| `POST /api/verify/collect`, `/receipt`, `/failed` | No | No (403) | Own assignments only |
| `GET /api/verify/mine` | No | No | Yes (own codes only) |
| `GET /api/verify/supplier` | No | Yes (own deliveries) | No |
| `POST /api/verify/dispute` | Resolves through `/api/automation/dispute/resolve` | Own deliveries | Own assignments |
| `/api/demo/automation` (simulated scenarios) | Demo Mode only | No | No |

Officers never see a delivery code. A volunteer sees only the handover and return codes for their own load; a shelter sees only its own receipt code. Anonymous callers get 401 or 403 on all of these.
