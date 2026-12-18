# WarmLink AI architecture

Status: Phase 5.5A (authentication, role-based access and separate dashboards) on top of Phase 4.5, Phase 4 (derived backup analysis) and Phase 3. Shared pickups, atomic claims, idempotent writes, the inventory ledger and the delivery lifecycle sit on top of the Phase 2 dashboards and the Phase 1 pipeline. Updated 17 December 2026.

Phase 5.5A adds a **security layer in front of the unchanged board**: every protected request is authenticated and role-checked in `run.py` using `app/auth.py` and `app/access.py` before it reaches `service.execute()`. Details: [authentication](authentication.md) · [role permissions](role-permissions.md) · [user registration](user-registration.md).

Related: [optimisation model](optimisation-model.md) · [volunteer criticality](volunteer-criticality.md) · [backup recommendation](backup-recommendation.md) · [concurrency control](concurrency-control.md) · [inventory invariants](inventory-invariants.md) · [delivery state machine](delivery-state-machine.md) · [dashboard design](dashboard-design.md) · [database schema](database-schema.md) · [API contracts](api-contracts.md) · [data pipeline](data-pipeline.md).

## Principles

1. **Two branches, one direction.** Public context (attendance, weather) ends in a follow-up list for a person to act on. Operational records (counts, requests, routes, trips) are entered by the team only. Nothing flows from the public branch into the operational branch.
2. **Unknown is not zero.** Missing reports, missing stock and missing history stay explicitly unknown on screen and in storage.
3. **Every figure has a source and a time.** Each public value carries its retrieval time and its report date or forecast window, and each source carries a freshness level.
4. **No new runtime dependencies.** Python 3.12 standard library, plain HTML/CSS/JavaScript modules, SQLite. `boto3` only for the optional AWS modes.

## Components

```mermaid
flowchart LR
    subgraph Public["Public context (read-only, separate records)"]
        A["DUSIB night report<br/>POST date form, 14 nights"] --> C["feeds.parse_dusib<br/>header, Day/Night, NA, totals checks"]
        B["Open-Meteo forecast<br/>hourly temp + apparent"] --> D["feeds.parse_open_meteo<br/>IST, units, 19:00–06:00 window"]
        C --> E[("public record<br/>delhi:shelter")]
        D --> F[("public record<br/>delhi:weather")]
        E --> G["monitoring.analyse<br/>median, signals, tiers, reasons"]
        G --> H["/api/public"]
        F --> H
    end
    subgraph Ops["Operational board (team-confirmed only)"]
        I["Count / request / pickup / claim /<br/>pick / receive / redirect / return …"] --> X["service.execute<br/>receipts → plan.apply → invariants.check<br/>→ conditional write (retry, rebase)"]
        X --> J[("versioned board<br/>hubs, sites, volunteers, pickups,<br/>rides, trips, history, receipts, log")]
        X -. "409" .-> CL[("rejected-write log<br/>(outside the board)")]
        J --> K["plan.view<br/>ledger + max-flow planner"]
        K --> K2["operations.derive<br/>totals, statuses,<br/>delivery states, actions"]
        K2 --> L["/api"]
    end
    H --> M["Command Centre (public section),<br/>Shelter Intelligence, Data Sources"]
    L --> N["Command Centre (operations section),<br/>Collection Centres, Shelter Requests,<br/>Volunteer Centre, Delivery Tracking,<br/>Inventory, Activity History"]
    M -. "coordinator confirms needs by phone" .-> I
```

The Command Centre shows both branches, in two separate sections with separate origin badges. No figure in one section is computed from the other.

The dotted line is a person, not code.

| Layer | File | Responsibility |
|---|---|---|
| HTTP | `run.py` | Serves `web/` and the JSON endpoints on 127.0.0.1 only (default port 8080). Checks the Host header, requires a same-origin JSON POST, sends a strict CSP (`default-src 'self'`). Public routes: static files, `GET /api/public`, `POST /api/auth/login` and `register`. Everything else needs a session cookie, a CSRF token on writes, and a role allowed by `access.ENDPOINTS`. Runs the refresh loop and `--check-sources`. |
| Authentication (Phase 5.5A) | `app/auth.py`, `manage.py` | `AuthProvider` interface with a `LocalAuthProvider` over its own `auth.sqlite`: scrypt password hashing, server-side sessions (token stored as a SHA-256 hash), per-session CSRF token, login and registration rate limits, approval status, invitations, ownership links, verification marks and an audit trail. `manage.py` creates the first Duty Officer from a hidden prompt. The board and public records are never stored here, and accounts are never stored in the board. |
| Access control (Phase 5.5A) | `app/access.py` | Endpoint and command permissions per role, ownership checks (supplier collection points, volunteer code and deliveries), stamping of the acting code from the session, and the allowlisted supplier and volunteer views. Duty Officers get the full board from `service.secure_board`; the other roles never receive it. |
| City registry | `app/cities.py` | Which cities are monitored and which public sources each has. Delhi only. |
| Adapters | `app/feeds.py` | Fetch, parse and validate each public source. Refresh cadence, retry, freshness classification. No storage, no board access. |
| Analysis | `app/monitoring.py` | Pure functions: per-shelter observation, signals, tiers, ranking and reasons. No I/O. |
| Storage and commands | `app/service.py` | `SQLiteStore` and `DynamoStore` with two record kinds (board, public). `sync()` refreshes public records. `public_view()` builds the monitoring payload. `execute()` applies board commands. `handler()` is the Lambda entry point. |
| Ledger and planner | `app/plan.py` | Validation, stock lifecycle and Edmonds–Karp maximum flow (allocation unchanged). Phase 2 added item types, city, organisation/area, DUSIB references, stable route and delivery IDs, delivery history and structured log events. Phase 3 adds volunteer availability, shared pickups, the exclusive claim, the delivery state machine (`TRANSITIONS`, `ALLOWED`, `move()`), partial receipts, redirects, returns, expiry review, reconciliation (`flag_affected`, `settle`) and the read-only `expiry_report`. It never reads public data. |
| Invariants | `app/invariants.py` (Phase 3) | `check(doc)` runs on every candidate board before the conditional write. A violation rejects the write (409 `invariant`). See [inventory invariants](inventory-invariants.md). |
| Optimisation (Phase 4) | `app/optimise.py` | Pure, read-only. `build_problem` copies the board and extracts confirmed stock, demand, pickups, volunteers and routes. `solve` is an exact branch-and-bound over indivisible pickups that calls the unchanged `plan.allocation` max-flow for route loads. `analyse` adds criticality, backup options, explanations and a checklist, with a digest-keyed cache. `service.analysis_view` serves it from one `store.get()` and never writes |
| Derived views | `app/operations.py` | Pure function `derive(state)`: totals that stay `None` when unknown, request and centre status, the delivery list with mapped states, and the Action required queue. Phase 3 adds lifecycle totals, physical, reserved and free stock per centre, receipts per request, per-delivery `next` steps and `alternatives`, and pickup eligibility and blockers. No I/O, no public data. |
| Interface | `web/` | See the module map below. |

### Frontend modules

No framework and no build step: native ES modules served by `run.py`, under the same CSP.

```mermaid
flowchart TB
    index["index.html<br/>shell markup, dialogs"] --> app["app.js<br/>router, sidebar, top bar,<br/>notifications, event delegation"]
    app --> store["store.js<br/>state, settings, polling"]
    app --> forms["forms.js<br/>command forms, stale-revision,<br/>reason codes, pending-request check"]
    app --> views["views/*.js<br/>one module per Duty Officer screen"]
    app --> roles["roles.js<br/>per-role navigation and screens"]
    roles --> portal["portal/supplier.js, portal/volunteer.js<br/>role dashboards, portal/ui.js shared forms"]
    app --> site["site.js, auth.js<br/>public landing, login, registration, session"]
    store --> api["api.js<br/>GET /api, GET /api/public,<br/>POST /api"]
    store --> bc["BroadcastChannel<br/>warmlink-board (other tabs)"]
    forms --> api
    forms --> wf["workflows.js (P3)<br/>pickup, claim, pick, receive,<br/>redirect, return, review forms"]
    forms --> fields["fields.js (P3)<br/>shared form fields"]
    forms --> validate["validate.js<br/>client rules mirroring plan.py"]
    views --> components["components.js<br/>badges, tiles, skeletons,<br/>empty and error states"]
    views --> charts["charts.js<br/>SVG line charts + table view"]
    views --> du["views/delivery-ui.js<br/>shared delivery cards"]
    components --> util["util.js<br/>escaping, formatting, icons"]
```

The shell hides the app and shows the public site until `GET /api/auth/me` returns a session; the navigation is built from the account's role (`roles.js`), and an out-of-role route renders *Access denied* without requesting data. This is presentation only: the server enforces every permission. The CSRF token is kept in memory and nothing secret is written to `localStorage`.

Each Duty Officer view exports `meta`, `render(arg)` and optionally `mount()`, `input(e)`, `click(e)` and `submit(e)`. The shell re-renders the current view only when the data it shows changes. It compares a signature of the board revision and statuses, or of the public retrieval times. It keeps focus and caret position across a re-render, and never re-renders under an open dialog.

## Storage

Accounts live in a **separate SQLite file** (`auth.sqlite`, `--auth-db`) with tables `accounts`, `sessions`, `attempts`, `invitations`, `owners`, `audit` and `verifications`. It is created on first use, is gitignored, and is independent of the operational board and the public records below. Phase 5.5A made no change to the board schema.

| Record | SQLite (`live-counts.sqlite`) | DynamoDB (one table) | Written by | Versioned |
|---|---|---|---|---|
| Operational board | `liveboard` row `id=1` | item `pk = WARM#live-counts-v2` | `execute()` after a confirmed command | Yes. Conditional write on `ver`. |
| Shelter report | `public_feed` row `key = delhi:shelter` | item `pk = PUBLIC#delhi:shelter` | `sync()` | No. A write is ignored if its `attempt` is older than the stored one. |
| Forecast | `public_feed` row `key = delhi:weather` | item `pk = PUBLIC#delhi:weather` | `sync()` | As above |
| Rejected writes (Phase 3) | `write_conflicts` table | item `pk = CONFLICTS#YYYY-MM-DD` | `execute()` on a 409 | No. Append-only, capped, never touches the board revision |

**Why public data moved out of the board.** In WarmLink Live, `sync()` stored public context inside the board and bumped its revision. Every hourly weather refresh therefore invalidated any count or request form a coordinator had open, which produced a 409 conflict. Holding 382 shelters × 14 nights (about 70 KB) inside the board would also have consumed a fifth of its 340 KB write limit. Public records now live beside the board and never change its revision. Boards written by the old version that still carry a `feeds` key are cleaned on their next confirmed write.

**Size limits.** A shelter snapshot measured 69 KB on 17 December 2026. `feeds.parse()` refuses any snapshot over 300 KB, which stays under the 400 KB DynamoDB item limit.

## Runtime paths

| Mode | Command | Board and public records | Public refresh |
|---|---|---|---|
| Local | `py -3.12 run.py` | SQLite file | Local thread, every 5 min checks due sources |
| DynamoDB Local | `py -3.12 run.py --ddb http://127.0.0.1:8000` | DynamoDB Local | Local thread |
| Private AWS | `py -3.12 run.py --cloud FN --no-feeds` | DynamoDB via signed Lambda invocation | EventBridge schedule (`RefreshState`) or one coordinator without `--no-feeds` |

```mermaid
flowchart LR
    Browser -->|"GET/POST 127.0.0.1"| Relay["run.py relay"]
    Relay -->|"lambda:InvokeFunction (SigV4)"| Lambda["Private Lambda<br/>service.handler"]
    Scheduler["EventBridge<br/>rate(1 hour), optional"] -->|"{scheduled: true}"| Lambda
    Lambda -->|"GetItem / PutItem (conditional)<br/>UpdateItem (conflict log)"| Table[("DynamoDB table<br/>board item + PUBLIC# + CONFLICTS# items")]
    Lambda -->|"HTTPS"| Sources["DUSIB, Open-Meteo"]
```

Phase 3 changes one line of `template.yaml`: the function's policy gains `dynamodb:UpdateItem` for the conflict-log append. `CodeUri: app/` packages the new `invariants.py`. There is still exactly one schedule (`RefreshState`). Its `{scheduled: true}` run now also returns the read-only `expiry_review` list, so expiry needs no second scheduler and the schedule never writes the board. The browser never receives AWS credentials.

**Not verified:** `sam validate`, `sam build`, DynamoDB Local and any deployment. The SAM CLI, Java and `boto3` are not installed on the development machine, and deployment was out of scope. The DynamoDB code path was exercised only against an in-memory emulator of the three calls it uses (`DynamoCodePath` in `tests/test_phase3.py`). That checks the condition expressions are built and handled, but it is not DynamoDB verification. To run the real check, see the README section *DynamoDB Local*.

## Extending to other cities

1. Add an entry to `CITIES` in `app/cities.py` with a weather reference point. Set `shelter_source` to `None` unless a real public shelter report exists.
2. For a new shelter source, write an adapter in `feeds.py` that returns the same snapshot shape as `parse_dusib` (`nights`, `latest_night`, `shelters[{code, name, type, capacity, nights[]}]`, `per_night`, `checks`), then register it in `city_sources()` and `fetch()`/`parse()`.
3. `monitoring.analyse()` works on any snapshot of that shape. The Data sources view lists coverage from the registry, so a city with no shelter source shows "No public shelter source connected" and nothing more.

Phase 2 adds a working city selector in the top bar. Its options come from `coverage()` (today: Delhi only). Changing it reloads `/api/public?city=…` and sets the default city in forms. Every board record carries `city`, and commands reject a city that is not in `CITIES`. The board itself is one document for all cities. A second city would need per-city filtering of the board views, which is not built because no second city exists.

## Phase 4: backup analysis

```mermaid
flowchart LR
    B[("board at revision N")] -->|"one store.get()"| C["deep copy"]
    C --> E["build_problem<br/>stock · demand · open pickups<br/>volunteers · routes, at time t"]
    E --> K{"cache key =<br/>digest of problem + limits"}
    K -->|hit| R
    K -->|miss| S["solve: F<br/>solve without v for each v<br/>forced solves for backups"]
    S --> R["analyse: criticality, backups,<br/>reasons, checklist"]
    R --> A["GET /api/analysis<br/>(also Lambda {analysis: true})"]
    A --> P["Command Centre panel<br/>Which pickup needs a backup?"]
```

`GET /api/analysis` has no POST counterpart and never writes: no save, no conflict-log entry, no revision change (tests spy on the store). The cache key is a digest of the extracted problem, so any change to a count, request, pickup, deadline, availability or reservation is a miss, and an unchanged board is reused. The browser re-reads it when the board revision changes and once a minute, since deadlines pass.

## Phase 4.5: scalability, readiness and import

- **Solver** (`app/optimise.py`): connected-component decomposition, a memo of proven component results, warm start, four-way admissible bound, and an inferred skip for volunteers unused in a proven-optimal baseline. Criticality is exact only when both solves are proven; otherwise a proven range or "unavailable". See [optimisation-performance.md](optimisation-performance.md). No new dependency; CP-SAT was evaluated and not adopted.
- **Readiness** (`operations.readiness`, `web/views/readiness.js`): per-category counts, last verification, expiry and next action, derived from board records; missing is never zero.
- **Import** (`app/importer.py`): preview on a deep copy, commit through `service.execute`, a ledger of file digests (`import_ledger` / `IMPORTS#ledger`) for duplicate protection. Local only, disabled in cloud mode. See [real-data-import.md](real-data-import.md).
- **Travel**: no public coordinates exist in the DUSIB report; every route and pickup is labelled "Time-window eligible; travel feasibility unverified." See [operational-data-collection.md](operational-data-collection.md).

## Readiness for Phase 4 (historical note, now implemented)

Phase 3 implemented competing claims on one pickup. Phase 4 asks "Which pickup needs a backup?", a sensitivity analysis that removes one volunteer's routes and recomputes maximum flow. Phase 3 adds these inputs to the ones below, without computing any Phase 4 figure:

- **Shared pickups** with one assigned volunteer each, and `volunteers[]` with capacity and availability windows. Removing one volunteer is a pure filter on these two maps.
- **Delivery custody** (`reserved` / `moving` / `returning`) and `remaining`, so a sensitivity run can hold loads already in transit fixed rather than re-planning them.
- **Alternatives** (`operations.alternatives`) and the eligible-volunteer list per pickup: read-only candidate sets that an optimiser could rank.
- **Record revisions** (`pickup_rev`, `delivery_rev`) let an optimiser's suggestion be applied later as ordinary commands. Each is rejected cleanly if its record changed meanwhile.

Phase 2 already stored:

| Phase 4 question | Data already on the board |
|---|---|
| Maximum deliverable | `hubs[].quantity`, reservations in `trips`, `sites[].quantity`, `rides[].quantity`; `plan.allocation()` is pure |
| Unfulfilled demand | `sites[].quantity − committed`, plus `history[]` receipts per site |
| Bottlenecks and critical routes | Per-ride capacity, `depart`/`arrival`, the hub and site validity windows (`until`) and stable route IDs (`RT-…`) |
| Capacity lost on withdrawal | Each ride is keyed by volunteer code; `history[]` records `withdrawn` routes with capacity and times |
| Alternative assignments | All open rides with `hub`/`site` keys; DUSIB references (`ref.code`) on requests |
| Frozen evaluation | Board `version` plus `now`; structured log events with `revision` |

No Phase 4 figure is displayed, estimated or stubbed. Earlier groundwork from Phase 1:

- **The flow network has only operational inputs.** `plan.allocation(hubs, sites, rides)` is a pure function of team-confirmed records (eligible free stock → confirmed driver route → open shelter request). Public data is now physically absent from the board document, so a later "remove volunteer v and re-run" calculation can copy the board without carrying any public context.
- **The board keeps its revision and command-ID guarantees.** Public refreshes no longer bump the revision. A Phase 4 result keyed on `(board version, evaluation time)` will therefore only expire when operational data actually changes, not on every weather refresh.
- **Stable public identifiers.** A public shelter is identified by `(city, source, code)`, for example `delhi / dusib / 002`. Since Phase 2 a team-entered request picked from the DUSIB list is stored under the key `ns-002` and carries `ref = {city, source, code}`. Attendance still never becomes a request quantity.
- **Deterministic analysis.** `monitoring.analyse()` is pure and repeatable for a given snapshot, the same property Phase 4 needs for "same frozen board version and evaluation time for every calculation".

## Security and privacy

- The server binds to 127.0.0.1 and rejects foreign Host headers and cross-origin POSTs (covered by `HttpSmoke` tests).
- Phase 5.5A: passwords are scrypt-hashed; sessions are server-side with an HttpOnly, SameSite=Strict cookie (`Secure` with `--secure-cookies`) and expire after 30 minutes idle or 12 hours; state-changing requests need a CSRF token; login and registration are rate-limited; every endpoint returns 401 without a session and 403 for a role that is not allowed; suspension ends sessions immediately; restricted roles receive allowlisted views only. Emails exist only in `auth.sqlite` and are shown masked. See [authentication](authentication.md) and the [security limitations](phase5.5A-report.md#security-limitations).
- The public adapter stores no personal or contact data. The DUSIB page was checked on 17 December 2026 and contained no phone-number or email patterns. The agency column is dropped.
- Logs contain error class names and refresh outcomes, not raw input.
- Phase 2: names, organisations, areas and codes reject `@` and any run of seven or more digits, on the server (`plan.label`, `plan.place`) and in the browser (`validate.js`).
- Static files are served only from inside `web/` with a `.html`, `.css` or `.js` suffix. Traversal, dot-files and other folders return 404 (covered by `HttpFailures` tests).
- Browser `localStorage` holds only display preferences (city, refresh interval, sidebar state, last read notification). It holds no token, no role and no password, and the acting code is stamped on the server from the signed-in account, not typed into a command.

## Phase 5.5B: demand intelligence

Demand Management sits in front of the existing board: public forms and officer-issued shelter links write **pending** requests to a separate `demand.sqlite` (`app/demand.py`); a Duty Officer verifies them; verification writes the shelter's outstanding quantity through the ordinary board `request` command, after which the planner, pickups, deliveries and receipts work unchanged. Fulfilment of a request is derived from the board ledger, never stored.

```mermaid
flowchart LR
    pub["Public pages<br/>#request #report #track #confirm"] -->|"POST /api/public/*"| dm["app/demand.py<br/>validation, limits, DemandStore"]
    dm --> ds[("demand.sqlite")]
    off["Demand Management screens<br/>(Duty Officer)"] -->|"/api/demand/*"| dm
    dm -->|"verify: request command (dv-ref-n)"| board["service.execute → board"]
    board --> plan["planner · optimiser · pickups · deliveries"]
    board -->|"derive progress"| dm
    dm --> pr["app/prioritise.py<br/>rule-based, explainable"]
    public["Public DUSIB + weather"] -->|"context only"| pr
```

New frontend modules: `public-forms.js` (public pages), and under `views/`: `demand-core.js` (data layer, shared dialog), `demand.js`, `incoming.js`, `reports.js`, `queue.js`, `verified.js`, `demandmap.js`. See [demand intelligence](demand-intelligence.md) and [location and privacy](location-and-privacy.md).

## Phase 5A: geographical intelligence and Demo Mode

Two environments share the code and never the storage. `run.py --demo` opens a marked demonstration folder (`demo/`: `board.sqlite`, `auth.sqlite`, `demand.sqlite`), uses its own session cookie (`wl_demo_session`), shows the persistent banner and enables the `/api/demo/*` endpoints (404 in Live Mode). `demo.guard_live` / `guard_demo` refuse cross-mode paths. The simulated operations are built through the ordinary command path (`service.execute`, `demand.*`) by `app/demo_seed.py`, so every invariant applies.

```mermaid
flowchart LR
    live[("live-counts / auth / demand .sqlite")] --- liveapp["run.py (Live Mode)"]
    demo[("demo/ board · auth · demand .sqlite")] --- demoapp["run.py --demo"]
    seed["app/demo_seed.py<br/>deterministic, via service.execute"] --> demo
    ctl["app/demo.py<br/>scenarios A-J · reset · metrics"] --> demo
    geo["app/geo.py<br/>gazetteer · location states · pipeline · ops_map"] --> api["/api/geo/* · /api/analytics"]
    api --> map["web/map + views/opsmap.js<br/>Leaflet, own SVG markers, provider seam"]
    tiles["tile.openstreetmap.org (browser, optional)"] -.-> map
```

New backend modules: `geo.py`, `demo.py`, `demo_seed.py`, `analytics.py`. New frontend: `web/map/{providers,markers,opsmap,preview}.js`, `views/{opsmap,analytics,demo}.js`, `portal/location.js`, `geo.css`, vendored `vendor/leaflet/`. Locations are stored in the `locations` table of `demand.sqlite` (and officer-attested ones in the existing `coords` table). Details: [demo-mode](demo-mode.md), [geographical-intelligence](geographical-intelligence.md), [geocoding-pipeline](geocoding-pipeline.md), [map-architecture](map-architecture.md).

## Phase 5B: routing and geographical optimisation

```
board + locations ──► travel_matrix.snapshot()      one read, one frozen dict
                            │
                            ▼
route_provider  ◄── routing.evaluate(pickup, volunteer)   feasible | needs_verification | rejected
                            │
                            ▼
                     travel_matrix.matrix()          every pair once, cached by snapshot digest
                            │
              ┌─────────────┼──────────────────┐
              ▼             ▼                  ▼
        geo_optimise    geo_optimise       simulation
        plan, stages    criticality,       copy of the snapshot,
        recommendations backups            same pipeline twice
              └─────────────┼──────────────────┘
                            ▼
                      route_api.Routes  ──►  /api/routes/*   (read-only)
```

Boundaries that matter:

* Nothing below `route_api` receives a store. The simulator cannot write.
* Routing never runs inside `execute()`. The volunteer claim check is a gate in `service.secure_execute`, before the read-modify-write.
* `optimise.py` (Phase 4) delegates to the matching solver in `geo_optimise` when a board has no route offers, and keeps its search solver otherwise.
* Frontend: `web/views/routeintel.js`, `web/views/whatif.js` and `web/portal/volunteer.js` share one map component, `web/map/routemap.js`.

## Phase 5B.1: road graph, one allocation engine, journeys and reallocation

```
data/roads/*.graph  (built once from OpenStreetMap, never committed)
        │  roadgraph.py   A* over one profile, snapping, closures, estimated durations
        ▼
route_provider ── estimate | road graph | OSRM per profile | none
        │
        ▼
travel_matrix ── cached matrix (key = snapshot digest + provider identity + traffic key)
        │
        ▼
allocation.py ── ONE canonical allocation snapshot (exact optimiser + sensitivity.py)
        │              │                       │
        │              │                       └──► analysis.py   backups and criticality in the background,
        │              │                                          primary result is never held back
        │              ├──► multistop.py        journeys (VRPTW heuristic) built on the same snapshot
        │              └──► reallocation.py     proposals derived by diffing two snapshots
        ▼
route_api.Routes  ──►  /api/routes/allocation | criticality | backups | journeys | reallocation | traffic ...
        ▲
traffic.py ── scenario factors per road class; closures only on a road graph
```

Boundaries that matter:

* **One allocation, many screens.** Route Intelligence, the Command Centre strips, the volunteer recommendation, What-If, Reallocation and the benchmark all read the snapshot from `allocation.py`; none re-solves privately. The five labelled metrics (capacity-only allocation, geographically feasible allocation, confirmed commitments, remaining unallocated demand, allocation requiring travel verification), the explanation of the difference between the first two, and every pickup's exclusion reasons come from that snapshot, so a 373-versus-268 kind of discrepancy is explained on screen instead of being left to look like a bug.
* **Eligibility is one function.** `eligibility.py` is called from the optimiser, the volunteer claim gate, the officer assignment and the journey commands. A manual assignment cannot be accepted when the optimiser would have excluded it, except through an officer's recorded verification override.
* **Slow work stays outside transactions.** Routing, matrices and analysis run before `execute()` reads the board and never inside the conditional write. The claim gate performs a bounded eligibility check, then the atomic write.
* **Journeys are board state, proposals are not.** `doc["journeys"]` and the delivery fields `journey`/`seq` are stored. Reallocation proposals are derived by comparing the current plan with a reference plan. An officer's Approve or Reject only records the decision (audited) and moves the reference; a reservation changes only when an officer uses the ordinary `reallocate` command, which re-checks eligibility. Confirmed assignments and collected goods are never moved automatically.
* **Traffic is labelled by source.** `live` is inert (no provider is connected). `road_network` is the graph's own estimated durations. `simulated:*` scenarios multiply segment durations by road class and are labelled *simulated* everywhere. A closure exists only on a road graph.
* **No external call by default.** The road graph is local. OSRM, when configured, must be a loopback address (`127.0.0.1`, `localhost`, `::1`); the geocoder remains opt-in.

New modules: `roadgraph.py`, `roadbuild.py`, `osmpbf.py` (graph build and search), `allocation.py`, `sensitivity.py`, `analysis.py`, `eligibility.py` (extended), `multistop.py`, `reallocation.py`, `traffic.py`, `forecast_baselines.py`. Frontend: `web/views/routeintel.js` and `web/views/command.js` gained the allocation strip, analysis status, journeys, reallocation and traffic panels; `web/portal/volunteer.js` shows coarse distance bands before a claim and the ordered stops after it.

See [advanced routing](advanced-routing.md), [multi-stop optimisation](multi-stop-optimisation.md), [dynamic reallocation](dynamic-reallocation.md), [traffic routing](traffic-routing.md), [predictive demand](predictive-demand.md) and [performance improvements](performance-improvements.md).

## Phase 5B.2: automated verification, approval and dispatch

```
public forms / sign-up / supplier counts / delivery steps
        │  ordinary validation and storage (unchanged)
        ▼
automation.py ── facts ──► verification_rules.py (pure rules) ──► decision + explanation
        │                                                               │
        │  auto_approved: apply through the SAME command an officer uses │ otherwise: officer task + notification
        ▼                                                               ▼
auth.set_status / demand.act / board count, pickup, receive      Approval Automation screen
        │                                                       (review, override, revoke, each with a reason)
        ▼
dispatch.py ── simulate on a copy of the board, re-solve the allocation, post an UNCLAIMED pickup
        │
        ▼
volunteer claim (atomic) ─► supplier handover code ─► collection ─► shelter receipt code ─► ledger
                          delivery_verify.py: single-use, expiring, locked after 5 wrong tries

approvals.sqlite (evaluations, append-only audit, tasks, verified organisations, enrolment and delivery codes, stock provenance, held counts, dispatch log)
```

Boundaries that matter:

* **Rules are data in, decision out.** `verification_rules.py` imports only `re` and `datetime`; it reads no database, clock, network or model, and every rule returns a pass or fail with a sentence. A decision is the combination of rule outcomes, so it can be reproduced by hand. No probability is calculated.
* **No new way to change the board.** The engine applies an approval only by calling a command that existed before (`auth.set_status`, `demand.act`, the board's `count`, `pickup`, `pick`, `receive`, `return`). Ownership, validation, idempotency and atomic claims therefore still apply.
* **Independent proof or an officer.** Automatic approval needs a proof the applicant cannot supply alone: an officer-issued enrolment code, a code delivered to the volunteer's own address, an officer-issued shelter link, a code shown on the other party's screen.
* **Separate store.** `approvals.sqlite` sits beside the auth database in use; Demo Mode has its own, flagged `simulated`. Audit rows cannot be updated or deleted (triggers).
* **Fail closed.** An exception leaves the record as it was and is audited and counted.
* **Optional pieces are optional.** The advisory wording (`ai_provider.py`) and the contact-verification seam (`contact.py`) default to nothing paid and nothing sent.

New modules: `verification_rules.py`, `automation.py`, `approvals.py`, `dispatch.py`, `delivery_verify.py`, `contact.py`, `ai_provider.py`, `demo_automation.py`. Frontend: `web/views/automation.js` (Approval Automation) and the code flows in `web/portal/volunteer.js`, `web/portal/supplier.js` and `web/public-forms.js`.

See [automated approval engine](automated-approval-engine.md), [verification rules](verification-rules.md), [automated dispatch](automated-dispatch.md), [delivery verification](delivery-verification.md), [approval security](approval-security.md) and the [Phase 5B.2 report](phase5B2-report.md).
