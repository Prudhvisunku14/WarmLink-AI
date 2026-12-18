# What-If Simulator

Duty Officer only, under **Optimisation → What-If Simulator** (`#whatif`). It answers "what would still be deliverable if this happened?" without recording that it happened.

## Scenarios

| `type` | Parameters | Effect on the copy |
|---|---|---|
| `volunteer_unavailable` | `volunteer` | The volunteer is removed |
| `supplier_stock` | `hub`, `quantity` | Unreserved stock at the collection point is reduced to `quantity` |
| `demand_increase` | `site`, `quantity`, optional `hub` | Unallocated demand rises; with `hub`, a hypothetical pickup due in 8 hours is added |
| `deadline_shorter` | `pickup`, `minutes` | The pickup must be delivered within `minutes` from now |
| `supplier_unavailable` | `hub` | The collection point is closed for collection |
| `route_unavailable` | `pickup`, `leg` (1 or 2) | That part of that pickup's journey is blocked |
| `backup_available` | `area`, `vehicle`, `capacity` | A hypothetical volunteer appears near a named area |

## What is shown

Before and after, side by side: assignable blankets, covered pickups, unassigned blankets, total distance, total journey time, critical volunteers, pickups with a loss-free backup and deadline violations. Also: pickups that change hands, current recommendations that would break (with reasons), affected shelters, suppliers and volunteers, and both plans on a map. If any calculation behind a side did not finish, that side says its figures include bounds.

## Why it cannot change anything

1. `travel_matrix.snapshot()` reads the records once and returns a plain dict.
2. `simulation.run()` receives that dict and no store, path or connection. It deep-copies before applying the change.
3. `POST /api/routes/simulate` has no code path that calls `execute()` or any store write.

Tests assert that the stored board is identical after all seven scenario types, both in process and over HTTP, and the browser check asserts that the board revision has not moved after running all seven from the page.

The page itself is drawn with a dashed amber border and a *Hypothetical* label so that a screenshot of it cannot easily be mistaken for the live plan.
