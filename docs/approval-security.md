# Approval automation: security and safeguards

Written for: reviewers who want to check that automating approvals did not weaken access control, and operators who decide whether to switch parts of it on.

## Threat model in one paragraph

The automation lets software approve some records without a person. The risks are that an attacker (or an honest mistake) gets something approved that should not be: a fake supplier, a fabricated shelter request, an inflated stock count, a delivery confirmed that never happened, or a replayed one-time code. The design therefore (1) approves only on **independent proof**, never on self-declaration; (2) fails **closed**; (3) uses the **same commands** an officer uses, so existing ownership and validation checks still apply; (4) records **why** for every decision and lets an officer reverse it.

## Proof that is accepted, and what is not

| Decision | Accepted proof | Not accepted as proof |
|---|---|---|
| Supplier account | A single-use enrolment code issued by a Duty Officer for an organisation the officer verified (registration reference and evidence recorded), plus the declared name equal to the verified name | A matching name, a plausible-looking organisation, a self-declared type |
| Volunteer account | A one-time code delivered to the volunteer's own email address and entered by them | Registration alone. With no provider configured (Live default) nothing is auto-activated |
| Shelter request | A single-use, expiring link a Duty Officer issued for that shelter's official DUSIB code | The public form, a matching shelter name, occupancy figures. The quantity is the number the requester stated; it is never computed from occupancy |
| Citizen report | Nothing. A report is a lead and never becomes demand by itself | Any amount of detail, urgency or duplicates |
| Stock | The supplier's own count, labelled **supplier-reported** | Calling it verified. Only an officer's attested in-person check is labelled physically verified |
| Delivery step | A single-use code shown on the other party's screen, typed by the right authenticated party, with matching quantities from both sides | GPS, a button, a client-supplied flag |

## Controls

**Access control.** The three roles are unchanged: Duty Officer, Supplier, Volunteer. Every new endpoint is listed in `ENDPOINTS` in [app/access.py](../app/access.py) with the roles allowed, and the server refuses everything else with 403 before running any handler. Automation endpoints are officer-only. Code-flow endpoints are role-specific (a volunteer cannot call a supplier step and the reverse) and ownership-checked (own deliveries and own collection points only). There is no way to create an officer through any of this. A test calls the automation endpoints as a supplier and as a volunteer and expects 403.

**Authentication and sessions.** Unchanged. Sessions, CSRF tokens, origin checks, lockout and password rules are the Phase 5.5A ones. The automation never reads a password and never writes one to the audit trail or a log.

**Atomicity.** Anything that must happen exactly once is a single conditional SQL update in a transaction that takes the write lock first (`BEGIN IMMEDIATE`): spending an enrolment code, spending a delivery code, publishing a held count, claiming a one-time code for the duration of a request (a claim left by a request that died is released after 60 seconds), recording an evaluation with its audit event. The board commands keep their conditional-write claims. Tests run simultaneous requests against enrolment codes, held-count approval, dispatch runs, pickup claims and delivery codes and check for exactly one winner.

**Idempotency and replay.** A repeated code with the same details returns the original answer and changes nothing; with different details it is refused. Board commands carry fixed ids, so a retried request is a no-op on the ledger.

**Brute force.** Five wrong attempts lock a delivery code or a contact code. Contact-code requests are limited to five an hour per account and to 30 attempts per address in the public verification endpoint, with the same answer for an unknown email and a wrong code.

**Fail closed.** If the rules raise an exception the record keeps its previous state (a pending account stays pending), the error is audited and counted, and an officer sees it. If the board refuses an automatic verification the request goes back to an officer rather than staying half-approved. A held stock count is not applied until an officer approves it.

**Least surprise for officers.** Every automatic decision lists every rule and its outcome, and shows the next action. Reviewing, overriding and revoking each require a reason of at least five characters and, for approvals, an attestation; the officer's code, the reason and the time are stored with the decision. An override never deletes the original evaluation, and the history shows both.

**Revocation.** An automatic supplier or volunteer approval is revoked by suspending the account (sessions end at the next request). An automatic request verification is revoked by sending the requirement back for reconfirmation. A published count is revoked by restoring the figure the board held before it. A recorded delivery event is **not** rewritten: the ledger is append-only and an officer corrects it with the existing delivery commands.

**Audit.** The `audit` table has database triggers that abort `UPDATE` and `DELETE`, so entries can only be added. (Only the demonstration store can be wiped, and it needs the code path that the demo builder uses.) Entries record the actor, the action, the record and the evaluation. They never contain a password, a one-time code or a session token. Enrolment codes are stored only as a hash and are shown to the officer once.

**Privacy.** Volunteers appear to officers by code only, never by phone or email. Volunteer coordinates are not exposed publicly and no location history is stored; the dispatch run uses the planner's existing snapshot and keeps nothing. Citizen-report locating uses a built-in locality table, not an external geocoder. Public tracking pages show status and, for a shelter, its own receipt code; they do not show other people's data, officers, urgency levels or volunteers.

**No outside effects.** No email, SMS or push message is sent by any of this. Notifications are the Duty Officer's existing in-app list. The contact-verification seam has no provider in Live; in Demo it is a simulated outbox that shows the code on screen and says nothing was sent. The AI advisory module is optional, defaults to fixed keyword rules (no model, no network, no cost), is never read by a rule, and is labelled advisory.

**Live and Demo separation.** `approvals.sqlite` sits beside the auth database in use (the project folder for a Live run, the demo folder for Demo Mode). Demo rows carry `simulated = 1` and the screens label them SIMULATED. The scenario endpoint refuses outside Demo Mode. Demo accounts never authenticate against a Live database because the databases are separate files. Tests check that a Live installation has no simulated outbox, that its evaluations are never flagged simulated, and that the scenarios refuse to run there.

## Switches

| Switch | Effect |
|---|---|
| `WARMLINK_AUTOMATION=off` | Master kill switch. Every rule family and dispatch off, delivery verification optional: the Phase 5B.1 behaviour |
| Settings card, per family | Turns one family of rules off for this installation |
| `WARMLINK_AUTO_DISPATCH` | `off`, `recommend` (Live default) or `post` (Demo default) |
| `WARMLINK_CONTACT_PROVIDER` | Only `none` exists in this release |
| `WARMLINK_AI_PROVIDER` | `none` (default, keyword rules) or `bedrock` (declared, reports unavailable, falls back) |

## Known gaps

* No contact-verification provider exists, so Live volunteers are approved by an officer.
* There is no QR code, only the six-digit code.
* Shelters have no accounts. The officer-issued link is their authorised channel; a lost or forwarded link can be used by whoever holds it until it expires or is used once, which is why links are single-use, expire and are bound to one shelter code.
* A collection point without a supplier account cannot take part in the code handover; an officer confirms it.
* The rules are policy thresholds chosen for this release and have not been tuned against real operational data.
