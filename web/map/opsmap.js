// The operations map controller. One implementation serves the full Live Operations Map, the dashboard preview and the small
// location pickers. It knows nothing about screens: callers pass data and get callbacks.
import { loadLeaflet, chooseProvider } from "./providers.js";
import { KINDS, icon, clusterIcon, cluster, topKind, describe, pinIcon } from "./markers.js";

export const DELHI = [[28.40, 76.84], [28.88, 77.35]]; // south-west, north-east: the view every map starts from
const BOUNDS = [[28.28, 76.70], [29.02, 77.52]];       // the map cannot be dragged away from Delhi
export const norm = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

export async function createMap(host, opts = {}) {
  const L = await loadLeaflet();
  const provider = chooseProvider(opts.config);
  const map = L.map(host, {
    zoomControl: true, attributionControl: true, minZoom: provider.minZoom, maxZoom: provider.maxZoom, maxBounds: BOUNDS, maxBoundsViscosity: 0.8,
    scrollWheelZoom: !opts.preview, keyboard: true, zoomSnap: 0.5, worldCopyJump: false, preferCanvas: false,
  });
  map.fitBounds(DELHI);
  const status = { tiles: provider.url ? "loading" : "none", errors: 0, loaded: 0 };
  let tileLayer = null;
  if (provider.url) {
    tileLayer = L.tileLayer(provider.url, { maxZoom: provider.maxZoom, minZoom: provider.minZoom, attribution: provider.attribution, referrerPolicy: "origin", crossOrigin: false, keepBuffer: 1 });
    tileLayer.on("tileload", () => { status.loaded++; status.tiles = "ok"; });
    tileLayer.on("tileerror", () => {
      status.errors++;
      if (status.errors >= 4 && !status.loaded) { status.tiles = "failed"; host.classList.add("no-tiles"); opts.onTiles?.(status); }
    });
    tileLayer.addTo(map);
  } else {
    host.classList.add("no-tiles");
  }
  map.attributionControl.setPrefix(false);
  const layer = L.layerGroup().addTo(map);
  const lines = L.layerGroup().addTo(map);
  const labels = L.layerGroup().addTo(map);
  let data = null, items = [], hidden = new Set(), filter = () => true, selected = null, showLines = true, showLabels = !provider.url;
  const byId = new Map();

  function localityLabels() {
    labels.clearLayers();
    if (!showLabels || !data) return;
    // Names that would print over one already placed are left out at this zoom; zooming in brings them back.
    const placed = [];
    for (const g of data.localities || []) {
      const name = g.name.split(",")[0];
      const p = map.project([g.lat, g.lon], map.getZoom()), w = name.length * 6.2 + 14;
      if (placed.some((q) => Math.abs(q.x - p.x) < (q.w + w) / 2 && Math.abs(q.y - p.y) < 17)) continue;
      placed.push({ x: p.x, y: p.y, w });
      L.marker([g.lat, g.lon], { interactive: false, keyboard: false, icon: L.divIcon({ className: "wl-locality", html: `<span>${name}</span>`, iconSize: [0, 0] }) }).addTo(labels);
    }
  }

  function draw() {
    layer.clearLayers();
    lines.clearLayers();
    items = (data?.markers || []).filter((m) => !hidden.has(m.kind) && filter(m));
    byId.clear();
    for (const m of data?.markers || []) byId.set(m.id, m);
    for (const c of cluster(map, items)) {
      if (c.items.length === 1) {
        const m = c.items[0];
        const mk = L.marker([m.lat, m.lon], { icon: icon(L, m, m.id === selected), title: describe(m), alt: describe(m), keyboard: true, riseOnHover: true, zIndexOffset: 1000 - (KINDS[m.kind]?.rank ?? 9) * 10 + (m.id === selected ? 5000 : 0) });
        mk.on("click", () => api.select(m.id, true));
        mk.on("add", () => { const el = mk.getElement(); if (el) { el.setAttribute("role", "button"); el.setAttribute("aria-label", describe(m)); } });
        mk.addTo(layer);
      } else {
        const top = topKind(c.items);
        const mk = L.marker([c.lat, c.lon], { icon: clusterIcon(L, c.items.length, top), title: `${c.items.length} locations. Activate to zoom in.`, keyboard: true });
        mk.on("click", () => map.fitBounds(L.latLngBounds(c.items.map((m) => [m.lat, m.lon])).pad(0.3), { maxZoom: 15 }));
        mk.on("add", () => { const el = mk.getElement(); if (el) { el.setAttribute("role", "button"); el.setAttribute("aria-label", `${c.items.length} locations, zoom in`); } });
        mk.addTo(layer);
      }
    }
    if (showLines && !hidden.has("delivery")) {
      for (const l of data?.lines || []) L.polyline([l.from, l.to], { color: "#7c3aed", weight: 2, opacity: 0.55, dashArray: "5 6", interactive: false }).addTo(lines);
    }
    opts.onDraw?.({ visible: items.length, total: (data?.markers || []).length });
  }

  map.on("zoomend", () => { draw(); localityLabels(); });
  const api = {
    L, map, provider, status,
    update(next) { data = next; localityLabels(); draw(); },
    setHidden(set) { hidden = set; draw(); },
    setFilter(fn) { filter = fn || (() => true); draw(); },
    setLines(on) { showLines = on; draw(); },
    setLabels(on) { showLabels = on; localityLabels(); },
    visible: () => items,
    marker: (id) => byId.get(id),
    select(id, fromMap = false) {
      selected = id;
      draw();
      const m = byId.get(id);
      if (m && !fromMap) map.setView([m.lat, m.lon], Math.max(map.getZoom(), 15), { animate: true });
      opts.onSelect?.(m || null);
    },
    recenter() { map.fitBounds(DELHI); },
    focus(lat, lon, zoom = 15) { map.setView([lat, lon], zoom, { animate: true }); },
    fit(list) { if (list.length) map.fitBounds(L.latLngBounds(list.map((m) => [m.lat, m.lon])).pad(0.25), { maxZoom: 15 }); },
    invalidate() { map.invalidateSize(); },
    destroy() { map.remove(); },
  };
  return api;
}

/** A small map to pick one position by clicking (suppliers, volunteers, officers). Returns a controller with get/set. */
export async function createPicker(host, { config, lat, lon, onPick }) {
  const L = await loadLeaflet();
  const provider = chooseProvider(config);
  const map = L.map(host, { minZoom: provider.minZoom, maxZoom: provider.maxZoom, maxBounds: BOUNDS, maxBoundsViscosity: 0.8, scrollWheelZoom: false, zoomSnap: 0.5 });
  if (lat != null) map.setView([lat, lon], 15); else map.fitBounds(DELHI);
  if (provider.url) L.tileLayer(provider.url, { maxZoom: provider.maxZoom, minZoom: provider.minZoom, attribution: provider.attribution, referrerPolicy: "origin", crossOrigin: false }).addTo(map);
  else host.classList.add("no-tiles");
  map.attributionControl.setPrefix(false);
  let pin = null;
  const put = (la, lo, move) => {
    if (!pin) { pin = L.marker([la, lo], { icon: pinIcon(L), draggable: true, title: "Chosen position. Drag to adjust.", keyboard: true }).addTo(map); pin.on("dragend", () => { const p = pin.getLatLng(); onPick?.(p.lat, p.lng); }); }
    else pin.setLatLng([la, lo]);
    if (move) map.setView([la, lo], Math.max(map.getZoom(), 15));
    onPick?.(la, lo);
  };
  map.on("click", (e) => put(e.latlng.lat, e.latlng.lng, false));
  if (lat != null) put(lat, lon, false);
  return { map, set: (la, lo) => put(la, lo, true), invalidate: () => map.invalidateSize(), destroy: () => map.remove() };
}
