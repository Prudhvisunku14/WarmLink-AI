// Live Operations Map (Duty Officer only). Markers come only from recorded locations; nothing is guessed. In Demo Mode most
// operational markers are simulated and say so. Distances are straight-line and advisory: they are not travel times and the
// allocation plan does not use them. Citizen-report locations are never shown here.
import { safe, num, when, hour, icon } from "../util.js";
import { officerGet } from "../api.js";
import { S } from "../store.js";
import { tile } from "../components.js";
import { createMap, norm } from "../map/opsmap.js";
import { KINDS, LOCATION, legendHtml, svg as markerSvg } from "../map/markers.js";

export const meta = { title: "Live Operations Map", sub: "Where stock, shelters, requirements, volunteers and deliveries are. Positions are labelled by how they were established." };

const st = { ctl: null, data: null, hidden: new Set(), q: "", loc: "all", urgentOnly: false, selected: null, timer: 0, error: "", lineOn: true };
const demo = () => !!S.pub?.mode?.demo;
const sim = (on = true) => (on && demo() ? ` <span class="sim-chip" title="Simulated for demonstration">Simulated</span>` : "");

const km = (a, b) => {
  const r = Math.PI / 180, h = Math.sin(((b.lat - a.lat) * r) / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(((b.lon - a.lon) * r) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(h));
};

export function render() {
  return `<div class="opsmap" id="opsmap">
    <div class="tile-row" id="omTiles" aria-live="polite"><div class="skeleton-block" aria-busy="true">Loading the map…</div></div>
    <div class="om-grid">
      <details class="om-panel om-left" id="omLeft" open><summary><b>Search, layers and lists</b></summary><div class="om-scroll" id="omLeftBody"></div></details>
      <section class="om-centre" id="omCentre" aria-label="Map of Delhi">
        <div class="om-bar"><div class="om-search"><label class="sr-only" for="omSearch">Search a location</label><input id="omSearch" type="search" placeholder="Search a shelter, code, supplier, volunteer or area" autocomplete="off" aria-controls="omResults"><div class="om-results" id="omResults" role="listbox" hidden></div></div>
          <div class="om-tools"><button type="button" class="btn" data-om="recenter" title="Show all of Delhi">${icon("home")} Recentre</button><button type="button" class="btn" data-om="full" aria-pressed="false" title="Full screen">${icon("expand")} Full screen</button></div></div>
        <div class="om-map-wrap"><div id="omMap" class="om-map" role="application" aria-label="Interactive map. Markers can be reached with the keyboard; a list of the same locations follows the map."></div><div class="om-note" id="omMapNote" hidden></div></div>
        <p class="om-status small muted" id="omStatus"></p>
      </section>
      <details class="om-panel om-right" id="omRight" open><summary><b>Selected location</b></summary><div class="om-scroll" id="omRightBody"><p class="muted small">Select a marker, or search above. Its details and the next sensible actions appear here.</p></div></details>
    </div>
    <div class="om-bottom" id="omBottom"></div>
    <details class="card om-list"><summary><b>List of the locations on the map</b> <span class="muted small">(the same information, without the map)</span></summary><div id="omList" class="table-scroll"></div></details>
  </div>`;
}

function tiles(d) {
  const t = d.tiles;
  const s = demo() ? "simulated" : "";
  return [tile("Available blankets", num(t.available_blankets), s || "counted, unreserved", { tone: "ok", go: "inventory" }),
    tile("Remaining unallocated demand", num(t.outstanding_demand), `${d.ledger?.total_outstanding != null ? `${num(d.ledger.total_outstanding)} outstanding − ${num(d.ledger.committed)} committed` : "confirmed, no delivery yet"}${s ? " · simulated" : ""}`, { go: "verified" }),
    tile("Volunteers free now", `${num(t.available_volunteers)}<span class="muted small"> of ${num(t.volunteers_registered)} registered</span>`, `${num(d.volunteers.free_with_location)} with a usable location${d.volunteers.free_without_location.length ? ` · ${num(d.volunteers.free_without_location.length)} not on the map` : ""}${s ? " · simulated" : ""}`, { go: "volunteers" }),
    tile("Active deliveries", num(t.active_deliveries), s || "reserved or in transit", { go: "deliveries" }),
    tile("Critical shortages", num(t.critical_shortages), s || "verified high or critical", { tone: t.critical_shortages ? "bad" : "", go: "verified" })].join("");
}

// ------------------------------------------------------------------ the left panel
function left(d) {
  const counts = d.counts.by_kind;
  const pri = (d.priority || []).slice(0, 6).map((p) => `<li><button type="button" class="link-btn" data-om-focus="${safe(p.ref)}"><b>${safe(p.name)}</b><span class="muted small"> · ${num(p.shortage)} blankets · ${safe(p.band)}${p.hours_left != null ? ` · ${p.hours_left} h left` : ""}</span></button></li>`).join("");
  const sup = d.markers.filter((m) => m.kind === "supplier").sort((a, b) => b.supplier.available - a.supplier.available).slice(0, 5)
    .map((m) => `<li><button type="button" class="link-btn" data-om-select="${safe(m.id)}"><b>${safe(m.label)}</b><span class="muted small"> · ${num(m.supplier.available)} available</span></button></li>`).join("");
  const vol = d.markers.filter((m) => m.volunteer);
  const free = vol.filter((m) => m.kind === "volunteer");
  const byVeh = {};
  for (const m of free) byVeh[m.volunteer.vehicle || "unknown"] = (byVeh[m.volunteer.vehicle || "unknown"] || 0) + 1;
  const vehicles = Object.entries(byVeh).map(([k, n]) => `<span class="chip">${safe(VEH[k] || k)}: ${n}</span>`).join(" ");
  return `
    <fieldset class="om-fs"><legend>Show on the map</legend><div class="legend-list">${legendHtml(counts, st.hidden)}</div>
      <label class="check"><input type="checkbox" id="omLines" ${st.lineOn ? "checked" : ""}> Delivery routes (straight lines, not roads)</label></fieldset>
    <fieldset class="om-fs"><legend>Filters</legend>
      <label>Position status<select id="omLoc"><option value="all">Any</option>${Object.entries(LOCATION).filter(([k]) => k !== "unavailable").map(([k, v]) => `<option value="${k}" ${st.loc === k ? "selected" : ""}>${safe(v)}</option>`).join("")}</select></label>
      <label class="check"><input type="checkbox" id="omUrgent" ${st.urgentOnly ? "checked" : ""}> Urgent requirements only</label></fieldset>
    <h3 class="om-h">Priority shelters${sim(true)}</h3>${pri ? `<ul class="om-list-ul">${pri}</ul>` : `<p class="muted small">No verified requirement is waiting for blankets.</p>`}
    <h3 class="om-h">Suppliers with most stock${sim(true)}</h3>${sup ? `<ul class="om-list-ul">${sup}</ul>` : `<p class="muted small">No located supplier has stock available.</p>`}
    <h3 class="om-h">Volunteer availability${sim(true)}</h3><p class="small">${num(free.length)} volunteer${free.length === 1 ? " is" : "s are"} free now with a usable location.</p><p class="small">${vehicles || ""}</p>${volCounts(d.volunteers)}
    ${d.unlocated.length ? `<details class="small"><summary>${num(d.unlocated.length)} record${d.unlocated.length === 1 ? "" : "s"} with no recorded location</summary><ul class="om-list-ul">${d.unlocated.slice(0, 30).map((u) => `<li>${safe(u.name)} <span class="muted">· ${safe(u.reason)}</span></li>`).join("")}</ul></details>` : ""}
    <p class="small muted">Each marker shows how its position was established: verified by an officer, simulated, a candidate, approximate, or confirmed by the owner. Only verified positions are treated as the real location.</p>`;
}
function volCounts(v) {
  if (!v) return "";
  const line = (n, t) => `<li><b>${num(n)}</b> ${t}</li>`;
  return `<details class="small" id="omVolCounts"><summary>How volunteers are counted</summary><ul class="om-list-ul">
    ${line(v.registered, "registered on the board")}${line(v.active_shift, "with a shift that has not ended (free, assigned or starting later)")}${line(v.free_now, "free now: on shift and without a delivery")}${line(v.assigned, "currently assigned to a delivery")}${line(v.starts_later, "free, but their shift starts later")}${line(v.shift_ended, "shift already ended")}${line(v.free_with_location, "free now with a usable location (these are the map markers)")}
    </ul>${v.free_without_location.length ? `<p class="muted">Free but not on the map, because no location is confirmed for this shift: ${v.free_without_location.map(safe).join(", ")}.</p>` : ""}
    <p class="muted">Eligibility for a particular pickup is narrower again (capacity, distance, deadlines) and is shown in Route Intelligence.</p></details>`;
}
const VEH = { none: "Walking (no vehicle)", bicycle: "Bicycle", two_wheeler: "Motorcycle or scooter", auto_rickshaw: "Auto-rickshaw", car: "Car", van: "Van", truck: "Small goods vehicle" };

// ------------------------------------------------------------------ the right panel
function row(k, v) { return v === null || v === undefined || v === "" ? "" : `<tr><th scope="row">${k}</th><td>${v}</td></tr>`; }
const q = (n, u = "Not reported") => (n === null || n === undefined ? `<span class="unknown">${u}</span>` : num(n));

function nearest(m, kind, n = 3) {
  return st.data.markers.filter((x) => x.kind === kind && x.id !== m.id).map((x) => ({ x, d: km(m, x) })).sort((a, b) => a.d - b.d).slice(0, n);
}

function details(m) {
  if (!m) return `<p class="muted small">Select a marker, or search above. Its details and the next sensible actions appear here.</p>`;
  const k = KINDS[m.kind];
  const head = `<h3 class="om-title">${safe(m.label)}</h3><p><span class="lg-ic">${markerSvg(m.kind, m.location, m.simulated, false)}</span> ${safe(k.label)}${sim(m.operational_simulated || m.simulated)}</p>`;
  const pos = `<p class="small"><b>Position:</b> ${safe(LOCATION[m.location] || m.location)}${m.location_note ? `<br><span class="muted">${safe(m.location_note)}</span>` : ""}<br><span class="muted">${m.lat.toFixed(5)}, ${m.lon.toFixed(5)}</span></p>`;
  let body = "", next = [];
  if (m.requirement || (m.code && !m.supplier && !m.volunteer && !m.delivery)) {
    const o = m.occupancy || {}, r = m.requirement;
    body = `<table class="kv-table"><tbody>${row("DUSIB code", m.code ? `NS ${safe(m.code)}` : "")}${row("Reported occupancy", o.reported != null ? `${num(o.reported)}${o.capacity ? ` of ${num(o.capacity)} capacity` : ""}` : `<span class="unknown">No report</span>`)}${row("Last reported night", o.date ? safe(o.date) : "")}
      ${r ? row(m.operational_simulated ? "Simulated requirement" : "Requirement", `${safe(r.ref)} · ${safe(String(r.status || "").replace(/_/g, " "))}`) : row("Requirement", "None recorded")}${r ? row("Requested", q(r.requested)) + row("Verified (confirmed)", q(r.verified, "Awaiting verification")) + row("Reserved", q(r.reserved)) + row("In transit", q(r.in_transit)) + row("Fulfilled", q(r.fulfilled)) + row("Outstanding", `<b>${q(r.outstanding)}</b>`) + row("Needed by", r.needed_by ? when(r.needed_by) : "") + row("Urgency", safe(r.urgency || "")) : ""}</tbody></table>`;
    if (m.kind === "pending") next.push(["Open the Verification Queue and confirm this requirement by telephone or in person.", "queue"]);
    else if (r?.outstanding) {
      next.push(["Post a pickup from a supplier with stock, then let a volunteer claim it.", "pickups"]);
      const n = nearest(m, "supplier");
      if (n.length) next.push([`Nearest suppliers with stock (straight-line, advisory): ${n.map(({ x, d }) => `${safe(x.label)} ${d.toFixed(1)} km, ${num(x.supplier.available)} available`).join("; ")}.`, "inventory"]);
    }
    if (m.kind === "shelter") next.push(["No requirement is recorded here. Public occupancy is context, not a request.", ""]);
  } else if (m.supplier) {
    const s = m.supplier;
    body = `<table class="kv-table"><tbody>${row("Organisation", safe(s.organisation))}${row("Area", safe(s.area))}${row("On hand (counted)", q(s.on_hand))}${row("Available", `<b>${q(s.available, s.issue || "Not usable")}</b>`)}${row("Reserved", q(s.reserved))}${row("Posted for pickup", q(s.posted))}
      ${row("Count valid until", s.count_valid_until ? when(s.count_valid_until) : "")}${row("Collection window", safe(s.window))}${s.awaiting_recount ? row("Status", "Awaiting recount after returned goods") : ""}${s.issue ? row("Attention", safe(s.issue)) : ""}</tbody></table>`;
    next.push(["View this collection point's figures in Inventory Overview.", "inventory"]);
    if (s.awaiting_recount || s.issue) next.push(["Ask the supplier to record a fresh count. Stock is not offered until then.", "suppliers"]);
  } else if (m.volunteer) {
    const v = m.volunteer;
    body = `<table class="kv-table"><tbody>${row("Volunteer code", `<b>${safe(m.code)}</b>`)}${row("Vehicle", safe(VEH[v.vehicle] || v.vehicle || "Not stated"))}${row("Carrying capacity", q(v.capacity))}${row("Availability", `${v.from ? hour(v.from) : ""} to ${v.until ? when(v.until) : ""}`)}${row("Status", safe(v.status))}${row("Starting area", safe(v.area))}${row("Maximum travel", v.max_km ? `${v.max_km} km (their own limit)` : "")}</tbody></table>`;
    next.push(["See who could cover this volunteer's pickups in Backup Recommendations.", "backups"]);
  } else if (m.delivery) {
    const x = m.delivery;
    body = `<table class="kv-table"><tbody>${row("Delivery", safe(x.delivery))}${row("Volunteer", safe(x.code))}${row("From", safe(x.from))}${row("To", safe(x.to))}${row("Blankets", `${num(x.quantity)} (${num(x.remaining)} still to deliver)`)}${row("Status", safe(x.status.replace(/_/g, " ").toLowerCase()))}${row("Deliver by", x.deliver_by ? when(x.deliver_by) : "")}</tbody></table>`;
    next.push(["Track this delivery and record receipts in Delivery Tracking.", "deliveries"]);
  }
  const acts = next.length ? `<h4 class="om-h">Next actions</h4><ul class="om-list-ul">${next.map(([t, go]) => `<li>${t}${go ? ` <a href="#${go}">Open</a>` : ""}</li>`).join("")}</ul>` : "";
  return head + pos + `<details class="om-more" open><summary>Details</summary>${body}</details>` + acts;
}

// ------------------------------------------------------------------ the bottom panels
function bottom(d) {
  const act = d.activity.slice(0, 8).map((a) => `<li><span class="muted small">${hour(a.time)}</span> ${safe(a.note)}</li>`).join("");
  const pk = d.pickups.map((p) => `<li><b>${num(p.quantity)}</b> from ${safe(p.hub)} to ${safe(p.site)}<br><span class="muted small">collect by ${when(p.pickup_by)}</span></li>`).join("");
  const ex = d.exceptions.map((e) => `<li><b>${safe(e.driver)}</b> · ${safe(e.status.replace(/_/g, " ").toLowerCase())} · ${num(e.qty)} blankets<br><a class="small" href="#deliveries">Open Delivery Tracking</a></li>`).join("");
  return `<section class="card"><h3>Recent activity${sim(true)}</h3>${act ? `<ul class="om-list-ul">${act}</ul>` : `<p class="muted small">Nothing recorded yet.</p>`}</section>
    <section class="card"><h3>Upcoming pickups${sim(true)}</h3>${pk ? `<ul class="om-list-ul">${pk}</ul>` : `<p class="muted small">No open pickups.</p>`}</section>
    <section class="card"><h3>Delivery exceptions${sim(true)}</h3>${ex ? `<ul class="om-list-ul">${ex}</ul>` : `<p class="muted small">No delivery needs reconciliation.</p>`}</section>`;
}

function listTable(d) {
  const rows = (st.ctl?.visible() || d.markers).slice(0, 400).map((m) => `<tr><td>${safe(KINDS[m.kind].label)}</td><td><b>${safe(m.label)}</b>${m.code && m.kind !== "volunteer" ? `<br><span class="muted small">NS ${safe(m.code)}</span>` : ""}</td><td class="small">${safe(LOCATION[m.location] || m.location)}${m.operational_simulated || m.simulated ? " · simulated" : ""}</td></tr>`).join("");
  return `<table class="dm-table"><thead><tr><th>Type</th><th>Name</th><th>Position</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function filterFn() {
  const t = norm(st.q);
  return (m) => (st.loc === "all" || m.location === st.loc) && (!st.urgentOnly || m.kind === "urgent") && (!t || norm(`${m.label} ${m.code || ""} ${m.supplier?.area || ""} ${m.volunteer?.area || ""}`).includes(t));
}

function paint(d) {
  st.data = d;
  const $ = (id) => document.getElementById(id);
  if (!$("omTiles")) return;
  $("omTiles").innerHTML = tiles(d);
  $("omLeftBody").innerHTML = left(d);
  $("omBottom").innerHTML = bottom(d);
  st.ctl?.update(d);
  $("omList").innerHTML = listTable(d);
  const sel = st.selected ? d.markers.find((m) => m.id === st.selected) : null;
  $("omRightBody").innerHTML = details(sel);
  $("omStatus").innerHTML = `${num(d.counts.markers)} located marker${d.counts.markers === 1 ? "" : "s"}${d.unlocated.length ? `, ${num(d.unlocated.length)} without a location` : ""} · updated ${hour(d.now)} IST · computed in ${d.seconds ?? "?"} s${demo() ? " · <b>operational figures are simulated</b>" : ""}`;
}

async function load() {
  try {
    const d = await officerGet("/api/geo/map");
    st.error = "";
    paint(d);
  } catch (e) {
    st.error = e.message;
    const n = document.getElementById("omStatus");
    if (n) n.innerHTML = `<span class="unknown">Could not refresh the map: ${safe(e.message)}</span>`;
  }
}

export async function mount() {
  clearInterval(st.timer);
  st.ctl?.destroy?.(); st.ctl = null;
  st.selected = null;
  const host = document.getElementById("omMap");
  if (!host) return;
  await load();
  const note = document.getElementById("omMapNote");
  try {
    st.ctl = await createMap(host, {
      config: S.pub?.map, preview: false,
      onSelect: (m) => { st.selected = m ? m.id : null; const b = document.getElementById("omRightBody"); if (b) b.innerHTML = details(m); if (m) document.getElementById("omRight")?.setAttribute("open", ""); },
      onTiles: () => { if (note) { note.hidden = false; note.textContent = "The map background could not be loaded. Markers and lists still work."; } },
      onDraw: ({ visible, total }) => { const l = document.getElementById("omList"); if (l && st.data) l.innerHTML = listTable(st.data); const s = document.getElementById("omMapNote"); if (s && total && !visible) { s.hidden = false; s.textContent = "No marker matches the current filters."; } else if (s && st.ctl?.status.tiles !== "failed") s.hidden = true; },
    });
    st.ctl.setHidden(st.hidden);
    st.ctl.setFilter(filterFn());
    if (st.data) st.ctl.update(st.data);
    if (note && S.pub?.map?.provider === "osm") { /* attribution is drawn by the map itself */ }
  } catch (e) {
    host.innerHTML = `<div class="state-card state-error"><div><h3>The map could not be drawn</h3><p class="muted">${safe(e.message)}. The tiles, lists and details below still show every location.</p></div></div>`;
  }
  st.timer = setInterval(() => { if (!document.getElementById("omMap")) { clearInterval(st.timer); st.ctl?.destroy?.(); st.ctl = null; return; } if (!document.hidden) load(); }, 30000);
  document.addEventListener("fullscreenchange", () => setTimeout(() => st.ctl?.invalidate(), 150));
}

function results(text) {
  const box = document.getElementById("omResults");
  const t = norm(text);
  if (!t || !st.data) { box.hidden = true; box.innerHTML = ""; return; }
  const m = st.data.markers.filter((x) => norm(`${x.label} ${x.code || ""}`).includes(t)).slice(0, 6).map((x) => `<button type="button" role="option" data-om-select="${safe(x.id)}"><b>${safe(x.label)}</b><span class="muted small"> · ${safe(KINDS[x.kind].label)}</span></button>`);
  const g = (st.data.localities || []).filter((x) => norm(x.name).includes(t)).slice(0, 4).map((x) => `<button type="button" role="option" data-om-area="${x.lat},${x.lon}"><b>${safe(x.name)}</b><span class="muted small"> · area (approximate centre)</span></button>`);
  box.innerHTML = [...m, ...g].join("") || `<p class="muted small">Nothing matches. Search is limited to the recorded locations and the area list; no outside service is asked.</p>`;
  box.hidden = false;
}

export function input(e) {
  const t = e.target;
  if (t.id === "omSearch") { st.q = t.value; results(t.value); st.ctl?.setFilter(filterFn()); }
  if (t.id === "omLoc") { st.loc = t.value; st.ctl?.setFilter(filterFn()); }
}

export function click(e) {
  const t = e.target;
  const b = t.closest("[data-om]");
  if (b?.dataset.om === "recenter") { st.ctl?.recenter(); return false; }
  if (b?.dataset.om === "full") {
    const c = document.getElementById("omCentre");
    const on = !(document.fullscreenElement || c.classList.contains("om-full"));
    if (on) {
      if (c.requestFullscreen) c.requestFullscreen().catch(() => c.classList.add("om-full"));
      else c.classList.add("om-full");
    } else {
      c.classList.remove("om-full");
      if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen();
    }
    b.setAttribute("aria-pressed", String(on));
    setTimeout(() => st.ctl?.invalidate(), 200);
    return false;
  }
  if (t.id === "omLines") { st.lineOn = t.checked; st.ctl?.setLines(t.checked); return false; }
  if (t.id === "omUrgent") { st.urgentOnly = t.checked; st.ctl?.setFilter(filterFn()); return false; }
  if (t.dataset?.layer) { if (t.checked) st.hidden.delete(t.dataset.layer); else st.hidden.add(t.dataset.layer); st.ctl?.setHidden(st.hidden); return false; }
  const sel = t.closest("[data-om-select]");
  if (sel) { st.ctl?.select(sel.dataset.omSelect); document.getElementById("omResults").hidden = true; return false; }
  const ar = t.closest("[data-om-area]");
  if (ar) { const [la, lo] = ar.dataset.omArea.split(",").map(Number); st.ctl?.focus(la, lo, 14); document.getElementById("omResults").hidden = true; return false; }
  const fo = t.closest("[data-om-focus]");
  if (fo) { const m = st.data.markers.find((x) => x.requirement?.ref === fo.dataset.omFocus); if (m) st.ctl?.select(m.id); else document.getElementById("omStatus").textContent = "That shelter has no recorded location, so it cannot be shown on the map."; return false; }
  return false;
}
