# Demonstration data generation (Phase 5A)

Code: `app/demo_seed.py` (the simulation), `app/demo.py` (environment, build, scenarios, metrics), `tools/seed_demo.py` (command line).

```powershell
py -3.12 tools\seed_demo.py                       # build demo\ (about 6 s), create demonstration accounts, print counts
py -3.12 tools\seed_demo.py --offline             # use the recorded DUSIB and weather fixture, no network
py -3.12 tools\seed_demo.py --now 2026-12-17T20:00:00+05:30
py -3.12 tools\seed_demo.py --open-pickups 25     # stress profile (see "Performance" below)
py -3.12 tools\validate_demo.py --rebuild-check   # 23 checks, including "two rebuilds give identical records"
```

## How the data is made

Nothing is written into a table directly. Every operational fact is created through **the same command path the live application uses**: `service.execute` for the board (counts, requests, pickups, claims, handovers, receipts) and `demand.submit_request / act / submit_report` for requirements and reports. The clock is replayed to the moment each event "happened". The board's own invariants (no negative stock, no over-reservation, valid state transitions, no duplicate assignment) therefore decide what is possible, and every derived number (available, reserved, committed, outstanding, in transit, fulfilled) is computed by the live code and never typed in. If a planned event is not allowed (stock ran out, for instance) it is skipped and counted in `skipped`.

**Reproducible.** The seed is `20261217`. The same seed and the same `--now` give the same suppliers, volunteers, quantities and timestamps (tested: `TestSeeding`, `validate_demo.py --rebuild-check`). Without `--now`, timestamps are relative to the moment of the build, in IST, over a 14-day history. Rerunning is safe: it only ever rebuilds the demonstration folder.

## Records created (default profile; counts are taken from the stored records, not from this page)

| Record | Count | Notes |
|---|---|---|
| Collection points / supplier organisations | 20 (16 with stock, 4 unavailable) | fictional, named "… (Demo)", over 15 Delhi localities; size classes small 20–80, medium 80–200, large 200–500 blankets |
| Volunteers | 40 (38 with a board availability window) | vehicle mix none 3, bicycle 4, two-wheeler 8, auto-rickshaw 5, car 9, van 7, truck 4; capacities from `VEHICLE_CAPACITY`; groups include available, busy (on a delivery) and unavailable |
| Shelter requirements | 30 | against real DUSIB codes and names; the shortages are **hypothetical** |
| Citizen reports | 15 | fictional landmarks, no real people |
| Pickups open | 15 | plus 10 claimed (active deliveries) = 25 pickup records in play |
| Active deliveries | 10 | assigned, collected, in transit, partial receipts |
| Historical deliveries | 20 | over 14 days, including partial receipts and a return to a collection point |
| Pending supplier approvals | 5 | |
| Pending verification requests | 5 | |
| Demonstration accounts | Duty Officer, suppliers, volunteers, pending | see [demo-mode.md](demo-mode.md) |

Why 15 open pickups, not 25: the specification's 25 pickup opportunities are 15 open plus the 10 already claimed by the active deliveries. 25 *open* pickups produce one large interacting network that the exact solver cannot prove within its fixed limits (see [phase5A-report.md](phase5A-report.md)). The limits were deliberately not raised.

## Real and simulated, record by record

| Item | Source |
|---|---|
| Shelter names, codes, listed capacity, night occupancy history | **Real** (DUSIB) |
| Weather | **Real** (Open-Meteo) |
| Which shelters have a shortage, how large, how urgent | **Simulated** |
| Suppliers, stock, volunteers, vehicles, availability | **Simulated** |
| Pickups, deliveries, receipts, the 14-day history | **Simulated** |
| Shelter, supplier and volunteer coordinates | **Simulated** (near hand-entered locality centres, deterministic offset up to 650 m, see [geocoding-pipeline.md](geocoding-pipeline.md)) |
| Allocation plan, criticality, backup recommendations | **Computed** by the real optimiser on the simulated records |
| Analytics figures | **Computed** from the stored simulated records; charts using mock operational data are labelled |

## Safety of the data

* Organisation names are fictional and carry "(Demo)" or a demo code (`DS-…`, `DV-…`).
* Email addresses use the reserved domain `warmlink-demo.example`. No real phone numbers, street addresses or identity numbers are generated. The board rejects ≥7 consecutive digits and unexpected characters in labels.
* Passwords are generated at build time with `secrets`, shown once, saved to the git-ignored `demo\credentials.txt`. None is written in source (a test scans the demonstration code for password literals).
* Demonstration data is written only inside the marked demonstration folder, and `validate_demo.py` checks that none of it appears in live storage and that no live-looking record appears in demonstration storage.

## Simulation assumptions

* Stock levels, demand, vehicle mix and availability windows are chosen to produce a realistic mixture: most shelters adequately supplied, a few short, pickups that only one volunteer can carry, two collection points awaiting a recount after returned goods and two whose count has expired.
* Travel distance is advisory (straight-line) and **not** used as a feasibility constraint, exactly as in the live optimiser. Travel feasibility is reported as "unverified".
* Occupancy is the real public figure; the relationship between occupancy and the simulated shortage is illustrative only.
* Timestamps are generated relative to now, so the demonstration always looks current. A demo run says nothing about any past or future real night.
