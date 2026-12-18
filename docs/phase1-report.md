# Phase 1 report: live data pipeline and coordinator dashboard

Team BOOMERS · WarmLink AI · completed 17 December 2026 (IST) · built with Claude Code assistance

Phase 1 goal: answer "Which shelter should I check with tonight?" from real public data, even before any NGO shares blanket stock, without inventing any operational figure.

## What was built

1. **Live ingestion of both public sources**, with validation, cross-checks against the publisher's own totals, retrieval timestamps, failure records and per-source freshness. Weather refreshes hourly, the shelter report every six hours, and a failure is retried after 15 minutes.
2. **All 382 DUSIB shelters with 14 nights of history** (previously three shelters, latest night only). The 14-night window is requested through the page's public date form, so the seven-night baseline survives month boundaries.
3. **Explainable follow-up rules.** Latest night versus the median of the seven preceding calendar nights (minimum three valid), capacity checks, tiers, ranking, and a plain-language reason per shelter. Missing reports are grouped separately.
4. **Public data stored apart from the operational board.** Separate SQLite table and separate DynamoDB items. A refresh no longer bumps the board revision, which removes a source of spurious 409 conflicts on open forms.
5. **A new responsive dashboard** with a sidebar and five working views (Overview, Shelters, Weather, Stock & dispatch, Data sources). It has search, filters, sorting, SVG trend charts with hover, keyboard and table views, freshness chips, loading, unavailable and error states, and deep links (`#shelters/002`).
6. **Operations preserved.** Every original command (count, request, ride, reserve, withdraw, cancel, pick, receive, return) uses the same form, attestations, revision check and request IDs. `plan.py` logic is unchanged.
7. **City registry** (`app/cities.py`) so another city can be added without the interface claiming coverage it does not have.
8. **Bug fix found by the baseline test run.** `SQLiteStore` never closed its connections (`with sqlite3.connect()` only commits), so on Windows every test errored while deleting its temporary database. Connections are now closed.

## Files

**Created**

| File | Purpose |
|---|---|
| `app/cities.py` | City coverage registry |
| `app/monitoring.py` | Follow-up analysis (pure functions) |
| `web/ops.js` | Operations board, moved from the old `app.js` |
| `web/charts.js` | SVG line chart, sparkline, legend, table view |
| `web/util.js` | Formatting, escaping, icons, badges |
| `tests/test_public.py` | 30 tests: adapters, rules, freshness, isolation, Lambda event, HTTP smoke |
| `tests/test_sources_live.py` | 2 opt-in live-endpoint tests |
| `tests/fixtures/minimise_dusib.py` | Turns a saved DUSIB page into a minimised fixture |
| `tests/fixtures/dusib_2026-12-17_window.html.gz` | Real report, nights 3–16 Dec 2026, agency column blanked |
| `tests/fixtures/dusib_2026-12-17_nov25-dec02.html.gz` | Real report, cross-month window 25 Nov–2 Dec 2026 |
| `tests/fixtures/open_meteo_2026-12-17T1400.json` | Real forecast response |
| `docs/architecture.md`, `docs/data-pipeline.md`, `docs/phase1-report.md` | Documentation |

**Modified**

| File | Change |
|---|---|
| `app/feeds.py` | Rewritten adapters: all shelters, 14-night window via the date form, strict validation, totals cross-checks, Open-Meteo current and night window, refresh with retry, freshness |
| `app/service.py` | Connection-closing fix; public records (`get_public`/`put_public`) for SQLite and DynamoDB; `sync()` writes public records only; `public_view()`; legacy `feeds` cleanup; Lambda `{"public": true}` event |
| `app/plan.py` | Removed public context from `initial()` and `view()` (6 insertions, 8 deletions). Ledger and planner unchanged |
| `run.py` | `/api/public`, new static files, `--db`, `--check-sources`, 5-minute due-check loop |
| `web/index.html`, `web/style.css`, `web/app.js` | New shell, design system and monitoring views |
| `tests/test_live.py` | Two assertions updated for the intentional contract change: the board no longer has a `feeds` key and `view()` no longer returns `fresh`. Both are replaced by stronger checks that public data is absent from the board and unavailable when not retrieved |
| `README.md` | Rewritten around the new dashboard; operational and AWS guidance kept |

Not changed: `template.yaml`, `requirements-aws.txt`, `.gitignore`, `prompts/`, `WarmLink_Claude_Prompts.md`.

## Real data retrieved (17 December 2026)

| Source | Result |
|---|---|
| DUSIB report, retrieved 14:23 IST | 382 shelters; nights 3–16 Dec; latest night **16 Dec**; 240 reported, 46 missing the latest night, 96 with no report in 14 nights; reported attendance 5,831; listed capacity 20,940. All four cross-checks passed. The page also answered a cross-month request (25 Nov–2 Dec). |
| Follow-up result | 24 contact first, 39 follow up, 43 tagged "confirm missing report". 19 shelters reported above listed capacity. One shelter (NS 831) lists capacity 0 and is flagged as such. |
| Guide reference case | NS 002 Roshanara Road: 37 on 16 Dec vs median 35 (9–15 Dec), +2. Matches the build guide. |
| Open-Meteo, retrieved 14:23 IST | Grid cell 28.6467, 77.1722 (227 m). Now (14:15): 18.6 °C, feels like 17.2 °C. Night 17–18 Dec: air low 9.4 °C, apparent low 7.8 °C at 06:00. |
| Personal data scan | No phone-number or email patterns found in the DUSIB page. |

## Tests

| Run | Result |
|---|---|
| Baseline, before any edit: `py -3.12 -m unittest discover -s tests -v` | **4 ran, 4 errors.** The assertions passed, but every test errored in teardown with `PermissionError [WinError 32]` because of unclosed SQLite connections |
| Final, same command | **36 ran: 34 passed, 2 skipped** (the opt-in live tests), 0 failed |
| Opt-in live: `WARMLINK_LIVE=1`, `tests.test_sources_live` | **2 passed** against the real DUSIB and Open-Meteo endpoints |
| `py -3.12 run.py --check-sources` | Both sources OK; output above |
| `py_compile` of all Python files | OK |

One test failed during development and was fixed in the test, not the code: a structural mutation targeted the first `<td>37</td>` in the page, which is a Day cell the adapter correctly ignores. It now targets NS 002's latest Night cell.

**Isolation evidence.** After a successful refresh, after a failed refresh, and after a Lambda `{"public": true}` call, the board equals the empty initial board (version 0, no hubs, sites, rides or trips; supply, need and suggestion `None`). These are covered by the `Isolation` tests.

## Browser checks

Run in headless Google Chrome through the DevTools protocol, against a server on a scratch database. The team's `live-counts.sqlite` was never created or opened.

| Check | Result |
|---|---|
| True 390 × 844 mobile emulation, all five views plus a shelter detail | `scrollWidth = innerWidth = 390`, no element past the viewport |
| 1440 × 900 desktop: Overview, Shelters, Stock & dispatch | No horizontal overflow |
| Menu drawer at 390 px | Opens (`aria-expanded=true`) and closes after a nav click |
| Search "AIIMS" | 25 rows; focus stays in the search box |
| Status filter "Missing latest report" | 46 rows |
| Overview "All 46" button | Routes to Shelters with the Missing filter set |
| Board poll during typing (waited 16 s) | Search box kept focus and value |
| Record count form | Opens with name, quantity, valid-until, team code and attestation. **Not saved:** no invented count was entered |
| Chart keyboard access | Arrow keys move the crosshair; tooltip shows night, attendance, median and capacity |
| Unavailable state (`--no-feeds`, empty database) | Both sources "Not retrieved"; stock "Unreported"; no numbers shown |
| Server error (`/api/public` blocked) | "Cannot reach the WarmLink server" and a "Server unreachable" chip |
| Console errors or exceptions | None captured |

Problems found during these checks and fixed: the mobile menu buttons showed on desktop (CSS specificity); implicit grid tracks let long content widen cards; the shelter detail dialog stayed open after a route change and trapped focus; the median and capacity labels overlapped when equal. One apparent mobile overflow turned out to be the headless browser's minimum window width, which true device emulation confirmed.

## Not verified, and remaining limitations

- **AWS path not exercised.** The SAM CLI is not installed, so `sam validate --lint` and `sam build` were not run. DynamoDB Local was not running, so `DynamoStore.get_public`/`put_public` were not executed. No deployment was made. This is Phase 5 work.
- **Operational lifecycle with real records** (count → request → route → reserve → pickup → receipt) was not exercised, because no authorised field records exist. Only the empty-board and validation paths are tested, as before.
- **Physical phone hardware** was not used; layouts were checked with device emulation at 390 px.
- **DUSIB reporting gaps are real.** About 37% of listed shelters had no report for 16 Dec. The dashboard shows them as missing; it cannot tell a closed shelter from a late report.
- **DUSIB may revise figures.** Each refresh replaces the 14-night window with the publisher's current values; earlier versions are not archived.
- **The forecast is one city point.** It does not rank shelters and is not shelter-specific.
- **Thresholds are judgement calls** (2 people / 5% and 5 people / 20%). They are published in the interface and in `monitoring.RULES` so the team can tune them openly.
- **Only Delhi** is covered.
- **No authentication.** Team codes are self-reported. Use the app only on a trusted workstation with trusted operators.

## Windows commands

From the folder that contains `run.py`:

```powershell
# Run the app (opens http://127.0.0.1:8765/)
py -3.12 run.py --open

# Run without contacting public sources
py -3.12 run.py --no-feeds --open

# Check both live public sources once (stores nothing)
py -3.12 run.py --check-sources

# Offline test suite
py -3.12 -m unittest discover -s tests -v

# Live-endpoint tests (opt-in)
$env:WARMLINK_LIVE="1"; py -3.12 -m unittest tests.test_sources_live -v; Remove-Item Env:WARMLINK_LIVE
```

`python` can replace `py -3.12` where `python` on the PATH is Python 3.12. On the development machine `python` resolved to a broken virtual-environment shim, so `py -3.12` was used throughout.

Phase 1 stops here for review. Phase 2 (four task-focused dashboards) has not been started.
