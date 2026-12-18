# Multi-stop trips (Phase 5B.1)

One volunteer can now collect several loads from **one collection point** and deliver them to **several shelters** in a single trip. Before this phase a volunteer carried one pickup to one shelter, so three small loads from the same supplier needed three volunteers.

## What a multi-stop trip is

* **One collection point, one collection.** The volunteer collects every load of the trip at the same place, once.
* **Ordered deliveries.** Then they deliver to the shelters in the order the planner chose.
* **Each stop is an ordinary delivery.** A trip is not a new kind of record: each stop is a normal delivery with its own id, its own receipt and its own state. The first stop sits under the volunteer's code, later ones under `<code>~2`, `<code>~3`, … A small `journeys` record ties the stops together (`doc["journeys"][JR-…]`: driver, collection point, stops, total load, who created it and why).
* **Old single deliveries are unchanged.** A board with no `journeys` key is upgraded in place (`plan.upgrade`), and every existing command works exactly as before.

## The problem it solves

A vehicle-routing problem with time windows (VRPTW), kept deliberately small:

| Constraint | Checked |
|---|---|
| Combined load ≤ vehicle capacity, **at every point of the trip** (it only falls as loads are dropped) | Yes |
| Collection happens inside the supplier's window and before the pickup deadline | Yes |
| Each shelter's delivery deadline | Yes, per stop |
| The volunteer's shift, availability window and journey-distance limit | Yes |
| Collection before delivery; no delivery before the goods are collected | Yes (structural) |
| Stock and shelter requirement are reserved once per stop; no duplicate reservation; no negative inventory | Yes (the same atomic checks as a single claim) |
| Several **collection** points in one trip | **No** (out of scope; see below) |

Loading n loads takes `loading_min` for the first and half of it for each further load; handover at each shelter takes `handover_min`. Both are configurable **assumptions**, not measurements.

## How the planner works

`app/multistop.py` is a pure function of a frozen snapshot. It writes nothing.

1. **Order.** For a fixed set of stops the best delivery order is found **exactly** by trying every order when there are at most six stops (720 orders). Beyond that it uses cheapest insertion followed by 2-opt. An order is scored lexicographically: finish earliest, then travel least. It is feasible only if every rule above holds.
2. **Start from the single-delivery optimum** of the geographical optimiser (proven optimal where it says so).
3. **Cover.** A pickup the single plan could not place is inserted into an existing trip from the same collection point if the combined trip stays feasible (cheapest added distance first, largest load first).
4. **Consolidate.** Two trips from the same collection point become one if one of the two volunteers can carry both without breaking a rule and the combined distance is not longer. That frees a volunteer, who then stays available as a backup.

Steps 3 and 4 are local search over feasible plans, so the result is **never worse in blankets than the single-delivery plan** and **never breaks a constraint**. They are heuristics: the result is feasible, not claimed optimal, and the screen says so ("heuristic"). The planner proposes trips of up to four stops; an officer can assign up to six.

## Commands

All are board commands that go through the same validation, idempotency and revision checks as every other command.

| Command | Who | What it does |
|---|---|---|
| `journey_claim` | Volunteer | Reserves all the stops for themself, or none |
| `journey_assign` | Duty Officer | Reserves all the stops for a chosen volunteer, with a reason and, if needed, an officer-confirmed manual verification |
| `journey_pick` | Volunteer, supplier or Duty Officer | Confirms collection of the whole trip in one write; each stop keeps its own record |
| `journey_cancel` | Volunteer or officer | Releases every stop, only while nothing has been collected |
| `reallocate` | Duty Officer | Moves **one reserved, uncollected, single** delivery to another volunteer (release and re-reserve in one write) |

* **All or nothing.** Every stop passes the same checks as a single claim; the combined load must fit; any failure rejects the whole command.
* **One active trip per volunteer.** A volunteer with a trip cannot claim another.
* **The eligibility gate runs first.** The officer's assignment and the volunteer's claim go through the same shared eligibility service (`app/eligibility.py`) *before* the atomic write; the write then re-checks stock, capacity and ownership. Slow routing never runs inside the database transaction.
* **Manual verification** is possible only where the journey could not be checked automatically (for example a starting location that is not confirmed), only with the officer's confirmation and a written reason, and it is audited.

## Receipts, partial deliveries, cancellation, return

* **Per-stop receipts.** Each shelter confirms its own delivery. A trip is finished when every stop is finished.
* **Partial receipt.** A shelter that accepts less than was delivered leaves the remainder with the volunteer (state `PARTIALLY_DELIVERED`, see [delivery-state-machine.md](delivery-state-machine.md)); delivered, in transit and outstanding stay consistent for the stop and for the trip, and the remainder is then redirected or returned by an explicit action.
* **Cancellation.** Possible only before collection. After collection the goods are delivered, redirected or returned, never cancelled.
* **Return.** Goods that cannot be delivered are returned to the collection point by the normal return flow.
* **Never auto-redistributed.** WarmLink does **not** move collected goods to another shelter or volunteer by itself. Custody changes only by an explicit, confirmed action.

## What each role sees

* **Duty Officer** (Route Intelligence): proposed trips with the volunteer, ordered stops, load against capacity, spare capacity, distance, time, finish time, the trips and distance saved against single deliveries, and the volunteers freed. Assign a trip with one confirmation.
* **Volunteer:** a **Recommended trip** card before claiming, with shelters by area, the load, remaining room, a distance **band** and a five-minute time, and *no* collection-point name or position. After claiming: the ordered stops, a numbered map, ETAs, the current destination, "collect whole trip", per-stop delivery confirmation and remaining deliveries.
* **Supplier:** one **handover** for the whole trip on Handover Confirmation, listing each load and shelter, so the supplier confirms once. Outstanding commitments and the assigned volunteer are shown per trip.

## Verification

| Claim | Evidence |
|---|---|
| The exact delivery order is optimal for ≤ 6 stops | Compared with an independent enumeration in `tests/test_multistop.py` |
| Capacity, deadlines and collection-before-delivery hold | Unit tests with tight and loose instances (41 tests) |
| No duplicate reservation, no negative inventory, atomic all-or-nothing | Tests that a failing stop rejects the whole trip, that a pickup cannot be reserved twice, and that two officers assigning the same volunteer at once produce one reservation |
| Old single deliveries and old boards keep working | Compatibility tests |
| The planner never lowers blankets and never breaks a constraint | Consistency tests over seeded instances (`test_the_plan_is_consistent_and_never_loses_blankets`) |
| Benefit on real-shaped data | Demonstration scenarios S and W, and the benchmark in [performance-improvements.md](performance-improvements.md). Simulated data, not real operations |

## Limits

* **One collection point per trip.** A trip that picks up at two suppliers needs the extra proof that stock, timing and custody stay correct at each pickup. Not implemented.
* **Heuristic grouping**, not a proven optimal VRPTW solution.
* **Estimated durations** (road-class speeds, no live traffic).
* **One stop of a trip cannot be reallocated alone;** release the trip and plan it again.
