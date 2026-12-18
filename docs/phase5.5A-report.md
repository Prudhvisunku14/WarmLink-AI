# Phase 5.5A report: authentication, role-based access and separate dashboards

Team BOOMERS · AWS Winter Hacks 2026 · 17 December 2026

Scope kept: nothing was deployed, nothing was pushed, no AWS resource was created and Phase 5 was not started. All local instructions use port **8080** (port 8765 belongs to another application on the development machine and was not touched).

Related: [authentication](authentication.md) · [role permissions](role-permissions.md) · [user registration](user-registration.md) · [architecture](architecture.md) · [API contracts](api-contracts.md)

## 1. What was built

| Area | Result |
|---|---|
| Workspace selector | Removed. The role comes from the signed-in account, decided by the server. Exactly three roles: Duty Officer, Supplier, Volunteer |
| Landing page | Responsive and accessible. Logo, mission statement, live public Delhi shelter summary and weather with a freshness chip for each source, how it works (four steps), three role cards with the specified wording, log in and register. No statistics, testimonials or operational records are invented (a browser check scans the page for such wording). The no-public-data state is coded to say *Unavailable* but was not exercised in the final browser run, which used live data |
| Authentication | Local provider behind an `AuthProvider` interface. Login, registration, logout. scrypt password hashing with a per-password salt. Server-side sessions. HttpOnly, SameSite=Strict cookie. Idle (30 min) and absolute (12 h) expiry. CSRF token on every state-changing request plus Origin and content-type checks. Login and registration rate limits. Approval status (pending, active, rejected, suspended). Suspension ends sessions immediately. No default accounts, no hard-coded credentials, nothing in `localStorage` |
| First Duty Officer | Interactive CLI `manage.py create-officer` (hidden password prompt, refuses pipes and password arguments) |
| Duty Officer dashboard | 16 screens as specified. Every earlier officer capability is preserved. New: Supplier Management, Approval Requests (supplier decisions, officer invitations, records without an owner, verification checks, audit trail), Volunteer Management accounts panel, change password |
| Supplier dashboard | 10 screens as specified. Registration needs organisation name, type, code, collection area, email and password, then a Duty Officer approves. Backend-enforced inventory ownership |
| Volunteer dashboard | 9 screens as specified. Self-registration. The Phase 3 atomic claim is unchanged. Collection point name, organisation and place are hidden until a claim succeeds |
| RBAC | Role checks on every endpoint: 401 without a session, 403 when not allowed. Restricted roles receive allowlisted views, never the officer board. Permission matrix in [role permissions](role-permissions.md) |
| UI | Distinct dashboards, collapsible sidebar, profile menu with sign-out, notification centre fed by real events, status badges, skeleton loading, accessible forms with inline errors and focus management, empty states, confirmation dialogs, responsive down to 390 px. Palette: deep navy, warm orange, white and light grey, green for confirmed, red for urgent. No heavy gradients; reduced-motion respected. Navigation only lists what the role may use |
| Database safety | Accounts live in a new, separate `auth.sqlite`. The board schema and public records are unchanged. `live-counts.sqlite` was never opened, inspected, migrated or modified. No existing record was assigned to any account |

## 2. Files

**Created**

* Backend: `app/auth.py`, `app/access.py`, `manage.py`
* Frontend: `web/auth.js`, `web/site.js`, `web/roles.js`, `web/portal/ui.js`, `web/portal/supplier.js`, `web/portal/volunteer.js`, `web/views/approvals.js`, `web/views/suppliers.js`, `web/views/pickups.js`, `web/views/optimisation.js`, `web/views/backups.js`, `web/views/imports.js`, `web/views/readiness-page.js`
* Rewritten from scratch: `web/app.js` (role-aware shell), `web/views/settings.js`
* Tests and tools: `tests/authhelp.py`, `tests/test_phase55a.py`, `tools/bc_common.py`, `tools/browser_auth.py`, `tools/capture_audit.py`
* Docs: `docs/authentication.md`, `docs/role-permissions.md`, `docs/user-registration.md`, this report
* Deliverables: `UI_Audit_Screenshots/` (27 PNG files and a testing-only note), `UI_Audit.zip`

**Modified**

* `run.py` (rewritten around sessions and role checks; default port 8080), `app/service.py` (`secure_execute`, `secure_board`; `execute()` itself is unchanged)
* `web/index.html`, `web/style.css`, `web/api.js`, `web/store.js`, `web/forms.js`, `web/fields.js`, `web/workflows.js`, `web/views/command.js`, `web/views/deliveries.js`, `web/views/delivery-ui.js`, `web/views/backup.js`, `web/views/readiness.js`, `web/views/volunteers.js`
* `tools/browser_check.py`
* `tests/test_public.py`, `tests/test_phase2.py`, `tests/test_phase4.py` (see section 6)
* `README.md`, `docs/architecture.md`, `docs/api-contracts.md`

Allocation, claim, invariant, optimiser and importer logic (`app/plan.py`, `app/invariants.py`, `app/optimise.py`, `app/importer.py`, `app/operations.py`, `app/feeds.py`, `app/monitoring.py`) was not changed.

## 3. Database changes

* **New file `auth.sqlite`** (`--auth-db PATH` to move it; gitignored by `*.sqlite*`). It is created on first use, which is the first run of `manage.py create-officer` or `run.py`. Tables: `accounts` (email, role, status, scrypt hash, display name, code, profile), `sessions` (SHA-256 of the token, CSRF token, times), `attempts` (rate limiting), `invitations` (hashed token), `owners` (which account owns which collection point or volunteer code), `audit` (security events, no secrets), `verifications` (officer verification checks).
* **Operational board: no schema change.** `live-counts.sqlite` was not opened. No migration is needed or provided.
* **Emails** exist only in `auth.sqlite`, as login identifiers, shown masked to officers. No phone numbers or addresses are collected.
* **Nothing was seeded.** A fresh install has zero accounts.

## 4. Authentication architecture

```
browser ── HTTP, cookie wl_session (HttpOnly, SameSite=Strict) ──► run.py
   │                                   │  1. Host and Origin checks
   │  CSRF token (memory only,         │  2. auth.identify(cookie) → Identity(role, status, code)   [auth.sqlite]
   │  header X-CSRF-Token)             │  3. CSRF check on POST
   │                                   │  4. access.ENDPOINTS → 401 / 403
   │                                   │  5. access.authorise(): action allowlist, ownership, stamped code
   │                                   ▼
   │                          service.execute()  (unchanged)  ──► board     [live-counts.sqlite or DynamoDB]
   ◄── role-scoped JSON: officer board │ supplier view │ volunteer view (allowlists)
```

* The `Identity` is re-read from `auth.sqlite` on every request, so a suspension or rejection takes effect on the next call.
* A session token is 32 random bytes in the cookie; only its SHA-256 is stored. Logout and password change delete sessions server-side.
* Details: [authentication](authentication.md).

## 5. Permission matrix (summary)

| | Public | Duty Officer | Supplier | Volunteer |
|---|---|---|---|---|
| Landing page, `GET /api/public`, login, register | yes | n/a | n/a | n/a |
| Own session, password, profile | no (401) | yes | yes | yes |
| Full board and derived operations | no | yes | no | no |
| Own collection points, stock, pickups, handovers | no | all | own only | no |
| Eligible pickups, own deliveries | no | all | no | own only |
| Analysis, imports, account approvals, invitations, linking, audit | no | yes | 403 | 403 |

Full endpoint and command matrix, visibility rules and ownership rules: [role permissions](role-permissions.md).

## 6. Test results (actual)

Run on this machine, Python 3.12, using temporary storage only.

| Suite | Result |
|---|---|
| Full unit suite, `py -3.12 -B -X utf8 -m unittest discover -s tests` | **Ran 225 tests, OK, 19 skipped** (previous baseline: 158 run, 18 skipped) |
| of which new Phase 5.5A tests (`tests/test_phase55a.py`) | 67 tests: 66 pass, 1 skipped (pending business) |
| Opt-in live sources, `WARMLINK_LIVE=1 ... tests.test_sources_live` | **2 of 2 pass** against the real DUSIB report (382 shelters, latest night 16 Dec 2026, 245 reporting) and Open-Meteo |
| Headless browser suite, `py -3.12 -X utf8 tools\browser_check.py` | **298 passed, 0 failed** (previous baseline 141) at 390, 768, 1024 and 1440 px; no JavaScript errors or exceptions |
| Audit capture, `tools\capture_audit.py --public live` | 27 screenshots, no problems (every screen rendered, no horizontal overflow, no unexpected request) |

The 19 skipped tests are exactly these, and none is reported as passed:

* **16 pending business tests** that need authorised operational records: two in `test_phase2` (replay and duplicate submission), eleven Phase 3 scenarios (B, C, G, I, J, K, L, M, N, O, P), Phase 4 scenario S, the Phase 4.5 authorised import, and the new Phase 5.5A end-to-end supplier to volunteer flow. They stay pending until authorised records exist. No fixture was turned into a populated demonstration.
* **1 opt-in browser wrapper** (`WARMLINK_BROWSER=1`; the browser suite was run directly instead, as shown above).
* **2 opt-in live-source tests** (run separately with `WARMLINK_LIVE=1`, as shown above).

What the new tests and browser checks cover, per the phase brief:

* Registration for supplier, volunteer and (by invitation) officer; login and logout; invalid credentials returning one uniform message; session expiry (idle and absolute, with a controlled clock); supplier pending, approved and rejected states; suspension ending live sessions.
* Officer restrictions and safeguards (cannot suspend self or the last active officer; invitations are single use and expire).
* Ownership: a supplier cannot read or write another supplier's collection point; an existing unlinked record cannot be taken over; a volunteer cannot act for another code or on someone else's delivery.
* Direct API enforcement: every protected endpoint returns 401 without a session; each role gets 403 on endpoints outside its role; a permission-matrix test asserts that every `/api` endpoint named in `run.py` is covered by `access.ENDPOINTS` and that analysis, import and officer endpoints are officer-only.
* Privilege escalation: registration cannot choose the officer role or status; `role`, `account`, `owner` and `by` in command bodies are stripped or overwritten; the profile endpoint ignores `role` and `status`.
* Cross-account access, CSRF (missing, wrong, forged cookie, cross-origin, wrong content type), login brute force and registration rate limits, no token in browser storage, the workspace selector being gone.
* Existing invariants, the atomic claim (6 writers on one revision, one commit and five refused), optimisation staying read-only, and the live public data integration continue to pass in the full suite.
* In the browser: public site, three role dashboards, every navigation item for each role at four viewport widths with no horizontal overflow, role-specific navigation, Access denied screens, the mobile drawer, collapse, notification centre, session end and suspension through the real UI.

**Intentional changes to older tests** (they described the unauthenticated behaviour that this phase replaces; none was weakened to hide a failure):

* `tests/test_public.py` `HttpSmoke` and `tests/test_phase2.py` `HttpFailures` now sign in first through `tests/authhelp.py`, and assert 401 for unauthenticated `/api` and 403 for a missing or foreign Origin once signed in. The final post-guard check expects 409 `unconfirmed` instead of 400, because the acting code now comes from the session.
* `tests/test_phase2.py` `NavigationWiring` reads the new `web/roles.js` and portal navigation (16, 10 and 9 items) instead of `data-route` attributes in `index.html`, and its fixed-number scan now includes `web/portal`.
* `tests/test_phase4.py` checks the analysis route in `access.py` and `run.py`, where it now lives.

Test identities: the browser suite and `tools/capture_audit.py` create a Duty Officer, a Supplier and a Volunteer **only in a temporary authentication database** (labelled `...-check` or `Audit ...`, with `.invalid` addresses), deleted at the end of the run. They hold no operational records, and the browser suite sends no operational write command.

## 7. Security limitations

<a id="security-limitations"></a>

These are real and are not hidden by the interface:

1. **Local HTTP.** The server speaks plain HTTP on 127.0.0.1. Cookies are `Secure` only with `--secure-cookies`, and TLS is not terminated by the app. Passwords and cookies cross the network unencrypted if this is ever exposed without HTTPS in front of it.
2. **No multi-factor authentication, no email verification, no emailed password reset.** An email address is not proven to belong to the registrant. Password recovery is a Duty Officer suspending and reactivating an account or the operator running `manage.py reset-password`.
3. **Rate limiting can be abused.** Five wrong passwords for one email lock that email for the rest of the 15-minute window, so a third party can keep a known email locked out. The per-IP limit uses the connecting address, so behind a reverse proxy every user shares one address unless forwarded addresses are added.
4. **scrypt through Python's standard library, not Argon2 or bcrypt.** Parameters (n=2^14, r=8, p=1) are stored in each hash, but the cost is below current OWASP guidance and there is no automatic re-hash at sign-in yet. Raising the cost also needs a higher `maxmem`.
5. **The CSRF token is held in page memory.** A reload fetches it again from `/api/auth/me`. Any script injected into the page could read it, which is why the CSP is strict (`default-src 'self'`) and no inline script is allowed.
6. **A registration reveals a collision.** The message is the same for an email or a code that is taken, but a duplicate still tells a registrant that the details cannot be used.
7. **Supplier approval is a judgement by a Duty Officer.** The approval screen shows what the applicant typed. There is no independent check that an organisation exists.
8. **Cloud relay is officer-only.** With `--cloud`, supplier and volunteer accounts and the officer account tools return 501. Accounts are stored locally, so a Lambda deployment would need its own auth store (see section 10).
9. **No account lockout notification, no session list, no "sign out everywhere" button.** Password change and suspension do end other sessions.
10. **Not exercised against real operations.** Supplier and volunteer flows with real stock, claims and deliveries are untested because no authorised records exist. The atomic claim is verified at the storage and protocol level.
11. **Not penetration-tested.** The checks above are automated tests written by the same team that built the feature.
12. **`live-counts.sqlite` was left untouched.** Its origin is unknown, so it has not been opened by any test, tool or screenshot. If it holds operational records, they are not linked to any account, so only a Duty Officer can see them, and an explicit link is needed before a supplier or volunteer can.

## 8. Screenshots

Folder `UI_Audit_Screenshots/` (also `UI_Audit.zip`, 28 entries including the testing-only note). Files are named `<device>-<number>-<screen>.png`; desktop is 1440 px wide, mobile is 390 px.

| Screen | Desktop | Mobile |
|---|---|---|
| Landing page | `desktop-01-landing` | `mobile-01-landing` |
| Duty Officer login | `desktop-02-duty-officer-login` | `mobile-02-duty-officer-login` |
| Supplier registration | `desktop-03-supplier-registration` | `mobile-03-supplier-registration` |
| Volunteer registration | `desktop-04-volunteer-registration` | `mobile-04-volunteer-registration` |
| Access denied, signed out | `desktop-05-access-denied-signed-out` | `mobile-05-access-denied-signed-out` |
| Duty Officer dashboard | `desktop-06-duty-officer-dashboard` | `mobile-06-duty-officer-dashboard` |
| Live shelter intelligence | `desktop-07-shelter-intelligence` | `mobile-07-shelter-intelligence` |
| Optimisation panel | `desktop-08-optimisation-panel` | `mobile-08-optimisation-panel` |
| Access denied, signed in (officer on a supplier-only page) | `desktop-09-access-denied-duty-officer` | `mobile-09-access-denied-duty-officer` |
| Supplier dashboard | `desktop-10-supplier-dashboard` | `mobile-11-supplier-dashboard` |
| Access denied, signed in (supplier on an officer page) | `desktop-11-access-denied-supplier` | `mobile-12-access-denied-supplier` |
| Volunteer dashboard | `desktop-12-volunteer-dashboard` | `mobile-14-volunteer-dashboard` |
| Mobile navigation (officer, supplier, volunteer) | n/a | `mobile-10-…`, `mobile-13-…`, `mobile-15-…` |

What they show: the **real** DUSIB shelter report and Open-Meteo forecast fetched while the screenshots were taken (both chips read *Live public*), and **genuine empty operational states**: the temporary board has no collection points, requests, pickups, volunteers or deliveries, so the optimisation panel reads *Awaiting verified records* and the dashboards read *Not counted yet* or *None*. The three signed-in identities are test-only and temporary. The folder carries a `README-TESTING-ONLY.txt` saying so. No populated operational screenshot was made. Regenerate with `py -3.12 -X utf8 -B tools\capture_audit.py --public live` (or `--public fixtures` to use the recorded real responses in `tests/fixtures` without network access).

## 9. How to run it (port 8080)

```powershell
# once: create the first Duty Officer (hidden password prompt)
py -3.12 manage.py create-officer

# start (opens http://127.0.0.1:8080/)
py -3.12 run.py --port 8080 --open

# optional: another accounts file, or HTTPS behind a proxy
py -3.12 run.py --port 8080 --auth-db C:\path\to\auth.sqlite --secure-cookies

# other account commands
py -3.12 manage.py list-accounts
py -3.12 manage.py reset-password

# tests and checks
py -3.12 -B -X utf8 -m unittest discover -s tests
py -3.12 -X utf8 tools\browser_check.py
py -3.12 -X utf8 -B tools\capture_audit.py --public live
```

**Registration steps** (full detail in [user registration](user-registration.md)):

* **Duty Officer**: the first with `manage.py create-officer`. Others are invited: *Approval Requests → Create invitation*, send the single-use link (valid 72 hours), the colleague registers with it.
* **Supplier**: landing page → Supplier → Register (organisation name, type, code, collection area, email, password) → wait for a Duty Officer to approve under *Approval Requests* → log in → *Add Blanket Stock* records the first physical count, which also claims that collection point for the account.
* **Volunteer**: landing page → Volunteer → Register (name or code, service area, vehicle, capacity, usual availability, email, password) → log in at once → *My Availability* → *Available Pickups*.

## 10. AWS Cognito migration readiness

Ready:

* Identity is isolated behind `AuthProvider` (`login`, `identify`, `logout`, `register`). A Cognito provider would implement them: `login` through the hosted UI or `InitiateAuth`, `identify` by verifying the JWT (signature, issuer, audience, expiry) and mapping `cognito:groups` to `duty_officer`, `supplier` or `volunteer`, `register` through sign-up with the existing pending-approval step, `logout` by revoking the refresh token.
* Everything downstream consumes only the `Identity` (id, role, status, code, display name, profile). `app/access.py`, the role views, `secure_execute` and the frontend do not read passwords, hashes or cookies, so they need no change.
* Ownership, verification checks, invitations and the audit trail are application data, deliberately kept outside the identity provider, so they carry over.
* The browser never holds an identity token, so moving to Cognito cookies or a backend-for-frontend exchange does not change the frontend.

Not ready, and to be done in the AWS phase:

* `run.py` also calls local-provider methods that are not in the interface: `set_status` (approve, reject, suspend), `change_password`, `update_profile`, `create_invitation`, `owned`, `claim`. Each would map to Cognito admin APIs (enable, disable, group changes) or stay local.
* No Cognito user pool, app client or groups exist. Nothing AWS was created.
* A Lambda or API Gateway deployment needs a store for ownership and audit (DynamoDB), a session or token verification path, and a decision on whether `--cloud` serves supplier and volunteer roles. Today it returns 501 for them.
* Existing local accounts would need an import or a first-sign-in migration (scrypt hashes cannot be imported into Cognito), and the first Duty Officer would be created through the pool instead of `manage.py`.
