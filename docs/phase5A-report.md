# Phase 5A report: geographical intelligence, interactive maps and realistic demonstration data

Everything marked *simulated* below comes from Demo Mode. **None of it is verification of real-world operations**, real deliveries or real impact.

## 1. What was built

* **Two separate environments.** Live Mode is unchanged. Demo Mode (`run.py --demo`) uses its own folder, databases, accounts and cookie, a persistent banner, and refuses to share a path with live storage ([demo-mode.md](demo-mode.md)).
* **Reproducible simulated operations** built through the live command path, with real DUSIB names and codes ([demo-data-generation.md](demo-data-generation.md)); `tools/seed_demo.py`, local generated accounts, `--add-account`.
* **Live Operations Map** (Leaflet vendored, provider seam, own SVG markers, clustering, layers, filters, search, details, list alternative, full screen, mobile) and a Command Centre preview ([map-architecture.md](map-architecture.md), [geographical-intelligence.md](geographical-intelligence.md)).
* **Location management** for suppliers (own collection point, area and PIN) and volunteers (shift-scoped, rounded, expiring, removable), geolocation only after an explicit press; officer verification of shelter positions.
* **Shelter geocoding pipeline** with a provider seam: local gazetteer on, Nominatim off (single officer-initiated lookups only), Amazon Location a disabled placeholder ([geocoding-pipeline.md](geocoding-pipeline.md)).
* **Operations Analytics** computed from stored records, with definitions.
* **Demonstration Control** (Demo Mode, Duty Officers): scenarios A–J, recalculation with the real optimiser, reset ([demo-scenarios.md](demo-scenarios.md)).
* **Validation, benchmark, tests, browser checks and screenshots**: `tools/validate_demo.py`, `tools/benchmark_demo.py`, `tests/test_phase5a.py`, `tools/browser_demo.py`, `tools/capture_v4.py`.

## 2. Files

**Created:** `app/geo.py`, `app/demo.py`, `app/demo_seed.py`, `app/analytics.py`; `tools/seed_demo.py`, `validate_demo.py`, `benchmark_demo.py`, `browser_demo.py`, `capture_v4.py`; `tests/test_phase5a.py`; `web/geo.css`, `web/map/{providers,markers,opsmap,preview}.js`, `web/views/{opsmap,analytics,demo}.js`, `web/portal/location.js`, `web/vendor/leaflet/` (Leaflet 1.9.4, BSD-2-Clause); the seven documents listed in the task; `UI_Audit_V4_Screenshots/` and `UI_Audit_V4.zip`.

**Modified:** `run.py` (demo wiring, `--demo*`, `--map-tiles`, CSP tile origin, geo/analytics/demo endpoints, demo cookie), `app/auth.py` (auto-rickshaw vehicle, vehicle labels and capacities), `app/demand.py` (locations table, wipe), `app/access.py` (endpoint roles), `app/plan.py` (`touch_pickup`, see 9), `web/index.html`, `web/app.js`, `web/roles.js`, `web/views/{command,demand-core}.js`, `web/portal/{supplier,volunteer}.js`, `web/site.js`, `tests/test_phase2.py` (navigation expectations), `tools/browser_check.py` and `browser_auth.py` (new routes, `--map-tiles none`), `README.md`, `.gitignore`, and `docs/architecture.md`, `api-contracts.md`, `role-permissions.md`, `database-schema.md`, `location-and-privacy.md`.

## 3. Actual demonstration record counts (default build, seed 20261217)

| Record | Count |
|---|---|
| Suppliers (collection points) | 20 (16 with stock, 4 not available) |
| Volunteers | 40 (38 with a board availability window) |
| Shelter requirements | 30 |
| Citizen reports | 15 |
| Pickups open | 15 (plus 10 claimed by the active deliveries = 25 pickup records in play) |
| Active deliveries | 10 |
| Historical deliveries | 20 (14-day history) |
| Pending supplier approvals | 5 |
| Pending verification requests | 5 |
| Map markers | 272: 182 shelters, 11 urgent verified requirements, 10 verified requirements, 5 pending, 10 active deliveries, 16 suppliers with stock, 4 not available, 24 volunteers available, 10 not available |

The specification's "25 pickup opportunities" is therefore met as 15 open + 10 claimed. A profile with 25 *open* pickups is available (`--open-pickups 25`) and is reported below as a stress case.

## 4. Real and simulated

| Real | Simulated |
|---|---|
| DUSIB shelter names, codes, capacities, 14-night occupancy history | Suppliers, stock, volunteers, vehicles, availability |
| Open-Meteo weather | Shelter requirements (shortages are hypothetical), citizen reports |
| | Pickups, deliveries, receipts, history |
| | All coordinates (locality-level points with a deterministic offset up to 650 m) |
| | Computed from the above by real code: plan, criticality, backups, analytics |

## 5. Isolation evidence

* `validate_demo.py`: 23 of 23 checks passed (run on a fresh temporary demonstration folder with `--rebuild-check`), including: live files' size and modification time unchanged by the run (`os.stat` only, never opened); live paths not inside the demonstration folder; demonstration storage inside its marked folder; **live mode accepts `live-counts.sqlite`, `auth.sqlite` and `demand.sqlite` and refuses demonstration storage**; no live-looking records in demonstration storage; no password literal in demonstration code; generated passwords appear in no source or document; two rebuilds with the same seed and time give identical records.
* `tests/test_phase5a.py`: `TestIsolation` (11 tests: the guards refuse paths in both directions, demo defaults never point at the live files, `--demo` cannot be combined with live storage options, live mode refuses demonstration storage, the live files are unchanged by the module, no password literals, generated credentials on reserved domains) and, in `TestDemoServer` / `TestScenarios`, a distinct demo session cookie, demo accounts cannot sign in to the live application, the live map endpoint has no demonstration markers, reset needs explicit confirmation and keeps accounts and real public data.
* No tool or test in this phase opened the user's `live-counts.sqlite`, `auth.sqlite` or live `demand.sqlite`; every tool and test uses a temporary folder. (The files' own timestamps in the project folder move whenever the user's live server on port 8080 refreshes public data; that server is not started or stopped by any Phase 5A tool.)
* The repository's own `demo/` folder was never created during development: every run used a temporary demonstration folder that was deleted afterwards.

## 6. Map technology and positions

* **Leaflet 1.9.4**, vendored with verified integrity hashes; our own inline-SVG markers (shape and glyph differ by kind; simulated = dashed ring and "S" badge); own grid clustering; no marker PNGs.
* **Tiles:** OpenStreetMap standard tiles, requested by the visitor's browser (attribution shown, no bulk download or pre-fetch, origin-only referrer), allowed in the Content-Security-Policy only when selected. `--map-tiles none` makes no outside request and draws a plain gridded background with locality labels. Amazon Location Service is a disabled placeholder for Phase 5B. The OSM public tile servers are for light use: **not a production tile service**.
* **Positions:** 0 verified, 0 candidate; all 272 markers are `simulated`. The gazetteer has 28 hand-entered locality centres, possibly 1–3 km from the true place; no shelter, supplier or volunteer entrance is claimed. 182 of the 382 listed DUSIB shelters matched a gazetteer locality; the rest have no position and are not drawn. Real shelter positions would require officer verification (the API exists, 5.5B coordinates).
* Automated runs used `--map-tiles none`. One earlier `browser_check` run, made before that option was added to the tool, loaded a few real OpenStreetMap tiles from headless Chrome; it was not repeated.
* Map payload: 272 markers, 156 KB, about 13 ms to build. First render of the full map in headless Chrome (tiles off): 3.1 s from navigation to markers drawn (browser check prints the figure; limit 5 s).

## 6a. Geocoding

No external geocoder was called at any point. The local gazetteer is the only enabled provider. Nominatim is disabled by default (`WARMLINK_GEOCODER=nominatim` to enable; 1 request per second, 25 per process, officer-initiated single lookups only). Batch processing uses local providers only.

## 7. Optimiser performance on the demonstration data

Unchanged limits: 300 000 nodes, 1.5 s per solve, 8.0 s analysis budget (not raised). Measured once per profile on the development machine (`tools/benchmark_demo.py`; timings vary between runs by a large factor, as in [optimisation-performance.md](optimisation-performance.md)). All inputs are simulated; this measures the software, not any real operation.

| Open pickups (+10 claimed) | Baseline allocation | Volunteer criticality | Backup analysis (full) | Proven | Bounded or incomplete | Severities / backups |
|---|---|---|---|---|---|---|
| 12 | 0.001 s, optimal, 273 blankets | 12 solves, 0.008 s, 12 proven | 4.09 s, 79 solves, exact | baseline, 12/12 criticality, analysis | none | ok 11, watch 1 / covered 11, coverage-only 1 |
| **15 (default)** | 0.001 s, optimal, 373 blankets | 15 solves, 0.044 s, 15 proven | **8.01 s**, 95 solves, exact (at the 8-second edge; no budget-exhaustion flag) | baseline, 15/15 criticality, analysis | none | watch 1, high 13, critical 1 / coverage-only 13, none 2 |
| 20 | 0.198 s, optimal, 430 blankets | 15 solves, 3.71 s, 15/15 proven | 8.02 s, exact; 5 pickups unassigned | baseline, criticality, analysis | none | watch 1, high 9, critical 5, unassigned 5 |
| 25 (stress) | 1.513 s, **feasible, not proven** | 22.7 s, **0/15 proven** | 8.02 s, **bounded** (F between 435 and 484), budget exhausted | none | all | all 15 critical, 10 unassigned |

* Dashboard loading is not blocked: the Command Centre computes analysis from a cache and cards fill in afterwards; Demonstration Control runs the optimiser only when asked.
* Exact, feasible and unavailable results stay distinct in every screen and message. The default demonstration is fully proven but its backup analysis is close to the 8 s budget: on a slower machine it may be reported as bounded. The map and analytics payloads take about 13 ms each and do not depend on the optimiser.
* Conclusion: the optimiser handles the realistic default network exactly, but it does not scale to 25 interacting open pickups. That remains the known limitation from Phase 4.5; this phase did not change the solver.

## 8. Tests

Run on 18 December 2026 (development machine, Windows, Python 3.12):

| Suite | Result |
|---|---|
| Unit and integration (`tests.test_public … test_phase5a`) | **400 run, 380 passed, 0 failed, 20 skipped** (about 118 s). The 20 skipped are the pre-existing "pending authorised records" tests; skipped is not passed |
| `tools/browser_check.py` (4 widths, all roles, `--map-tiles none`) | **481 passed, 0 failed** (469 baseline + 12 new route checks) |
| `tools/browser_demo.py` (Demo Mode UI) | **77 passed, 0 failed** |
| `tools/validate_demo.py --rebuild-check` | **23 of 23** |
| `tools/capture_v4.py` | 72 screenshots, no problems reported |

Baseline for comparison: 284 tests (264 passed, 20 skipped), 469 browser checks. The 116 new tests all pass; no earlier test changed outcome (one assertion in `test_phase2.NavigationWiring` was updated for the new navigation entries).

### Classification (a pass means what its group says, nothing more)

| Group | Tests | What a pass shows |
|---|---|---|
| 1. Mathematical algorithm | `TestAlgorithms` (11) plus the earlier optimiser suites | The real solver respects capacity, eligibility, stock and demand, withdrawal effects and backup logic on a synthetic instance. Says nothing about real shortages |
| 2. Simulated operational | The other 100 tests of `test_phase5a.py` (isolation, seeding, coordinates, locations, map payload, scenarios and lifecycle, demo server and permissions, front-end assets, empty live board) and `browser_demo.py` | The simulation and the software are internally consistent. **Not** evidence that any real delivery, supplier or volunteer works |
| 3. Real public source | `TestRealPublicData` (5), earlier fixture tests built on recorded 17 December 2026 DUSIB and Open-Meteo responses | Demonstration shelters keep real DUSIB names and codes; parsing of the recorded real responses |
| 4. Authorised real operational | none new; 20 earlier tests remain skipped | Nothing: no authorised real operational record exists, so no real-world verification was performed |

Coverage added in this phase: demo isolation, seeding and rerun safety, reset, role permissions, location permissions and ownership, map filters and marker visibility, coordinate validation, inventory consistency, driver eligibility, critical-volunteer withdrawal, backup recommendation, a complete simulated delivery lifecycle, partial receipts, duplicate protection, and live/demo separation.

## 9. Defects found and fixed (disclosed)

1. **`plan.touch_pickup` (pre-existing, Phase 4.5/5.5A).** A pickup reaching a terminal status kept stale `assigned`, `delivery`, `reserved_at` and `expires` fields. Found while simulating the lifecycle; terminal statuses now clear them. The invariants and earlier tests still pass.
2. **Scenario B** added only one requirement because its stop condition was inverted; it now adds requirements until verified demand exceeds supply.
3. **Analytics on an empty live board** failed with HTTP 502 (`None + None`); utilisation is now `null` and the page says no count has been recorded.
4. Browser-run findings fixed: full-screen fallback never exited; a legend CSS rule wrapped text; an invalid background shorthand.

## 10. Limitations

* Everything operational in Demo Mode is simulated; coordinates are approximate and hand-made (28 localities). No shelter position is verified. 200 of 382 shelters have no position on the map.
* Distance is straight-line and advisory; travel feasibility is "unverified". There are no routes on roads.
* The default OpenStreetMap tile use is acceptable for a demonstration, not for production; offline use needs `--map-tiles none`.
* The default demonstration's backup analysis uses essentially all of its 8-second budget; the 25-open-pickup stress profile is bounded, not proven.
* Demo accounts are local, with generated passwords in a local file; authentication is still the basic local provider (no multi-factor, no email), as in Phase 5.5A.
* Geolocation depends on the browser; a denied permission falls back to a map pin or typed coordinates.
* Charts built from simulated records are labelled as such; the 14-day history is generated, not observed.
* Live Mode has still never been exercised with real stock: Group 4 is empty.

## 11. Screenshots

`UI_Audit_V4_Screenshots/` (72 images, desktop 1440 px and mobile 390 px, Demo Mode banner visible in each) and `UI_Audit_V4.zip` (about 9.6 MB). The 20 requested screens are numbered 1–20 in the file names (long pages are split into `-partNofM`); mobile adds numbered navigation drawers (21, 22). Screen 14 shows scenario D after pressing Load. Maps in the screenshots use the no-tiles background. Passwords are generated for the run and never displayed.

## 12. Readiness for Phase 5B

Ready: a provider seam for tiles and geocoding (Amazon Location slots in without client changes), a stored location model with provenance, separated storage, an environment switch, and deterministic simulation. Not done and left for Phase 5B or later: an AWS deployment, a licensed tile and geocoding provider, officer-verified shelter coordinates, field data for real routes and travel times, a faster or decomposed solver for large interacting pickup networks, and authorised real records to replace the pending Group 4 tests. Nothing was deployed, pushed or created in AWS, and no paid service was enabled.

## 13. Startup commands (Windows PowerShell)

```powershell
py -3.12 run.py --port 8080 --open                                   # Live Mode
py -3.12 run.py --demo --port 8081 --open                            # Demo Mode (builds on first start)
py -3.12 run.py --demo --offline --map-tiles none --port 8081 --open # Demo Mode, no outside requests
py -3.12 tools\seed_demo.py --add-account                            # add one local demonstration account
py -3.12 tools\validate_demo.py --rebuild-check                      # validate the demonstration and the isolation
py -3.12 tools\benchmark_demo.py                                     # time the optimiser on the demonstration
```
