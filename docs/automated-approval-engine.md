# Automated approval engine

Written for: engineers and Duty Officers who need to understand what the automation decides, what it never decides, and where each decision is recorded.

Phase 5B.2 adds one reusable engine that evaluates six kinds of record against explicit rules, applies the result through the same commands an officer uses, and records every evaluation with its reasons. The rules are plain functions in [app/verification_rules.py](../app/verification_rules.py). The orchestration is in [app/automation.py](../app/automation.py), the storage is in [app/approvals.py](../app/approvals.py), and the officer screen is [web/views/automation.js](../web/views/automation.js).

## What is evaluated

| Record | Rules | Automatic outcome that is possible |
|---|---|---|
| Supplier registration | S1 to S5 | Account activated, only when the organisation is independently verified and the account is linked to it by a single-use enrolment code |
| Volunteer registration | V1 to V6 | Account activated, only after the volunteer confirms a one-time code sent to their own address |
| Shelter blanket request | R1 to R8 | Requirement verified, only when it arrived through a single-use link a Duty Officer issued to that shelter |
| Citizen report | C1 to C5 | Never approved. Located, matched to nearby shelters, given a transparent urgency, and turned into an officer task |
| Supplier inventory update | I1 to I4 | Count published as supplier-reported stock. Unusual counts are held for an officer |
| Delivery confirmation | D1 to D5 | Ledger updated once, only with a valid single-use code from the right party |

The rules and every threshold are listed in [verification-rules.md](verification-rules.md).

## What every evaluation contains

Each evaluation is one row in `approvals.sqlite`, written together with its audit event in one transaction:

| Field | Meaning |
|---|---|
| `record_id`, `kind`, `subject` | What was evaluated |
| `validation` | `valid` or `invalid` (a failed reject-level rule) |
| `eligibility` | `eligible`, `not_eligible` or `unverifiable` |
| `risks` | One entry per failed rule, with a severity (`high`, `medium`, `low`, `info`) and the sentence that explains it |
| `rules` | Every rule with its id, label, pass or fail, the sentence that explains it and what happens when it fails |
| `rule_outcome` | For example `7 of 8 rules passed`. This is a count of rules, not a probability |
| `decision` | One of `auto_approved`, `pending_verification`, `flagged`, `rejected`, `duplicate`, `escalated` |
| `explanation`, `next_action` | Plain sentences for the officer |
| `time`, `audit` | Time on the application clock and the number of the audit event written with it |
| `simulated` | True for everything created in Demo Mode |

No confidence percentage, probability or score is calculated anywhere. A decision is the combination of rule outcomes below, so a person can read the rules and reach the same decision.

## How rule outcomes combine

```
every rule passes                                   -> auto_approved
a failed rule with on_fail = reject                 -> rejected          (cannot be accepted as submitted)
else a failed rule with on_fail = duplicate         -> duplicate         (held, nothing discarded)
else a failed rule with on_fail = flag              -> flagged           (inconsistent or unusual)
else a failed rule with on_fail = pending           -> pending_verification (a fact cannot be established automatically)
on_fail = info                                      -> recorded as a risk indicator, never blocks
urgent and not approved/rejected/duplicate          -> escalated         (shown first; never rejected because it is urgent)
```

Urgent records are escalated, never rejected. A duplicate stays labelled a duplicate, and its officer task is still marked urgent.

## The full pipeline

```
                                   PUBLIC / SIGNED-IN INPUT
   supplier        volunteer        shelter request       citizen report     supplier count     delivery step
   registration    registration     (public form or       (public form)      (signed-in         (volunteer or
   (+ enrolment    (+ contact       officer-issued                           supplier)          supplier, with
    code)           code)           shelter link)                                               one-time code)
       |               |                  |                      |                |                  |
       v               v                  v                      v                |                  v
 +-----------------------------------------------------------------------+       |        +-------------------+
 |  Ordinary validation and storage (unchanged since Phase 5B.1)         |       |        | Strict-mode gate  |
 |  auth.register / demand.submit_request / demand.submit_report         |       |        | refuses button    |
 +-----------------------------------------------------------------------+       |        | confirmations     |
       |               |                  |                      |                |        +-------------------+
       v               v                  v                      v                v                  |
 +---------------------------------------------------------------------------------------------+    |
 |  AUTOMATION ENGINE  (app/automation.py)                                                      |<---+
 |  1. gather facts (accounts, DUSIB directory, board, history, one-time-code state)            |
 |  2. run the explicit rules (app/verification_rules.py): pure functions, no model, no network |
 |  3. combine outcomes: auto_approved | pending | flagged | rejected | duplicate | escalated    |
 |  4. record evaluation + audit event + officer task in approvals.sqlite (one transaction)     |
 +---------------------------------------------------------------------------------------------+
       |  auto_approved                              |  everything else
       v                                             v
 +------------------------------+      +------------------------------------------+
 | Apply through the SAME       |      | Duty Officer: Approval Automation screen |
 | command an officer would use |      | explanation, rules, next action          |
 |  account status -> active    |      | review / approve / reject / revoke       |
 |  demand.act verify           |      | every decision needs a recorded reason   |
 |  board count (supplier-      |      +------------------------------------------+
 |    reported provenance)      |                      |
 |  ledger pickup / receive     |                      | override or revoke
 +------------------------------+                      v
       |                                  same commands, recorded in the history
       v
 +---------------------------------------------------------------------------------------------+
 |  AUTOMATED DISPATCH  (app/dispatch.py), after any change that can alter the plan             |
 |  find uncovered verified demand + usable stock -> SIMULATE on a copy of the board            |
 |  -> re-solve the allocation on the copy -> post an UNCLAIMED pickup (deterministic command id)|
 |  Never claims, assigns, reserves or moves custody.                                           |
 +---------------------------------------------------------------------------------------------+
       |
       v
 volunteer claims (atomic, server-validated)  ->  supplier handover code  ->  volunteer collects
       ->  shelter receipt code (partial receipts rotate the code)  ->  ledger updated once
```

The engine only ever applies a decision by calling a command that already existed: `auth.set_status`, `demand.act`, the board's `count` and `pickup` commands, and the delivery commands. It adds no new way to change the board.

## Settings and the kill switch

The Duty Officer can switch each rule family on or off in **Approval Automation, Settings**. Each switch decides only whether the rules run for that kind of record. The rules themselves are fixed.

| Setting | Values | Default (Live) | Default (Demo) |
|---|---|---|---|
| `supplier`, `volunteer`, `shelter_request`, `inventory`, `citizen_report` | on or off | on | on |
| `dispatch` | `off`, `recommend`, `post` | `recommend` | `post` |
| `delivery_verification` | `required`, `optional` | `required` | `required` |

`WARMLINK_AUTOMATION=off` is a master kill switch: every family is off, dispatch is off, delivery verification is `optional`, and records are handled by an officer exactly as before Phase 5B.2. `WARMLINK_AUTO_DISPATCH=off|recommend|post` sets the dispatch default.

## Failure behaviour

An exception inside the engine never approves anything. The record stays exactly as it was (a pending account stays pending), the failure is written to the audit trail as `automation_error`, and the failure count is shown on the Approval Automation screen next to the success count.

## Optional AI

[app/ai_provider.py](../app/ai_provider.py) can produce plain-language wording for an officer. The default is a fixed keyword rule set (no model, no network, no cost). A hosted-model provider is declared but not enabled in this release. The rule module does not import it and receives no advisory field, and a test checks both. The advisory text is labelled advisory on screen and has no effect on any decision.

## Files

| File | Role |
|---|---|
| [app/verification_rules.py](../app/verification_rules.py) | The rules and the decision function. Pure. |
| [app/automation.py](../app/automation.py) | Gathers facts, applies decisions, officer actions, settings, notifications |
| [app/approvals.py](../app/approvals.py) | SQLite store: evaluations, audit, tasks, verified organisations, enrolment codes, contact codes, stock provenance, held counts, dispatch log, delivery codes, disputes |
| [app/dispatch.py](../app/dispatch.py) | Automated dispatch ([automated-dispatch.md](automated-dispatch.md)) |
| [app/delivery_verify.py](../app/delivery_verify.py) | One-time-code delivery verification ([delivery-verification.md](delivery-verification.md)) |
| [app/contact.py](../app/contact.py) | Contact-verification provider seam (none in Live, simulated outbox in Demo) |
| [app/ai_provider.py](../app/ai_provider.py) | Optional advisory wording |
| [app/demo_automation.py](../app/demo_automation.py) | The 13 simulated scenarios |
