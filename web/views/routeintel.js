// Route Intelligence (Duty Officer). Who can carry which pickup, along what journey, and why. Everything here is derived
// by the server from one snapshot of the records and is read-only; the only action offered is the existing, separately
// authorised "Assign volunteer" command.
import { safe, num, when, icon, clock } from "../util.js";
import { officerGet } from "../api.js";
import { S } from "../store.js";
import { tile, sectionHead, emptyState } from "../components.js";
import { frame, mountRouteMap, segments } from "../map/routemap.js";
import { allocStrip } from "../alloc-strip.js";
import { reallocPanel } from "../realloc-panel.js";

export const meta = { title: "Route Intelligence", sub: "Which deliveries are geographically and operationally feasible, who should carry them, and why." };

const VEH = { none: "Walking", bicycle: "Bicycle", two_wheeler: "Motorcycle", auto_rickshaw: "Auto-rickshaw", car: "Car", van: "Van", truck: "Small goods vehicle" };
const veh = (v) => VEH[v] || (v ? v : "Not recorded");
const code = (c) => safe(String(c || "").toUpperCase());
const kmt = (x) => (x === null || x === undefined ? "—" : `${x.toFixed(1)} km`);
export const mins = (m) => (m === null || m === undefined ? "—" : m < 0 ? `−${mins(-m)}` : m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${String(Math.round(m % 60)).padStart(2, "0")} min`);

const fresh = () => ({ data: null, error: "", loading: false, sel: null, detail: null, detailError: "", detailLoading: false,
  crit: null, critState: "", trips: null, tripsState: "", tripSel: null, back: null, backState: "", cmp: null, cmpState: "", filters: { priority: "all", vehicle: "any", distance: "any", deadline: "any" }, all: false });
let st = fresh();
let map = null, mapFor = null, timer = 0, owner = "";

const $ = (id) => document.getElementById(id);
const here = () => !!$("riRoot");

const STATE = {
  planned: ["sev-ok", "✓", "Planned"],
  contested: ["sev-info", "●", "Eligible, not in the best plan"],
  verify: ["sev-warning", "◆", "Needs verification"],
  infeasible: ["sev-critical", "✕", "No feasible volunteer"],
};
const badge = (k) => { const [c, g, t] = STATE[k] || STATE.verify; return `<span class="badge ri-b ${c}"><span aria-hidden="true">${g}</span> ${t}</span>`; };
const PAIR = { feasible: ["sev-ok", "✓", "Feasible"], needs_verification: ["sev-warning", "◆", "Needs verification"], rejected: ["sev-critical", "✕", "Ruled out"] };
const BACKUP = { feasible: "sev-ok", feasible_capacity_loss: "sev-warning", unverified: "sev-info", timeout: "sev-info", infeasible: "sev-critical" };
const STAGE = { "Optimality proven": "sev-ok", "Feasible solution found": "sev-info", "Bounded result": "sev-warning", "Timed out": "sev-warning", "Insufficient information": "sev-info", "Infeasible": "sev-critical" };

export function render() {
  return `<div class="ri" id="riRoot">
    <div id="riProvider"></div>
    <div id="riStale"></div>
    ${allocStrip(true)}
    ${reallocPanel()}
    <div class="ri-metrics" id="riMetrics" aria-live="polite"><div class="skeleton-block" aria-busy="true">Calculating feasible routes…</div></div>
    <div class="ri-grid">
      <section class="card ri-left" aria-labelledby="riListH"><h2 id="riListH">Open pickups</h2><div id="riFilters"></div><div id="riList" class="ri-list"></div></section>
      <section class="card ri-centre" aria-label="Route map">${frame("riMap", { label: "Map of the selected pickup's routes" })}</section>
      <section class="card ri-right" aria-labelledby="riSelH"><h2 id="riSelH">Selected pickup</h2><div id="riSel"><p class="muted small">Choose a pickup from the list.</p></div></section>
    </div>
    <section class="card" id="riTable" hidden></section>
    <div class="ri-bottom" id="riBottom"></div>
  </div>`;
}

function providerHtml(p) {
  const a = p.assumptions;
  return `<div class="notice-card ri-provider" role="note" data-provider-kind="${safe(p.kind)}">${icon("info")}<div><strong>${safe(p.label)}</strong>
    <p class="small">${p.kind === "road" ? "Routes come from a routing engine hosted on this computer. No live traffic is included." :
      p.kind === "simulated_road" ? `No road-network routing has been run. Distances are straight-line distance × ${a ? a.detour : "a detour factor"}, and times use configured average speeds. No live traffic is included.` :
      "No routing engine is configured. Distances are straight-line lower bounds and no arrival time is claimed, so deliveries stay under manual coordination."}</p>
    ${p.traffic && p.traffic.simulated ? `<p class="small" data-ri-traffic><b>${safe(p.traffic.label)}.</b> ${safe(p.traffic.note)} This is a simulation for the demonstration, not live traffic.</p>` : ""}
    ${a ? `<details class="small"><summary>Assumptions</summary><p>Average speed: ${Object.entries(a.speeds_kmh).map(([k, v]) => `${safe(veh(k))} ${v} km/h`).join(" · ")}. Loading ${a.loading_min} min, handover ${a.handover_min} min.</p></details>` : ""}</div></div>`;
}

function metricsHtml(d) {
  const m = d.metrics;
  const timed = d.provider.has_duration;
  return [
    tile("Open pickups", num(m.open_pickups), `${num(m.posted_blankets)} blankets posted`),
    tile("Geographically eligible volunteers", num(m.eligible_volunteers), `of ${num(m.registered_volunteers)} registered`),
    tile("Feasible deliveries", num(m.feasible_deliveries), `${num(m.planned_blankets)} blankets in the recommended plan`),
    tile("At risk", num(m.at_risk), "planned, with under 2 h to spare or one candidate", { tone: m.at_risk ? "tone-warn" : "" }),
    tile("Total distance", timed ? kmt(m.km) : "—", timed ? "for the recommended plan" : "not estimated without routes"),
    tile("Total journey time", timed ? mins(m.minutes) : "—", timed ? "includes loading and handover" : "no travel time is claimed"),
    tile("Unassigned blankets", num(m.unassigned_blankets), m.unassigned_blankets ? "see the reasons below" : "every posted blanket is planned", { tone: m.unassigned_blankets ? "tone-alert" : "" }),
  ].join("");
}

function filtersHtml(rows) {
  const f = st.filters;
  const vehicles = [...new Set(rows.map((r) => r.vehicle).filter(Boolean))].sort();
  const sel = (k, label, opts) => `<label>${label}<select data-ri-filter="${k}" id="riF-${k}">${opts.map(([v, t]) => `<option value="${safe(v)}" ${f[k] === v ? "selected" : ""}>${safe(t)}</option>`).join("")}</select></label>`;
  return `<div class="ri-filters">
    ${sel("priority", "Priority", [["all", "All"], ["urgent", "Urgent requirements"], ["risk", "At risk"], ["unplanned", "Not in the plan"]])}
    ${sel("vehicle", "Vehicle", [["any", "Any"], ...vehicles.map((v) => [v, veh(v)])])}
    ${sel("distance", "Distance", [["any", "Any"], ["5", "Up to 5 km"], ["10", "Up to 10 km"], ["20", "Up to 20 km"]])}
    ${sel("deadline", "Deadline", [["any", "Any"], ["6", "Within 6 hours"], ["12", "Within 12 hours"], ["24", "Within 24 hours"]])}
  </div>`;
}

function visibleRows() {
  const f = st.filters, now = Date.parse(st.data.calculated_at);
  return st.data.pickups.filter((r) => {
    if (f.priority === "urgent" && !["high", "critical"].includes(String(r.urgency).toLowerCase())) return false;
    if (f.priority === "risk" && !r.at_risk) return false;
    if (f.priority === "unplanned" && r.state === "planned") return false;
    if (f.vehicle !== "any" && r.vehicle !== f.vehicle) return false;
    if (f.distance !== "any" && !(r.km !== null && r.km <= Number(f.distance))) return false;
    if (f.deadline !== "any" && !(Date.parse(r.deliver_by) - now <= Number(f.deadline) * 3600000)) return false;
    return true;
  });
}

function listHtml() {
  if (!st.data.pickups.length) return emptyState("No open pickups", "Post a pickup under Pickup Coordination and it is analysed here.");
  const rows = visibleRows();
  if (!rows.length) return `<p class="muted small">No open pickup matches these filters.</p>`;
  return rows.map((r) => `<button type="button" class="ri-item" data-ri-pickup="${safe(r.id)}" aria-pressed="${st.sel === r.id}">
    <span class="ri-item-h"><b>${safe(r.id)}</b>${badge(r.state)}</span>
    <span class="small">${num(r.qty)} blankets · ${safe(r.hub_name)} → ${safe(r.site_name)}</span>
    <span class="muted small">Deliver by ${when(r.deliver_by)}${r.volunteer ? ` · ${code(r.volunteer)}${r.minutes !== null ? `, ${mins(r.minutes)}` : ""}` : ` · ${num(r.eligible)} eligible`}${r.at_risk ? " · <b>at risk</b>" : ""}</span>
  </button>`).join("");
}

function journeyHtml(j) {
  if (!j) return "";
  const t = (iso) => (iso ? when(iso) : "—");
  return `<ol class="ri-journey" aria-label="Journey times">
    <li><span>Departure</span><b>${t(j.departure)}</b></li>
    <li><span>T1 · travel to the collection point (${mins(j.t1_to_supplier)})</span><b>${t(j.supplier_arrival)}</b></li>
    <li><span>T2 · waiting for it to open</span><b>${mins(j.t2_wait)}</b></li>
    <li><span>T3 · loading (${mins(j.t3_loading)})</span><b>${t(j.pickup_complete)}</b></li>
    <li><span>T4 · travel to the shelter (${mins(j.t4_to_shelter)})</span><b>${t(j.shelter_arrival)}</b></li>
    <li><span>T5 · handover (${mins(j.t5_handover)})</span><b>${t(j.delivery_complete)}</b></li>
    <li class="ri-journey-end"><span>Total</span><b>${mins(j.total_min)}${j.margin_min !== undefined ? ` · ${j.margin_min >= 0 ? `${mins(j.margin_min)} to spare` : `${mins(-j.margin_min)} late`}` : ""}</b></li>
  </ol>`;
}

function selectedHtml() {
  if (st.detailLoading && !st.detail) return `<div class="skeleton-block" aria-busy="true">Calculating this pickup…</div>`;
  if (st.detailError) return `<p class="unknown">${safe(st.detailError)}</p>`;
  const d = st.detail;
  if (!d) return `<p class="muted small">Choose a pickup from the list.</p>`;
  const best = d.candidates.find((c) => c.recommended);
  const alts = d.candidates.filter((c) => !c.recommended && c.status === "feasible").slice(0, 3);
  const leg = d.routes.find((r) => r.role === "recommended")?.legs || [];
  const b = d.backup;
  return `<p><b>${safe(d.pickup)}</b> · ${num(d.qty)} blankets${d.urgent ? ` <span class="badge sev-critical"><span aria-hidden="true">!</span> Urgent</span>` : ""}</p>
    <p class="dl-path"><span><small class="muted">Collect from</small><b>${safe(d.hub.name)}</b></span>${icon("arrow")}<span><small class="muted">Deliver to</small><b>${safe(d.site.name)}</b></span></p>
    <p class="small muted">Collect by ${when(d.pickup_by)} · deliver by ${when(d.deliver_by)}${d.hub.window ? ` · open ${safe(d.hub.window)}` : ""}</p>
    <h3 class="ri-h">Recommended volunteer</h3>
    ${best ? `<div class="ri-rec" data-ri-recommended="${safe(best.code)}"><p><b>${code(best.code)}</b> · ${safe(veh(best.vehicle))} · carries ${num(best.capacity)}</p>
      <p class="small">${safe(best.reason)}</p>
      <dl class="ri-route-info"><div><dt>D1 to collection point</dt><dd>${kmt(best.km_to_supplier)}</dd></div><div><dt>D2 to shelter</dt><dd>${kmt(best.km_to_shelter)}</dd></div><div><dt>Total</dt><dd>${kmt(best.km_total)}</dd></div></dl>
      ${journeyHtml(best.journey)}
      ${leg[0] ? `<p class="muted small">${safe(leg[0].label)}. Calculated ${when(d.calculated_at)}. Position accuracy: ${safe(leg[0].accuracy)}.</p>` : ""}
      <div class="controls"><button type="button" class="btn primary" data-action="assign" data-key="${safe(d.pickup)}" data-ref="${safe(best.code)}">Assign ${code(best.code)}</button></div>
      <p class="muted small">Volunteers normally claim pickups themselves. Assigning asks for a reason and is recorded under your code.</p></div>`
    : `<p class="small">${d.counts.feasible ? `${num(d.counts.feasible)} volunteer${d.counts.feasible === 1 ? " is" : "s are"} eligible on their own, but the best plan across all pickups leaves this one unassigned.` : d.counts.needs_verification ? "No delivery is proved feasible yet. Some volunteers can be coordinated manually after verification." : "No registered volunteer can complete this pickup. The reasons are listed below."}</p>`}
    ${d.closer ? `<details class="small ri-closer" open><summary>Why not the closer volunteer, ${code(d.closer.code)} (${kmt(d.closer.km_to_supplier)} away)?</summary><p>${safe(d.closer.why)}</p></details>` : ""}
    <h3 class="ri-h">Alternatives</h3>
    ${alts.length ? `<ul class="om-list-ul">${alts.map((c) => `<li><b>${code(c.code)}</b> · ${safe(veh(c.vehicle))} · ${c.minutes !== null ? mins(c.minutes) : "time unverified"}<br><span class="muted small">${safe(c.reason)}</span></li>`).join("")}</ul>` : `<p class="muted small">No other volunteer is individually eligible for this pickup.</p>`}
    <h3 class="ri-h">If the volunteer withdraws</h3>
    <p class="small" data-ri-backup-status="${safe(b.status)}">${safe(b.summary)}</p>
    ${b.options.length ? `<details class="small"><summary>Every candidate that was checked (${num(b.options.length)})</summary><ul class="om-list-ul">${b.options.map((o) => `<li><b>${code(o.volunteer)}</b> <span class="badge ri-b ${BACKUP[o.status]}">${safe(o.label)}</span><br><span class="muted">${safe(o.explanation)}</span></li>`).join("")}</ul></details>` : ""}`;
}

function tableHtml() {
  const d = st.detail;
  const rows = st.all ? d.candidates : d.candidates.slice(0, 12);
  const cell = (label, v, cls = "") => `<td data-label="${label}"${cls ? ` class="${cls}"` : ""}>${v}</td>`;
  return `${sectionHead(`Volunteer recommendations for ${safe(d.pickup)}`, `${num(d.counts.feasible)} feasible · ${num(d.counts.needs_verification)} need verification · ${num(d.counts.rejected)} ruled out. “Individually eligible” means the volunteer could do this pickup alone; “assignable” means they are not needed elsewhere in the best plan.`)}
    <div class="table-scroll ri-table-wrap"><table class="dm-table ri-table"><thead><tr>
      <th>Volunteer</th><th>Vehicle</th><th class="num">Capacity</th><th class="num">To supplier</th><th class="num">Supplier to shelter</th><th class="num">Total</th><th class="num">Est. time</th><th class="num">Margin</th><th>Available until</th><th class="num">Free backups</th><th>Result and reason</th>
    </tr></thead><tbody>${rows.map((c) => {
      const [k, g, t] = PAIR[c.status];
      return `<tr data-ri-row="${safe(c.code)}" class="${c.recommended ? "ri-best" : ""}">
        <th scope="row">${code(c.code)}${c.recommended ? `<br><span class="badge ri-b sev-ok">Recommended</span>` : c.status === "feasible" ? `<br><span class="muted small">${c.assignable ? "Assignable" : `Needed for ${safe(c.assigned_elsewhere)}`}</span>` : ""}</th>
        ${cell("Vehicle", safe(veh(c.vehicle)))}${cell("Capacity", num(c.capacity), "num")}${cell("To supplier", kmt(c.km_to_supplier), "num")}${cell("Supplier to shelter", kmt(c.km_to_shelter), "num")}${cell("Total", kmt(c.km_total), "num")}
        ${cell("Est. time", mins(c.minutes), "num")}${cell("Margin", mins(c.margin_min), "num")}${cell("Available until", c.until ? when(c.until) : "Not registered")}${cell("Free backups", c.backup_potential === null ? "—" : num(c.backup_potential), "num")}
        ${cell("Result", `<span class="badge ri-b ${k}"><span aria-hidden="true">${g}</span> ${t}</span><br><span class="small">${safe(c.reason)}</span>${c.status === "rejected" ? `<details class="small"><summary>Detail</summary><ul>${c.reasons.map((r) => `<li>${safe(r.detail)}</li>`).join("")}</ul></details>` : ""}`)}
      </tr>`;
    }).join("")}</tbody></table></div>
    ${d.candidates.length > 12 ? `<div class="controls"><button type="button" class="btn" data-ri-all>${st.all ? "Show the first 12" : `Show all ${num(d.candidates.length)} volunteers`}</button></div>` : ""}`;
}

function comparisonHtml(d) {
  const c = d.comparison, g = c.geographical, w = c.window_only;
  const val = (x) => (x.exact ? `${num(x.blankets)}` : `${num(x.blankets)} to ${num(x.upper)}`);
  return `<section class="card" id="riComparison">${sectionHead("Allocation comparison", "The same open pickups and volunteers, with and without the geographical rules.")}
    <div class="table-scroll"><table class="dm-table"><thead><tr><th>Plan</th><th class="num">Blankets</th><th class="num">Pickups covered</th><th>Status</th></tr></thead><tbody>
      ${w ? `<tr><th scope="row">Time windows and capacity only</th><td class="num">${val(w)}</td><td class="num">${num(w.covered)}</td><td>${w.exact ? "Optimality proven" : "Bounded result"}</td></tr>` : ""}
      <tr><th scope="row">With distance, vehicle and journey time</th><td class="num">${val(g)}</td><td class="num">${num(g.covered)}</td><td>${g.exact ? "Optimality proven" : "Bounded result"}</td></tr>
    </tbody></table></div>
    ${w && d.provider.has_duration && w.blankets > g.blankets ? `<p class="small muted">${num(w.blankets - g.blankets)} blankets look assignable when only time windows are checked, but cannot all be delivered once vehicles, distance limits and journey times are applied.</p>` : ""}</section>`;
}

function unassignedHtml(d) {
  const kind = { contested: "Eligible, not in the best plan", needs_verification: "Needs verification", infeasible: "No feasible volunteer" };
  return `<section class="card" id="riUnassigned">${sectionHead("Unassigned pickups")}
    ${d.unassigned.length ? `<ul class="om-list-ul">${d.unassigned.map((u) => `<li><b>${safe(u.pickup)}</b> · ${num(u.qty)} blankets · ${safe(kind[u.kind] || u.kind)}<br><span class="small muted">${safe(u.why)}</span></li>`).join("")}</ul>` : `<p class="muted small">Every open pickup is in the recommended plan.</p>`}</section>`;
}

function rejectionsHtml(d) {
  const max = Math.max(1, ...d.rejections.map((r) => r.pairs));
  return `<section class="card" id="riRejections">${sectionHead("Rejection reasons", "Volunteer and pickup pairs, counted once for each rule they break.")}
    ${d.rejections.length ? `<ul class="ri-bars">${d.rejections.map((r) => `<li><span>${safe(r.label)}</span><b>${num(r.pairs)}</b><i style="width:${Math.max(2, Math.round((100 * r.pairs) / max))}%" aria-hidden="true"></i></li>`).join("")}</ul>` : `<p class="muted small">No pair was ruled out.</p>`}</section>`;
}

function solverHtml(d) {
  const s = d.solver;
  return `<section class="card" id="riSolver">${sectionHead("Solver status", "Objectives are applied in this order. A later one never gives up anything won by an earlier one.")}
    <ol class="ri-stages">${d.stages.map((x) => `<li data-ri-stage="${safe(x.key)}"><span>${safe(x.label)}</span><span class="badge ri-b ${STAGE[x.status] || "sev-info"}">${safe(x.status)}</span>${x.note ? `<small class="muted">${safe(x.note)}</small>` : ""}</li>`).join("")}</ol>
    <p class="small muted">Last calculated ${when(d.calculated_at)}, board revision ${num(d.revision)}. Routes ${s.matrix_s} s, optimisation ${s.solve_s} s, whole page ${s.total_s} s.</p></section>`;
}

const chip = (a) => (a ? `<span class="an-status" data-state="${safe(a.state)}" data-ri-status="${safe(a.state)}">${safe(a.label)}${a.seconds != null ? ` · ${a.seconds} s` : ""}</span>` : "");
const note = (a) => (a && a.message ? `<p class="small muted">${safe(a.message)}</p>` : "");
const BACK = { covered: ["sev-ok", "Backup available"], coverage_only: ["sev-warning", "Backup, with capacity loss"], unverified: ["sev-info", "Not proven"], none: ["sev-critical", "No backup"],
  not_calculated: ["sev-info", "Not calculated"], not_assigned: ["sev-info", "Not in the plan"] };

function backHtml() {
  let body;
  if (st.backState === "loading") body = `<div class="skeleton-block" aria-busy="true">${safe(st.backStatus?.label || "Calculating")}: testing a replacement for every assigned pickup…</div>`;
  else if (st.backState === "error") body = `<p class="unknown">The analysis could not be loaded.</p>`;
  else if (!st.back) body = `<div class="controls"><button type="button" class="btn" data-ri-back>Calculate backup readiness</button></div>`;
  else {
    const b = st.back, rows = Object.values(b.pickups);
    const t = b.tally || {};
    body = `<p class="small">${chip(b.analysis)} For each pickup in the recommended plan: if its volunteer withdrew, could someone else take it and still leave every other planned delivery in place?
      ${num(t.covered || 0)} covered · ${num(t.coverage_only || 0)} covered with capacity loss · ${num(t.unverified || 0)} not proven · ${num(t.none || 0)} with no backup${t.not_calculated ? ` · ${num(t.not_calculated)} not calculated` : ""}. Calculated in ${b.seconds} s.</p>${note(b.analysis)}
      <div class="table-scroll"><table class="dm-table"><thead><tr><th>Pickup</th><th>Planned volunteer</th><th>Backup readiness</th><th>Best backup</th><th class="num">Backups tested</th></tr></thead><tbody>
      ${rows.map((r) => { const [cls, text] = BACK[r.status] || BACK.unverified; const best = (r.options || []).find((o) => o.status === "feasible" || o.status === "feasible_capacity_loss");
        return `<tr><th scope="row">${safe(r.pickup)}</th><td>${code(r.assigned)}</td><td><span class="badge ri-b ${cls}">${text}</span><br><span class="muted small">${safe(r.summary)}</span></td>
          <td>${best ? `${code(best.volunteer)} <span class="muted small">${best.after != null ? `keeps ${num(best.after)} blankets` : ""}</span>` : "—"}</td><td class="num">${num((r.options || []).length)}</td></tr>`; }).join("")}
      </tbody></table></div>`;
  }
  return `<section class="card ri-wide" id="riBackups">${sectionHead("Backup readiness", "Exact analysis of every assigned pickup on the frozen routes. The recommended plan is already shown above; this is calculated on request and never delays it.")}${body}</section>`;
}

const SPAN = { feasible: "sev-ok", needs_verification: "sev-warning", rejected: "sev-critical" };
const tripFacts = (r, timed) => `<p class="mt-facts small"><span>From <b>${safe(r.hub_name)}</b></span><span>${safe(veh(r.vehicle))} · carries ${num(r.load)} of ${num(r.capacity)} (${num(r.spare)} spare)</span>
  <span>${kmt(r.km)}${timed && r.minutes !== null ? ` · ${mins(r.minutes)}` : ""}</span><span>${r.finish ? `Complete about ${clock(r.finish)} IST` : ""}</span></p>`;

function tripCard(r, d) {
  const timed = d.provider.has_duration;
  const stops = r.stops.map((s) => `<li><span><b>${safe(s.site_name)}</b> <span class="muted small">${num(s.qty)} blankets · ${safe(s.pickup)}</span></span>
    <span class="mt-eta small">${timed ? `${clock(s.arrive)} IST<br><span class="muted">${s.margin_min >= 0 ? `${mins(s.margin_min)} to spare` : `${mins(-s.margin_min)} late`}</span>` : `${kmt(s.leg_km)}`}</span></li>`).join("");
  const ref = r.order.join(",");
  return `<article class="mt-trip" data-ri-tripcard="${safe(r.volunteer)}" aria-current="${st.tripSel === r.volunteer}">
    <h3>${code(r.volunteer)} · ${num(r.stops.length)} stops <span class="badge ri-b ${SPAN[r.status] || "sev-info"}">${r.status === "feasible" ? "Feasible" : "Needs verification"}</span></h3>
    ${tripFacts(r, timed)}
    <ol class="mt-stops" aria-label="Delivery order">${stops}</ol>
    <p class="muted small">${safe(r.stops[0]?.label || "")}. Collection by ${clock(r.collection_start)} IST, loading until ${clock(r.loaded)} IST.</p>
    <div class="controls"><button type="button" class="btn" data-ri-trip="${safe(r.volunteer)}">${icon("pin")} Show on the map</button>
      <button type="button" class="btn primary" data-action="journey_assign" data-key="${safe(r.volunteer)}" data-ref="${safe(ref)}">Assign this trip to ${code(r.volunteer)}</button></div></article>`;
}

function activeTrips(d) {
  if (!d.active.length) return `<p class="muted small">No multi-stop trip is confirmed at the moment.</p>`;
  const STATE = { reserved: "Awaiting collection", moving: "In transit", returning: "Returning", closed: "Delivered" };
  return `<ul class="om-list-ul">${d.active.map((j) => `<li><b>${safe(j.id)}</b> · ${code(j.driver)} · ${num(j.load)} blankets from ${safe(j.hub_name)}<br>
    <span class="small muted">${j.stops.map((s) => `${s.seq}. ${safe(s.site_name)} (${num(s.qty)}, ${safe(STATE[s.state] || s.state)})`).join(" → ")}</span></li>`).join("")}</ul>`;
}

function tripsHtml() {
  let body;
  if (st.tripsState === "loading") body = `<div class="skeleton-block" aria-busy="true">${safe(st.tripsStatus?.label || "Calculating")}: looking for trips that serve several shelters…</div>`;
  else if (st.tripsState === "error") body = `<p class="unknown">The multi-stop plan could not be loaded.</p>`;
  else if (!st.trips) body = `<div class="controls"><button type="button" class="btn" data-ri-trips>Plan multi-stop trips</button></div>`;
  else {
    const d = st.trips, P = d.proposal, T = P.totals, timed = d.provider.has_duration;
    const gain = T.blankets_gained, dist = T.km_difference;
    body = `<div class="mt-totals" role="group" aria-label="Single-delivery plan compared with multi-stop trips">
        <span>Trips <b>${num(T.single.trips)}</b> → <b>${num(T.with_multi_stop.trips)}</b></span>
        <span>Volunteers needed <b>${num(T.single.volunteers)}</b> → <b>${num(T.with_multi_stop.volunteers)}</b></span>
        <span>Distance <b>${kmt(T.single.km)}</b> → <b>${kmt(T.with_multi_stop.km)}</b></span>
        <span>Blankets delivered <b>${num(T.single.blankets)}</b> → <b>${num(T.with_multi_stop.blankets)}</b>${gain ? ` (+${num(gain)})` : ""}</span></div>
      <p class="small mt-note">${P.multi.length ? `${num(P.multi.length)} trip${P.multi.length === 1 ? "" : "s"} serve several shelters from one collection point. ${T.trips_saved ? `${num(T.trips_saved)} fewer trip${T.trips_saved === 1 ? "" : "s"} are needed and ${T.volunteers_freed.length ? `${T.volunteers_freed.map(code).join(", ")} stay free as backups. ` : ""}` : ""}${dist < 0 ? `The plan is ${Math.abs(dist).toFixed(1)} km shorter.` : ""}` : "No pickup can be combined with another without breaking a capacity, collection-window or delivery deadline. Every delivery stays a single trip."}
        Delivery order is exact for up to six stops; the choice of which pickups to combine is a heuristic and is not proven optimal. ${d.demo ? "<b>Simulated data: these are not operational results.</b>" : ""}</p>
      ${P.multi.length ? `<div class="mt-trips">${P.multi.map((r) => tripCard(r, d)).join("")}</div>` : ""}
      <h3 class="ri-h">Confirmed multi-stop trips</h3>${activeTrips(d)}
      ${timed ? "" : `<p class="small muted">No routing engine is configured: arrival times are not claimed, so an assignment needs your own manual verification.</p>`}`;
  }
  return `<section class="card ri-wide" id="riTrips">${sectionHead("Multi-stop trips", "One volunteer, one collection point, several shelters in one authorised trip. Proposed on top of the recommended plan; nothing is reserved until you assign it.")}${body}</section>`;
}

function critHtml() {
  let body;
  if (st.critState === "loading") body = `<div class="skeleton-block" aria-busy="true">${safe(st.critStatus?.label || "Calculating")}: re-solving without each volunteer…</div>`;
  else if (st.critState === "error") body = `<p class="unknown">The analysis could not be loaded.</p>`;
  else if (!st.crit) body = `<div class="controls"><button type="button" class="btn" data-ri-crit>Calculate geographical criticality</button></div>`;
  else {
    const c = st.crit;
    const used = c.rows.filter((r) => !r.inferred), idle = c.rows.length - used.length;
    body = `<p class="small">${chip(c.analysis)} With everyone available, ${num(c.F)} blankets are deliverable. Each row re-solves the same frozen routes without that volunteer. Calculated in ${c.seconds} s${c.exact ? "; every value is proven" : "; some values are bounds"}.</p>
      ${used.length ? `<div class="table-scroll"><table class="dm-table"><thead><tr><th>Rank</th><th>Volunteer</th><th class="num">Blankets lost</th><th>Pickups lost</th><th>Takes over</th><th class="num">Extra distance</th><th class="num">Extra time</th><th class="num">Spare capacity left</th></tr></thead><tbody>
      ${used.map((r) => `<tr><td>${r.rank}${r.tied_with.length ? "=" : ""}</td><th scope="row">${code(r.code)}<br><span class="muted small">${safe(r.why)}</span></th>
        <td class="num">${r.exact ? num(r.criticality) : r.lower === null ? "Not calculated" : `${num(r.lower)} to ${num(r.upper)}`}</td>
        <td>${r.affected_pickups.length ? r.affected_pickups.map(safe).join(", ") + (r.affected_shelters.length ? `<br><span class="muted small">${r.affected_shelters.map(safe).join(", ")}</span>` : "") : "None"}</td>
        <td>${r.replacements.length ? r.replacements.map((x) => `${code(x.volunteer)}${x.margin_min !== null ? ` <span class="muted small">(${mins(x.margin_min)} to spare)</span>` : ""}`).join(", ") : "—"}</td>
        <td class="num">${r.added_km === null ? "—" : `${r.added_km > 0 ? "+" : ""}${r.added_km.toFixed(1)} km`}</td>
        <td class="num">${r.added_minutes === null ? "—" : `${r.added_minutes > 0 ? "+" : ""}${mins(r.added_minutes)}`}</td>
        <td class="num">${num(r.remaining_capacity)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="muted small">No volunteer is used in the recommended plan.</p>`}
      ${note(c.analysis)}${idle ? `<p class="small muted">${num(idle)} other eligible volunteer${idle === 1 ? " is" : "s are"} not used in the plan, so withdrawing them loses nothing.</p>` : ""}`;
  }
  return `<section class="card ri-wide" id="riCrit">${sectionHead("Geographical criticality", "How many blankets stop being deliverable if one volunteer withdraws, with routes and deadlines applied.")}${body}</section>`;
}

function cmpHtml() {
  let body;
  if (st.cmpState === "loading") body = `<div class="skeleton-block" aria-busy="true">Running the three allocators…</div>`;
  else if (st.cmpState === "error") body = `<p class="unknown">The comparison could not be loaded.</p>`;
  else if (!st.cmp) body = `<div class="controls"><button type="button" class="btn" data-ri-compare>Compare allocation methods</button></div>`;
  else {
    const c = st.cmp, row = (label, f) => `<tr><th scope="row">${label}</th>${c.rows.map((r) => `<td class="num">${f(r)}</td>`).join("")}</tr>`;
    const pct = (x) => (x === null ? "—" : `${x}%`);
    body = `<p class="small">Same ${num(c.pickups)} pickups, same ${num(c.volunteers)} volunteers, same eligibility rules. Only the way a volunteer is chosen differs. ${c.demo ? "<b>Simulated data: these are not operational results.</b>" : ""}</p>
      <div class="table-scroll"><table class="dm-table ri-cmp"><thead><tr><th>Measure</th>${c.rows.map((r) => `<th class="num" data-ri-algo="${safe(r.key)}">${safe(r.label)}</th>`).join("")}</tr></thead><tbody>
      ${row("Blankets assigned", (r) => num(r.blankets))}${row("Urgent blankets assigned", (r) => num(r.urgent))}${row("Pickups covered", (r) => `${num(r.covered)} of ${num(r.pickups)}`)}${row("Blankets left unassigned", (r) => num(r.unfulfilled))}
      ${row("Total distance", (r) => kmt(r.km))}${row("Total journey time", (r) => mins(r.minutes))}${row("Distance per 100 blankets", (r) => (r.km_per_100 === null ? "—" : `${r.km_per_100} km`))}
      ${row("Vehicle capacity used", (r) => pct(r.utilisation_pct))}${row("Pickups with a free eligible backup", (r) => pct(r.backup_coverage_pct))}${row("Deadline violations", (r) => num(r.deadline_violations))}${row("Running time", (r) => `${r.runtime_ms} ms`)}
      </tbody></table></div>
      <p class="small muted">WarmLink puts delivered blankets first. It can use more distance or leave fewer volunteers free as backups than a simpler method, because it assigns more of them.</p>`;
  }
  return `<section class="card ri-wide" id="riCompare">${sectionHead("Algorithm comparison", "First eligible volunteer, nearest feasible volunteer and WarmLink, on identical inputs.")}${body}</section>`;
}

function paintTripMap(t) {
  const simulated = !!st.trips.demo;
  const points = [], legs = t.legs || [];
  if (legs[0]?.start) points.push({ type: "start", lat: legs[0].start.lat, lon: legs[0].start.lon, label: String(t.volunteer).toUpperCase(), simulated });
  const hub = legs[1]?.start;
  if (hub) points.push({ type: "hub", lat: hub.lat, lon: hub.lon, label: t.hub_name, simulated });
  t.stops.forEach((s) => { if (s.loc) points.push({ type: "site", lat: s.loc.lat, lon: s.loc.lon, label: s.site_name, simulated, n: s.seq }); });
  map.show([{ role: "trip", label: String(t.volunteer).toUpperCase(), segments: segments(legs) }], points);
}

function paintMap() {
  if (!map) return;
  const trip = st.tripSel && st.trips?.proposal.multi.find((r) => r.volunteer === st.tripSel);
  if (trip) { paintTripMap(trip); return; }
  const d = st.detail;
  if (!d) { map.show([], []); return; }
  const simulated = !!d.demo;
  const points = [];
  if (d.hub.loc) points.push({ type: "hub", lat: d.hub.loc.lat, lon: d.hub.loc.lon, label: d.hub.name, simulated });
  if (d.site.loc) points.push({ type: "site", lat: d.site.loc.lat, lon: d.site.loc.lon, label: d.site.name, simulated });
  const routes = d.routes.map((r) => {
    if (r.start) points.push({ type: "start", lat: r.start.lat, lon: r.start.lon, label: String(r.code).toUpperCase(), simulated });
    // The collection point to shelter segment is the same for everyone; it is drawn once, with the first route.
    return { role: r.role, label: String(r.code).toUpperCase(), segments: segments(r.legs) };
  });
  const lead = routes.findIndex((r) => r.role === "recommended");
  routes.forEach((r, i) => { if (i !== (lead < 0 ? 0 : lead)) r.segments = r.segments.filter((s) => s.n === 1); });
  map.show(routes, points);
}

const bottomHtml = (d) => comparisonHtml(d) + tripsHtml() + unassignedHtml(d) + rejectionsHtml(d) + solverHtml(d) + backHtml() + critHtml() + cmpHtml();

function paint() {
  if (!here()) return;
  const d = st.data;
  if (!d) {
    $("riMetrics").innerHTML = st.error ? `<div class="state-card state-error">${icon("alert")}<div><h3>Route intelligence could not be loaded</h3><p class="muted">${safe(st.error)}</p><div class="controls"><button type="button" class="btn" data-ri-reload>Try again</button></div></div></div>` : `<div class="skeleton-block" aria-busy="true">${st.waiting ? `${safe(st.waiting.label)}. ${safe(st.waiting.message)}` : "Calculating feasible routes…"}</div>`;
    return;
  }
  $("riProvider").innerHTML = providerHtml(d.provider);
  $("riMetrics").innerHTML = metricsHtml(d);
  $("riFilters").innerHTML = filtersHtml(d.pickups);
  $("riList").innerHTML = listHtml();
  $("riBottom").innerHTML = bottomHtml(d);
  paintSelected();
  paintStale();
}

function paintSelected() {
  if (!here()) return;
  $("riSel").innerHTML = selectedHtml();
  const t = $("riTable");
  t.hidden = !st.detail;
  t.innerHTML = st.detail ? tableHtml() : "";
  paintMap();
}

function paintStale() {
  const el = $("riStale");
  if (!el) return;
  const stale = st.data && S.board && S.board.version !== st.data.revision;
  el.innerHTML = stale ? `<div class="notice-card" role="status">${icon("alert")}<div><strong>The records have changed since this was calculated.</strong><p class="small">Calculated at ${clock(st.data.calculated_at)} IST for revision ${num(st.data.revision)}; the board is now at revision ${num(S.board.version)}. A claim is always checked again by the server.</p><div class="controls"><button type="button" class="btn" data-ri-reload>Recalculate</button></div></div></div>` : "";
}

async function select(id) {
  st.sel = id;
  st.tripSel = null;
  st.detail = null;
  st.detailError = "";
  st.detailLoading = true;
  st.all = false;
  if (here()) { $("riList").innerHTML = listHtml(); paintSelected(); }
  const mine = st;
  try {
    const d = await officerGet(`/api/routes/pickup?id=${encodeURIComponent(id)}`);
    if (mine !== st || st.sel !== id) return; // a newer selection or a newer calculation has replaced this request
    st.detail = d;
  } catch (e) {
    if (mine !== st || st.sel !== id) return;
    st.detailError = e.status === 404 ? "That pickup is no longer open." : e.message;
  }
  st.detailLoading = false;
  paintSelected();
}

async function load() {
  const keep = st.sel, filters = st.filters;
  st = { ...fresh(), filters, loading: true };
  const mine = st;
  paint();
  try {
    let d = await officerGet("/api/routes/intelligence");
    // The first road routes can take a while to compute; say so and ask again instead of leaving a blank page.
    for (let i = 0; d.pending && i < 90 && mine === st && here(); i++) {
      st.waiting = d.analysis;
      paint();
      await new Promise((r) => setTimeout(r, 2000));
      d = await officerGet("/api/routes/intelligence");
    }
    if (mine !== st) return;
    if (d.pending) throw new Error("Road routes are still being computed. Try again shortly.");
    st.data = d;
  } catch (e) {
    if (mine !== st) return;
    st.error = e.message;
  }
  st.loading = false;
  paint();
  if (st.data) lazy("trips", "/api/routes/journeys");
  if (st.data?.pickups.length) {
    const ids = st.data.pickups.map((p) => p.id);
    select(ids.includes(keep) ? keep : (st.data.pickups.find((p) => p.state === "planned") || st.data.pickups[0]).id);
  }
}

// Analyses that can take a while report their own status (pending, calculating, completed, partial, timed out, stale). While one is
// still running the screen says so and asks again; a result for an older snapshot is never shown as current.
const RUNNING = new Set(["pending", "calculating"]);
async function lazy(key, path, tries = 0) {
  const mine = st;
  st[key + "State"] = "loading";
  paint();
  try {
    const d = await officerGet(path);
    if (mine !== st) return;
    if ((d.pending || RUNNING.has(d.analysis?.state)) && tries < 60) {
      st[key + "Status"] = d.analysis || null;
      setTimeout(() => { if (mine === st && here()) lazy(key, path, tries + 1); }, 1500);
      return;
    }
    st[key] = d;
    st[key + "State"] = "";
  } catch {
    if (mine !== st) return;
    st[key + "State"] = "error";
  }
  paint();
}

export async function mount() {
  const root = $("riMap");
  if (!root || mapFor === root) return;
  mapFor = root;
  map?.destroy();
  map = null;
  clearInterval(timer);
  timer = setInterval(() => { if (!here()) { clearInterval(timer); return; } paintStale(); }, 4000);
  const who = document.body.dataset.role || "";
  if (owner !== who) { owner = who; st = fresh(); }
  load();
  try {
    const m = await mountRouteMap(root, S.pub?.map);
    if (mapFor !== root) { m?.destroy(); return; }
    map = m;
    paintMap();
  } catch (e) {
    root.querySelector("[data-rm-map]").innerHTML = `<div class="state-card state-error"><div><h3>The map could not be drawn</h3><p class="muted">${safe(e.message)}. Every route is also described in text on this page.</p></div></div>`;
  }
}

export function input(e) {
  const k = e.target.dataset?.riFilter;
  if (!k || !st.data) return;
  st.filters[k] = e.target.value;
  $("riList").innerHTML = listHtml();
}

export function click(e) {
  const t = e.target;
  const p = t.closest("[data-ri-pickup]");
  if (p) { select(p.dataset.riPickup); return false; }
  if (t.closest("[data-ri-reload]")) { load(); return false; }
  if (t.closest("[data-ri-crit]")) { lazy("crit", "/api/routes/criticality"); return false; }
  if (t.closest("[data-ri-back]")) { lazy("back", "/api/routes/backups"); return false; }
  if (t.closest("[data-ri-compare]")) { lazy("cmp", "/api/routes/compare"); return false; }
  if (t.closest("[data-ri-trips]")) { lazy("trips", "/api/routes/journeys"); return false; }
  const trip = t.closest("[data-ri-trip]");
  if (trip) { st.tripSel = trip.dataset.riTrip; $("riBottom").innerHTML = bottomHtml(st.data); paintMap(); $("riMap")?.scrollIntoView({ block: "nearest", behavior: "smooth" }); return false; }
  if (t.closest("[data-ri-all]")) { st.all = !st.all; paintSelected(); return false; }
  return false;
}
