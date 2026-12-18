# Shelter geocoding pipeline (Phase 5A)

Code: `app/geo.py` (`geocode_shelter`, `run_pipeline`, providers), storage in `DemandStore` (`locations` table, plus the officer-attested `coords` table from Phase 5.5B).

**The DUSIB report contains no coordinates.** A shelter has a position only if (a) a Duty Officer attested one, (b) a pipeline step produced a labelled approximate or candidate point, or (c) Demo Mode produced a simulated one. Nothing in this pipeline can create a "verified" position.

## States

| State | Meaning | Who/what can set it |
|---|---|---|
| `verified` | A Duty Officer attested the position (Phase 5.5B `coords`, with source, time and method) | Officer only (`POST /api/geo/verify`) |
| `candidate` | A geocoder returned a match; not checked on the ground | Pipeline (external provider, officer-initiated) |
| `approximate` | Locality-level only (centre of a named locality) | Pipeline, Live Mode |
| `simulated` | Demonstration point near a locality centre, **not** the shelter's real position | Pipeline, Demo Mode only |
| `unavailable` | No match; the shelter is listed but not drawn on the map | Pipeline, or nothing recorded |

A supplier's or volunteer's own position is stored as `reported` (given by its owner, not verified).

## Steps for one shelter (`geocode_shelter`)

1. **Normalise** the name (`geo.normalise`: case-folded words only, punctuation and repeated spaces removed) and keep the government name and code as given (`original`).
2. **Existing verified record wins**; any stored result is reused unless `force`.
3. **Providers** are consulted in order. The local gazetteer is always consulted. An external provider is consulted only if it is enabled **and** the call was an explicit single officer action (`use_external`).
4. **Validate** every candidate: finite numbers inside the Delhi bounding box (`check_point`); numeric strings are refused.
5. **Ambiguity**: several different matches more than 0.5 km apart ⇒ state `candidate`, flagged for an officer to choose; nothing is picked silently.
6. **Review flag**: every automatic result is flagged for officer review.
7. **Provenance** is stored with the result (provider, original and normalised names, the provider's terms, locality).
8. **Caching** keeps only what the provider's terms allow. Gazetteer results are always cacheable; Nominatim results are stored only per single officer lookup.

## Providers

| Provider | Default | Notes |
|---|---|---|
| Local gazetteer | **enabled** | 28 hand-entered Delhi locality centres, rounded to four decimals, with aliases. They may be **1–3 km** from the true place. Never better than `approximate`. No network |
| Nominatim (OpenStreetMap) | **disabled** | Enabled only with `WARMLINK_GEOCODER=nominatim`; then limited to 1 request per second, an identifying User-Agent, at most 25 lookups per process, restricted to a Delhi viewbox, and **never called from a loop**. The public service must not be bulk-queried |
| Amazon Location Service | **disabled placeholder** | Planned for Phase 5B; nothing is called or configured |

`run_pipeline` (batch) uses **local providers only**: it will never contact the network. No paid API is enabled.

## Demo Mode

In Demo Mode the gazetteer point is offset by a deterministic amount (up to 650 m, derived from the shelter code) so several shelters in one locality do not sit on one point, and the state is `simulated`. The offset is the same on every run. In Live Mode the same call yields `approximate` with no offset.

In the demonstration, 182 of the real DUSIB shelters could be matched to a gazetteer locality and so appear on the map; the rest have no recorded position and are not drawn (they remain in the shelter lists and in the map's location list only if located). That number is a limit of a 28-entry hand-made gazetteer, not a finding about Delhi.

## Officer verification

`POST /api/geo/verify` (Duty Officer only) promotes a stored candidate, approximate, simulated or reported position to a **verified** one. The request must carry an explicit `attested: true` (the officer confirms they checked the location), a `source` from the Phase 5.5B list (official publication, field survey by the team, confirmed by the organisation, other documented source), a written note of how it was checked, and optionally corrected coordinates (validated inside Delhi). The record stores the officer code and time and writes an event. `POST /api/geo/locate` lets an officer place a shelter or collection point by hand, but only as `candidate` or `approximate`, never verified. `POST /api/geo/geocode` runs one lookup for one DUSIB shelter code (the gazetteer; an external provider only if it is enabled and the officer asks for it with `external: true`). Phase 5A has no one-click "verify" button on the map: verification stays a deliberate, documented API/officer action. Geocoder output never overwrites a verified record, and a volunteer's position can never be "verified".

## Privacy

Citizen-report locations are never geocoded and never appear on the map. Volunteer and supplier positions are shown to Duty Officers only (see [geographical-intelligence.md](geographical-intelligence.md)).
