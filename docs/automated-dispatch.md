# Automated dispatch

Written for: Duty Officers and engineers who want to know what the planner does on its own after an approval, and the lines it will not cross.

Implementation: [app/dispatch.py](../app/dispatch.py), called from [app/automation.py](../app/automation.py) (`run_dispatch`, `board_changed`). Tests: `DemoWorld` in [tests/test_phase5b2.py](../tests/test_phase5b2.py).

## What it does

After something changes that can alter the plan (a request is verified, a supplier count is published, an officer approves a held count) the automation waits 1.5 seconds, collapsing a burst of changes into one run, and then:

1. Reads the board: usable stock at each collection point, verified and uncovered demand at each shelter, and the pickups already posted.
2. Takes the unified geographic allocation (the same one the Command Centre shows) and lists, for every open pickup, the planned volunteer, the backups and how comfortable the margin is. These are the **recommendations** (codes only, officers only).
3. Finds combinations of (shelter, collection point, quantity) that are still uncovered. Shelters are ordered most urgent first and each shelter tries its three nearest collection points; the first layer of every shelter is tried before any second layer, so one busy shelter cannot crowd the others out of a run. At most 16 combinations are simulated per run.
4. For each combination **simulates** the post on a deep copy of the board (`plan.apply`), re-solves the allocation on the copy, and accepts it only if:
   * the board's own validation accepts the pickup (stock, demand, windows, no outstanding recount);
   * at least one registered, eligible volunteer can reach the collection point and the shelter inside the windows (capacity, route feasibility, deadlines and existing commitments are all part of that solve);
   * that volunteer is actually assigned by the new plan, not merely eligible;
   * every pickup that was planned before is still planned afterwards (no regression);
   * the best volunteer would arrive at least 15 minutes before the delivery deadline.
5. In `post` mode, creates the pickup as an **unclaimed, open** pickup through the ordinary `pickup` command, at most five per run. In `recommend` mode the same finding is listed under **Dispatch** and an officer posts it with one action ("Post this pickup"); the board checks it again at that moment. In `off` mode nothing runs.

Declined combinations are shown with their reason ("all volunteers needed for pickups already planned", "the shelter's receive-by time is too close", ...), so an officer can see why nothing was posted.

## What it never does

* It never claims a pickup for a volunteer, assigns one, reserves stock, or moves custody. The volunteer's own `claim` command is the only way a pickup becomes a reservation, and it stays atomic: the board commits with a conditional write, so when several volunteers claim the same pickup at once exactly one succeeds and the others are told it was claimed first. A test fires four claims at one automatically posted pickup together and checks that at most one is accepted.
* It never posts a pickup the board would refuse, a pickup nobody can serve, or one that would push an already-planned pickup out of the plan.
* It never reads or stores volunteer positions beyond what the existing planner snapshot already uses, never shows volunteers by name or location, and never makes the plan public.
* It never sends a notification. A pickup appears in the volunteers' existing Available Pickups list, exactly like a pickup an officer posted.

## Preventing duplicate pickups

The command id of a posted pickup is deterministic: a hash of the collection point, shelter, quantity, both records' reported times and the hour. The same situation planned twice in the same hour is the same command, and `dispatch_log` records the id with a unique constraint, so a repeated run, a second server thread or a retry cannot create the pickup twice. A single process-wide lock allows one planning run at a time; a second caller is told a run is already in progress. After a post, the stock and demand it covers are counted as posted, so the next run does not plan the same blankets again. Tests: re-running dispatch leaves the board unchanged, and four concurrent runs never create a duplicate pickup.

## Modes and where they are set

| Mode | Behaviour | Default |
|---|---|---|
| `off` | No planning | |
| `recommend` | Lists opportunities and recommendations; an officer posts | Live |
| `post` | Posts unclaimed pickups that pass every check | Demo |

Set with `WARMLINK_AUTO_DISPATCH` or, per installation, on the Approval Automation Settings card. `WARMLINK_AUTOMATION=off` forces `off`. Live defaults to `recommend` because posting pickups is an operational decision that an installation should choose deliberately.

## Failure behaviour

An exception stops the run, writes `dispatch_error` to the audit trail and leaves the board exactly as it was. A refused command marks the log entry `refused` with the board's reason. The Dispatch tab shows the last run, the log of posted and refused pickups, and any error.

## Demo

The "Automatic pickup opportunity" scenario registers a small simulated crew of volunteers near a collection point, adds a shelter requirement through an authorised link, and runs dispatch focused on that shelter. The "A volunteer claims an automatic pickup" scenario then claims it as a simulated volunteer through the same atomic command. Both are labelled SIMULATED.
