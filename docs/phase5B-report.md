# Phase 5B report: intelligent routing, geographical optimisation, volunteer matching and what-if simulation

Completed 18 December 2026. Local only: nothing was deployed, pushed or sent anywhere.

**Actual road-network routing was not executed.** No routing engine is installed. Demo Mode uses estimated routing (straight-line distance × 1.35 at configured speeds) and Live Mode shows straight-line distance with travel time marked unverified.

## Delivered

| Area | Result |
|---|---|
| Routing providers | Simulation model, straight-line, loopback-only OSRM client, inert Amazon Location placeholder. [routing-engine.md](routing-engine.md) |
| Journey model | D1, D2, T1 to T5, opening hours including across midnight, deadlines, shift end, margin. [travel-time-model.md](travel-time-model.md) |
| Eligibility | Feasible / needs verification / rejected, with structured reasons. [volunteer-matching.md](volunteer-matching.md) |
| Optimisation | Exact lexicographic allocation with per-objective solver status; geographical criticality; classified backups. [geographical-optimisation.md](geographical-optimisation.md) |
| Route Intelligence | New Duty Officer page: metrics, filters, map, recommendation table, rejection reasons, solver status, criticality, method comparison |
| What-If Simulator | New Duty Officer page: seven scenarios, before/after with maps, read-only. [what-if-simulator.md](what-if-simulator.md) |
| Volunteer experience | Estimates and explanations on pickup cards; route map and six-step timeline on the active delivery |
| Demonstration | Scenarios K to R; five showcase volunteer states; 13-step [walkthrough](demo-walkthrough.md) |

## Phase 5A audit items

| | Finding | Fix |
|---|---|---|
| A | Two dashboards showed 1,563 and 1,301 as "demand" | One ledger (`operations.demand_ledger`) feeds every screen: total outstanding = committed + remaining unallocated. Loads on their way back to a supplier are reported separately |
| B | Volunteer counts differed between screens | One definition (`operations.volunteer_counts`) with a partition of the register; the operations map explains each count and who is missing from the map |
| C | Explanation mentioned capacity limits when every pickup was covered | The limiting text is derived from the solved result |
| D | Backup explanations were generic, and a timeout could read as "no backup" | Five classes with the actual reason; "none" only after every candidate is ruled out |
| E | No convenient demo volunteers for each state | Five showcase volunteers chosen by computed state, listed in Demonstration Control |
| F | Cached or expired public data could look live | Badges derive from freshness: Cached, Expired, Offline |
| G | Duty Officers saw "Claim pickup" | Officers cannot claim. A separate `assign` command needs a reason and is recorded under their code |
| H | Equally critical volunteers were shown as ranked | Competition ranking with ties marked |

## Verification, reported separately

| Kind | What ran | Result |
|---|---|---|
| Mathematical | Unit tests of distance, timing, eligibility, solver (including 700 instances against exhaustive search), criticality (120 instances against exhaustive search), backups, simulator | Pass |
| Simulated operations | Scenarios K to R, claims, duplicate claims, idempotent replay, officer assignment, claim-time check, HTTP permissions, live/demo isolation, on temporary demonstration folders | Pass |
| Whole unit suite | 563 tests, Phases 1 to 5B | **540 passed, 23 skipped, 0 failed** |
| Browser, Phase 5B | `tools/browser_routes.py`: three roles, 390 / 768 / 1024 / 1440 / 1920 px, simulated data | 108 checks passed |
| Browser, existing | `tools/browser_check.py` and `tools/browser_demo.py` | 481 and 77 checks passed |
| Demonstration data | `tools/validate_demo.py` | 21 of 21 checks passed |
| Real public data | Shelters being routed to keep their real DUSIB codes (recorded fixture) | Pass. Live endpoints were not re-fetched in this phase |
| Real operational | Road-network routing; estimated times against timed deliveries; an authorised real delivery end to end | **Pending.** Three skipped tests; not counted as passed |

The 23 skipped tests are those three plus 20 pending or opt-in tests from earlier phases.

Some existing unit tests (Phases 2, 4 and 5A) and four existing browser tools had assertions updated, because this phase intentionally changed what they check: two new navigation items, one new demand metric, one renamed Command Centre label, eight new scenarios, tied criticality ranks and the new backup classes.

## Performance

At 25 pickups and 42 volunteers: plan proven in under 0.01 s, criticality for every volunteer in 0.04 s, backups for every assigned pickup in 0.54 s. At 100 pickups the plan is still proven (0.04 s median) and criticality takes 3.3 s; backups for every pickup at once exceed the 8 s budget from about 50 pickups. Full tables: [algorithm-comparison.md](algorithm-comparison.md).

## Screenshots

`UI_Audit_V5_Screenshots/` and `UI_Audit_V5.zip`: 22 desktop and 24 mobile images, Demo Mode banner in each. Screen 24 was captured with the solver deliberately limited to one search node; the folder's README says so.

## Limitations

1. No road-network routing. Estimated times ignore traffic, one-way streets and river crossings, and have not been compared with a single real journey.
2. In Live Mode, without a routing engine, no delivery can be proved feasible, so Route Intelligence offers distances and reasons but no geographical plan.
3. An officer's `assign` is not subject to the journey check. It is the manual path, and relies on the officer's judgement.
4. The plan gives each volunteer at most one delivery. There is no multi-stop routing.
5. Backup resilience is a tie-break proxy. On small instances WarmLink can leave fewer free backups than a naive method.
6. Allocation Optimisation and Backup Recommendations still use the Phase 4 time-window model, so their totals can exceed Route Intelligence's. Route Intelligence shows both.
7. Rounded distances shown to volunteers reduce, but do not eliminate, what can be inferred about a hidden collection point by repeatedly changing one's own starting location.
8. The claim-time journey check runs immediately before the atomic claim, not inside it. A location or closure changed in that interval is not seen.

## Readiness for Phase 5C (not started)

* The provider interface is the integration point for Amazon Location Service; `AmazonLocationProvider` is a stub with no SDK, credentials or network code.
* `/api/routes/*` is served by the local server only. The Lambda relay answers `501 unsupported` for it; exposing these endpoints in the cloud needs the same session and role checks plus storage for locations.
* Before real volunteers use it: verify a routing provider against timed journeys, decide a retention period for shift locations in cloud storage, and review limitation 7.
