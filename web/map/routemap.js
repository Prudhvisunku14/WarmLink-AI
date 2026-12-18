// Route map (Phase 5B). Draws journeys: starting point -> collection point -> shelter, as two numbered segments.
//
// A line is solid ONLY when a routing engine computed it on a road network. Estimates from the simulation model and
// straight-line distances are dashed, and the legend says which is which, so neither can be read as a road route.
import { loadLeaflet, chooseProvider } from "./providers.js";
import { svg as markerSvg } from "./markers.js";
import { DELHI } from "./opsmap.js";
import { safe, icon } from "../util.js";

export const ROLES = {
  recommended: { label: "Recommended route", color: "#15803d", weight: 5, opacity: 0.95 },
  alternative: { label: "Eligible alternative", color: "#2563eb", weight: 3.5, opacity: 0.75 },
  infeasible: { label: "Infeasible route", color: "#b91c1c", weight: 3, opacity: 0.7 },
  plan: { label: "Planned delivery", color: "#15803d", weight: 3.5, opacity: 0.85 },
  changed: { label: "Assignment that changed", color: "#b45309", weight: 4.5, opacity: 0.95 },
  own: { label: "Your route", color: "#15803d", weight: 5, opacity: 0.95 },
  trip: { label: "Multi-stop trip", color: "#15803d", weight: 5, opacity: 0.95 },
};
const DASH = { road: null, simulated_road: "10 7", straight_line: "2 7", unavailable: "1 9" };
const KIND_TEXT = { road: "Road-network route (solid)", simulated_road: "Estimated, simulation model (dashed). Not a road route", straight_line: "Straight line (dotted). Not a road route" };
const POINT = { start: { kind: "volunteer", label: "Starting point" }, hub: { kind: "supplier", label: "Collection point" }, site: { kind: "shelter", label: "Shelter" } };

/** The frame around a route map: toolbar, map, legend. `id` must be unique on the page. */
export function frame(id, { label = "Route map", tools = true, small = false } = {}) {
  return `<div class="rm" id="${id}">
    ${tools ? `<div class="rm-bar">
      <label class="rm-search"><span class="sr-only">Find a place on this map</span><input type="search" data-rm-search placeholder="Find a place on this map" autocomplete="off"></label>
      <div class="rm-tools"><button type="button" class="btn" data-rm="fit" title="Fit the routes">${icon("pin")} Fit routes</button>
      <button type="button" class="btn" data-rm="recenter" title="Show all of Delhi">${icon("home")} Recentre</button>
      <button type="button" class="btn" data-rm="full" aria-pressed="false" title="Full screen">${icon("expand")} Full screen</button></div></div>` : ""}
    <div class="rm-map${small ? " rm-small" : ""}" data-rm-map role="application" aria-label="${safe(label)}. The same information is given as text next to the map."></div>
    <p class="rm-note" data-rm-note hidden></p>
    <ul class="rm-legend" data-rm-legend></ul>
  </div>`;
}

const line = (color, dash, weight = 3.5) => `<svg width="34" height="10" viewBox="0 0 34 10" aria-hidden="true" focusable="false"><path d="M2 5 H32" stroke="${color}" stroke-width="${weight}" stroke-linecap="round"${dash ? ` stroke-dasharray="${dash}"` : ""}/></svg>`;

/**
 * Attach a map to a frame(). Returns { show(routes, points), fit, destroy, invalidate }.
 *   routes: [{ role, label, segments: [{ n, points: [[lat, lon], ...], kind }] }]
 *   points: [{ type: "start" | "hub" | "site", lat, lon, label }]
 */
export async function mountRouteMap(root, config) {
  const L = await loadLeaflet();
  if (!root.isConnected) return null;
  const host = root.querySelector("[data-rm-map]");
  const note = root.querySelector("[data-rm-note]");
  const provider = chooseProvider(config);
  const map = L.map(host, { minZoom: provider.minZoom, maxZoom: provider.maxZoom, zoomSnap: 0.5, scrollWheelZoom: false, attributionControl: true });
  map.fitBounds(DELHI);
  map.attributionControl.setPrefix(false);
  if (provider.url) {
    let errors = 0, loaded = 0;
    const tiles = L.tileLayer(provider.url, { maxZoom: provider.maxZoom, minZoom: provider.minZoom, attribution: provider.attribution, referrerPolicy: "origin", crossOrigin: false, keepBuffer: 1 });
    tiles.on("tileload", () => loaded++);
    tiles.on("tileerror", () => { if (++errors >= 4 && !loaded) { host.classList.add("no-tiles"); note.hidden = false; note.textContent = "The map background could not be loaded. Routes and markers still work."; } });
    tiles.addTo(map);
  } else host.classList.add("no-tiles");
  const layer = L.layerGroup().addTo(map);
  let bounds = null, places = [];

  const fit = () => { if (bounds?.isValid()) map.fitBounds(bounds.pad(0.18), { maxZoom: 15, animate: false }); else map.fitBounds(DELHI); };

  function show(routes, points) {
    layer.clearLayers();
    places = points;
    const all = [];
    const order = { infeasible: 0, alternative: 1, plan: 2, changed: 3, recommended: 4, own: 4, trip: 4 };
    for (const r of [...routes].sort((a, b) => (order[a.role] ?? 0) - (order[b.role] ?? 0))) {
      const s = ROLES[r.role] || ROLES.plan;
      for (const seg of r.segments) {
        if (!seg.points || seg.points.length < 2) continue;
        L.polyline(seg.points, { color: "#fff", weight: s.weight + 3, opacity: 0.75, interactive: false }).addTo(layer);
        const p = L.polyline(seg.points, { color: s.color, weight: s.weight, opacity: s.opacity, dashArray: DASH[seg.kind] ?? DASH.unavailable, lineCap: "round", className: `rm-line rm-${r.role}` }).addTo(layer);
        if (r.label) p.bindTooltip(safe(`${r.label}, part ${seg.n}`), { sticky: true });
        all.push(...seg.points);
        if (["recommended", "own", "trip"].includes(r.role)) {
          const a = seg.points[Math.floor((seg.points.length - 1) / 2)], b = seg.points[Math.ceil((seg.points.length - 1) / 2) || 1];
          L.marker([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], { interactive: false, keyboard: false, icon: L.divIcon({ className: "rm-seg", html: `<span style="border-color:${s.color}">${seg.n}</span>`, iconSize: [22, 22], iconAnchor: [11, 11] }) }).addTo(layer);
        }
      }
    }
    // Markers. Points at the same position share one marker, so their names never print on top of each other.
    const groups = new Map();
    for (const pt of points) {
      const key = `${pt.lat.toFixed(4)}:${pt.lon.toFixed(4)}`;
      (groups.get(key) || groups.set(key, []).get(key)).push(pt);
    }
    for (const g of groups.values()) {
      const pt = g[0], k = POINT[pt.type] || POINT.site;
      const text = g.map((x) => `${(POINT[x.type] || POINT.site).label}: ${x.label}`);
      const m = L.marker([pt.lat, pt.lon], { title: text.join(". "), alt: text.join(". "), keyboard: true, icon: L.divIcon({ className: "wl-marker", html: markerSvg(k.kind, "verified", pt.simulated, false), iconSize: [30, 30], iconAnchor: [15, 15] }) }).addTo(layer);
      m.bindTooltip(text.map(safe).join("<br>"), { direction: "top", offset: [0, -14] });
      // A numbered stop of a multi-stop trip: the order the shelters are served in, drawn on the marker itself.
      const stops = g.filter((x) => x.n).map((x) => x.n).sort((a, b) => a - b);
      if (stops.length) L.marker([pt.lat, pt.lon], { interactive: false, keyboard: false, icon: L.divIcon({ className: "rm-stop", html: `<span>${stops.join("·")}</span>`, iconSize: [22, 22], iconAnchor: [-2, 28] }) }).addTo(layer);
      all.push([pt.lat, pt.lon]);
    }
    bounds = all.length ? L.latLngBounds(all) : null;
    map.invalidateSize();
    fit();
    const roles = [...new Set(routes.map((r) => r.role))];
    const kinds = [...new Set(routes.flatMap((r) => r.segments.map((s) => s.kind)))].filter((k) => KIND_TEXT[k]);
    const types = [...new Set(points.map((p) => p.type))];
    root.querySelector("[data-rm-legend]").innerHTML = [
      ...types.map((t) => `<li><span class="lg-ic">${markerSvg(POINT[t].kind, "verified", false, false)}</span>${POINT[t].label}</li>`),
      ...roles.map((r) => `<li>${line(ROLES[r].color, null)}${ROLES[r].label}</li>`),
      ...kinds.map((k) => `<li>${line("#44535a", DASH[k], 2.5)}${KIND_TEXT[k]}</li>`),
      ...(kinds.includes("road") ? [`<li class="rm-credit" data-rm-credit>Road geometry &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>, ODbL. Durations are estimated, not live traffic.</li>`] : []),
    ].join("");
  }

  root.addEventListener("click", (e) => {
    const b = e.target.closest("[data-rm]");
    if (!b) return;
    if (b.dataset.rm === "fit") fit();
    if (b.dataset.rm === "recenter") map.fitBounds(DELHI);
    if (b.dataset.rm === "full") {
      const on = !(document.fullscreenElement || root.classList.contains("rm-full"));
      if (on) {
        if (root.requestFullscreen) root.requestFullscreen().catch(() => root.classList.add("rm-full"));
        else root.classList.add("rm-full");
      } else {
        root.classList.remove("rm-full");
        if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen();
      }
      b.setAttribute("aria-pressed", String(on));
      setTimeout(() => { map.invalidateSize(); fit(); }, 250);
    }
  });
  root.addEventListener("input", (e) => {
    if (!e.target.matches("[data-rm-search]")) return;
    const t = e.target.value.trim().toLowerCase();
    if (!t) { note.hidden = true; fit(); return; }
    const hit = places.find((p) => String(p.label).toLowerCase().includes(t));
    note.hidden = !!hit;
    if (hit) map.setView([hit.lat, hit.lon], 14, { animate: false });
    else note.textContent = "No place on this map matches. The search only looks at the places drawn here.";
  });

  return { show, fit, map, invalidate: () => map.invalidateSize(), destroy: () => map.remove() };
}

/** Segments for one journey from provider legs; a leg without geometry is drawn between its end points. */
export function segments(legs, first = 1) {
  return (legs || []).map((leg, i) => ({
    n: first + i, kind: leg.kind,
    points: leg.geometry || (leg.start && leg.destination ? [[leg.start.lat, leg.start.lon], [leg.destination.lat, leg.destination.lon]] : null),
  })).filter((s) => s.points);
}
