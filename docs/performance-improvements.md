# Performance improvements and benchmark (Phase 5B vs Phase 5B.1)

Every figure below was **measured by `tools/benchmark_5b1.py` on this machine** (Windows 11, Python 3.12, one thread, standard library only). None is typed in. The two versions run on **identical frozen snapshots**: the same eligibility matrix feeds both, and the Phase 5B code is preserved unchanged in `tools/legacy_5b/geo_optimise_5b.py`.

> **Simulated data.** The instances are simulated operations (suppliers, stock, volunteers, requirements) built from fixed seeds and a fixed clock. The 382 shelters are real DUSIB records. The numbers show how the algorithms behave; they are not a measurement of real shortages or real travel.

## Summary

| Question | Result |
|---|---|
| Is the **allocation** better in 5B.1 than in 5B? | **No, and none is claimed.** On every frozen snapshot both versions place the same blankets, over the same routes, with the same proven optimality. The optimiser was already exact. |
| Is the **primary allocation** faster? | **No.** The first solve is slower in almost every cell, by up to about 2.7× (41.3 → 111.8 ms at 100 pickups) and faster in one (road graph, 50 pickups: 3.8 → 2.4 ms). It stays under 0.12 s. The extra work builds the shared state that makes the follow-up analyses fast. |
| **Criticality** (who is critical) | 7–36× faster from 25 pickups up (0.37–5.3 s down to 0.007–0.15 s), with identical results. Below 25 pickups both are already under 40 ms. |
| **Backup analysis** for every planned pickup | From 0.65–0.98 s (25 pickups), 9.4–17.2 s (50) and **more than 20 s, unfinished** (100: 9 to 12 of 100 pickups done when stopped) down to **0.004–0.009 s, 0.023–0.026 s and 0.14–0.19 s**: roughly 70–200× faster at 25, 400–660× at 50 and over 140× at 100. Every result exact and identical wherever 5B finished. |
| Targets (backups: 25 < 1 s, 50 < 3 s, 100 < 5 s) | **Met**, with a wide margin, on the dense synthetic instances. |
| Multi-stop trips | Fewer trips, and sometimes more blankets placed, at the cost of a slower planning step (below). |
| Road-network routing | First matrix build 5.8–21.9 s (5–100 pickups), cached repeats 0.01–0.22 s. Runs in the background; the app shows "Analysis pending". |

## What changed, and why it is exact

**Primary result first.** The allocation is returned as soon as it exists. Slower questions run as background *analyses* for one frozen snapshot, within a time budget, with a status the screen shows as it is: **Analysis pending → Calculating → Completed / Partially completed / Timed out**, and **Stale result** if a newer snapshot has been requested since (a stale result is never served as current; nothing it computed overwrites a newer one).

**Exact sensitivity instead of re-solving.** Phase 5B answered "what is lost if volunteer w withdraws?" and "who can back up whom?" with one full optimisation per question. When no collection point or shelter is short (which the board guarantees when pickups are posted within stock and demand), the first level of the objective is a bipartite matching, and the questions reduce to **one alternating-path search each** (a standard min-cost-flow sensitivity result, `app/sensitivity.py`). The answer is the same number the full solver would give. Where the precondition does not hold (a recount left stock or demand short, or the base plan is only bounded) the code falls back to the full solver. Nothing is approximated.

**Shared state and warm start.** The weights, components and optimal state of one frozen problem are computed once and shared by every follow-up question (`Problem.memo`). Pairs a withdrawal cannot affect are not recomputed.

**One snapshot, one matrix, cached.** Every screen reads the same canonical allocation for a snapshot, and the travel matrix is cached by the digest of the snapshot and the provider. On the road graph, routes are computed in batches (one search from a shared destination answers every leg that ends there) and legs are cached.

**Proof.** `tests/test_phase5b1.py` compares sensitivity, warm start and criticality with an independent exhaustive solver on thousands of random instances; every comparison matches.

## Results: Phase 5B vs Phase 5B.1 on the demonstration snapshots

Seeded demonstration world (38 volunteers, 20 collection points, 23 shelters with requirements), estimate provider "Estimated travel time — simulation model". Five cold runs per cell; the full tables, including the road-network provider, are in `docs/benchmark-5b1.md`.

| Pickups | Method | Blankets | Trips | Shelters covered | Unfulfilled | km | Min | Utilisation | Runtime median ms | Optimality |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 25 | First eligible | 191 | 10 | 9 | 457 | 172.6 | 665 | 57 % | 0.13 | heuristic |
| 25 | Nearest feasible | 215 | 10 | 10 | 433 | 115.5 | 493 | 64 % | 0.15 | heuristic |
| 25 | **Phase 5B** | **280** | 10 | 10 | 368 | 130.3 | 538 | 83 % | 0.97 | proven |
| 25 | **Phase 5B.1** | **280** | 10 | 10 | 368 | 130.3 | 538 | 83 % | 1.08 | proven |
| 25 | 5B.1 + multi-stop | 290 | 9 | 11 | 358 | 123.7 | 525 | 91 % | 11.4 | heuristic |
| 100 | First eligible | 211 | 14 | 10 | 1,558 | 204.4 | 817 | 58 % | 0.62 | heuristic |
| 100 | Nearest feasible | 235 | 14 | 11 | 1,534 | 147.3 | 645 | 65 % | 0.68 | heuristic |
| 100 | **Phase 5B** | **305** | 14 | 11 | 1,464 | 164.5 | 695 | 84 % | 5.23 | proven |
| 100 | **Phase 5B.1** | **305** | 14 | 11 | 1,464 | 164.5 | 695 | 84 % | 6.23 | proven |
| 100 | 5B.1 + multi-stop | 333 | 14 | 11 | 1,436 | 199.6 | 835 | 92 % | 33.4 | heuristic |

(100 pickups = 67 seeded + 33 synthetic top-ups; see the footnote in `docs/benchmark-5b1.md`.)

What it says:

* **The optimiser beats the baselines** and is proven optimal: 280 blankets against 191 (first eligible) and 215 (nearest) at 25 pickups; 305 against 211 and 235 at 100.
* **5B and 5B.1 are identical** in blankets, trips, coverage, distance and optimality. At 5 and 10 pickups (both providers) the plan was also compared with a full **exhaustive search** and both versions match it.
* **Multi-stop** places more blankets when a trip can carry a load the single plan left out (290 vs 280, 333 vs 305), uses fewer trips at 10 and 25 pickups (7 vs 8 and 9 vs 10), and raises volunteer utilisation. At 100 pickups its distance and time are *higher* (199.6 km vs 164.5 km), because it delivers 28 more blankets to places the single plan did not reach. It is a heuristic and is labelled as one.
* **Backup coverage** (the share of planned pickups for which an unused volunteer is also eligible) is 0 % for most sizes here. Few volunteers are eligible for any pickup (at 100 pickups, 363 of 3,800 volunteer-pickup pairs are feasible on the estimate provider, 335 on the road graph), so there is rarely a second eligible volunteer. That is a property of this simulated instance, not of the code.
* **Memory** of a solve is small: 0.01 MB at 5 pickups to 0.25 MB at 100 (Python allocations of problem and solve; the snapshot and matrix are not included).

## Results: the case Phase 5B could not finish

Dense synthetic instances (about 1.6 volunteers per pickup; many volunteers eligible for each pickup), three instances per size, backup analysis for **every** planned pickup. Phase 5B was stopped at 20 s. Full table: `docs/benchmark-5b1-dense.md`.

| Pickups | Volunteers | Feasible pairs | Backups 5B | Backups 5B.1 | Criticality 5B | Criticality 5B.1 | Plan, criticality, backups agree? |
|---:|---:|---:|---|---|---|---|---|
| 5 | 10 | 10–19 | 0.0–0.002 s | 0.0 s | 0.0–0.001 s | 0.0 s | yes |
| 10 | 18 | 67–79 | 0.025–0.030 s | 0.001 s | 0.004–0.006 s | 0.001–0.003 s | yes |
| 15 | 26 | 88–174 | 0.042–0.179 s | 0.001–0.002 s | 0.007–0.021 s | 0.001–0.004 s | yes |
| 20 | 34 | 176–282 | 0.141–0.412 s | 0.003–0.007 s | 0.021–0.037 s | 0.003–0.006 s | yes |
| 25 | 42 | 316–420 | 0.65–0.98 s | 0.004–0.009 s | 0.053–0.072 s | 0.007–0.008 s | yes |
| 50 | 82 | 1,392–1,476 | 9.4–17.2 s | 0.023–0.026 s | 0.37–0.73 s | 0.027–0.033 s | yes |
| 100 | 162 | 5,763–6,024 | **> 20 s, only 9–12 of 100 pickups done** | 0.14–0.19 s | 3.0–5.3 s | 0.09–0.15 s | yes (where 5B finished) |

* "Agree" means: same plan value, same criticality for every volunteer, and the same backup options and statuses for every pickup that Phase 5B finished. Every 5B.1 result is **exact** (none is a bound).
* The **primary solve** is 0.2–111.8 ms in 5B.1 and 0.1–50.9 ms in 5B. It is the one thing that got slower, by up to about 2.7× (at 100 pickups: 27.8–50.9 ms before, 60.2–111.8 ms after), and it is still far below the 5 s budget.
* The Phase 5B baseline recorded at the start of this phase (backups 0.54 s at 25, over 8 s at 50 and 100) is consistent with these figures.

### Targets

| Target | Dense instances | Demonstration snapshots |
|---|---|---|
| Backup analysis, 25 pickups < 1 s | **0.004–0.009 s** | 0.0–0.015 s |
| 50 pickups < 3 s | **0.023–0.026 s** | 0.0–0.016 s |
| 100 pickups < 5 s | **0.14–0.19 s** | 0.015–0.016 s |

## Routing cost

| Pickups | Estimate provider: first matrix build | cached | Road graph: first matrix build | cached |
|---:|---:|---:|---:|---:|
| 5 | 12.7 ms | 0.6 ms | 5.8 s | 9.6 ms |
| 25 | 50.1 ms | 0.5 ms | 9.9 s | 49.9 ms |
| 50 | 88.6 ms | 0.5 ms | 13.8 s | 212 ms |
| 100 | 216.7 ms | 1.9 ms | 21.9 s | 224 ms |

The first road-graph matrix is the one real cost of real roads: **about 6 to 22 seconds** on this machine, for 190 to 3,800 volunteer-pickup pairs, because each pair needs routes over a 26 MB graph. It runs once, in the background, and every later request reuses the cached legs. While it runs, pages show **Analysis pending** (never a blank or a guess). The 38 MB map and the 26 MB graph are built once by `tools/setup_road_network.py`.

## What was not improved

* **The primary allocation's solve time** (above).
* **Multi-stop planning** is a local search and slower than a single plan (11.4 ms at 25 pickups, 33.4 ms at 100 on the estimate provider). On the road graph its *first* run carries the cost of the routes it needs (mean 5.2 s and worst 15.6 s at 100 pickups); repeat runs take 0.7–24 ms (median across sizes).
* **Optimality of multi-stop trips** is not proven. It improves on the proven single plan and never breaks a constraint, but is not claimed optimal.
* **Real shortages, real traffic, and real operations** are not measured. Nothing here is.

## Reproduce

```powershell
py -3.12 -X utf8 -B tools\benchmark_5b1.py --repeat 5 --road-graph --markdown bench.md   # demonstration snapshots, estimate and road graph
py -3.12 -X utf8 -B tools\benchmark_5b1.py --dense 5,10,15,20,25,50,100 --seeds 3 --cap 20 --markdown dense.md
```

Fixed seeds and a fixed clock make the *plans* reproducible; the *timings* vary with the machine and with what else it is doing. Run one benchmark at a time.
