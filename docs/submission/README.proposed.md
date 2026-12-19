> **DRAFT PROPOSAL, not the live README.** This file is for the project owner's review (see `docs/submission/README-review-notes.md`). The team members and licence lines are placeholders. Delete this notice before copying the content over `README.md`.

# WarmLink AI

**Coordinating winter-relief blanket distribution across Delhi.**
Team **BOOMERS** · AWS Winter Hacks 2026 · Challenge: *Blanket Run*

WarmLink AI helps a Duty Officer match blanket stock, volunteer drivers and the shelters that need blankets. It shows which pickups can be delivered, which cannot and why, and how fragile the plan is: which volunteer's withdrawal would cost the most blankets, and who could take over.

> **Read this first: what is real and what is not**
>
> * **The working application runs locally.** It is Python standard library plus vanilla JavaScript. It is the only thing this project has run.
> * **Nothing is deployed to AWS.** The AWS design in this repository has been checked offline only (template linting, SDK request validation, an emulator, in-memory fakes). No AWS account was called, no stack was created and no AWS resource exists.
> * **Demo Mode data is simulated.** Suppliers, volunteers, stock, requests and deliveries are generated. The 382 shelter names, codes, capacities and attendance figures are real public records from the Delhi Urban Shelter Improvement Board (DUSIB); the weather is a real Open-Meteo forecast.
> * **Travel times are estimates.** Live traffic is not connected. Nothing here measures real-world impact.

## Contents

[Problem](#1-problem) · [Solution](#2-solution-and-key-features) · [How a blanket gets delivered](#3-how-a-blanket-gets-delivered) · [Roles](#4-user-roles) · [Demo vs Live](#5-demo-mode-and-live-mode) · [Local architecture](#6-architecture-of-the-working-local-application) · [Proposed AWS](#7-proposed-aws-architecture-not-deployed) · [Install](#8-prerequisites-and-local-installation) · [AWS tools used](#9-aws-open-source-tools-actually-used) · [Testing](#10-verified-testing-results) · [Security](#11-security-and-privacy-safeguards) · [Limitations](#12-limitations-and-future-aws-deployment) · [Team and licence](#13-team-licence-and-credits)

## 1. Problem

During a Delhi cold wave, blankets sit in one place, the shelters that need them are in another, and the volunteers with vehicles have limited shifts, capacity and range. A coordinator has to answer, at night and with partial data:

* Which shelters should be contacted first?
* What stock can go out now, and who should carry it?
* What happens if a driver drops out?
* How do we know the blankets really arrived?

Public shelter reports are incomplete (in the data we pulled, roughly half of shelter-nights were unreported), so guessing is easy and verification is slow.

## 2. Solution and key features

WarmLink keeps **public information** and **team-confirmed operations** strictly apart. Public attendance is shown as *people reported by a shelter* and is never converted into blanket demand. Allocation uses only confirmed stock, verified requests and registered volunteers. It is solved **exactly** (not by guesswork), and every exclusion comes with a reason.

* **Public requests**, with no account needed, tracked by a private reference and code.
* **Approvals**: an officer verifies requests; explicit, explainable rules approve a record automatically only when independent proof exists, and send everything else to an officer with the reasons.
* **Route Intelligence**: every open pickup is checked against every volunteer (vehicle, capacity, distance limit, shift, deadlines), with an exact recommended plan and explained rejections.
* **Multi-stop trips**, **volunteer criticality and backups**, **dynamic reallocation** (a revised plan is proposed and an officer approves it) and a read-only **What-If Simulator**.
* **Secure one-time-code handover and receipt**, so goods are not marked as moved by a button press alone.
* **Inventory tracking**: on hand, reserved, posted, in transit, delivered and returned, each computed from confirmed records.
* Optional **road-network routing** from OpenStreetMap, built locally.
* **Demo Mode** with 26 scripted scenarios whose results come from the real engine, kept apart from Live Mode.

## 3. How a blanket gets delivered

1. **A request arrives.** A shelter or organisation submits a public request (no sign-in). It gets a reference and a private tracking code. It is *not* demand yet.
2. **An officer verifies it.** Only a Duty Officer's verification (or an automation rule backed by independent proof) turns a request into confirmed demand.
3. **A supplier has stock.** A supplier registers a collection point and records a counted quantity. A pickup names that stock, a shelter, a quantity and two deadlines.
4. **The engine recommends a volunteer.** Route Intelligence evaluates every registered volunteer and shows the recommendation and the reasons for each rejection. The officer can run what-if scenarios first.
5. **A volunteer claims the pickup** (the planner never claims one on someone's behalf). Before the claim the volunteer sees only areas and rounded estimates; the collection point and route appear after the claim.
6. **Handover with a one-time code.** The volunteer's screen shows a six-digit code; the supplier types it with the quantity handed over, and the volunteer confirms the quantity received. The ledger moves only when both agree.
7. **Receipt with a one-time code.** The shelter reads a receipt code from its tracking page; the volunteer types it with the quantity received. Partial receipts rotate the code. A failed delivery or a disputed quantity opens a task for the officer instead of inventing a receipt.
8. **Inventory updates by exactly the delivered quantity**, and the officer verifies the receipt as a separate act.

Details: [delivery verification](docs/delivery-verification.md), [request verification](docs/request-verification.md), [inventory invariants](docs/inventory-invariants.md), [delivery state machine](docs/delivery-state-machine.md).

## 4. User roles

| Role | Can do |
|---|---|
| **Duty Officer** | Command Centre and shelter intelligence; verify requests and approve suppliers and volunteers; Approval Automation (review, override, revoke, each with a recorded reason); post and assign pickups; Route Intelligence, backups and What-If; reallocate deliveries; map; audit trail |
| **Supplier** | Register collection points; record and verify own stock; post pickups; confirm a handover with the volunteer's code (own stock only) |
| **Volunteer** | Set availability and shift location; see coarse distance bands before claiming; claim a pickup or recommended trip; follow ordered stops; enter receipt codes; report a failed delivery or a dispute |

Permissions are enforced on the server, not only in the interface. See [role permissions](docs/role-permissions.md) and [authentication](docs/authentication.md).

## 5. Demo Mode and Live Mode

| | **Demo Mode** | **Live Mode** |
|---|---|---|
| Start | `start_demo.bat` / `bash start_demo.sh` | `start_live.bat` / `bash start_live.sh` |
| Address | http://localhost:8081 | http://localhost:8080 |
| Operations data | **Simulated**, generated from a fixed seed and labelled as demonstration | **None at first.** Starts empty; only entries your team confirms appear |
| Storage | `demo/` folder (git-ignored) | `live-counts.sqlite`, `auth.sqlite`, `demand.sqlite`, `approvals.sqlite` (git-ignored) |
| Accounts | Demo logins generated on your computer in `demo/credentials.txt` | You create the first Duty Officer yourself |
| Banner | *DEMO MODE* on every screen | none |

Demo accounts cannot sign in to Live Mode, and Live Mode cannot read the demo folder.

**Data provenance**

| Data | Source | Status |
|---|---|---|
| Shelter names, codes, listed capacity, nightly attendance | [DUSIB night-shelter report](https://delhishelterboard.in/occupancy-report/index-dt.php) | **Real**, may lag or be revised by the publisher |
| Weather | [Open-Meteo](https://open-meteo.com/en/docs) (CC BY 4.0) | **Real** forecast |
| Suppliers, volunteers, stock, requests, pickups, deliveries | `app/demo_seed.py` | **Simulated** (Demo Mode only) |
| Travel times | distance and assumed speeds | **Estimated**; no live traffic; no estimate was compared with a timed real journey |
| Shelter map positions | geocoding pipeline | Each position carries a state (verified, candidate, approximate, simulated) |
| Road geometry (optional) | © OpenStreetMap contributors (ODbL) | Real roads; durations still estimated |

See [Demo Mode](docs/demo-mode.md), [demo data generation](docs/demo-data-generation.md) and [data pipeline](docs/data-pipeline.md).

## 6. Architecture of the working local application

Everything below runs on one computer and is what the tests exercise.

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

* **Server:** Python standard library (`http.server`, `sqlite3`). No third-party Python package is needed to run it.
* **Front end:** vanilla JavaScript modules, a vendored Leaflet, a strict content-security policy and no build step.
* **Stores:** SQLite files, kept apart for accounts, operations, demand and approvals.
* The simulator and every analysis work on a copy and cannot write. Routing never runs inside a board write.

More: [architecture](docs/architecture.md), [database schema](docs/database-schema.md), [API contracts](docs/api-contracts.md).

## 7. Proposed AWS architecture (NOT DEPLOYED)

> **Status: design only. Nothing in this section is deployed or running.** It was validated offline (see [section 9](#9-aws-open-source-tools-actually-used)). No AWS account has been called. The local application above is unchanged and remains the default.

The same request handler would run inside AWS Lambda, with DynamoDB, Cognito and event services replacing the local stores. The template is [infra/aws/template.yaml](infra/aws/template.yaml) (an AWS SAM template, 64 resources, proposed region `ap-south-1`).

```mermaid
flowchart LR
  U["Users"] --> CF["CloudFront + private S3<br/>static site"]
  U --> API["API Gateway HTTP API<br/>throttled, origin-verified"]
  API --> L["Lambda (Python 3.12, Arm64)<br/>same request handler"]
  L --> DDB[("DynamoDB<br/>one table, point-in-time recovery")]
  L --> COG["Cognito<br/>sign-in, admin-created users"]
  L --> EB["EventBridge"]
  EB --> Q["SQS + dead-letter queues"]
  Q --> W["Lambda workers"]
  W --> DDB
  SCH["Schedules<br/>(disabled by default)"] --> W
  L --> CW["CloudWatch<br/>logs, 14 alarms, dashboard"]
```

| Design point | Detail |
|---|---|
| Compute | Four Lambda functions (API, events, scheduled, worker), 1024 MB, no bundled third-party packages |
| Data | One DynamoDB table with point-in-time recovery, TTL and two secondary indexes; repositories keep the same conditional-write and idempotency rules as the local store |
| Identity | Cognito as the credential store, users created by an administrator only, role taken from the server-side record |
| Events | EventBridge to SQS with dead-letter queues; scheduled refreshes are disabled until enabled on purpose |
| Safety | A budget template (`infra/aws/budget.yaml`), least-privilege IAM *proposals* (not created) and a 17-step runbook that separates read-only from resource-creating commands |
| Not enabled | Amazon Bedrock, Amazon Location Service, SES and SNS sending |

Read next: [AWS architecture](docs/aws-architecture.md), [security review](docs/aws-security.md), [cost estimate](docs/aws-cost-estimate.md), [cost controls](docs/aws-cost-controls.md), [account readiness](docs/aws-account-readiness.md), [deployment runbook](docs/aws-deployment-runbook.md), [smoke-test plan](docs/aws-smoke-test-plan.md), [rollback plan](docs/aws-rollback-plan.md).

## 8. Prerequisites and local installation

**You need**

* **Python 3.12** (the only version tested; the setup script accepts 3.10 or newer) and **Git**.
* Windows, Linux or macOS. Windows 11 is where it was built and tested.
* An internet connection for the first start (it fetches the public DUSIB report and weather). Without one, use the offline command below.
* **Optional:** Chrome or Edge (the browser checks), Docker (a second routing engine), about 100 MB of disk (the road graph).
* **Not needed:** an AWS account, AWS credentials, API keys, Docker, Node, a database server or any `pip install` for the app itself.

**Windows (PowerShell)**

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

The script checks Python, creates a private `.venv`, builds the demonstration data (about 10 seconds the first time), writes local demo logins and opens **http://localhost:8081**. Use another port with `.\start_demo.bat 9000` or `bash start_demo.sh 9000`.

**Without internet** (uses the recorded DUSIB and weather fixture instead of fetching them):

```powershell
py -3.12 run.py --demo --offline --open
```

**Signing in.** Open `demo/credentials.txt` on your own computer (it is generated per machine and never in Git), choose a **Duty Officer**, **Supplier** or **Volunteer** account and sign in. For the full walkthrough use two browser windows (one officer, one volunteer): [demo walkthrough](docs/demo-walkthrough.md).

**Live Mode** (starts empty; asks you to create the first Duty Officer, password typed and not echoed):

```powershell
.\start_live.bat          # bash start_live.sh on Linux / macOS
```

**Optional road-network routing** (downloads a 38 MB OpenStreetMap extract of Delhi, builds a 26 MB graph, asks first, no WarmLink data is sent):

```powershell
py -3.12 tools\setup_road_network.py
```

More: [quick start](docs/quick-start.md), [reference manual](docs/reference-manual.md).

## 9. AWS open-source tools actually used

These were used **on a development computer, with no AWS account, no credentials and no network call to AWS**. Each row also says what it does *not* prove.

| Tool | Version checked | Used for | Does **not** prove |
|---|---|---|---|
| **AWS SAM CLI** | 1.175.0 | `sam validate --lint` (valid SAM template) and `sam build` (package builds for Python 3.12 / Arm64, four functions) | That CloudFormation can create the stack, that IAM is sufficient, any runtime behaviour. `sam deploy` has never been run; `sam local invoke` was not run |
| **cfn-lint** | 1.58.0 | Lints `infra/aws/template.yaml` and `infra/aws/budget.yaml` (clean) | Deployability |
| **Boto3 / botocore** | 1.44.5 / 1.44.23 | Published service models validate every request the code builds; `Stubber` feeds answers shaped like real responses (`tools/validate_sdk_contracts.py`) | Real service behaviour, quotas, regional availability |
| **moto** (third-party emulator, *not* an AWS product) | 5.2.7 | Emulates DynamoDB, SQS, EventBridge, Cognito and Secrets Manager so the repository tests run through the real DynamoDB adapter code | Anything about AWS itself: it is an independent re-implementation |

Also used: in-memory fakes inside the normal test suite (`MemoryTable`, a fake Cognito, a fake event bus), so the main suite needs no AWS packages at all. The SAM, cfn-lint and moto tools were installed in a throwaway virtual environment kept outside the project; only `boto3` is pinned, in [requirements-aws.txt](requirements-aws.txt), for optional AWS work.

**What the offline checks found.** An EventBridge rule delivers a wrapper, not the application's own envelope, so every real event would have failed validation and ended in a dead-letter queue; the in-memory bus had hidden this and it was fixed. A budget template could never have alerted because AWS Budgets counts credits by default; it was rewritten to measure gross usage. See [Phase 5D.1](docs/phase5D1-report.md) and [Phase 5D.2](docs/phase5D2-report.md).

How to repeat these checks: [AWS local testing](docs/aws-local-testing.md).

## 10. Verified testing results

```powershell
py -3.12 -X utf8 -B -m unittest discover -s tests -t .
```

The suite uses the Python standard library only and temporary databases; it never touches your own data. All figures below are from one Windows 11 machine with Python 3.12.9 and are **not** a claim about AWS.

| Check | Result | Notes |
|---|---|---|
| **Full unit and integration suite**, 19 Dec 2026 | **1,298 run: 0 failures, 0 errors, 23 skipped** (the runner reports `OK (skipped=23)`; that leaves 1,275 passed, worked out as run minus skipped) | Took 31 minutes on this machine. An earlier run the same day had 3 errors, caused by a **test-clock fault in one test module, not by the application**: the module froze "now" at import while its sample report time came from the live clock, and the app accepts a report time at most 5 minutes ahead. That was fixed by giving the module one controlled clock, with 5 regression tests (including the 5-minute rule, unchanged) |
| Skipped tests | 23 | Tests that need authorised real operational records (pending), opt-in live-internet or browser runs, or an OSRM engine. **Skipped is not passed.** |
| The demand-store tests on their own (`tests/test_aws_demand.py`) | **37 passed**, 0 failed | In-memory fakes; no connection to AWS |
| Repository-readiness scan (`tests/test_repository_ready.py`) | **14 passed**, 0 failed | Fails if a credential pattern, a personal path or a database is found in a tracked text file |
| SDK request-shape checks (`tools/validate_sdk_contracts.py stubbed`) | **22 passed, 0 failed, 0 skipped** | Real botocore service models and `Stubber`; a socket guard blocks any non-loopback connection |
| Emulator run of the same tool (Phase 5D.1, moto) | **48 passed, 0 failed, 8 skipped**, 6 not applicable | 244 repository tests ran through the real DynamoDB adapter code. The skips need fault injection an emulator cannot offer or real DynamoDB. Not repeated for this README |
| Template lint and build (19 Dec 2026) | `cfn-lint`: clean on all three templates. `sam validate --lint`: valid for all three. `sam build` of `infra/aws/template.yaml`: **succeeded** (4 functions, Python 3.12, Arm64), after `tools/build_lambda_package.py --verify` (38 modules, no third-party code, handlers import without boto3) | Linting and a local build only. Nothing was deployed and no AWS call was made |
| Clean-copy start-up (19 Dec 2026, Windows) | A fresh clone of the committed code starts Demo Mode with `start_demo.bat` on an unused port. The landing page loads, the **DEMO MODE** banner is shown, and the newly generated demo accounts sign in as Duty Officer, Supplier and Volunteer (role confirmed by the server); a wrong password is refused | Start-up was not tested on Linux or macOS |
| Browser checks (Chrome or Edge, `tools/browser_*.py`) | **Not rerun for this README.** Last recorded run, Phase 5D.1: 484/484, 108/108, 77/77, 189/189 and 91/91 | Three of five crashed on their first run on a memory-starved machine and passed on re-run one at a time; the cause was not identified. See [the 5D.1 report](docs/phase5D1-report.md) |

**What these results do not show:** that the system works on AWS, with real traffic, or with real volunteers. Every AWS result above comes from linting, request validation, an emulator or fakes. Earlier phase reports hold the history: [Phase 5B.2](docs/phase5B2-report.md), [Phase 5C](docs/phase5C-report.md), [Phase 5D.1](docs/phase5D1-report.md), [Phase 5D.2](docs/phase5D2-report.md); the manual checklist is [docs/team-testing-guide.md](docs/team-testing-guide.md).

## 11. Security and privacy safeguards

* **Authentication:** passwords are hashed with scrypt (Python standard library); sign-in timing does not reveal whether an email exists; sessions use an `HttpOnly`, `SameSite=Strict` cookie.
* **Authorisation on the server:** the role is a property of the stored account, never taken from the browser. Every endpoint has a permission entry and every record has an owner; tests assert both.
* **Request protection:** same-origin and JSON-only POSTs, a CSRF token, size limits, rate limits, a honeypot and a minimum fill time on public forms, generic public errors, and a strict content-security policy with no inline script.
* **One-time codes:** six digits derived with HMAC-SHA256; only a nonce is stored (the code itself never is); single use, bound to the step and party, expiring (6 hours for handover and collection, 12 hours for receipt and return) and locked after 5 wrong attempts.
* **Atomic, idempotent ledger:** claims and receipts are conditional writes, so two volunteers cannot claim the same pickup and a retried request cannot count twice.
* **Location privacy:** volunteers see coarse distance bands before claiming; citizen-report locations are never plotted; no continuous location history is kept; GPS is never an input to delivery verification.
* **Contact details** sit in a separate table, are viewed one request at a time with an audit entry, and are removed on a retention schedule.
* **No outbound messages:** the application sends no email, SMS or notification to anyone.
* **Secrets stay out of Git:** databases, `demo/`, credentials, keys and environment files are git-ignored, and a repository scan test fails if a credential pattern or a personal path appears in a tracked text file.
* **Map tiles:** by default your browser loads OpenStreetMap map tiles, which tells that tile server roughly which area is on screen. Start with `--map-tiles none` (for example `py -3.12 run.py --demo --map-tiles none`) to make no external request for the map.
* **AWS design (not deployed):** private S3 behind CloudFront, API origin verification, generated secrets referenced by ARN only, and least-privilege IAM *proposals* that explicitly deny risky services. Known residual risks are listed in [docs/aws-security.md](docs/aws-security.md).

See [authentication](docs/authentication.md), [location and privacy](docs/location-and-privacy.md), [approval security](docs/approval-security.md).

## 12. Limitations and future AWS deployment

**Limitations**

* **Simulated operations.** No real stock, delivery or volunteer has run through the system; the scenarios that need authorised real operational records are pending.
* **Estimated travel.** Durations are estimates; live traffic is not connected; traffic scenarios are simulated multipliers. The optional road graph covers central and south Delhi only. Foot and bicycle engines and goods-vehicle restrictions are not implemented.
* **Demand forecasting was deferred.** The data (about 22 real nights, many shelter-nights unreported) cannot support a validated model. A seven-night-median rule is the best baseline measured.
* **Authentication is basic.** HTTP on localhost, no multi-factor, no email verification and no emailed password reset.
* **Blankets only,** and Python 3.12 is the only version tested.
* **AWS is not deployed.** The cloud design has not met real AWS: IAM sufficiency, CloudFront account verification, the 64-resource stack, real Cognito claims and real API Gateway events are all unverified.

Full list: [docs/known-limitations.md](docs/known-limitations.md).

**Future AWS deployment plan.** Nothing below starts without an explicit decision by the owner of the AWS account.

1. Confirm the account plan, credits and Billing console state by hand.
2. Install the AWS CLI v2 and sign in with short-lived credentials as an MFA-protected IAM user, not the root user.
3. Create the least-privilege IAM pieces from [infra/aws/iam/](infra/aws/iam/) (proposals only today).
4. Run the read-only preflight (`tools/aws_preflight.py`), then create the gross-usage budget and confirm a test alert arrives.
5. Preview the change set, then deploy to `ap-south-1` with synthetic data only, and run the [smoke-test plan](docs/aws-smoke-test-plan.md).
6. Tear down when finished; the [cost controls](docs/aws-cost-controls.md) list what survives stack deletion.

Estimated cost from the project's model (assumptions and unverified rates are in [docs/aws-cost-estimate.md](docs/aws-cost-estimate.md)): about 3 USD a month for a small demo and roughly 2.7 USD a month idle. These are estimates, not bills.

## 13. Team, licence and credits

**Team:** BOOMERS, AWS Winter Hacks 2026.

**Members:** *[to be added by the team before publishing: names or handles and roles]*

**Licence:** **not yet chosen.** The repository has no `LICENSE` file, so until the team adds one all rights are reserved by the authors. *[Replace this line with the licence name once a `LICENSE` file is added.]*

**Data and asset licences:** Leaflet (BSD 2-Clause), OpenStreetMap (ODbL), Open-Meteo (CC BY 4.0), the DUSIB public report, OSRM (BSD 2-Clause, optional). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**AI assistance disclosure:** this project was built with AI coding assistance from ChatGPT / Codex and Claude (Claude Code). See the [Winter Hacks rules](https://www.wemakedevs.org/aws/winter/rules).

**Contributing:** [CONTRIBUTING.md](CONTRIBUTING.md).

**Documentation:** [Quick start](docs/quick-start.md) · [Reference manual](docs/reference-manual.md) · [Demo walkthrough](docs/demo-walkthrough.md) · [Architecture](docs/architecture.md) · [Known limitations](docs/known-limitations.md)
