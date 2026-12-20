# WarmLink AI

**Coordinating winter-relief blanket distribution across Delhi.**
Team **BOOMERS** · Winter Hacks 2026 (WeMakeDevs × AWS Builder Center) · Challenge: *Blanket Run*

> **Demo video:** *pending, the link will be added here after upload.*

WarmLink AI helps a Duty Officer match blanket stock, volunteer drivers and the night shelters that need blankets. It shows which pickups can be delivered, which cannot and why, and how fragile the plan is: which volunteer's withdrawal would cost the most blankets, and who could take over. The operational board is stored in **Amazon DynamoDB**, with an **AWS Lambda** audit of it.

## AWS status (read this first)

| Question | Answer |
|---|---|
| Which AWS services does the project use? | **Amazon DynamoDB** (the operational board), **AWS Lambda** (a stock-conservation audit of the stored board), **CloudWatch Logs**, **IAM**, and **AWS SAM CLI / CloudFormation** to deploy them, all through the **AWS SDK for Python (boto3)**. |
| Is it deployed to the AWS cloud? | **Not yet. The deployment template and deploy script are ready and validated, but no AWS sign-in was available on the build machine, so nothing has been deployed to the AWS cloud as of this commit** |
| What was verified against real AWS APIs? | **Nothing yet: no call to the AWS cloud has been made. When the owner runs `tools/deploy_aws_demo.py` and `tools/verify_aws_board.py` against the cloud, this row and the evidence below are updated** |
| What was verified locally? | The same code against the **official DynamoDB Local** (Docker), the Lambda handler in the **real Lambda runtime image** with `sam local invoke`, and `cfn-lint` / `sam validate --lint` / `sam build` of the deployment template. See [Verification evidence](#verification-evidence). DynamoDB Local is an emulator, **not** the AWS cloud, and the screens say so. |
| Is the web app hosted on AWS? | **No.** It runs on your computer and talks to AWS. Only the board and the audit live in AWS. |
| Is real data in AWS? | **No.** Everything stored in AWS is **simulated** and isolated (the table name must start with `warmlink-demo`). |

## Problem

During a Delhi cold wave, blankets sit in one place, the shelters that need them are in another, and the volunteers with vehicles have limited shifts, capacity and range. A coordinator has to answer, at night and with partial data: which shelters to contact first, what stock can go out and who carries it, what happens if a driver drops out, and how we know the blankets really arrived. Public shelter reports are incomplete (about half of the shelter-nights in the data we pulled were unreported), so guessing is easy and verification is slow.

## Target users

**Duty Officers** (coordinate a city), **Suppliers** (hold blanket stock), **Volunteers** (drive), and, indirectly, the people who sleep in night shelters.

## Winter theme

A cold-wave decision problem with a short window: get blankets to the right shelter on the right night. The context data is real winter data: the Delhi Urban Shelter Improvement Board (DUSIB) night-shelter report (382 shelters) and an Open-Meteo night forecast.

## Solution and major working features

WarmLink keeps **public information** and **team-confirmed operations** strictly apart: public attendance is never converted into blanket demand. Allocation uses only confirmed stock, verified requests and registered volunteers and is solved **exactly** (maximum flow), with a reason for every exclusion.

* **Role dashboards** for Duty Officer, Supplier and Volunteer; server-enforced permissions, sessions, CSRF protection.
* **Public requests and citizen reports** (no account), a verification queue, and explainable approval rules that approve automatically only with independent proof.
* **Supplier inventory**, **shelter requirements**, and the **allocation optimiser** with explained rejections.
* **Route Intelligence**, **backup recommendations** and volunteer criticality, **dynamic reallocation**, a read-only **What-If simulator**, multi-stop trips.
* **Pickup claiming, handover and receipt** confirmed with single-use one-time codes; inventory moves by exactly the delivered quantity.
* Interactive **maps**, optional OpenStreetMap road routing, and **Demo Mode** (real public data + labelled simulated operations).
* **AWS-persisted board:** every action runs the unchanged business rules and is committed to DynamoDB with a conditional transaction; the screens are read back from DynamoDB, survive a restart, and an AWS failure is shown as an error, never as a fake save. A **Run audit in AWS Lambda** button re-checks stock conservation on the stored board.

### Screenshots

| | |
|---|---|
| ![Command Centre](docs/screenshots/command-centre.png) | ![Route Intelligence](docs/screenshots/route-intelligence-road-network.png) |
| Duty Officer Command Centre (simulated data) | Route Intelligence: recommended volunteer and explained rejections |
| ![DynamoDB persistence panel](docs/screenshots/aws-1440-officer-data-sources-dynamodb.png) | ![AWS failure handling](docs/screenshots/aws-1440-aws-unavailable.png) |
| The board read back from DynamoDB, hash verified (this capture: DynamoDB Local) | DynamoDB unreachable: a plain error, nothing shown as saved |
| ![Volunteer handover code](docs/screenshots/5b2-1440-volunteer-handover-code.png) | ![Mobile volunteer](docs/screenshots/mobile-volunteer-pickups.png) |
| One-time handover code (volunteer) | Volunteer pickups on a phone |

## Architecture

```mermaid
flowchart LR
  B["Browser<br/>Duty Officer / Supplier / Volunteer"] -->|"HTTP, cookie, CSRF"| S["WarmLink server (run.py)<br/>runs on your computer<br/>business rules · auth · routing"]
  S -->|"conditional TransactWriteItems<br/>consistent reads"| D[("Amazon DynamoDB<br/>warmlink-demo-data<br/>SIMULATED board")]
  S -->|"SDK Invoke"| L["AWS Lambda<br/>warmlink-demo-audit"]
  L -->|"read board, verify SHA-256,<br/>write verdict"| D
  L --> CW["CloudWatch Logs"]
  S -.-> Q[("Local SQLite<br/>demo accounts, reports")]
  F["DUSIB + Open-Meteo<br/>real public data"] --> S
```

The AWS-backed board is one versioned aggregate stored as chunked, SHA-256-hashed items behind a single conditional transaction ([app/aws/board_store.py](app/aws/board_store.py)). Inventory counts, reservations and pickups are rules that span several records, so they are evaluated by the existing business logic, not re-implemented per item. More: [AWS demo deployment](docs/aws-demo-deployment.md), [architecture](docs/architecture.md).

## Technology stack

Python 3.12 (standard-library server and SQLite for the local application) · vanilla JavaScript ES modules, Leaflet, strict CSP, no build step · exact max-flow optimiser · boto3 for AWS · AWS SAM / CloudFormation, DynamoDB, Lambda, CloudWatch Logs, IAM · Docker for DynamoDB Local and `sam local invoke` · Chrome/Edge over the DevTools protocol for browser checks.

## Quick start (no AWS needed)

Requires **Python 3.12** and Git.

```powershell
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
.\start_demo.bat            # bash start_demo.sh on Linux / macOS  ->  http://localhost:8081
```

Demo logins are generated on your computer in `demo/credentials.txt` (never in Git). Pick a **Duty Officer**, **Supplier** or **Volunteer** and sign in. Offline: `py -3.12 run.py --demo --offline --open`. Live Mode (empty, your own data): `start_live.bat`. Details: [quick start](docs/quick-start.md), [demo walkthrough](docs/demo-walkthrough.md).

## AWS configuration and deployment

**Recommended template: [`infra/aws/demo/template.yaml`](infra/aws/demo/template.yaml)**: one on-demand DynamoDB table, one Lambda function, a 7-day log group and one optional policy; no public endpoint. The 64-resource [`infra/aws/template.yaml`](infra/aws/template.yaml) is a larger production-style design that was **never deployed** (experimental), and the root [`template.yaml`](template.yaml) is the **legacy** Phase 1 prototype.

```powershell
py -3.12 -m pip install aws-sam-cli boto3
aws login                                                     # your own sign-in; never put keys in files
py -3.12 -X utf8 -B tools\deploy_aws_demo.py                  # validates, shows what it creates, asks, deploys, verifies
.\start_demo_aws.bat                                          # the demo with the board in DynamoDB (Mumbai, ap-south-1)
py -3.12 -X utf8 -B tools\verify_aws_board.py --base http://127.0.0.1:8081
py -3.12 -X utf8 -B tools\deploy_aws_demo.py --delete         # clean up after judging
```

Without an AWS account, rehearse against the **official DynamoDB Local** (Docker; labelled as an emulator everywhere): `.\start_demo_aws.bat local`. Configuration is environment variables only (`WARMLINK_AWS_ENABLE`, `WARMLINK_AWS_REGION`, `WARMLINK_TABLE_PREFIX`, `WARMLINK_AUDIT_FUNCTION`, `WARMLINK_DDB_ENDPOINT`; see [.env.example](.env.example)). No credential is read from or written to a file. Cost, IAM, isolation, verification and clean-up: [docs/aws-demo-deployment.md](docs/aws-demo-deployment.md).

## Live and local components

| Component | Where it runs |
|---|---|
| Web application, business rules, sign-in, citizen reports | **Your computer** (local) |
| Operational board of the simulated demo world | **Amazon DynamoDB** (when deployed; DynamoDB Local when rehearsing) |
| Stock-conservation audit | **AWS Lambda** (when deployed) |
| Public shelter occupancy and weather | **DUSIB** and **Open-Meteo** (real public data) |
| Map tiles | OpenStreetMap, loaded by your browser (or `--map-tiles none`) |

## Data sources, and demo vs real

| Data | Source | Status |
|---|---|---|
| Shelter names, codes, listed capacity, nightly attendance | [DUSIB night-shelter report](https://delhishelterboard.in/occupancy-report/index-dt.php) | **Real** public data; may lag or be revised |
| Weather | [Open-Meteo](https://open-meteo.com/en/docs) (CC BY 4.0) | **Real** forecast |
| Suppliers, volunteers, stock, requests, pickups, deliveries | `app/demo_seed.py` | **Simulated** (Demo Mode, labelled on every screen) |
| Everything stored in AWS by this project | the simulated board above | **Simulated** |
| Travel times | distance and assumed speeds | **Estimated**, no live traffic |

Demo accounts cannot sign in to Live Mode, and Live Mode cannot open the demo folder or the demo table.

## Verification evidence

Run on the author's Windows 11 machine, Python 3.12.9, 20 December 2026. Skipped is not passed.

| Check | Result | How |
|---|---|---|
| Full unit and integration suite | **1340 run, **1317 passed, 0 failed, 23 skipped** (skips are checks that need authorised real records, a local OSRM road server, live internet sources or similar; they are not counted as passed)** | `py -3.12 -X utf8 -B -m unittest discover -s tests -t .` |
| **DynamoDB garbage-collection race** (an independent audit's finding): reproduced, fixed, 5 deterministic regression tests | reproduced as `BoardCorrupt` on the old code; **pass** after the fix, on the in-memory table **and** on the real DynamoDB API | `tests/test_aws_board.py`, `tests/test_aws_dynamodb_local.py` |
| Board store on a real DynamoDB API (conditional writes, transactions, 8 concurrent writers, multi-chunk board, audit, missing table) | ****7 of 7 passed**** | `tests/test_aws_dynamodb_local.py`, **DynamoDB Local** (Docker) |
| AWS configuration, failure mapping, resume-after-restart, audit logic (mock table) | ****30 of 30 passed**** | `tests/test_aws_demo_board.py` |
| End-to-end through the real web API and an independent SDK read of DynamoDB | ****15 of 15 passed**** | `tools/verify_aws_board.py` against DynamoDB Local |
| Real frontend in a browser: supplier recount → stored in DynamoDB → officer panel → restart → DynamoDB outage | ****28 of 28 passed**** | `tools/browser_aws.py` against DynamoDB Local |
| Lambda handler in the real Lambda runtime image | audit verdict `ok: true`, hash verified, `AUDIT#demo` record written | `sam local invoke` + DynamoDB Local |
| Responsive layout, every screen of every role, plus every form, at 1440 / 1024 / 768 / 390 px; malformed URL hash | ****294 of 294 passed**** | `tools/browser_responsive.py` |
| `cfn-lint`, `sam validate --lint`, `sam build` on `infra/aws/demo/template.yaml` | clean / valid / succeeded | local |
| Dependency audit of `requirements-aws.txt` | no known vulnerabilities (`pip-audit`) | local |
| Credential and personal-path scan | pass (`tests/test_repository_ready.py`) | local |

**AWS cloud: **not yet verified** (needs the owner's AWS sign-in; see [AWS configuration and deployment](#aws-configuration-and-deployment)).**

What this does **not** show: that the system works with real traffic or real volunteers, or (unless stated above) on AWS itself. See [Known limitations](#known-limitations).

## Known limitations

* **Simulated operations.** No real stock, delivery or volunteer has run through the system.
* **AWS cloud:** the stack has been validated and built but **not yet deployed**, because no AWS sign-in was available while building; every AWS check above ran against DynamoDB Local or the Lambda runtime image, not the AWS cloud. The web application is not hosted on AWS.
* The AWS board is **one aggregate rewritten on every save** (one transaction, at most about 3.5 MB compressed): right for a relief desk, not for thousands of concurrent writers.
* **Estimated travel**; live traffic is not connected. The optional road graph covers central and south Delhi only.
* **Authentication is basic** (no multi-factor, no email verification): not ready for real operational data.
* Demand forecasting was deferred: about 22 real nights with many unreported cannot support a validated model.
* **No licence has been chosen**; all rights are reserved until the team adds a `LICENSE`.

Full list: [docs/known-limitations.md](docs/known-limitations.md).

## AI development tools used

Built with AI coding assistance: **ChatGPT / Codex** and **Claude (Claude Code)**. Design, tests and review remained with the team.

## Documentation

[AWS demo deployment](docs/aws-demo-deployment.md) · [Submission text](docs/submission/final-submission.md) · [Demo video script](docs/submission/demo-video-outline.md) · [Quick start](docs/quick-start.md) · [Reference manual](docs/reference-manual.md) · [Architecture](docs/architecture.md) · [Concurrency control](docs/concurrency-control.md) · [Security](docs/aws-security.md) · [Contributing](CONTRIBUTING.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)
