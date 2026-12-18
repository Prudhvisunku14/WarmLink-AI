# Inventory invariants

Phase 3 · 17 December 2026. These are the quantity rules WarmLink enforces. Every figure on the dashboards is computed from team-confirmed records by `plan.numbers()` and `operations.derive()`. None is estimated, and none comes from public attendance.

Related: [concurrency control](concurrency-control.md) · [delivery state machine](delivery-state-machine.md) · [database schema](database-schema.md).

## Quantities tracked separately

| Quantity | Where it lives | Changed by |
|---|---|---|
| **On hand** at a collection centre | `hubs[k].quantity` (stored) | Replaced by `count`. Reduced by `pick` (and by `review` with outcome *collected*, unless the centre was recounted after the claim) |
| **Reserved** at a centre | derived: Σ `qty` of trips in custody `reserved` at that centre | `claim`, `reserve`, `adjust`, `cancel`, `review`, `pick` |
| **Posted** (shared pickups not yet claimed) | derived: Σ open, unlapsed `pickups[].quantity` | `pickup`, `claim`, `pickup_cancel`, `reopen` |
| **Available** (free) | derived: on hand − reserved, or `null` when the centre has an issue | (derived) |
| **In transit** | derived per trip: `remaining = qty − delivered − returned` while custody is `moving` | `pick`, `receive`, `return` |
| **Delivered** | `trips[].delivered`, then `history[].delivered` | `receive` |
| **Returned** | `trips[].returned`, then `history[].returned` | `return` |
| **Returned awaiting recount** | `hubs[k].returned_pending`, plus `hubs[k].recount = true` | Set by `return`. Cleared by the next `count` |
| **Outstanding demand** at a shelter | `sites[k].quantity` (stored, confirmed by the shelter) | Replaced by `request`. Reduced by `receive` |
| **Committed** to a shelter | derived: Σ `remaining` of trips in custody `reserved` or `moving` to it | (derived) |
| **Uncommitted demand** | derived: outstanding − committed, or `null` when the request has an issue | (derived) |
| **Reconciliation** | `trips[].exception` + status `RECONCILIATION_REQUIRED`, and the centre or request `issue` | `count` / `request` below commitments, `settle()` |

## Rules

1. **Available = on hand − active uncollected reservations.** A reservation lowers *available*, never *on hand*. The blankets are still physically at the centre.
2. **Uncommitted demand = outstanding − reserved − in transit.** A returning load no longer counts as committed to a shelter.
3. **A recount replaces the previous count.** It is never added to it. It also clears the *recount after return* flag and `returned_pending`.
4. **A pickup lowers on hand and the reservation together.** `pick` subtracts the collected quantity from `hubs[k].quantity` and moves the trip from `reserved` to `moving`. If fewer than reserved were collected, the difference is no longer reserved and stays at the centre.
5. **A receipt lowers outstanding demand and in-transit together.** `receive` subtracts from `sites[k].quantity` and adds to `trips[].delivered`.
6. **Conservation:** for every delivery, `picked = delivered + remaining in transit + returned`, with each term ≥ 0. A delivery closes only when `remaining = 0`.
7. **Whole numbers only.** Every quantity must be a Python `int` (never `bool` or `float`), within its bounds (`MAX_QTY = 2 147 483 647`). Zero is accepted only for a count or request. Negative, fractional, text and oversized values are rejected with `quantity`.
8. **No manufactured stock.** Returned goods do **not** raise *on hand*. They flag the centre *Recount after return* and nothing can be claimed there until a person counts it again.
9. **Reported below commitments blocks claims.** If a `count` comes in below what is reserved there, or a `request` below what is committed to it, the count or request is still saved (it is the physical truth). Then:
   - the centre or request gets the issue *Reported below commitments*, so `free` is `null` and new pickups and claims there are refused (`reconciliation_required`)
   - every linked active delivery is flagged `RECONCILIATION_REQUIRED` with a cause. Its custody is unchanged
   - nothing is cancelled, reduced or reassigned automatically
10. **Exceptions clear themselves only when the cause is gone.** After every accepted command, `settle()` clears an exception whose count or request is back within commitments, for example after a coordinator adjusted or cancelled a reservation. This happens in the same write.
11. **One active delivery per volunteer, one delivery per pickup, unique delivery IDs.** Trips are keyed by volunteer code. A pickup and its delivery point at each other.

## Write-time enforcement

`app/invariants.py::check(doc)` runs on every candidate board **after** the business rules and **before** the conditional write. Any violation rejects the write with 409 `invariant`. Nothing is repaired silently. It checks:

- hub and site quantities and `returned_pending` are non-negative ints
- every active delivery has an int `qty ≥ 1`, `delivered ≥ 0`, `returned ≥ 0` and `remaining ≥ 0`
- custody and status agree (`CUSTODY_STATUS`), and no active delivery is in a final status
- a delivery in custody `reserved` has nothing delivered or returned
- a delivery in custody `moving` with nothing remaining is not left open
- delivery IDs are unique, and no ID is both active and closed
- closed deliveries satisfy `delivered + returned ≤ qty`
- pickups have a valid status and `quantity ≥ 1`. A reserved or collected pickup has its delivery, an open, cancelled or expired one holds no assignment, and each pickup is linked to at most one delivery
- volunteer capacity is an int ≥ 1

## Reservation flow

```mermaid
flowchart LR
    C["count 40<br/>on hand 40"] --> P["pickup PK-1 (15)<br/>posted 15 · available 40"]
    P --> CL["claim PK-1<br/>reserved 15 · available 25<br/>on hand 40 (unchanged)"]
    CL -->|pick 15| T["on hand 25 · reserved 0<br/>in transit 15"]
    CL -->|"cancel / review: not collected"| R["reserved 0 · available 40<br/>pickup reopened or expired"]
    CL -->|"adjust 15 → 10"| A["reserved 10 · available 30"]
    T -->|"receive 9"| PD["in transit 6 · delivered 9<br/>shelter outstanding −9"]
    PD -->|"receive 6"| D["DELIVERED<br/>15 = 15 + 0 + 0"]
    PD -->|"return 6"| RT["RETURNED<br/>15 = 9 + 0 + 6<br/>centre: recount required"]
```

The numbers in the diagram illustrate the arithmetic only. They are not records.

## Partial delivery reconciliation

```mermaid
flowchart TB
    M["IN_TRANSIT<br/>picked 20 · remaining 20"] -->|"receive 12 (shelter confirms)"| P1["PARTIALLY_DELIVERED<br/>delivered 12 · remaining 8"]
    P1 -->|"receive 12 again"| X1{{"409 quantity<br/>only 8 remain"}}
    P1 -->|"same request ID resent"| DUP["200 duplicate<br/>nothing applied twice"]
    P1 -->|"receive 8"| D["DELIVERED<br/>20 = 20 + 0 + 0"]
    P1 -->|"shelter can take no more"| CH{"coordinator decides"}
    CH -->|"redirect (reason, verified destination)"| RD["still PARTIALLY_DELIVERED<br/>new destination · custody unchanged"]
    CH -->|"return_start (reason)"| RP["RETURN_PENDING<br/>still with the volunteer"]
    RP -->|"return 8 (physically back)"| RT["RETURNED<br/>20 = 12 + 0 + 8<br/>centre flagged for recount"]
```

A partial receipt never completes a delivery. A receipt larger than the shelter's outstanding request is refused (`insufficient_demand`), so a receipt can never push demand below zero.

## What is not done

- **No automatic stock movement.** A return does not add to *on hand*, an expiry does not release goods that may have left, and a demand cut does not reassign loads in transit.
- **No cross-item arithmetic.** Only blankets are recordable. Other item types stay disabled.
- **No demand from attendance.** `sites[k].quantity` is set only by a `request` the shelter confirmed.
