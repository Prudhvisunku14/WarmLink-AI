// Marker vocabulary and clustering for the operations map. Colour is never the only signal: every kind has its own shape and glyph,
// every marker has a text label for assistive technology, and simulated or unverified positions are drawn differently from verified ones.
import { safe } from "../util.js";

export const KINDS = {
  urgent: { label: "Urgent verified requirement", color: "#dc2626", shape: "triangle", glyph: "!", rank: 0, group: "Requirements" },
  verified_need: { label: "Verified requirement", color: "#0f2342", shape: "triangle", glyph: "", rank: 1, group: "Requirements" },
  pending: { label: "Pending verification", color: "#f97316", shape: "diamond", glyph: "?", rank: 2, group: "Requirements" },
  delivery: { label: "Active delivery", color: "#7c3aed", shape: "hexagon", glyph: "→", rank: 3, group: "Operations" },
  supplier: { label: "Supplier with stock", color: "#16a34a", shape: "square", glyph: "▣", rank: 4, group: "Supply" },
  volunteer: { label: "Available volunteer", color: "#0d9488", shape: "circle", glyph: "●", rank: 5, group: "People" },
  shelter: { label: "Shelter", color: "#2563eb", shape: "house", glyph: "", rank: 6, group: "Shelters" },
  supplier_off: { label: "Supplier not available", color: "#6b7280", shape: "square", glyph: "–", rank: 7, group: "Supply" },
  volunteer_off: { label: "Volunteer not available", color: "#6b7280", shape: "circle", glyph: "–", rank: 8, group: "People" },
};
export const LOCATION = {
  verified: "Verified by a Duty Officer", simulated: "Simulated for demonstration", candidate: "Candidate, not verified", approximate: "Approximate (locality level)",
  reported: "Shift location confirmed by the volunteer", unavailable: "Location unavailable",
};
const SHAPE = {
  circle: (c) => `<circle cx="15" cy="15" r="10" fill="${c}"/>`,
  square: (c) => `<rect x="5" y="5" width="20" height="20" rx="4" fill="${c}"/>`,
  triangle: (c) => `<path d="M15 3 L28 26 H2 Z" fill="${c}" stroke-linejoin="round"/>`,
  diamond: (c) => `<path d="M15 2 L28 15 L15 28 L2 15 Z" fill="${c}"/>`,
  hexagon: (c) => `<path d="M8 4 H22 L28 15 L22 26 H8 L2 15 Z" fill="${c}"/>`,
  house: (c) => `<path d="M15 3 L27 13 V26 H3 V13 Z" fill="${c}"/>`,
};

/** SVG for one marker. `location` is the state of its position; anything but verified is visibly marked. */
export function svg(kind, location, simulated, selected) {
  const k = KINDS[kind] || KINDS.shelter;
  const ring = selected ? `<circle cx="15" cy="15" r="14" fill="none" stroke="#0f2342" stroke-width="2.5"/>` : "";
  const dash = simulated ? `<circle cx="15" cy="15" r="14" fill="none" stroke="#111827" stroke-width="1.6" stroke-dasharray="3 2.5"/>`
    : location && location !== "verified" ? `<circle cx="15" cy="15" r="14" fill="none" stroke="#475569" stroke-width="1.4" stroke-dasharray="1.5 2.5"/>` : "";
  const badge = simulated ? `<g><circle cx="25" cy="6" r="5" fill="#111827"/><text x="25" y="8.6" text-anchor="middle" font-size="7.5" font-weight="700" fill="#fff" font-family="Arial,sans-serif">S</text></g>` : "";
  const glyph = k.glyph ? `<text x="15" y="${k.shape === "triangle" ? 22 : 19.5}" text-anchor="middle" font-size="${k.shape === "triangle" ? 13 : 12}" font-weight="700" fill="#fff" font-family="Arial,sans-serif">${k.glyph}</text>` : "";
  return `<svg width="30" height="30" viewBox="0 0 30 30" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false"><g stroke="#fff" stroke-width="2" stroke-linejoin="round">${SHAPE[k.shape](k.color)}</g>${glyph}${ring}${dash}${badge}</svg>`;
}

export const describe = (m) => `${KINDS[m.kind]?.label || "Location"}: ${m.label}. Position: ${LOCATION[m.location] || m.location}${m.simulated || m.operational_simulated ? ". Simulated for demonstration" : ""}.`;

export function icon(L, m, selected) {
  return L.divIcon({ className: "wl-marker", html: svg(m.kind, m.location, m.simulated, selected), iconSize: [30, 30], iconAnchor: [15, 15] });
}

/** The picker's own pin (an inline SVG, so Leaflet's default PNG marker images are never requested). */
export function pinIcon(L) {
  return L.divIcon({ className: "wl-marker wl-pin", iconSize: [28, 38], iconAnchor: [14, 36],
    html: `<svg width="28" height="38" viewBox="0 0 28 38" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false"><path d="M14 2C7.4 2 2 7.3 2 13.8 2 22.6 14 36 14 36s12-13.4 12-22.2C26 7.3 20.6 2 14 2z" fill="#f07a1c" stroke="#fff" stroke-width="2"/><circle cx="14" cy="14" r="4.6" fill="#0f2342"/></svg>` });
}

export function clusterIcon(L, count, top) {
  const k = KINDS[top] || KINDS.shelter;
  const size = count < 10 ? 34 : count < 50 ? 40 : 46;
  return L.divIcon({ className: "wl-cluster", iconSize: [size, size], iconAnchor: [size / 2, size / 2],
    html: `<div class="wl-cluster-in" style="width:${size}px;height:${size}px;border-color:${k.color}"><span>${count}</span></div>` });
}

/** Grid clustering in screen pixels at the current zoom. Pure and cheap (a few hundred markers). Returns [{items, lat, lon}]. */
export function cluster(map, items, cell = 52, minZoomForSingles = 14) {
  if (map.getZoom() >= minZoomForSingles) return items.map((m) => ({ items: [m], lat: m.lat, lon: m.lon }));
  const cells = new Map();
  for (const m of items) {
    const p = map.project([m.lat, m.lon], map.getZoom());
    const key = `${Math.floor(p.x / cell)}:${Math.floor(p.y / cell)}`;
    (cells.get(key) || cells.set(key, []).get(key)).push(m);
  }
  return [...cells.values()].map((g) => ({ items: g, lat: g.reduce((a, b) => a + b.lat, 0) / g.length, lon: g.reduce((a, b) => a + b.lon, 0) / g.length }));
}

export const topKind = (items) => items.reduce((a, b) => ((KINDS[a.kind]?.rank ?? 9) <= (KINDS[b.kind]?.rank ?? 9) ? a : b)).kind;
export const legendHtml = (counts = {}, hidden = new Set()) => Object.entries(KINDS).map(([k, v]) => `<label class="lg"><input type="checkbox" data-layer="${k}" ${hidden.has(k) ? "" : "checked"}>
  <span class="lg-ic">${svg(k, "verified", false, false)}</span><span class="lg-t">${safe(v.label)}</span><span class="lg-n">${counts[k] ?? 0}</span></label>`).join("");
