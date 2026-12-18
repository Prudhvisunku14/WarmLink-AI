# Verification rules

Written for: Duty Officers and reviewers who want to know exactly when a record is approved automatically and when it is not.

Every rule below is a pure function in [app/verification_rules.py](../app/verification_rules.py) with unit tests in [tests/test_phase5b2_rules.py](../tests/test_phase5b2_rules.py). "On failure" is what a failed rule contributes to the decision: `reject`, `duplicate`, `flag`, `pending` (see [automated-approval-engine.md](automated-approval-engine.md) for how they combine) or `info` (a recorded risk indicator that never blocks).

A record is approved automatically only when **every** rule that can block has passed.

## 1. Supplier registration (S1 to S5)

A matching name or a self-declared organisation is never proof. The only proof the rules accept is a single-use enrolment code that a Duty Officer issued for an organisation the officer verified independently (registration number and the evidence they checked are recorded with the organisation).

| Rule | Passes when | On failure |
|---|---|---|
| S1 Required fields | Organisation name, code, type and collection area are present | reject |
| S2 No duplicate registration | No other account has the same email (ignoring dots and `+tags`), name or code. A second branch of the same verified organisation is not a duplicate | duplicate |
| S3 Organisation information | The name is not a placeholder (`test`, `demo`, `abc`, ...) and has at least three letters | flag |
| S4 Consistent record | An individual does not carry an organisation-style name, the name is not identical to the area, and the declared name equals the verified organisation's name when a code is used | flag |
| S5 Verified organisation | A valid enrolment code is presented. States that fail: none, invalid, expired (7 days), already used, organisation withdrawn | pending |

A code is spent atomically (`UPDATE ... WHERE used_at IS NULL`), so two registrations racing for one code cannot both succeed. A refused application does not consume the code.

## 2. Volunteer registration (V1 to V6)

Registering is not availability. An active volunteer still has to register a shift before any pickup is offered, and the rules never read or create availability.

| Rule | Passes when | On failure |
|---|---|---|
| V1 Valid registration | Name, service area, vehicle, availability, and a whole-number capacity of at least 1 | reject |
| V2 Contact verified | The volunteer entered the one-time code sent to their own email address (5 wrong attempts lock the code; 5 codes per hour; 30-minute expiry). With no provider configured (Live default) this cannot pass and an officer approves instead | pending |
| V3 No duplicate identity | No other non-suspended account has the same normalised email, name or code | duplicate |
| V4 No suspended or rejected identity | No suspended or rejected account matches | flag |
| V5 Capacity matches the vehicle | Capacity is at most 2.0 times the typical maximum for the vehicle | flag |
| V6 Self-service tier | Capacity is 60 or fewer. Larger vehicles are confirmed by an officer | pending |

## 3. Shelter blanket requests (R1 to R8)

The quantity is the number the requester stated. It is never calculated from occupancy, and the rules say so in their own text.

| Rule | Passes when | On failure |
|---|---|---|
| R1 Required fields | Quantity is a whole number of at least 1, plus name and area | reject |
| R2 Official shelter | The code is in the DUSIB directory and the name matches the official record | pending |
| R3 Authorised requester | The request arrived through a single-use link a Duty Officer issued to this shelter, and the link's shelter code equals the request's | pending |
| R4 No duplicate request | No open request has the same official code, the same name and area, or is a likely duplicate | duplicate |
| R5 Not a repeat | The shelter did not receive at least this many blankets in the last 24 hours | pending |
| R6 No existing requirement | The board holds no outstanding requirement, reservation or load in transit for the shelter | pending |
| R7 Workable needed-by | Between 30 minutes and 7 days ahead | pending |
| R8 Consistent quantity | At most 3 blankets per person, the shelter does not already report enough usable blankets, and at most 500 in total | flag (inconsistent) or pending (large) |

A request from the public form fails R3 and is never approved automatically. A shelter that is not in the DUSIB directory fails R2. Shelters have no accounts in this system: the officer-issued link is the independently verified channel.

An urgent request (high or critical) that is not auto-approved is escalated, not rejected.

## 4. Citizen reports (C1 to C5)

A report is a lead. It can never become blanket demand on its own.

| Rule | Passes when | On failure |
|---|---|---|
| C1 Valid submission | The form validated (area, landmark, people, assistance, time) | reject |
| C2 Not a duplicate | No report from the same area and landmark in the last 48 hours | duplicate |
| C3 Location identified | The area matched a known Delhi locality | info |
| C4 Nearby shelter | A known shelter lies within 1.5 km | info |
| C5 Demand established | Always fails by design: only a shelter or other authorised party can establish demand | pending |

Because C5 always fails, a report is never `auto_approved`. What the engine does with it:

* Locates it from its own area text against a built-in locality table. No public geocoding service is queried.
* Matches shelters within 1.5 km from the DUSIB directory.
* Assesses urgency with transparent points (below) and opens a verification task for the Duty Officer, urgent at the top.
* Shows the Duty Officer an in-app notification through the existing notification list. Nothing is sent outside the application.
* Gives the reporter a tracking code and a public tracking page that shows status only.

Urgency points (they add up to the level, and the points are stored with the evaluation):

| Evidence | Points |
|---|---|
| 10 or more people / 5 to 9 people | 2 / 1 |
| Blankets or shelter assistance needed | 1 |
| Seen in the last 3 hours | 1 |
| Seen between 20:00 and 07:00 | 1 |
| Outdoors in an exposed place (pavement, transport, bridge, park) | 1 |
| Notes mention a vulnerable person or cold (whole words only; at most 2) | 1 to 2 |

Total 5 or more is `critical`, 3 or more `high`, 1 or more `normal`, otherwise `low`. `high` and `critical` reports are escalated.

## 5. Supplier inventory updates (I1 to I4)

The supplier's own count is published as **supplier-reported** stock. It is never called verified. The engine never invents or adjusts a quantity.

| Rule | Passes when | On failure |
|---|---|---|
| I1 Valid quantity | A whole number of at least 0 (negative, fractional and boolean values are refused) | reject |
| I2 Not a duplicate | The same count with the same expiry was not recorded in the last 10 minutes | duplicate |
| I3 No conflicting recount | No count of this collection point in the last 30 minutes differs by more than 20% of the larger one | flag |
| I4 Not suspicious | At most 50,000; not at least 3 times and 100 more than the previous count; the first count of a new point is at most 1,000; not zero while blankets are reserved there | flag |

A held count (duplicate and reject aside) is stored but not published. The board keeps the previous quantity until an officer approves or rejects it. A published count can be revoked, which restores the figure the board held before that count.

Provenance shown on the Stock provenance tab: supplier-reported, physically verified (an officer's attested in-person check; a newer supplier count clears it), officer-entered, officer-restored.

## 6. Delivery confirmations (D1 to D5)

| Rule | Passes when | On failure |
|---|---|---|
| D1 One-time code | The code is valid, unexpired and unused (collection by the signed-in volunteer instead checks the account) | reject (expired, used, none) or flag (locked, wrong) |
| D2 Right party | The confirming account is the one this step belongs to | reject |
| D3 Quantity within bounds | A whole number from 1 up to what is outstanding | reject |
| D4 Parties agree | The other party's confirmation, if any, has the same quantity | flag |
| D5 No open dispute | No dispute is open for the delivery | flag |

Location is never an input. See [delivery-verification.md](delivery-verification.md).

## Where the numbers live

All thresholds are constants at the top of `app/verification_rules.py` (`VOLUNTEER_AUTO_MAX_CAPACITY`, `REQUEST_AUTO_MAX_QTY`, `STOCK_SANITY_MAX`, ...). They are policy settings chosen for this release, not values learned from data, and changing one is a code change that the tests exercise.
