# Delivery verification

Written for: Duty Officers, suppliers, volunteers' trainers and engineers who need to know how a handover or a receipt is proven.

Implementation: [app/delivery_verify.py](../app/delivery_verify.py) (state and rules), [app/approvals.py](../app/approvals.py) (one-time codes), [app/automation.py](../app/automation.py) (`verification_gate`, `dispute_by`), [web/portal/volunteer.js](../web/portal/volunteer.js) and [web/portal/supplier.js](../web/portal/supplier.js) (screens).

## Principle

A button on someone's phone is not proof that goods changed hands. Each step that moves custody needs **both** parties to confirm the same quantity, and the party who gives the goods up proves that the other is physically present by typing a one-time code that only the other party's screen shows. GPS is never an input. No position is read, sent or stored by this feature.

QR codes are not implemented in this release. The code is a six-digit number that is read out or typed. A QR scan would carry the same code and use the same server rules, so it can be added to the screens without changing the server.

## The steps

| Step | Who shows the code | Who confirms | What changes on the ledger |
|---|---|---|---|
| Handover | The volunteer shows a handover code on their screen | The supplier types the code and the quantity handed over. The volunteer confirms the quantity they received | Nothing until **both** agree; then one `pick` (or `journey_pick`) runs, exactly once |
| Collection | (no code: bound to the signed-in volunteer's own account) | The volunteer | Recorded; see above |
| Shelter receipt | The shelter reads a receipt code from its public tracking page | The volunteer types the code and the quantity the shelter received | One `receive` for that quantity |
| Partial receipt | A new receipt code is issued after each partial receipt | Same | `receive` for the part; the rest stays carried |
| Failed delivery | | The volunteer, with a reason | No receipt is invented. The load stays with the volunteer and an urgent task opens for the Duty Officer |
| Return | The volunteer shows a return code | The supplier types it with the quantity received back | The load goes back to stock; the collection point is flagged for a fresh count |
| Dispute | | Either party, from their own screen, or the shelter from its tracking page | Blocks automatic confirmation of that delivery until a Duty Officer resolves it, with a recorded reason |

If the two quantities differ the step is not confirmed: a dispute opens, nothing moves, and the Duty Officer is told.

## The codes

* Six digits, derived with HMAC-SHA256 from a server secret and a per-code nonce. **Only a nonce is stored; the code itself is never stored**, so reading the database does not reveal any code. A test checks that no stored value equals the displayed code.
* **Single use.** Spending a code is one atomic update (`used_at IS NULL`). A second request carrying the same code gets the same answer as the first when the details match (a safe retry that touches the ledger zero times) and is refused when they do not.
* **Expiring.** Handover and collection codes last 6 hours, receipt and return codes 12 hours.
* **Locked after 5 wrong attempts.** The right code is then refused too, until a Duty Officer reissues it. The lock raises an urgent task.
* **Bound to the step.** A code for one delivery does not open another, and a handover code does not work as a receipt code.
* **Bound to the party.** Only the owning supplier can enter a handover code, only the assigned volunteer a receipt code. The Duty Officer's Delivery tab never shows a code.
* **Rotated on partial receipts.** The first code is spent when the partial quantity is recorded, so it cannot be replayed to claim the rest.

## Ledger safety

The ledger is changed only through the existing board commands, with fixed command ids per delivery (for example `vf-pick-<delivery>`), so the board's own idempotency and revision checks apply on top of the code checks:

* a retry, a second request arriving together, or the other party's later confirmation can never run the same pickup twice;
* a receipt can never exceed what is still on the vehicle;
* a cancelled or returned load cannot be confirmed as received.

## Strict and optional mode

`delivery_verification` is `required` by default in Live and Demo. In that mode a supplier or volunteer who sends `pick`, `journey_pick` or `receive` straight to the board gets `409 verification_required` with a message pointing at the code flow. Duty Officers keep the direct commands: they are accountable, audited and need no second party. `optional` (also forced by `WARMLINK_AUTOMATION=off`) restores the Phase 5B.1 buttons.

A collection point with no supplier account has nobody who can type a handover code; the Duty Officer confirms those handovers with the existing direct command.

## HTTP interface

| Endpoint | Role | Purpose |
|---|---|---|
| `GET /api/verify/mine` | volunteer | The volunteer's own codes to show, and what is waiting |
| `GET /api/verify/supplier` | supplier | Handovers and returns waiting at the supplier's collection points (no codes) |
| `POST /api/verify/handover` | supplier | `{unit, code, qty}` |
| `POST /api/verify/collect` | volunteer | `{unit, qty}` |
| `POST /api/verify/receipt` | volunteer | `{delivery, code, qty}` |
| `POST /api/verify/failed` | volunteer | `{delivery, reason}` |
| `POST /api/verify/return` | supplier | `{delivery, code, qty}` |
| `POST /api/verify/dispute` | supplier, volunteer | `{unit, reason}` (own deliveries only) |
| `POST /api/public/dispute` | public (tracking code required) | The shelter reports a problem |
| `POST /api/automation/otp/reissue` | duty officer | New code, with a recorded reason |
| `POST /api/automation/dispute/resolve` | duty officer | Resolve a dispute, with a recorded reason |

All of them enforce role, ownership, CSRF and rate limits like every other endpoint, and refuse with plain-language messages and stable `reason` codes (`wrong_code`, `code_expired`, `code_locked`, `code_used`, `ownership`, `disputed`, `verification_required`).

## Audit

Every code issued, rotated, refused, locked, spent or reissued, every stage confirmation, dispute and resolution is an append-only audit row with the actor. Rows contain no code and no password.
