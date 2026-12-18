# Traffic conditions (Phase 5B.1)

WarmLink knows three **different** things that people loosely call "traffic". It keeps them apart and never presents one as another.

| Mode | What it is | Available? |
|---|---|---|
| **Live traffic** | Real, current traffic from an authorised provider | **No.** No provider is configured and no paid or external traffic API is ever called. The integration point (`LiveTrafficProvider` in `app/traffic.py`) is inert: it makes no network call and reads no key. The screen says "Live traffic (not available)". |
| **Road network, no live traffic** | Travel times from the road network's own class speeds. No traffic at all. | Yes, the default whenever the road graph is loaded. Also the only mode in Live Mode. |
| **Simulated traffic conditions** | Demonstration scenarios: documented multipliers on road-class travel times, and optional road closures. | **Demo Mode only.** Always labelled **Simulated**, never "live". |

## The scenarios

Multipliers on the free-flow travel time of a road class, for **motorised vehicles only** (people on foot and bicycles are not slowed, a documented simplification). They are **assumptions chosen to make the demonstration behave plausibly, not measurements of Delhi.**

| Scenario | Arterial roads | Collector roads | Local streets |
|---|---:|---:|---:|
| Normal conditions | ×1.0 | ×1.0 | ×1.0 |
| Morning peak | ×1.5 | ×1.35 | ×1.1 |
| Evening peak | ×1.7 | ×1.45 | ×1.15 |
| Heavy congestion | ×2.4 | ×2.0 | ×1.4 |
| Temporary road closure | closes real road segments on the planned route and re-routes | | |

(Arterial = motorway, trunk, primary; collector = secondary, tertiary; local = unclassified, residential, living street, service.)

## Where to use it

**Demonstration Control → Traffic conditions.** The card shows the three modes, which scenarios are available and why the others are not, which one is in force, and the closure in force, if any. Choosing a scenario is a Duty Officer action in Demo Mode; Live Mode refuses it (`403 demo_only`). The choice is written to the audit log (`traffic_scenario`) and survives a server restart (stored in the demonstration's own database; a demonstration reset clears it).

## What a scenario recalculates

Everything that depends on a travel time is recalculated from the new times, on one provider, so every screen agrees:

* ETAs and journey timelines;
* feasibility (a delivery that fitted its deadline may no longer fit: scenario **U**);
* the allocation, its ranking, alternatives and the backup analysis;
* the multi-stop trips (a trip can stop being feasible);
* the reallocation panel, which lists "The simulated traffic scenario changed" as the event.

It writes **nothing** to the board and never moves a reservation. Confirmed assignments are left to an officer, exactly as for any other change.

## Road closures

A closure is **modelled only on a road graph**. With the road graph loaded, WarmLink closes the real road segments around the longest planned collection-to-shelter leg (or the pickup named by scenario **Z**), searches the road network again, and reports the genuinely different route it found and the extra distance and time. If the closure cuts every route, the journey is **unavailable** and is ruled out; it is never shown as a straight line.

**With straight-line or estimated times there is no alternative path to find.** In that case the closure button is disabled with the reason, and scenario Z says: "no alternative path can be calculated and none is claimed", then marks the route unavailable the same way scenario M does. WarmLink never claims it re-routed around a closure when it did not.

Each distinct closure gets its own cache key (a short hash of the closed segments), so two different closures can never share a cached result.

## What is estimated

* Durations from road classes are **estimates**; distances are measured along mapped roads (see [advanced-routing.md](advanced-routing.md)).
* A scenario scales those estimates by fixed factors. It does not model queues, signals, incidents, weather, or time of day.
* With an OSRM engine configured, scenarios are **refused** (`traffic_unsupported`): the engine's own times cannot be rescaled honestly.
* With no travel times at all (straight line), scenarios are refused (`no_travel_time`): there is nothing to scale.

## Preparing for a real traffic provider

`LiveTrafficProvider` is the single place a future provider connects. Turning it on needs a decision outside this project (a licence, a key, a data-sharing review, and an agreement on what location data may leave the machine). Until then it stays inert, and no coordinate is sent anywhere.

## Verification

| Claim | Evidence |
|---|---|
| Scenario factors apply to motorised vehicles only and only lengthen trips | `tests/test_roads_traffic.py` (graph and estimate providers), `test_eta_of_a_planned_delivery_grows_with_congestion` |
| Clearing a scenario restores the original plan exactly | `test_clearing_the_scenario_restores_the_original_plan_exactly` |
| A scenario writes nothing to the board | `test_a_scenario_recalculates_the_plan_from_slower_times_and_writes_nothing_to_the_board` |
| A closure gives a different, longer route on the graph, or "unavailable" when cut off; no geometry is invented | `test_closure_on_route_closes_real_segments_of_the_current_route`, `test_a_closure_that_cuts_every_way_in_reports_no_route_instead_of_inventing_one`, `test_closures_do_not_change_other_scenarios_or_the_open_network` |
| Closure without a graph is refused and no alternative is claimed | `test_a_road_closure_is_refused_when_there_is_no_road_network_and_no_alternative_is_claimed`, and the scenario Z test in `tests/test_scenarios_s_to_z.py` |
| Live Mode refuses scenarios | `test_live_mode_refuses_every_scenario`, `tests/test_privacy_5b1.py` |
| Restart persistence, audit record, reallocation event, live traffic reported as not available | `test_the_scenario_is_remembered_across_a_restart_of_the_demonstration`, `test_the_decision_is_in_the_audit_log`, `test_the_reallocation_panel_reports_the_scenario_as_an_event_not_as_live_data`, `test_live_traffic_is_reported_as_not_available_and_never_active` |
| Scenario Z on the **real** Delhi road graph | Run by hand (the unit tests force the estimate on purpose): a closure on the planned leg changed the route from 4.66 km (35 min) to 5.45 km (39 min) and clearing it restored 4.66 km (35 min). **Verified manually, not in the automated suite.** |
