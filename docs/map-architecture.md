# Map architecture (Phase 5A)

No build step, no package manager. Everything is served by the Python standard-library server from `web/`.

```
web/vendor/leaflet/          Leaflet 1.9.4 (BSD-2-Clause), vendored; subresource-integrity hashes verified against the release
web/map/providers.js         provider abstraction + one-time Leaflet loader
web/map/markers.js           own SVG markers (nine kinds), accessible names, cluster icons, grid clustering, picker pin
web/map/opsmap.js            createMap(): layers, filters, clustering, selection, picker, tile status; used by the full map and the preview
web/map/preview.js           compact Command Centre map (caches /api/geo/map for 30 s)
web/views/opsmap.js          the Live Operations Map screen (tiles, panels, list, search, full screen)
web/views/analytics.js       Operations Analytics screen
web/portal/location.js       supplier / volunteer location panel and dialog
app/geo.py                   gazetteer, location states, geocoding pipeline, location ownership, ops_map payload
app/analytics.py             computed analytics payload
```

## Provider abstraction

The rest of the application never names a tile server. `providers.js` exposes:

| Provider | Status | Behaviour |
|---|---|---|
| `osm` | default | OpenStreetMap standard tiles. The visitor's **browser** requests a few tiles from `tile.openstreetmap.org`; attribution (© OpenStreetMap contributors) is always visible; no bulk download, no pre-fetching, no caching by WarmLink; `referrerPolicy: "origin"` (the tile server sees the page origin, not the path or hash) |
| `none` | `--map-tiles none` | No outside request. Markers on a plain gridded background with locality labels from the local gazetteer |
| `amazon-location` | placeholder | Disabled. Nothing is called, no resource is created. Planned for Phase 5B |

The server decides which provider is allowed. `run.py` adds only that tile host to the Content-Security-Policy `img-src` (`'self' data:` plus `https://tile.openstreetmap.org` for `osm`, nothing more for `none`), so a provider that is not enabled could not load even if the client code were changed. `/api/public` reports `map: {tiles, provider}`.

The OpenStreetMap tile servers are a community resource with a usage policy (identify the application via the referrer, show attribution, no heavy use). The default suits a demonstration and a handful of officers. **It is not a production tile service.** A production deployment should move to a licensed provider (Phase 5B: Amazon Location Service) or self-hosted tiles.

## Failure behaviour

* If the tiles fail (four tile errors and none loaded) the map switches to the gridded background and says "The map background could not be loaded. Markers and lists still work." If Leaflet itself cannot load, an error card says the map could not be drawn and the lists below still show every location. Nothing else in the interface depends on the map.
* Marker data is a single JSON payload. If a refresh fails, the status line says "Could not refresh the map" with the reason (the last good data stays on screen) rather than silently showing an empty map; if the map cannot be drawn at all, an error card says so and points to the lists.
* The list of the same locations (up to 400 rows) is the non-map alternative, and all marker details are reachable by keyboard.

## Marker rendering

Markers are `L.divIcon` elements containing inline SVG (shape + glyph per kind; simulated ones have a dashed ring and an "S" badge), so no marker PNGs are requested and Leaflet's default icon images are never used. Clustering is a simple grid in screen pixels at the current zoom (cells of 52 px; individual markers from zoom 14), recomputed on zoom and pan, which is cheap for a few hundred markers. A cluster takes the outline colour of its highest-ranked kind and shows a count.

## Performance (measured)

| Measure | Result | Conditions |
|---|---|---|
| `/api/geo/map` build | about 13 ms, 156 KB | 272 markers, in-process timing on the demonstration |
| `/api/analytics` build | about 13 ms | demonstration |
| First render of the full map | under 5 s (checked on every browser run; the figure is printed) | headless Chrome on the development machine, `--map-tiles none`, DevTools polling |

These are measurements from simulated data on one machine, not guarantees. They do not include real OpenStreetMap tile loading (tiles are off in automated runs).

## Security notes

* Strict CSP: scripts and styles from `'self'` (style attributes inline allowed as before), images from `'self'`, `data:` and the one allowed tile host; no external scripts, fonts or frames.
* The map endpoints require a Duty Officer session. Supplier and volunteer location endpoints are limited to the caller's own record.
* Every string that reaches the DOM is escaped; coordinates are validated server-side.
