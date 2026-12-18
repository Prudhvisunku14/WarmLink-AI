# Delivery state machine

Phase 3 · 17 December 2026. Source of truth: `STATUSES`, `TRANSITIONS`, `ALLOWED` and `CUSTODY_STATUS` in `app/plan.py`. The browser shows only the steps the server lists in `ops.deliveries[].next`, but every rule is enforced on the server.

Related: [inventory invariants](inventory-invariants.md) · [concurrency control](concurrency-control.md) · [API contracts](api-contracts.md).

## Two separate facts per delivery

| Field | Meaning | Values |
|---|---|---|
| `state` | **Physical custody.** Where the blankets are | `reserved` (still at the centre), `moving` (with the volunteer, heading to a shelter), `returning` (with the volunteer, heading back) |
| `status` | **Lifecycle status** | `OPEN`, `RESERVED`, `IN_TRANSIT`, `PARTIALLY_DELIVERED`, `DELIVERED`, `CANCELLED`, `RETURN_PENDING`, `RETURNED`, `RECONCILIATION_REQUIRED` |

`RECONCILIATION_REQUIRED` is an **overlay**: it records that a linked count or request no longer covers the delivery. It never changes custody, so goods in transit are still recorded as in transit. When the exception clears, the delivery goes back to the status its custody implies (`natural()`).

## Transitions

```mermaid
stateDiagram-v2
    [*] --> OPEN: pickup posted / route offered
    OPEN --> RESERVED: claim · reserve
    OPEN --> CANCELLED: pickup_cancel · withdraw
    RESERVED --> RESERVED: adjust (smaller)
    RESERVED --> IN_TRANSIT: pick · review(collected)
    RESERVED --> CANCELLED: cancel · review(not_collected) · pickup_cancel
    RESERVED --> RECONCILIATION_REQUIRED: recount below reservations ·<br/>request below commitments
    IN_TRANSIT --> PARTIALLY_DELIVERED: receive (part)
    IN_TRANSIT --> DELIVERED: receive (all remaining)
    IN_TRANSIT --> IN_TRANSIT: redirect (approved)
    IN_TRANSIT --> RETURN_PENDING: return_start · return (part)
    IN_TRANSIT --> RETURNED: return (all remaining)
    IN_TRANSIT --> RECONCILIATION_REQUIRED: request reduced below commitments
    PARTIALLY_DELIVERED --> PARTIALLY_DELIVERED: receive (part) · redirect
    PARTIALLY_DELIVERED --> DELIVERED: receive (rest)
    PARTIALLY_DELIVERED --> RETURN_PENDING: return_start · return (part)
    PARTIALLY_DELIVERED --> RETURNED: return (rest)
    PARTIALLY_DELIVERED --> RECONCILIATION_REQUIRED: request reduced
    RETURN_PENDING --> RETURN_PENDING: return (part)
    RETURN_PENDING --> RETURNED: return (rest)
    RECONCILIATION_REQUIRED --> RESERVED: cause resolved (custody reserved)
    RECONCILIATION_REQUIRED --> IN_TRANSIT: cause resolved · redirect (custody moving)
    RECONCILIATION_REQUIRED --> PARTIALLY_DELIVERED: cause resolved · redirect
    RECONCILIATION_REQUIRED --> RETURN_PENDING: return_start
    RECONCILIATION_REQUIRED --> CANCELLED: cancel · review(not_collected)
    RECONCILIATION_REQUIRED --> DELIVERED: receive (rest)
    RECONCILIATION_REQUIRED --> RETURNED: return (rest)
    DELIVERED --> [*]
    CANCELLED --> [*]
    RETURNED --> [*]
```

`DELIVERED`, `CANCELLED` and `RETURNED` are final. A finished delivery moves to `history[]` and can no longer be addressed. A command naming its ID gets `invalid_transition` ("Delivery DL-… is already delivered. Nothing was changed.").

## Which command is allowed when

| Command | Allowed from (status, or reconciliation with custody) | Effect |
|---|---|---|
| `claim` | pickup `open` and not past its deadline | Creates the delivery: OPEN → RESERVED |
| `reserve` | route offer (Phase 2 flow) | OPEN → RESERVED |
| `cancel` | RESERVED, or reconciliation while reserved | → CANCELLED. Releases the reservation and reopens the pickup (or marks it expired if its deadline has passed) |
| `adjust` | RESERVED, or reconciliation while reserved | Lowers the reservation to 1…qty−1. A reason is required |
| `review` | RESERVED or reconciliation while reserved, **and** the reservation has expired | `not_collected` → CANCELLED (pickup → expired). `collected` → IN_TRANSIT (late pickup) |
| `pick` | RESERVED, before its deadline | → IN_TRANSIT. Lowers on hand by the collected quantity |
| `receive` | IN_TRANSIT, PARTIALLY_DELIVERED, or reconciliation while moving | → PARTIALLY_DELIVERED or DELIVERED |
| `redirect` | IN_TRANSIT, PARTIALLY_DELIVERED, or reconciliation while moving | Same status, new verified destination. A reason is required. Clears the exception |
| `return_start` | IN_TRANSIT, PARTIALLY_DELIVERED, or reconciliation while moving | → RETURN_PENDING (custody `returning`). A reason is required |
| `return` | IN_TRANSIT, PARTIALLY_DELIVERED, RETURN_PENDING, or reconciliation while moving or returning | → RETURN_PENDING (part) or RETURNED (rest). The centre needs a recount |

### Rejections and how each is verified

"Rule" means a unit test exercises the rule function directly (`allowed`, `move`, `whole`). "Protocol" means the request path is exercised with a probe in place of the business rules. "Business, pending" means the check runs only with authorised records (`tools/verify_authorised.py`) and has **not run yet**.

| Attempt | Reason code | Verified by |
|---|---|---|
| Confirm receipt before pickup (status RESERVED) | `invalid_transition` | Rule (test H) |
| Pick up twice | `invalid_transition` | Rule (test H) |
| Cancel after pickup (IN_TRANSIT or PARTIALLY_DELIVERED) | `invalid_transition`: redirect or return instead | Rule (test H) |
| Return or redirect before pickup | `invalid_transition` | Rule (test H) |
| Pick up while reconciliation is required | `invalid_transition` | Rule (test H) |
| Cancel or complete a final delivery | `invalid_transition` (`move()` refuses any edge out of a final status) | Rule (test H) |
| Claim a pickup that is already reserved | `pickup_claimed` (or `already_yours`) | Protocol (B, C). Business B/C pending |
| Reserve or claim more than is available | `insufficient_stock` | Business G, pending |
| Confirm the same receipt twice (same request ID) | 200 `duplicate`, applied once | Protocol (D). Business M pending |
| A receipt or return beyond what remains | `quantity` (`whole()` bounds) | Rule (quantity guards). Business L/M/P pending |
| Pickup after the deadline / review before expiry | `expired` / `invalid_transition` | Business J, pending |
| Unknown delivery or pickup ID | `not_found` | Empty-board tests, every command |

## Every transition is recorded

`move(t, to, when, by, note, qty, reason)` checks the transition, bumps the delivery's `rev` and appends `{time, by, from, to, note, qty?, reason?}` to `t.events`, keeping the last 30. The same command also writes a structured log entry with `kind`, `id`, `pickup`, `from_state`, `to_state`, `qty`, `reason`, `revision` and `request`. Activity History shows both. Only team codes are stored, never contact details.

## Changing demand

The main Phase 3 scenario: a shelter lowers its request while blankets are already committed to it.

```mermaid
flowchart TB
    R["request lowered below committed<br/>(saved: it is what the shelter says)"] --> F["flag_affected()<br/>every linked active delivery →<br/>RECONCILIATION_REQUIRED + cause"]
    F --> Q{"custody?"}
    Q -->|"reserved (not yet picked up)"| B1["Coordinator chooses:<br/>adjust (reduce, reason) ·<br/>cancel (release) ·<br/>wait for the shelter to reconfirm"]
    B1 --> S1["stock released in the same<br/>conditional write"]
    S1 --> SET["settle(): exception cleared<br/>when committed ≤ request"]
    Q -->|"moving (volunteer holds goods)"| B2["Custody kept · excess shown ·<br/>verified alternatives listed<br/>(current request, uncommitted room, fits?)<br/>server re-checks receive-by + volunteer window"]
    B2 -->|"receive what the shelter accepts"| P["PARTIALLY_DELIVERED<br/>(still flagged)"]
    B2 -->|"redirect (explicit approval + reason)"| RD["new destination recorded in redirects[]<br/>not delivered until it confirms receipt"]
    B2 -->|"return_start (reason)"| RP["RETURN_PENDING → return → RETURNED<br/>centre flagged for recount"]
    B2 -->|"shelter raises its request again"| SET
```

Guarantees:

- **Before pickup:** affected reservations are flagged and claims at that shelter are blocked. A coordinator adjusts or cancels, and the stock is released atomically in that write.
- **After pickup:** custody is never changed by the flag. `operations.alternatives()` lists up to 8 other requests for the same item that have no open issue, so each is still within its receive-by time. For each it shows the uncommitted, unposted room and whether that room holds the whole remaining load (`fits`). Loads that fit are listed first. A redirect is re-checked on the server:
  - the new shelter has room for the whole remaining load
  - its request is still valid
  - transport is feasible: the arrival is before the new shelter's receive-by time and before the volunteer's registered availability ends There is **no automatic redirect or delivery**. If no alternative fits, the form offers the return workflow.
- **History:** every change keeps its reason in `t.events`, `t.redirects`, `pickup.changes` and the log.

## Expiry and cancellation

| Situation | What happens | Command |
|---|---|---|
| Reservation passes its pickup deadline | Shown as **expired**, listed by `expiry_report()` and the Command Centre. **Nothing is released automatically** | — |
| Coordinator checks: goods still at the centre | Release, and the pickup is marked expired (or reopened) | `review` `outcome: not_collected` |
| Coordinator checks: goods were collected but not confirmed | Late pickup recorded. If the centre was recounted after the claim, it is flagged for recount instead of being deducted twice | `review` `outcome: collected` |
| Volunteer withdraws before pickup | Release the reservation and reopen the pickup | `cancel` |
| Volunteer withdraws availability | Availability removed. An active delivery is left unchanged and must be finished, cancelled or returned explicitly | `unavailable` |
| Coordinator cancels a posted pickup | Pickup cancelled. A reservation on it is released | `pickup_cancel` (reason required) |
| Pickup expired unclaimed | Shown as lapsed. A coordinator reopens it after a fresh stock, demand and window check | `reopen` |
| Goods come back | Return confirmed. The centre is blocked until recounted, and the recount replaces the count | `return_start`, `return`, then `count` |

Collected goods are never released by a timer.
