# Phase 2 report: operational dashboards and workflows

WarmLink AI · Team BOOMERS · AWS Winter Hacks 2026 · 17 December 2026

## 1. Features implemented

**Shell**
- Collapsible sidebar with WarmLink AI branding (72 px icon rail, persisted).
- Mobile drawer below 960 px.
- Top bar with page title, city selector (from coverage: Delhi), connection indicator with board revision, and a freshness chip for each public source.
- Notification centre fed by real board log entries and public refresh failures, with unread count and *Mark all read*.
- Reload, toasts, and legacy hash redirects.

**Ten working workspaces**
1. **Command Centre**
   - Public monitoring: 8 tiles, plus two separate 14-night trend charts with table views.
   - Operations: 8 tiles that show *Awaiting verified inventory* / *Awaiting shelter confirmation* instead of zero.
   - Planner advice.
   - **Action required**: 10 kinds, each with a reason and a working button.
   - Contact first tonight.
2. **Shelter Intelligence**: the Phase 1 follow-up list, all-shelters table and weather chart as tabs. The shelter detail now offers *Record confirmed request* (never automatic).
3. **Collection Centres**
   - Register with name/code, optional organisation and area, city, operator code, last physical verification and validity deadline.
   - Recount with a previous/difference/reservations preview and a duplicate-name warning.
   - Each centre shows available, reserved, pickups, discrepancies (expired, recount, reconciliation) and stock freshness (time left).
   - Per-centre history dialog; search, status filter and sort.
4. **Shelter Requests**
   - Searchable picker over the real DUSIB list, storing the official NS code (manual entry for unlisted shelters).
   - Each request shows shelter, code, city, item, confirmed outstanding, deadline, commitments, remaining, confirmation time and status.
   - Update, assigned-resources dialog with *Confirm receipt*, and conflict explanations; search and filter.
5. **Volunteer Centre** (mobile-first)
   - My volunteer code and an all/mine scope.
   - Sections: Available, My active, Upcoming pickups, In transit, Completed, Cancelled.
   - Offer a route, plus a plain-language guide to the delivery states.
6. **Delivery Tracking**: every route offer and delivery with its state badge, timeline and only the transitions the backend accepts; search and state filter.
7. **Inventory**: ledger table with current-only totals, the max-flow route plan with *Reserve* buttons, and item types (blankets recording; the other four declared).
8. **Activity History**: search and type filter over the audit log, including entries written before Phase 2.
9. **Data Sources**
   - Phase 1 source cards and validation checks.
   - Board connection card.
   - Five-indicator legend.
   - Coverage.
10. **Settings**: landing workspace, city, team and volunteer codes, auto refresh and interval, reset (browser-only).

**Forms**
- One accessible modal form for all nine commands.
- Client validation that mirrors the server, with errors next to each field.
- A stale revision keeps the entries and asks for review.
- A lost response retries safely with the same request ID.

**Backend**
- `plan.py`:
  - Item types, city, organisation and area.
  - DUSIB references (`ns-<code>` keys).
  - Stable route (`RT-`) and delivery (`DL-`) IDs.
  - Delivery `history`.
  - Structured log events.
  - Wider place names, so real DUSIB names fit.
  - Contact-detail rejection.
- `operations.py`: derived totals, statuses, delivery states and actions.
- `service.py`: `board_state`, the event log and the Lambda `city` parameter.
- `run.py`:
  - Static serving of nested modules from `web/` only.
  - `GET /api/public?city=`.

## 2. Files created

| File | Purpose |
|---|---|
| `app/operations.py` | Derived dashboard figures and Action required |
| `web/api.js` | All HTTP calls |
| `web/store.js` | Shared state, settings, polling |
| `web/validate.js` | Client validation rules |
| `web/forms.js` | Command forms, stale/retry handling, DUSIB picker |
| `web/components.js` | Origin, status and severity badges; tiles; skeletons; empty and error states |
| `web/views/command.js`, `intelligence.js`, `collection.js`, `requests.js`, `volunteers.js`, `deliveries.js`, `inventory.js`, `activity.js`, `sources.js`, `settings.js`, `delivery-ui.js` | One module per workspace, plus shared delivery cards |
| `tools/browser_check.py` | Headless browser checks (CDP, stdlib only) |
| `tests/test_phase2.py` | 30 Phase 2 tests |
| `docs/dashboard-design.md`, `docs/database-schema.md`, `docs/api-contracts.md`, `docs/phase2-report.md` | Documentation |

## 3. Files modified

| File | Change |
|---|---|
| `app/plan.py` | Fields, IDs, history and events listed above; `label()` now rejects 7+ digit runs. `numbers()`, `lane_issue()`, `allocation()` and `subtotal()` are unchanged |
| `app/service.py` | `board_state()`, structured log events, Lambda city |
| `run.py` | Static files from `web/` (nested, safe), `?city=`, exact `/api` routing |
| `web/index.html`, `web/style.css`, `web/app.js` | New shell and styles; the router now delegates to the views |
| `web/util.js` | 15 icons added |
| `tests/test_public.py` | One line: the static-file list names `forms.js` instead of the removed `ops.js` |
| `README.md`, `docs/architecture.md` | Updated for Phase 2 |

**Removed:** `web/ops.js` (a Phase 1 file). Every function it had is now in `forms.js` and the views: counts, requests, routes, reserve, withdraw, cancel, pick, receive, return, ledger, activity and attestations.

**Not changed:** `app/feeds.py`, `app/monitoring.py`, `app/cities.py`, `web/charts.js`, `template.yaml`, `requirements-aws.txt`, `.gitignore`, `prompts/`, `WarmLink_Claude_Prompts.md`.

## 4. Screenshots

`tools/browser_check.py` saves one full-page PNG per workspace and width (40 files, named `<width>-<workspace>.png`). It also saves `390-drawer-open`, `1440-collapsed`, `1440-notifications`, `1440-form-errors`, `1440-request-picker`, `1440-stale-revision`, `1440-shelter-detail` and `1440-board-unavailable`. The runs for this report wrote them to a temporary folder. Regenerate them with:

```powershell
py -3.12 tools\browser_check.py --out .\screenshots
```

Do not commit that folder if it ever contains operational data. All screenshots in this phase show an empty board.

## 5. Backend architecture

```mermaid
flowchart LR
    UI["Browser modules"] -->|"GET /api"| R["run.py"]
    UI -->|"POST /api (command)"| R
    UI -->|"GET /api/public?city="| R
    R --> X["service.execute"] --> P["plan.apply<br/>validation, lifecycle"] --> S[("board JSON<br/>versioned CAS")]
    X --> BS["service.board_state"] --> V["plan.view<br/>ledger + max flow"] --> O["operations.derive<br/>totals, statuses, actions"]
    R --> PV["service.public_view"] --> PR[("public records")]
```

Details are in [architecture.md](architecture.md) and [api-contracts.md](api-contracts.md).

## 6. Database structure

There are no new tables. The board JSON gained optional fields (`item`, `city`, `registered`, `organisation`, `area`, `ref`, ride and trip `id`/`route`, `history[]`, structured `log[]` events). Old boards read without migration. Full schema: [database-schema.md](database-schema.md).

## 7. Tests

| Run | Ran | Passed | Failed | Skipped |
|---|---|---|---|---|
| Before Phase 2 (end of Phase 1) | 36 | 34 | 0 | 2 (live sources, opt-in) |
| After Phase 2, offline suite | 66 | 61 | 0 | 5 |
| Live public sources (`WARMLINK_LIVE=1`) | 2 | 2 | 0 | 0 |
| Browser checks, recorded fixtures | 93 | 93 | 0 | 0 |
| Browser checks, live DUSIB and Open-Meteo | 93 | 93 | 0 | 0 |

The 5 skipped offline tests:
- 2 live-source tests, opt-in (they were run separately; see the row above).
- 1 browser test, opt-in. The browser checks were run directly.
- **2 PENDING**: `AuthorisedRecords.test_replay_keeps_ledger_invariants` and `test_duplicate_submission_applies_once`. They need team-authorised operational records, and none were available. No records were invented.

Coverage of the requested areas:

| Area | Where |
|---|---|
| Navigation | Browser: all 10 items at 4 widths, mobile drawer per item, collapse, legacy links; `NavigationWiring` |
| Form validation | `CommandValidation` (10 tests); browser: empty submit, contact details, negative quantity, past deadline |
| Inventory reconciliation | Server rules for counts below commitments are unchanged (`numbers()`); the positive flow is **pending** (authorised records) |
| Unknown vs zero | `UnknownVersusZero`; browser: *Awaiting verified inventory*; no zeros shown when the board is down |
| Missing data | Phase 1 tests; browser: board and public failure states |
| Expired records | Past deadlines rejected; expiry display is **pending** (needs records) |
| Duplicate submissions | Server de-duplication is **pending** (needs a successful command); browser: a lost response keeps the same request ID |
| Mobile responsiveness | Browser: no horizontal overflow at 390, 768, 1024, 1440 |
| API failures | `HttpFailures` (unknown city, 404s, traversal, oversize, non-JSON, wrong type); browser error states |
| Persistence | `LegacyBoardAndPersistence`; browser: settings and collapsed state survive reload |
| Public/operational separation | `derive_reads_no_public_data`; browser: separate sections; Phase 1 isolation tests |
| Concurrent revisions | `Revisions` (stale, future, CAS); browser: stale form kept with entries |

The browser checks intercept every form POST and answer it with a simulated 409 or network failure, so no command reaches the server. The check confirms that the temporary board revision is unchanged at the end.

## 8. Data sources actually used

- **DUSIB night shelter occupancy report**, retrieved live on 17 December 2026: 382 shelters, latest night 16 December, 240 reporting, 24 *contact first*.
- **Open-Meteo forecast**, retrieved live: night 17–18 December, apparent low 7.8 °C.
- **Recorded real responses** from 17 December 2026 in `tests/fixtures/`, for offline tests and the default browser run.
- **No operational data of any kind.** All boards in tests and checks were temporary, and `live-counts.sqlite` was never created or opened.

## 9. Bugs found and fixed

| Bug | Found by | Fix |
|---|---|---|
| 93 of 382 real DUSIB shelter names failed the request name rule (`& ( ) , - . /`) | Reviewing names against `label()` | New `place()` rule for place names |
| `/api.js` was routed as an API path, so the whole app failed to load | Browser check | Exact `/api` or `/api/…` match; regression test |
| Tapping the current page in the mobile drawer left the drawer open | Browser check | Close on any nav click |
| After a city change the public section could stay on its skeleton | Browser check | Reset the public data signature on reload |
| Team and volunteer codes accepted 10-digit phone numbers | Test design | `label()` and `validate.js` reject 7+ digit runs and `@` |
| Clickable tiles had misaligned text (button centring) | Screenshot review | Tiles use a flex column |
| `hidden` notes rendered as empty grey bars | Screenshot review | Global `[hidden] { display: none !important }` |
| Stale-revision message out of view on long forms | Screenshot review | Scroll the message into view |
| Volunteer state guide showed internal field names | Screenshot review | Plain-language `meaning` per state |
| Data Sources labels squeezed at 1024 px; duplicate badges | Screenshot review | Proportional label column; one origin badge |

## 10. Limitations

- Every operational screen was checked **empty**. Without authorised records, no workflow (count → route → reserve → pick → receive) was executed end-to-end in the UI or in tests.
- No authentication: codes are self-reported, and workspaces are views, not roles.
- Blankets only. The other four item types are in the data model but cannot be recorded.
- One route carries one load from one centre to one shelter. Shared pickups and partial deliveries are Phase 3.
- *Picked up* and *In transit* are one backend state.
- Delhi only. The board is one document for all cities; per-city filtering of board views is not built.
- The activity log keeps 150 entries and history keeps 200. Older entries are dropped.
- Notifications are read state per browser, not per person.
- The AWS path (`sam validate`, `sam build`, deployment) was not run in Phase 2.

## 11. Windows commands

```powershell
# Run the app (opens http://127.0.0.1:8765/)
py -3.12 run.py --open

# Run against a throwaway database without public refresh
py -3.12 run.py --db "$env:TEMP\warmlink-demo.sqlite" --no-feeds --open

# Check the public sources once
py -3.12 run.py --check-sources

# Offline tests
py -3.12 -m unittest discover -s tests -v

# Live source tests
$env:WARMLINK_LIVE="1"; py -3.12 -m unittest tests.test_sources_live -v; Remove-Item Env:WARMLINK_LIVE

# Browser checks (fixtures or live public data)
py -3.12 tools\browser_check.py
py -3.12 tools\browser_check.py --public live --out .\screenshots

# Pending positive tests, with a team-authorised command file
$env:WARMLINK_AUTHORISED_RECORDS="C:\path\to\authorised-commands.json"; py -3.12 -m unittest tests.test_phase2 -v; Remove-Item Env:WARMLINK_AUTHORISED_RECORDS
```

## 12. Phase 3 readiness

Phase 3 (shared pickups and concurrent claims) can build on:
- Stable delivery and route IDs (`DL-`, `RT-`) and the delivery `history`.
- The compare-and-swap revision with request-ID de-duplication.
- The stale-revision form handling already in the UI.
- Delivery states mapped in one place (`operations.DELIVERY_STATES`).
- Structured log events (`kind`, `key`, `qty`, `prev`, `hub`, `site`) for an audit of competing claims.

It still needs:
- A bundle model, where one pickup has many volunteers and partial quantities.
- Per-claim locking or bundle-level revisions.
- A partial-receipt transition.

None of these were started. The Phase 4 inputs are listed in [architecture.md](architecture.md#readiness-for-later-phases-not-implemented). No Phase 4 result is computed or displayed.
