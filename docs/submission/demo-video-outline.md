# Demo video script and rehearsal guide (hard maximum 2:55)

*Written for: the Team BOOMERS member who records the Winter Hacks 2026 demo video. Nothing has been recorded or uploaded by anyone else.*

**What is real, so you can say it truthfully**

| Thing | Status | What to say |
|---|---|---|
| 382 shelter names, codes, capacities and nightly attendance (DUSIB) and the weather (Open-Meteo) | **Real public data** | "real public data" |
| Suppliers, volunteers, stock, requests, pickups and deliveries | **Simulated** (Demo Mode, labelled on every screen) | "simulated" |
| Travel times | **Estimates** (no live traffic) | "estimated" |
| The operational board in **Amazon DynamoDB**, and the **AWS Lambda** audit | **Real AWS services holding simulated records**, *only if you have run the deployment in [aws-demo-deployment.md](../aws-demo-deployment.md) and its verification passed* | "stored in Amazon DynamoDB in Mumbai" |
| The web application | **Runs on your computer** and talks to AWS. It is *not* hosted on AWS | "the app runs locally; the data is in AWS" |

Two variants of the AWS scene exist. **Variant A (use this one)** needs the cloud deployment. **Variant B** is the honest fallback if the deployment was not done: it uses the official DynamoDB Local emulator and you must **not** say "AWS cloud" or show the AWS Console.

## Timing plan (total 2:55)

| Time | Length | Scene | On screen | Say (suggested wording; record in your own voice) |
|---|---:|---|---|---|
| 0:00–0:15 | 15 s | The Delhi winter relief problem | Title card, then the public landing page | "Every winter night in Delhi, thousands of people sleep in night shelters. Blankets sit in one place, shelters that need them are in another, and volunteer drivers have limited time. Coordinators decide this by phone, at night, with incomplete data." |
| 0:15–0:30 | 15 s | WarmLink AI and who it is for | Landing page role cards (Duty Officer, Supplier, Volunteer) | "WarmLink AI helps a Duty Officer, suppliers and volunteer drivers move blankets to the shelters that need them. This is Demo Mode: real public shelter data, simulated relief operations." *(point at the DEMO MODE banner)* |
| 0:30–1:00 | 30 s | Duty Officer dashboard and shelter requirements | Sign in as **Duty Officer** → **Command Centre** → **Shelter Requests** (or Verified Requirements) | "The Duty Officer sees live shelter occupancy from DUSIB and the requirements shelters have confirmed. A request is not demand until an officer verifies it." *(open one request; show the verify step)* |
| 1:00–1:35 | 35 s | Intelligent allocation and optimisation | **Route Intelligence** on a pickup: recommended volunteer, rejected volunteers with reasons; then **Backup readiness** | "Every volunteer is checked against vehicle capacity, distance, shift and deadlines. The allocation is solved exactly, every rejection has a reason, and we show who could take over if a driver drops out." |
| 1:35–2:05 | 30 s | Supplier and volunteer delivery workflow | **Volunteer** window: claim a pickup, handover code. **Supplier** window: enter the code and quantity. | "The volunteer claims the pickup. At the collection point their screen shows a one-time code; the supplier types it with the quantity. The ledger moves only when both agree, so blankets are never counted by a button press alone." |
| 2:05–2:40 | 35 s | **Genuine AWS integration** | see the next section | see the next section |
| 2:40–2:55 | 15 s | Impact and conclusion | Command Centre or title card with the repository link | "WarmLink AI turns a phone-call scramble into a checked plan: stock, volunteers and shelters matched, every step verified, and the data held in AWS. It is built for Delhi's winter relief, and it is honest about what it does not do yet. Team BOOMERS." |

If the first cut is over 2:55, shorten scene 4 first, then scene 3. Do not shorten the AWS scene.

## The AWS scene, 2:05–2:40 (Variant A: the deployed stack)

Prerequisite (do this once, before recording): the stack is deployed and verified, and the app was started with `start_demo_aws.bat`. The page header must show **"Connected · AWS DynamoDB · rev N"**.

| Time | Action (exactly) | What AWS does | What to show | Say |
|---|---|---|---|---|
| 2:05 | Switch to the **Supplier** window → **My Inventory** → **Recount** on the first collection point → enter the current quantity **+ 25** → tick the confirmation → **Save**. | The form goes to the application's business rules (inventory rules, revision check). The result is committed to **Amazon DynamoDB** as one conditional transaction (table `warmlink-demo-data`, Mumbai). | The saved toast and the header chip "AWS DynamoDB · rev N+1". | "I'm a supplier recounting blankets at a collection point. That is not stored on my laptop: the application checks the inventory rules and commits it to Amazon DynamoDB in Mumbai with a conditional write on the board revision." |
| 2:15 | Switch to the **Duty Officer** window → the **AWS DynamoDB** chip in the header (it opens **Data Sources**; or open `#sources`). | The server reads the board back **from DynamoDB**: the HEAD record, the chunks and their SHA-256. | The card **Persisted in Amazon DynamoDB**: table, region `ap-south-1`, stored revision N+1, "SHA-256 of the stored chunks matches", the new revision in **Recent revisions**. Then **Inventory** shows the new count. | "The officer's screen is read back from DynamoDB. Here is the stored revision and the integrity hash, and the supplier's new count." |
| 2:22 | Click **Run audit in AWS Lambda**. | The app invokes the Lambda function `warmlink-demo-audit` through the AWS SDK. Lambda reads the board from DynamoDB, verifies the hash, runs the application's own inventory and delivery rules, and writes a verdict record back to DynamoDB. | The audit line: *Passed on stored revision N+1: … blankets in stock …, checked by aws-lambda:warmlink-demo-audit*. | "This button runs an AWS Lambda function. It re-checks stock conservation on the stored board and records its verdict in DynamoDB." |
| 2:28 | Switch to the **AWS Console** tab (pre-opened, signed in; blur the account menu): **DynamoDB → Tables → warmlink-demo-data → Explore table items**; click the item with partition key `BOARD#demo`, sort key `HEAD`. | — | The `ver` attribute equals N+1 and `updated` is seconds old. Optionally scroll to the `AUDIT#demo` item. | "And here is the record in the AWS Console: the same revision, written a few seconds ago." |
| 2:34 | (Optional, 6 s) Switch to a terminal and run `py -3.12 tools\verify_aws_board.py --no-write --base http://127.0.0.1:8081`. | Reads DynamoDB directly with the AWS SDK. | `… passed, 0 failed`. | "An independent read straight from the AWS SDK agrees." |

Do **not** say the website is hosted on AWS. Say "stored in Amazon DynamoDB" and "AWS Lambda".

### Variant B (fallback: DynamoDB Local, no AWS cloud)

Use only if the deployment is not done. Start with `start_demo_aws.bat local`. Do the same supplier recount and the same **Data Sources** panel, which says in plain words that it is the *official DynamoDB Local emulator, not the AWS cloud*. Skip the Lambda button (hidden) and the Console. Say: "Here the same code runs against Amazon's official DynamoDB emulator. The AWS cloud deployment is one command, and it is not deployed yet." **Do not** claim cloud usage, because the hackathon requires AWS to be genuinely used and shown.

## Deterministic rehearsal procedure (about 15 minutes, do it twice)

1. **One-time setup**
   ```powershell
   cd WarmLink-AI
   py -3.12 -m pip install aws-sam-cli boto3            # once
   aws login                                            # or: aws configure sso   (your own sign-in; never paste keys into files or the video)
   py -3.12 -X utf8 -B tools\deploy_aws_demo.py         # deploys warmlink-demo to ap-south-1; asks before creating anything
   py -3.12 -X utf8 -B tools\deploy_aws_demo.py --verify-only
   ```
2. **Start the demo (every time)**
   ```powershell
   .\start_demo_aws.bat
   ```
   The first start builds the simulated world (about 10 s) and writes it to DynamoDB; later starts print `AWS board: resumed revision N` and continue from DynamoDB. Add `--reseed` to `run.py` (or Administration → Demonstration Control → Reset) to start the story clean.
3. **Sign-ins.** Open `demo\credentials.txt` **off camera** (it is generated on your computer and never committed). Use a Duty Officer, a Supplier and a Volunteer in three browser windows; sign in before you press record. In Demonstration Control, "Volunteer accounts to sign in with" shows the volunteer who has eligible pickups.
4. **Pre-check (one command, 20 s):** `py -3.12 -X utf8 -B tools\verify_aws_board.py --base http://127.0.0.1:8081` → expect `15 passed, 0 failed`. It performs one real recount; run it before recording, not during.
5. **Open the AWS Console tab beforehand:** DynamoDB → Tables → `warmlink-demo-data` → Explore table items, region **Asia Pacific (Mumbai)**. Hide the account name/number (zoom or crop; use a browser profile with no other accounts).
6. **Restart proof (optional, 10 s of footage):** stop the app (Ctrl+C), start it again and show `AWS board: resumed revision N`, then sign in and show the same inventory count.
7. **Rehearse with a timer.** The AWS scene must fit 35 seconds.

## Safety checklist before you record

- [ ] No password, credentials file, access key, session token or full AWS account number is visible (check the Console header, terminal history and browser address bar).
- [ ] The words "simulated" and "real public data" are both spoken.
- [ ] You do not say the app is hosted on AWS, or that anything is deployed that you did not deploy.
- [ ] Video length is **2:55 or less** (check the exported file).
- [ ] The repository link at the end matches the one you submit.

## After judging

Run `py -3.12 -X utf8 -B tools\deploy_aws_demo.py --delete` (see [aws-demo-deployment.md](../aws-demo-deployment.md)).
