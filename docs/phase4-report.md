# Phase 4 report: volunteer criticality and backup optimisation

Team BOOMERS · AWS Winter Hacks 2026 · 17 December 2026

Phase 4 adds one read-only derived analysis, **"Which pickup needs a backup?"**, to the Command Centre. It never writes to the board, and nothing is assigned, cancelled or redirected. No operational data was invented, `live-counts.sqlite` was never opened, nothing was pushed or deployed, and Phase 5 was not started.

Design: [optimisation model](optimisation-model.md) · [volunteer criticality](volunteer-criticality.md) · [backup recommendation](backup-recommendation.md) · [architecture](architecture.md).

## 1. Features

- Exact optimisation of indivisible shared pickups (binary assignment), sharing one stock-and-demand pool with the legacy route planner, so a blanket is never counted twice. `plan.allocation` (max-flow) is reused unchanged.
- `F`, volunteer criticality (`F − F_without_v`), ranking, worst remaining capacity, blankets at risk.
- Backup recommendation per assigned pickup: forced-cover re-optimisation, five verification checks, displaced pickups, and the distinction between preserving total capacity and preserving coverage of the same pickup.
- Explainability: reasons, records used, limiting constraint, what-if, suggested action, "Derived analysis" label.
- Honest solver status: proven optimum or "Feasible, not proven optimal".
- Missing-information checklist. Unknown figures are never zero.
- Digest-keyed cache, invalidated by any relevant record, deadline or revision change.
- `GET /api/analysis` (and Lambda `{"analysis": true}`), strictly read-only.
- Panel with criticality bars, current-versus-remaining comparison, assignment table, coverage badges, freshness and evaluation time. Responsive at 390, 768, 1024 and 1440 px.

## 2. Files

Created: `app/optimise.py`, `web/views/backup.js`, `tests/test_phase4.py`, `tools/benchmark_optimiser.py`, `docs/optimisation-model.md`, `docs/volunteer-criticality.md`, `docs/backup-recommendation.md`, `docs/phase4-report.md`.

Modified: `app/service.py` (`analysis_view`, Lambda event), `run.py` (GET `/api/analysis`), `web/api.js`, `web/store.js`, `web/app.js`, `web/views/command.js`, `web/style.css`, `tools/browser_check.py` (+16 checks), `tools/verify_authorised.py` (scenario S), `README.md`, `docs/architecture.md`, `docs/api-contracts.md`. No database or template change.

## 3. Mathematical formulation

See [optimisation-model.md](optimisation-model.md): maximise delivered blankets subject to one volunteer per pickup, one delivery per volunteer, whole-pickup assignment, `Σ ≤ F_h` per collection point and `Σ ≤ D_s` per shelter, with eligibility encoding capacity, windows and active deliveries. Criticality(v) = F − F_without_v.

## 4. Algorithm and complexity

Exact branch and bound over the binary assignments, calling the existing max-flow for route loads at each leaf, with three valid upper bounds, a node limit (300 000) and a time limit (1.5 s per solve, 8 s per analysis). Worst case is exponential. OR-Tools CP-SAT was evaluated on paper and **not installed or benchmarked**: it would add a native wheel to the Lambda package, and it is the documented upgrade if real boards exceed about 20 coupled pickups.

## 5. Dashboard screenshots

Screenshots are written by the browser check to `%TEMP%\warmlink-browser-check`:
- `1440-backup-empty.png`: the real empty-board state (checklist)
- **Correction (Phase 4.5):** Phase 4 originally also saved `*-backup-fixture.png` and `1440-backup-not-proven.png`, rendered from a test payload on abstract instances. Phase 4.5 removed them and the browser check no longer saves any populated screenshot from a fixture. The payload is still used to assert rendering, without saving an image. Any remaining screenshots in `%TEMP%\warmlink-browser-check` are testing-only (see `README-TESTING-ONLY.txt` there). No populated screenshot of real records exists.

## 6. Tests

Run on 17 December 2026, Python 3.12, Windows 11.

| Suite | Ran | Passed | Failed | Pending / skipped |
|---|---|---|---|---|
| Full unit suite | 131 | 114 | 0 | 17 |
| of which `tests/test_phase4.py` | 25 | 24 | 0 | 1 (business, pending) |
| Browser checks | 124 | 124 | 0 | 0 |
| `verify_authorised.py --only S`, empty records | 1 | 0 | 0 | 1 **PENDING** (exit 2) |

The 17 skips: 11 Phase 3 business scenarios, 2 Phase 2 authorised-record tests, 2 live-source opt-ins, 1 browser wrapper, 1 Phase 4 business wrapper. **None counts as passed.**

Reported by tier:

| Tier | Covered | Result |
|---|---|---|
| Solver-level (abstract instances, not operational data) | Matches independent exhaustive search on 150 instances; every solution re-checked for no double allocation, no inventory or demand over-allocation, no split pickup, no duplicate volunteer; withdrawal never raises the optimum and 0 ≤ criticality ≤ F on 80 instances; forced-cover solves; determinism; route and pickup never double count stock; node and time limits reported honestly | Pass |
| Record-level | Empty board gives `no_data`, `null` figures and a 4-item checklist; analysis is read-only (store spy, board bytes, conflict log); document not mutated; public shelter terms absent from the module; expired and lapsed offers excluded at the frozen time; active deliveries excluded; cache hit and invalidation on quantity, deadline, eligibility and stock | Pass |
| Rendering / browser | Empty state, populated and not-proven states, no assign/cancel/redirect button, no overflow at four widths, error state, GET only | Pass |
| **Business-level, authorised records** | Scenario S: the same constraints on real records | **Pending, not run.** No authorised records exist |

A smoke run of scenario S on a throwaway five-record board in the scratchpad confirmed that its code path executes (F=15, proven). That is a code check only. The board was synthetic and discarded, and it is **not** a business result.

## 7. Performance actually measured

From `tools\benchmark_optimiser.py` (abstract seeded instances, this machine, one run). Full table in [optimisation-model.md](optimisation-model.md#measured-performance). Summary:
- At 5 to 10 pickups, everything is proven in 0.00 to 0.34 s for the full analysis.
- At 20 pickups, one solve takes 0.4 to 1.5 s.
- At 20 to 60 pickups the full analysis always used its 8 s budget (a single solve can be quick, but one is needed per volunteer). In 6 of the 12 runs (20 tight, 30 ample, 40 both, 60 both) the result was **not proven** and the dashboard says so.

No measurement on real operational boards exists.

## 8. Data availability

No authorised operational records were available, so the panel on the real board shows the verification checklist: physical count, confirmed shelter request, open pickup or route, eligible volunteer. Shelter occupancy and public data were never used as demand or requests.

## 9. Limitations

- Business scenarios, including S, are pending.
- The exact solver is practical for small boards. Above about 20 coupled pickups results are feasible, not proven.
- Travel time and distance are not modelled; feasibility uses recorded windows and deadlines. The backup check that availability reaches the delivery deadline is stricter than `claim`.
- A volunteer holds one delivery per round; pickups cannot be split.
- Up to 6 backup candidates are tested per pickup.
- No cancellation probability, accuracy, delivery or impact claim is made or supportable.
- Team codes remain self-reported labels, as in earlier phases.

## 10. Commands (Windows)

```powershell
py -3.12 -X utf8 -m unittest discover -s tests -v
py -3.12 -X utf8 -m unittest tests.test_phase4 -v
py -3.12 -X utf8 tools\browser_check.py
py -3.12 -X utf8 tools\benchmark_optimiser.py
py -3.12 -X utf8 tools\verify_authorised.py --records C:\path\to\authorised-commands.json --only S
py -3.12 run.py --open
```

## 11. Phase 5 readiness

Phase 5 is not started. In place: a pure, cached, read-only analysis behind one endpoint; a solver with a stable `solve(P, remove, force)` signature that a CP-SAT backend could replace and that the brute-force tests can validate; stable IDs and record revisions, so a recommendation can later become ordinary Phase 3 commands; and a checklist model for missing data.
