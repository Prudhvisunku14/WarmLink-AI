# Phase 4.5 report: optimisation scalability, data-collection readiness, reliability

Team BOOMERS · AWS Winter Hacks 2026 · 17 December 2026

Phase 4.5 prepares the project for real data before AWS verification. No operational data was generated: no dashboard figure, requirement, volunteer, delivery, pickup location or optimisation result was invented. Nothing was deployed or pushed, no AWS resource was created, and Phase 5 was not started. The tests never opened `live-counts.sqlite` (see limitation 9 about that file).

## 1. Features

- Solver: component decomposition, memo of proven results, warm start, a four-way admissible bound, inferred skip for unused volunteers, proven bounds when stopped. Exact criticality only when proven; otherwise a range or "unavailable".
- **Operational data readiness** section in the Command Centre (six categories).
- **Real data import**: coordinator-only, local, CSV or JSON, preview without writing, commit through the normal commands, duplicate-import ledger.
- Header-only CSV templates (four).
- Provenance badges: Live public data, Verified operational, Derived optimisation, Travel feasibility unverified, Missing information, Expired information.
- Explanations: why a volunteer is critical, why a pickup has no backup, why a volunteer is ineligible, why optimisation is unavailable, what is needed next.
- Travel labelled "Time-window eligible; travel feasibility unverified." Verified-coordinate extension point documented.

## 2. Files

Created: `app/importer.py`, `web/views/readiness.js`, `tests/test_phase45.py`, `docs/phase4.5-report.md`, `docs/optimisation-performance.md`, `docs/operational-data-collection.md`, `docs/real-data-import.md`.

Modified: `app/optimise.py` (solver and analysis), `app/operations.py` (`readiness`), `app/service.py` (import ledger, `import_preview`, `import_commit`), `run.py` (import endpoints, local only), `web/api.js`, `web/app.js`, `web/views/command.js`, `web/views/backup.js`, `web/style.css`, `tools/benchmark_optimiser.py`, `tools/browser_check.py`, `README.md`, `docs/architecture.md`, `docs/api-contracts.md`, `docs/phase4-report.md` (fixture screenshot correction).

## 3. Optimisation improvements

Detailed in [optimisation-performance.md](optimisation-performance.md). Implemented: tighter bound, branch ordering with symmetry, component decomposition, memo, warm start, inferred skip, honest bounds. Not implemented: incremental re-optimisation across board revisions. CP-SAT evaluated, not adopted.

## 4. Measured performance

Abstract seeded instances, one run, this machine, timings vary run to run:

- Proven within the 8 s budget: 7 of 12 in the final run (6 of 12 before and in one earlier run after). Sizes 5, 10 and 30-tight were proven in every run; 40 and 60 pickups were never proven.
- Withdrawal solves answered without a re-solve: up to 10 per analysis (30-pickup tight). In every benchmark instance the problem was one connected component, so decomposition gave no measured gain there.
- CP-SAT, same instances, pickup-assignment model only: proved all cases up to 40-ample (20-tight full sweep 10.75 s), but 40-tight and larger hit its per-solve limit, and the full sweeps took 159 to 437 s. Lambda wheels: 58.0 MB compressed, 177.5 MB unzipped of the 250 MB limit; not run on Linux.

No claim of speed-up on realistic boards is made; there are no authorised boards to measure.

## 5. Real data collection workflow

[operational-data-collection.md](operational-data-collection.md): count stock, confirm shelter requests by phone and record from the official list, register volunteer windows, confirm routes or post pickups, confirm deliveries. The readiness table tracks each step.

## 6. Empty CSV templates

`GET /api/import/template?kind=...` (also linked in the UI). Header only, no example rows:

```
inventory:  name,organisation,area,quantity,valid_until
requests:   shelter_code,name,quantity,valid_until
volunteers: volunteer_code,capacity,available_from,available_until
routes:     volunteer_code,collection_point,shelter,capacity,depart,arrival
```

## 7. Remaining operational dependencies

- Authorised records: verified counts, shelter-confirmed requests, volunteer availability and routes. Without them every business-level scenario stays pending.
- Authorised import files (`WARMLINK_AUTHORISED_IMPORT_DIR`) for the positive import test.
- Coordinates only if a coordinator holds verified ones; entry form not built.
- A road-routing decision and approval before any location leaves the machine.
- Authentication before the import or any write is exposed beyond the local coordinator.

## 8. Test results (measured, this session)

| Check | Result |
|---|---|
| Full unit suite (`unittest discover -s tests`) | 158 tests, OK, 18 skipped: 140 passed, 0 failed |
| `tests/test_phase4.py` | 25 tests, 24 passed, 1 pending (business scenarios) |
| `tests/test_phase45.py` | 27 tests, 26 passed, 1 pending (authorised import) |
| Browser checks (`tools/browser_check.py`) | 141 of 141 passed |
| `verify_authorised.py --only S` with an empty records file | PENDING, exit 2 |

Phase 4.5 tests cover: solver against brute force on multi-component instances, memo and warm-start do not change optima, bounds hold when stopped early, exact criticality only when proven, inferred skip, empty-board readiness, template content, header and column rejection, per-row validation, official-code check, unregistered volunteer, in-file duplicates, row limit, BOM, no write on preview or rejected commit (SQLite file hash unchanged), duplicate-import ledger, cloud-mode disabling, and (browser) preview rejection with the board revision unchanged and a foreign origin refused.

**Pending, not passed:** the 18 skips are 11 Phase 3 and 1 Phase 4 business scenarios, 2 Phase 2 authorised-record tests, 2 live opt-ins, 1 browser wrapper, and 1 Phase 4.5 authorised import test. Not run: DynamoDB Local, SAM, Lambda (not installed). Populated rendering of the readiness table and of a committed import was not exercised, because that needs authorised records.

## 9. AWS readiness

Unchanged infrastructure: `template.yaml` was not modified, no new permission or table. The import ledger adds one DynamoDB item (`IMPORTS#ledger`) written with `UpdateItem`, which the function role already allows; **this path was not executed** (no DynamoDB Local). Import is disabled in `--cloud` mode by design. `ortools` is not in the package. Still unverified on AWS: DynamoDB conditional writes, the new ledger item, Lambda cold start.

## 10. Known limitations

1. The stdlib solver does not prove optima beyond about 20 to 30 interacting pickups; criticality is then a range. CP-SAT would help (see evaluation) at a packaging cost.
2. Benchmarks are synthetic and single-run; timings vary.
3. Import commit is not atomic across rows; partial runs are reported and are retry-safe through deterministic request IDs.
4. Import limited to 100 rows and 64 KB per file.
5. No authentication: import is trusted-local only.
6. Public data has no coordinates; no travel time is computed; coordinate entry is not built.
7. Readiness "missing mandatory information" covers only what the board records (organisation, official shelter link).
8. Shelter-code validation needs the stored public DUSIB report; requests cannot be imported when it is unavailable.
9. A file `live-counts.sqlite` (98 KB, last modified 17:53 IST today) exists in the project folder. Its origin is not known to me: the tests and tools I ran use temporary stores, and I cannot rule out an earlier or user-started run of `run.py` without `--db`, which defaults to that file, its timestamp did not change during the final test runs, and I did not open or alter it. It is git-ignored. Review or delete it yourself if it was not created by you running the app.
