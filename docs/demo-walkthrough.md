# Demonstration walkthrough

A repeatable 13-step run through WarmLink, about 8 minutes. Everything operational in it is simulated, including travel times.

## Before you start

```powershell
py -3.12 run.py --demo --port 8081 --open
```

* Passwords for the demonstration accounts are in `demo\credentials.txt`.
* If the demonstration folder was built before Phase 5B, or has been clicked through already, sign in as a Duty Officer and press **Administration → Demonstration Control → Reset the simulated operations**.
* **Demonstration Control → Volunteer accounts to sign in with** shows which volunteer code is in which state. Look up that code's email and password in `credentials.txt`.
* Use two browsers (or one normal and one private window): one for the Duty Officer, one for the volunteer.

## The 13 steps

| # | Do this | Signed in as | Point out |
|---:|---|---|---|
| 1 | **Live intelligence → Live Shelter Intelligence** | Duty Officer | Shelter names, codes and occupancy are real DUSIB data. Occupancy is context; it is not a request for blankets |
| 2 | **Demand management → Incoming Requests**, open a request | Duty Officer | This requirement is simulated and says so. Nothing is allocated against an unverified request |
| 3 | **Demand management → Verification Queue**, verify it | Duty Officer | Only an officer's verification turns a request into demand. **Demand Overview** then shows outstanding = committed + remaining unallocated |
| 4 | **Operations → Pickup Coordination**, post a pickup (or open an existing one) | Duty Officer | A pickup names a supplier with counted stock, a shelter, a quantity and two deadlines |
| 5 | **Optimisation → Route Intelligence**, select the pickup | Duty Officer | Every registered volunteer is evaluated. Show **Rejection reasons** and the recommendation table |
| 6 | Read **Recommended volunteer** and **Why not the closer volunteer** | Duty Officer | D1, D2, T1 to T5 and the margin. Lines are dashed: estimated, not road routes |
| 7 | **Optimisation → What-If Simulator**, "A volunteer becomes unavailable", choose the recommended volunteer, **Run Simulation**, **Compare Results** | Duty Officer | Before and after on one screen. Nothing has been cancelled |
| 8 | Back in **Route Intelligence**, read **If the volunteer withdraws**, then **Calculate geographical criticality** | Duty Officer | Backups are classified; an unfinished search is never reported as "no backup" |
| 9 | **Available Pickups**, **Claim pickup**, confirm | Volunteer in state *Has eligible pickups to claim* | Before the claim: areas and rounded estimates only. After it: the collection point, the route and the timeline |
| 10 | **Active Delivery**, **Confirm I collected the load** | Same volunteer | The timeline moves to *In transit*. (A supplier can instead confirm the handover from their own dashboard) |
| 11 | **Confirm shelter receipt** | Same volunteer | This is the volunteer's report that the shelter received the load. It is not yet verified |
| 12 | **Operations → Delivery Tracking**, verify the receipt | Duty Officer | Verification is a separate act by a different person |
| 13 | **Resource management → Inventory Overview**, then **Live intelligence → Operations Analytics** | Duty Officer | Stock and delivered figures have moved by exactly the delivered quantity. Every total is computed from the records |

## Optional: one-click scenarios

Demonstration Control has 26 scenarios. A to J are the Phase 5A set. K to R (Phase 5B) and S to Z (Phase 5B.1) each post a few simulated records and report what the real engine computed:

| | Scenario | What to look for afterwards |
|---|---|---|
| K | Nearest volunteer lacks capacity | A cyclist 400 m away is ruled out; a van 4 km away is feasible |
| L | Farther volunteer meets the deadline | A walker is ruled out on time; a motorcycle farther away is feasible |
| M | Shorter route unavailable | A closure between supplier and shelter rules out a delivery that was feasible |
| N | Withdrawal reduces deliverable blankets | Predicted criticality against the recomputed plan |
| O | Another volunteer prevents the loss | The plan keeps its total after the planned driver withdraws |
| P | Geography leaves a pickup unassigned | Right vehicle, wrong side of the city for the driver's distance limit |
| Q | New supplier shortens the journey | Compare the collection-to-shelter distance of the two pickups |
| R | Deadline cannot be met | Flagged, not assigned |
| S | One volunteer delivers to several shelters | One van takes three pickups from one supplier to three shelters in a single trip, with the trip and distance saved against three separate runs |
| T | Dynamic reallocation after a withdrawal | The assigned volunteer withdraws; the Reallocation panel shows the previous plan, the revised one, the extra distance and time, and waits for an officer to approve or reject |
| U | Route infeasible because of congestion | A delivery that meets its deadline in normal traffic is ruled out under the simulated heavy-congestion scenario (this switches the simulated traffic; clear it in Demonstration Control) |
| V | Supplier stock reduction changes the plan | The supplier's remaining stock is cut; the engine recomputes the blankets it can still place and says how many were lost |
| W | One vehicle completes several deliveries within capacity | A van carries loads that add up to its capacity; one load that does not fit is left to another volunteer |
| X | Nearest volunteer misses the deadline | The nearest volunteer is ruled out on time; the plan picks whoever the engine can show reaches the shelter in time |
| Y | Backup volunteer prevents an allocation loss | The backup analysis names a substitute; the planned volunteer then withdraws and the plan keeps its total |
| Z | Road closure needs an alternative route | With the road network installed, a closure re-routes the planned leg over the road graph. With estimated times only, the scenario says no alternative path was calculated and marks the route unavailable |

## What not to claim while demonstrating

* The routes are not road routes and the times are not measured.
* The suppliers, volunteers and deliveries are not real.
* The comparison figures are from simulated data.
