# Demand prioritisation

`app/prioritise.py` ranks two **separate** lists on the Demand Overview. Both are rule-based point scores with fixed values in `CONFIG`. They are documented judgement for ordering a to-do list. They are **not** statistically fitted, **not** validated against outcomes, and **not** machine learning, and the screens say so ("Why this score" shows the points per factor).

## Queue A: potential need that needs verification

Whom should an officer **call first**? It reads public DUSIB figures and the number of unverified requests already waiting. It never creates demand, and it excludes shelters that already have a verified request.

| Factor | Points | Notes |
|---|---|---|
| Attendance above the shelter's own 7-night median | up to 30 | Full points at a 50 % rise; needs at least 3 prior valid nights; the median is floored at 10 so tiny shelters do not jump |
| Over listed capacity | up to 30 | Only when the listed capacity is a usable number (> 0); full points at 50 % over |
| No report for the latest night | 15 | A reason to ask, not evidence of need |
| Unverified requests waiting for this shelter | 8 each, max 16 | |
| Observation older than one night | × 0.7 | Freshness |

Correlated indicators are **not double counted**: attendance rise and over-capacity both reflect crowding, so only the larger of the two counts. The citywide Open-Meteo forecast is shown as context (it is the same for every shelter, so it cannot change the order) and is labelled citywide, not shelter-specific. Bands: high ≥ 40, medium ≥ 20.

Occupants are never converted to blankets (one occupant is not assumed to need one blanket). Missing public data adds no points; it never reduces a request's standing because Queue A is not where requests are ranked.

## Queue B: verified demand that needs allocation

Which verified requirement should the allocation review look at first? Only officer-confirmed requirements with a shortage remaining; expired, pending, rejected and duplicate requests are not in it. Public attendance is **not used**: a genuine verified request is never ranked lower because public data is missing or low.

| Factor | Points |
|---|---|
| Officer-set urgency | low 0, normal 10, high 25, critical 40 |
| Time to the delivery deadline | within 6 h 35, within 24 h 25, within 72 h 12 |
| Waiting since verification | 3 per day, max 15 |
| Size of the remaining shortage | up to 10 (full at 100 blankets) |
| Already partly fulfilled | 5 (finish what was started) |

Bands: high ≥ 60, medium ≥ 30. Each item reports the available verified supply so the officer sees whether the shortage can be met. The result orders the review. The **allocation optimiser still decides what is feasible** and keeps its own proven-optimal or feasible label; the priority list does not change its objective.

## Determinism and tuning

The functions are pure: the same inputs and clock give the same list (tested). To change a weight, edit `CONFIG` and update the tables above. Changing the weights changes only ordering and explanations.

## Limitations

* Weights are not calibrated on historical outcomes, because no verified outcome data exists yet.
* DUSIB figures are reported counts for the previous night, and some shelters are missing nights.
* A citywide forecast says nothing about a particular shelter's building.
* A high score is a prompt to phone, not a finding that people are cold.
