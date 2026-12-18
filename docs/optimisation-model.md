# Optimisation model

Phase 4 · 17 December 2026. Implemented in `app/optimise.py`. Everything here is **derived analysis**: it reads one frozen copy of the board and returns numbers. It never writes.

Related: [volunteer criticality](volunteer-criticality.md) · [backup recommendation](backup-recommendation.md) · [inventory invariants](inventory-invariants.md) · [concurrency control](concurrency-control.md).

## Inputs (confirmed records only)

All come from the operational board at one revision and one evaluation time `t`. Public shelter data (attendance, weather) is not read: `optimise.py` has no access path to it, and a test checks the source for it.

| Symbol | Meaning | Source |
|---|---|---|
| `F_h` | unreserved stock at collection point `h` | `hubs[h].quantity − reserved` (`plan.numbers`). A point with an expired count or a pending recount is excluded |
| `D_s` | uncommitted demand at shelter `s` | `sites[s].quantity − reserved − in transit`. A request that is expired or below commitments is excluded |
| `P` | open shared pickups | status `open`, not past `pickup_by`, `pickup_by ≤` the count's validity, `deliver_by ≤` the request's validity. Each has `q_p`, `h(p)`, `s(p)` |
| `V` | registered volunteers | `volunteers[v]`: capacity `c_v`, window `[from_v, until_v]` |
| `E(p)` | eligible volunteers for pickup `p` | `v ∉ trips` (no active delivery) and `c_v ≥ q_p` and `until_v > t` and `from_v ≤ pickup_by_p`. This is exactly the test `claim` applies |
| `R` | confirmed direct route offers | `rides[v]` with no issue (not departed, inside both windows): hub, shelter, capacity `k_v` |

Existing reservations and in-transit loads are **already subtracted** from `F_h` and `D_s`, and volunteers holding an active delivery are excluded, so existing commitments are preserved by construction. A pickup defines its own direct route (hub → shelter); a legacy route offer is the other kind of confirmed route.

## Formulation

Binary `x[p,v] = 1` iff volunteer `v` carries pickup `p`, for `v ∈ E(p)`. Legacy route loads `y_v ∈ [0, k_v]` (divisible, as before).

```
maximise   Σ_p Σ_v q_p·x[p,v]  +  Σ_{v∈R} y_v

subject to
  Σ_v x[p,v] ≤ 1                                   ∀p      one volunteer per pickup, no split, no double count
  Σ_p x[p,v] + [y_v > 0] ≤ 1                       ∀v      one delivery per volunteer in this round
  Σ_{p: h(p)=h} q_p·Σ_v x[p,v] + Σ_{v: hub(v)=h} y_v ≤ F_h    ∀h   inventory
  Σ_{p: s(p)=s} q_p·Σ_v x[p,v] + Σ_{v: site(v)=s} y_v ≤ D_s    ∀s   demand
  x ∈ {0,1}, 0 ≤ y_v ≤ k_v
```

`x` can only be 1 for eligible pairs, which encodes capacity (whole load), availability window, no active delivery and the deadline checks. Because legacy routes and pickups share one `F_h`/`D_s` pool and one "one delivery per volunteer" rule, **the same physical blankets cannot be counted by both planners**. (The Phase 2 suggestion in `plan.view()` is unchanged; it does not know about pickups, and the Phase 4 figure is the combined one.)

`F` = the optimum. It is "the maximum number of additional blankets currently assignable".

## Algorithm

**Exact branch and bound over `x`; maximum flow for `y`.**

1. Order pickups by quantity (largest first), then deadline, then ID. For each pickup, branch: assign each eligible unused volunteer (least flexible first, and one representative of volunteers that are interchangeable), or leave it unassigned.
2. At a leaf the binary part is fixed. The remaining capacity per hub and shelter and the route offers of unused volunteers form the legacy problem, solved by the **existing Edmonds–Karp `plan.allocation`**, unchanged.
3. Prune a node when `value + UB ≤ best`, where `UB` is the minimum of: remaining pickups that still fit whole and still have an unused volunteer plus unused route capacity; the sum over hubs of `min(remaining stock, what the rest could draw)`; and the same over shelters. All three are valid upper bounds.
4. Deterministic: the same board and time give the same plan.
5. A node limit (300 000) and a time limit per solve (1.5 s) apply. If either stops the search, the result is labelled `feasible` and **not** called optimal.

Complexity: worst case exponential in the number of pickups (the problem is an assignment with knapsack-like stock and demand coupling, NP-hard in general). Each leaf costs one max-flow, `O(V·E²)` on a graph with `|hubs| + |shelters| + |routes|` nodes. Pruning makes small and moderate boards fast; see the measurements below.

## Algorithm selection: OR-Tools CP-SAT versus bounded exact Python

| | OR-Tools CP-SAT | Exact bounded Python (chosen) |
|---|---|---|
| Fit for the model | Excellent: this is a small 0-1 program | Good for small boards |
| Dependency | `ortools` wheel, tens of MB with native code and `numpy`/`protobuf` dependencies | None (standard library, existing `plan.allocation`) |
| Lambda | Package size and cold start grow noticeably; native wheels must match the Lambda platform | Fits the existing 3-file `app/` package unchanged |
| Optimality proof | Yes, with a solver time limit | Yes within the node/time limit; otherwise honest "feasible" |
| Verified here | Not installed, **not benchmarked** | Benchmarked and brute-force verified |

Decision: keep the project dependency-free and exact for small boards, and say so when the limit is hit. If real boards routinely exceed about 20 open pickups with shared volunteers, adding CP-SAT behind the same `solve()` signature is the intended upgrade; the brute-force test suite can validate it. That upgrade was not built or measured.

## Measured performance

`py -3.12 -X utf8 tools\benchmark_optimiser.py`, seeded abstract instances (not operational data), this development machine, one run on 17 December 2026. `proven` means the optimum and every scenario was proven within limits.

| pickups | stock | one solve | nodes | full analysis | solves | proven |
|---|---|---|---|---|---|---|
| 5 | ample | 0.000 s | 50 | 0.016 s | 13 | yes |
| 5 | tight | 0.000 s | 19 | 0.000 s | 11 | yes |
| 10 | ample | 0.000 s | 40 | 0.343 s | 31 | yes |
| 10 | tight | 0.000 s | 103 | 0.094 s | 23 | yes |
| 20 | ample | 0.375 s | 8 226 | 8.016 s | 59 | yes |
| 20 | tight | 1.515 s | 55 936 | 8.016 s | 37 | **no (limit hit)** |
| 30 | ample | 0.031 s | 634 | 8.016 s | 85 | **no** |
| 30 | tight | 0.000 s | 110 | 8.015 s | 62 | yes |
| 40 | ample | 0.016 s | 147 | 8.016 s | 109 | **no** |
| 40 | tight | 1.515 s | 41 600 | 8.016 s | 81 | **no** |
| 60 | ample | 1.516 s | 30 272 | 8.015 s | 157 | **no** |
| 60 | tight | 1.516 s | 57 984 | 8.015 s | 108 | **no** |

Reading: up to about 10 pickups with several volunteers everything is proven in well under a second. From about 20 pickups, one or more scenarios hit the per-solve limit or the 8 s total budget, so the dashboard shows **"Feasible, not proven optimal"**. The 8 s total budget is what ends the larger runs, since each analysis performs one solve per volunteer plus backup solves. Results are cached, so an unchanged board is not re-solved. These instances are random and densely coupled; real boards may be easier or harder, which is unmeasured.

## Verification

`tests/test_phase4.py` (solver-level, abstract instances, never stored): 150 random instances against an independent exhaustive search, 80 instances for withdrawal and criticality bounds, forced-cover solves, determinism, indivisibility, no double counting between routes and pickups, node and time limits. Every solution is re-checked against each constraint above.

## Phase 5B.1: exact sensitivity, warm start and measured performance

The objective and constraints are unchanged. What changed is how the follow-up questions are answered. When no collection point or shelter is short, the blanket-maximising stage is a bipartite matching, so "what is lost if volunteer w withdraws?" and "who can back up whom?" are single alternating-path searches (`app/sensitivity.py`) rather than whole optimisations, with the full solver as the fallback whenever the precondition does not hold. The results are identical to Phase 5B's wherever both finish; `tests/test_phase5b1.py` compares them with an independent exhaustive solver on thousands of random instances.

Measured (`tools/benchmark_5b1.py --dense 25,50,100 --seeds 3 --cap 20`, simulated dense instances, this machine; the full tables are in [benchmark-5b1-dense.md](benchmark-5b1-dense.md)):

| Pickups | Backup analysis, Phase 5B | Backup analysis, Phase 5B.1 | Target |
|---:|---|---|---|
| 25 | 0.65–0.98 s | 0.004–0.009 s | under 1 s |
| 50 | 9.4–17.2 s | 0.023–0.026 s | under 3 s |
| 100 | more than 20 s, unfinished (9 to 12 of 100 pickups done) | 0.14–0.19 s | under 5 s |

The primary allocation is **not** faster: its first solve is up to about 2.7 times slower than Phase 5B's (41.3 ms to 111.8 ms at 100 dense pickups) because it builds the shared state the analyses reuse, and it is not better: both versions place the same blankets and are proven optimal. This is stated in [performance-improvements.md](performance-improvements.md). The earlier "Measured performance" table above is the Phase 4 solver on abstract instances and is kept as history.
