# Volunteer criticality

Phase 4 · 17 December 2026. Derived analysis. Code: `optimise.analyse`, `_core`.

Related: [optimisation model](optimisation-model.md) · [backup recommendation](backup-recommendation.md).

## Definition

With the frozen board revision and one evaluation time:

1. `F` = optimal blankets assignable now ([model](optimisation-model.md)).
2. For every volunteer `v` that is eligible for an open pickup or holds a confirmed route offer: copy the problem in memory, remove **only `v`'s** offers (availability and route), re-solve, and call the result `F_without_v`.
3. **Criticality(v) = F − F_without_v**, so `0 ≤ Criticality(v) ≤ F`.

All `n + 1` solves use the same copied problem, so they share one revision and one timestamp. The board is never touched.

## Derived figures

| Figure | Definition |
|---|---|
| Maximum assignable | `F` |
| Worst remaining capacity | `min_v F_without_v`, the capacity left after the single most damaging withdrawal |
| Blankets at risk | `max_v Criticality(v)` |
| Capacity loss % | `Criticality(v) / F` |

## Ranking

1. Highest capacity loss (criticality), descending.
2. Earliest departure: the earliest of the volunteer's route departure and the pickup deadlines of the pickups they are eligible for.
3. Stable volunteer code, ascending.

## Honesty rules

- **Proven or not.** If any solve stopped at its node or time limit, the whole analysis is labelled "Feasible, not proven optimal", each criticality carries `exact: false`, and the panel says to treat the values as indicative. A feasible value is never described as the optimum.
- **Monotonic by construction.** A plan that avoids `v` is also a plan with `v` available, so a larger `F_without_v` than `F` (possible only when the search was cut short) raises `F` to that feasible value and keeps `0 ≤ Criticality ≤ F`. When the search is exact this never happens. A test asserts `F_without_v ≤ F` for every volunteer on 80 instances.
- **Unknown is not zero.** With missing records the analysis returns `F = null` and a checklist, never `0`.
- **Not claimed:** cancellation probabilities, how likely a volunteer is to withdraw, model accuracy, deliveries made or lives helped. Criticality is a what-if on the current records, not a forecast.

## Reading an example

Three volunteers, each the only eligible carrier of one pickup (15, 15 and 10 blankets): `F = 40`. Removing the 15-blanket volunteer leaves 25, so their criticality is 15 (38 % of `F`). Removing the 10-blanket volunteer leaves 30 (criticality 10, 25 %). This example is from the rendering test fixture (abstract `FIX-*` instances), not operational data.
