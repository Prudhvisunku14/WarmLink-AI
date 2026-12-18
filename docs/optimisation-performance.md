# Optimisation performance (Phase 4.5)

Every number below was measured on the development machine with `tools/benchmark_optimiser.py` or the CP-SAT scratch script, on **abstract seeded instances** (not operational data). Timings vary from run to run on this machine (for example the 20-pickup ample case took 8.0 s, 7.1 s and 4.4 s in three runs), so treat them as orders of magnitude, not guarantees. No improvement is claimed beyond what the tables show.

## What changed in the solver (`app/optimise.py`)

`solve(P, remove, force, node_limit, time_limit, warm)` keeps its interface (`warm` is new and optional).

| Technique | Status | Notes |
|---|---|---|
| Tighter admissible bound | done | minimum of four valid upper bounds: whole pickups that still fit with an unused eligible volunteer plus route capacity; per-collection-point caps; per-shelter caps; per-volunteer maximum load |
| Branch ordering | done | largest pickup first; least flexible volunteer first; volunteers with identical eligibility, capacity and window are tried once (symmetry) |
| Connected-component decomposition | done | union-find over pickups, volunteers, collection points and shelters; each independent component is solved alone and the results added. On the benchmark instances the whole problem is one component (random eligibility connects everything), so no gain was measured there |
| Memoisation | done | proven results (optimal or infeasible) only, keyed by a digest of the component and forced assignments; bounded to 2048 entries |
| Baseline reuse (warm start) | done | the baseline plan minus the withdrawn volunteer seeds the incumbent of each withdrawal solve |
| Skip unneeded withdrawals | done | a volunteer carrying nothing in a **proven-optimal** baseline cannot lower the optimum when removed (the baseline stays feasible), so `F_without = F` with no re-solve. Counted as `inferred` in the response |
| Candidate filtering | done | already in the problem builder: capacity, window, active delivery |
| Incremental optimisation | not done | the digest cache already returns an identical analysis instantly; a changed record changes the digest, so it is a full recompute. Warm-starting across board revisions was not implemented |
| Upper bounds when stopped | done | a stopped search reports the root bound; criticality is the exact value only when both solves are proven, otherwise a proven range `[lo, hi]` or "unavailable" |

Constraints preserved (tested against brute force in `tests/test_phase4.py` and `tests/test_phase45.py`): no split pickups, one active delivery per volunteer, no duplicate allocation, no negative stock, no allocation above confirmed demand, existing commitments untouched (stock and demand are the unreserved remainders).

## Measured: branch and bound, after the changes

`py -3.12 -X utf8 tools\benchmark_optimiser.py`, final run (one run; "solves" = scenario solves, "inferred" = withdrawals answered without a re-solve; "memo hits" includes one hit from the benchmark's own earlier `solve` call):

| Pickups | Stock | Single solve (s) | Full analysis (s) | Solves | Inferred | Proven |
|---|---|---|---|---|---|---|
| 5 | ample | 0.000 | 0.000 | 13 | 0 | yes |
| 5 | tight | 0.000 | 0.000 | 10 | 1 | yes |
| 10 | ample | 0.000 | 0.078 | 31 | 0 | yes |
| 10 | tight | 0.000 | 0.031 | 19 | 4 | yes |
| 20 | ample | 0.078 | 4.391 | 58 | 1 | yes |
| 20 | tight | 1.094 | 8.015 | 28 | 9 | yes |
| 30 | ample | 0.000 | 8.016 | 63 | 0 | NO (limit) |
| 30 | tight | 0.000 | 6.234 | 52 | 10 | yes |
| 40 | ample | 0.000 | 8.016 | 79 | 3 | NO (limit) |
| 40 | tight | 1.515 | 8.016 | 50 | 0 | NO (limit) |
| 60 | ample | 1.516 | 8.015 | 106 | 0 | NO (limit) |
| 60 | tight | 1.516 | 8.016 | 58 | 0 | NO (limit) |

Before the Phase 4.5 changes (Phase 4 final), 6 of 12 runs were proven; in the runs after, 6 and 7 of 12 were proven. That is **not** a meaningful improvement at these sizes: at 40 and 60 pickups the analysis still exhausts its 8 s budget and reports ranges instead of exact criticality. The clearest measured effect is the inferred skip: where a baseline is proven, up to 10 withdrawal solves were avoided. A realistic coordinator board is far smaller than these synthetic stress sizes (each pickup is a posted, reviewed record).

## CP-SAT (OR-Tools) evaluation

Scratch install only, outside the project (`pip install --target`). The project dependencies and Lambda package were **not** changed.

Model: boolean `x[p,v]` for eligible pairs, each pickup at most once, each volunteer at most once, hub and shelter capacity constraints, maximise blankets. This model has **no legacy route loads** (the benchmark instances have none); adding them needs a flow formulation. Single worker, 8 s limit per solve. "Full" = one base solve plus one solve per volunteer, summed wall-clock (not capped at the app's 8 s budget):

| Pickups | Stock | Base solve (s) | Full (s) | All proven |
|---|---|---|---|---|
| 5 | ample | 0.016 | 0.032 | yes |
| 5 | tight | 0.000 | 0.015 | yes |
| 10 | ample | 0.016 | 0.063 | yes |
| 10 | tight | 0.015 | 0.109 | yes |
| 20 | ample | 0.031 | 0.375 | yes |
| 20 | tight | 0.313 | 10.750 | yes |
| 30 | ample | 0.031 | 8.485 | yes |
| 30 | tight | 0.078 | 4.031 | yes |
| 40 | ample | 0.141 | 5.610 | yes |
| 40 | tight | 4.828 | 159.297 | no |
| 60 | ample | 4.735 | 436.594 | no |
| 60 | tight | 8.031 | 436.016 | no |

Reading: CP-SAT proves the 20 to 40-pickup cases the hand-written solver cannot, and is much faster there. It does **not** rescue the largest cases (40 tight and above hit its per-solve limit, and the full sweep takes minutes), so it would not remove the need for honest "not proven" reporting.

Packaging for Lambda (arm/x86 not distinguished; `manylinux2014_x86_64`, Python 3.12 wheels fetched with `pip download`, not installed or run on Linux):

| Item | Measured |
|---|---|
| Wheels downloaded (ortools 9.11, numpy 2.2, pandas 2.3, protobuf, absl, others) | 58.0 MB |
| Unzipped | 177.5 MB |
| Lambda limit (unzipped, function plus layers) | 250 MB |

The 9.11 wheel set fits, with about 72 MB headroom, but `ortools` pulls in `numpy` and `pandas` (about 100 MB unzipped), which the app does not otherwise use. The Windows scratch install resolved a newer `ortools` (9.15), so the pinned version would need to be chosen and re-measured. The wheels were not run on Linux, so Lambda cold-start cost and import time are **unmeasured**.

### Decision

Not adopted in Phase 4.5. Benefits: proven optima for medium instances in milliseconds to seconds, a mature solver. Costs: a native binary dependency (about 178 MB unzipped on Lambda), numpy and pandas as transitive dependencies, a second implementation of the constraints to keep in step with `plan.allocation`, an extra surface for supply-chain review, and no benefit at the board sizes a coordinator actually produces. It would be the right next step if real boards routinely exceed about 20 open pickups, and the benchmark above is the evidence to revisit. Until then the stdlib solver remains, with honest bounds when it stops.

## Reproducing

```
py -3.12 -B -X utf8 tools\benchmark_optimiser.py
py -3.12 -B -X utf8 -m unittest tests.test_phase4 tests.test_phase45
```
