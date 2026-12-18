# Phase 5.5B report: Demand Intelligence, Blanket Requests, Citizen Reporting and Verification

17 December 2026 · Team BOOMERS · local only. Nothing deployed, pushed or created in AWS; no messages sent; no paid API configured.

## 1. Features implemented

* **Landing page**: new section "Need blankets or know someone who does?" with **Request Blankets** and **Report Someone in Need** cards (also in the header and the mobile menu). The three role cards and the redesign are unchanged.
* **Request Blankets** (`#request`, no account): organisation type, searchable DUSIB shelter (from the real stored report, no hard-coded shelters), manual organisations marked unverified, sections A/B/C, server and browser validation, unique reference, private tracking code, "awaiting verification, no guarantee" message.
* **Tracking** (`#track`): reference plus private code; derived status (Submitted … Fulfilled); no officer notes, contacts or volunteer identities.
* **Report Someone in Need** (`#report`): unverified lead; optional follow-up contact with consent; optional browser location only after a button press, with a typed-area fallback; no photos, names or IDs; "not an emergency service" notice.
* **Shelter verification links**: officer-issued, one shelter, 256-bit token (hash stored), 1–336 h expiry, revocable, single use, copy-link button; nothing is sent.
* **Demand Management** officer group: Demand Overview (ten metrics, pipeline, two explainable priority lists), Incoming Requests, Citizen Reports, Verification Queue (with full verification workspace), Verified Requirements, Demand Map.
* **Verification workflow** with server-enforced transitions, attempts, adjustment with reason, validity, reject, duplicate/keep-separate, reconfirm, expire; verification writes the board requirement idempotently.
* **Duplicate detection** (flags only), **fulfilment tracking** derived from the ledger, **in-app notifications** for officer, supplier and volunteer.
* **UI fixes**: 390 px readiness checklist (buttons below descriptions); `#collection` titled "Collection Points"; outdated nav wording; Shelter Requirements banner pointing at Demand Management; 1024 px table overflow fixed; compare and map tables no longer hidden on small screens.

## 2. Files

**Created**: `app/demand.py`, `app/prioritise.py`, `web/public-forms.js`, `web/views/{demand-core,demand,incoming,reports,queue,verified,demandmap}.js`, `tests/test_phase55b.py`, `tools/browser_demand.py`, `tools/capture_v3.py`, `docs/{demand-intelligence,request-verification,citizen-reporting,demand-prioritisation,location-and-privacy,phase5.5B-report}.md`, `UI_Audit_V3_Screenshots/` (46 PNG + README), `UI_Audit_V3.zip`.

**Modified**: `run.py`, `app/access.py`, `web/{site,roles,app}.js`, `web/index.html`, `web/style.css`, `web/forms.js`, `web/views/{collection,requests}.js`, `tests/{authhelp,test_phase2}.py`, `tools/{browser_check,browser_auth,capture_audit}.py`, `README.md`, `docs/{architecture,database-schema,api-contracts,role-permissions,ui-redesign-report}.md`.

## 3. Database schema changes

A **new separate file** `demand.sqlite` (`--demand-db`): tables `meta, requests, reports, contacts, events, invites, dups, coords, limits`. The board document and `auth.sqlite` are unchanged; no migration. See [database schema](database-schema.md). `live-counts.sqlite` and `auth.sqlite` were never opened, modified or migrated; every test and tool uses temporary files.

## 4. API endpoints

Public (no session, same-origin POST): `/api/public/request`, `report`, `track`, `invite`, `invite/submit`. Duty Officer: `GET /api/demand/{summary,requests,request,reports,priority,map}`, `POST /api/demand/{act,contact,report,invite,invite/revoke,coords,coords/remove}`. Details in [API contracts](api-contracts.md).

## 5. Submission and verification workflow

Public form → `pending` request + private contact + tracking hash → officer `start` → attempts recorded → `verify` (method, attestation, quantity, validity, reason if adjusted) → board `request` command `dv-<ref>-<n>` → derived fulfilment. See [request verification](request-verification.md).

## 6. Prioritisation

Two rule-based, explainable lists with documented weights (potential need for calls; verified demand for allocation). Not validated and not machine learning; correlated indicators are not double counted; citywide weather is context only; missing public data never lowers a verified request. See [demand prioritisation](demand-prioritisation.md).

## 7. Duplicate detection

Same DUSIB code, normalised name and area, overlapping delivery windows, text similarity, existing outstanding requirement, and proximity when both have verified coordinates. Exact retries are idempotent; near matches are flagged with reasons; officers compare, link or keep separate with a reason; originals are preserved.

## 8. Security and privacy

Server validation, same-origin POST, 6 KB limit, honeypot, minimum fill time, per-address and daily limits, generic public errors, hashed tracking and invite tokens, contact data in a separate table shown only to officers with an audited reveal, retention purge (30/60 and 30/180 days), nothing in browser storage, no tokens in logs, officer-only endpoints in the role map. See [location and privacy](location-and-privacy.md).

## 9. Optimiser integration

Only verified requirements exist on the board's `sites`, so pending, rejected, duplicate and expired requests cannot be assigned. Quantities are absolute, so re-verification never double counts, and reservations, trips and receipts are preserved. The proven-optimal versus feasible labelling is untouched.

## 10. Test results (actual)

| Suite | Result |
|---|---|
| Unit and integration (`unittest`, 9 modules) | **284 run, 264 passed, 0 failed, 20 skipped** (baseline 225 run: 206 passed, 19 skipped). New: 59 tests in `tests/test_phase55b.py` (58 passed, 1 skipped) |
| Browser (headless Chrome, 5 viewports 390/768/1024/1440/1920) | **469 checks passed, 0 failed** (baseline 331). Final run after the last change; one earlier run failed once on a sign-in timing check (below) |

The 20 skipped tests are the real-business tests that need authorised operational records. They stay **PENDING** and are not counted as passed. The new skipped test is the end-to-end allocation of a verified request to real supplier stock and real volunteers.

**Bugs found by the new tests or checks and fixed**: the board rejected the verification reason when a request reference contained seven or more consecutive digits (it looked like a phone number); the request and queue tables overflowed horizontally at 1024 px; the comparison and map tables were hidden below 760 px; the sticky header was painted mid-page in full-page captures.

**Intermittent browser failures (investigation)**: (a) the earlier volunteer-availability failure did not recur in 7 full browser runs after the Phase 5.5B changes. Its root cause is **not confirmed**. The only place the form can silently fail to open is `openForm()` returning false when the board status is not "ok". The check now records the toast, connection state and open dialogs if it ever fails, instead of waiting longer. (b) A sign-in check failed once because it read the error message after a fixed 0.8 s sleep while the form clears the message and the server deliberately hashes a password even for unknown emails; it now waits for the reply. No timeout was raised.

## 11. Screenshots

`UI_Audit_V3_Screenshots/` (46 PNG + README) and `UI_Audit_V3.zip`: landing, request and report cards, Request Blankets portal, shelter selection and selected, citizen report form, request tracking, officer dashboard, Demand Overview, Incoming Requests, Citizen Reports, Verification Queue, Verified Requirements, Demand Map, allocation optimisation, backup recommendations, supplier and volunteer dashboards, mobile navigation (officer, supplier, volunteer). Real public DUSIB and Open-Meteo data; genuine empty operational states; public forms photographed but never submitted; no tokens or contact details.

## 12. Real-data dependencies still outstanding

Real requests, citizen reports, verified shelter coordinates, supplier stock, volunteers and deliveries do not exist yet, and nothing here invents them. The demand map is empty until officers verify coordinates. The 20 pending business tests need authorised records. Shelters need a way to receive their verification links (an officer shares them by hand).

## 13. Known limitations

* `demand.sqlite` is not encrypted at rest; contact details are in a plain table (mitigation: `official_channel`, separate table, audited reveal).
* Local rate limits stop casual abuse only. Public launch stays disabled until HTTPS, a firewall or equivalent, abuse monitoring and an approved data-protection notice exist.
* Links on `127.0.0.1` cannot be opened by shelters.
* The map is a self-contained SVG without a base map (Leaflet/OSM evaluated, not adopted; see [location and privacy](location-and-privacy.md)).
* Priority weights are judgement values, not calibrated.
* JavaScript is verified only in the browser suite; Node is not installed.
* The earlier volunteer-availability flake is unexplained (see item 10).

## 14. Local startup

```powershell
py -3.12 manage.py create-officer      # once
py -3.12 run.py --port 8080 --open
py -3.12 -X utf8 -B -m unittest tests.test_public tests.test_live tests.test_sources_live tests.test_phase2 tests.test_phase3 tests.test_phase4 tests.test_phase45 tests.test_phase55a tests.test_phase55b
py -3.12 -X utf8 -B tools\browser_check.py
py -3.12 -X utf8 -B tools\capture_v3.py --public live
```

## 15. AWS readiness

`DemandStore` is the storage interface; a DynamoDB implementation needs one table or key family per entity (see the schema doc), with the hash-keyed lookups (`sub_hash`, `tok_hash`) as global secondary indexes and encryption for `contacts`. Retention maps to TTL. Public endpoints map to API Gateway plus Lambda behind a firewall. `--cloud` mode currently answers 501 for demand endpoints. No AWS resource was created and Phase 5 integration was not begun.
