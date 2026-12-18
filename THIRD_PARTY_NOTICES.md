# Third-party notices

WarmLink AI itself has no third-party Python packages. The following assets and data are used or referenced.

| Item | Where | Licence and attribution |
|---|---|---|
| **Leaflet** (map library) | `web/vendor/leaflet/` (vendored, unmodified) | BSD 2-Clause, © 2010-2023 Volodymyr Agafonkin, © 2010-2011 CloudMade. Full text in `web/vendor/leaflet/LICENSE` |
| **OpenStreetMap** map tiles (optional; the browser requests them unless `--map-tiles none`) and road data (optional, downloaded by `tools/setup_road_network.py`) | not stored in the repository | © OpenStreetMap contributors, [Open Database Licence 1.0](https://www.openstreetmap.org/copyright). Credited on the route map. The road extract comes from the BBBike "New Delhi" extract service |
| **Open-Meteo** weather forecast | fetched at run time; a recorded sample in `tests/fixtures/` | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), "Weather data by Open-Meteo.com" |
| **DUSIB night-shelter occupancy report** | fetched at run time; minimised recorded pages in `tests/fixtures/` | Public report of the Delhi Urban Shelter Improvement Board. Only shelter code, name, type, capacity and attendance are kept. Figures may lag or be revised by the publisher |
| **OSRM** (optional routing engine) | not included; `tools/osrm_docker.py` runs the public `ghcr.io/project-osrm/osrm-backend` image on your machine | BSD 2-Clause (Project OSRM) |
| **Nominatim** geocoder | off by default; one shelter at a time when an officer enables it | OpenStreetMap data (ODbL); the public service's usage policy applies |

The repository has no licence file yet: a licence for WarmLink AI's own code has not been chosen by the team. Until one is added, all rights are reserved by the authors.
