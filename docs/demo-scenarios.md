# Demonstration scenarios (Phase 5A)

*Administration → Demonstration Control* (`#demo`, Demo Mode only, Duty Officers only). Each scenario is applied to the **simulated** board through the same command path the application uses (`service.execute`, `demand.*`), so the invariants still apply. Results are computed by the real code, not scripted: the text beneath each scenario is generated from the actual figures after it ran. Scenarios change only the demonstration folder; use *Reset the simulated operations* to return to the seeded state.

The endpoints are `GET /api/demo/status`, `GET /api/demo/changes`, `POST /api/demo/scenario {"scenario": "A"}`, `POST /api/demo/recalculate`, `POST /api/demo/reset {"confirm": true}`. All answer 404 in Live Mode and 401/403 to anyone who is not a signed-in Duty Officer. *Recalculate* runs the real allocation, criticality and backup analysis on demand (a few seconds at this size; it never runs on its own and does not block other screens) and says whether every result is **proven** or **bounded**.

After a scenario, *Changes* lists what was done, with a before/after table of the figures it changed and the commands that ran ("simulated data only").

| | Scenario | What it does | What to look for |
|---|---|---|---|
| A | Enough inventory and eligible volunteers | Adds a 40-blanket verified requirement at a shelter, posts a pickup from the collection point nearest with enough free stock | Number of eligible volunteers for the new pickup; the plan covers it |
| B | Demand exceeds supply | Adds verified requirements of 150 blankets each (up to nine shelters) until verified demand is above the blankets available; **posts no pickup** | The shortage is shown (critical shortages tile and Command Centre); the plan can cover only part |
| C | Nearby volunteer has insufficient capacity | Posts a pickup larger than the three volunteers nearest to the collection point can carry | Those three are ineligible; larger vehicles farther away are; distance is advisory, not a constraint |
| D | A volunteer becomes unavailable | The assigned volunteer whose withdrawal costs the most planned blankets withdraws | Planned blankets before and after, pickups no longer covered, whether both solves are proven |
| E | Backup volunteer preserves capacity | A spare volunteer able to carry the critical load registers, then the critical volunteer withdraws | "capacity preserved" when planned blankets do not fall. If no spare volunteer fits, it says so |
| F | Pickup with no feasible backup | A pickup sized to the largest free volunteer | A single point of failure: Backup Recommendations shows no feasible backup and a coordinator action |
| G | Partial delivery | A shelter confirms half of a delivery that is in transit | Delivered, in transit and outstanding stay consistent (conservation holds) |
| H | Supplier reports reduced physical stock | A recount at the collection point with the most reserved stock reports fewer blankets | Deliveries that need reconciliation are flagged, nothing is moved automatically |
| I | Expired requirement | A requirement verified three days ago lapsed a day ago | Shown as expired; excluded from priority and recommendations |
| J | Overlapping or duplicate citizen report | Two reports about the same place within hours, plus a second request for a shelter that already has one pending | Reports flagged as possible duplicates for officer comparison |

A scenario that cannot run on the current state (for example G with nothing in transit, or A with no free stock) returns an explanation (HTTP 409 `scenario_unavailable`) instead of inventing data.

Scenario B was found by the Phase 5A tests to add a single requirement because its stop condition was inverted; it now adds requirements until verified demand actually exceeds supply (`TestScenarios`).

## Honesty about results

Planned blankets, criticality and backup coverage are produced by the exact branch-and-bound solver under its **unchanged** limits (300 000 nodes, 1.5 s per solve, 8 s per analysis). Where a result is bounded rather than proven, the text says so; see the measured table in [phase5A-report.md](phase5A-report.md). Everything here is simulated: it demonstrates the software, not real deliveries or real impact.

## Approval and delivery scenarios (Phase 5B.2)

Separate from the allocation scenarios above, **Approval Automation, Simulated scenarios** (Demo Mode only) runs thirteen scenarios through the real approval rules on simulated people, requests and stock: auto-approved existing supplier, unknown supplier needing verification, auto-activated eligible volunteer, duplicate volunteer registration, authenticated shelter request approved automatically, citizen report awaiting verification, duplicate blanket request, automatic pickup opportunity generation, volunteer claiming a pickup, one-time-code delivery confirmation, partial delivery, failed verification and urgent escalation. Each result is labelled SIMULATED, is stored in the demonstration stores only, and sends no email, SMS or other message. They are not available in Live Mode. See [automated approval engine](automated-approval-engine.md) and [phase 5B.2 report](phase5B2-report.md).
