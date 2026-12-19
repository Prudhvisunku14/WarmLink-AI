# Demo video outline (target 2:30, hard maximum 2:45)

**Status: DRAFT outline for review. Nothing has been recorded.**

Written for: the Team BOOMERS member who will record and edit the Winter Hacks 2026 demo video.

**Rule for every scene:** show the working local application in Demo Mode, say "simulated" when you show simulated data, and never imply anything runs on AWS. The AWS scene says "designed and tested offline, not deployed".

## Timing plan

| # | Time | Length | Scene | Screen | Say (suggested wording) |
|---:|---|---:|---|---|---|
| 1 | 0:00 | 12 s | The problem | Title card, then the Command Centre | "In a Delhi cold wave, blankets, shelters and volunteer drivers are in different places. WarmLink AI helps a Duty Officer decide what goes where, and what happens if a driver drops out." |
| 2 | 0:12 | 12 s | What is real | Command Centre with the **DEMO MODE** banner; Live Shelter Intelligence | "This is Demo Mode. The 382 shelters and their occupancy are real DUSIB public data. Suppliers, volunteers and deliveries are simulated, and travel times are estimates." |
| 3 | 0:24 | 20 s | A request becomes demand | Public request form (no sign-in), then **Incoming Requests** and **Verification Queue** as Duty Officer | "Anyone can submit a request. It is not demand until an officer verifies it, or an automation rule backed by independent proof does." *(walkthrough steps 2 to 3)* |
| 4 | 0:44 | 25 s | The exact recommendation | **Route Intelligence** on a pickup: recommended volunteer, rejection reasons, "Why not the closer volunteer"; then **If the volunteer withdraws** / backup readiness | "Every volunteer is checked against capacity, distance, shift and deadlines. The allocation is solved exactly, and every rejection has a reason. We also show who could take over." *(steps 5 to 8; optionally the What-If Simulator for 5 seconds)* |
| 5 | 1:09 | 22 s | Claim and secure handover | Volunteer window: **Available Pickups** → claim; handover code on the volunteer screen; supplier window types the code and quantity | "The volunteer claims it. At pickup the volunteer's screen shows a one-time code; the supplier types it with the quantity. The ledger moves only when both agree." *(steps 9, 10; screenshots `5b2-1440-volunteer-handover-code.png`, `5b2-1440-supplier-handover-form.png`)* |
| 6 | 1:31 | 20 s | Receipt and inventory | Volunteer enters the shelter receipt code; officer verifies; **Inventory Overview** and **Operations Analytics** | "The shelter confirms receipt with its own code. Stock and delivered figures move by exactly the delivered quantity." *(steps 11 to 13)* |
| 7 | 1:51 | 15 s | Safety shown, not told | One refusal on screen, for example a wrong code, or a volunteer account opening an officer-only page | "Roles are enforced on the server. Codes are single use, expire, and lock after five wrong attempts." |
| 8 | 2:06 | 15 s | AWS, honestly | The proposed AWS diagram from the README, then a terminal showing cfn-lint and the test results | "We also designed the AWS version: Lambda, DynamoDB, Cognito, EventBridge and SQS. It is tested offline with SAM, cfn-lint, Boto3 and an emulator. **It is not deployed.**" |
| 9 | 2:21 | 9 s | Close | Title card: team name, repository link | "WarmLink AI, Team BOOMERS. Open source, runs on a laptop, honest about what it does not do." |

Total **2:30**, leaving 15 seconds under the limit for pauses. If the first cut runs long, drop the What-If clip in scene 4 and shorten scene 7 first.

## Before recording

1. Start a **fresh Demo Mode** server on a spare port, for example `.\start_demo.bat 9000`, then open **Administration → Demonstration Control → Reset the simulated operations** so the walkthrough starts clean.
2. Use two browser windows: one signed in as Duty Officer and one as Volunteer, and a third tab for the Supplier. Sign in **before** you start recording.
3. In Demonstration Control, **Volunteer accounts to sign in with** shows which volunteer is in the right state for step 5 (*Has eligible pickups to claim*).
4. Do not open `demo/credentials.txt` on camera and do not let the password manager or the address bar show an email and password. Demo logins are local, but they must not appear in the video.
5. Close other windows, notifications and chat apps. Use 1440 × 900 or 1920 × 1080 and zoom the browser to 110 to 125 percent so text is readable on a phone.
6. Optional: `--map-tiles none` if you want no external map request while recording.
7. Rehearse the full run once with a timer. Keep the scripted wording above, but record in your own voice.

## What not to say or show

* Do not say or show anything as "deployed on AWS", "running in the cloud" or "live".
* Do not call travel times measured or the routes road routes unless the optional road graph is installed, and even then say "estimated durations".
* Do not call the suppliers, volunteers or deliveries real.
* Do not show a terminal with real account numbers or AWS profile names. (None are configured on the development machine, but check before recording.)
* Do not show Live Mode databases, the `UI_Audit` folders or `demo/credentials.txt`.

## Assets already in the repository

* Screenshots for stills: [docs/screenshots/](../screenshots/) (Command Centre, allocation summary, Route Intelligence, backup readiness, handover code, mobile volunteer view).
* Click-by-click source: [docs/demo-walkthrough.md](../demo-walkthrough.md) (13 steps, about 8 minutes; this outline uses steps 2 to 13 in compressed form).
* AWS diagram: section 7 of the proposed README; render it with any Mermaid viewer, or screenshot the GitHub preview.

## Checklist before upload

- [ ] Video is **2:45 or shorter** (check the exported file, not the editor timeline).
- [ ] The words "simulated" and "not deployed" are both spoken at least once.
- [ ] No credentials, emails, tokens or private folders visible in any frame.
- [ ] Audio is clear; captions added if the event requires or rewards them.
- [ ] The repository link at the end matches the one you submit.
- [ ] The video platform, privacy setting and upload deadline are confirmed against the Winter Hacks rules.
