// Map provider abstraction (Phase 5A). The rest of the application never names a tile server: it asks for a provider here.
//
//   osm              OpenStreetMap standard tiles. The visitor's browser requests a few tiles from tile.openstreetmap.org
//                    (visible attribution, no bulk downloading, no pre-fetching, no caching by WarmLink). Default.
//   none             No external request at all. Markers on a plain background with local locality labels.
//   amazon-location  Placeholder for Phase 5C (Amazon Location Service). Not configured: nothing is requested.
//
// The server decides which provider is allowed (`--map-tiles`), and the Content-Security-Policy lists only that tile host, so a
// provider that is not enabled could not load even if this file were changed. If the library or the tiles cannot be loaded the
// map still shows every marker; nothing else in the interface depends on a map background.

export const PROVIDERS = {
  osm: {
    id: "osm", label: "OpenStreetMap",
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png", maxZoom: 19, minZoom: 9,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>',
    note: "Map tiles are requested by your browser from tile.openstreetmap.org. Start the server with --map-tiles none to disable this.",
  },
  none: { id: "none", label: "No map background", url: null, maxZoom: 17, minZoom: 9, attribution: "", note: "No external map service is used." },
  "amazon-location": { id: "amazon-location", label: "Amazon Location Service (not configured)", url: null, disabled: true, maxZoom: 17, minZoom: 9, attribution: "", note: "Planned for Phase 5C." },
};

export function chooseProvider(config) {
  const p = PROVIDERS[config?.provider || config?.tiles] || PROVIDERS.none;
  return p.disabled ? PROVIDERS.none : p;
}

let loading = null;

/** Load the vendored Leaflet once. Resolves with `L`, rejects if it cannot be loaded. */
export function loadLeaflet() {
  if (window.L?.map) return Promise.resolve(window.L);
  if (loading) return loading;
  loading = new Promise((resolve, reject) => {
    if (!document.querySelector("link[data-leaflet]")) {
      const css = document.createElement("link");
      css.rel = "stylesheet"; css.href = "vendor/leaflet/leaflet.css"; css.dataset.leaflet = "1";
      document.head.appendChild(css);
    }
    const s = document.createElement("script");
    s.src = "vendor/leaflet/leaflet.js";
    s.onload = () => (window.L?.map ? resolve(window.L) : reject(new Error("Leaflet did not initialise")));
    s.onerror = () => { loading = null; reject(new Error("The map library could not be loaded")); };
    document.head.appendChild(s);
  });
  return loading;
}
