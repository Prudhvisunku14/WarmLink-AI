// What-If Simulator (Duty Officer). One hypothetical change, evaluated by the same rules and optimiser as the real
// recommendation. The server computes it from an in-memory copy: nothing on this page assigns, reserves or saves anything.
import { safe, num, when, icon } from "../util.js";
import { officerGet, officerPost } from "../api.js";
import { S } from "../store.js";
import { sectionHead, emptyState } from "../components.js";
import { frame, mountRouteMap } from "../map/routemap.js";
import { mins } from "./routeintel.js";
import { allocStrip } from "../alloc-strip.js";

export const meta = { title: "What-If Simulator", sub: "Try a problem before it happens: see what would still be deliverable. Nothing is saved." };

const VEH = { none: "Walking (no vehicle)", bicycle: "Bicycle", two_wheeler: "Motorcycle or scooter", auto_rickshaw: "Auto-rickshaw", car: "Car", van: "Van", truck: "Small goods vehicle" };
const fresh = () => ({ opts: null, error: "", type: "volunteer_unavailable", form: {}, running: false, result: null, runError: "", compare: false });
let st = fresh();
let rootEl = null, maps = [], owner = "";

const $ = (id) => document.getElementById(id);
const code = (c) => String(c || "").toUpperCase();

export function render() {
  return `<div class="wi" id="wiRoot">
    <div class="wi-banner" role="note">${icon("info")}<div><strong>Hypothetical. This page changes nothing.</strong>
      <p class="small">Results are calculated on a temporary copy of the records. No pickup, reservation, count, delivery or ledger entry is created or altered, and no one is notified.</p></div></div>
    ${allocStrip(true)}
    <div class="wi-grid">
      <section class="card wi-form" aria-labelledby="wiFormH"><h2 id="wiFormH">Scenario</h2><div id="wiForm"><div class="skeleton-block" aria-busy="true">Loading the current records…</div></div></section>
      <section class="wi-out" id="wiOut" aria-live="polite"></section>
    </div>
  </div>`;
}

const val = (k, fallback) => (st.form[k] !== undefined ? st.form[k] : fallback);
const select = (k, label, items) => {
  const cur = String(val(k, items.length ? items[0][0] : ""));
  if (st.form[k] === undefined && items.length) st.form[k] = items[0][0];
  return `<label>${label}<select id="wi-${k}" data-wi="${k}">${items.map(([v, t]) => `<option value="${safe(String(v))}" ${String(v) === cur ? "selected" : ""}>${safe(t)}</option>`).join("")}</select></label>`;
};
const number = (k, label, fallback, attrs = "") => {
  if (st.form[k] === undefined) st.form[k] = String(fallback);
  return `<label>${label}<input id="wi-${k}" data-wi="${k}" type="number" inputmode="numeric" step="1" value="${safe(String(st.form[k]))}" ${attrs}></label>`;
};

function fields() {
  const o = st.opts;
  const vols = o.volunteers.map((v) => [v.code, `${code(v.code)} · carries ${v.capacity}${v.busy ? " · on a delivery" : ""}`]);
  const hubs = o.hubs.map((h) => [h.key, `${h.name} · ${h.free} unreserved`]);
  const sites = o.sites.map((s) => [s.key, `${s.name} · ${s.free} unallocated`]);
  const pickups = o.pickups.map((p) => [p.id, `${p.id} · ${p.qty} blankets to ${p.site}`]);
  switch (st.type) {
    case "volunteer_unavailable": return vols.length ? select("volunteer", "Which volunteer?", vols) : `<p class="muted small">No volunteer is registered.</p>`;
    case "supplier_stock": return hubs.length ? select("hub", "Which collection point?", hubs) + number("quantity", "Unreserved blankets it would have", 0, 'min="0"') : `<p class="muted small">No collection point has a usable count.</p>`;
    case "demand_increase": return sites.length ? select("site", "Which requirement?", sites) + number("quantity", "Additional blankets needed", 50, 'min="1"') + select("hub", "Also add a hypothetical pickup from", [["", "No pickup, demand only"], ...hubs]) : `<p class="muted small">No confirmed requirement is available to increase.</p>`;
    case "deadline_shorter": return pickups.length ? select("pickup", "Which pickup?", pickups) + number("minutes", "Minutes left to deliver it", 90, 'min="5"') : `<p class="muted small">There are no open pickups.</p>`;
    case "supplier_unavailable": return hubs.length ? select("hub", "Which collection point?", hubs) : `<p class="muted small">No collection point has a usable count.</p>`;
    case "route_unavailable": return pickups.length ? select("pickup", "Which pickup?", pickups) + select("leg", "Which part of the journey?", [[2, "Collection point to shelter"], [1, "Volunteer to collection point"]]) : `<p class="muted small">There are no open pickups.</p>`;
    case "backup_available": return select("area", "Starting near", o.areas.map((a) => [a.id, a.name])) + select("vehicle", "Vehicle", o.vehicles.map((v) => [v, VEH[v] || v]).reverse()) + number("capacity", "Carrying capacity (blankets)", 60, 'min="1"');
    default: return "";
  }
}

function scenario() {
  const f = st.form, n = (k) => (/^\d+$/.test(String(f[k]).trim()) ? Number(f[k]) : f[k]);
  switch (st.type) {
    case "volunteer_unavailable": return { type: st.type, volunteer: f.volunteer };
    case "supplier_stock": return { type: st.type, hub: f.hub, quantity: n("quantity") };
    case "demand_increase": return { type: st.type, site: f.site, quantity: n("quantity"), ...(f.hub ? { hub: f.hub } : {}) };
    case "deadline_shorter": return { type: st.type, pickup: f.pickup, minutes: n("minutes") };
    case "supplier_unavailable": return { type: st.type, hub: f.hub };
    case "route_unavailable": return { type: st.type, pickup: f.pickup, leg: Number(f.leg) };
    default: return { type: st.type, area: f.area, vehicle: f.vehicle, capacity: n("capacity") };
  }
}

function paintForm() {
  const host = $("wiForm");
  if (!host) return;
  if (!st.opts) {
    host.innerHTML = st.error ? `<p class="unknown">${safe(st.error)}</p><div class="controls"><button type="button" class="btn" data-wi-reload>Try again</button></div>` : `<div class="skeleton-block" aria-busy="true">Loading the current records…</div>`;
    return;
  }
  host.innerHTML = `<div class="wi-fields">
    <label>What if…<select id="wiType" data-wi-type>${st.opts.scenarios.map((s) => `<option value="${safe(s.type)}" ${s.type === st.type ? "selected" : ""}>${safe(s.label)}</option>`).join("")}</select></label>
    ${fields()}</div>
    ${st.runError ? `<p class="inline-err" role="alert">${safe(st.runError)}</p>` : ""}
    <div class="controls wi-buttons">
      <button type="button" class="btn primary" data-wi-run ${st.running ? "disabled" : ""}>${st.running ? "Calculating…" : "Run Simulation"}</button>
      <button type="button" class="btn" data-wi-compare ${st.result && !st.running ? "" : "disabled"} aria-pressed="${st.compare}">Compare Results</button>
      <button type="button" class="btn" data-wi-reset ${st.running ? "disabled" : ""}>Reset Simulation</button>
    </div>
    <p class="muted small">${safe(st.opts.provider.label)}. Records at board revision ${num(st.opts.revision)}.</p>`;
}

const METRICS = [
  ["blankets", "Assignable blankets", num, "up"], ["covered", "Covered pickups", num, "up"], ["unassigned", "Unassigned blankets", num, "down"],
  ["km", "Total distance", (x) => `${x.toFixed(1)} km`, "down"], ["minutes", "Total journey time", mins, "down"], ["critical_volunteers", "Critical volunteers", num, "down"],
  ["backup_covered", "Pickups with a loss-free backup", num, "up"], ["deadline_violations", "Deadline violations", num, "down"],
];

function delta(k, fmt, better, d) {
  if (!d) return `<span class="wi-d">No change</span>`;
  const good = (d > 0) === (better === "up");
  return `<span class="wi-d ${good ? "good" : "bad"}"><span aria-hidden="true">${d > 0 ? "▲" : "▼"}</span> ${d > 0 ? "+" : "−"}${fmt(Math.abs(d))} <span class="sr-only">${good ? "better" : "worse"}</span></span>`;
}

function sideHtml(side, which) {
  const rows = side.assignments.map((a) => `<li data-wi-assignment="${safe(a.pickup)}"><b>${safe(a.pickup)}</b> · ${safe(code(a.volunteer))} · ${num(a.qty)} blankets${a.minutes !== null ? ` · ${mins(a.minutes)}` : ""}</li>`).join("");
  return `<section class="card wi-side wi-${which}">${sectionHead(which === "before" ? "Before: as recorded now" : "After: hypothetical")}
    ${frame(`wiMap-${which}`, { label: which === "before" ? "Planned routes before the change" : "Planned routes after the change", tools: false, small: true })}
    <h3 class="ri-h">Recommended assignments</h3>${rows ? `<ul class="om-list-ul">${rows}</ul>` : `<p class="muted small">Nothing can be assigned.</p>`}
    ${side.unassigned.length ? `<h3 class="ri-h">Unassigned</h3><ul class="om-list-ul">${side.unassigned.map((u) => `<li><b>${safe(u.pickup)}</b> · ${num(u.qty)} blankets<br><span class="muted small">${safe(u.why)}</span></li>`).join("")}</ul>` : ""}
    <p class="muted small">${side.exact ? "Every figure on this side is proven." : "At least one figure on this side is a bound: a calculation stopped at its time limit."}</p></section>`;
}

function resultHtml() {
  if (st.running) return `<div class="card"><div class="skeleton-block" aria-busy="true">Solving both situations…</div></div>`;
  const r = st.result;
  if (!r) return `<div class="card">${emptyState("No simulation has been run", "Choose a scenario and select Run Simulation. The current plan and the hypothetical plan are then shown side by side.")}</div>`;
  const b = r.before.metrics, a = r.after.metrics;
  const list = (label, xs, f = safe) => `<div><dt>${label}</dt><dd>${xs.length ? xs.map(f).join(", ") : "None"}</dd></div>`;
  return `<section class="card wi-result" data-wi-type-ran="${safe(r.scenario.type)}">
      ${sectionHead(safe(r.title), safe(r.description), `<span class="badge wi-badge">Hypothetical</span>`)}
      <ul class="wi-say">${r.explanation.slice(1).map((s) => `<li>${safe(s)}</li>`).join("")}</ul>
      <div class="table-scroll"><table class="dm-table wi-table"><thead><tr><th>Measure</th><th class="num">Before</th><th class="num">After</th><th>Change</th></tr></thead><tbody>
      ${METRICS.map(([k, label, fmt, better]) => `<tr data-wi-metric="${k}"><th scope="row">${label}</th><td class="num">${fmt(b[k])}</td><td class="num">${fmt(a[k])}</td><td>${delta(k, fmt, better, r.diff[k])}</td></tr>`).join("")}
      </tbody></table></div>
      ${r.changes.length ? `<h3 class="ri-h">Reallocations</h3><ul class="om-list-ul">${r.changes.map((c) => `<li>${safe(c.text)}</li>`).join("")}</ul>` : ""}
      ${r.broken.length ? `<h3 class="ri-h">Current recommendations that would break</h3><ul class="om-list-ul">${r.broken.map((x) => `<li><b>${safe(x.pickup)}</b> with ${safe(code(x.volunteer))}: ${x.reasons.map((y) => safe(y.detail)).join(" ")}</li>`).join("")}</ul>` : ""}
      <h3 class="ri-h">Affected</h3><dl class="wi-affected">${list("Shelters", r.affected.shelters)}${list("Suppliers", r.affected.suppliers)}${list("Volunteers", r.affected.volunteers, (c) => safe(code(c)))}</dl>
      <p class="muted small">Evaluated ${when(r.evaluated_at)}, board revision ${num(r.revision)}. ${safe(r.provider.label)}. ${safe(r.label)}</p>
    </section>
    ${st.compare ? `<div class="wi-compare" id="wiCompare">${sideHtml(r.before, "before")}${sideHtml(r.after, "after")}</div>` : `<p class="muted small wi-hint">Select Compare Results to see both plans on a map, side by side.</p>`}`;
}

async function paintMaps() {
  maps.forEach((m) => m.destroy());
  maps = [];
  const r = st.result;
  if (!r || !st.compare) return;
  const changed = new Set(r.changes.map((c) => c.pickup));
  for (const which of ["before", "after"]) {
    const root = $(`wiMap-${which}`);
    if (!root) continue;
    try {
      const m = await mountRouteMap(root, S.pub?.map);
      if (!m) continue;
      if (!root.isConnected) { m.destroy(); continue; }
      maps.push(m);
      const points = [], routes = [];
      for (const x of r[which].routes) {
        const [s, h, t] = x.points;
        points.push({ type: "start", lat: s[0], lon: s[1], label: code(x.volunteer), simulated: r.demo },
          { type: "hub", lat: h[0], lon: h[1], label: `Collection for ${x.pickup}`, simulated: r.demo }, { type: "site", lat: t[0], lon: t[1], label: `Shelter for ${x.pickup}`, simulated: r.demo });
        routes.push({ role: changed.has(x.pickup) ? "changed" : "plan", label: `${x.pickup}, ${code(x.volunteer)}`,
          segments: [0, 1].map((i) => ({ n: i + 1, kind: r.provider.kind, points: x.geometry[i] || [x.points[i], x.points[i + 1]] })) });
      }
      m.show(routes, points);
    } catch (e) {
      root.querySelector("[data-rm-map]").textContent = "The map could not be drawn. The assignments are listed below.";
    }
  }
}

function paint() {
  if (!$("wiRoot")) return;
  paintForm();
  $("wiOut").innerHTML = resultHtml();
  paintMaps();
}

async function load() {
  const mine = st;
  st.error = "";
  try {
    const o = await officerGet("/api/routes/options");
    if (mine !== st) return;
    st.opts = o;
  } catch (e) {
    if (mine !== st) return;
    st.error = e.message;
  }
  paint();
}

async function run() {
  if (st.running) return;
  const mine = st;
  st.running = true;
  st.runError = "";
  st.result = null;
  st.compare = false;
  paint();
  try {
    const r = await officerPost("/api/routes/simulate", scenario());
    if (mine !== st) return;
    st.result = r;
  } catch (e) {
    if (mine !== st) return;
    st.runError = e.message;
  }
  st.running = false;
  paint();
}

export function mount() {
  const el = $("wiRoot");
  if (!el || rootEl === el) return;
  rootEl = el;
  const who = document.body.dataset.role || "";
  if (owner !== who) { owner = who; st = fresh(); }
  paint();
  load();
}

export function input(e) {
  const t = e.target;
  if (t.matches("[data-wi-type]")) { st.type = t.value; st.form = {}; st.runError = ""; paintForm(); $("wiType")?.focus(); return; }
  if (t.dataset?.wi) st.form[t.dataset.wi] = t.value;
}

export function click(e) {
  const t = e.target;
  if (t.closest("[data-wi-reload]")) { load(); return false; }
  if (t.closest("[data-wi-run]")) { run(); return false; }
  if (t.closest("[data-wi-compare]")) {
    st.compare = !st.compare;
    paint();
    if (st.compare) $("wiCompare")?.scrollIntoView({ block: "start" });
    return false;
  }
  if (t.closest("[data-wi-reset]")) { const opts = st.opts; st = { ...fresh(), opts }; paint(); load(); return false; }
  return false;
}
