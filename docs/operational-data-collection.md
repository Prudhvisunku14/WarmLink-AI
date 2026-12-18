# Operational data collection (Phase 4.5)

WarmLink never fills in operational numbers. Everything the dashboards show about stock, demand, volunteers, routes and deliveries was entered by a person (or imported from a file a person supplied) and confirmed. This page is the workflow for collecting it.

## Readiness section (Command Centre)

"Operational data readiness" lists six categories, derived on the server from board records (`operations.readiness`, returned in `state.ops.readiness`):

| Category | Counted from | Form | Missing means |
|---|---|---|---|
| Verified blanket inventory | `hubs` (physical counts) | Record count | stock unknown (not zero) |
| Confirmed shelter requests | `sites` (shelter-confirmed needs) | Record request | demand unknown (not zero) |
| Volunteer availability | `volunteers` | Register availability | no volunteer can be matched |
| Eligible direct routes | `rides` | Confirm route | no route offer |
| Open pickups | `pickups` with status open | Post pickup | nothing for volunteers to claim |
| Delivery confirmations | receipts and delivered history | Confirm receipt (from Delivery Tracking) | nothing delivered or acknowledged |

Per category: confirmed record count, last verification time, missing mandatory information, expired information, next action, button to the existing form, link to its page. Status is Missing (none recorded), All expired, Needs attention, or Confirmed. Missing information is shown as "Unknown" and "Never", never as zero.

Mandatory-information notes are limited to what the board genuinely records: a count without an organisation, a request not linked to an official shelter code. Fields the forms already require cannot be missing.

## Recommended order

1. **Inventory**: take a physical count at each collection point (Record count). Add an expiry (valid-until) the team will honour.
2. **Requests**: phone each shelter, choose it from the official list, record the quantity it confirms and until when. Never copy attendance.
3. **Volunteers**: register a code, capacity, and availability window. Codes only.
4. **Routes / pickups**: a volunteer confirms a collection point, shelter, capacity and window, or a coordinator posts a shared pickup.
5. **Deliveries**: confirm pickup and shelter receipt as they happen.

For bulk entry of records you already hold, use [real data import](real-data-import.md).

## Data provenance

| Displayed metric | Origin | Label in the UI | Notes |
|---|---|---|---|
| Monitored shelters, reports, attendance, missing, follow-up tiers | DUSIB night report (public) | Live public data | attendance is people reported, never blanket demand |
| Coldest hour tonight | Open-Meteo forecast (public) | Live public data | |
| Confirmed on hand, available, reserved, in transit | physical counts and reservations on the board | Verified operational | unknown until a count exists |
| Confirmed outstanding demand | shelter-confirmed requests | Verified operational | unknown until a request exists |
| Volunteers available, route offers | volunteer-entered records | Verified operational | codes only |
| Readiness table | board records | Verified operational / Missing / Expired | no estimates |
| Maximum assignable, criticality, worst remaining, blankets at risk | optimiser over confirmed records | Derived optimisation | exact only when proven, else a range |
| Backup options and their checks | optimiser, forced-cover solves | Derived optimisation | read-only; nothing assigned |
| Travel between collection point and shelter | none | Travel feasibility unverified | "Time-window eligible; travel feasibility unverified." |
| Why a volunteer is ineligible | board records and clock | Derived optimisation | active delivery, capacity, window |
| Conflicts, rejected writes | write-conflict log | Verified operational | outside the board |

## Locations and travel

Public shelter records carry **no coordinates**. The live DUSIB page and the recorded fixtures contain the columns Nightshelter Type, Locations, Capacity, Last Day and Last Night, and no latitude, longitude, map link or address anchor. WarmLink therefore does not geocode, guess or invent positions, and it does not infer travel time from names.

- Verified coordinates are supported only as optional numeric `lat`/`lon` on a collection point or shelter *when a coordinator genuinely holds them*. The analysis reads them for a straight-line distance only (`straight_line_km`), and never converts that to a travel time. Entry of coordinates is not yet in a form: this is a documented extension point, and no coordinate is stored today.
- Every pickup, route and backup option is labelled **"Time-window eligible; travel feasibility unverified."**

### Road-routing options (not integrated, nothing sent externally)

| Option | Key needed | Limits (as publicly documented, verify before use) | Privacy |
|---|---|---|---|
| OSRM public demo server | no | demonstration use only, no uptime or volume guarantee | locations sent to a third party |
| OpenRouteService (hosted) | free API key | daily request quotas on the free plan | locations and key sent to a third party |
| Self-hosted OSRM or Valhalla | no | needs an OpenStreetMap extract and a server (memory-heavy) | locations stay on your infrastructure |
| Amazon Location Service routes | AWS account | pay per request | locations processed by AWS in your account |
| Google Routes | billing account | pay per request, terms restrict caching | locations sent to Google |

Any hosted service receives collection-point and shelter locations. Those are private operational locations, so none is called without explicit approval. Recommended later step: self-hosted OSRM or Amazon Location Service, with coordinates the coordinator has verified.

## What this build does not do

No authentication yet, so import and all forms trust the local coordinator. No automatic geocoding. No deletion of fixtures or tests. Real positive tests of the import and optimiser need authorised records (see the test report).
