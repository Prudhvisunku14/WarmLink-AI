# Dynamic reallocation (Phase 5B.1)

Operations change after a plan is made. A volunteer withdraws, stock is recounted, an urgent requirement appears. WarmLink now notices, recalculates the plan once, and shows the Duty Officer **what changed and what it recommends**. It never changes a confirmed assignment by itself.

## The one rule

> **Nothing here moves a reservation or custody until an officer approves it.** Recommendations are derived. A reserved delivery stays locked to its volunteer until an officer reallocates it with the ordinary `reallocate` command, which re-checks everything and writes an audit record. Collected goods are never touched.

## What counts as an event

Found by comparing the records behind the plan the officer last reviewed (the **reference**) with the records now:

| Event | Example |
|---|---|
| `volunteer_withdrew` | A volunteer withdraws or their shift ends |
| `availability_changed` | Capacity, shift start or end, or busy state changes |
| `new_volunteer` | A volunteer registers availability |
| `stock_change` | A collection point is recounted |
| `requirement_change` | A shelter's uncommitted requirement changes |
| `new_urgent_requirement` | An urgent requirement appears |
| `new_pickup`, `pickup_closed` | A pickup is posted, claimed, cancelled or lapses |
| `deadline_change` | A pickup's pickup or delivery deadline moves |
| `route_unavailable`, `route_restored` | A route is marked unavailable or restored |
| `supplier_unavailable`, `supplier_restored` | A supplier's availability changes |
| `partial_fulfilment` | A delivery is received in part |
| `traffic_changed` | Demo Mode only: the **simulated** traffic scenario changed (never described as live) |

Time passing is **not** an event: the comparison ignores the clock, so the panel does not flicker as minutes go by.

## What the officer sees (Command Centre, Allocation Optimisation, Route Intelligence)

A **Reallocation** panel, only when something changed:

* the **events** that changed;
* **tiles**: planned blankets before → after, blankets lost, blankets recovered or newly placed, extra distance, extra time, shelters affected;
* a **table of changes**: for each pickup whose recommendation moved, the previous volunteer, the updated one, the shelter affected, the extra distance and time, up to three alternatives, and a one-sentence explanation;
* **alerts for reservations that look undeliverable**: for example a confirmed volunteer's shift ended, the supplier became unavailable, the requirement fell below the reserved quantity, or a route closed. Each alert is marked **Reservation locked**, lists the volunteers who could take it over, and has a button that opens the Reallocate form for that delivery with the candidate filled in;
* the last decisions made.

Buttons: **Review revised plan**, then **Approve reallocation** or **Reject**. Approve and Reject are disabled until the plan has been reviewed.

## What Approve and Reject mean

| Action | Effect |
|---|---|
| **Approve** | The revised plan becomes the new reference. Written to the audit log (`reallocation_approved`) with the number of changes, blankets lost and recovered. **No reservation, assignment or custody is changed by this.** To move an actual delivery, the officer uses the Reallocate form on an alert. |
| **Reject** | The proposal is hidden until the records change again (`reallocation_rejected` in the audit log). Nothing else changes. |
| **Reallocate** (the form) | The ordinary `reallocate` command: release and re-reserve in **one atomic write**. The new volunteer passes the same eligibility check as any assignment; a reason is required; only a **reserved, not yet collected, single** delivery qualifies. |

If the records changed while the officer was reviewing, Approve or Reject answers **409 `stale_proposal`** and the panel tells the officer to review the latest proposal. A decision can never be applied to records the officer did not see.

## Debounce

A burst of changes is answered once, for the last of them. While records are still changing (within `DEBOUNCE_S` = 2 s of the last change) the endpoint replies `pending` with `debounced: true` and starts no recalculation; the panel polls and shows "The records are still changing. The plan is recalculated once, when they settle." The first request after a quiet period is never held back.

## Affected components only

The recalculation re-solves the allocation on a frozen snapshot (exact and fast; see [performance-improvements.md](performance-improvements.md)) and then compares assignment by assignment. The reported changes are limited to pickups whose recommendation actually moved. Travel times are rebuilt from the provider's cached route legs, so a leg whose two ends did not move is not searched again.

## What-If stays read-only

The What-If Simulator works on a copy of a snapshot and never writes. Dynamic reallocation's `GET` is read-only too. The only writes are the officer's explicit decisions and the `reallocate` command.

## Endpoints

| Endpoint | Role | Returns / does |
|---|---|---|
| `GET /api/routes/reallocation[?wait=1]` | Duty Officer | `reference`, `current`, `proposal` (`events[]`, `changes[]`, `totals`), `alerts[]`, `digest`, `dismissed`, `has_changes`, `decisions[]`, or `{pending, debounced, retry_after_s}` |
| `POST /api/routes/reallocation` | Duty Officer | Body `{"decision": "approve"|"reject", "digest": "<from GET>"}`. `409 stale_proposal` if the records moved |
| `POST /api` action `reallocate` | Duty Officer | `{delivery, driver, reason, manual_verification?}`; the form passes `delivery_rev` so unrelated board changes do not reject it, while a changed delivery does (`delivery_changed`) |

## Demonstration

Scenario **T** (a confirmed volunteer withdraws) and **V** (a recount cuts a supplier's stock) compute their before/after from the same reallocation engine and leave the records in a state this panel reports; **Y** (a backup prevents an allocation loss) shows the backup analysis and the recalculated plan. None of the numbers is typed in. Scenario **U** and **Z** switch the simulated traffic and the panel lists `traffic_changed`.

## Verification

`tests/test_reallocation.py` (23 tests): each event kind is detected and an unchanged board yields none; the first view is the reference and proposes nothing; a withdrawal is detected and changes nothing on the board; replaced changes carry the previous and updated volunteer, cost and alternatives; **the recommendation equals a fresh exact plan for the new records**; a burst of changes is answered once; approving makes the revised plan the new reference and is audited; rejecting hides that proposal until the records change; a decision on an old proposal is refused; a withdrawn volunteer raises an alert and the reservation stays locked; an approved reallocation moves the load in one write and is recorded; the new volunteer must pass the same checks as an assignment; collected goods are never reallocated; two officers cannot move the same load twice; one stop of a multi-stop trip cannot be moved alone; an unrelated board change does not reject a reallocation that carries its delivery revision, while a stale delivery revision is refused. Browser check: `tools/browser_phase5b1.py` (withdrawal → review → approve → audit → alert → reassign).

## Limits

* Until an officer's first Approve, the reference is the plan as first computed in this server session and is held in memory; restarting the server starts the comparison afresh from the then-current plan.
* The recalculation re-solves the whole plan and then reports only what moved; it is not an incremental repair algorithm.
* Reallocation is **before collection** only. After collection, custody changes only through an explicit deliver, redirect or return.
* Estimated durations; no live traffic.
