# Leaflet 1.9.4 (vendored)

* Files: `leaflet.js`, `leaflet.css`, `LICENSE` (BSD 2-Clause, Copyright (c) 2010-2023 Volodymyr Agafonkin, (c) 2010-2011 CloudMade).
* Source: https://unpkg.com/leaflet@1.9.4/dist/ (downloaded once; not fetched at run time, not loaded from a CDN).
* Integrity (matches the hashes published by leafletjs.com for 1.9.4):
  * `leaflet.js`  sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=
  * `leaflet.css` sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=
* Not vendored: Leaflet's PNG images (layer switcher and default marker). WarmLink draws its own SVG markers and controls, so those
  files are never requested, and the server serves only `.js`, `.css` and `.html` from `web/`.
* Loaded lazily by `web/map/providers.js` the first time a map is shown.
