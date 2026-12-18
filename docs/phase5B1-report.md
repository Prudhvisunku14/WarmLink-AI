# Phase 5B.1 report: advanced routing, algorithm optimisation, dynamic reallocation and predictive demand intelligence

Completed 18 December 2026. Built and verified locally; published to GitHub afterwards as the `v1.0.0-demo` release at the owner's request. Nothing was deployed or created in AWS; no paid API was activated; no external notification was sent; no live database was modified or opened.

Written for: the Winter Hacks team and judges. It says what was built, what was measured, and what was not done, in that order of importance. Every number comes from a tool run on this machine (cited), not from memory.

## Headline

* **Road routing now exists and is local.** A road graph built from OpenStreetMap (your own download, 26 MB, not in Git) routes six traveller profiles. Distances match an independent OSRM engine (median ratio 1.01 over 200 random Delhi pairs). **Durations are estimates, about 1.8 times OSRM's, and are not live traffic.**
* **Backups are no longer the bottleneck.** For every planned pickup, the backup analysis went from 0.65–0.98 s (25 pickups), 9.4–17.2 s (50) and more than 20 s unfinished (100) to 0.004–0.009 s, 0.023–0.026 s and 0.14–0.19 s, with identical results wherever the old code finished. The targets (<1 s, <3 s, <5 s) are met.
* **The allocation itself is not better and its first solve is slower.** Phase 5B was already exact. 5B and 5B.1 place the same blankets on every frozen snapshot, and the 5B.1 first solve is up to about 2.7 times slower (at most 0.12 s). Nothing in this report claims otherwise.
* **No forecasting model was built.** The audit shows the data cannot support a validated one; the existing seven-night median rule is the best baseline.
* **Not done:** live traffic (no authorised provider), foot and bicycle OSRM engines, goods-vehicle legal restrictions, anything in AWS.

## Feature status

| Feature | Status | Evidence |
|---|---|---|
| Road graph routing (car, van, two-wheeler, auto-rickshaw, bicycle, foot, heavy goods profiles) | **Implemented and verified** (distance); durations **estimated** | `tests/test_roads_traffic.py` (34, brute-force shortest paths); `tools/verify_roadgraph.py` |
| Comparison with an independent engine | **Implemented and verified** for the car profile only | 200 pairs; foot and bicycle engines **pending external dependency** (not built) |
| Local OSRM per profile (client, Docker helper) | **Implemented**; car engine run once; foot and bike **partially verified** (command generation tested with `--dry-run`) | `tests/test_osrm_profiles.py` (11) |
| Goods-vehicle legal restrictions | **Not implemented** | `docs/advanced-routing.md` |
| Live traffic | **Pending external dependency** (inert provider; none enabled) | `docs/traffic-routing.md` |
| Simulated traffic scenarios, graph-only road closure | **Implemented and verified**; always labelled simulated | `tests/test_roads_traffic.py`, `test_scenarios_s_to_z.py`, browser_phase5b1 |
| Unified allocation engine, five labelled metrics, per-pickup exclusion reasons | **Implemented and verified** | `tests/test_phase5b1.py`, browser_phase5b1 (same five figures on every officer page) |
| Background backups and criticality with statuses | **Implemented and verified** | `tests/test_phase5b1.py`, benchmarks |
| Manual assignment validation (shared eligibility, atomic, audited override) | **Implemented and verified** | `tests/test_multistop.py`, `test_phase5b.py`, `test_phase55a.py` |
| Multi-stop trips (heuristic grouping, exact order up to six stops) | **Implemented and verified**; optimality **not claimed** | `tests/test_multistop.py` (41) |
| Dynamic reallocation (derived, debounced, Review/Approve/Reject) | **Implemented and verified** | `tests/test_reallocation.py` (23), browser_phase5b1 |
| Privacy hardening (distance bands, update limit, shift-end expiry) | **Implemented and verified** | `tests/test_privacy_5b1.py` (22) |
| Demonstration scenarios S to Z | **Implemented and verified** (engine results, not hardcoded). Scenario Z on the real road graph: **verified manually**, not in the automated suite | `tests/test_scenarios_s_to_z.py` (11) |
| Predictive demand audit | **Implemented and verified** (baselines, rolling origin, leakage guard) | `tests/test_forecast_audit.py` (19) |
| Forecast model and panel | **Not implemented**, on purpose: insufficient data | `docs/predictive-demand.md` |
| Phase 5B vs 5B.1 benchmark | **Implemented and verified**; simulated operations | `tools/benchmark_5b1.py` |
| Repository readiness | **Implemented and verified** (clean-copy start test) | `tests/test_repository_ready.py` (14) |
| Estimate-based Demo Mode travel times | **Estimated or simulated** | labelled on every screen |
| GitHub publication | Done afterwards, at the owner's request (tag `v1.0.0-demo`); see the repository | |
| AWS deployment | **Not done**, as instructed | |

## What was built

**Routing.** `app/osmpbf.py`, `roadbuild.py` and `roadgraph.py` read an OpenStreetMap extract (own protobuf reader, standard library only), build a compact graph and answer shortest-path queries with per-profile access rules and speeds, snapping to the nearest road node (0.75 m node tolerance), caching of legs and closures. `route_provider.py` chooses between the graph, a loopback-only OSRM engine per profile, and the labelled estimate; a profile with no engine is "unavailable", never silently substituted, and a straight line is never shown as a verified road route. `tools/setup_road_network.py` asks before downloading a 38 MB public extract (no WarmLink data is sent) and builds the graph in about a minute. Map data (c) OpenStreetMap contributors, ODbL, credited on the map legend.

**Allocation.** `allocation.py` builds one canonical snapshot (the five labelled metrics, why the capacity-only figure exceeds the geographic one, exclusion reasons per pickup, arithmetic consistency checks). Every officer screen reads it. `eligibility.py` is one function used by the optimiser, volunteer claims, officer assignments and journey commands.

**Algorithms.** The optimiser is unchanged in what it optimises (lexicographic exact: blankets, coverage, then distance and time; Hungarian and branch and bound). New: `sensitivity.py` answers criticality and backup questions by one alternating-path search instead of a full solve whenever stock and demand are not short, falling back to the full solver otherwise; a warm-start memo shares the weights and optimal state; `analysis.py` runs follow-ups in the background per frozen snapshot with statuses (pending, calculating, completed, partial, timed out, stale, failed). Multi-stop planning (`multistop.py`) groups pickups by collection point, finds the exact best order up to six stops, and improves groups with insertion and exchange moves, never worse in blankets than the single plan and never violating a constraint.

**Reallocation, traffic, privacy.** `reallocation.py` compares the current plan with a reference and proposes changes; Approve and Reject record an audited decision, and nothing confirmed or collected moves unless an officer uses the Reallocate command. `traffic.py` holds the inert live provider, morning, evening and heavy-congestion multipliers by road class, and graph-only closures. Volunteers see distance bands, not distances; location updates are limited to six an hour; a position expires at the shift's end and is deleted.

**A fix found while capturing screenshots.** With the road graph loaded, a freshly started server was twice unreachable for a browser's first page load (`ERR_CONNECTION_REFUSED` on the module files): the listen backlog was Python's default of 5 and a background route calculation held the interpreter while the browser opened dozens of connections. `run.py` now uses a backlog of 128. The server had not crashed; the connections were refused. This is a robustness fix, not a feature.

## Road-routing verification status

| Check | Result |
|---|---|
| Shortest path equals brute force over all simple paths (synthetic city; car, two-wheeler, bicycle, foot) | passed (34 tests) |
| Road length never below straight line | 0 violations in 200 pairs |
| Road length over straight line | median 1.46 (10th to 90th percentile 1.26 to 1.85) |
| Graph distance over OSRM car distance, 200 pairs, all routed by both | median 1.012, 10th percentile 0.953, 90th percentile 1.203 |
| Graph minutes over OSRM minutes | median 1.83 (1.64 to 2.11): **durations are about 1.8 times OSRM's and are not a measurement of traffic** |
| Bicycle distance over car distance (first 60 pairs, 59 routed) | median 0.93 |
| Scenario Z on the real road graph (manual script) | a 5-segment closure changed the route from 4.66 km / 35 min to 5.45 km / 39 min; clearing the closure restored 4.66 km / 35 min |
| Foot and bicycle against an independent engine | **not done**: engines not built |

## Backup performance, before and after

Dense simulated instances (about 1.6 volunteers per pickup), three instances per size, Phase 5B stopped at 20 s (`tools/benchmark_5b1.py --dense 25,50,100 --seeds 3 --cap 20`, [raw table](benchmark-5b1-dense.md)):

| Pickups | Backups, Phase 5B | Backups, Phase 5B.1 | Criticality, Phase 5B | Criticality, Phase 5B.1 | Target |
|---:|---|---|---|---|---|
| 25 | 0.65–0.98 s | 0.004–0.009 s | 0.053–0.072 s | 0.007–0.008 s | backups under 1 s |
| 50 | 9.4–17.2 s | 0.023–0.026 s | 0.37–0.73 s | 0.027–0.033 s | under 3 s |
| 100 | more than 20 s, unfinished (9 to 12 of 100 done) | 0.14–0.19 s | 3.0–5.3 s | 0.09–0.15 s | under 5 s |

Plan value, criticality and backups are identical wherever 5B finished, and every 5B.1 result is exact. The page shows the primary plan first and the analysis status separately.

## Unified allocation consistency

Route Intelligence, Allocation Optimisation, the Command Centre, Operations Analytics and What-If each show the allocation strip; `tools/browser_phase5b1.py` asserts all of them show the same five labelled figures at the same time. The strip states why the capacity-only figure is larger than the geographic one (for example, pickups with no volunteer able to finish before the deadline, or contested volunteers). The text is produced from the snapshot, not typed.

## Multi-stop, reallocation, traffic

See [multi-stop optimisation](multi-stop-optimisation.md), [dynamic reallocation](dynamic-reallocation.md) and [traffic routing](traffic-routing.md). In short: one active trip per volunteer; collection before delivery; capacity and deadlines enforced; no duplicate reservations; one receipt per delivery; partial receipts, cancellation and returns recorded; collected goods never redistributed automatically. Reallocation proposals are derived and debounced about two seconds; stale proposals are refused (409). **Traffic data source:** none for live traffic. Scenarios are documented multipliers on estimated durations (morning 1.5/1.35/1.1, evening 1.7/1.45/1.15, heavy 2.4/2.0/1.4 for arterial, collector and local roads), and are labelled simulated everywhere. A closure is available only on a road graph.

## Predictive validation

[Predictive demand](predictive-demand.md): 382 real shelters over 22 recorded nights; 48.1 % of shelter-nights unreported. Rolling-origin, one night ahead, 2,616 scored pairs: seven-night median MAE 0.981, RMSE 2.346, WAPE 3.7 %, against previous-night 1.214 / 6.368 / 4.6 % and seasonal naive 1.558 / 6.725 / 5.9 %. Only one night of matching weather exists locally (at least 30 needed). **Decision: no model, no panel.**

## Security improvements

Coarse distance bands before a claim (exact distance never sent to a volunteer for pickups they have not claimed); six location updates an hour per volunteer with a counter that stores no position; a volunteer position deleted after shift end; no location history; officer manual verification only with a confirmation tick, a written reason and an audit entry; traffic scenarios Demo only (403 in Live); new audit actions `traffic_scenario`, `reallocation_approved`, `reallocation_rejected`, `manual_verification`; the `.env` loader reads only `WARMLINK_*` names and never overrides the shell; no secrets in the repository (scanned by a test). Roles, ownership, sessions, CSRF, atomic claims, idempotency and Live/Demo separation are unchanged and re-tested.

## Benchmark tables

Phase 5B and 5B.1 on identical frozen snapshots, demonstration world (simulated; real shelter list), estimate provider. Full tables at 5, 10, 15, 20, 25, 50 and 100 pickups, with the road-graph provider, are in [benchmark-5b1.md](benchmark-5b1.md). Extract:

| Pickups | Method | Blankets | Trips | km | Utilisation | Median ms | Optimality |
|---:|---|---:|---:|---:|---:|---:|---|
| 25 | First eligible | 191 | 10 | 172.6 | 57 % | 0.13 | heuristic |
| 25 | Nearest feasible | 215 | 10 | 115.5 | 64 % | 0.15 | heuristic |
| 25 | Phase 5B | 280 | 10 | 130.3 | 83 % | 0.97 | proven |
| 25 | Phase 5B.1 | 280 | 10 | 130.3 | 83 % | 1.08 | proven |
| 25 | 5B.1 + multi-stop | 290 | 9 | 123.7 | 91 % | 11.4 | heuristic |
| 100 | Phase 5B | 305 | 14 | 164.5 | 84 % | 5.23 | proven |
| 100 | Phase 5B.1 | 305 | 14 | 164.5 | 84 % | 6.23 | proven |
| 100 | 5B.1 + multi-stop | 333 | 14 | 199.6 | 92 % | 33.4 | heuristic |

At 5 and 10 pickups the plan was also compared with an exhaustive search and both versions match it. Road-graph first matrix build: 5.8 s (5 pickups) to 21.9 s (100), cached repeats 0.01–0.22 s; this runs in the background. Multi-stop planning on the road graph includes computing its legs the first time: mean 5.2 s but median 24 ms, worst 15.6 s at 100 pickups (raw table). The 100-pickup rows include 33 synthetic top-ups (marked in the raw file).

## Test evidence

Reported separately; a skipped test is not a pass.

| Check | Result |
|---|---|
| Unit suite, `py -3.12 -X utf8 -B -m unittest discover -s tests -t .` (final run, 6 minutes) | **760 run: 737 passed, 0 failed, 23 skipped.** Phase 5B baseline was 563 run (540 passed, 23 skipped); 197 tests are new |
| New unit modules | `test_phase5b1` 22, `test_multistop` 41, `test_reallocation` 23, `test_roads_traffic` 34, `test_scenarios_s_to_z` 11, `test_privacy_5b1` 22, `test_forecast_audit` 19, `test_osrm_profiles` 11, `test_repository_ready` 14 |
| `tools/browser_check.py` (four widths, three roles) | 481 passed, 0 failed |
| `tools/browser_routes.py` (five widths 390/768/1024/1440/1920, scenarios A to Z) | 108 of 108 passed |
| `tools/browser_demo.py` | 77 passed, 0 failed |
| `tools/browser_phase5b1.py` | 148 of 148 passed |
| `tools/validate_demo.py` | 21 of 21 passed |
| `tools/verify_roadgraph.py` against a local OSRM car engine | compared, results above |
| `tools/capture_v6.py` | 51 screenshots, no overflow and no console errors |

**Skipped (23), none counted as passed:** the Phase 3, 4, 4.5, 5.5A, 5.5B and 5B business scenarios that need authorised operational records (**pending**); the opt-in live-internet tests (`WARMLINK_LIVE=1`); the opt-in browser test inside the unit suite (the browser harnesses above were run separately); the OSRM engine test that needs `WARMLINK_OSRM_URL` in the environment; the two checks that need timed real deliveries or a real routed supplier (**pending**, no authorised field data); and conditional skips that depend on the demonstration world (for example, no volunteer with an account in a given state) or on a road graph being absent.

**Problems found and fixed during verification (not hidden):**

* Three tests of the new repository check were too strict: they flagged the public GitHub address and team names in the README, and the dummy values `local`, `localonly` and `Test-only-…` used for the DynamoDB emulator and temporary test databases. They now flag machine paths and real credential shapes only; any other password-like value still fails.
* The Phase 5A test that expected 18 scenarios now expects 26.
* Tests that named one demonstration volunteer assumed that volunteer had a sign-in account. The demonstration picks showcase accounts by the machine's clock, so this held in some runs and not others (13 intermittent errors in one run). Those tests now create the account they need in the temporary demonstration, and a test that silently fell back to an officer identity now fails if no volunteer account exists.
* `tests.test_phase2.HttpFailures.test_post_guards` failed once with a Windows connection abort in the full suite and passed in 7 isolated runs and in every later full run. Not reproduced; recorded as a one-off.
* The C: drive had about 0.1 GB free (not caused by this project: Docker images and other tools), which made one full run fail with "database or disk is full". The final runs used a temporary folder on D:.
* Scenario Z on the real road graph is verified by a manual script only, not by the automated suite.

## Screenshots

`UI_Audit_V6_Screenshots/` and `UI_Audit_V6.zip` (README inside). Demonstration only; the Demo Mode banner is visible in the application screens. Contents: Command Centre and unified allocation summary, per-pickup exclusion reasons, Route Intelligence, Allocation Optimisation, backup readiness with analysis status, algorithm comparison, Demonstration Control with the simulated-traffic card, volunteer dashboard with distance bands, supplier dashboard, road-graph route and closure screens, multi-stop map and volunteer ordered stops, dynamic reallocation, heavy-congestion screens, mobile equivalents at 390 px, and a benchmark comparison rendered from the tool's output (marked as tool output, not an app screen). **No forecast screenshot: none was built.**

## Remaining limitations

The full list is [known-limitations.md](known-limitations.md). The ones that matter most: durations are estimates; live traffic is not connected; the graph covers central and south Delhi only; foot and bicycle engines and goods-vehicle restrictions are not done; allocation quality is unchanged from 5B; multi-stop is a single-collection-point heuristic; reallocation's first reference is held in memory until an officer's first decision; real operational data has never run through the system, so the Phase 3 business scenarios stay pending.

## Clean-copy verification

`tests/test_repository_ready.py` copies the project to a temporary folder using the same exclusions `.gitignore` states (databases, `demo/`, credentials, `data/`, `.env`, caches), starts Demo Mode there on a free port without a road graph, checks that the demo data and logins are generated locally and no live database file is created, and signs in as each of the three roles with the logins that copy generated. It also scans every text file for machine-specific paths and credentials (known local-emulator placeholders only are allowed) and checks `git check-ignore` for the databases, credentials, road graph and `.env`, and not for `.env.example`. Passing.

## GitHub readiness

Present: `requirements.txt` (standard library only), `requirements-dev.txt`, `.env.example` (all commented out), `.gitignore`, `.gitattributes`, `start_demo.bat`, `start_live.bat`, `setup_windows.ps1`, `start_demo.sh`, `start_live.sh`, `setup.sh`. Optional routing dependencies are separate: the road graph (`tools/setup_road_network.py`) and Docker OSRM (`tools/osrm_docker.py`). Generated screenshot sets and archives are not tracked; a curated set lives in `docs/screenshots/`. The repository was committed and pushed only after a security review and a clean-checkout run (see the release notes of `v1.0.0-demo`).

## Windows startup commands

```powershell
.\start_demo.bat                          # Demo Mode, http://localhost:8081
.\start_live.bat                          # Live Mode, http://localhost:8080 (starts empty)
py -3.12 manage.py create-officer         # first Duty Officer for Live Mode (prompts; passwords never on the command line)
py -3.12 tools\setup_road_network.py      # optional: build the road graph (asks before downloading)
py -3.12 -X utf8 run.py --demo --port 8081 --open      # the same as start_demo.bat without the script
py -3.12 -X utf8 run.py --port 8080 --open             # the same as start_live.bat without the script
```

## AWS readiness

Nothing was created, deployed or validated in AWS. `template.yaml` is unchanged from earlier phases and was not validated (SAM CLI, Java and `boto3` are not installed here). The new routing endpoints answer `501 unsupported` through the cloud relay. A deployment would need the 26 MB road graph (an S3 object or a layer) and a decision about where the background analyses run; neither was tested.
