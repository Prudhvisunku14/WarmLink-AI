# Location, map and privacy

## Demand Map (`#demandmap`)

* **The Demand Map plots officer-verified coordinates only.** The DUSIB report carries no coordinates, so a fresh install has none and this map says so: "Location not verified", a legend, and the searchable shelter list as the fallback. The Demand Map never plots a guess and never places a marker at a default point. Other maps (the operations map and the route maps) can also draw positions of weaker quality, but each is labelled with its state (see the table below).
* An officer records a location for a DUSIB shelter or a registered collection point with: latitude and longitude as numbers inside the Delhi region (28.3–29.0 N, 76.7–77.5 E), a source from a fixed list (official publication, field survey, confirmed by the organisation, other documented source), a description of how it was checked, and an attestation. Who and when are stored and shown. A location can be removed.
* Markers: red urgent verified shortage, orange pending request, green collection point with verified free stock, blue known shelter, purple active delivery. Clusters, kind filters, an info panel, a last-updated time and a list view (also a screen-reader fallback) are provided.
* **Citizen-report locations are never plotted** and never leave the officer interface. A request whose shelter has no verified coordinates is listed under "cannot be plotted".
* The **Demand Map** is a self-contained SVG scaled to the recorded points. It does not use Leaflet, loads no tiles and contacts no outside service, whatever `--map-tiles` is set to.

### Coordinate states (what a position on any map means)

A position always carries one of these states, and the screens show it. Only an officer can create `verified`; nothing in the pipeline can. Details: [geocoding-pipeline](geocoding-pipeline.md).

| State | Meaning | Where it can appear |
|---|---|---|
| `verified` | A Duty Officer attested the position, with a source, time and method | Every map, including the Demand Map (the only state it plots) |
| `candidate` | A geocoder returned a match that has not been checked on the ground; an officer must choose between ambiguous matches | Operations and route maps, marked as unverified |
| `approximate` | Locality level only (the centre of a named locality, possibly 1 to 3 km from the real place) | Operations and route maps in Live Mode, marked as approximate |
| `simulated` | A Demo Mode point near a locality centre, **not** the real position of the shelter | Demo Mode only, marked as simulated |
| `reported` | A supplier's or volunteer's own position, given by its owner and not verified | Officer views |
| `unavailable` | No match; the shelter is listed but not drawn | Lists only |

A route's accuracy is the weaker of its two endpoints.

### Leaflet, map tiles and the no-tile option (current behaviour)

* **Leaflet is vendored and used.** The application ships Leaflet in `web/vendor/leaflet/` (BSD 2-Clause, unmodified; see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)) and loads it from its own origin, so installing needs no package download and no CDN is used. The operations map and location picker (`web/map/opsmap.js`) and the route maps (`web/map/routemap.js`) use it; the Demand Map does not. Leaflet's default marker images are never requested; markers are inline SVG.
* **Tiles are chosen by the server** with `--map-tiles` (see `run.py`), and the browser can use only what the server allows:

  | Setting | What the browser does | Content-Security-Policy `img-src` |
  |---|---|---|
  | `osm` (default) | Requests OpenStreetMap tiles for the area on screen from `tile.openstreetmap.org`, with the OpenStreetMap attribution visible. WarmLink does not pre-fetch or cache tiles | `'self' data:` plus that one host |
  | `none` | Makes **no external map request**. Markers are drawn on a plain background with local locality labels | `'self' data:` only |
  | `amazon-location` | Not configured: an inert placeholder in `web/map/providers.js`; nothing is requested and it falls back to `none` | not applicable |

  Start the server with, for example, `py -3.12 run.py --demo --map-tiles none` for the no-tile mode.
* **Why tiles are a privacy question.** Every tile request tells a third party which area someone is looking at, which for shelter and request locations is sensitive; the `none` setting and the tile-free Demand Map exist for that reason. The server prints which background is in use when it starts.
* **If tiles or the library cannot load** (no internet, a blocked host, or a failed script) every marker is still shown; nothing else in the interface depends on a map background.
* **`--offline` is a different option.** It makes a Demo Mode start use the recorded DUSIB and weather fixture instead of fetching them. It does not change tiles: with the default `osm` setting and no internet, the background simply does not load. Use `--map-tiles none` for a map that makes no external request.
* **A limit that remains.** OpenStreetMap's public tile servers are meant for light use under their [tile usage policy](https://operations.osmfoundation.org/policies/tiles/), and a production deployment should use a self-hosted or commercially agreed tile source and add only that origin to `img-src`.

## Information classes and who can read them

| Data | Stored | Visible to |
|---|---|---|
| Request details (organisation, quantities, reason, designation) | `requests` | Duty Officers; the requester sees status and figures through the tracking code |
| Contact details (requests, reports) | `contacts`, separate table | Duty Officers, one request at a time, each view audited |
| Citizen report details | `reports` | Duty Officers |
| Tracking codes | hashed (SHA-256) | nobody; derived from a server secret |
| Shelter-link tokens | hashed | nobody; the raw link is shown once to its creator |
| Verification history | `events` (append-only) | Duty Officers; a small public subset feeds the tracking timeline |
| Verified coordinates | `coords` | Duty Officers |

Public endpoints (`/api/public/*`) read and write nothing else: no accounts, sessions, board or other requests.

## Controls

* Server-side validation for every field; size limits (6 KB on public bodies, 4 KB on officer demand actions); same-origin JSON only; per-address hourly limits and a daily global limit; honeypot; minimum fill time; exact-retry idempotency; output always escaped (`safe()` in the UI, JSON elsewhere); strict CSP with no inline script or external resource.
* Generic public errors. Wrong reference and wrong tracking code are indistinguishable. No stack traces.
* Raw tokens and contact details are never written to the server log (the HTTP server's request logging is switched off, and nothing in the demand code prints a submission) and never appear in URLs after load: the confirmation page removes the token from the address with `history.replaceState`.
* No plaintext password or authentication token is placed in browser storage. The public forms use no storage at all.
* RBAC: every `/api/demand/*` endpoint is Duty Officer only in `ENDPOINTS`; tests assert it.

## Retention

| Item | Removed |
|---|---|
| Citizen report details | 30 days after closure, at the latest 60 days after submission (area, type, assistance and people count remain) |
| Contact details | 30 days after the request or report is closed, at the latest 180 days after submission |
| Request records and events | kept as the audit trail of a verification decision |

Removal is automatic (`purge()`), recorded as an event and tested.

## Phase 5A: positions of suppliers, volunteers and shelters

* The browser's location is requested only after the person presses "Use my current location" and confirms; it is never requested in the background and never tracked.
* A supplier sets the position of their own collection point; a volunteer sets one **shift-scoped** location that expires with the shift and can be removed at once. Only Duty Officers see these positions.
* Citizen-report locations are not shown on the Live Operations Map and are not geocoded.
* No external geocoder is enabled by default; the public Nominatim service is never queried in bulk. The default map background makes the visitor's browser contact `tile.openstreetmap.org` (origin-only referrer); `--map-tiles none` avoids that.
See [geographical-intelligence](geographical-intelligence.md) and [geocoding-pipeline](geocoding-pipeline.md).

## Phase 5B.1: locations, routes and what a volunteer sees before claiming

| Rule | How it is enforced | Test |
|---|---|---|
| **No precise distance from a hidden collection point before a claim.** A volunteer sees a **distance band** (up to 2, 2 to 5, 5 to 10, 10 to 15, 15 to 20, 20 to 30, more than 30 km) and a time rounded to five minutes, the shelter's *area*, and **no** collection-point name, position, leg or geometry. `km` is the band's upper edge, so two collection points in the same band cannot be told apart. | `route_api.distance_band`, `Routes.mine`, `Routes._recommended_trip` | `tests/test_privacy_5b1.py` (`TestDistanceBands`, `TestWhatAVolunteerSeesBeforeClaiming`), `tests/test_multistop.py` |
| **After a claim or assignment only the authorised journey is shown**, to the volunteer who holds it, and the route geometry only to Duty Officers. | `Routes._active`, `access.volunteer_view` | `test_route_is_shown_only_to_the_volunteer_holding_the_delivery`, `test_the_endpoint_serves_geometry_for_the_map_to_officers_only` |
| **Repeated location updates are restricted.** A volunteer can confirm a shift location at most **6 times per rolling hour** (`429 location_rate` with `Retry-After`). What is stored for this is a count and the time its hour began, never a position. Removing the location does not reset the count. A refused (invalid) request does not use up the allowance. | `geo._spend_location_update` | `TestShiftLocation` |
| **A shift location expires at the shift's end and is then deleted**, not merely flagged. `own_location` removes it when read after the shift ended, and `DemandStore.purge_shift_locations` removes every ended volunteer-confirmed location when the server starts and whenever the officer overview or the reports list is read. Simulated demonstration starting points are not personal data and are left to the demonstration build. | `geo.own_location`, `demand.purge` | `test_the_position_is_removed_when_the_shift_ends`, `test_the_purge_removes_ended_shift_locations_and_keeps_current_ones` |
| **Revocation.** "Remove my location" deletes it at once. The plan then treats the volunteer as having no confirmed starting point: a journey for them is shown as "Starting location not confirmed" and can be assigned only after an officer's recorded manual verification, instead of using an old position. | `geo.set_volunteer_location(clear=True)` | `test_revoking_a_location_removes_it_and_the_plan_no_longer_uses_it` |
| **No location history.** One row per volunteer, replaced on each update, positions rounded to about 100 m, no event written, and after removal no stored row holds the position. | `demand.locations` | `test_no_location_history_is_kept`, `test_a_volunteer_location_writes_no_event` |
| **Simulated coordinates are labelled** everywhere a route is shown (`accuracy`: verified, reported, simulated, approximate, candidate, unavailable). | `route_provider._accuracy` | `test_accuracy_is_the_weaker_endpoint` |
| **No coordinate leaves the machine.** The road graph and every OSRM address are local; Amazon Location and live traffic are inert; the only network request of this phase is the one-off map download, which carries no WarmLink data. | `route_provider.is_loopback_url`, `traffic.LiveTrafficProvider` | `tests/test_osrm_profiles.py`, `tests/test_roads_traffic.py` |
| **Demo is isolated from Live.** Demo storage is a separate folder; demo accounts cannot sign in to the live application; traffic scenarios and the S to Z scenarios exist only behind `--demo` endpoints; Live Mode answers `403 demo_only` / `404`. A demonstration build never creates or opens the live databases. | `demo.prepare` guards, `access.ENDPOINTS` | `tests/test_phase5a.py` (isolation), `tests/test_privacy_5b1.py`, `tests/test_repository_ready.py` |

Not changed: authentication, role permissions, supplier and volunteer ownership, session isolation and request idempotency.

## Known limits

* `demand.sqlite` is not encrypted at rest. Contact details sit in a plain table. Mitigation today: the `official_channel` option stores nothing; contacts live in their own table; officers must attest to each view. Production should use encrypted storage (for example DynamoDB with a customer-managed key) and field-level encryption for `contacts`.
* A localhost link (`http://127.0.0.1:8080/#confirm/…`) works only on the computer running the server. Shelters cannot open it.
* **Public launch of the forms stays disabled** until production hosting with HTTPS, a web application firewall or equivalent rate limiting, abuse monitoring, a data-protection notice approved by the organisation and an agreed retention policy are in place. Local rate limits stop casual abuse, not a determined distributed one.

## Phase 5B: what routing reveals, and to whom

| Information | Duty Officer | Volunteer, before claiming | Volunteer, holding the delivery | Supplier | Public |
|---|:---:|:---:|:---:|:---:|:---:|
| A volunteer's confirmed starting point | Yes | Their own only | Their own only | No | No |
| Collection point name and position | Yes | **No** | Yes, for that delivery | Their own | No |
| Distance and time for a pickup | Exact estimate | Total only, rounded to 1 km and 5 min | Per leg | No | No |
| Why a pickup is not feasible | Full detail | The rule, without distances, times, opening hours or stock figures | — | No | No |
| Another volunteer's route or delivery | Yes | No | No | No | No |

* No position history is kept. Routing uses the one starting point a volunteer confirmed for the current shift; an expired one is not used. There is no GPS tracking, and the delivery timeline changes only when something is recorded.
* Coordinates are not sent to any routing service. The only supported road engine is one on `127.0.0.1`.
* Route maps use the same tile setting as the other maps. With the default `osm` setting the browser requests tiles for the area on screen from OpenStreetMap, which for a route map means the area around the journey. Start with `--map-tiles none` to prevent that.

**Known limit.** Rounding reduces what a volunteer can infer about a hidden collection point but does not eliminate it: someone who repeatedly changes their own starting location and watches the rounded distance could narrow the position down. If that matters for a deployment, show distance bands or rate-limit location changes.
