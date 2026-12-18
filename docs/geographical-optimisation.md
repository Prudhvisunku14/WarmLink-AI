# Geographical optimisation

`app/geo_optimise.py`. Derived and read-only: it recommends, and never assigns.

## Model

Let *P* be the open pickups, *V* the registered volunteers, and *E* the pairs (*p*, *v*) that the eligibility rules in [volunteer-matching.md](volunteer-matching.md) proved feasible. A binary variable *x*[*p*,*v*] exists only for pairs in *E*.

```
subject to   Σv x[p,v] ≤ 1                         one volunteer per pickup; loads are indivisible
             Σp x[p,v] ≤ 1                         one delivery per volunteer
             Σ{p at hub h}  q_p x[p,v] ≤ stock_h   no oversubscribed collection point
             Σ{p to site s} q_p x[p,v] ≤ need_s    no oversubscribed requirement
```

Objectives, strictly lexicographic:

1. Maximise blankets assigned.
2. Maximise blankets assigned to urgent verified requirements (`high` or `critical`).
3. Minimise total journey minutes.
4. Minimise total journey distance.
5. Keep the most versatile volunteers free (a **proxy** for backup resilience: it is not an optimisation of backup coverage).
6. A fixed tie-break, so identical input gives an identical plan.

## Method

Without the two shared-capacity constraints this is a maximum-weight bipartite matching. All levels are encoded exactly in one integer weight per pair (Python integers do not overflow), and the Hungarian algorithm solves it in polynomial time.

A pickup can only be posted within a collection point's stock and a shelter's requirement, so the matching normally satisfies the capacity constraints too and is optimal as it stands. When it does not (for example after a recount finds fewer blankets than were posted), at least one of the pickups drawing on the violated row must be dropped. The search branches on which, best bound first. The matching value at a node is a valid upper bound, so a finished search is a proof.

## What each status means

| Status | Meaning |
|---|---|
| Optimality proven | The search finished, or (objective 1 only) the plan reaches the proven upper bound |
| Bounded result | Objective 1 was not closed. The achieved value and the upper bound are both shown |
| Feasible solution found | A valid plan exists but objective 2 may be improvable |
| Timed out | The objective was not optimised to completion |
| Insufficient information | No pair could be proved feasible, but some are only missing data |
| Infeasible | Every pair breaks a rule |

An interrupted search is never reported as optimal.

## Criticality

For volunteer *v*, criticality is `F − F_without_v`, where both values are solved on the **same frozen snapshot and travel matrix**. A volunteer who is unused in a proven-optimal plan has criticality 0 without a re-solve. Equal values share a rank. If a re-solve does not finish, the row shows bounds or "Not calculated", never a number presented as exact.

## Backups

For an assigned pickup, the planned volunteer is removed and each other candidate is forced onto the pickup while the rest is re-solved.

| Result | Meaning |
|---|---|
| Feasible backup | Can take over with no loss of deliverable blankets |
| Feasible backup with capacity loss | Can take over, and the loss is proved |
| Infeasible backup | A rule is broken (the rule is named) or infeasibility is proved |
| Unverified backup | Information is missing, or the effect on other pickups was not established |
| Solver timeout | Not tested within the time budget |

"No backup exists" is stated only when **every** candidate is infeasible. One unverified or timed-out candidate makes the pickup's status *unverified*.

## Two different "assignable" figures

Allocation Optimisation and Backup Recommendations (Phase 4) check capacity and time windows. Route Intelligence additionally applies vehicle type, distance limits and journey times, so its figure is usually lower. Route Intelligence shows both side by side under *Allocation comparison*.

## Verification

* `tests/test_phase5b.py` compares objectives 1 to 4 with an independent exhaustive search on 700 random instances, and criticality with exhaustive `F − F_without_v` on 120 instances.
* Running times and proof rates are in [algorithm-comparison.md](algorithm-comparison.md).
