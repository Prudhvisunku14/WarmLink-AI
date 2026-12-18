# Demand intelligence (Phase 5.5B)

Phase 5.5B connects **genuine demand** to the supply and delivery system that already existed. It adds the missing front half of the pipeline: who needs blankets, how that is checked by a person, and how a checked need becomes something the planner may allocate.

```
 public form / shelter link          Duty Officer                    existing board
┌──────────────────────────┐   ┌───────────────────────┐   ┌─────────────────────────────┐
│ Request Blankets (BR-…)  │   │ Verification Queue    │   │ `request` command           │
│ Shelter verification link│──▶│ start → attempt(s) →  │──▶│ sites[key].quantity         │──▶ planner,
│ Report Someone (CR-…)    │   │ verify / reject / …   │   │ (absolute, idempotent)      │    pickups,
└──────────────────────────┘   └───────────────────────┘   └─────────────────────────────┘    deliveries,
   stored as PENDING in            only a Duty Officer          the single authoritative         receipts
   demand.sqlite                   can verify                   verified-demand ledger
```

Nothing is demand until a Duty Officer verifies it. Public attendance and weather never create a request. A citizen report never creates one either; it is a lead that an officer may follow up.

## Data classes

Every figure on screen belongs to exactly one of these classes, and the screens label it.

| Class | Examples | Source | Can it be planned? |
|---|---|---|---|
| **Live public data** | DUSIB shelter reports, Open-Meteo forecast | Fetched from the public source | No. Context only |
| **User-submitted** | A shelter's request, a citizen report | Public forms | No |
| **Pending verification** | Requests with status `pending` or `under_verification` | `demand.sqlite` | No |
| **Officer-confirmed** | `verified` request with method, officer, quantity, validity | `demand.sqlite` plus the board `sites` entry | Yes, through the board |
| **Derived (algorithmic)** | Priority scores, duplicate flags, fulfilment state, optimiser plan | Computed on demand, never stored as fact | Ranks work; never authorises it |
| **Physically confirmed delivery** | Receipts recorded against the request | Board ledger | Yes, it reduces outstanding quantity |

## Components

| Piece | File | Role |
|---|---|---|
| Storage and rules | `app/demand.py` | `DemandStore` (SQLite), validators, public API functions, officer actions, summary, priority, map |
| Scoring | `app/prioritise.py` | Pure rule-based scoring with documented weights |
| Routing | `run.py` | `/api/public/*` (anonymous, same-origin POST only) and `/api/demand/*` (Duty Officer) |
| Role map | `app/access.py` | Demand endpoints are Duty Officer only |
| Public pages | `web/public-forms.js`, `web/site.js` | Request, report, tracking, confirmation, shelter-link pages |
| Officer pages | `web/views/demand*.js`, `incoming.js`, `reports.js`, `queue.js`, `verified.js`, `demandmap.js` | Demand Management navigation group |

## How the board stays authoritative

The board (`live-counts.sqlite` in production use, a temporary file in tests) still holds the only operational copy of what a shelter needs. Verification writes it with the ordinary `request` command; the demand store holds the **evidence and history** around it.

* One verified request owns one site key (`ns-<DUSIB code>` for DUSIB shelters, the casefolded name otherwise). A second verified request for the same site is refused with `existing_requirement` unless the officer explicitly confirms that the new figure **replaces** the old one. Quantities are set, never added, so a shelter cannot be counted twice.
* Verification uses a fixed command id per attempt (`dv-<ref>-<n>`). Repeating the action, or retrying after a lost reply, finds the committed command and does not write again.
* Re-verifying an already verified request updates the confirmed quantity and validity but leaves reservations, in-transit trips and receipts alone. The planner flags any reservation that now exceeds the new figure.
* Pending, rejected, duplicate and expired requests are not on the board and therefore can never be assigned by the optimiser.
* The optimiser's **proven-optimal versus feasible** labelling is unchanged: demand intelligence only changes which sites exist on the board.

## Storage separation

`demand.sqlite` is a separate file (`--demand-db`, default next to the board). It was kept apart so that:

1. public traffic can never grow or lock the operational board;
2. private contact details are not in the board document that suppliers' and volunteers' views are built from;
3. it can be moved to its own DynamoDB tables later without touching board history.

See [database schema](database-schema.md) for the tables.

## What this phase deliberately does not do

* It sends no email, SMS or WhatsApp. Officers contact people themselves; the interface records that they did.
* It uses no paid API and creates no AWS resource.
* It does not fabricate requests, shelter coordinates, stock, volunteers, deliveries or accuracy figures. Where data is absent the screens say so.
* It does not claim that public forms are ready for the open internet. See [location and privacy](location-and-privacy.md).

Related: [request verification](request-verification.md), [citizen reporting](citizen-reporting.md), [demand prioritisation](demand-prioritisation.md), [location and privacy](location-and-privacy.md).
