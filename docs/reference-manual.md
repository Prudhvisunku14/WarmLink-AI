# WarmLink AI: reference manual

The detailed reference that used to be the README: accounts, demand intelligence, dashboards, recording data, AWS relay, tests and the source map. For the project overview and quick start see the [README](../README.md); for a shorter route to a running demo see [quick-start.md](quick-start.md).

Winter relief coordination for the Blanket Run challenge · Team BOOMERS · AWS Winter Hacks 2026

## Quick Start

You need **Python 3.12** (3.10 or newer should work; 3.12 is what it was tested on) and Git. No AWS account, no API keys and no packages to install by hand.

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

Open **http://localhost:8081** (the script opens it for you). The first start builds the demonstration data, which takes about 10 seconds. It fetches the public DUSIB shelter report and Open-Meteo forecast; with no internet connection, use the manual command below with `--offline`.

### Demo logins

The demo accounts are generated on **your** computer the first time Demo Mode starts. Nothing is stored in this repository, and the passwords differ on every machine.

1. Open the file `demo/credentials.txt` inside the project folder (`notepad demo\credentials.txt` on Windows, `cat demo/credentials.txt` elsewhere).
2. Pick an email and password for the role you want to try: **Duty Officer**, **Supplier** or **Volunteer**.
3. Sign in at http://localhost:8081.

Demo accounts work only in Demo Mode. They cannot sign in to Live Mode. The page shows a *DEMO MODE* banner throughout. To follow a guided run-through, see the [demo walkthrough](demo-walkthrough.md); **Administration → Demonstration Control** (Duty Officer) rebuilds the simulated data at any time.

### Live Mode

```powershell
.\start_live.bat          # Windows       (bash start_live.sh on Linux/macOS)
```

Live Mode runs on http://localhost:8080 with an empty operations board and no accounts. The script asks you to create the first Duty Officer (password typed, not echoed). It never contains demonstration data.

### Manual start (fallback)

```bash
python -m venv .venv                      # optional; the app uses only the standard library
python run.py --demo --port 8081 --open   # Demo Mode        (add --offline to use the recorded public data)
python manage.py create-officer           # Live Mode, once
python run.py --port 8080 --open          # Live Mode
```

On Windows replace `python` with `py -3.12`. Press Ctrl+C to stop a server. `setup_windows.ps1` / `setup.sh` only create `.venv` and install `requirements.txt` (which is empty of packages).

### Real data and simulated data

| | Real | Simulated (Demo Mode only) |
|---|---|---|
| Shelters: names, codes, occupancy | DUSIB night-shelter report | — |
| Weather | Open-Meteo forecast | — |
| Suppliers, volunteers, blanket stock | — | Generated, labelled as demonstration |
| Requests, pickups, deliveries, receipts | — | Generated |
| Travel times and routes | — | **Estimated** (distance × 1.35 at assumed speeds). No road-network routing is performed |
| Live Mode | Starts empty. Only confirmed entries are shown | Never present |

Real public attendance is never turned into blanket stock or demand. Simulated records exist only in the separate `demo/` storage.

## What it does

* **Three role dashboards** (Duty Officer, Supplier, Volunteer) with server-enforced permissions, sessions and ownership rules.
* **Live public data**: shelter occupancy and weather for Delhi with freshness labels (Cached, Expired, Offline).
* **Inventory and pickups**: a stock ledger with atomic, idempotent claims, handover and receipt verification.
* **Demand intelligence**: incoming requests, officer verification, a single demand ledger.
* **Optimisation**: exact lexicographic allocation, backup analysis and volunteer criticality.
* **Maps**: interactive Delhi operations map and route maps.
* **Route Intelligence and What-If Simulator** (Phase 5B): volunteer matching with explained rejections, and seven read-only what-if scenarios.
* **Demo Mode**: a generator for realistic simulated operations (scenarios A to Z) kept apart from Live Mode.

## Technology stack

Python 3.12 standard library (`http.server`, `sqlite3`); vanilla JavaScript ES modules with a vendored copy of Leaflet for maps and a strict content-security-policy (no build step, no Node); SQLite storage; optional AWS SAM template and Lambda relay (not used locally); headless Chrome for the browser checks.

## Architecture

```
 Browser (vanilla ES modules, role dashboards, maps)
        │  HTTP + session cookie + CSRF
        ▼
 run.py  ── role and ownership checks ──►  app/service.py ─► atomic board (SQLite)
        │
        ├─ app/auth.py                    accounts, sessions            (auth.sqlite)
        ├─ app/demand.py, operations.py   requests, ledger, analytics   (demand.sqlite)
        ├─ app/feeds.py                   public DUSIB + weather
        ├─ app/route_provider.py, routing.py, travel_matrix.py
        ├─ app/geo_optimise.py, optimise.py   allocation, backups, criticality
        ├─ app/simulation.py              what-if (works on a copy, read-only)
        └─ app/demo.py, demo_seed.py      simulated operations (demo/ storage only)
```

More detail: [architecture](architecture.md), [database schema](database-schema.md), [API contracts](api-contracts.md), [location and privacy](location-and-privacy.md), [Phase 5B report](phase5B-report.md).

## Testing

```bash
python -m unittest discover -s tests -t .
```

About six minutes; 760 tests, 737 pass and 23 are skipped (pending real-world verification or opt-in), as of Phase 5B.1. Tests use temporary databases and never touch your own; make sure your temporary-files drive has at least a few hundred MB free. Browser checks (`tools/browser_*.py`) need Chrome or Edge and are run one at a time. Details further down.

## Known limitations

* Road routing uses an OpenStreetMap road graph you build once (`py -3.12 tools\setup_road_network.py`); without it, or outside its area, journeys keep a labelled straight-line estimate. Durations come from road-class speeds, not live traffic, and have not been compared with real journeys. Live traffic is not connected.
* Live Mode cannot propose a geographical plan until a road graph or a local routing engine is connected.
* Everything operational in Demo Mode is simulated.
* The AWS deployment is a later phase and is not part of the local setup.

The full list is under [Limitations](#limitations) below.

WarmLink AI helps a winter relief coordinator answer two questions with real data:

1. **Which shelters should we contact tonight?** Answered from the public DUSIB night-shelter report and the Open-Meteo forecast for Delhi.
2. **What can go out now?** Answered only from team-confirmed blanket counts, shelter requests and driver routes. This is the existing stock ledger and maximum-flow route planner.

The two never mix. Public attendance is shown as *people reported by a shelter*. It is never converted into blanket stock, blanket demand, volunteers, routes or deliveries. The operations board starts empty, and a blank board means nobody has reported anything yet.

> "AI" is the project name. The follow-up list is built from explicit, published rules (a median comparison and capacity checks) and the dispatch suggestion comes from an exact maximum-flow algorithm. There is no trained machine-learning model.

## Manual setup on Windows (Live Mode, detailed)

Python 3.12, standard library only. Open PowerShell in the folder that contains `run.py`.

**1. Create the first Duty Officer (once).** There are no default accounts and no built-in administrator password. The command asks for a name, an officer code, an email and a password (typed twice, not echoed):

```powershell
py -3.12 manage.py create-officer
```

**2. Start the server.**

```powershell
py -3.12 run.py --port 8080 --open
```

`python run.py --port 8080 --open` works too if `python` on your PATH is Python 3.12. The page opens at http://127.0.0.1:8080/. Press Ctrl+C to stop. (Port 8080 is used throughout these instructions because port 8765 belongs to another application on the development machine.)

**3. Sign in** from the landing page. Suppliers and volunteers register themselves there; see [user registration](user-registration.md).

On start-up the server fetches the public sources and then checks every five minutes whether one is due. Weather refreshes hourly; the shelter report refreshes every six hours, and a failed attempt is retried after 15 minutes. Use `--no-feeds` to run without contacting any public source.

| Option | Meaning |
|---|---|
| `--open` | Open the browser |
| `--port 8080` | Local port (127.0.0.1 only; 8080 is the default) |
| `--db PATH` | Operational board SQLite file. Default is `live-counts.sqlite` in this folder |
| `--demand-db PATH` | Demand database (requests, reports, verification history). Default is `demand.sqlite` in this folder. Separate from the board, the accounts and public data |
| `--auth-db PATH` | Accounts database. Default is `auth.sqlite` in this folder. Separate from the board and from public data |
| `--secure-cookies` | Mark the session cookie `Secure` (use when serving over HTTPS) |
| `--no-feeds` | Do not refresh public context |
| `--check-sources` | Fetch and validate both public sources once, print a summary, store nothing, exit |
| `--ddb http://127.0.0.1:8000` | Use DynamoDB Local instead of SQLite |
| `--cloud FUNCTION_NAME` | Relay through a private AWS Lambda (see below) |
| `--demo` | Demo Mode: separate simulated storage in `demo/` (cannot be combined with `--db`, `--auth-db`, `--demand-db`, `--ddb`, `--cloud`). Also `--demo-dir`, `--offline`, `--reseed` |
| `--map-tiles osm\|none` | Map background: OpenStreetMap tiles requested by your browser (default) or none (no outside request) |

Test the real public connections without starting the app:

```powershell
py -3.12 run.py --check-sources
```

## Accounts and roles (Phase 5.5A)

The workspace selector is gone. Everyone signs in, the **server** decides the role from the account, and each role gets its own dashboard. Three roles exist; nobody can register as anything else.

| Role | How the account is made | Dashboard |
|---|---|---|
| **Duty Officer** | The first one with `manage.py create-officer`; more only by a single-use invitation from an existing Duty Officer | 22 screens in eight groups: Command Centre, Live Shelter Intelligence, Weather Monitoring, **Demand Overview, Incoming Requests, Citizen Reports, Verification Queue, Verified Requirements, Demand Map**, Shelter Requirements, Supplier Management, Inventory Overview, Volunteer Management, Pickup Coordination, Delivery Tracking, Allocation Optimisation, Backup Recommendations, Operational Data Readiness, CSV and JSON Imports, Approval Requests, Activity History, Settings |
| **Supplier** | Self-registration, then approval by a Duty Officer | 10 screens: Dashboard, My Organisation, My Inventory, Add Blanket Stock, Pickup Requests, Scheduled Collections, Handover Confirmation, Donation History, Notifications, Profile. Sees and records only its own collection points |
| **Volunteer** | Self-registration (active at once) | 9 screens: Dashboard, Available Pickups, My Availability, My Assignments, Active Delivery, Delivery History, My Contributions, Notifications, Profile. Sees eligible pickups with the area only; collection-point details appear after a claim |

Signed-out visitors see only the public landing page: mission, live public Delhi shelter summary and weather with freshness chips, how it works, the three role cards and log in / register.

* Passwords are hashed with scrypt (a per-password salt, constant-time comparison). Sessions are server-side; the browser holds only an HttpOnly, SameSite=Strict cookie. Nothing secret is kept in `localStorage`. State-changing requests carry a CSRF token and are checked for origin.
* Every endpoint checks the role on the server: no session is 401, a role that is not allowed is 403. Hiding a screen is only a convenience.
* Existing operational records are never assigned to a new account automatically. A Duty Officer links them explicitly.
* Documents: [authentication](authentication.md), [role permissions](role-permissions.md), [user registration](user-registration.md), [Phase 5.5A report](phase5.5A-report.md) (including its security limitations).

## Demand intelligence (Phase 5.5B)

Anyone can ask for blankets or report someone in need **without an account** from the landing page. Nothing they submit becomes demand until a Duty Officer verifies it.

* **Request Blankets** (`#request`): shelters and relief organisations choose their DUSIB shelter from the real public list (or enter another organisation, which stays unverified), state the requirement and leave a private contact. They receive a reference and a private tracking code and follow progress at `#track`.
* **Report Someone in Need** (`#report`): an unverified lead from the public. It never creates demand and dispatches nothing. Browser location is optional and only requested after a button press.
* **Shelter verification links**: a Duty Officer can create a single-use, expiring, revocable link for one shelter and share it themselves. WarmLink sends no email, SMS or WhatsApp.
* **Demand Management** (Duty Officer): Demand Overview, Incoming Requests, Citizen Reports, Verification Queue, Verified Requirements and Demand Map. Verification is recorded, repeatable and writes the shelter's requirement to the board exactly once, after which the existing planner, optimiser, pickups and deliveries take over.

Start as before (`py -3.12 run.py --port 8080`). The public forms are for **local testing**: a link on `127.0.0.1` cannot be opened by anyone else, and opening them to the internet stays disabled until production security and HTTPS exist. See [demand intelligence](demand-intelligence.md), [request verification](request-verification.md), [citizen reporting](citizen-reporting.md), [demand prioritisation](demand-prioritisation.md), [location and privacy](location-and-privacy.md) and the [Phase 5.5B report](phase5.5B-report.md).

## Demo Mode and geographical intelligence (Phase 5A)

WarmLink runs in two separate environments.

| | Live Mode | Demo Mode |
|---|---|---|
| Start | `py -3.12 run.py --port 8080 --open` | `py -3.12 run.py --demo --port 8081 --open` |
| Data | Real DUSIB, real Open-Meteo, genuine records only | Real DUSIB names, codes and occupancy and real weather, plus **simulated** suppliers, volunteers, requirements, pickups, deliveries and a 14-day history |
| Storage | `live-counts.sqlite`, `auth.sqlite`, `demand.sqlite` | `demo/board.sqlite`, `demo/auth.sqlite`, `demo/demand.sqlite` (separate, git-ignored) |
| Banner | none | **DEMO MODE — Live public data with simulated relief operations.** on every screen |

* The first demo start builds the simulated operations (about 6 s, deterministic, relative to now) and writes generated demonstration passwords to `demo\credentials.txt` (local, git-ignored; there are no default or hard-coded passwords). Add an account with `py -3.12 tools\seed_demo.py --add-account`. Demo accounts cannot sign in to Live Mode.
* **Live Operations Map** (Duty Officer): shelters, collection points, volunteers, requirements and active deliveries with search, layers, filters, clustering, a details panel and a list alternative; positions are labelled by how they were established (verified, candidate, approximate, simulated). A compact preview sits on the Command Centre. **Operations Analytics** computes every figure from the stored records. **Demonstration Control** (Demo Mode only) loads scenarios A–Z, recalculates with the real optimiser and resets the simulation.
* Maps use Leaflet (vendored). By default your browser requests OpenStreetMap tiles; `--map-tiles none` makes no outside request. Nothing sends email or SMS. Geolocation is requested only after a button press and never tracked.
* Check everything: `py -3.12 tools\validate_demo.py --rebuild-check`. Documents: [demo mode](demo-mode.md), [demo data generation](demo-data-generation.md), [geographical intelligence](geographical-intelligence.md), [geocoding pipeline](geocoding-pipeline.md), [map architecture](map-architecture.md), [demo scenarios](demo-scenarios.md), [Phase 5A report](phase5A-report.md).
* Demonstration results are simulated operations. They are never evidence of real deliveries or real impact.

## The Duty Officer dashboard

The Command Centre also carries **Which pickup needs a backup?** (Phase 4, read-only derived analysis). The earlier ten workspaces were folded into the sixteen screens above; everything they did is preserved:

| Screen | What it does |
|---|---|
| **Command Centre** | Public monitoring (monitored, reporting and missing shelters, follow-up, above capacity, completeness, forecast, 14-night trends) and team-confirmed operations (on hand, available, reserved, in transit, outstanding demand, routes, active deliveries, receipts) in **separate sections**. Delivery lifecycle section (active reservations, conflicting claims, reconciliation, expiring reservations, in transit, partial deliveries, awaiting receipt), then the **Action required** queue |
| **Live Shelter Intelligence**, **Weather Monitoring** | Phase 1 monitoring: Follow-up, All shelters (search, filter, sort, detail with chart) and Weather |
| **Shelter Requirements** | Record a request by picking the shelter from the real DUSIB list (official NS code), update it, see reserved, in transit, incoming and uncommitted quantities and every receipt. Confirm full or partial receipts. Officers can also record a verification check |
| **Supplier Management**, **Approval Requests** | Supplier accounts and their collection points; approve or reject suppliers; invitations for further officers; records without an owner; audit trail |
| **Inventory Overview** | Blanket ledger by centre with totals, the max-flow route plan and item types |
| **Volunteer Management**, **Pickup Coordination**, **Delivery Tracking** | Volunteer accounts and availability; shared pickups, reservations and cancellations; every delivery with its lifecycle, quantities (picked = delivered + in transit + returned), timeline and next steps |
| **Allocation Optimisation**, **Backup Recommendations** | Phase 4 read-only analysis |
| **Operational Data Readiness**, **CSV and JSON Imports** | Phase 4.5: what is missing, and validated, previewed imports |
| **Activity History** | The board's audit log, with a *Rejected writes* filter |
| **Settings** | City, refresh interval (browser only), signed-in account, change password |

*Collection Points* and *Data Sources* remain reachable by link (`#collection`, `#sources`) and from the screens that point to them.

The top bar carries the city selector (Delhi only), a connection indicator with the board revision, freshness chips for each public source and a notification bell fed by real board events. Every figure is labelled with one of five origins: **Live public**, **Cached public**, **Team-confirmed**, **Expired** or **Unavailable**, each with a shape marker so the state never depends on colour alone. Unknown is never shown as zero: an empty board reads *Awaiting verified inventory*.

Old links keep working: `#overview`, `#shelters`, `#weather` and `#operations` redirect, and `#shelters/002` opens that shelter's detail.

### How the follow-up list is built

- **Latest night** is the newest date column in the DUSIB report that holds night reports. Day and Average columns are never read.
- **Change** = latest night attendance − median of the **seven preceding calendar nights**, calculated only when **at least three** of those nights have a published value. `NA` stays unknown; a published `0` counts as zero.
- **Contact first**: attendance above listed capacity, or a rise of at least 5 people *and* 20% of the median.
- **Follow up**: a rise of at least 2 people *and* 5% of the median, or attendance at 90% or more of listed capacity.
- **Missing latest report**: no report for the latest night but a report earlier in the 14-night window. These are listed separately; those last heard from within seven nights are tagged **Confirm missing report**.
- Every reason is written out in plain language, for example "Attendance rose by 2 (+6%) compared with the prior seven-night median of 35 (7 valid nights, 9 Dec–15 Dec)."

See [docs/data-pipeline.md](data-pipeline.md) for the full rules and validation.

## Recording operational data

These rules apply to Collection Points, Shelter Requests, Volunteer Centre and Delivery Tracking. The ledger rules are unchanged from WarmLink Live.

- Designate one trusted coordinator for each physical point and agree on the same point code across shifts. Use the Recount button on an existing row when possible, because different spellings create duplicate points.
- **Record count** takes the total blankets physically on hand, including reserved stock awaiting pickup. Exclude goods already handed to drivers, unusable items and pledges. Save immediately after counting and set an honest validity deadline in IST. A confirmed zero is accepted. A recount replaces the balance; record new arrivals through a full recount.
- **Record request** takes the quantity a shelter still needs, including commitments that have not yet arrived. The shelter confirms its own total and delivery deadline. Shelter attendance is not a request. Pick the shelter from the DUSIB list so the request carries its official code; a shelter outside the list can be entered by name.
- A recount or request **below current commitments** is saved and flagged *Reconciliation required*. Nothing is reassigned automatically, and loads in transit are never moved.
- **Confirm volunteer route** records a real volunteer code, departure, arrival, collection point, destination and capacity. Nobody is contacted automatically.
- Codes, names and organisations reject email addresses and anything with seven or more digits in a row, so phone numbers cannot be stored.
- Reserve only after acceptance. Confirm pickup at physical handover. Confirm a receipt only after the destination acknowledges it. If the driver never collected, cancel. If goods physically return, confirm the return and recount.

### Shared pickups and deliveries (Phase 3)

- **Post pickup** (coordinator): a quantity from one verified count to one confirmed request, with a pickup deadline and a delivery deadline. Every registered volunteer sees it. Nothing is reserved yet.
- **Register availability** (volunteer): carrying capacity and an availability window, identified by volunteer code only.
- **Claim**: one volunteer takes the pickup. If two claim at once, exactly one succeeds. The other is told *"Another volunteer claimed this pickup first. Nothing was reserved for you."* and nothing is reserved for them.
- **Pickup**: record what was actually collected. That quantity leaves *on hand* and the reservation.
- **Receipt**: the shelter confirms what it actually received. A partial receipt keeps the rest in transit and never completes the delivery. Repeated partial receipts are safe.
- **Demand cut or recount below commitments**: the record is saved and linked deliveries are flagged *Reconciliation required*.
  - Before pickup: a coordinator adjusts or cancels, and the stock is released atomically.
  - After pickup: custody stays with the volunteer. The app lists verified alternative shelters. Changing the destination needs explicit approval and a reason, or the volunteer starts a **return to centre**.
  - Nothing is delivered, redirected or released automatically.
- **Expired reservation**: shown, never auto-released. A coordinator checks where the goods are and records *not collected* (release) or *collected* (late pickup).
- **Returned goods** are not added back to stock. The centre is blocked until it is recounted.

Rules, state diagrams and reason codes: [concurrency control](concurrency-control.md), [inventory invariants](inventory-invariants.md), [delivery state machine](delivery-state-machine.md).

The ledger counts individual blankets. Available = on hand − uncollected reservations. Open demand = current request − reserved and moving quantities. The planner computes maximum flow from eligible collection-point stock through confirmed direct driver routes to open requests. It does not decide recipient priority, estimate traffic, infer demand from attendance or guarantee a physical delivery. Suggestions stay separate from reservations.

The default SQLite file `live-counts.sqlite` stays in this folder. Keep it private and backed up, and do not commit it. Separate local copies do not synchronise, so choose one shared backend before field collection.

## Shared team board on AWS (optional)

This mode needs AWS access and IAM setup, and may incur costs. Nothing has been deployed by this project. Never publish credentials. It requires the [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), temporary AWS credentials and Python 3.12.

```powershell
$env:AWS_DEFAULT_REGION="ap-south-1"
py -3.12 -m pip install -r requirements-aws.txt
sam validate --lint --region ap-south-1
sam build
sam deploy --guided --region ap-south-1
```

The stack creates a private Lambda function, a DynamoDB table, a CloudWatch log group and an optional EventBridge schedule (`RefreshState`, DISABLED by default). The Lambda function has no public endpoint. It accepts three events:

| Event | Effect |
|---|---|
| `{"command": {...}}` | Read or change the operational board (conditional write on its revision) |
| `{"public": true, "city": "delhi"}` | Return the stored public monitoring view. Read-only. `city` is optional |
| `{"scheduled": true}` | Refresh due public sources into separate `PUBLIC#…` items. The board is not touched |

Each additional operator runs:

```powershell
$env:AWS_DEFAULT_REGION="ap-south-1"
py -3.12 run.py --cloud YOUR_FUNCTION_NAME --no-feeds --open
```

If `RefreshState` is ENABLED, use `--no-feeds` on every client so that only the schedule refreshes public context. Otherwise one coordinator omits `--no-feeds`. Give each operator an individual AWS identity restricted to `lambda:InvokeFunction` on that function. This is a trusted-team pilot: team member codes are self-reported audit labels, not identity verification.

### DynamoDB Local

Not run in this project. It needs:

- `boto3` for Python 3.12 (`py -3.12 -m pip install -r requirements-aws.txt`)
- a running [DynamoDB Local](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/DynamoDBLocal.DownloadingAndRunning.html) on port 8000, either from Docker (`docker run --rm -p 8000:8000 amazon/dynamodb-local`) or from the Java download (Java 17+)
- dummy credentials, because DynamoDB Local ignores them but boto3 requires them

```powershell
$env:AWS_ACCESS_KEY_ID="local"; $env:AWS_SECRET_ACCESS_KEY="local"; $env:AWS_DEFAULT_REGION="ap-south-1"
py -3.12 tests/test_live.py --ddb http://127.0.0.1:8000
py -3.12 run.py --ddb http://127.0.0.1:8000 --no-feeds --open
```

## Which pickup needs a backup? (Phase 4)

A read-only panel in the Command Centre. From confirmed records only (unreserved stock, uncommitted demand, open pickups, volunteer capacity and availability, confirmed routes, deadlines) it computes:

- **F**: the most blankets currently assignable, by an exact optimisation over indivisible pickups that shares one stock-and-demand pool with the legacy route planner
- **criticality** of each volunteer: F minus the optimum without that volunteer
- **worst remaining capacity** after any one withdrawal, and the blankets at risk
- the **top three pickups needing a backup**, each with verified replacement options, the pickups a replacement would displace, the reasons and a suggested coordinator action
- a **checklist** of missing records when the analysis cannot run (unknown is never shown as zero)

Everything is labelled *Derived analysis*. Nothing is assigned, cancelled or redirected, and no probabilities or outcomes are claimed. If the solver reaches its limit, the panel says **"Feasible, not proven optimal"**. See [optimisation model](optimisation-model.md), [volunteer criticality](volunteer-criticality.md), [backup recommendation](backup-recommendation.md) and the [Phase 4 report](phase4-report.md).

```powershell
py -3.12 -X utf8 -m unittest tests.test_phase4 -v
py -3.12 -X utf8 tools\benchmark_optimiser.py
py -3.12 -X utf8 tools\verify_authorised.py --records C:\path\to\authorised-commands.json --only S
```

## Operational data readiness and import (Phase 4.5)

The Command Centre now shows an **Operational data readiness** table: verified inventory, confirmed shelter requests, volunteer availability, eligible direct routes, open pickups and delivery confirmations. Each row gives the confirmed count, last verification, missing and expired information, the next action and a link to the existing form. A category with no record is **Missing**, never zero.

A coordinator can also load records they already hold from a CSV or JSON file (local server only, never in `--cloud` mode). Templates are headers only. Every file is validated and previewed without any write; commit goes through the same commands as the forms, and a file that was already imported is refused. No phone numbers or personal data are accepted. See [real data import](real-data-import.md), [operational data collection](operational-data-collection.md) (workflow, provenance table, location and routing notes) and [optimisation performance](optimisation-performance.md) (measured solver results and the CP-SAT evaluation). Public shelter data has no coordinates, so travel is labelled **"Time-window eligible; travel feasibility unverified."** Report: [Phase 4.5](phase4.5-report.md).

```powershell
py -3.12 -X utf8 -m unittest tests.test_phase45 -v
```

Phase 5.5B tests (`tests/test_phase55b.py`: request and report validation, privacy, verification lifecycle, invites, coordinates, prioritisation, HTTP access control) use temporary databases only:

```powershell
py -3.12 -X utf8 -B -m unittest tests.test_phase55b -v
```

## Routing, matching and what-if simulation (Phase 5B)

Two Duty Officer pages under **Optimisation**, plus a fuller volunteer view.

* **Route Intelligence** evaluates every open pickup against every registered volunteer (vehicle, capacity, distance limit, opening hours, deadlines, shift), recommends a plan by exact optimisation, explains who was ruled out and why, and shows criticality, backups and a comparison with two simpler methods.
* **What-If Simulator** shows what would still be deliverable if a volunteer withdrew, stock fell, a deadline moved or a route closed. It works on an in-memory copy and saves nothing.
* **Volunteers** see estimated distance and time before claiming, and after claiming their own route map and a six-step delivery timeline.

**No road-network routing is performed by default.** Demo Mode estimates journeys (straight-line distance × 1.35 at configured speeds) and labels them *Estimated travel time — simulation model*. Live Mode shows straight-line distance only and leaves travel time unverified. A routing engine you host on the same machine can be connected with `WARMLINK_OSRM_URL`; see [the routing engine](routing-engine.md).

Documents: [routing engine](routing-engine.md), [travel-time model](travel-time-model.md), [geographical optimisation](geographical-optimisation.md), [volunteer matching](volunteer-matching.md), [what-if simulator](what-if-simulator.md), [algorithm comparison](algorithm-comparison.md), [demo walkthrough](demo-walkthrough.md), [Phase 5B report](phase5B-report.md).

## Advanced routing, multi-stop trips and reallocation (Phase 5B.1)

* **Real road routing, optional and local.** `py -3.12 tools\setup_road_network.py` (asks first) downloads a public OpenStreetMap extract of Delhi (about 38 MB, no WarmLink data is sent) and builds a local road graph. Nothing is sent anywhere afterwards; without the graph the app still runs on labelled estimates. A locally hosted OSRM engine can be added per vehicle profile (`tools\osrm_docker.py`). Map data (c) OpenStreetMap contributors, ODbL. Durations are estimated from road-class speeds and are **not live traffic**.
* **One allocation engine.** Route Intelligence, the Command Centre, volunteer recommendations, What-If and Reallocation read one snapshot. Five labelled metrics and per-pickup exclusion reasons explain why the capacity-only figure is larger than the geographic one.
* **Backups and criticality in the background**, with a status (pending, calculating, completed, partially completed, timed out, stale). Backup analysis for 100 dense pickups went from over 20 s (unfinished) to under 0.2 s with identical results; the primary allocation is not faster and not better than Phase 5B (see [performance improvements](performance-improvements.md)).
* **Multi-stop trips** of two to four deliveries from one collection point, one active trip per volunteer, with per-delivery receipts.
* **Dynamic reallocation** proposals an officer reviews, approves or rejects. Nothing confirmed or collected is moved automatically.
* **Traffic**: live traffic is inert; the demonstration offers clearly labelled simulated scenarios and graph-only road closures.
* **Privacy**: volunteers see coarse distance bands before claiming, location updates are limited, positions expire at the end of the shift.
* **Predictive demand**: audited against baselines and **not implemented as a model**: the data is not sufficient (see [predictive demand](predictive-demand.md)).
* **26 demonstration scenarios (A to Z)**, whose results come from the real engine.

Documents: [advanced routing](advanced-routing.md), [multi-stop optimisation](multi-stop-optimisation.md), [dynamic reallocation](dynamic-reallocation.md), [traffic routing](traffic-routing.md), [predictive demand](predictive-demand.md), [performance improvements](performance-improvements.md), [team testing guide](team-testing-guide.md), [known limitations](known-limitations.md), [Phase 5B.1 report](phase5B1-report.md).

Optional settings live in `.env` (copy `.env.example`; every line is commented out). Benchmarks: `py -3.12 -X utf8 tools\benchmark_5b1.py` (add `--road-graph`, or `--dense 25,50,100 --seeds 3 --cap 20`).

## Public sources and licences

- [DUSIB night shelter occupancy report](https://delhishelterboard.in/occupancy-report/index-dt.php), Delhi Urban Shelter Improvement Board. WarmLink requests the latest 14 nights through the page's own date form and stores only shelter code, name, type, listed capacity and published night attendance. Agency, Day and Average columns are not stored. Figures may lag or be revised by the publisher. The page's "Updated on" time is when the page was rendered, not when the report was compiled.
- [Open-Meteo](https://open-meteo.com/en/docs). Hourly air and apparent temperature for one central Delhi point (28.66 N, 77.22 E). Weather data by Open-Meteo.com, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). No official cold-wave alert is inferred.

Delhi is the only covered city. Other cities can be added through `app/cities.py` and a validated adapter; the interface does not claim coverage that does not exist.

## Tests

```powershell
py -3.12 -X utf8 -m unittest discover -s tests -v
```

Phase 5B.1 adds `tests/test_phase5b1.py` (exact sensitivity and warm start against an exhaustive solver), `test_roads_traffic.py` (road graph against brute force), `test_multistop.py`, `test_reallocation.py`, `test_scenarios_s_to_z.py`, `test_privacy_5b1.py`, `test_forecast_audit.py`, `test_osrm_profiles.py` and `test_repository_ready.py` (clean-copy start and secret scan), plus `tools/browser_phase5b1.py`, `tools/benchmark_5b1.py`, `tools/verify_roadgraph.py` and `tools/demand_forecast_audit.py`.

Phase 5B adds `tests/test_phase5b.py` (routing, eligibility, the optimiser against exhaustive search, simulation, permissions; road-network and real-delivery verification are pending and skipped), `tools/browser_routes.py` (five widths, three roles, simulated data) and `tools/benchmark_routing.py`.

Phase 5A adds `tests/test_phase5a.py` (116 tests on temporary demonstration folders; simulated-operations tests, which are not real-world verification), `tools/browser_demo.py` and `tools/validate_demo.py`. Phase 5.5A adds `tests/test_phase55a.py` (authentication, sessions, CSRF, rate limiting, role permissions, ownership, role-scoped views, direct API enforcement, privilege escalation, first-officer CLI). Run it alone with `py -3.12 -X utf8 -m unittest tests.test_phase55a -v`; its auth-only test identities live in temporary storage and the operational business scenario stays **pending**.

The offline suite uses minimised real snapshots from 17 December 2026 in `tests/fixtures/`, temporary SQLite files and local HTTP tests. It never opens `live-counts.sqlite`. Phase 3 tests (`tests/test_phase3.py`) are reported in tiers:

| Tier | What runs | Status |
|---|---|---|
| Storage | Barrier-synchronised writers on one revision (test A), conflict log outside the board | Runs offline |
| Protocol | `execute()` with the business rules replaced by a probe: many claims on one pickup (B), two volunteers (C), duplicate and same-ID races (D), changed payload (E), lost reply and receipt eviction (F), public refresh during a write (R) | Runs offline. Creates no business data |
| Rules | Transition table, invalid transitions (H), quantity guards, conservation arithmetic (Q), invariant checker, empty-board rejections, legacy boards, scheduler, DynamoDB code path against an emulator | Runs offline |
| Business | B, C, G, I–P on **authorised records**, with conservation (Q) audited after each | **Pending** (skipped) until records are supplied |

Run the business scenarios on authorised records. They are replayed into a new temporary SQLite file, and a scenario the records cannot support is reported PENDING, never PASS:

```powershell
py -3.12 -X utf8 tools\verify_authorised.py --records C:\path\to\authorised-commands.json
py -3.12 -X utf8 tools\verify_authorised.py --records C:\path\to\authorised-commands.json --only B,C,K
$env:WARMLINK_AUTHORISED_RECORDS="C:\path\to\authorised-commands.json"; py -3.12 -X utf8 -m unittest tests.test_phase3 -v; Remove-Item Env:WARMLINK_AUTHORISED_RECORDS
```

The records file is a JSON list of commands exactly as the dashboard sends them (`count`, `request`, `available`, `pickup` …) without `id` and `version`, and its deadlines must still be in the future. The exit code is 0 when all runnable scenarios passed, 1 when one failed, and 2 when nothing could run.

To also test the live public endpoints:

```powershell
$env:WARMLINK_LIVE="1"; py -3.12 -m unittest tests.test_sources_live -v; Remove-Item Env:WARMLINK_LIVE
```

Browser checks (headless Chrome or Edge at 390, 768, 1024 and 1440 px, every navigation item and control, on a temporary database; form submissions are intercepted so nothing is written):

```powershell
py -3.12 -X utf8 tools\browser_check.py
py -3.12 -X utf8 tools\browser_check.py --public live
```

Phase 3 browser checks intercept replies to cover the following cases:
- a double-click sends one request
- a retry reuses the request ID
- a reused ID whose first submission was saved blocks the form
- terminal conflicts block the form
- a lost reply followed by a refresh is checked, never resubmitted
- other tabs are notified
- the rejected-write log is shown

Positive operational flows (recording real counts, reserving, delivering) are **pending**: they run only against a JSON file of team-authorised commands, replayed into a temporary copy:

```powershell
$env:WARMLINK_AUTHORISED_RECORDS="C:\path\to\authorised-commands.json"; py -3.12 -m unittest tests.test_phase2 -v; Remove-Item Env:WARMLINK_AUTHORISED_RECORDS
```

## Source map

| Path | Role |
|---|---|
| `run.py` | Local server (127.0.0.1 only), static files, session and role checks on every endpoint, `/api`, `/api/public`, `/api/auth/*`, `/api/officer/*`, refresh loop, `--check-sources` |
| `manage.py` | Interactive account CLI: `create-officer`, `reset-password`, `list-accounts` (passwords only through a hidden prompt) |
| `app/auth.py` | Authentication: provider interface and local provider, scrypt hashing, sessions, CSRF, rate limits, registration, invitations, ownership, audit (own `auth.sqlite`) |
| `app/access.py` | Role permissions, endpoint map, ownership checks, role-scoped supplier and volunteer views, Duty Officer directory |
| `app/feeds.py` | DUSIB and Open-Meteo fetchers, parsers, validation, refresh cadence, freshness |
| `app/monitoring.py` | Median comparison, signals, tiers and plain-language reasons |
| `app/cities.py` | City coverage registry (Delhi) |
| `app/service.py` | SQLite and DynamoDB stores, public records, board commands (receipts, conditional write, retry and rebase), rejected-write log, Lambda handler |
| `app/plan.py` | Stock lifecycle, validation, item types, shared pickups, claims, delivery state machine, reconciliation, delivery history and maximum-flow route planner (allocation logic unchanged) |
| `app/optimise.py` | Phase 4 criticality and backup analysis: exact solver, cache, explanations (read-only) |
| `app/invariants.py` | Inventory and lifecycle invariants checked before every write |
| `app/operations.py` | Derived dashboard figures: totals, request and centre status, delivery states, next steps, alternatives, pickups, Action required |
| `web/` | `index.html`, `style.css`, `app.js` (shell), `api.js`, `store.js`, `validate.js`, `forms.js`, `fields.js`, `workflows.js`, `components.js`, `charts.js`, `util.js`, `views/*.js` (one module per Duty Officer screen), `site.js` (public site, login, registration), `roles.js` (role navigation and screens), `portal/*.js` (supplier and volunteer dashboards) |
| `tools/browser_check.py` | Headless browser checks across four viewport widths, including the public site, registration, the three dashboards and access control (`browser_auth.py`, `bc_common.py` are its helpers) |
| `tools/capture_audit.py` | Captures the `UI_Audit_Screenshots/` set on temporary storage and writes `UI_Audit.zip` |
| `tools/benchmark_optimiser.py` | Timing of the optimiser on abstract seeded instances |
| `tools/verify_authorised.py` | Opt-in Phase 3 business verification on authorised records (temporary copy only) |
| `app/importer.py` | Coordinator-only CSV/JSON import: validation, preview on a copy, commit through `execute()` |
| `tests/` | Unit, isolation, HTTP, Phase 2, Phase 3, Phase 5.5A authentication and access tests (`authhelp.py` starts a server on temporary storage) and opt-in live tests; `fixtures/` with the minimiser script |
| `app/geo.py`, `app/demo.py`, `app/demo_seed.py`, `app/analytics.py` | Phase 5A: gazetteer, location states and geocoding pipeline, map payload; Demo Mode environment, scenarios and isolation guards; the simulated-operations seeder; computed analytics |
| `web/map/`, `web/views/opsmap.js`, `analytics.js`, `demo.js`, `web/portal/location.js`, `web/vendor/leaflet/` | Phase 5A map provider seam, SVG markers, Live Operations Map, analytics, Demonstration Control, supplier and volunteer location panels, vendored Leaflet |
| `tools/seed_demo.py`, `validate_demo.py`, `benchmark_demo.py`, `browser_demo.py`, `capture_v4.py` | Phase 5A: build demonstration data and accounts, validate it and the isolation, time the optimiser on it, browser checks, screenshots (`UI_Audit_V4_Screenshots/`) |
| `app/route_provider.py`, `routing.py`, `travel_matrix.py`, `geo_optimise.py`, `simulation.py`, `route_api.py` | Phase 5B: routing providers, journey and eligibility rules, frozen travel matrix, geographical optimiser, what-if simulator, `/api/routes/*` |
| `web/views/routeintel.js`, `whatif.js`, `web/map/routemap.js`, `web/routes.css` | Phase 5B screens and the route map |
| `app/roadgraph.py`, `roadbuild.py`, `osmpbf.py`, `allocation.py`, `sensitivity.py`, `analysis.py`, `eligibility.py`, `multistop.py`, `reallocation.py`, `traffic.py`, `forecast_baselines.py` | Phase 5B.1: road graph build and search, canonical allocation, exact sensitivity, background analyses, shared eligibility, multi-stop trips, reallocation proposals, traffic scenarios, forecast baselines |
| `tools/setup_road_network.py`, `osrm_docker.py`, `verify_roadgraph.py`, `benchmark_5b1.py`, `demand_forecast_audit.py`, `browser_phase5b1.py`, `capture_v6.py`, `legacy_5b/` | Phase 5B.1: road-network setup, OSRM containers, road-graph check, 5B vs 5B.1 benchmark, forecast audit, browser checks, screenshots (`UI_Audit_V6_Screenshots/`), the frozen Phase 5B optimiser for comparison |
| `tools/benchmark_routing.py`, `browser_routes.py`, `capture_v5.py` | Phase 5B benchmark, browser checks, screenshots (`UI_Audit_V5_Screenshots/`) |
| `docs/` | [Architecture](architecture.md), [data pipeline](data-pipeline.md), [dashboard design](dashboard-design.md), [database schema](database-schema.md), [API contracts](api-contracts.md), [concurrency control](concurrency-control.md), [inventory invariants](inventory-invariants.md), [delivery state machine](delivery-state-machine.md), [Phase 1](phase1-report.md), [Phase 2](phase2-report.md) and [Phase 3](phase3-report.md), [Phase 4](phase4-report.md), [Phase 4.5](phase4.5-report.md) and [Phase 5.5A](phase5.5A-report.md) and [Phase 5A](phase5A-report.md) reports, plus [authentication](authentication.md), [role permissions](role-permissions.md) and [user registration](user-registration.md) |

## Limitations

- Attendance is a published count of people, not a measure of blankets needed. Every recommendation ends with a coordinator confirming needs directly.
- DUSIB coverage varies night to night; on 16 December 2026, 240 of 382 listed shelters reported. A missing report is shown as missing, never as zero.
- The forecast is one model point for the whole city, not a shelter-specific measurement.
- Authentication is local and basic: no multi-factor sign-in, no email verification or emailed password reset, and the server speaks plain HTTP on 127.0.0.1 unless you put HTTPS in front of it. See [security limitations](phase5.5A-report.md#security-limitations).
- Only blankets are recorded. Jackets, sweaters, socks and winter kits exist as item types in the data model but cannot be recorded yet.
- One delivery carries one load from one centre to one shelter (a redirect changes the shelter). A volunteer holds at most one active delivery. Splitting one pickup between volunteers is not supported.
- Every operational screen, for all three roles, has been checked empty. No screen has been exercised with real stock, because no authorised records were available. The Phase 3 business scenarios (B, C, G, I–Q on real records) are **pending**. The concurrency mechanism is verified at the storage and protocol level only.
- Demo Mode is simulated. Its coordinates are approximate locality-level points (a 28-entry hand-made gazetteer, possibly 1 to 3 km off) and no shelter position is verified until an officer verifies it. With 15 open plus 10 claimed pickups the demonstration analysis runs at the solver's 8-second edge; a 25-open-pickup stress profile is bounded, not proven. See the [Phase 5A report](phase5A-report.md).
- Travel times are estimates in Demo Mode and unknown in Live Mode. No road-network routing has been run and no estimate has been compared with a real journey. See the [Phase 5B report](phase5B-report.md#limitations).
- Allocation Optimisation and Backup Recommendations (Phase 4) check capacity and time windows only; Route Intelligence adds vehicles, distance and journey time. The Phase 4 search solver, still used for boards with route offers, is exact only for small boards. The analysis has never run on real stock: no authorised records exist, so scenario S is pending.
- Request IDs are recognised for the last 128 accepted writes. Older replays are still refused by their revision, but they get a revision conflict instead of "already processed".
- AWS deployment, `sam validate`, `sam build` and DynamoDB Local have not been run in this project (the SAM CLI, Java and `boto3` are not installed on the development machine).

AI assistance disclosure: this project was built with AI coding assistance from ChatGPT / Codex and Claude (Claude Code). See the [Winter Hacks rules](https://www.wemakedevs.org/aws/winter/rules).
