# Phase 5B.2 report: automated verification, approval and dispatch intelligence

Written for: the WarmLink team and reviewers who need to know what Phase 5B.2 changed, what is proven and what is not, before relying on it.

Status: implemented, tested and published to the `main` branch of the project repository. **Nothing was deployed**, no paid service was activated, no real notification was sent, and no real operational record was touched.

## Headline

* One reusable, explainable **approval engine** now evaluates six kinds of record: supplier registrations, volunteer registrations, shelter blanket requests, citizen reports, supplier inventory updates and delivery confirmations. Every evaluation returns a record id, validation status, eligibility, risk indicators, rule outcome (for example "4 of 5 rules passed"), explanation, decision, required next action, time and an audit event. **No confidence percentage or probability is calculated anywhere.**
* Automation can approve only what can be established independently. A matching or self-declared organisation name is never proof. A citizen report is never approved as blanket demand. Shelter occupancy never sets a blanket requirement.
* **Dispatch** recommends and, in Demo Mode, posts *unclaimed* pickups. It never claims a pickup for a volunteer, assigns one, or moves custody.
* **Delivery** confirmations need a single-use, expiring one-time code from the right party, and the ledger changes once, atomically. GPS never confirms a delivery.
* The Duty Officer has an **Approval Automation** screen to see, review, override and revoke every automatic decision with a recorded reason. There are still exactly three roles.
* Everything is deterministic and works with no paid service, no model and no network. The optional advisory wording never influences a decision.

## What was built

| Area | Where |
|---|---|
| The rules and the decision function (pure, no I/O) | [app/verification_rules.py](../app/verification_rules.py) |
| Orchestration, officer actions, settings, notifications | [app/automation.py](../app/automation.py) |
| Storage: evaluations, append-only audit, tasks, verified organisations, enrolment and contact codes, stock provenance, held counts, dispatch log, delivery codes, disputes | [app/approvals.py](../app/approvals.py) (`approvals.sqlite`, separate from the board, accounts and demand stores) |
| Automated dispatch | [app/dispatch.py](../app/dispatch.py) |
| One-time-code delivery verification | [app/delivery_verify.py](../app/delivery_verify.py) |
| Contact-verification seam (none in Live, simulated outbox in Demo) | [app/contact.py](../app/contact.py) |
| Optional advisory wording (default: fixed keyword rules) | [app/ai_provider.py](../app/ai_provider.py) |
| 13 simulated scenarios | [app/demo_automation.py](../app/demo_automation.py) |
| Officer screen | [web/views/automation.js](../web/views/automation.js), [web/roles.js](../web/roles.js) |
| Browser check | [tools/browser_phase5b2.py](../tools/browser_phase5b2.py) |

Existing modules changed: `app/auth.py` (initial status, similar-account lookup, rate limit), `app/demand.py` (an `automated_channel` verification method), `app/demo.py` (the approvals store and its wipe), `app/access.py` and `run.py` (new endpoints and the approvals path), and the portal, public-form and sign-up pages for the code steps.

### The full pipeline

The approval and dispatch pipeline diagram is in [automated-approval-engine.md](automated-approval-engine.md#the-full-pipeline) and, with the surrounding system, in [architecture.md](architecture.md).

## Approval rules, in one table

The complete rule lists, thresholds and reasons are in [verification-rules.md](verification-rules.md). Decisions combine as: all rules pass is `auto_approved`; otherwise the strongest failed rule decides, in the order reject, duplicate, flag, pending; an urgent record that is not approved, rejected or a duplicate becomes `escalated`.

| Record | Rules | What can happen automatically | What never does |
|---|---|---|---|
| Supplier registration | S1 to S5 | Account activated when the organisation is on an officer-verified register **and** a single-use enrolment code (hashed, 7-day life) links the account to it and the declared name equals the registered name | Activation from a matching or self-declared name, or from an expired, spent or mismatched code |
| Volunteer registration | V1 to V6 | Account activated after the volunteer confirms a one-time code at their own address, with valid details and capacity and no duplicate or suspended identity | Treating registration as verified physical availability. In Live Mode no contact provider exists, so an officer approves |
| Shelter blanket request | R1 to R8 | Verified only when it arrived through a single-use link a Duty Officer issued to that DUSIB shelter; quantity is what was asked for | Calculating a requirement from occupancy. Approving an anonymous request |
| Citizen report | C1 to C5 | Validated, de-duplicated, located, matched to nearby shelters, given a transparent urgency, turned into a verification task, the Duty Officer notified in the application, public tracking | Approval as blanket demand. Rejection because it is urgent |
| Supplier inventory update | I1 to I4 | A sound count is published and labelled as the supplier's own count | Negative stock, duplicate or conflicting recounts and suspicious changes are held for an officer. A quantity is never invented |
| Delivery confirmation | D1 to D5 | Ledger updated once with a valid code from the right party | A code used twice, expired, locked, from the wrong party, or a quantity above what is held |

## Automation workflows

1. **Supplier**: register, enter the enrolment code an officer issued after verifying the organisation, rules run, account becomes active or waits.
2. **Volunteer**: register, confirm the contact code, rules run, active or waits. Registration does not say the volunteer is available.
3. **Shelter**: an officer issues a single-use invite to a DUSIB shelter; the shelter's request arrives through it and is verified, de-duplicated and counted once.
4. **Citizen report**: locate, match shelters, score urgency with visible points, create a task, notify the officer, show a public tracking reference.
5. **Stock**: supplier counts are published with provenance, unusual ones are held; an officer can mark a count physically verified; a newer supplier count clears that mark. Revoking a published count restores the previous figure.
6. **Dispatch**: after a change that can alter the plan, simulate on a copy of the board, re-solve, and recommend (Live) or post unclaimed pickups (Demo). Details: [automated-dispatch.md](automated-dispatch.md).
7. **Delivery**: handover (supplier types the volunteer's code), collection (volunteer confirms quantity), receipt (volunteer types the shelter's code; a partial receipt rotates the code), failed, returned, disputed. Details: [delivery-verification.md](delivery-verification.md).

## Security safeguards

Full detail in [approval-security.md](approval-security.md). In brief:

* Roles unchanged: Duty Officer, Supplier, Volunteer. Every new endpoint is in the role table and refused with 403 before any handler runs.
* Codes (enrolment, contact, delivery) are never stored in clear or logged. Delivery codes are derived with a keyed hash. Five wrong attempts lock a code; a code is single use; an expired or spent code is refused; a replay of the same request returns the first answer.
* A wrong code is answered with HTTP 400, never 401, because the page treats 401 as a lost session. This was found and fixed during the browser check.
* The audit table is append-only (database triggers refuse update and delete). Wiping is refused unless the store is the simulated one.
* An exception in the engine leaves the record exactly as it was and is recorded and counted.
* Live and Demo stores are separate files; demo accounts cannot sign in to Live; scenarios exist only in Demo Mode and every record they make is labelled SIMULATED.
* `WARMLINK_AUTOMATION=off` is a master kill switch.

## Duty Officer dashboard changes

A new **Approval Automation** entry under Operations (with an open-task count) holds seven tabs: **Decisions** (counts by outcome, urgent escalations first, search and filters, rule table per decision, review, override and revoke with a recorded reason), **Verified organisations** (the register, enrolment codes shown once), **Stock provenance**, **Dispatch**, **Delivery verification** (codes are never shown to officers; disputes; reissue of a locked code with a reason), **Audit trail**, and in Demo Mode **Simulated scenarios**. Success and failure counts are shown on the summary. The screenshots are in [screenshots](screenshots/README.md).

## Demo scenarios

Thirteen simulated scenarios run the real rules on simulated people, requests and stock in the demonstration stores: auto-approved existing supplier; unknown supplier needing verification; auto-activated eligible volunteer; duplicate volunteer registration; authenticated shelter request approved automatically; citizen report awaiting verification; duplicate blanket request; automatic pickup opportunity generation; volunteer claiming a pickup; one-time-code delivery confirmation; partial delivery; failed verification; urgent escalation. Each result is labelled SIMULATED and sends nothing. See [demo-scenarios.md](demo-scenarios.md).

## Test evidence

Run on this machine with temporary files on a drive with space (`TEMP` and `TMP` set to a scratch folder). Passed, failed and skipped are reported separately; a skipped test is not counted as passed.

| Run | Tests | Passed | Failed | Skipped |
|---|---:|---:|---:|---:|
| Full suite, before Phase 5B.2 (baseline) | 760 | 737 | 0 | 23 |
| **Full suite, final** | **933** | **910** | **0** | **23** |
| of which new: `tests/test_phase5b2_rules.py` (pure rule tests) | 76 | 76 | 0 | 0 |
| of which new: `tests/test_phase5b2.py` (live, demo and HTTP) | 93 | 93 | 0 | 0 |
| of which new: `tests/test_wallclock_independence.py` | 3 | 3 | 0 | 0 |

Browser checks (real Chrome or Edge, one at a time): `browser_check.py` 484 of 484, `browser_routes.py` 108 of 108, `browser_demo.py` 77 of 77, `browser_phase5b1.py` 189 of 189, `browser_phase5b2.py` 91 of 91. `tools/validate_demo.py --rebuild-check` 23 of 23.

**Fixes made before publication** (see [known-limitations.md](known-limitations.md)):

* The volunteer and supplier views in `app/access.py` read the machine clock instead of the application clock, so a frozen demonstration world looked lapsed late in the evening (the multi-stop privacy test failed for that reason). They now use `plan.current()`. The privacy test also checks the board view and the route view on the server side, not only the page, and `tests/test_wallclock_independence.py` runs the frozen-world tests at five machine times (small hours, midday, late evening, three weeks later, a leap day in 2028).
* A wrong delivery code was answered with HTTP 401, which the page treats as a lost session. It is answered with 400.
* The volunteer's collection form could open on "Loading your handover code…" and stay there, because it was opened before the volunteer's codes had been fetched. It now opens after they load.
* `browser_phase5b1.py` no longer depends on which demonstration volunteers have accounts: its server runs on a clock reading 11:00 IST (`tools/clockshim.py`) and the trip volunteer gets a test-only account in the temporary demonstration store. Its collection and receipt steps now use the one-time-code forms: an incorrect code, an expired code, the five-attempt lock, a partial receipt, a replayed code, the supplier handover, the stock leaving the collection point exactly once, and the ledger invariants.
* `browser_check.py` expected the old navigation and expected only a supplier to wait for approval; it now expects "Approval Automation" in the navigation and approves the waiting volunteer by name.
* Three threaded tests in `tests/test_phase5b2.py` did not install the test clock on their worker threads and failed late in the evening; they do now.

**Existing tests changed, and why:** `tests/test_phase2.py` (the navigation list now includes `automation`), `tests/test_phase55a.py` (its sign-up helper now has the officer approve a new volunteer, because volunteers start pending by design), `tests/test_phase5a.py` (the expected file list), `tests/test_multistop.py` (a stronger privacy test was added; no assertion was relaxed). No assertion about security was weakened.

**What the new tests cover:** every auto-approval rule and its failure; an unverified supplier is not auto-approved; volunteer eligibility; duplicate detection; shelter request authorisation; inventory conservation and the revoke-restores-previous rule; concurrent approval of one held count (six threads, one publication); concurrent spend of one enrolment code; concurrent dispatch runs and duplicate-dispatch prevention; atomic pickup claims (four threads, one winner); six simultaneous uses of one delivery code (one recorded); OTP expiry, replay prevention, lock after five wrong codes, partial delivery with a rotated code, failed and disputed deliveries; audit logging and its append-only guarantee; officer override and revoke; role permissions over HTTP; Live and Demo isolation; and a test that a failure inside the rules leaves a record pending.

## Known limitations

See the Phase 5B.2 section of [known-limitations.md](known-limitations.md). The main ones:

* There is **no contact provider in Live Mode** (no email or SMS is configured and none was activated), so live volunteers are approved by an officer. Demo Mode uses a simulated outbox.
* **Shelters have no accounts.** An officer-issued single-use link is the authorised channel. Collection points with no supplier account use the officer's direct command, not a code.
* **OTP only, no QR.** A QR scan could use the same server rules.
* The register of verified organisations is maintained by officers; WarmLink does not check an external registry.
* Live dispatch defaults to **recommend**, not post. An officer can switch it.
* With delivery verification `required`, the earlier one-button confirmations are refused for suppliers and volunteers (HTTP 409 `verification_required`); an officer can set it to `optional`.
* Nothing has been run against real operational data, a real email or SMS provider, a hosted model or AWS.

## GitHub readiness

* Committed to `main` on top of the `v1.0.0-demo` release commit with no history rewritten; the `v1.0.0-demo` tag itself is unchanged.
* `tests/test_repository_ready.py` passes in the full run: no machine-specific paths, no credentials, every `.env.example` variable is read by code, and a clean copy starts in Demo Mode and signs in as each role with logins generated in that copy.
* New environment variables are listed, commented out, in `.env.example`: `WARMLINK_AUTOMATION`, `WARMLINK_AUTO_DISPATCH`, `WARMLINK_CONTACT_PROVIDER`, `WARMLINK_AI_PROVIDER`.
* New database file: `approvals.sqlite` (ignored by Git like the other databases).
* Eight screenshots were added to `docs/screenshots/`; they are Demo Mode only and show no credentials.

## Local startup instructions

```powershell
.\start_demo.bat                 # Demo Mode on http://localhost:8081 (use .\start_demo.bat 8090 if the port is busy)
.\start_live.bat                 # Live Mode on http://localhost:8080, starts empty
py -3.12 manage.py create-officer
```

In Demo Mode sign in as the Duty Officer with the login generated in `demo/credentials.txt` on your machine (it is created locally and never committed), open **Operations, Approval Automation**, and use **Simulated scenarios**. To run the checks:

```powershell
py -3.12 -X utf8 -B -m unittest tests.test_phase5b2_rules tests.test_phase5b2
py -3.12 -X utf8 -B tools\browser_phase5b2.py --out <folder for screenshots>
py -3.12 -X utf8 -B -m unittest discover -s tests -t .      # whole suite, about 8 minutes
```

## AWS readiness

Nothing was created, deployed or validated in AWS. The new endpoints are local-server endpoints and are not relayed by `template.yaml`.
