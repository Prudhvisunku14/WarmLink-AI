# Known limitations (Phase 5B.1)

Written for: team members and judges who need to know what the system does **not** do, so they do not over-claim it. Each item says what is true today and what would change it.

Status words: **Verified** (measured or tested here), **Estimated / simulated** (a model, labelled as one on screen), **Pending** (needs something outside this project), **Not implemented**.

## Routing

| Limitation | Status | Detail |
|---|---|---|
| Durations are not live traffic | Estimated | The road graph assigns a speed per road class (primary roads 38 km/h and so on). No real journey has been timed against it. The screens say "Durations are estimated, not live traffic." |
| Live traffic | Pending | The live-traffic mode exists as an inert provider. It needs a licensed traffic feed, which is paid or restricted, and none was activated. |
| Road graph covers central and south Delhi only | Verified | Latitude 28.44 to 28.74, longitude 76.98 to 77.50. A journey that starts or ends outside is labelled "outside the road network" and keeps a straight-line estimate, never presented as a road route. |
| Road graph is built by you | Pending (setup) | `py -3.12 tools\setup_road_network.py` downloads a 38 MB public OpenStreetMap extract and builds a 26 MB graph. Neither file is in Git. Without it the app runs on estimates. |
| Vehicle restrictions | Not implemented | Profiles change speeds and the roads a mode may use (walking, cycling, motor, light motor, heavy goods). Weight, height, turn and time-of-day restrictions and one-way exceptions for goods vehicles are **not** modelled; a goods-vehicle route is not a legal-routing claim. |
| Foot and bicycle OSRM engines | Pending | Only the car engine was built and compared. Walking and cycling use the local road graph; with OSRM configured and no matching engine, a walker or cyclist is reported "unavailable", never silently routed as a car. |
| Road graph against OSRM | Verified, limited | See [advanced routing](advanced-routing.md#verification-status) for the exact comparison. Distances agree closely; durations are not comparable one for one because the engines use different speed assumptions. |
| Positions are approximate | Estimated | Demo Mode uses locality-level coordinates (possibly 1 to 3 km off). Live positions are used only when owner-confirmed or officer-verified. Simulated coordinates are labelled. |

## Allocation and optimisation

* The allocation was already exact in Phase 5B. **Phase 5B.1 does not place more blankets and its first solve is slower** (up to about 2.7 times, at most 0.12 s in the benchmark). What improved is the follow-up analysis: backups, criticality, and consistency across screens ([performance improvements](performance-improvements.md)).
* The exact sensitivity shortcut applies when no collection point or shelter is short of stock or demand; otherwise it falls back to the full solver. Results were compared with an exhaustive solver on thousands of random instances, not on real operations.
* Benchmarks are on simulated operations from fixed seeds and a fixed clock. The 100-pickup rows are 67 seeded plus 33 synthetic pickups (marked). They show algorithm behaviour, not real shortages.
* Backup coverage in the demonstration world is mostly 0 %: very few volunteers are eligible for any pickup. That is a property of the simulated instance.

## Multi-stop trips

* The planner proposes trips of two to four deliveries from **one** collection point (an officer can assign a few more by hand). Several collection points on one trip are not supported.
* The grouping of pickups into trips is a heuristic (the order of a trip's stops is exact up to six stops) and is labelled "heuristic", never "optimal". It can use more kilometres than the single plan when it delivers more blankets.
* A volunteer holds one active trip. Splitting one pickup between volunteers is not supported.
* Collected goods are never redistributed automatically. If a stop cannot be completed, an officer decides; the return flow records what came back.

## Dynamic reallocation

* Proposals are derived, not stored. Until an officer's first Approve the comparison reference is held in memory, so a server restart starts the comparison again from the then-current plan.
* Approve and Reject record a decision. They do not move a reservation. An officer moves a delivery with the ordinary Reallocate command, which re-checks eligibility.

## Traffic

* The demonstration scenarios (morning peak, evening peak, heavy congestion) are documented multipliers on estimated durations. They are simulated and labelled so everywhere.
* A road closure is only available when a road graph is loaded. With estimates or OSRM no alternative path is calculated and none is claimed. Closure against the real graph was checked by hand (route changed from 4.66 km to 5.45 km); the automated tests cover the estimate provider's honest refusal.

## Predictive demand

* **No forecast panel and no model.** Real DUSIB data covers 22 nights; only one night of matching weather exists locally, and about 48 % of shelter-nights are unreported. A rolling-origin audit shows that the existing rule (the median of the previous seven nights) is the best simple baseline. A machine-learning model needs at least 30 nights of weather and is **pending** more recorded data ([predictive demand](predictive-demand.md)).
* Models are never trained on simulated data and shown as real.

## Privacy and accounts

* Volunteers see coarse distance bands before claiming, not exact distances or anyone's position.
* A volunteer's location expires at the end of the shift and is deleted; updates are limited to six per hour. No location history is stored.
* Authentication limits from Phase 5.5A remain: local HTTP on 127.0.0.1, no multi-factor sign-in, no email verification or emailed password reset, in-process rate limiting. See [authentication](authentication.md#security-limitations).

## Verification gaps

* No real stock, delivery or volunteer data has been run through the system. The Phase 3 business scenarios on authorised records remain **pending** and are skipped, not counted as passed.
* Scenario Z (road closure) on the real road graph was verified by a manual script, not by the automated suite.
* The browser harnesses run headless Chrome on temporary data with simulated users. They check layout, controls and errors, not usability with real volunteers.
* AWS deployment, `sam validate`, `sam build` and DynamoDB Local have not been run. Nothing was deployed and no AWS resource was created.
* Not pushed to GitHub. The repository is prepared, not published.

## Phase 5B.2: approval automation and delivery verification

* **No contact-verification provider exists.** In Live Mode a volunteer registration cannot pass the contact rule, so a Duty Officer approves every volunteer, as before. Demo Mode shows a simulated code on screen and sends nothing.
* **Shelters have no accounts.** The only independently verified channel for a shelter request is a single-use link a Duty Officer issues for its DUSIB code. A request from the public form is never approved automatically.
* **Supplier approval depends on the officers' register.** Automatic approval is only as good as the registration proof an officer recorded when adding the organisation. Nothing is checked against an external registry.
* **Delivery codes are six digits, not QR codes.** A QR scan can be added on the same server rules.
* **A collection point with no supplier account cannot take part in the code handover.** A Duty Officer confirms those handovers with the existing direct command.
* **Strict delivery verification changes the Phase 5B.1 buttons.** Suppliers and volunteers can no longer confirm a handover or a receipt with a plain button while `delivery_verification` is `required` (the default). `WARMLINK_AUTOMATION=off` or the Settings card restores the buttons.
* **Thresholds are policy, not measurement.** The limits in the rules (60 blankets for self-service volunteers, 500 for automatic requests, 50,000 and a threefold jump for counts, 20% for conflicting recounts, and so on) were chosen for this release and have not been tuned on real operations. Nothing has been run on real stock, requests or deliveries.
* **Automated dispatch is not a complete dispatcher.** It posts at most five unclaimed pickups per run, only from the three nearest collection points of a shelter, and only when a volunteer who already registered a shift can serve the pickup. It does not recruit volunteers.
* **Citizen-report locating uses a built-in locality table**, so a locality outside it is not located and is left to an officer. No geocoding service is queried.
* **The advisory AI provider is a keyword rule set.** A hosted-model provider is declared but not enabled.
* **Demo scenarios are simulated.** Everything they create is flagged SIMULATED and lives only in the demonstration stores.
* **Time-of-day sensitivity (fixed after 5B.2).** The volunteer and supplier views in `app/access.py` read the machine clock instead of the application clock, so a demonstration world built for 11:00 looked lapsed late in the evening and the volunteer was offered no pickups or trip. They now use the application clock (`plan.current()`), the multi-stop tests are checked at five different machine times (`tests/test_wallclock_independence.py`), and the browser checks start their server through `tools/clockshim.py` so the demonstration world is the same at any hour. A live server is unaffected: with no override the application clock is the machine clock.

## AWS board storage (final submission)

* **Garbage-collection race fixed.** An independent audit found that `DynamoBoardStore.collect_garbage()` built its keep-list from one read of the board header and deleted everything else, so a writer that committed in between could have its new generation deleted (`BoardCorrupt` on the next read). Generation ids now start with the zero-padded board version, and collection only deletes generations older than the *previous* generation recorded in the header it read (a stale snapshot can only lower that threshold, never raise it). Five deterministic regression tests (`tests/test_aws_board.py`) reproduce the interleaving; the same scenario is repeated against the real DynamoDB API in `tests/test_aws_dynamodb_local.py`.
* **The whole simulated board is one aggregate** rewritten by every save (one conditional transaction, at most about 3.5 MB compressed). Suitable for a relief desk, not for thousands of concurrent writers.
* **Only the board is in DynamoDB.** In `--demo --aws-board` mode accounts, citizen reports and approvals of the demonstration stay in the local `demo/` SQLite files; the web server runs on the user's computer. Nothing is hosted on AWS apart from the table, the audit Lambda function and its log group.
* **AWS cloud deployment status** is recorded in `README.md` ("AWS status") and `docs/aws-demo-deployment.md`; DynamoDB Local is an emulator and is labelled as one on screen.
