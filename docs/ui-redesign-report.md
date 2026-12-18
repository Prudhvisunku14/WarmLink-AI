# UI/UX redesign report

Scope: front-end presentation, navigation and wording. No algorithm, permission, session, database schema, import or business rule was changed. Nothing was deployed, pushed or created in AWS, and Phase 5 was not started.

## 1. UI improvements

- **Design system.** Palette tokens (navy #0F2342, blue #2563EB, orange #F97316, green #16A34A, amber #F59E0B, red #DC2626, background #F6F8FC, cards #FFFFFF, text #0F172A), one type scale, SVG icons only, consistent card/spacing/shadow rules, hover and focus states, skeleton loaders, actionable empty states, and the existing accessible dialog and toast patterns.
- **Landing page.** Two-column hero (branding, headline, short description, *Get Started*, *Explore Live Monitoring*) beside an original inline SVG (collection centre, volunteer, delivery van, shelter, dashed Count → Collect → Deliver route). Sections: navigation, hero, Select your role, Live Delhi monitoring (real DUSIB and Open-Meteo figures only), How WarmLink works, Technology and data sources, footer. Three distinct role cards with the requested wording; the duplicate header Login/Register buttons are gone (one *Log in* link).
- **Login and registration.** Two-column layout with branding and role identity, show/hide password, inline validation, loading and error states, *Back to home*. Supplier form is grouped (Organisation information / Collection information / Account credentials); the volunteer form is grouped (Personal identification / Transportation / Availability preferences / Account credentials) and explains that usual availability is not a confirmed shift. No password-recovery or e-mail-verification controls exist, because the backend has neither.
- **Officer Command Centre.** Action required, six key metrics (each tagged *Live public*, *Verified* or *Awaiting records*), Shelter intelligence (two trend charts, weather, top-5 priority shelters), Distribution overview, Intelligent recommendations, Recent activity (recorded events only, with a next action when empty).
- **Shelter Intelligence.** Search by name or official NS code, filters (priority/reporting, capacity status, type), sort (priority, occupancy, change), "Load N more" pagination (20 at a time), desktop table with *View details*, compact expandable cards on mobile.
- **Optimisation.** One readiness checklist (verified inventory, confirmed requirements, eligible volunteers, valid pickups/routes); each missing item has one action link. Outdated "Collection Centres"/"Volunteer Centre" wording replaced in checklist text and buttons.
- **Data labelling.** On an empty board, "Team-confirmed" is replaced by neutral grey "Awaiting verified records". Colour meaning: green verified/retrieved, blue derived, orange attention, red critical/expired, grey awaiting/unavailable. Every status uses text and an icon as well as colour. Board revision and storage details moved from the header and activity pages to *Sources → Connection details and diagnostics*.

## 2. Files

Created: `tools/capture_v2.py`, `docs/ui-redesign-report.md`, `UI_Audit_V2_Screenshots/`, `UI_Audit_V2.zip`.

Modified (front end): `web/site.js`, `web/app.js`, `web/roles.js`, `web/components.js`, `web/store.js`, `web/util.js`, `web/style.css`, `web/forms.js`, `web/views/command.js`, `web/views/intelligence.js`, `web/views/backup.js`, `web/views/activity.js`, `web/views/sources.js`, `web/views/settings.js`, `web/portal/supplier.js`, `web/portal/volunteer.js`.

Modified (wording only, no logic): `app/monitoring.py`, `app/optimise.py`, `app/operations.py`.

Modified (tests/tools): `tests/test_phase2.py` (navigation wiring), `tools/browser_check.py`, `tools/browser_auth.py`, `tools/capture_audit.py` (parameterised, chunked screenshots).

## 3. Before and after

| Area | Before | After |
|---|---|---|
| Landing | Single column, duplicate login/register buttons | Two-column hero, illustration, role cards, live monitoring, single *Log in* |
| Auth pages | Plain single-column forms | Two-column, grouped fields, inline validation, show password |
| Officer home | Mixed public and operational tiles, backend revision visible | Action-first command centre with source tags |
| Officer nav | Flat list | Seven collapsible groups, active group auto-expands |
| Empty board | Green "Team-confirmed" labels | Neutral "Awaiting verified records" |
| Shelter list | Full list, one filter | Search, three filters, sort, pagination |
| Supplier home | Statistics first | *Add Blanket Stock* first, due handover prioritised |
| Volunteer home | Statistics | *Set Availability* or active delivery with progress |

## 4. Role-specific dashboards

- **Duty Officer:** as in section 1. Action items link only to screens the officer may open.
- **Supplier:** hero card with organisation name, approval status and a large *Add Blanket Stock*; priority banner for a due handover; six metrics (on hand, available, reserved, upcoming collections, pending handovers, completed donations; unknown stays "Not counted yet", never zero); quick actions (add stock, update physical count, view pickup requests, confirm handover, donation history); recent activity. Own records only (server-enforced, unchanged).
- **Volunteer:** one hero card: active delivery with stepper (Assigned, Picked up, In transit, Delivered) and a note that a Duty Officer verifies receipt, else *Set Availability*, else open pickups. Pickup cards show collection area, destination, quantity, pickup window, delivery deadline, capacity fit and *Claim pickup*. Only transitions the backend supports are offered. Private details remain hidden until authorised.

## 5. Navigation

OVERVIEW (Command Centre) · LIVE INTELLIGENCE (Shelter Intelligence, Weather Monitoring) · RESOURCE MANAGEMENT (Shelter Requirements, Supplier Management, Inventory Overview, Volunteer Management) · OPERATIONS (Pickup Coordination, Delivery Tracking, Approval Requests) · OPTIMISATION (Allocation Optimisation, Backup Recommendations) · DATA MANAGEMENT (Operational Data Readiness, CSV and JSON Imports) · ADMINISTRATION (Activity History, Settings). All routes and permissions are unchanged; legacy links still resolve. Supplier and volunteer menus are unchanged in scope.

## 6. Data-quality corrections

- **NS 831 (Subway at AIIMS Safdarjung):** the public report lists capacity 0 with attendance 230. The backend already treated capacity ≤ 0 as unlisted and computed no percentage or division. The source meaning of 0 is not documented, so the value is preserved as published and the UI shows "Capacity requires verification" (table, cards, detail, and a *Capacity status* filter). No capacity was invented, and no percentage is shown.
- Unknown counts remain unknown; recorded-event counts (for example confirmed deliveries) may be zero.

## 7. Performance impact

No new dependencies, no build step, no new network calls. The shelter list now renders 20 rows at a time rather than up to 30 (and previously the whole follow-up set on mobile), which reduces DOM size. CSS grew by roughly one appended block. Nothing was benchmarked beyond the unchanged optimiser tests.

## 8. Test results

| Suite | Result |
|---|---|
| Unit tests | 225 run, OK, **19 skipped** (16 pending real-business tests, 1 opt-in browser wrapper, 2 opt-in live-source tests), 0 failed. Skipped tests are not counted as passed. |
| Browser checks (390, 768, 1024, 1440, **1920** px; real device emulation) | **331 passed, 0 failed** (baseline was 298; new checks cover grouped navigation and auto-expand, search by code, capacity filter and label, pagination, command-centre structure, neutral labels, connection text). |

One earlier browser run in this session had 4 failures in the volunteer-availability form checks; the two runs immediately after it were clean (331/331 each). I did not find a code cause and treat it as a timing flake under machine load, so the claim here is only "passed on repeat", not "never flaky". Console errors: none. Role restrictions were not loosened for testing; checks use a temporary board and auth database with `*.example.invalid` identities, and intercept every write.

## 9. Screenshots

`UI_Audit_V2_Screenshots/` (65 PNG files plus a README, desktop and mobile, tall pages split into numbered parts) and `UI_Audit_V2.zip`. They use live public DUSIB and Open-Meteo data and genuinely empty operational states.

## 10. Remaining limitations

- Operational features (pickups, deliveries, optimiser results, backups) show empty or awaiting states, because no real operational records exist. Their populated layouts are covered by tests with synthetic fixtures only, not by screenshots.
- Settings, charts and the landing live panel need the public sources to be reachable; they show an unavailable state otherwise.
- JavaScript is verified only in a real browser; Node is not installed here.
- Capacity 0 stays unresolved until DUSIB documents its meaning or the Duty Officer verifies it.
- No password recovery or e-mail verification, by design.
- ~~Route `#collection` still had the title "Collection Centres"~~ Fixed in Phase 5.5B: it is now "Collection Points".

## 11. Local startup (port 8080)

```
py -3.12 run.py --port 8080 --open
py -3.12 -X utf8 -B -m unittest discover -s tests
py -3.12 -X utf8 -B tools\browser_check.py --public fixtures
py -3.12 -X utf8 -B tools\capture_v2.py --public live
```

## 12. AWS readiness

Unchanged by this phase, and assessed only from the code. The front end is static files served by the existing Python server, so it can sit behind any static host or the existing `template.yaml` stack. Not done, and still needed before any deployment: move SQLite to a managed database or durable volume, move secrets and session settings to a secret store, terminate TLS and set secure-cookie flags at the edge, and re-run the browser suite against the deployed URL. Nothing was deployed or created.
