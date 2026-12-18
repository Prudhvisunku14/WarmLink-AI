# Backup recommendation

Phase 4 · 17 December 2026. Derived analysis. The system **never assigns, cancels or redirects anything**. A coordinator decides, and acts through the normal Phase 3 commands.

Related: [volunteer criticality](volunteer-criticality.md) · [optimisation model](optimisation-model.md) · [delivery state machine](delivery-state-machine.md).

## Procedure for a pickup `p` assigned to `v` in the optimal plan

1. Candidate backups: the other volunteers eligible for `p` (up to 6, in code order).
2. For each candidate `w`: re-solve with `v` removed and **`w` forced to carry `p`**, on the same frozen problem. This gives `F_after(w)` and the full alternative plan.
3. Verify `w`:

| Check | How |
|---|---|
| Carries the whole load | capacity ≥ pickup quantity |
| Reaches the pickup | availability starts by the pickup deadline and has not ended |
| Meets the delivery deadline | availability lasts until the delivery deadline. Stricter than `claim`, which does not require it |
| Existing commitments preserved | volunteers with active deliveries are excluded and reservations are already subtracted. Analysis edits nothing |
| Maintains total capacity | `F_after(w) = F` |

A backup is **verified** when it covers `p` and passes the first three checks.

4. Displaced pickups: any other pickup assigned in the optimal plan that is moved to another volunteer or loses coverage in the alternative plan. The ones left uncovered are listed by ID.

## Two different guarantees

| Status | Meaning |
|---|---|
| **covered** | a verified backup covers the same pickup (same shelter) **and** keeps total capacity at `F` |
| **coverage_only** | a verified backup covers the same pickup, but total assignable blankets fall below `F` because other pickups are displaced |
| **none** | nobody is verified to cover this pickup |

Separately, `capacity_preserved` says whether total capacity stays `F` if `v` withdraws, even when this pickup is lost. That happens when another pickup or route can use the same stock and demand. Preserving *total delivery capacity* is not the same as preserving *coverage of this shelter*, and the panel says which one applies.

## Severity and ranking

| Severity | Condition |
|---|---|
| critical ▲ | `v`'s criticality > 0 and no verified backup |
| high ◆ | criticality > 0 and only a capacity-costing backup |
| watch ● | criticality 0 but the pickup itself is not covered (capacity kept, coverage not) |
| ok ✓ | a covered backup exists |
| unassigned – | not in the optimal plan (no eligible volunteer, or the stock and demand go elsewhere) |

"Top three pickups requiring backup" are the first three non-ok pickups ordered by severity, criticality, pickup deadline, then ID.

## Explanation shown for every recommendation

Why the pickup needs attention; which confirmed records were used (revision, counts, requests, pickups, volunteers, routes); what limits allocation (stock, demand, or volunteer capacity and availability, with the numbers); what changes if the volunteer becomes unavailable; and the suggested coordinator action. Calculated scenarios are labelled "Derived analysis", and the page states that nothing is assigned automatically.

## Limits

Up to 6 alternatives are tested per pickup, within the 8 s total budget. If the budget runs out, remaining options are skipped and the analysis is not called proven. Travel time is not modelled: feasibility rests on the recorded windows and deadlines only.
