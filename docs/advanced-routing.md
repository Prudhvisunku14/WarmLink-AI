# Advanced routing (Phase 5B.1)

WarmLink can now route along **real mapped roads** instead of estimating from straight lines. It does this with its own small road-graph engine, written with the Python standard library, running on your computer. No routing service is called, nothing is paid for, and no coordinate leaves the machine.

This page says what is modelled, what is not, how to turn it on, and how it was verified.

## What you get

| | Without the road graph (default) | With the road graph |
|---|---|---|
| Demo Mode | Estimated travel time (straight-line distance × a detour factor, configured speeds). Labelled **Estimated travel time — simulation model**. | Road distance along OpenStreetMap roads; duration estimated from road-class speeds. Labelled **Road-network route**. |
| Live Mode | Straight-line distance only, no duration claimed. Labelled **Straight-line distance, advisory only**. | Same as Demo Mode with the graph. |
| Map | Dashed or dotted connector lines, labelled as estimates. | Solid road geometry; the short link from a real position to the nearest junction is drawn differently and labelled as a connector. |
| App runs without it | Yes. This is the state of a fresh clone. | — |

A straight line is **never** presented as a verified road route. If the road graph cannot connect two points (for example one lies outside the downloaded area) the answer for that journey is "outside the road network" and the labelled estimate is used for it, not a guess dressed as a road.

## Turning it on

```powershell
py -3.12 tools\setup_road_network.py        # asks before it downloads anything
py -3.12 run.py --demo --port 8081 --open   # the server loads the graph at start
```

`tools/setup_road_network.py` downloads the BBBike "New Delhi" OpenStreetMap extract (about 38 MB, from `download.bbbike.org`), checks its checksum, and builds `data/roads/delhi-roads.graph` (about 26 MB, roughly one minute). The request carries no WarmLink data. Both files stay in `data/roads/`, which Git ignores. `--pbf my-extract.osm.pbf` builds from a file you already have. `--delete-download` removes the 38 MB download afterwards.

The extract covers central and south Delhi (latitude 28.44–28.74, longitude 76.98–77.50). Journeys that start or end outside it keep the labelled estimate.

`WARMLINK_ROUTING=estimate` stops the server loading the graph. `WARMLINK_ROAD_GRAPH=<path>` points it at a graph kept elsewhere. See `.env.example`.

**Map data licence.** © OpenStreetMap contributors, available under the Open Database Licence (ODbL) 1.0, <https://www.openstreetmap.org/copyright>. The application shows the attribution wherever it draws road geometry.

## What is modelled, per vehicle

Only what the graph can honestly support is claimed. People on foot and on bicycles use different roads from motor vehicles, and goods vehicles are restricted further.

| Vehicle | Profile | Roads used |
|---|---|---|
| On foot | `foot` | Footways, paths, steps and streets. Not motorways. |
| Bicycle | `bike` | Streets and cycle tracks. Not motorways. One-way streets respected. |
| Car, van | `motor` | Motor-vehicle roads including motorways. One-way respected. |
| Two-wheeler, auto-rickshaw | `light` | Motor roads except motorways. |
| Goods vehicle (truck) | `hgv` | Roads of tertiary class and above, plus unclassified and residential streets; no service roads or living streets. |

**Not modelled:** time-of-day entry bans for goods vehicles, axle and height limits, turn restrictions, signal timings, one-way rules for pedestrians, and live conditions. A van and a car share the same shortest path (each gets its own duration from its own speed). These limits are repeated on the screen where a route is shown.

## Distance is measured; duration is estimated

Distances follow mapped roads. **Durations are estimated** from assumed free-flow speeds per road class (for example arterial 38 km/h, local streets lower), plus loading and handover times in the journey timeline. They are not measurements of Delhi traffic.

Against an independent engine on 200 random Delhi point pairs (`tools/verify_roadgraph.py`, seed 11, a local OSRM car engine), the graph's road distance matches OSRM's closely (median ratio 1.01; 10th to 90th percentile 0.95 to 1.20), while its duration estimate is about 1.8 times OSRM's (median 1.83; 10th to 90th percentile 1.64 to 2.11), because the assumed urban speeds are slower than OSRM's defaults. That is deliberate: the plan errs towards "cannot make the deadline" rather than promising what traffic may not allow. See [Verification status](#verification-status).

## How a position becomes a route

1. Each position is **snapped** to the nearest junction the profile can use. If it is within 0.75 m of a junction it can leave or arrive there regardless of one-way direction; otherwise it joins the road at the nearest point on a usable segment.
2. The **connector** (position → snapped point) is reported separately, costs time at a low walking-pace connector speed, and is never drawn as road.
3. **Dijkstra** finds the fastest path for the profile's reference vehicle. Many-to-many queries share one search, and results are cached by snapshot, so repeating an analysis costs almost nothing (see [performance-improvements.md](performance-improvements.md)).
4. Each vehicle's duration is computed along that path from its own speeds.

Routing never runs inside a database transaction. A volunteer's claim, an officer's assignment and a reallocation are validated against the same eligibility check *before* the atomic write, and the stored records are re-checked inside it.

## Simulated coordinates are labelled

Demonstration collection points and volunteers have simulated positions. Every route carries an `accuracy` state (`verified`, `reported`, `simulated`, `approximate`, `candidate`, `unavailable`) taken from the weaker of its two endpoints, and the screens show it. The 382 shelters are real DUSIB records; their map positions come from the geocoding pipeline described in [geocoding-pipeline.md](geocoding-pipeline.md), with the verification state of each.

## Optional second engine: OSRM

You can additionally run **OSRM** locally. WarmLink then asks it for routes instead of using its own graph. It is optional and exists mainly as an independent cross-check.

```powershell
py -3.12 tools\osrm_docker.py prepare car      # one-off, minutes
py -3.12 tools\osrm_docker.py start   car      # 127.0.0.1:5001
py -3.12 tools\osrm_docker.py env              # prints WARMLINK_OSRM_URLS=...
```

One OSRM server answers for the **one profile** it was prepared with, whatever the request path says. So each profile needs its own engine, and WarmLink asks an engine only for the traveller it was prepared for:

* `WARMLINK_OSRM_URL` is the car engine. `WARMLINK_OSRM_URLS=car=http://127.0.0.1:5001,foot=http://127.0.0.1:5002,bike=http://127.0.0.1:5003` lists several.
* The car profile is also used for motorcycles, auto-rickshaws, vans and goods vehicles. Each such answer says that vehicle-specific restrictions are not modelled.
* A walker or cyclist with **no** matching engine gets *no route*, not a car route relabelled. The detail line says "A route for a different kind of traveller is never substituted."
* Only `127.0.0.1`, `localhost` and `::1` are accepted. A remote address is refused, so no coordinates leave the machine.

## Never sent anywhere

* No supplier, volunteer or shelter coordinate is sent to any service by this phase's code. The only network request is the one-off map download, which contains none.
* Amazon Location Service remains an **inert placeholder** (`AmazonLocationProvider`, always "unavailable"). No AWS resource exists, and no paid API is enabled.
* No bulk request is made to the public Nominatim geocoder.

## Verification status

| Claim | Evidence | Status |
|---|---|---|
| The graph's shortest paths are the true shortest paths for each profile | Brute force over all simple paths of a synthetic city, for car, two-wheeler, bicycle and foot (`tests/test_roads_traffic.py`, 34 tests) | **Implemented and verified** |
| Footway, one-way, connector, outside-extract and unknown-vehicle behaviour | Same tests | **Implemented and verified** |
| Real-road distances are close to an independent engine | 200 random Delhi pairs (seed 11) vs a local OSRM car engine: distance ratio graph/OSRM median 1.012, 10th percentile 0.953, 90th percentile 1.203. All 200 pairs routed by both; none shorter than the straight line (0 violations); road length over straight line median 1.46. Re-run with `tools/verify_roadgraph.py --pairs 200 --seed 11 --osrm http://127.0.0.1:5001`. A tail of pairs is up to about 20 % longer than OSRM's, which this check does not explain | **Implemented and verified** (car only; distance, not duration) |
| Real-road *durations* are accurate | Not claimed. Durations are estimated from assumed speeds; the same comparison shows the estimate is about 1.83 times OSRM's (10th to 90th percentile 1.64 to 2.11) | **Estimated** |
| Foot and bicycle routes agree with an independent engine | No foot or bike OSRM engine was built in this project | **Pending external dependency** (`tools/osrm_docker.py` is provided; command generation is tested with `--dry-run`, the engines were not built) |
| Goods-vehicle legal restrictions | Not modelled | **Not implemented** |
| Live traffic | No authorised provider; no paid API enabled | **Pending external dependency** |

## Files

| File | Role |
|---|---|
| `app/osmpbf.py` | Reads OpenStreetMap PBF files (own protobuf reader, no dependency) and writes small test extracts |
| `app/roadbuild.py` | Turns an extract into the compact graph (segments, junctions, road classes, access bits) |
| `app/roadgraph.py` | Loads the graph; snapping, Dijkstra, profiles, caches, closures, `RoadGraphProvider` |
| `app/route_provider.py` | Provider selection (`choose`), estimates, OSRM client, traffic wrapper |
| `tools/setup_road_network.py` | One-off download and build |
| `tools/verify_roadgraph.py` | Cross-check against geometry and, if running, a local OSRM car engine |
| `tools/osrm_docker.py` | Optional OSRM per profile (Docker, loopback only) |
