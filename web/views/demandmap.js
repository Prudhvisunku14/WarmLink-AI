// Demand Map (Duty Officer). Plots ONLY coordinates that a Duty Officer has recorded and verified. Nothing is
// geocoded, estimated or placed at random. No map tiles and no outside service are used: positions are drawn on a
// plain graticule, so no location (and no area of interest) leaves this server. Leaflet with OpenStreetMap tiles was
// evaluated and not adopted by default: it would need a vendored script, a Content-Security-Policy exception, and every
// pan or zoom would tell a third-party tile server which part of Delhi is being examined (docs/location-and-privacy.md).
// Citizen reports are never plotted. A list view carries the same information for keyboard and screen-reader use.
import { safe, num, icon } from "../util.js";
import { S } from "../store.js";
import { need, slot, loading, failed, empty, pill, refresh, openAction, post, dt, common, opts } from "./demand-core.js";
import { sectionHead } from "../components.js";
import { confirmDialog } from "../portal/ui.js";

export const meta = { title: "Demand Map", sub: "Verified locations only. A location that has not been verified is never guessed." };

const KINDS = {
  urgent: { label: "Urgent verified requirement", color: "#dc2626", rank: 0 },
  pending: { label: "Pending verification", color: "#f97316", rank: 1 },
  verified_need: { label: "Verified requirement", color: "#0f2342", rank: 2 },
  delivery: { label: "Active delivery", color: "#7c3aed", rank: 3 },
  stock: { label: "Verified supplier stock", color: "#16a34a", rank: 4 },
  shelter: { label: "Known shelter location", color: "#2563eb", rank: 5 },
};
const SRC = { official_publication: "Official publication", field_survey: "Field survey by the team", organisation_confirmed: "Confirmed by the organisation", other_documented: "Other documented source" };
const W = 800, H = 520;
const state = { hidden: new Set(), cx: null, cy: null, scale: null, selected: null, key: "" };
let pts = [];

const proj = (lat, lon, lat0) => ({ x: lon * Math.cos((lat0 * Math.PI) / 180), y: -lat });

function fit(d) {
  const m = d.markers;
  const lat0 = m.length ? m.reduce((a, b) => a + b.lat, 0) / m.length : (d.box[0] + d.box[1]) / 2;
  state.lat0 = lat0;
  const P = (m.length ? m : [{ lat: d.box[0], lon: d.box[2] }, { lat: d.box[1], lon: d.box[3] }]).map((x) => proj(x.lat, x.lon, lat0));
  const xs = P.map((p) => p.x), ys = P.map((p) => p.y);
  const dx = Math.max(Math.max(...xs) - Math.min(...xs), 0.04), dy = Math.max(Math.max(...ys) - Math.min(...ys), 0.04);
  state.cx = (Math.max(...xs) + Math.min(...xs)) / 2;
  state.cy = (Math.max(...ys) + Math.min(...ys)) / 2;
  state.scale = Math.min((W * 0.8) / dx, (H * 0.8) / dy);
  state.fit = state.scale;
}

const visible = (d) => d.markers.filter((m) => !state.hidden.has(m.kind));

function screen(m) {
  const p = proj(m.lat, m.lon, state.lat0);
  return { ...m, px: (p.x - state.cx) * state.scale + W / 2, py: (p.y - state.cy) * state.scale + H / 2 };
}

function clusters(list) {
  const out = [];
  for (const m of list.map(screen)) {
    const hit = out.find((c) => Math.hypot(c.px - m.px, c.py - m.py) < 30);
    if (hit) { hit.items.push(m); hit.px = hit.items.reduce((a, b) => a + b.px, 0) / hit.items.length; hit.py = hit.items.reduce((a, b) => a + b.py, 0) / hit.items.length; }
    else out.push({ px: m.px, py: m.py, items: [m] });
  }
  return out;
}

function niceStep(span) { const raw = span / 5; const p = 10 ** Math.floor(Math.log10(raw)); return [1, 2, 5, 10].map((k) => k * p).find((s) => s >= raw) || p; }

function draw(d) {
  const spanX = W / state.scale, spanY = H / state.scale;
  const stepLon = niceStep(spanX), stepLat = niceStep(spanY);
  const cosL = Math.cos((state.lat0 * Math.PI) / 180);
  let grid = "";
  const x0 = state.cx - spanX / 2, y0 = state.cy - spanY / 2;
  for (let X = Math.ceil((x0 / cosL) / stepLon) * stepLon; X * cosL < state.cx + spanX / 2; X += stepLon) {
    const px = (X * cosL - state.cx) * state.scale + W / 2;
    grid += `<line x1="${px}" y1="0" x2="${px}" y2="${H}" class="gl"/><text x="${px + 3}" y="${H - 6}" class="gt">${X.toFixed(2)}°E</text>`;
  }
  for (let Lat = Math.ceil(-(y0 + spanY) / stepLat) * stepLat; -Lat > y0 - 0.0001 && Lat < 90; Lat += stepLat) {
    const py = (-Lat - state.cy) * state.scale + H / 2;
    if (py < 0 || py > H) continue;
    grid += `<line x1="0" y1="${py}" x2="${W}" y2="${py}" class="gl"/><text x="4" y="${py - 3}" class="gt">${Lat.toFixed(2)}°N</text>`;
  }
  const km = niceStep((W * 0.18) / state.scale * 111.32 * cosL);
  const barPx = (km / (111.32 * cosL)) * state.scale;
  const cl = clusters(visible(d));
  const marks = cl.map((c) => {
    if (c.px < -20 || c.px > W + 20 || c.py < -20 || c.py > H + 20) return "";
    if (c.items.length === 1) {
      const m = c.items[0], k = KINDS[m.kind], idx = d.markers.findIndex((x) => x.key === m.key && x.kind === m.kind);
      return `<g class="mk ${state.selected === idx ? "sel" : ""}" data-mk="${idx}" tabindex="0" role="button" aria-label="${safe(k.label)}: ${safe(m.label)}"><circle cx="${c.px}" cy="${c.py}" r="${state.selected === idx ? 12 : 9}" fill="${k.color}" stroke="#fff" stroke-width="2.5"/></g>`;
    }
    const top = c.items.reduce((a, b) => (KINDS[a.kind].rank <= KINDS[b.kind].rank ? a : b));
    return `<g class="mk cl" data-cluster="${c.px.toFixed(1)},${c.py.toFixed(1)}" tabindex="0" role="button" aria-label="${c.items.length} locations, zoom in"><circle cx="${c.px}" cy="${c.py}" r="15" fill="${KINDS[top.kind].color}" stroke="#fff" stroke-width="2.5"/><text x="${c.px}" y="${c.py + 4}" text-anchor="middle" class="ct">${c.items.length}</text></g>`;
  }).join("");
  return `<rect width="${W}" height="${H}" fill="#eaf1fb"/>${grid}${marks}
    <g transform="translate(16 ${H - 30})"><rect width="${barPx}" height="5" fill="#0f2342"/><text y="-4" class="gt">${km} km</text></g>`;
}

function legend() {
  return `<div class="legend" role="group" aria-label="Marker filters">${Object.entries(KINDS).map(([k, v]) =>
    `<label><input type="checkbox" data-kind="${k}" ${state.hidden.has(k) ? "" : "checked"}><span class="dot-k" style="background:${v.color}"></span>${v.label}</label>`).join("")}</div>`;
}

function info(d) {
  const m = d.markers[state.selected];
  if (!m) return `<p class="muted small">Select a marker to see its details and who verified its location.</p>`;
  return `<h3>${safe(m.label)}</h3><p><span class="dot-k" style="background:${KINDS[m.kind].color}"></span> ${safe(KINDS[m.kind].label)}</p><p class="small">${safe(m.detail)}</p>
    <p class="small muted">Location verified by ${safe(m.verified_by)} on ${dt(m.verified_at)}.<br>Source: ${safe(m.source)}.<br>${m.lat.toFixed(5)}, ${m.lon.toFixed(5)}</p>`;
}

function listView(d) {
  const rows = d.markers.map((m, i) => `<tr><td><span class="dot-k" style="background:${KINDS[m.kind].color}"></span> ${safe(KINDS[m.kind].label)}</td><td><b>${safe(m.label)}</b><br><span class="muted small">${safe(m.detail)}</span></td><td class="muted small">${safe(m.verified_by)} · ${dt(m.verified_at)}</td></tr>`).join("");
  const missing = d.unlocated.map((u) => `<tr><td>${pill(u.status)}</td><td><b>${safe(u.name)}</b><br><span class="muted small">${safe(u.ref)}${u.code ? ` · NS ${safe(u.code)}` : ""}</span></td><td><span class="unknown">${safe(u.reason)}</span></td></tr>`).join("");
  return `<details class="card" open><summary><b>List view</b> <span class="muted small">(same information, without the map)</span></summary>
    ${rows || missing ? `<div class="table-scroll"><table class="dm-table"><thead><tr><th>Type</th><th>Location</th><th>Verification</th></tr></thead><tbody>${rows}${missing}</tbody></table></div>` : `<p class="muted small">Nothing to list yet.</p>`}</details>`;
}

function coordsCard(d) {
  const rows = d.coords.map((c) => `<tr><td><code>${safe(c.key)}</code></td><td>${c.lat}, ${c.lon}</td><td>${safe(SRC[c.source] || c.source)}</td><td class="muted small">${safe(c.by)} · ${dt(c.time)}</td><td><button type="button" class="btn" data-del-coord="${safe(c.key)}">Remove</button></td></tr>`).join("");
  return `<section class="card">${sectionHead("Verified locations", "Record a location only after checking it. Each one keeps its source and who verified it.", `<button type="button" class="btn primary" data-add-coord>${icon("plus")} Record a location</button>`)}
    ${rows ? `<div class="table-scroll"><table class="dm-table"><thead><tr><th>Record</th><th>Latitude, longitude</th><th>Source</th><th>Verified</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>` : empty("No verified locations recorded", "The DUSIB report has no coordinates, so none are shown. Record a shelter's or collection point's location once you have verified it.")}</section>`;
}

function coordForm() {
  const rows = S.pub?.shelters?.rows || [];
  const hubs = Object.entries(S.board?.hubs || {});
  openAction({
    title: "Record a verified location", hint: "Latitude 28.3 to 29.0 and longitude 76.7 to 77.5 (Delhi). Enter coordinates you have actually checked.",
    fields: `<label>Record type<select name="kind" id="coordKind"><option value="shelter">DUSIB shelter</option><option value="hub">Collection point (supplier stock)</option></select></label>
      <label>Shelter<input name="shelter" list="coordShelters" placeholder="Type a name or code" autocomplete="off"></label>
      <datalist id="coordShelters">${rows.map((r) => `<option value="${safe(r.code)} — ${safe(r.name)}"></option>`).join("")}</datalist>
      <label>Collection point<select name="hub"><option value="">Choose…</option>${hubs.map(([k, h]) => `<option value="${safe(k)}">${safe(h.name)}</option>`).join("")}</select></label>
      <div class="two"><label>Latitude<input name="lat" type="number" step="any" min="28.3" max="29" required></label><label>Longitude<input name="lon" type="number" step="any" min="76.7" max="77.5" required></label></div>
      <label>Source<select name="source" required><option value="">Choose…</option>${opts(SRC)}</select></label>
      <label>How it was checked<input name="note" maxlength="160" required placeholder="For example: visited on 18 Dec, read from the gate"></label>`,
    attest: "I have checked that this location is correct.", submit: "Save location",
    run: async (v) => {
      const kind = v.kind;
      const key = kind === "shelter" ? (v.shelter.match(/^\s*(\d{1,6})/) || [])[1] : v.hub;
      if (!key) throw new Error(kind === "shelter" ? "Choose a shelter from the list." : "Choose a collection point.");
      await post("/api/demand/coords", { kind, key, lat: Number(v.lat), lon: Number(v.lon), source: v.source, note: v.note, attested: v.attested }, "Location recorded.");
      state.key = ""; refresh();
    },
  });
}

export function render() {
  const d = need("map", "/api/demand/map");
  const s = slot("map");
  if (!d) return s.status === "error" ? failed(s, "map") : loading("Loading the map…");
  if (state.cx === null || !state.key) { state.key = "fitted"; fit(d); }
  pts = d.markers;
  const have = d.markers.length > 0;
  const note = `<div class="notice-card" role="note">${icon("info")}<div><strong>Verified locations only.</strong><p class="small">No map tiles are loaded and nothing is sent to an outside map service. Citizen reports and exact positions of vulnerable people are never shown. Last updated ${dt(d.now)}.</p></div></div>`;
  const mapBox = have ? `<div class="map-wrap"><div><div class="map-box" id="mapBox"><svg id="mapSvg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Map of verified locations. A list view with the same information follows.">${draw(d)}</svg>
      <div class="map-ctl"><button type="button" class="btn" data-zoom="in" aria-label="Zoom in">+</button><button type="button" class="btn" data-zoom="out" aria-label="Zoom out">−</button><button type="button" class="btn" data-zoom="reset" aria-label="Fit all markers">${icon("layers")}</button></div></div>
      ${legend()}</div><aside class="card" id="mapInfo" aria-live="polite">${info(d)}</aside></div>`
    : `<section class="card">${empty("No verified locations to show", "The public DUSIB report contains no coordinates, and WarmLink never places a marker at a guess. Record a verified location below, or use the searchable shelter list in the meantime.", `<a class="btn primary" href="#intelligence/all">Open the shelter list</a><button type="button" class="btn" data-add-coord>${icon("plus")} Record a location</button>`)}${legend()}</section>`;
  const unl = d.unlocated.length ? `<p class="small muted">${num(d.unlocated.length)} request${d.unlocated.length === 1 ? "" : "s"} cannot be plotted: <b>Location not verified</b> (see the list below).</p>` : "";
  return note + mapBox + unl + listView(d) + coordsCard(d);
}

export function mount() {
  const svg = document.getElementById("mapSvg");
  if (!svg) return;
  let drag = null;
  const redraw = () => { const d = slot("map").data; if (d) { svg.innerHTML = draw(d); } };
  svg.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY, cx: state.cx, cy: state.cy, moved: false }; svg.setPointerCapture(e.pointerId); });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const r = svg.getBoundingClientRect();
    const k = W / r.width;
    if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 4) drag.moved = true;
    state.cx = drag.cx - ((e.clientX - drag.x) * k) / state.scale;
    state.cy = drag.cy - ((e.clientY - drag.y) * k) / state.scale;
    if (drag.moved) redraw();
  });
  svg.addEventListener("pointerup", (e) => {
    const was = drag; drag = null;
    if (was?.moved) return;
    const g = e.target.closest("[data-mk]");
    const c = e.target.closest("[data-cluster]");
    const d = slot("map").data;
    if (g) { state.selected = Number(g.dataset.mk); redraw(); document.getElementById("mapInfo").innerHTML = info(d); }
    else if (c) { const [px, py] = c.dataset.cluster.split(",").map(Number); state.cx += (px - W / 2) / state.scale; state.cy += (py - H / 2) / state.scale; state.scale *= 2; redraw(); }
  });
  svg.addEventListener("wheel", (e) => { e.preventDefault(); state.scale *= e.deltaY < 0 ? 1.2 : 1 / 1.2; redraw(); }, { passive: false });
  svg.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const g = e.target.closest("[data-mk]");
    if (g) { e.preventDefault(); state.selected = Number(g.dataset.mk); redraw(); document.getElementById("mapInfo").innerHTML = info(slot("map").data); }
  });
}

export function click(e) {
  if (common(e, refresh)) return false;
  const t = e.target;
  const z = t.closest("[data-zoom]");
  if (z) {
    const d = slot("map").data;
    if (z.dataset.zoom === "reset") fit(d); else state.scale *= z.dataset.zoom === "in" ? 1.5 : 1 / 1.5;
    document.getElementById("mapSvg").innerHTML = draw(d);
    return false;
  }
  if (t.closest("[data-add-coord]")) { coordForm(); return false; }
  const del = t.closest("[data-del-coord]");
  if (del) {
    confirmDialog("Remove this verified location? Markers using it disappear from the map.", "Remove").then(async (ok) => { if (ok) { await post("/api/demand/coords/remove", { key: del.dataset.delCoord }, "Location removed.").catch(() => {}); state.key = ""; refresh(); } });
    return false;
  }
  if (t.dataset?.kind) {
    if (t.checked) state.hidden.delete(t.dataset.kind); else state.hidden.add(t.dataset.kind);
    const d = slot("map").data;
    document.getElementById("mapSvg") && (document.getElementById("mapSvg").innerHTML = draw(d));
    return false;
  }
  return false;
}
