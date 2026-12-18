# WarmLink AI • Claude build guide

**Team BOOMERS · Prudhvi and Rishi · AWS Winter Hacks · 17–20 December 2026, IST**

## Start here

1. Extract `WarmLink_Claude_Kit.zip` into a fresh folder. The `WarmLinkLive` folder inside it contains the existing live application, this guide and six prompts. If your team has already edited the project, copy only the guide and the prompts into the current project.
2. Open the folder containing `run.py` in Claude Code. If you use Claude chat, provide this guide and the relevant source files. Keep private databases, real partner records and AWS credentials on your machine.
3. Paste the first prompt below. The six files in `prompts/` contain the same prompts as separate text files. Run one phase at a time, preferably in the same project. Read the changes, run the acceptance checks and keep your genuine Git history.
4. Without a coding workspace, request complete changed files or a unified diff plus verification commands. A response describing a test is not evidence that the test ran.

**What is included.** The original WarmLink Live source is unchanged. It already supports team-entered counts, requests, direct driver routes, reservations, pickup, receipt, returns, a maximum-flow allocator, public Delhi context and an AWS SAM template. It has one trusted coordinator interface. The four workspaces, trend analysis, shared pickup competition and cancellation analysis below are proposed changes.

## Product decision

Give a winter relief coordinator answers to three questions.

- **Who should I check with?** Use the latest public reporting dates, missing reports and measured changes in attendance to prepare a call list. No blanket deficit can be derived from the number of occupants alone.
- **What can go out now?** Only confirmed physical stock, actual outstanding requests and feasible volunteer routes enter the dispatch calculation.
- **Which pickup needs a backup?** Temporarily omit each eligible open volunteer route from a copy of the planning graph. Recompute the plan. The largest drop in assignable blankets identifies the route most worth confirming. No reservation or message is created by this calculation.

Call the third feature **Which pickup needs a backup?** in the interface. It is a sensitivity analysis of a network flow model. It measures the consequence of losing a route. It does not estimate a volunteer’s cancellation probability. The name WarmLink AI is a project name. Describe the implemented algorithm accurately. There is no trained ML model in the base project.

## Architecture to keep

```mermaid
flowchart TD
    A["DUSIB nightly report"] --> C["Validate dates and night columns"]
    B["Open-Meteo forecast"] --> D["Check forecast time and units"]
    C --> E["Public follow-up list"]
    D --> E
    F["Collection point count"] --> I["Confirmed records"]
    G["Shelter request"] --> I
    H["Driver offer"] --> I
    I --> J["Eligible route graph"]
    J --> K["Maximum flow"]
    K --> L["Read-only cancellation analysis"]
    K --> M["Coordinator review"]
    M --> N["Conditional reservation"]
    N --> O["Pickup and receipt"]
    O --> I
```

The public data branch ends at a follow-up list. A person confirms quantities before they enter the operational branch. The coordinator, hub, shelter and volunteer views read one versioned board. Use one storage mode for the whole team.

| Layer | Implement with | Reason |
|---|---|---|
| Interface | Existing HTML, CSS and JavaScript. Use native modules if useful. | Keep localhost launch simple. Put effort into forms, error recovery and mobile layouts. |
| Service | Python 3.12, `run.py`, `app/service.py` and `app/plan.py` | Preserve GET and POST on `/api`, validation, revision checks, allocation and lifecycle logic. |
| Public context | `app/feeds.py`, DUSIB and Open-Meteo | Show report date, retrieval time, coverage, attribution and failures for each source. |
| Data model | One versioned board in SQLite for one computer, or DynamoDB for shared work | Keep all related stock changes in the same atomic commit. Separate local copies do not synchronise. |
| Cloud option | Browser → local Python relay → signed invocation of private AWS Lambda → DynamoDB | The browser receives no AWS keys. Use the same backend and region across authorised laptops. |
| AWS tooling | SAM CLI, DynamoDB Local, optional EventBridge Scheduler and CloudWatch | Show a real build and write check. Use one refresh timer. Deploy only if explicitly approved. |
| Testing | Python unittest, browser checks, optional Playwright and local AWS checks | Report the exact checks run and preserve a list of untested operations. |

There is no need for a React migration, public web hosting, a chatbot or a new paid service in the critical path. The AWS template has no public web endpoint. A view selector does not authenticate a user. Keep the pilot limited to trusted operators unless proper identity and server-side authorisation are added.

## Data rules that apply to every phase

- Start with an empty operations board. No synthetic entities, generated field records, seeded dashboards, invented route times, fake deliveries, invented measurements or stock inferred from occupancy. Keep the old training package, its forecasts of impact and its synthetic comparison out of this project.
- Public context can come from [DUSIB](https://delhishelterboard.in/occupancy-report/index-dt.php) and [Open-Meteo](https://open-meteo.com/en/docs). Follow terms and retain source attribution. Never collect personal contact information from the public report. Delhi is the initial public-data pilot. An operator entering another city does not make the Delhi forecast applicable there.
- For a real report, retain an approved location code, quantity in individual blankets, team code, confirmation time and validity or handover deadline. Never request names of recipients, private addresses, student IDs, phone numbers or API credentials. Avoid logging raw input.
- The live app reads the board every 15 seconds in an active tab. The weather refresh target is hourly. The shelter report refresh target is six hours. A fetch timestamp does not prove that a report itself is current. Show what is missing or expired.
- A physical count includes units held for pickup and excludes goods already collected. A shelter’s outstanding total includes pending commitments and excludes completed receipts. Recounts replace old figures. Negative balances trigger reconciliation. Preserve zero separately from unknown.
- Use real source snapshots with permitted, minimised fields for adapter checks. For write checks use empty-board revisions or a private, isolated copy of authorised records. Never change the field ledger to produce a video. If positive cases need genuine inputs you do not have, keep them marked unverified. Do not invent them to make tests pass.
- Do not reset the repository, discard team changes, expose databases, send messages, push code, incur cloud charges or deploy as part of these build prompts. The team decides when to publish and deploy.

## A dated check for the first dashboard

On the [DUSIB report](https://delhishelterboard.in/occupancy-report/index-dt.php) retrieved 17 December 2026, the latest night was 16 December. Roshanara Road, NS 002, recorded 37, compared with a median of 35 for 9–15 December. A correct follow-up reason was “Attendance rose by 2 compared with the prior seven-night median. Confirm current needs.” This calculation says nothing about the number of blankets needed. Recompute using the latest dates on every refresh. Do not put the dated values in the application or source adapter.

## Team and checkpoints

| Day | Prudhvi | Rishi | Checkpoint |
|---|---|---|---|
| Thu 17 Dec | Phase 1 source validation and data contract | Confirm the task flow and implement the first dashboard against that contract | Real public context renders. Unreported inventory stays unreported. |
| Fri 18 Dec | Phase 3 atomic pickup lifecycle, followed by Phase 4 planner | Phase 2 responsive forms and dispatch views, then the Phase 4 explanation panel | A coordinator can tell a proposed load from a reservation and a receipt. |
| Sat 19 Dec | Finish Phase 4 and run Phase 5 AWS checks | Check phone layouts, accessibility and the recording flow | Capture actual command output, limits and any authorised evidence. |
| Sun 20 Dec | Phase 6 clean-clone checks and engineering write-up | Record, edit and verify the video signed out | Team target 20:00 IST, ahead of the end-of-day deadline. |

Use separate branches or agree on file ownership if working concurrently. Choose a single owner for shared contracts. If time runs short, keep the follow-up list, accurate stock lifecycle, driver analysis and AWS evidence. Drop maps, extra cities and cosmetic changes first.

## Prompts

Use each block only when its phase begins. The first prompt is the one to send now.

### Phase 1 · Build the first useful screen

```text
Act as the lead engineer for Team BOOMERS. We are building WarmLink AI for the Blanket Run challenge at AWS Winter Hacks. Work in the existing WarmLinkLive project. Read WarmLink_Claude_Prompts.md, README.md, run.py, app/, web/, tests/ and template.yaml. Inspect the current Git changes and preserve our work.

Implement Phase 1 only. Write working code and tests in this turn. Our first screen must answer “Which shelter should I check with tonight?” even when no NGO has yet shared blanket stock.

Keep Python 3.12, the current HTML/CSS/JavaScript interface, SQLite, the private Lambda/DynamoDB option and AWS SAM. Preserve the existing maximum-flow planner and every stock operation. Later phases will identify which open pickup needs a backup by measuring how many assignable blankets would be lost if its driver withdrew.

1. Run the existing tests before editing. Describe the current data flow in five lines, then implement the following.
2. Extend the existing DUSIB adapter for its three verified Delhi shelter codes. Read the latest dated Night column and up to seven preceding calendar nights. Exclude Day and Average, keep missing values unknown and preserve reported zero. Record source date and fetch time separately.
3. Show a mobile-friendly coordinator view with a follow-up list, actual latest attendance, change from the median of at least three valid previous nights, and a plain-language reason to check each report. Group missing or stale reports separately. Show Open-Meteo’s dated Delhi forecast as context only. Handle source failure without inventing values.
4. Keep the operational board separate. Use only team-confirmed counts, shelter requests and volunteer routes. No synthetic records, inferred shortages, fake markers or prefilled quantities. Unknown stock reads “Unreported”. Never modify a real ledger for testing.
5. Document the architecture, source-to-screen pipeline and acceptance checks. Test desktop and mobile if possible. Verify that loading public data never creates operational records.

Return changed files, exact Windows commands, tests actually run, source dates, failures and remaining gaps. Do not publish, deploy or start Phase 2. If a feed is unreachable, implement and test the unavailable state and clearly say what remains unverified.
```

### Phase 2 · Connect the four dashboards

```text
Implement Phase 2 of WarmLink AI. Read the shared guide and Phase 1 changes first. Work in the existing application. Preserve the confirmed-data-only policy and backend contracts. Build one responsive site with four task-focused views backed by the same board, plus a Data Sources panel. These views are navigation for a trusted team. Do not claim they provide identity verification or access control.

Coordinator — Show “Check tonight”, stock available to reserve, uncommitted demand, open routes, reserved loads, in-transit loads and confirmations. Mark partial totals with the number of current reports included. Rank actions to resolve an exception or gather a missing report. Provide a useful last-updated label and a visible offline state.

Collection point — Make “Record count” the primary action. Ask for a consistent point code, full physical quantity, reporting team code, validity deadline and explicit confirmation. Show the previous balance, on-hand, held and free quantities. Explain the change before a recount replaces a balance. Accept genuine zero. Detect a possible duplicate point before creating another row.

Shelter — Enter the current outstanding quantity and receive-by time. Show committed and still-open quantities separately. Highlight requests below commitments. Allow acknowledgement of an actual full receipt. Keep attendance separate from requests.

Volunteer — Record a confirmed origin, destination, capacity, departure, expected handover and volunteer code. Display only current eligible offers for new work. Make the next permitted action clear. Keep the existing reservation flow working while Phase 3 adds a shared pickup.

Use a warm off-white background, dark pine green, legible type and amber for attention. Use icons with text, visible keyboard focus, clear units, readable dates in IST and accessible form errors. No decorative statistics, imaginary partners, invented coordinates or inactive buttons. Keep an open form from being overwritten by a refresh. Show a conflict if its revision is stale.

Test at 390-pixel and desktop widths. Confirm every action maps to a real command and the failure state never shows stale stock as available. Report changes, actual checks and missing evidence. Stop after Phase 2.
```

### Phase 3 · Protect the same pickup under competing claims

```text
Implement Phase 3 of WarmLink AI. Read WarmLink_Claude_Prompts.md and inspect how the current reserve command is tied to a driver. The hackathon challenge includes two volunteers wanting the same bundle. Two clicks on one driver record alone do not prove this case.

Use a stable pickup ID, origin, destination, integer quantity and state for the same proposed bundle. Allow different confirmed drivers to compete for it only when their route, capacity and time window fit. A coordinator can record acceptance on behalf of a verified volunteer. Preserve current operations, including existing active trips. Do not equate a typed code with authenticated identity.

The lifecycle is proposal → reserved → picked up → received. Before pickup a reservation may be cancelled. After pickup require actual receipt or confirmed physical return and a fresh count. Never release goods merely because a timer expired.

On every claim, re-read the latest board and check the time, revision, pickup status, driver availability, origin balance and destination need. Commit all related changes together using the current single-board compare-and-swap for SQLite and a conditional write for DynamoDB. Give the successful claimant one reservation. Return a conflict and current state to a competing claimant. Do not silently retry a stale intention. Replaying the same request ID with the same body must not reserve stock twice. Keep the same command ID across a genuine retry and reject reuse with changed content.

Two invariants must hold. Free stock equals on-hand minus uncollected holds. Open demand equals outstanding request minus reserved and moving loads. At pickup reduce the stored on-hand count and remove the corresponding hold in the same commit. A return requires a recount. If demand drops below commitments mid-route, flag reconciliation, freeze new assignments for that site and preserve the moving load. Keep a legible activity history without personal details.

Run the empty-board concurrency check separately from the two-driver business test. Use an isolated copy of authorised, minimised data if suitable records exist. Never create fictional volunteer identities or alter real operations to obtain a test result. Without eligible records, verify the storage and validation paths and mark the two-driver test pending. Report before/after balances only from observed tests. Stop after Phase 3.
```

### Phase 4 · Find the pickup that needs a backup

```text
Implement Phase 4 of WarmLink AI. Add a read-only coordinator panel titled “Which pickup needs a backup?” Build on the existing maximum-flow allocator in app/plan.py. Preserve all current claims and inventory. Use the same frozen board version and evaluation time for every calculation in one response.

Define the network from source to collection point, confirmed driver route, shelter and sink. Use only eligible on-site free stock, remaining driver capacities and uncommitted shelter requests. Keep expiry, route and handover constraints. Exclude unavailable offers and already committed quantities. Only model direct, currently reported routes. If multiple drivers are alternatives for the same indivisible pickup, never count that pickup twice. Use a shared bundle constraint or exclude that contested proposal from this analysis and clearly document the limitation.

1. Compute F, the maximum number of additional blankets assignable now. Existing reservations, in-transit goods and receipts stay locked.
2. For each eligible volunteer v, remove only that volunteer’s open offers from an in-memory copy. Re-run the same planner to obtain F_without_v. Never alter the stored board, availability, order or log.
3. Calculate loss_v = F - F_without_v. Rank by descending loss, then earliest departure and stable volunteer code. The worst remaining capacity after one withdrawal is the minimum of F_without_v across all eligible volunteers. No eligible volunteer means the metric is unavailable.
4. Show the first three routes, the original assignable total, remaining capacity if the volunteer withdraws, the difference in blankets and a concise reason. Show a backup only if an actual alternative meets the constraints after re-planning. A zero loss means re-planning can preserve the total. It does not guarantee that the same shelter or every specific pickup stays covered.
5. Explain the distinction between a measured input and a derived “if unavailable” result. Missing data should generate the next verification action. Never insert a hypothetical driver, blanket, request, route or assignment into the ledger. Never show a cancellation likelihood, a made-up model accuracy or a life-saving claim.

Test that removing eligible capacity cannot increase maximum flow, the state is unchanged, every loss lies in [0,F], and expired or committed offers cannot reappear. Use authorised observations only for populated cases. Test real no-data states, including no routes. Show run time for actual calculations only if measured. Keep results off the critical write path and expire them when a report, deadline or board revision changes. Document complexity and any scope limitations. Stop after Phase 4.
```

### Phase 5 · Verify the AWS path

```text
Implement Phase 5 of WarmLink AI. Verify the real AWS path using the existing SAM template and DynamoDB Local. Read the guide and repository instructions. Work locally. Do not deploy a stack, create paid resources or expose a public endpoint.

1. Run the Python tests from the folder containing run.py. Verify that a successful public refresh changes only the permitted context fields and board metadata. Verify that a failed refresh cannot manufacture inventory or erase a confirmed hold. Check that a changing board during refresh cannot overwrite current user operations.
2. Run sam validate --lint --region ap-south-1 and sam build with the available SAM CLI. Confirm the runtime, handler, access permissions, table and schedule state in the template. Verify the built handler can resolve its imports.
3. If an isolated DynamoDB Local process and Boto3 are available, run the local test from the README. Capture the real result. The existing test writes the same empty-board revision twice. Call it a storage concurrency test unless a separate business-level claim test actually ran. Confirm the application shows which backend it uses. If a dependency is absent, report the precise blocker and give Windows commands for that check. Continue all independent work.
4. Run a phone-width and desktop browser check of the four views and failures. Verify stale forms do not silently overwrite newer records. Data sources must show actual dates, coverage and unavailable states. Strip personal or secret information from logs and evidence.
5. Create docs/architecture.md and docs/verification.md. Draw the actual service boundaries and data flow in Mermaid, including the optional private AWS path. Record each command, result, failure and unverified assumption. Clearly distinguish SQLite, DynamoDB Local, a successful SAM build and a deployed AWS service. Document the team’s optional cloud steps separately. Do not claim a hosted URL or successful cloud invocation without evidence.

Finish with a reproducible acceptance checklist for a clean working copy. Stop after Phase 5.
```

### Phase 6 · Prepare the submission

```text
Complete Phase 6 of WarmLink AI. Review the current implementation and the actual test evidence. Keep claims conservative and precise. Prepare the submission materials in the repository without publishing them.

1. Write a concise README with the user problem, actual implementation, setup on Windows, source licences, privacy precautions, current limitations and exact AWS integration. Include clear run and verification commands and one compact architecture diagram.
2. Draft a short project write-up. Explain how the team separates attendance from requests, protects stock under contention and measures the additional capacity lost if a confirmed driver withdraws. Explain what the team personally implemented and tested, based on actual evidence. Disclose AI coding assistance from ChatGPT / Codex, Claude and any other tools genuinely used. Never invent a partner, endorsement, deployment, delivery, comparison or field result.
3. Create a 2 minute 40 second recording script and shot list. Use 0–15 seconds for the winter coordinator’s problem, 15–45 for the public follow-up view, 45–80 for team-confirmed requirements and reservations, 80–110 for the cancellation analysis, 110–140 for AWS and concurrency evidence, and 140–160 for the result and its limitations. Use only actions available on screen. Keep the final cut below three minutes.
4. Provide a second honest shot list for a board without partner reports. Show actual public observations and source dates, the follow-up rule, the blank count form without saving an invented value, unavailable planning results, and a real isolated revision conflict. Explain which business operations are still untested. Never imply the empty-board conflict proves a real delivery.
5. Prepare a final checklist for one public repository, one short write-up and one public or unlisted YouTube video. Clean-clone the app into a private temporary folder if feasible. Verify that actual tracked files exclude credentials, live databases, contact details, private exports and local configuration. Flag any sensitive history for review rather than rewriting it. Check recorded links in a signed-out window when available. Preserve honest event-time history.

Check the official event and rules pages linked in the guide before finalising. If a check cannot run, mark it pending. Report exactly what is ready to share and what the team must still record or confirm. Do not publish, send messages or submit anything.
```

## Quick verification for the team

From the folder containing `run.py` on Windows, start the existing app with the following command. Close it with Ctrl+C.

```powershell
python run.py --open
```

Run these checks separately. The first command uses the Python standard library. The AWS commands require the SAM CLI. The last command requires Boto3 and a running DynamoDB Local instance.

```powershell
python -m unittest discover -s tests -v
sam validate --lint --region ap-south-1
sam build
python tests/test_live.py --ddb http://127.0.0.1:8000
```

**Evidence to keep separate**

| What you see | What you can claim |
|---|---|
| Dated government shelter report | Published attendance at the listed reporting time |
| Weather service response | A forecast for the stated location and period |
| Count attested by a staff member | Team-reported inventory at that point and time |
| A maximum-flow result | Assignable units under the listed constraints |
| Loss when one open route is omitted | Conditional planning impact, with no claim that a cancellation will occur |
| One successful empty-board write and one rejected write | A storage revision conflict was handled |
| One actual authorised reservation and one rejected competing claim | Protection against a duplicate claim in that tested workflow |
| SAM build output | A locally built AWS application package |
| Confirmed shelter receipt | A delivery acknowledged by the receiving site |

**Submission checks** — [Winter Hacks overview](https://www.wemakedevs.org/aws/winter) · [Official rules](https://www.wemakedevs.org/aws/winter/rules). Use real event-time work. Show AWS in the recording and name the AI coding tools used. Keep the YouTube video under three minutes. Recheck submission instructions before the deadline.

**Technical links** — [DUSIB night report](https://delhishelterboard.in/occupancy-report/index-dt.php) · [Open-Meteo documentation](https://open-meteo.com/en/docs) · [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html) · [DynamoDB Local](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/DynamoDBLocal.DownloadingAndRunning.html).
