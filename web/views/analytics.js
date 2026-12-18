// Operations Analytics (Duty Officer). Every figure is computed on the server from stored records when this screen is opened:
// no random values and no stored totals. In Demo Mode the operations are simulated and every chart says so.
import { safe, num, when, day, icon } from "../util.js";
import { S } from "../store.js";
import { tile } from "../components.js";
import { need, slot, loading, failed, empty } from "./demand-core.js";
import { allocStrip } from "../alloc-strip.js";

export const meta = { title: "Operations Analytics", sub: "Computed from the recorded operations. Definitions are shown beside each figure." };

const VEH = { none: "Walking (no vehicle)", bicycle: "Bicycle", two_wheeler: "Motorcycle or scooter", auto_rickshaw: "Auto-rickshaw", car: "Car", van: "Van", truck: "Small goods vehicle", unknown: "Not stated" };
const STATE = { verified: "Verified, not yet allocated", partially_allocated: "Partly allocated", allocated: "Allocated", in_transit: "In transit", partially_fulfilled: "Partly delivered", fulfilled: "Fulfilled", expired: "Expired" };
const pct = (n) => (n === null || n === undefined ? "—" : `${n}%`);
const bar = (v, max, cls = "") => `<span class="bar ${cls}" aria-hidden="true"><i style="width:${max ? Math.max(1, Math.round((100 * v) / max)) : 0}%"></i></span>`;
const simChip = (a) => (a.simulated ? ` <span class="sim-chip">Simulated</span>` : "");

function trend(a, key, title, unit) {
  const rows = a.trend, max = Math.max(1, ...rows.map((r) => r[key]));
  const W = 560, H = 120, pad = 22, bw = (W - pad * 2) / rows.length;
  const bars = rows.map((r, i) => {
    const h = Math.round(((H - 30) * r[key]) / max);
    return `<g><rect x="${pad + i * bw + 3}" y="${H - 18 - h}" width="${Math.max(2, bw - 6)}" height="${h}" rx="2" class="bar-rect"><title>${day(r.day)}: ${num(r[key])} ${unit}</title></rect>${i % 2 === 0 ? `<text x="${pad + i * bw + bw / 2}" y="${H - 4}" text-anchor="middle" class="ax">${r.day.slice(8)}</text>` : ""}</g>`;
  }).join("");
  const rowsTbl = rows.map((r) => `<tr><td>${day(r.day)}</td><td>${num(r[key])}</td></tr>`).join("");
  return `<figure class="chart-card"><figcaption><b>${title}</b>${simChip(a)}</figcaption>
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${safe(title)} by day for the last ${a.days} days. Maximum ${num(max)} ${unit}. A table follows." class="bars">${bars}<text x="${pad}" y="10" class="ax">max ${num(max)}</text></svg>
    <details class="small"><summary>Table</summary><table class="dm-table"><thead><tr><th>Day</th><th>${unit}</th></tr></thead><tbody>${rowsTbl}</tbody></table></details></figure>`;
}

function areas(a) {
  const max = Math.max(1, ...a.areas.flatMap((r) => [r.stock, r.demand]));
  const rows = a.areas.filter((r) => r.stock || r.demand).slice(0, 18).map((r) => `<tr><td><b>${safe(r.area)}</b><br><span class="muted small">${r.hubs} collection point${r.hubs === 1 ? "" : "s"} · ${r.shelters} shelter${r.shelters === 1 ? "" : "s"} with demand</span></td>
    <td class="num">${num(r.stock)}<br>${bar(r.stock, max, "ok")}</td><td class="num">${num(r.demand)}<br>${bar(r.demand, max, "warn")}</td><td class="num ${r.gap < 0 ? "bad" : ""}">${r.gap < 0 ? "▲ short " + num(-r.gap) : "covered +" + num(r.gap)}</td></tr>`).join("");
  return `<section class="card"><h3>Stock and requirements by area${simChip(a)}</h3><p class="muted small">Stock = unreserved blankets at located collection points; requirement = outstanding verified blankets at located shelters; each placed in its nearest or named locality. Same-area cover does not mean a delivery is planned: distance is advisory.</p>
    ${rows ? `<div class="table-scroll"><table class="dm-table"><thead><tr><th>Area</th><th>Stock</th><th>Outstanding requirement</th><th>Balance</th></tr></thead><tbody>${rows}</tbody></table></div>` : empty("No located records", "Locations are needed to group by area.")}</section>`;
}

export function render() {
  const a = need("analytics", "/api/analytics");
  const s = slot("analytics");
  if (!a) return s.status === "error" ? failed(s, "analytics") : loading("Computing the figures…");
  const i = a.inventory, d = a.demand, v = a.volunteers, dl = a.deliveries;
  const note = `<div class="notice-card" role="note">${icon("info")}<div><strong>${a.simulated ? "Simulated operations." : "Recorded operations."}</strong><p class="small">${safe(a.label)} Computed ${when(a.now)}.</p></div></div>`;
  const tiles = `<div class="tile-row">${tile("Inventory utilisation", pct(i.utilisation_pct), i.on_hand === null ? "No physical count recorded yet" : `${num((i.reserved || 0) + (i.in_transit || 0))} of ${num(i.on_hand)} on hand${a.simulated ? " · simulated" : ""}`)}
    ${tile("Requirement fulfilment", pct(d.fulfilment_pct), `${num(d.delivered_blankets)} of ${num(d.confirmed_blankets)} confirmed${a.simulated ? " · simulated" : ""}`, { tone: "ok" })}
    ${tile("Total outstanding demand", num(d.outstanding_blankets), `${num(d.verified_requirements)} verified requirements`, { go: "verified" })}
    ${tile("Delivery completion", pct(dl.completion_pct), `${num(dl.delivered)} of ${num(dl.closed)} closed deliveries`)}
    ${tile("Volunteer capacity now", num(v.available_capacity), `${num(v.available)} free volunteers${a.simulated ? " · simulated" : ""}`, { go: "volunteers" })}
    ${tile("Awaiting verification", num(d.pending_verification), Object.entries(d.pending_by_age).map(([k, n]) => `${n} ${k}`).join(" · ") || "none", { go: "queue" })}</div>`;
  const stateRows = Object.entries(d.by_state).map(([k, n]) => `<tr><td>${safe(STATE[k] || k)}</td><td class="num">${num(n)}</td><td>${bar(n, d.verified_requirements)}</td></tr>`).join("");
  const maxSup = Math.max(1, ...a.suppliers.map((x) => Math.max(x.delivered_14d, x.available || 0)));
  const sup = a.suppliers.slice(0, 12).map((x) => `<tr><td><b>${safe(x.name)}</b>${x.issue ? `<br><span class="unknown small">${safe(x.issue)}</span>` : ""}</td><td class="num">${num(x.delivered_14d)}<br>${bar(x.delivered_14d, maxSup, "ok")}</td><td class="num">${x.available === null ? `<span class="unknown">not usable</span>` : num(x.available)}</td><td class="num">${num(x.reserved)}</td></tr>`).join("");
  const veh = Object.entries(v.by_vehicle).sort((x, y) => y[1].capacity - x[1].capacity);
  const maxCap = Math.max(1, ...veh.map(([, r]) => r.capacity));
  const vehRows = veh.map(([k, r]) => `<tr><td>${safe(VEH[k] || k)}</td><td class="num">${num(r.volunteers)}</td><td class="num">${num(r.capacity)}</td><td>${bar(r.capacity, maxCap)}</td></tr>`).join("");
  const an = a.analysis;
  const analysis = an ? `<p><b>${num(an.pickups)}</b> open pickups analysed in ${an.seconds} s: ${an.exact ? "every result proven" : "<b>bounded, not proven</b>"} (planned blankets ${num(an.F)}${an.F_upper !== an.F ? `–${num(an.F_upper)}` : ""}). Backup need: ${an.severity.critical} critical, ${an.severity.high} high, ${an.severity.watch} watch, ${an.severity.ok} covered. ${num(an.volunteers_critical)} volunteer${an.volunteers_critical === 1 ? "" : "s"} are critical.<br><span class="muted small">Last recalculated ${when(an.time)}. ${safe(an.message || "")}</span></p>`
    : `<p class="muted">The allocation analysis is run on request so that this screen never waits for it. Open <a href="#backups">Backup Recommendations</a>${a.simulated ? " or use Recalculate in the Demonstration Control panel" : ""}.</p>`;
  return `${note}${tiles}${allocStrip(true)}
    <section class="card"><h3>The last ${a.days} days${simChip(a)}</h3><div class="chart-grid">${trend(a, "delivered_blankets", "Blankets confirmed received", "blankets")}${trend(a, "deliveries_closed", "Deliveries closed", "deliveries")}${trend(a, "requests_received", "Requests received", "requests")}${trend(a, "citizen_reports", "Citizen reports received", "reports")}</div></section>
    ${areas(a)}
    <div class="grid-2"><section class="card"><h3>Requirement progress${simChip(a)}</h3><div class="table-scroll"><table class="dm-table"><thead><tr><th>State</th><th>Requirements</th><th></th></tr></thead><tbody>${stateRows}</tbody></table></div>
      <p class="muted small">${num(d.expired)} expired and ${num(d.duplicates)} closed as duplicates are not counted above.</p></section>
    <section class="card"><h3>Volunteer capacity by vehicle${simChip(a)}</h3><div class="table-scroll"><table class="dm-table"><thead><tr><th>Vehicle</th><th>Free</th><th>Capacity</th><th></th></tr></thead><tbody>${vehRows}</tbody></table></div>
      <p class="muted small">Capacity is what each volunteer registered, a planning figure. ${num(v.expiring_within_hour)} volunteer${v.expiring_within_hour === 1 ? "" : "s"} become unavailable within an hour.</p></section></div>
    <section class="card"><h3>Supplier contribution and stock${simChip(a)}</h3><p class="muted small">Contribution = blankets confirmed received at shelters from each collection point over the last ${a.days} days. ${num(i.needing_attention)} of ${num(i.collection_points)} collection points need a recount or have an expired count.</p>
      <div class="table-scroll"><table class="dm-table"><thead><tr><th>Collection point</th><th>Delivered (14 days)</th><th>Available now</th><th>Reserved</th></tr></thead><tbody>${sup}</tbody></table></div></section>
    <section class="card"><h3>Volunteer criticality and backup coverage${simChip(a)}</h3>${analysis}</section>
    <details class="card"><summary><b>How each figure is defined</b></summary><ul>${Object.entries(a.definitions).map(([k, t]) => `<li><b>${safe(k)}:</b> ${safe(t)}</li>`).join("")}</ul></details>`;
}
