# Authentication and sessions (Phase 5.5A)

WarmLink AI has three authenticated roles: **Duty Officer**, **Supplier** and **Volunteer**. A role is a property of an account stored on the server. Nothing the browser sends (a URL, a request body, a header, `localStorage`, a form field) can select or change it. Everything protected needs a signed-in account.

Public, unauthenticated: the static site (landing page, sign-in and registration pages), `GET /api/public` (DUSIB shelter summary and weather, public data only), `POST /api/auth/login` and `POST /api/auth/register`.

## Where the data lives

| Store | File | Holds |
|---|---|---|
| Authentication | `auth.sqlite` (default beside `run.py`; `--auth-db PATH`) | accounts, password hashes, sessions, login attempts, invitations, record ownership, account audit trail, officer verifications |
| Operational board | unchanged (`live-counts.sqlite` by default, or `--db`, DynamoDB, Lambda) | counts, requests, pickups, deliveries, history. **No schema change.** |
| Public data | unchanged, inside the board store's public tables | DUSIB and Open-Meteo records |

Accounts never enter the operational board, and the board is not changed by registering or signing in. Ownership (which supplier owns which collection point, which volunteer account owns which code) is a mapping stored in `auth.sqlite`. `*.sqlite*` is git-ignored.

The existing `live-counts.sqlite` was not opened, read, modified, migrated or deleted while building or testing this phase. All tests use temporary files.

## Architecture

```text
browser ──cookie wl_session (HttpOnly, SameSite=Strict)──► run.py
                                                            │ identify(cookie) ─► Identity(id, role, status, code, profile, csrf)
                                                            ▼
                                       access.py: ENDPOINTS permission map, COMMANDS per role,
                                                  authorise() ownership checks, supplier_view / volunteer_view
                                                            ▼
                                       service.secure_execute() ─► execute()  (unchanged Phase 3 command path)
```

* `app/auth.py` is the identity layer. `AuthProvider` is an abstract interface (`login`, `identify`, `logout`, `register`); `LocalAuthProvider` implements it on SQLite. The rest of the application consumes only the `Identity` dataclass.
* `app/access.py` decides what an `Identity` may do and what it may see. It has no knowledge of how the identity was established.
* `app/service.py` adds `secure_execute` and `secure_board`: authorise, run the existing command path, then build a role-scoped response.
* `run.py` enforces, in this order: host check, session lookup (401), same-origin and JSON content type for every POST, CSRF token (403), endpoint permission (403), body size limit, then the handler.

## Passwords

* Hashed with **scrypt** (`hashlib.scrypt`, RFC 7914) from the Python standard library: N=2^14, r=8, p=1, 32-byte key, 16-byte random salt per password. Stored as `scrypt$n$r$p$salt$hash`.
* Why not bcrypt or Argon2: they need a third-party package. scrypt is memory-hard, ships with Python 3.12 and OpenSSL (maintained with the interpreter), and avoids adding a dependency to a project that is standard-library only. The stored format names its parameters, so a migration to Argon2 or Cognito is a per-account re-hash at next sign-in.
* Comparison is constant time (`hmac.compare_digest`). An unknown email costs the same time as a known one (a dummy hash is verified).
* Policy: 10 to 128 characters, not on a short list of common passwords, not equal to the email address, at least four distinct characters.
* Plaintext passwords are never stored, logged, returned, or placed in the audit trail. The CLI never accepts one as an argument or from a pipe.

## Sessions

* After a correct password the server creates a random 32-byte session token and a random CSRF token. Only the **SHA-256 of the session token** is stored.
* The token is sent as cookie `wl_session` with `HttpOnly`, `SameSite=Strict`, `Path=/`, and `Secure` when the server is started with `--secure-cookies` (use that behind HTTPS). It is never in JSON, never in `localStorage` or `sessionStorage`, and unreadable to JavaScript.
* **Idle timeout 30 minutes** (each request renews it) and **absolute lifetime 12 hours**. Expired sessions are deleted when seen and on every sign-in.
* The account row is re-read on **every request**. Suspending or rejecting an account deletes its sessions, so the very next request from the browser is a 401. Changing a password ends the account's other sessions.
* Logout deletes the server-side session and clears the cookie. The browser then forgets the previous account's data.
* The CSRF token is returned in the JSON of sign-in and `GET /api/auth/me`. The page keeps it **in memory only** and sends it as `X-CSRF-Token` on every POST. It is not persisted, so a reload fetches it again from `/api/auth/me` using the cookie.

## CSRF and cross-origin protection

Every authenticated POST must carry (1) `Origin` equal to the server's own address, (2) `Content-Type: application/json`, and (3) the per-session `X-CSRF-Token`. A missing session is 401. A foreign origin or a non-JSON body is 403. A missing or wrong CSRF token is 403 with reason `csrf`. `SameSite=Strict` stops the cookie being sent from other sites at all; the other checks are defence in depth. The `Host` header must be the local address (DNS-rebinding guard, unchanged). The content security policy is unchanged and strict (`default-src 'self'`, no inline script).

## Login rate limiting and account hygiene

* 5 failed attempts per account within 15 minutes, and 20 per client address within 15 minutes, return **429 with `Retry-After`**. Counters are stored in `auth.sqlite`, so they survive a restart. A successful sign-in clears the account's counter.
* Registration is limited per client address (default 10 per 15 minutes).
* The message for a wrong password and for an unknown email is identical (`Email or password is not correct.`). Account status messages (`pending`, `rejected`, `suspended`) are shown only after a **correct** password, so they cannot be used to discover accounts.
* Registration conflicts (a duplicate email or code) give one message that does not say which detail collided.

## Account status

`pending` (supplier waiting for a Duty Officer), `active`, `rejected`, `suspended`. Only `active` accounts can hold a session. Duty Officers decide in **Approval Requests**. Nobody can change their own status, and the last active Duty Officer cannot be suspended or rejected.

## Creating the first Duty Officer

There are no default, demo or hard-coded accounts. The first Duty Officer is created by an administrator at the keyboard:

```powershell
py -3.12 manage.py create-officer
```

It prompts for an email address, a name, an officer code and a password twice (hidden input). It refuses to run when input is not an interactive terminal, so a password cannot be supplied through a pipe, script argument or shell history. Other commands: `py -3.12 manage.py list-accounts` (masked emails, no secrets) and `py -3.12 manage.py reset-password` (prompts; ends the account's sessions). Add `--auth-db PATH` to act on a specific authentication file.

Further Duty Officers are invited by an existing Duty Officer (**Approval Requests → Invite a Duty Officer**): a single-use link valid for 72 hours, stored only as a hash, shown once.

## Provider interface and Cognito

`AuthProvider` isolates how identity is established. A Cognito provider would implement the same four methods: `login` becomes a hosted-UI or `InitiateAuth` exchange, `identify` verifies the Cognito JWT (signature, issuer, audience, expiry) and maps `cognito:groups` to `duty_officer`, `supplier` or `volunteer` and `custom:` claims to the code, `register` becomes a sign-up with the existing pending-approval step, and `logout` revokes the refresh token. `access.py`, the role views and the frontend need no change. See the migration notes in the [Phase 5.5A report](phase5.5A-report.md).

## Security limitations

The honest list is in the [report](phase5.5A-report.md#security-limitations): local HTTP by default, no multi-factor authentication, no email verification or self-service password reset, in-process rate limiting that can lock a legitimate user out for 15 minutes, scrypt rather than Argon2, and the cloud relay is Duty Officer only.

## Phase 5B.1 additions

No change to sessions, passwords, CSRF, rate limiting or ownership. What is new:

| Endpoint | Duty Officer | Supplier | Volunteer |
|---|---|---|---|
| `GET /api/routes/allocation`, `/criticality`, `/backups`, `/journeys`, `/reallocation`, `/traffic`, `/compare`, `/options`, `POST /api/routes/simulate` | yes (read-only) | 403 | 403 |
| `POST /api/routes/reallocation` (approve or reject a proposal) | yes, audited | 403 | 403 |
| `POST /api/routes/traffic` (simulated scenario) | yes, audited, **Demo Mode only** (403 `demo_only` in Live Mode) | 403 | 403 |
| `GET /api/routes/mine` | 403 | 403 | own recommendation only: coarse distance band, no coordinates of other parties |
| `POST /api` action `journey_claim` | no (an officer uses `journey_assign`) | 403 | yes, own code; the server checks eligibility first |
| `POST /api` actions `journey_assign`, `reallocate` | yes (reason required; manual verification needs confirmation and a reason) | 403 | 403 |
| `POST /api` actions `journey_pick`, `journey_cancel` | yes | `journey_pick` only, for a hub they own | own journey only; cancelling needs every stop still reserved (nothing collected) |

New audit actions (visible under **Approval Requests → Recent account activity** to Duty Officers; no coordinates and no secrets are recorded): `traffic_scenario`, `reallocation_approved`, `reallocation_rejected`, `manual_verification` (an officer's confirmation and reason when a journey was assigned over a failed check), `location_denied` (a volunteer or supplier asked for a location that is not theirs).

A volunteer's location update is limited to six per hour (429 `location_rate`, with `Retry-After`). The counter stores a count and a window start, never a position.

Demonstration accounts still exist only in the demonstration folder and never authenticate against the live application.
