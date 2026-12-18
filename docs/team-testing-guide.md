# Team testing guide (Phase 5B.1)

Written for: Team BOOMERS members who will try the application by hand and run the automated checks. It assumes Windows and Python 3.12. Nothing here needs an account anywhere, an API key or a paid service.

## 1. Start it

```powershell
.\start_demo.bat      # Demo Mode on http://localhost:8081  (simulated operations, real DUSIB shelter list)
.\start_live.bat      # Live Mode on http://localhost:8080  (starts empty; only real, team-confirmed records)
```

The first Demo start creates `.venv`, builds the demonstration data and writes demo logins to `demo\credentials.txt` **on your computer only** (never in Git, never shared). Open that file yourself to get the officer, supplier and volunteer logins. Demo accounts do not work in Live Mode, and Live Mode never shows simulated data.

Demo Mode shows a persistent banner. If you do not see it, you are not in Demo Mode.

## 2. Optional: real road routing

```powershell
py -3.12 tools\setup_road_network.py        # asks first; downloads a 38 MB public map extract; builds a 26 MB graph (about one minute)
```

Restart the server. The routing label on Route Intelligence changes from "Estimated travel time — simulation model" to "Road-network route". Without this step everything still works on the labelled estimate. Travel times are estimated from road-class speeds, **not live traffic**.

## 3. What to try, by role

Use a private window per role, or sign out between roles.

**Duty Officer (Demo Mode)**

| Try | You should see |
|---|---|
| Command Centre | An allocation strip with five labelled numbers; the revised-plan panel when something changed |
| Optimisation → Route Intelligence | Recommended plan, a map, exclusion reasons for every unassigned pickup, an analysis status that moves from "Calculating" to "Completed" |
| Optimisation → Backup Recommendations | Primary result first, backups filling in; status "Completed" (or "Partially completed" with the unreached rows marked "not calculated") |
| Optimisation → What-If Simulator | Before and after; nothing saved |
| Demonstration Control → scenarios A to Z | Each result comes from the real engine. U sets simulated heavy congestion; Z closes road segments (a different route only with the road graph; otherwise the honest "no alternative path" message) |
| Traffic card (Demonstration Control) | Live traffic shown as not connected; simulated scenarios labelled simulated |
| Assign a volunteer to a pickup, including one the engine rejects | Rejection with a reason; override only with a confirmation tick and a written reason, recorded in the audit |
| Plan a multi-stop trip | Ordered stops, collection first; assign it; the volunteer sees the same order |
| Withdraw a volunteer (scenario or Reallocation alert) | A proposal appears after a short pause; Review, then Approve or Reject; nothing moves until you use Reallocate |

**Supplier:** post stock, confirm handover for each trip (one receipt per delivery on a multi-stop trip). **Volunteer:** set a shift location (confirm; at most six updates an hour), see coarse distance bands (for example "5 to 10 km") before claiming, claim a single pickup or the recommended trip, follow the ordered stops. Sign out and back in after the shift end time passes: the location is gone.

**Things that must be refused:** a volunteer opening an officer page (403), a supplier confirming another supplier's stock (403 ownership), claiming a pickup you cannot reach by the deadline (409 with the reason), two people claiming the same pickup (one wins).

## Teammate testing checklist

Tick each item in Demo Mode (port 8081) with the logins from `demo/credentials.txt`. Note anything that surprises you in an issue (templates are provided). "Expected" means what the documentation promises; if the screen disagrees, that is a gap worth reporting.

- [ ] **Login and registration.** Sign in as each role. Wrong password gives one generic message. Register a new supplier (pending until approved) and a new volunteer (active). A Duty Officer cannot register without an invitation. Demo accounts do not work on Live Mode.
- [ ] **Supplier approval.** As Duty Officer, approve and reject a pending supplier (Approval Requests). A pending supplier cannot record stock.
- [ ] **Blanket inventory.** As an approved supplier, record a count at your own collection point. You cannot touch another supplier's point (403). Quantities cannot go negative or exceed what is free.
- [ ] **Volunteer availability.** As a volunteer, set a shift, vehicle capacity and a confirmed start location (at most six updates an hour). Mark yourself unavailable and available again.
- [ ] **Pickup claims.** As an eligible volunteer, claim a pickup: you see a distance band, not an exact distance, before claiming. Two volunteers claiming the same pickup: one wins, the other is told why. A pickup you cannot reach by the deadline is refused with a reason.
- [ ] **Shelter requirements.** As Duty Officer, record and verify a shelter's requirement. Public attendance is never turned into blanket demand.
- [ ] **Citizen reporting.** On the public site, submit a report; confirm it appears for officer review and exposes no location or contact data publicly.
- [ ] **Geographical map.** Open the Live Operations Map: markers labelled verified, candidate, approximate or simulated; the list alternative works; with `--map-tiles none` the grid fallback is labelled and no outside request is made.
- [ ] **Route Intelligence.** The allocation summary shows five labelled figures and explains why they differ; every unassigned pickup has a reason; the routing label says *Estimated* or *Road-network route* and the page says durations are not live traffic.
- [ ] **Multi-stop delivery.** Plan a trip, assign it (reason required), and as the volunteer see ordered stops with collection first. A volunteer cannot hold two active trips. Collect, deliver stop by stop, record a partial receipt.
- [ ] **Dynamic reallocation.** Change something (withdraw a volunteer, recount stock). After a short pause a revised plan is proposed. Review, then Approve or Reject; neither moves a reservation. Use Reallocate on the alert to move a reserved load.
- [ ] **Volunteer withdrawal.** Withdraw a volunteer who holds a reservation: the officer sees an alert and the load stays locked until reassigned. Collected goods are never moved automatically.
- [ ] **Backup recommendations.** Route Intelligence → backup readiness completes with a status; every planned pickup is classified; "none" appears only after every candidate was ruled out.
- [ ] **What-If Simulator.** Run each scenario type; before and after maps render; confirm the board is unchanged afterwards (revision number).
- [ ] **Delivery confirmation.** Supplier confirms handover, volunteer records collection and shelter receipt; stock and delivery totals stay consistent.
- [ ] **Mobile responsiveness.** At 390 px wide (browser device mode) open every role's dashboard, Available Pickups, an active delivery and Route Intelligence: no horizontal scrolling, buttons reachable, menu works.
- [ ] **Traffic scenarios (Demo).** Load scenario U (heavy congestion): labelled *simulated*; Reset clears it. Scenario Z (road closure) gives a different route only with the road graph installed; otherwise it says no alternative path is claimed.

## 4. Automated checks

Run **one at a time** (they share ports and CPU; running two together causes false timing failures).

```powershell
py -3.12 -X utf8 -B -m unittest discover -s tests -t .      # about 4 minutes
py -3.12 -X utf8 tools\browser_check.py                      # every page, four widths, three roles
py -3.12 -X utf8 tools\browser_routes.py                     # route screens, five widths 390/768/1024/1440/1920, scenarios A-Z
py -3.12 -X utf8 tools\browser_demo.py                       # demonstration control
py -3.12 -X utf8 tools\browser_phase5b1.py                   # Phase 5B.1 screens (needs Chrome or Edge)
py -3.12 -X utf8 tools\validate_demo.py                      # demo data and isolation
py -3.12 -X utf8 tools\benchmark_5b1.py --markdown           # Phase 5B vs 5B.1 on frozen snapshots
py -3.12 -X utf8 tools\demand_forecast_audit.py              # baselines for demand forecasting
```

All of them use temporary storage. They never open `live-counts.sqlite`, your `auth.sqlite` or your `demo\` folder.

How to read results: a **skipped** test is not a pass. 23 tests are skipped on purpose: the Phase 3 business scenarios need authorised real records, some tests need the opt-in live internet flag, and a few need tools (Docker, git) you may not have. The report lists them separately.

## 5. Optional: cross-check against an independent engine

Needs Docker Desktop. This pulls the public `osrm-backend` image, writes prepared data next to the road extract and runs a container bound to 127.0.0.1. It never contacts a paid service. Stop and remove only the `warmlink-osrm-*` containers it created.

```powershell
py -3.12 tools\osrm_docker.py prepare car
py -3.12 tools\osrm_docker.py start car       # 127.0.0.1:5001
py -3.12 tools\verify_roadgraph.py            # compares the road graph with the engine
py -3.12 tools\osrm_docker.py stop car
```

## 6. Reporting a problem

Note the page, the role, the mode (Demo or Live), the scenario letter if any, and what the screen said. Do not paste passwords or `demo\credentials.txt` into a report.

## Phase 5B.2: what to try

All of this is simulated in Demo Mode (`.\start_demo.bat`); nothing is sent anywhere.

1. Sign in as the Duty Officer, open **Approval Automation**, then **Simulated scenarios**. Run *Verified supplier (auto)* and *Unknown supplier*: the first is approved, the second waits for you, and each shows every rule and the reason.
2. In **Decisions**, open a pending supplier, choose **Approve (override)** and note that it needs a reason; then open an automatic approval and **Revoke** it.
3. Run *Authorised shelter request*, then *Duplicate request*, then *Pending report* and *Urgent report*: a citizen report is never approved as demand, and an urgent one is escalated, not rejected.
4. Run *Automatic pickup opportunity*: an UNCLAIMED pickup appears. No volunteer holds it until one claims it.
5. Run *Delivery with one-time codes*, *Partial delivery* and *Failed verification* to see single-use, replay-safe and locked codes.
6. As a volunteer with an active delivery, open **Active Delivery** to see the handover code; as the supplier, enter it in **Handover Confirmation**.
7. To go back to the Phase 5B.1 behaviour: start with `WARMLINK_AUTOMATION=off`.

Checks: `py -3.12 -X utf8 -B -m unittest tests.test_phase5b2_rules tests.test_phase5b2` and, with Chrome or Edge installed, `py -3.12 -X utf8 -B tools\browser_phase5b2.py` (one browser run at a time).
