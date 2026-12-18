# Volunteer matching and eligibility

`routing.evaluate(snapshot, pickup, volunteer, provider)` returns one of three statuses, with structured reasons (`code`, `label`, `detail`).

| Status | Meaning | Enters the optimiser? |
|---|---|---|
| `feasible` | Every check passed on recorded information | Yes |
| `needs_verification` | Nothing rules it out, but something needed to prove it is missing | No. Manual coordination stays open |
| `rejected` | At least one rule is broken. All broken rules are listed | No |

## Rules that reject

| Code | Shown as |
|---|---|
| `insufficient_capacity` | Insufficient carrying capacity |
| `vehicle_unsuitable` | Vehicle not suitable for this load |
| `shift_ended` | Shift already ended |
| `shift_starts_late` | Shift starts after the collection deadline |
| `shift_too_short` | Journey does not fit the shift |
| `no_availability` | No confirmed availability |
| `existing_assignment` | Existing delivery assignment |
| `account_inactive` | Volunteer account is not active |
| `distance_exceeds` | Travel distance exceeds preference |
| `collection_deadline` | Collection deadline cannot be met |
| `delivery_deadline` | Delivery deadline cannot be met |
| `route_blocked` | Route unavailable |
| `supplier_unavailable` | Collection point unavailable |
| `inventory_expired` | Inventory expired |
| `insufficient_stock` | Insufficient stock at the collection point |
| `requirement_expired` | Requirement needs reconfirmation |
| `requirement_allocated` | Requirement already allocated |
| `pickup_not_open` | Pickup is no longer open |

## Gaps that need verification

| Code | Shown as |
|---|---|
| `volunteer_location_missing` | Starting location not confirmed |
| `volunteer_location_expired` | Starting location has expired |
| `pickup_location_unavailable` | Pickup location unavailable |
| `shelter_location_unavailable` | Shelter location unavailable |
| `location_unverified` | A position is only approximate |
| `vehicle_unknown` | Vehicle type not recorded |
| `account_unlinked` | Volunteer has no linked account |
| `travel_time_unverified` | Travel time unverified |
| `route_unavailable` | Route unavailable |
| `distance_limit_unverified` | Travel-distance preference cannot be checked |

A straight-line distance is a lower bound, so it can prove that a distance limit is broken but never that it is respected.

## Vehicle load ceilings

Walking 3, bicycle 5, motorcycle 8, auto-rickshaw 25, car 40, van 100, small goods vehicle 200 blankets (`routing.VEHICLE_MAX_LOAD`). The volunteer's own declared capacity applies as well.

## Recommendation

For a pickup, Route Intelligence lists every registered volunteer:

1. The volunteer the best overall plan uses, with an explanation.
2. Other feasible volunteers, marked **assignable** (not needed elsewhere) or **individually eligible** (the plan needs them for another pickup, which is named).
3. Volunteers needing verification, with what to verify.
4. Ruled-out volunteers, with every reason.

If someone closer to the collection point was not chosen, the closest such volunteer and the reason are shown. No confidence percentage is produced.

## Claims and assignments

* A **volunteer** claims for themselves. Before the claim command runs, the server re-evaluates the journey and refuses it with `409 journey_infeasible` if a distance, deadline, shift-length, vehicle or blocked-route rule is broken. The board's existing atomic checks (one holder per pickup, stock, capacity, revision) then apply unchanged.
* A **Duty Officer** cannot claim. They have a separate `assign` command that requires a reason and records the officer's code on the delivery and in the activity log. `assign` applies the same board checks as a claim but **not** the journey check: it is the manual-coordination path for cases the estimate cannot judge.
* A **supplier** can do neither.

## What a volunteer sees before claiming

Area names, quantity, deadlines, total distance rounded to 1 km, total time rounded to 5 minutes and a plain explanation without figures from the collection point. See [location-and-privacy.md](location-and-privacy.md).
