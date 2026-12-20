<div align="center">

# 🔥 WarmLink AI

### Getting every blanket to the shelter that needs it, on the coldest nights in Delhi.

**Team BOOMERS** · Winter Hacks 2026 · WeMakeDevs × AWS Builder Center · Challenge: *Blanket Run*

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![JavaScript](https://img.shields.io/badge/Frontend-vanilla%20JS%20(no%20build)-F7DF1E?logo=javascript&logoColor=black)
![DynamoDB](https://img.shields.io/badge/AWS-DynamoDB-4053D6?logo=amazondynamodb&logoColor=white)
![Lambda](https://img.shields.io/badge/AWS-Lambda-FF9900?logo=awslambda&logoColor=white)
![SAM](https://img.shields.io/badge/IaC-AWS%20SAM%20%2F%20CloudFormation-E7157B?logo=amazonaws&logoColor=white)
![Docker](https://img.shields.io/badge/DynamoDB%20Local-Docker-2496ED?logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/tests-1317%20passed%20%C2%B7%2023%20skipped%20%C2%B7%200%20failed-2ea44f)
![AWS cloud](https://img.shields.io/badge/AWS%20cloud%20deployment-not%20yet%20deployed-lightgrey)

**🎬 Demo video: _pending upload; the link will be added here._**

[Overview](#overview) · [Features](#key-features-and-innovations) · [Screenshots](#screenshots) · [Architecture](#system-architecture) · [AWS](#aws-integration-and-verification-evidence) · [Run it](#installation-and-execution) · [Tests](#automated-testing-and-security) · [Limitations](#social-impact-and-known-limitations)

</div>

---

## Overview

WarmLink AI is a coordination tool for a **Duty Officer** running a winter blanket relief desk. It brings together three things that are usually scattered: **blanket stock** at collection points, **volunteer drivers** (vehicle, capacity, range, shift) and **night shelters** that need blankets. It then answers, with reasons:

* what is the most blankets we can deliver tonight, and who carries each pickup;
* which requests cannot be served, and exactly why;
* **which volunteer's withdrawal would cost the most blankets**, and who could take over;
* whether a delivery really happened, proven by both parties and single-use codes.

It is **not** a machine-learning system. "AI" is part of the project's name; the dispatch plan comes from an exact optimisation and the follow-up lists from published rules.

### Problem and winter theme

In a Delhi cold wave, blankets sit in one place, the shelters that need them are in another, and volunteers have limited shifts, vehicles and range. A coordinator has to decide, late at night and with partial data, what goes where. Public shelter data is incomplete (in the 22 nights we recorded, about 48 % of shelter-nights are unreported), so guessing is easy and verification is slow. The window is short: the right blankets have to reach the right shelter on the right night.

The context data is real winter data: the Delhi Urban Shelter Improvement Board (DUSIB) night-shelter report (382 shelters) and an Open-Meteo night forecast. Public attendance is **never converted into blanket demand**; demand comes only from verified requests.

## Key features and innovations

| | |
|---|---|
| 🎯 **Exact allocation optimiser** | Route Intelligence checks every open pickup against every registered volunteer (vehicle, capacity, distance limit, opening hours, deadlines, shift) and recommends the plan that delivers the most blankets by **exact optimisation** (maximum flow), with a reason for every exclusion and a comparison with two simpler methods. If a solve hits its time limit the panel says **"Feasible, not proven optimal"** instead of claiming optimality. |
| 🛟 **Volunteer criticality and backups** | For each volunteer the system re-solves the plan without them: *criticality = best plan − best plan without that volunteer*. It ranks who is most critical and recommends backups. It is a what-if on the current records, not a probability of withdrawal, and it never assigns anything on its own. |
| 👥 **Three-role workflow** | **Duty Officer**, **Supplier** and **Volunteer** each get their own dashboard. The role comes from the signed-in account and is enforced on the server; restricted roles never receive the officer board. |
| 🔐 **Proof of delivery** | Handover and receipt need **both** parties to confirm the same quantity, plus a single-use six-digit code. A mismatch opens a dispute and moves nothing. |
| 📋 **Verified demand** | Public requests and citizen reports enter a verification queue with explainable rules; automatic approval needs independent proof. |
| 🔄 **Reallocation, multi-stop trips, What-If** | Proposals when a volunteer drops out or a request changes; chained pickups; a read-only simulator that never touches the board. |
| ☁️ **AWS-persisted board** | The simulated operational board is stored in **Amazon DynamoDB** (conditional transactions, SHA-256 read-back), with a **Lambda** stock-conservation audit. An AWS failure is shown as an error, never as a fake save. See [AWS](#aws-integration-and-verification-evidence). |
| 🧪 **Demo Mode** | Real public data plus clearly labelled **simulated** operations, in separate storage. Demo accounts cannot sign in to Live Mode. |

## Screenshots

| | |
|---|---|
| ![Command Centre](docs/screenshots/command-centre.png) | ![Route Intelligence](docs/screenshots/route-intelligence-road-network.png) |
| **Command Centre** (Duty Officer, simulated data) | **Route Intelligence**: recommended volunteer and explained rejections |
| ![DynamoDB panel](docs/screenshots/aws-1440-officer-data-sources-dynamodb.png) | ![AWS failure](docs/screenshots/aws-1440-aws-unavailable.png) |
| **Board read back from DynamoDB**, hash verified (this capture: DynamoDB Local emulator) | **DynamoDB unreachable**: plain error, nothing shown as saved |
| ![Backup readiness](docs/screenshots/backup-readiness.png) | ![Volunteer handover code](docs/screenshots/5b2-1440-volunteer-handover-code.png) |
| **Backup readiness and criticality** | **One-time handover code** (Volunteer) |
| ![Dynamic reallocation](docs/screenshots/dynamic-reallocation.png) | ![Mobile](docs/screenshots/mobile-volunteer-pickups.png) |
| **Dynamic reallocation** | **Volunteer pickups on a phone** |

## System architecture

```mermaid
flowchart LR
  subgraph Roles["Browser · vanilla JS, strict CSP"]
    O["Duty Officer"]
    S["Supplier"]
    V["Volunteer"]
  end
  Roles -->|"HTTP · session cookie · CSRF"| SRV["WarmLink server run.py<br/>runs on your computer<br/>auth · role checks · business rules<br/>exact optimiser"]
  SRV -->|"conditional TransactWriteItems<br/>consistent reads"| DDB[("Amazon DynamoDB<br/>warmlink-demo-data<br/>SIMULATED board")]
  SRV -->|"SDK Invoke · officer only"| LMB["AWS Lambda<br/>warmlink-demo-audit"]
  LMB -->|"read board · verify SHA-256<br/>write audit verdict"| DDB
  LMB --> CW["CloudWatch Logs"]
  SRV -.-> SQL[("Local SQLite<br/>demo accounts · reports")]
  PUB["DUSIB night report<br/>Open-Meteo forecast<br/>real public data"] --> SRV
```

**Where the AWS line is drawn.** The web application and sign-in run locally; with `--aws-board` only the simulated board and the audit live in AWS. The board is one versioned aggregate (chunked, SHA-256-hashed items behind a single conditional transaction, [`app/aws/board_store.py`](app/aws/board_store.py)), because stock, reservations and pickups are rules that span records and are evaluated by the existing business logic. More: [architecture](docs/architecture.md), [concurrency control](docs/concurrency-control.md).

### How the optimiser decides

```mermaid
flowchart LR
  A["Confirmed stock<br/>collection points"] --> F
  B["Verified requests<br/>shelters"] --> F
  C["Registered volunteers<br/>vehicle · capacity · range · shift"] --> F
  F{{"Exact optimisation<br/>maximum flow"}} --> P["Recommended plan<br/>+ reason for every exclusion"]
  F --> K["Re-solve without each volunteer<br/>criticality = F − F without v"]
  K --> BK["Ranked criticality<br/>+ recommended backups"]
```

See [optimisation model](docs/optimisation-model.md), [volunteer criticality](docs/volunteer-criticality.md) and [backup recommendation](docs/backup-recommendation.md).

## End-to-end workflow

```mermaid
sequenceDiagram
  autonumber
  participant Su as Supplier
  participant Of as Duty Officer
  participant Vo as Volunteer
  participant Sh as Shelter
  participant DB as Board (DynamoDB when enabled)
  Su->>DB: Count stock, post a pickup
  Sh->>Of: Public blanket request
  Of->>DB: Verify request, board updated once
  DB-->>Of: Optimiser plan, exclusions, criticality, backups
  Vo->>DB: Claim pickup (exactly one claimant wins)
  Vo-->>Su: Shows handover code
  Su->>DB: Types code and quantity, Volunteer confirms
  Sh-->>Vo: Reads receipt code
  Vo->>DB: Types code and quantity, stock moves by what was delivered
```

Every step is a business-rule command; with `--aws-board` each one is committed to DynamoDB as one conditional write, and mismatched quantities open a dispute instead of moving stock. Details: [delivery state machine](docs/delivery-state-machine.md), [delivery verification](docs/delivery-verification.md), [role permissions](docs/role-permissions.md).

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, standard-library HTTP server, SQLite (no third-party runtime dependencies) |
| Frontend | Vanilla JavaScript ES modules, Leaflet maps, strict Content-Security-Policy, no build step |
| Optimisation | Exact maximum-flow allocation, exact sensitivity (criticality), optional OpenStreetMap road routing |
| AWS | **DynamoDB**, **Lambda**, **CloudWatch Logs**, **IAM**, deployed with **AWS SAM / CloudFormation**; SDK: **boto3** |
| Verification tooling | `unittest`, DynamoDB Local (Docker), `sam local invoke`, `cfn-lint`, headless Chrome/Edge over the DevTools protocol |
| Public data | DUSIB night-shelter report, Open-Meteo, OpenStreetMap |

## AWS integration and verification evidence

### AWS services used by the code

| Service | Role | Where |
|---|---|---|
| **Amazon DynamoDB** | Stores the simulated operational board (versioned, chunked, SHA-256-hashed; conditional transactions) | [`app/aws/board_store.py`](app/aws/board_store.py), [`app/aws/demo_board.py`](app/aws/demo_board.py) |
| **AWS Lambda** | `warmlink-demo-audit`: re-reads the stored board, verifies its hash, checks stock conservation, writes an audit record | [`app/aws/audit_lambda.py`](app/aws/audit_lambda.py) |
| **CloudWatch Logs / IAM** | 7-day log group; least-privilege role (`dynamodb:LeadingKeys` conditions) | [`infra/aws/demo/template.yaml`](infra/aws/demo/template.yaml) |
| **AWS SAM / CloudFormation** | One-command validate, deploy, verify and delete | [`tools/deploy_aws_demo.py`](tools/deploy_aws_demo.py) |

### Locally verified vs deployed to the cloud

> **Honest status:** the AWS cloud stack is **not yet deployed**. No AWS sign-in was available while building, so no call to the AWS cloud has been made. Everything marked ✅ ran against **DynamoDB Local** (the official AWS emulator, run in Docker) or the **real Lambda runtime image**. These use the same API and runtime, but they are **not the AWS cloud**, and the application labels the emulator as such on screen.

| Verified | Status | How |
|---|---|---|
| Board store on the real DynamoDB API: conditional writes, transactions, 8 concurrent writers (exactly 1 commit), multi-chunk board, audit, missing table | ✅ 7 of 7 | `tests/test_aws_dynamodb_local.py` on DynamoDB Local |
| **Garbage-collection race** found by an independent audit: reproduced, fixed, 5 deterministic regression tests | ✅ pass, also on the real DynamoDB API | `tests/test_aws_board.py` |
| AWS configuration, failure mapping, resume after restart, audit logic | ✅ 30 of 30 | `tests/test_aws_demo_board.py` (mock table) |
| Web API round trip with an **independent SDK read** of DynamoDB; stale write refused with 409 | ✅ 15 of 15 | `tools/verify_aws_board.py` |
| Real frontend in a browser: supplier recount → stored → officer panel → app restart → DynamoDB outage | ✅ 28 of 28 | `tools/browser_aws.py` |
| Audit Lambda in the real Lambda runtime image | ✅ `ok: true`, hash verified, audit record written | `sam local invoke` + DynamoDB Local |
| Template: `cfn-lint`, `sam validate --lint`, `sam build` | ✅ clean / valid / built | local |
| Dependency audit of `requirements-aws.txt` | ✅ no known vulnerabilities | `pip-audit` |
| **Stack deployed to the AWS cloud, table and Lambda verified in the AWS account** | ⏳ **not yet done** | needs the owner's AWS sign-in ([steps](#deploy-to-aws-optional)) |

**Templates.** [`infra/aws/demo/template.yaml`](infra/aws/demo/template.yaml) (one on-demand table, one Lambda, one log group, no public endpoint) is **the recommended, minimal stack**. [`infra/aws/template.yaml`](infra/aws/template.yaml) is a larger production-style design that was **never deployed** (experimental), and the root [`template.yaml`](template.yaml) is the **legacy** Phase 1 prototype. Cost, isolation, IAM and cleanup: [AWS demo deployment](docs/aws-demo-deployment.md).

## Installation and execution

Requires **Python 3.12** and Git. No packages to install for the core application.

```powershell
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
.\start_demo.bat            # Linux / macOS: bash start_demo.sh   ->  http://localhost:8081
```

Pick **Duty Officer**, **Supplier** or **Volunteer** and sign in. Demo logins are generated on your computer in `demo/credentials.txt` and are never in Git. Offline: `py -3.12 run.py --demo --offline --open`. Live Mode (empty, your own data): `start_live.bat`. More: [quick start](docs/quick-start.md), [demo walkthrough](docs/demo-walkthrough.md), [demo mode](docs/demo-mode.md).

### Rehearse the AWS board without an AWS account

```powershell
.\start_demo_aws.bat local     # starts the official DynamoDB Local in Docker; labelled "emulator" on screen
```

### Deploy to AWS (optional)

```powershell
py -3.12 -m pip install aws-sam-cli boto3
aws login                                                  # your own sign-in; never put keys in files
py -3.12 -X utf8 -B tools\deploy_aws_demo.py               # validates, shows what it creates, asks, deploys, verifies
.\start_demo_aws.bat                                       # the demo with the board in DynamoDB (ap-south-1)
py -3.12 -X utf8 -B tools\verify_aws_board.py --base http://127.0.0.1:8081
py -3.12 -X utf8 -B tools\deploy_aws_demo.py --delete      # clean up afterwards
```

Configuration is environment variables only (see [`.env.example`](.env.example)); credentials come from the SDK's standard provider chain and are never read from or written to a file.

## Automated testing and security

**Latest full run** (Windows 11, Python 3.12.9, 20 Dec 2026): `py -3.12 -X utf8 -B -m unittest discover -s tests -t .` → **1340 tests: 1317 passed, 0 failed, 23 skipped.** The skips need authorised real records, a local OSRM road server, live internet sources or similar; they are not counted as passed. A responsive-layout audit of every screen of every role at 1440 / 1024 / 768 / 390 px also passed (**294 of 294** checks).

| Area | Highlights |
|---|---|
| Correctness | Exact solver cross-checked against an exhaustive solver; inventory invariants; delivery state-machine tests; concurrency tests (6 writers on one pickup → 1 commit, 5 refused) |
| Access control | Server-side role checks on every endpoint; restricted roles get allow-listed views only; role-escalation tests; no session → 401, wrong role → 403 |
| Web security | Session cookies, CSRF protection, strict CSP, rate limits; citizen reports never on public endpoints or maps |
| Delivery codes | HMAC-derived, only a nonce stored, single use, expiring, locked after 5 wrong attempts |
| AWS safety | Least-privilege IAM; demo table name must start with `warmlink-demo`; only simulated data in AWS; no credentials in the repository (secret scan in `tests/test_repository_ready.py`) |

## Social impact and known limitations

**Intended impact (not measured).** Shorter time from "a shelter is cold" to "a verified pickup is assigned", fewer blankets stranded because one volunteer dropped out unnoticed, and an audit trail of where stock went. No real stock, delivery or volunteer has run through the system, so no outcome is claimed.

**Known limitations** (full list: [known limitations](docs/known-limitations.md)):

* **Simulated operations only.** All stock, requests, volunteers and deliveries in the demo are generated and labelled as such.
* **Not deployed to the AWS cloud yet** (see above). The web app itself is never hosted on AWS; only the board and the audit are.
* The AWS board is **one aggregate rewritten on every save** (about 3.5 MB compressed at most): right for a relief desk, not for thousands of concurrent writers.
* The Phase 4 search solver is exact only for small boards; otherwise results are labelled "Feasible, not proven optimal".
* **Travel times are estimated**; live traffic is not connected. The optional road graph covers central and south Delhi only.
* **Authentication is basic** (no multi-factor, no email verification): not ready for real operational data.
* Demand forecasting was deferred: about 22 real nights, nearly half unreported, cannot support a validated model.
* **No licence has been chosen yet;** all rights are reserved until the team adds a `LICENSE`.

## AI development tools used

Built with AI coding assistance: **ChatGPT / Codex** and **Claude (Claude Code)**. Design, tests and review remained with the team.

## Documentation

[AWS demo deployment](docs/aws-demo-deployment.md) · [Submission text](docs/submission/final-submission.md) · [Demo video script](docs/submission/demo-video-outline.md) · [Reference manual](docs/reference-manual.md) · [Architecture](docs/architecture.md) · [Optimisation model](docs/optimisation-model.md) · [AWS security](docs/aws-security.md) · [Demo data generation](docs/demo-data-generation.md) · [Contributing](CONTRIBUTING.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)

<div align="center"><sub>Team BOOMERS · Winter Hacks 2026 · All demonstration data is simulated.</sub></div>
