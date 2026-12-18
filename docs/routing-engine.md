# Routing engine

Phase 5B answers one question for every open pickup and every registered volunteer: how far is **starting point → collection point → shelter**, and can it be done in time?

**Phase 5B.1 adds real road-network routing** with a local road graph built from OpenStreetMap, no service call and no cost. See [advanced-routing.md](advanced-routing.md) for what it models and how it was verified, and [traffic-routing.md](traffic-routing.md) for traffic. Without the road graph (a fresh clone) Demo Mode uses a labelled estimate and Live Mode uses straight-line distance, exactly as in Phase 5B. Durations are always **estimates**; there is no live traffic.

## Modules

| Module | Responsibility | Reads storage? |
|---|---|---|
| `app/route_provider.py` | How far and how long between two points; provider selection; OSRM client; traffic wrapper | No |
| `app/roadgraph.py`, `app/roadbuild.py`, `app/osmpbf.py` | The local road graph: build from an OpenStreetMap extract, snap, search, profiles, closures | No (reads `data/roads/`) |
| `app/traffic.py` | Traffic modes and the simulated scenarios | No |
| `app/multistop.py`, `app/reallocation.py`, `app/allocation.py`, `app/eligibility.py`, `app/sensitivity.py`, `app/analysis.py` | Phase 5B.1: trips, reallocation, the one canonical allocation, the shared eligibility check, exact sensitivity, background analyses | No |
| `app/routing.py` | Journey timing and the eligibility rules | No |
| `app/travel_matrix.py` | Freezes one snapshot of the records; evaluates every pair once; caches by snapshot digest | Once, in `snapshot()` |
| `app/geo_optimise.py` | Allocation, criticality, backups, recommendations, method comparison | No |
| `app/simulation.py` | What-if changes on a copy of a snapshot | No |
| `app/route_api.py` | HTTP payloads, the claim-time check, the volunteer's own view | Yes, read-only |

## Providers

| Provider | Result kind | Distance | Duration | Used when |
|---|---|---|---|---|
| `SimulatedProvider` | `simulated_road` | Haversine × detour factor | Configured speed | `run.py --demo` |
| `StraightLineProvider` | `straight_line` | Haversine (a lower bound on the road distance) | None claimed | Live Mode, by default |
| `RoadGraphProvider` | `road` | Measured along mapped roads | **Estimated** from road-class speeds, no traffic | A road graph exists (`tools/setup_road_network.py`) and the server was started by `run.py` |
| `OsrmProvider` | `road` | Engine | Engine, no traffic | `WARMLINK_OSRM_URL` or `WARMLINK_OSRM_URLS` is set |
| `AmazonLocationProvider` | `unavailable` | — | — | Never. Inert placeholder for Phase 5C |

There is no fallback from one kind to another. If a configured engine fails, the answer is `unavailable`; a straight line is never passed off as a road route.

## One leg

```json
{
  "start": {"lat": 28.61, "lon": 77.20},
  "destination": {"lat": 28.65, "lon": 77.19},
  "km": 6.12,
  "minutes": 17,
  "mode": "car",
  "geometry": null,
  "provider": "simulation-model",
  "kind": "simulated_road",
  "label": "Estimated travel time — simulation model",
  "computed_at": "2026-12-18T10:04:11+05:30",
  "accuracy": "simulated",
  "status": "ok",
  "detail": ""
}
```

`accuracy` is the weaker of the two endpoints' position states (`verified`, `reported`, `simulated`, `approximate`, `candidate`, `unavailable`).

## Using a self-hosted OSRM

```powershell
$env:WARMLINK_OSRM_URL = "http://127.0.0.1:5001"      # the car engine
$env:WARMLINK_OSRM_URLS = "car=http://127.0.0.1:5001,foot=http://127.0.0.1:5002,bike=http://127.0.0.1:5003"   # or one per profile
py -3.12 run.py --port 8080 --open
```

* Only `http://127.0.0.1`, `http://localhost` or `http://[::1]` is accepted. A remote or public host is refused, so coordinates do not leave the machine.
* **One engine answers for one profile.** The profile in the request path is ignored by the server, so WarmLink asks an engine only for the traveller it was prepared for. A walker or cyclist with no matching engine gets *no route*, never a car route relabelled. Motorcycles, auto-rickshaws, vans and trucks use the car engine and the answer says vehicle-specific restrictions are not modelled.
* `tools/osrm_docker.py` prepares and runs engines (loopback only). Nothing is downloaded or installed by WarmLink itself.
* Calls time out after 2 seconds per leg. A matrix containing a failed leg is not cached.
* Verified against the project's own road graph for the car profile (see [advanced-routing.md](advanced-routing.md)). Foot and bike engines were **not built** in this project, so those profiles are covered by stubbed unit tests only.

## Where routing runs

Routing never runs inside an inventory transaction. A volunteer's claim is checked against distance and deadline rules in `service.secure_execute` *before* `execute()` begins its read-modify-write; stock, capacity and ownership are then re-checked atomically by the board as before.

## How the map draws it

A solid line means `road`. `simulated_road` is dashed and `straight_line` is dotted, and the legend on every map says so. Where road geometry is drawn the legend also carries the OpenStreetMap attribution (ODbL) and says durations are estimated, not live traffic.
