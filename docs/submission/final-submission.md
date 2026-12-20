# WarmLink AI: Winter Hacks 2026 submission text

*Written for: the Winter Hacks 2026 judges (WeMakeDevs x AWS Builder Center). Ready to paste into the submission form; the owner edits the two marked fields.*

## Project name

**WarmLink AI** (Team BOOMERS, challenge: *Blanket Run*)

## Short description (about 40 words)

WarmLink AI helps Delhi's winter-relief coordinators match blanket stock, volunteer drivers and night shelters. It solves the allocation exactly, explains every rejection, verifies each handover with one-time codes, and keeps the operational board in Amazon DynamoDB with an AWS Lambda audit.

## Problem statement

During a Delhi cold wave, blankets sit in one place, the shelters that need them are somewhere else, and volunteer drivers have limited shifts, vehicles and range. A Duty Officer has to decide, at night and with incomplete data, which shelter to contact first, which stock can go out, who should carry it and what happens if a driver drops out. In the public shelter reports we pulled, roughly half of the shelter-nights were unreported, so guessing is easy and verification is slow.

## Target audience

* **Duty Officers** coordinating winter relief for a city.
* **Blanket suppliers** (NGOs, traders, collection centres) who hold stock.
* **Volunteer drivers** who carry it.
* Indirectly, the people who sleep in night shelters.

## Winter theme relevance

Cold-wave relief is a winter problem with a short, urgent decision window. WarmLink uses the real Delhi Urban Shelter Improvement Board (DUSIB) night-shelter reports (382 shelters) and a real Open-Meteo forecast as context, and focuses on one concrete winter need: getting blankets to the right shelter on the right night.

## Core solution

WarmLink keeps **public information** and **team-confirmed operations** strictly apart: public attendance is never converted into blanket demand. Allocation uses only confirmed stock, verified requests and registered volunteers, and is solved **exactly** (a maximum-flow optimiser), with a stated reason for every pickup that cannot be served. Every handover and receipt is confirmed with a **single-use one-time code**, so goods are never marked as moved by a button press alone.

## Important features (all working, demonstrated in Demo Mode)

* Role dashboards for **Duty Officer, Supplier and Volunteer**, with server-enforced permissions, sessions and CSRF protection.
* **Public request and citizen report** forms (no account), a **verification queue**, and explainable **automated approval rules** that only approve with independent proof.
* **Supplier inventory** (counted blankets with expiry) and **shelter requirements**.
* **Route Intelligence**: every open pickup against every volunteer (vehicle, capacity, distance, shift, deadlines), an exact recommended plan, rejection reasons.
* **Backup recommendations** and volunteer **criticality** (who could take over), **dynamic reallocation**, a read-only **What-If simulator**, multi-stop trips.
* **Pickup claim, handover and receipt** with one-time codes; inventory moves by exactly the delivered quantity.
* Interactive **maps**; optional OpenStreetMap road-network routing.
* **Demo Mode**: real public data plus clearly labelled simulated operations, kept apart from Live Mode.

## Innovation

* **Exact, explainable allocation** rather than a heuristic: a fixed volunteer's withdrawal can be simulated and its cost measured.
* **Honest data separation**: public attendance, team-confirmed stock and simulated data are never mixed, and each screen says which it is.
* **Atomic, idempotent ledger**: two volunteers cannot claim one pickup; a retried request cannot count twice. The same rules run unchanged on SQLite and on DynamoDB.
* **A concurrency bug found by an independent audit was reproduced, fixed and regression-tested** (see below).

## AWS integration (what is actually used)

> **Status of the AWS cloud deployment: *[OWNER: replace with one of the two sentences below after you have run the deployment]***
> *Deployed and verified in region ap-south-1 (stack `warmlink-demo`) on [date].*
> *Not deployed to the AWS cloud; verified against the official DynamoDB Local emulator only.*

| AWS service / tool | How WarmLink uses it |
|---|---|
| **Amazon DynamoDB** | Persists the operational board of the **simulated** relief world (supplier inventory, shelter requirements, pickups, claims, handovers, receipts, activity log). Each Supplier, Volunteer and Duty Officer action runs the unchanged business rules and commits with one conditional `TransactWriteItems` on the board revision; the dashboards are read back from DynamoDB, survive an application restart, and a failed AWS call is reported to the user without a fake success. Table `warmlink-demo-data`, on-demand billing, TTL, encrypted at rest. |
| **AWS Lambda** | `warmlink-demo-audit` reads the stored board, verifies its SHA-256, re-runs the application's own inventory and delivery rules over it and writes its verdict back to DynamoDB. Invoked from the Duty Officer's screen through the AWS SDK. |
| **Amazon CloudWatch Logs** | Lambda logs, 7-day retention. |
| **AWS IAM** | The Lambda role reads `BOARD#demo`/`AUDIT#demo` and writes `AUDIT#demo` only, enforced with `dynamodb:LeadingKeys`. |
| **AWS SAM CLI / CloudFormation** | `infra/aws/demo/template.yaml` (recommended template): `sam validate --lint`, `sam build`, `sam local invoke` and `sam deploy` through `tools/deploy_aws_demo.py`. |
| **AWS SDK for Python (boto3)** | All AWS calls. Credentials come from the SDK's normal chain (the developer's own sign-in); none is stored in the repository. |
| **DynamoDB Local** (official AWS emulator) | Used to test the real DynamoDB API surface (conditional writes, transactions, consistent reads) in automated tests and for rehearsal. It is an emulator, **not** the AWS cloud, and the screens say so. |

The web application itself runs on the presenter's computer and talks to AWS; it is **not** hosted in AWS. Demonstration records are simulated and isolated: the table name must start with `warmlink-demo`.

## Architecture and technology stack

Python 3.12 standard-library web server and SQLite for the local stores; vanilla JavaScript front end (ES modules, Leaflet, strict CSP, no build step); an exact max-flow optimiser; OpenStreetMap road graph (optional); boto3 for AWS. The AWS-backed board is one versioned aggregate stored in DynamoDB as chunked, hashed items behind a single conditional transaction (`app/aws/board_store.py`), wrapped by `app/aws/demo_board.py`.

```mermaid
flowchart LR
  B["Browser<br/>role dashboards"] --> S["WarmLink server<br/>(runs locally)<br/>business rules, auth, CSRF"]
  S -->|"conditional TransactWriteItems,<br/>consistent reads"| D[("Amazon DynamoDB<br/>warmlink-demo-data")]
  S -->|"SDK Invoke"| L["AWS Lambda<br/>warmlink-demo-audit"]
  L -->|"read board, write verdict"| D
  L --> C["CloudWatch Logs"]
  S -.-> Q[("Local SQLite<br/>demo accounts, reports")]
```

## Social impact

WarmLink targets a real decision problem in winter relief: faster, checkable matching of blankets, drivers and shelters, with fewer wasted trips and a record of what was verified. **No impact has been measured.** No real delivery, volunteer or beneficiary has used the system; all operations shown are simulated. We make no claim about lives, blankets delivered or partners.

## GitHub repository

https://github.com/Prudhvisunku14/WarmLink-AI

## Deployment link

None. The application is run locally by design (see "AWS integration"). The AWS resources have no public endpoint.

## AI development tools used

AI coding assistants were used throughout development: **ChatGPT / Codex** and **Claude (Claude Code)**. Design decisions, test design and review remained with the team. (See the Winter Hacks rules on AI disclosure.)

## Demo video

**[OWNER: paste the video link here after uploading. Pending.]**

## Verification summary

Latest full automated run on the author's Windows 11 machine, Python 3.12.9: **1340 run, **1317 passed, 0 failed, 23 skipped** (pre-existing skips: optional services such as OSRM and Docker-only checks)**. The AWS-specific suites run against the real DynamoDB API of DynamoDB Local: ****7 of 7 passed****. Browser checks of the real frontend against the AWS-backed board: ****28 of 28 passed****. Details and commands are in the README.

## Known limitations (stated plainly)

* All relief operations in the demo are **simulated**; nothing has run with real stock, drivers or shelters.
* The AWS cloud deployment is a single command that the account owner runs; until it is run and verified, only the emulator results above are claimed.
* The web application is not hosted in AWS; only the board and the audit run there.
* Travel times are **estimates** (no live traffic).
* Authentication is basic (no multi-factor, no email verification); this is not ready for real operational data.
* The board is one aggregate rewritten on each save: designed for a relief desk, not for thousands of concurrent writers (a documented limit).
* Demand forecasting was deferred: the available data cannot support a validated model.
* No licence has been chosen yet (the owner decides).
