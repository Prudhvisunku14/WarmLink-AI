# Geographical intelligence (Phase 5A)

What the Duty Officer can see on a map, where each position comes from, who may supply it, and what is never shown.

## The Live Operations Map

Navigation: *Live intelligence → Live Operations Map* (`#opsmap`), plus a compact preview on the Command Centre (`Open Live Operations Map` link). Duty Officers only; the payload comes from `GET /api/geo/map`, computed from the stored records by `geo.ops_map` (about 13 ms for 272 markers in the demonstration).

Layout: five summary tiles on top, search and layers on the left, the map in the centre, the selected location's details and next actions on the right, and recent activity, upcoming pickups and delivery exceptions below. Between 900 and 1560 px the panels sit side by side under a full-width map; below 900 px everything is one column with collapsible panels and the map first (at least 300 px tall). A list of the same locations is always available without the map.

### Marker types (shape and glyph differ, not only colour)

| Kind | Meaning |
|---|---|
| Urgent verified requirement | Shelter with a verified requirement marked urgent (red triangle, exclamation) |
| Verified requirement | Verified, not urgent (dark triangle) |
| Pending verification | Request waiting for an officer to verify (orange diamond, question mark) |
| Active delivery | Delivery assigned or in transit (purple hexagon, arrow); an optional dashed straight line joins source to destination ("straight lines, not roads") |
| Supplier with stock / Supplier not available | Collection point with a position (green square / grey square) |
| Available volunteer / Volunteer not available | Volunteer with a current shift location (teal circle / grey circle) |
| Shelter | DUSIB shelter with a position and no requirement (blue house) |

Simulated positions or figures are drawn with a **dashed ring and an "S" badge** and are labelled "Simulated" in the details. The legend names every colour in words and shows a count per kind. Every marker has an accessible name and can be reached by keyboard.

### Controls

Search (names, codes, areas; no outside lookup), layer toggles, position-status filter (verified, candidate, approximate, simulated), "Urgent requirements only", Recentre on Delhi, Full screen (browser full screen, or an in-page fallback that exits on a second press), clustering of dense areas, and a map picker.

### The details panel

Name, kind, how the position was established, coordinates, relevant figures (stock on hand, available, reserved, outstanding demand, delivery state), and next actions that link to the right screen (for example *Verification Queue* for a pending request). Occupancy is shown as context, never as a blanket request.

## Location states

`verified`, `candidate`, `approximate`, `simulated`, `unavailable` (see [geocoding-pipeline.md](geocoding-pipeline.md)), plus `reported` for a position given by a supplier or volunteer about themselves. The interface never calls anything except an officer-attested position "verified".

## Location management by the people who own a location

| Role | What they can set | Details |
|---|---|---|
| Supplier | The position of **their own** collection point (`POST /api/geo/mylocation`) | Area name and a Delhi PIN (`110xxx`), chosen by browser location, by a map pin, or by typing coordinates. Another supplier's collection point returns 403 (`ownership`) and is audited |
| Volunteer | A **shift-scoped** location with `max_km` (1–60 km) and `shift_hours` (0.5–14 h), stored rounded to about 100 m | Expires with the shift; shown to officers only while valid; "Remove my location" deletes it |
| Duty Officer | Place or verify shelter and collection-point positions | `POST /api/geo/locate`, `POST /api/geo/verify` |

Privacy rules, all enforced server-side and tested:

* The browser's geolocation is requested **only after the user presses "Use my current location"** and ticks the confirmation. There is no continuous tracking and no background request.
* A volunteer's location is one confirmation, never a trail, and expires with the shift. Locations can only be changed by their owner (or, for verification, an officer).
* Citizen-report locations never appear on the map and are not geocoded.
* Coordinates must be finite numbers inside the Delhi bounding box; numeric strings are refused.
* Supplier and volunteer positions are shown to Duty Officers only. The public site shows no operational position.
* Distance on the map is straight-line and advisory. It is never used to declare a delivery feasible.

## Analytics

*Live intelligence → Operations Analytics* (`#analytics`, `GET /api/analytics`) shows figures computed from the stored records on every call (no stored totals, no random values), each with its definition beside it: inventory utilisation, outstanding demand, fulfilment, delivery completion, volunteer capacity by vehicle, supplier contribution and stock, stock versus requirement by locality, requirement progress, volunteer criticality and backup coverage, and 14-day bar charts (blankets confirmed received, deliveries closed, requests received, citizen reports). Every chart built on simulated operations carries a "simulated" chip; each bar has a tooltip and a table follows. On an empty live board the figures are `null` and the page says no count has been recorded yet (a defect found by the Phase 5A tests: it previously failed with HTTP 502 on an empty board; fixed).

See also: [map-architecture.md](map-architecture.md), [location-and-privacy.md](location-and-privacy.md), [role-permissions.md](role-permissions.md).
