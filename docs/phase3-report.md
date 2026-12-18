# Phase 3 report: concurrency, inventory consistency and delivery lifecycle

Team BOOMERS · AWS Winter Hacks 2026 · 17 December 2026

Phase 3 adds the following on top of the Phase 2 dashboards, which are unchanged in scope:
- shared pickups that many volunteers can see and exactly one can claim
- idempotent writes
- a separated inventory ledger
- an enforced delivery state machine with partial receipts
- coordinator-controlled handling of demand changes, expiry and returns

No synthetic inventory, donation, volunteer, delivery or demand was created. `live-counts.sqlite` was never opened by any test. Nothing was pushed or deployed.

Design documents: [concurrency control](concurrency-control.md) · [inventory invariants](inventory-invariants.md) · [delivery state machine](delivery-state-machine.md) · [database schema](database-schema.md) · [API contracts](api-contracts.md) · [architecture](architecture.md).

## 1. Features implemented

| Area | What works |
|---|---|
| Shared pickup | `pickup` posts a quantity from one verified count to one confirmed request with pickup and delivery deadlines. It is checked against stock and demand that is neither reserved nor already posted. `pickup_cancel` (with a reason) and `reopen` (after a fresh check) are supported |
| Volunteer availability | `available` / `unavailable`: capacity and a time window, by volunteer code only |
| Atomic claim | `claim` validates the pickup, its status, volunteer availability, capacity, stock, demand, windows and revision, in that order, then commits with one conditional write. Losers get 409 `pickup_claimed` with a clear message. An unrelated change gets `pickup_changed` |
| Idempotency | Request ID plus a SHA-256 of the body. A duplicate gets 200 `duplicate`, and the same ID with a different body gets 409 `request_id_reused`. A read-only `status` action lets a refreshed browser learn whether a lost write was committed, without resubmitting |
| Record-level revisions | `pickup_rev` / `delivery_rev` let a command be rebased over unrelated board changes. Every rule is re-checked on each attempt |
| Inventory ledger | On hand, reserved, posted, available, in transit, delivered, returned, returned awaiting recount, outstanding, committed and uncommitted are kept separately. Quantities are whole numbers only. Returns never add stock |
| Invariants | `invariants.check()` runs on every candidate board before the write. A violation gives 409 `invariant` |
| State machine | 9 statuses, an explicit `TRANSITIONS` table, `ALLOWED` per command, and custody kept separate from status. Every transition records time, team code, from, to, quantity and reason |
| Partial delivery | `receive` takes 1…remaining, capped by the shelter's outstanding request. Conservation `picked = delivered + in transit + returned` holds. A partial receipt never completes the delivery |
| Demand changes | A recount or request below commitments flags the linked deliveries (`RECONCILIATION_REQUIRED`) without touching custody.<br/>• Before pickup: `adjust` / `cancel` release stock atomically.<br/>• After pickup: verified alternatives are listed, `redirect` needs a reason and a server re-check, and `return_start` / `return` are available.<br/>Exceptions clear automatically, in the same write, once the cause is gone |
| Expiry | Derived on read. `review` asks the coordinator to confirm custody (`not_collected` or `collected`). `expiry_report()` is read-only and runs from the existing single EventBridge schedule. Nothing is auto-released |
| Conflict log | Rejected writes are logged outside the board (SQLite table / DynamoDB day item), shown as "Conflicting claims (24 h)" and in Activity History → Rejected writes |
| Dashboards | Command Centre lifecycle tiles. Collection Centres: physical, reserved and free stock, pickups, returned awaiting recount. Shelter Requests: reserved, in transit, incoming, receipts, partial-receipt confirmation. Volunteer Centre: shared pickups, claim, availability, assignments. Delivery Tracking: pickups, timeline, conservation line, next steps. Activity History: state, revision, reason, IDs |
| UX safety | One request in flight per form, the same ID on retry, and form entries kept on stale revisions. Terminal conflicts block the form. A pending-request check runs after refresh or reconnect. A BroadcastChannel notifies other tabs. Reason-specific messages, confirmation ticks, and `aria-busy` while saving |

## 2. Files created

| File | Purpose |
|---|---|
| `app/invariants.py` | Pre-write inventory and lifecycle invariant checker |
| `web/fields.js` | Shared form fields (IST date, city, item, reason, team code) |
| `web/workflows.js` | Pickup, claim, availability and delivery-lifecycle forms, reason help, terminal codes |
| `tests/test_phase3.py` | 40 Phase 3 tests (29 run offline, 11 pending business scenarios) |
| `tools/verify_authorised.py` | Opt-in business verification on authorised records, run in a temporary copy |
| `docs/concurrency-control.md`, `docs/inventory-invariants.md`, `docs/delivery-state-machine.md`, `docs/phase3-report.md` | Phase 3 documentation |

## 3. Files modified

| File | Change |
|---|---|
| `app/plan.py` | Statuses, transitions, pickups, volunteers, claim, lifecycle commands, reconciliation, expiry report, `upgrade()` for legacy boards. Max-flow allocation unchanged |
| `app/service.py` | Reason codes, `status` action, rebase retries, invariant gate, receipts 64 → 128 with time, conflict log (SQLite + DynamoDB), expiry review in the scheduled handler |
| `app/operations.py` | Lifecycle totals, per-centre and per-request quantities, next steps, alternatives, pickup rows, new action kinds |
| `template.yaml` | `dynamodb:UpdateItem` added (conflict log). Still one schedule |
| `web/forms.js`, `web/store.js`, `web/app.js`, `web/validate.js`, `web/components.js`, `web/style.css` | Workflow dispatch, reason handling, pending-request check, BroadcastChannel, new validation rules, styles |
| `web/views/command.js`, `collection.js`, `requests.js`, `volunteers.js`, `deliveries.js`, `delivery-ui.js`, `activity.js`, `inventory.js` | Phase 3 sections, added on top of the Phase 2 views |
| `tools/browser_check.py` | 15 Phase 3 browser checks |
| `README.md`, `docs/architecture.md`, `docs/database-schema.md`, `docs/api-contracts.md` | Updated for Phase 3 |

The 10 workspaces, public monitoring, both public sources, the max-flow planner, legacy links and all Phase 1 and Phase 2 tests are preserved.

## 4. Database changes

- **New SQLite table** `write_conflicts(n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, body TEXT)`, created with `IF NOT EXISTS`. The DynamoDB equivalent is the `CONFLICTS#YYYY-MM-DD` item.
- **Board JSON additions** (all optional, so Phase 2 boards load unchanged through `upgrade()`):
  - `pickups{}`
  - `volunteers{}`
  - per trip: `status`, `rev`, `reserved_qty`, `delivered`, `returned`, `expires`, `events`, `receipts`, `redirects`, `exception`, `pickup`
  - custody `returning`
  - on hubs: `returned_pending`, `reason`
  - extended history entries and log fields
  - receipts gain a time
- No migration step. Full detail in [database-schema.md](database-schema.md).

## 5. Concurrency mechanism

All records a claim touches are in one board item, so one conditional write (`UPDATE … WHERE ver = ?` / `PutItem … ConditionExpression ver = :old`) commits them atomically. `TransactWriteItems` would be needed only if records were split across items, and that split is not built.

A losing writer re-reads and re-validates every rule, up to 6 attempts for record-revision commands and 2 otherwise. Status is checked before revision, so a loser is told "already claimed" rather than "changed". See [concurrency-control.md](concurrency-control.md) for the sequence diagram of simultaneous claims.

## 6. Inventory rules

Available = on hand − uncollected reservations. Uncommitted = outstanding − reserved − in transit.

- A recount replaces the count.
- A reservation lowers *available* only.
- A pickup lowers *on hand* and the reservation.
- A receipt lowers *outstanding* and *in transit*.
- Quantities are whole numbers within bounds.
- A count or request below commitments is saved and flagged, and claims there are blocked.
- Returns flag a recount and are never added back.

See [inventory-invariants.md](inventory-invariants.md), which has diagrams of reservation and partial-delivery reconciliation.

## 7. Delivery lifecycle

States: OPEN → RESERVED → IN_TRANSIT → PARTIALLY_DELIVERED → DELIVERED. The alternative paths are:
- CANCELLED, before pickup only
- RETURN_PENDING → RETURNED
- the RECONCILIATION_REQUIRED overlay, which preserves custody

Final states accept nothing. See [delivery-state-machine.md](delivery-state-machine.md) for the transition diagram, the command table and the changing-demand flow.

## 8. Tests

Commands were run on 17 December 2026 with Python 3.12 on Windows 11.

| Suite | Ran | Passed | Failed | Skipped |
|---|---|---|---|---|
| Full unit suite `py -3.12 -X utf8 -m unittest discover -s tests` | 106 | 90 | 0 | 16 |
| of which `tests/test_phase3.py` | 40 | 29 | 0 | 11 |
| Browser checks `tools/browser_check.py` (Chrome headless, 390/768/1024/1440 px) | 108 | 108 | 0 | 0 |
| `tools/verify_authorised.py` with no authorised records | 11 scenarios | 0 | 0 | 11 **PENDING** (exit code 2) |

The 16 skipped unit tests, **none of which counts as passed**:

- 11 Phase 3 business scenarios (B, C, G, I, J, K, L, M, N, O, P on authorised records): **pending, no authorised records**
- 2 Phase 2 authorised-record tests: pending
- 2 live public-source tests: opt-in (`WARMLINK_LIVE=1`)
- 1 browser test wrapper: opt-in

### Verification tiers, reported separately

| Tier | Tests A–R covered | Result |
|---|---|---|
| **Storage-level** | A (8 barrier-synchronised writers, one revision), conflict log separate from the board, DynamoDB conditional put and append against an emulator | Pass |
| **Protocol-level** (`execute()` with the business rules replaced by a probe: no business data) | B, C, D (sequential and 3-way race), E, F (lost reply, receipt eviction), R, rebase vs stale | Pass |
| **Rule-level** (pure functions) | H (9 invalid transitions + final states), quantity guards, Q (conservation arithmetic), invariant checker (10 broken structures), empty-board rejections for every new command, legacy board, scheduler read-only, one schedule | Pass |
| **Business-level** (authorised records) | B, C, G, I, J, K, L, M, N, O, P, plus Q audited after each | **Pending, not run.** No authorised records were available |
| **Browser** | Lifecycle tiles, shared-pickup sections, form validation, double-click, retry ID, reused ID blocks the form, terminal conflict, lost reply after refresh, other-tab notice, conflict log, board unchanged | Pass (108/108, twice in a row) |
| **Authorised data** | — | Pending |

No end-to-end business verification is claimed. The protocol tests prove the commit mechanism, not the business figures.

## 9. Concurrency evidence

Printed by the suite:

```
[evidence] B-protocol: 6 writers on revision 0 -> 1 commit, 5 conditional writes refused, losers' reasons ['pickup_claimed', 'pickup_claimed', 'pickup_claimed', 'pickup_claimed', 'pickup_claimed']
```

Further results:
- Test A: 8 threads released by a barrier at the same revision gave exactly 1 commit and 7 refusals, and the stored revision is 1.
- Test D (race): 3 threads with the same request ID gave 1 application and 2 `duplicate` replies.
- Test F (eviction): after 129 later writes have pushed the receipt out, a replay is refused with `stale_revision`.
- Test R: `sync()` running concurrently with a board write leaves the board revision exactly +1.

## 10. Browser verification

`py -3.12 -X utf8 tools\browser_check.py` drives headless Chrome on a temporary database at 390, 768, 1024 and 1440 px. Form submissions in the Phase 3 section are intercepted, so nothing is written, and the final check confirms that the board revision is unchanged. Result: **108 passed, 0 failed**, with no JavaScript errors. Screenshots are in `%TEMP%\warmlink-browser-check`.

During this phase, the documentation review found one real issue, which is now fixed:
- **Problem:** after a lost reply, editing the form and confirming again made the server answer `request_id_reused`. The old client then issued a fresh ID, which could have applied a second, stale intention.
- **Fix:** `request_id_reused` now blocks the form and explains that the earlier submission was saved. A browser check covers this.

## 11. AWS compatibility and status

- Code paths: DynamoDB conditional `PutItem` on `ver` for the board, `UpdateItem list_append` with a size condition for the conflict log, `ConsistentRead` on every read. The IAM policy adds `dynamodb:UpdateItem`. There is a single EventBridge `ScheduleV2`, which now also returns the read-only expiry review.
- **Not run:**
  - `sam validate` and `sam build`: SAM CLI not installed
  - DynamoDB Local: needs `boto3` plus Docker image `amazon/dynamodb-local` or Java 17+, and `boto3` is not installed
  - any deployment: out of scope; no paid resources were created
- The DynamoDB path was exercised only against an in-memory emulator, which is not DynamoDB verification.
- Exact commands are in the README section *DynamoDB Local*.

## 12. Limitations

- Business-level scenarios are **pending** until a team supplies authorised records.
- Team codes are self-reported audit labels, not authentication. Workspaces are not roles.
- A volunteer holds one active delivery, and a pickup cannot be split between volunteers.
- Idempotency receipts cover the last 128 accepted writes, and a pending ID is kept in the browser for 6 hours per tab. Older replays are refused by revision, not recognised as duplicates.
- The whole board is one item, with a 340 KB write limit. Finished pickups and history are capped at 200, and the log at 150.
- Expiry is shown on read and reported by the schedule. A person must act on it. No notifications are sent, by design.
- Only blankets are recordable.

## 13. Exact Windows commands

```powershell
# full offline suite
py -3.12 -X utf8 -m unittest discover -s tests -v
# Phase 3 only
py -3.12 -X utf8 -m unittest tests.test_phase3 -v
# browser checks (Chrome or Edge required)
py -3.12 -X utf8 tools\browser_check.py
# business scenarios on authorised records (temporary copy only)
py -3.12 -X utf8 tools\verify_authorised.py --records C:\path\to\authorised-commands.json
$env:WARMLINK_AUTHORISED_RECORDS="C:\path\to\authorised-commands.json"; py -3.12 -X utf8 -m unittest tests.test_phase3 -v; Remove-Item Env:WARMLINK_AUTHORISED_RECORDS
# run the app
py -3.12 run.py --open
```

## 14. Phase 4 readiness

Phase 4 is not started. The inputs it needs now exist:
- volunteers with capacity and windows
- shared pickups with one assignee
- custody and remaining quantity per delivery, so loads in transit can be held fixed
- read-only alternatives and eligible volunteers
- record revisions, so optimiser suggestions can later be applied as ordinary, safely rejected commands

`plan.allocation()` is unchanged and still pure. See [architecture.md](architecture.md#readiness-for-phase-4-not-implemented).
