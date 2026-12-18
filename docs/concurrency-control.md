# Concurrency control

Phase 3 · 17 December 2026. This document covers how WarmLink keeps one consistent operational board while several coordinators and volunteers write to it at the same time.

Related: [inventory invariants](inventory-invariants.md) · [delivery state machine](delivery-state-machine.md) · [API contracts](api-contracts.md) · [database schema](database-schema.md).

## The unit of consistency

All operational records (collection centres, shelter requests, volunteer availability, shared pickups, deliveries, history, receipts and the audit log) live in **one versioned JSON document**, the board. Every write replaces the whole document with a **conditional write on its revision**:

| Backend | Read | Commit |
|---|---|---|
| SQLite | `SELECT ver, body FROM liveboard WHERE id = 1` | `UPDATE liveboard SET ver = :new, body = :body WHERE id = 1 AND ver = :old`, succeeds only if exactly one row changed |
| DynamoDB | `GetItem pk = WARM#live-counts-v2` (strongly consistent) | `PutItem` with `ConditionExpression: ver = :old`. A `ConditionalCheckFailedException` means another writer won |

Every quantity that a claim touches (pickup status, the delivery, hub stock, site demand and volunteer availability) is in the **same item**. A single conditional PutItem is therefore already atomic across all of them, so `TransactWriteItems` is not needed. If a later phase splits records into separate items, the same validation would commit through `TransactWriteItems` with one `ConditionCheck` or `Put` per record revision. That split is not built.

There is **no read-then-write without protection**. `execute()` reads the board, applies the command in memory, checks the invariants and commits only if the revision it read is still current. If the commit fails, it re-reads and re-validates **every rule** against the fresh board before trying again.

## Two levels of optimistic concurrency

| Level | Field the client sends | Used by | On mismatch |
|---|---|---|---|
| Board revision | `version` | `count`, `request`, `ride`, `withdraw`, `reserve`, `pickup`, `available`, `unavailable` | 409 `stale_revision`: the form keeps its entries and asks for a fresh confirmation |
| Record revision | `pickup_rev` (plus `version`) | `claim`, `pickup_cancel`, `reopen` | 409 `pickup_changed` only if **this pickup** changed |
| Record revision | `delivery_rev` (plus `version`) | `cancel`, `adjust`, `review`, `pick`, `receive`, `redirect`, `return_start`, `return` | 409 `delivery_changed` only if **this delivery** changed |

A record-revision command may carry an older board `version` (it must not be newer than the stored one). The server **rebases** it: the command is re-validated against the current board, and only its own record revision must match. A volunteer confirming a pickup is therefore not rejected because somebody recounted an unrelated centre. If the delivery itself moved on, for example because another device already recorded the pickup, the reply is `delivery_changed` and not a silent second application.

`execute()` retries the conditional write up to **6 times** for rebasable commands and **2 times** otherwise. When all attempts lose it returns 409 `contention`. Nothing is half-written, because a lost attempt never saved anything.

## Simultaneous claims on one shared pickup

A shared pickup (`PK-…`) is visible to every registered volunteer. Exactly one may claim it.

```mermaid
sequenceDiagram
    autonumber
    participant A as Volunteer A
    participant B as Volunteer B
    participant S as execute()
    participant D as Board (rev 7)
    A->>S: claim PK-1 {version 7, pickup_rev 1, id a1}
    B->>S: claim PK-1 {version 7, pickup_rev 1, id b1}
    S->>D: read rev 7 (for A)
    S->>D: read rev 7 (for B)
    Note over S: both pass every rule in memory:<br/>pickup open, volunteer free, capacity,<br/>free stock, uncommitted demand, windows, pickup_rev
    S->>D: A: UPDATE … WHERE ver = 7 → rev 8 ✔
    S->>D: B: UPDATE … WHERE ver = 7 → 0 rows ✘
    S->>D: B: re-read rev 8, re-validate
    Note over S: PK-1 status is now "reserved" by A
    S-->>A: 200 reason ok · DL-… reserved
    S-->>B: 409 reason pickup_claimed<br/>"Another volunteer claimed this pickup first.<br/>Nothing was reserved for you."
    S->>D: conflict log += {claim, pickup_claimed, PK-1, rev 8}
```

Outcomes that the tests check:

- exactly one 200, and every other claimant gets 409 `pickup_claimed`
- the stock is reserved once: `committed` at the centre rises by the pickup quantity once
- there is one delivery, one assignment and no negative quantity
- every caller receives the **same** final board revision, so their views converge
- the claimant who already holds the pickup gets `already_yours`, not "someone else won"

A volunteer whose claim fails on an **unrelated** change to the pickup (for example a coordinator reduced its quantity) gets `pickup_changed` with the new details, which is not the same as `pickup_claimed`.

### Claim validation order

`plan._claim` checks, in this order, and stops at the first failure:

1. pickup ID exists (`not_found`)
2. pickup status: reserved or collected → `pickup_claimed` / `already_yours`; anything else not open, or past its pickup deadline → `invalid_transition`
3. volunteer has registered availability (`volunteer_unavailable`), has no other active delivery (`volunteer_busy`), and the availability window covers the pickup deadline
4. carrying capacity ≥ pickup quantity (`capacity`)
5. collection centre has no open issue (`reconciliation_required`) and free stock ≥ quantity (`insufficient_stock`)
6. shelter request has no open issue and uncommitted demand ≥ quantity (`insufficient_demand`)
7. the pickup and delivery deadlines still fit the count and request windows (`window`)
8. `pickup_rev` matches (`pickup_changed`)

Status comes before revision on purpose. A loser whose `pickup_rev` is stale because the winner bumped it must be told "already claimed", not "something changed".

## Idempotency

Every write carries a client-generated request ID (`id`, 8–64 of `[A-Za-z0-9_-]`). The browser creates it **once per form opening** and keeps it across retries of the same intent.

| Situation | Result |
|---|---|
| Same ID, same body, already committed | 200, `reason: duplicate`, `message: "Already processed. …"`. Nothing applied again |
| Same ID, **different** body | 409, `reason: request_id_reused`. Nothing applied |
| Same ID sent by three threads at once | One commits; the others lose the conditional write, re-read, find the receipt and return `duplicate` |
| Response lost (timeout, refresh, tab closed) | The browser keeps the pending ID in `sessionStorage` and asks the server with the read-only `status` action. It **never resubmits** a stale intention on its own |
| Reply lost, then the user edits the form and confirms | Same ID, different body → 409 `request_id_reused`. A receipt exists only for a **committed** write, so this means the first submission was applied. The form is blocked ("already saved … the changed entries were not applied") and does **not** resend under a new ID. The user opens a new form if another change is still needed |
| Stale revision, then the user reviews and confirms | Nothing was committed under the ID, so the same ID is re-sent with the new revision and applied once |

The body is hashed as the SHA-256 of the canonical JSON (sorted keys) of the whole command, including `version` and the record revision.

**Retention.** The board keeps receipts for the **last 128 accepted writes** (`RECEIPT_LIMIT`). The browser keeps a pending ID for **6 hours** (`warmlink.pending.v1` in `sessionStorage`, per tab). After a receipt has been evicted, a replay cannot apply twice. It carries an old board `version` (non-rebasable commands get `stale_revision`) or an old record revision (`pickup_changed` / `delivery_changed`, or `invalid_transition` because the record has moved on). `tests/test_phase3.py::ProtocolConcurrency::test_F_replay_after_receipt_retention_still_rejected` checks this.

### Client behaviour (`web/forms.js`)

```mermaid
stateDiagram-v2
    [*] --> Editing: open form (new request ID)
    Editing --> Sending: Confirm (button disabled, one request in flight)
    Sending --> Done: 200 ok / duplicate
    Sending --> Editing: 409 stale_revision, pickup_changed, delivery_changed<br/>(entries kept, confirmation unticked, new revision shown)
    Sending --> Blocked: 409 pickup_claimed, already_yours,<br/>invalid_transition, not_found, request_id_reused
    Sending --> Unknown: network error / no reply
    Unknown --> Sending: Retry (same ID)
    Unknown --> Checked: close, refresh or back online → status(ID)
    Checked --> Done: committed
    Checked --> Editing: not_found (user decides again)
    Blocked --> [*]: "Close and show the latest board"
    Done --> [*]: board refreshed, other tabs told by BroadcastChannel
```

- **Double-click and repeated submit:** `F.sending` allows one request in flight per form. The button is disabled with `aria-busy`.
- **Multiple tabs:** a successful write posts the new revision on the `warmlink-board` BroadcastChannel. Other tabs refresh at once, and an open form there notes "Another tab has since saved revision N; you will be asked to review if it affects this form".
- **Browser refresh after a lost response:** on load (and on the `online` event), `checkPending()` asks `status` for each remembered ID. It reports committed or not committed, and never re-sends.
- **Server authority:** the browser's validation only mirrors `plan.py`. Every rule is enforced again on the server.

## Rejected-write log

Each 409 is recorded **outside** the versioned board, so a rejected write can never change the board revision or race with a real write:

| Backend | Record | Write |
|---|---|---|
| SQLite | table `write_conflicts(n INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT, body TEXT)`, trimmed to the newest 500 | plain `INSERT` |
| DynamoDB | item `pk = CONFLICTS#YYYY-MM-DD` (IST day), attribute `entries` (list) | `UpdateItem SET entries = list_append(if_not_exists(entries, :empty), :new)` with `ConditionExpression: attribute_not_exists(entries) OR size(entries) < :cap` |

An entry holds `{time, action, reason, revision, pickup?, delivery?}`. It contains no team code, no free text and no request body. The Command Centre's "Conflicting claims (24 h)" tile and the Activity History "Rejected writes" filter read from it. If the log is unavailable, the board still loads.

## Public data refresh during an operational write

Public records (`PUBLIC#…`, `public_feed`) are separate items or rows. `sync()` never reads or writes the board, so a weather or shelter refresh cannot bump the board revision or invalidate an open form. Test R runs `sync()` in a thread at the same time as a board write and checks that the write commits at the expected revision.

## Expiry without a second scheduler

Expiry is **derived on read**. `view()` marks a reservation as `expired` when its `expires` time has passed. Nothing is released automatically, because expired goods may already be with a volunteer. `plan.expiry_report(doc, now)` is a pure, read-only listing. The existing single EventBridge `ScheduleV2` (`RefreshState`, disabled by default) calls it in the `{"scheduled": true}` branch and logs the result. No second scheduler and no automatic write exist. A coordinator resolves each expired reservation with `review` after checking where the goods physically are.

## What has been verified, and how

| Tier | What it proves | Where |
|---|---|---|
| Storage | N threads write at the same revision through a barrier and exactly one commits. Stale writers are refused. The conflict log does not touch the board | `StorageConcurrency` |
| Protocol | `execute()` retry, rebase, idempotency, lost response and receipt eviction, with `plan.apply` replaced by a probe so that **no business data is created** | `ProtocolConcurrency` |
| Rules | Transition table, `ALLOWED`, invariant checker, rejections on an empty board, DynamoDB code path against an in-memory emulator | `LifecycleRules`, `InvariantChecker`, `EmptyBoardRejections`, `DynamoCodePath` |
| Business | Real claims, stock and receipts | **Pending.** Runs only with authorised records (`tools/verify_authorised.py`) |

The protocol tests prove the concurrency mechanism. They do not prove that the business rules produce the right figures for real stock. That needs the authorised-record run.
