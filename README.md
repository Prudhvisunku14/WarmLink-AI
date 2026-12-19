# WarmLink AI

**Winter relief coordination for the Blanket Run challenge** · Team BOOMERS · AWS Winter Hacks 2026

WarmLink AI helps a Duty Officer in Delhi match blanket stock, volunteer drivers and shelters that need blankets, and shows how fragile the plan is: which volunteer's withdrawal would hurt most, and who could take over.

> **Read this first.** Everything operational in Demo Mode (suppliers, volunteers, stock, requests, deliveries) is **simulated**. The 382 shelter names, codes and attendance figures are real public DUSIB data; the weather is a real Open-Meteo forecast. **Travel durations are estimates, and live traffic is not connected.** Demand forecasting was deferred. AWS deployment is pending: nothing has been deployed. Nothing here is a measurement of real-world impact.

## Quick Start

You need **Python 3.12** and Git. No AWS account, no API keys, no Docker, no database and no road-network download are needed for the demo, and there are no packages to install by hand.

**Windows**

```powershell
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
.\start_demo.bat
```

**Linux / macOS**

```bash
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
bash start_demo.sh
```

The script checks Python (3.10 or newer is accepted; **3.12 is what was tested**), creates a private `.venv`, builds the demonstration data (about 10 seconds the first time), writes local demo logins and opens **http://localhost:8081**. It fetches the public DUSIB report and weather forecast; with no internet use `py -3.12 run.py --demo --offline --open` instead.

**Demo logins** are generated on *your* computer in `demo/credentials.txt` (never in Git; different on every machine). Open it, pick an email and password for **Duty Officer**, **Supplier** or **Volunteer**, and sign in. Demo accounts cannot sign in to Live Mode. A *DEMO MODE* banner is shown on every screen.

Another port: `.\start_demo.bat 9000` or `bash start_demo.sh 9000`. More detail: [docs/quick-start.md](docs/quick-start.md). Optional real road routing is a separate step: [below](#optional-road-network-routing).

## Contents

[Problem](#problem) · [Solution](#solution) · [Features](#key-features) · [Roles](#roles) · [Data](#data-sources-and-demonstration-data) · [Stack](#technology-stack) · [Architecture](#architecture) · [Routing](#geographical-routing) · [Multi-stop](#multi-stop-delivery-optimisation) · [Criticality](#volunteer-criticality-and-backups) · [Reallocation](#dynamic-reallocation) · [What-If](#what-if-simulator) · [Algorithms](#algorithm-comparison) · [Performance](#measured-performance) · [Screenshots](#screenshots) · [Testing](#testing) · [Limitations](#known-limitations) · [AWS](#future-aws-architecture)

## Problem

During a Delhi cold wave, blankets sit in one place, shelters that need them are in another, and volunteers with vehicles have limited shifts and capacity. A coordinator has to answer, at night and with partial data: *which shelters need contacting first, what can go out now, who should carry it, and what happens if a driver drops out?* Public shelter reports are incomplete (about half of shelter-nights are unreported), so guessing is easy and verification is slow.

## Solution

WarmLink AI keeps **public information** and **team-confirmed operations** strictly apart. Public attendance is shown as *people reported by a shelter*, never converted into blanket demand. Operational allocation uses only confirmed stock, requests and volunteers, solved **exactly** (not by guesswork) with the reasons for every exclusion shown. Every figure says whether it is real, estimated or simulated.

## Key features

* Three role dashboards with server-enforced permissions, sessions, CSRF protection and record ownership.
* Live public shelter occupancy and weather for Delhi with freshness labels (Cached, Expired, Offline).
* Stock ledger with atomic, idempotent claims, handover and receipt verification.
* **Route Intelligence**: each open pickup against each volunteer (vehicle, capacity, distance limit, shift, deadlines), exact recommended plan, explained rejections.
* **One allocation engine** feeding every screen, with five labelled figures that explain why a capacity-only number is larger than the geographically feasible one.
* **Multi-stop trips**, **volunteer criticality and backups**, **dynamic reallocation**, a read-only **What-If Simulator**.
* Optional **real road routing** from OpenStreetMap, computed locally.
* A **Demo Mode** with 26 scenarios (A to Z) whose results come from the real engine, kept apart from Live Mode.
* **Approval automation** (Phase 5B.2): explicit, explainable rules approve a record on its own only when independent proof exists, and send everything else to a Duty Officer with the reasons. One-time codes confirm handovers and receipts. Every decision can be reviewed, overridden or revoked.

## Roles

| Role | Can do |
|---|---|
| **Duty Officer** | Command Centre, shelter intelligence, Approval Automation (review, override, revoke), approve suppliers and volunteers, verify requests, assign and reallocate deliveries (with a recorded reason), Route Intelligence, backups, What-If, map, audit trail |
| **Supplier** | Register collection points, record and verify stock, post pickups, confirm handover (own stock only) |
| **Volunteer** | Set availability and shift location, see coarse distance bands before claiming, claim a pickup or a recommended trip, follow ordered stops, confirm delivery |

Rules are enforced on the server, not only in the interface. See [role permissions](docs/role-permissions.md) and [authentication](docs/authentication.md).

## Data sources and demonstration data

| | Real | Simulated (Demo Mode only) |
|---|---|---|
| Shelter names, codes, listed capacity, nightly attendance | [DUSIB night-shelter report](https://delhishelterboard.in/occupancy-report/index-dt.php) | |
| Weather | [Open-Meteo](https://open-meteo.com/en/docs) (CC BY 4.0) | |
| Suppliers, volunteers, stock, requests, pickups, deliveries | | Generated from a fixed seed, labelled as demonstration |
| Travel times | | **Estimated** from distance and assumed speeds |
| Road geometry (optional) | © OpenStreetMap contributors (ODbL) | |
| Live Mode | Starts empty; only confirmed entries appear | Never present |

Demonstration storage lives in `demo/` (ignored by Git) and cannot be read by Live Mode. See [Demo Mode](docs/demo-mode.md) and [the guided walkthrough](docs/demo-walkthrough.md).

## Technology stack

Python standard library only (`http.server`, `sqlite3`); vanilla JavaScript ES modules with a vendored Leaflet and a strict content-security-policy (no build step, no Node); SQLite; no third-party Python packages. Optional: Chrome or Edge for the browser checks, Docker for a second routing engine, AWS SAM for a later deployment (not used locally).

## Architecture

```mermaid
flowchart TB
  B["Browser<br/>role dashboards, maps"] -->|"HTTP, session cookie, CSRF"| S["run.py<br/>role and ownership checks"]
  S --> SV["service.py: atomic board, idempotent commands (SQLite)"]
  S --> AU["auth.py: accounts, sessions (auth.sqlite)"]
  S --> RA["route_api.py: read-only routing endpoints"]
  F["Public feeds<br/>DUSIB, Open-Meteo"] --> D["demand.py: demand intelligence (demand.sqlite)"]
  RA --> TM["travel_matrix: one frozen, cached snapshot"]
  TM --> RP["route_provider<br/>estimate, road graph, local OSRM"]
  TM --> AL["allocation.py: ONE canonical allocation (exact optimiser)"]
  AL --> AN["analysis.py: backups and criticality in the background"]
  AL --> MS["multistop.py: trips"]
  AL --> RE["reallocation.py: proposals"]
  AL --> SI["simulation.py: what-if on a copy"]
  DEMO["demo_seed.py: simulated operations (demo/ only)"] -.-> SV
```

The simulator and every analysis work on a copy and cannot write. Routing never runs inside a board write. See [architecture](docs/architecture.md).

### Data pipeline

DUSIB and Open-Meteo are fetched, validated, normalised and stored with freshness metadata; the shelter list is joined to a geocoding pipeline whose every position carries a state (verified, candidate, approximate, simulated). Public data feeds *demand intelligence* (a median comparison and plain-language signals); it never becomes stock or demand. See [data pipeline](docs/data-pipeline.md) and [geocoding](docs/geocoding-pipeline.md).

## Geographical routing

Each open pickup is checked against each volunteer: reach the collection point, load, drive to the shelter, within opening hours, deadlines and the shift. Verdicts are *feasible*, *needs verification* or *rejected*, with a reason.

* **Without setup** (the default): a labelled estimate (*Estimated travel time — simulation model*).
* **With the optional road graph**: distance along OpenStreetMap roads per vehicle profile; **duration is still estimated** from road-class speeds. Checked against an independent OSRM car engine over 200 random Delhi pairs: road-distance ratio median 1.01 (10th to 90th percentile 0.95 to 1.20); the duration estimate is about 1.83 times OSRM's. **Live traffic is not connected.** Foot and bicycle engines and goods-vehicle restrictions are not implemented or verified.

See [advanced routing](docs/advanced-routing.md) and [traffic routing](docs/traffic-routing.md).

## Approval automation and delivery verification

Six kinds of record (supplier and volunteer registrations, shelter requests, citizen reports, supplier counts, delivery confirmations) are checked against written rules. A record is approved automatically only with proof the applicant cannot supply alone: an officer-issued enrolment code for a verified organisation, a code sent to the volunteer's own address, an officer-issued link for a shelter, a code shown on the other party's screen. A matching name is not proof, a citizen report is never blanket demand, and a shelter's quantity is what it asked for, never calculated from occupancy. The Duty Officer's **Approval Automation** screen shows every decision with each rule, the next action, and review, override and revoke with a recorded reason. No probability is calculated, no message is sent, the optional AI wording is advisory only, and `WARMLINK_AUTOMATION=off` returns to manual approval. After approvals the planner can post **unclaimed** pickups (it never claims one for a volunteer). See [approval engine](docs/automated-approval-engine.md), [rules](docs/verification-rules.md), [dispatch](docs/automated-dispatch.md), [delivery verification](docs/delivery-verification.md) and [security](docs/approval-security.md).

## Multi-stop delivery optimisation

A volunteer can carry two to four pickups from one collection point in one trip. Pickups are grouped by a heuristic, the best stop order is found exactly (up to six stops), collection always precedes delivery, capacity and deadlines are enforced, one trip per volunteer, one receipt per delivery, and goods already collected are never redistributed automatically. The grouping is labelled *heuristic*, not optimal. See [multi-stop optimisation](docs/multi-stop-optimisation.md).

## Volunteer criticality and backups

*Criticality* is how many blankets stop being deliverable if one volunteer withdraws; *backup readiness* asks, for every planned pickup, whether someone else could take it without dropping another delivery. Phase 5B.1 answers both with an exact alternating-path search instead of re-solving the whole problem, and runs them in the background with a visible status (pending, calculating, completed, partially completed, timed out, stale) so the primary plan appears first. See [volunteer criticality](docs/volunteer-criticality.md) and [performance improvements](docs/performance-improvements.md).

## Dynamic reallocation

When records change (a withdrawal, a recount, a new requirement), the plan is recalculated once after a short quiet period and a revised plan is proposed. An officer reviews and approves or rejects it; either choice is audited. **Confirmed reservations and collected goods are never changed automatically**; an officer moves a delivery with the Reallocate command, which re-checks eligibility. See [dynamic reallocation](docs/dynamic-reallocation.md).

## What-If Simulator

Seven read-only scenarios (volunteer withdraws, stock falls, deadline moves, route closes and others) on an in-memory copy. Nothing is saved. See [what-if simulator](docs/what-if-simulator.md).

## Algorithm comparison

On identical frozen snapshots of the simulated demonstration (`tools/benchmark_5b1.py`, full tables in [docs/benchmark-5b1.md](docs/benchmark-5b1.md)):

| Pickups | Method | Blankets placed | Trips | Optimality |
|---:|---|---:|---:|---|
| 25 | First eligible volunteer | 191 | 10 | heuristic |
| 25 | Nearest feasible volunteer | 215 | 10 | heuristic |
| 25 | WarmLink exact optimiser | **280** | 10 | **proven** |
| 25 | + multi-stop trips | 290 | 9 | heuristic |
| 100 | First eligible volunteer | 211 | 14 | heuristic |
| 100 | Nearest feasible volunteer | 235 | 14 | heuristic |
| 100 | WarmLink exact optimiser | **305** | 14 | **proven** |
| 100 | + multi-stop trips | 333 | 14 | heuristic |

At 5 and 10 pickups the optimiser was also checked against exhaustive search. The 100-pickup row includes 33 synthetic top-ups (marked in the raw file). These are simulated instances, not real shortages.

## Measured performance

Phase 5B already computed the exact allocation. **Phase 5B.1 does not place more blankets and its first solve is slower** (up to about 2.7×, at most 0.12 s). What improved is the follow-up analysis. Dense simulated instances, backup analysis for every planned pickup (Phase 5B stopped at 20 s):

| Pickups | Phase 5B | Phase 5B.1 | Target |
|---:|---|---|---|
| 25 | 0.65–0.98 s | 0.004–0.009 s | under 1 s |
| 50 | 9.4–17.2 s | 0.023–0.026 s | under 3 s |
| 100 | over 20 s, unfinished (9 to 12 of 100 done) | 0.14–0.19 s | under 5 s |

Results are identical wherever Phase 5B finished. Measured on one Windows machine, Python 3.12; timings vary. With the road graph the first travel matrix takes 5.8 s (5 pickups) to 21.9 s (100 pickups) and is then cached; it runs in the background. Details: [performance improvements](docs/performance-improvements.md), [dense benchmark](docs/benchmark-5b1-dense.md).

## Screenshots

All Demo Mode (simulated data); see [docs/screenshots/README.md](docs/screenshots/README.md).

| | |
|---|---|
| ![Command Centre](docs/screenshots/command-centre.png) | ![Allocation summary](docs/screenshots/unified-allocation-summary.png) |
| Command Centre with the allocation summary and reallocation panel | One allocation, five labelled figures, and why they differ |
| ![Route Intelligence](docs/screenshots/route-intelligence-road-network.png) | ![Backup readiness](docs/screenshots/backup-readiness.png) |
| Route Intelligence on the OpenStreetMap road graph | Backup readiness with analysis status |
| ![Multi-stop](docs/screenshots/multi-stop-trip-map.png) | ![Reallocation](docs/screenshots/dynamic-reallocation.png) |
| A multi-stop trip on the map | Dynamic reallocation after a volunteer withdraws |
| ![Traffic](docs/screenshots/simulated-traffic-scenario.png) | ![Mobile](docs/screenshots/mobile-volunteer-pickups.png) |
| A *simulated* congestion scenario | Volunteer pickups on a phone, with coarse distance bands |

## Optional road-network routing

Not needed for the demo. It makes route distances follow real roads.

```powershell
py -3.12 tools\setup_road_network.py        # asks first; downloads a 38 MB OpenStreetMap extract of Delhi; builds a 26 MB graph (about a minute)
```

Restart the server. No WarmLink data is sent in the download. The files go to `data/roads/` (not in Git). Optional second engine with Docker: `tools\osrm_docker.py`. See [advanced routing](docs/advanced-routing.md). Map data © OpenStreetMap contributors, [ODbL](https://www.openstreetmap.org/copyright).

## Live Mode

```powershell
.\start_live.bat          # Windows   (bash start_live.sh on Linux/macOS)
```

Runs on http://localhost:8080 with an empty board; the script asks you to create the first Duty Officer (password typed, not echoed). Never contains demonstration data. Details: [reference manual](docs/reference-manual.md).

## Testing

```powershell
py -3.12 -X utf8 -B -m unittest discover -s tests -t .      # about 6 minutes
```

Last full run: **933 tests, 910 passed, 0 failed, 23 skipped.** The skips are tests that need authorised real operational records (pending), opt-in live-internet or browser runs, or an OSRM engine; skipped is not passed. Browser checks (`tools/browser_check.py`, `browser_routes.py`, `browser_demo.py`, `browser_phase5b1.py`, `browser_phase5b2.py`) need Chrome or Edge and are run one at a time. Tests use temporary databases and never touch yours; keep a few hundred MB free in your temp folder. A teammate checklist is in [docs/team-testing-guide.md](docs/team-testing-guide.md); the history is in [docs/phase5B1-report.md](docs/phase5B1-report.md) and [docs/phase5B2-report.md](docs/phase5B2-report.md). The browser checks start their server through `tools/clockshim.py` where the demonstration world must not depend on the hour, and `tests/test_wallclock_independence.py` re-runs the frozen-world tests at several machine times.

## Known limitations

* Durations are **estimates**; no estimate has been compared with a timed real journey. **Live traffic is not connected**; traffic scenarios are simulated multipliers.
* The road graph covers central and south Delhi only. Foot and bicycle engines and goods-vehicle restrictions are not done.
* The allocation is exact but unchanged in quality from Phase 5B; multi-stop trips are a single-collection-point heuristic.
* **Demand forecasting was deferred**: the data (22 real nights, about 48 % of shelter-nights unreported, one night of matching weather) cannot support a validated model. The existing seven-night-median rule is the best baseline measured.
* Demo operations are simulated; no real stock, delivery or volunteer has been run through the system, so the Phase 3 business scenarios are **pending**.
* Authentication is local and basic (HTTP on 127.0.0.1, no multi-factor, no email verification or emailed reset).
* **AWS deployment is pending**: nothing has been deployed or validated.
* Only blankets are recorded; Python 3.12 is the only version tested.

Full list: [docs/known-limitations.md](docs/known-limitations.md).

## Future AWS architecture

Not built, not deployed. A template (`template.yaml`) describes a private Lambda function, a DynamoDB table (replacing SQLite for a shared board) and a CloudWatch log group; the routing endpoints are not yet available through that relay, and the road graph and background analyses would need a home (for example S3 and a worker). Possible next steps are Amazon Location Service for routing (an inert placeholder exists), Cognito for sign-in (the auth provider interface is ready), and a scheduled refresh of the public feeds. None of it has been tested. See the [reference manual](docs/reference-manual.md#shared-team-board-on-aws-optional) and [Phase 5.5A report](docs/phase5.5A-report.md).

**Phase 5C (prepared, still not deployed).** A fuller AWS design now exists alongside the local application, which is unchanged and remains the default: DynamoDB repositories, a Cognito sign-in provider, an event layer, a Lambda adapter that runs the same request handler, and an infrastructure template in `infra/aws/`. It was tested only against in-memory fakes; no AWS resource has been created, no AWS call has been made and no message has been sent. Start with [docs/aws-architecture.md](docs/aws-architecture.md) (includes the compatibility matrix), then [local testing](docs/aws-local-testing.md), [security](docs/aws-security.md), [cost estimate](docs/aws-cost-estimate.md), [deployment plan](docs/aws-deployment-plan.md), [rollback plan](docs/aws-rollback-plan.md), [service limitations](docs/aws-service-limitations.md) and the [Phase 5C report](docs/phase5C-report.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and open an issue with one of the templates. Third-party assets and data licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Documentation

[Quick start](docs/quick-start.md) · [Reference manual](docs/reference-manual.md) · [Architecture](docs/architecture.md) · [API contracts](docs/api-contracts.md) · [Database schema](docs/database-schema.md) · [Location and privacy](docs/location-and-privacy.md) · [Phase 5B.1 report](docs/phase5B1-report.md) · [Phase 5B.2 report](docs/phase5B2-report.md) · [Demo walkthrough](docs/demo-walkthrough.md)

AI assistance disclosure: this project was built with AI coding assistance from ChatGPT / Codex and Claude (Claude Code). See the [Winter Hacks rules](https://www.wemakedevs.org/aws/winter/rules).
