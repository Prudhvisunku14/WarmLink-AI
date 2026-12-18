// Verified Requirements (Duty Officer): the requirements a Duty Officer has confirmed. The board's shelter
// requirement is the single authoritative record. This page shows each one with its progress through the delivery
// ledger. Progress is derived, never typed in: fulfilled only after a Duty Officer records the shelter's receipt.
import { safe, num, icon } from "../util.js";
import { need, slot, qs, DM, loading, failed, empty, pill, urgencyPill, pager, sel, common, filterInput, refresh, dt, dueClass, fmt, URG, ORG, OPS } from "./demand-core.js";

export const meta = { title: "Verified Requirements", sub: "Confirmed shortages waiting for stock, volunteers and delivery. Progress comes from the delivery ledger." };
DM.filters.verified = { page: 1, sort: "deadline", status: "verified" };

export function render() {
  const f = DM.filters.verified;
  const d = need("verified", "/api/demand/requests" + qs({ ...f, status: "verified" }));
  const s = slot("verified");
  const bar = `<section class="card"><form class="dm-filters" role="search">
    <label class="search">Search<input id="f-q" type="search" data-dm-filter="q" value="${safe(f.q || "")}" placeholder="Name, code, reference or area" autocomplete="off"></label>
    ${sel("urgency", "Urgency", URG, f.urgency, "Any urgency")}${sel("org_type", "Organisation type", ORG, f.org_type, "Any type")}
    ${sel("sort", "Sort", { deadline: "Delivery deadline", urgency: "Urgency", newest: "Newest", quantity: "Quantity" }, f.sort, "")}
    <button type="button" class="btn" id="clearVer">Clear filters</button></form></section>
    <p class="small muted">${icon("info")} Each verified requirement is held on the board as the shelter's outstanding request. Manage or record receipts in <a href="#requests">Shelter Requirements</a> and <a href="#deliveries">Delivery Tracking</a>. Rank and explain them in <a href="#demand">Demand Overview</a>; plan them in <a href="#optimisation">Allocation Optimisation</a>.</p>`;
  if (!d) return bar + (s.status === "error" ? failed(s, "verified") : loading("Loading verified requirements…"));
  if (!d.total && !f.q && !f.urgency && !f.org_type) return bar + `<section class="card">${empty("No verified requirements yet", "A requirement appears here after a Duty Officer verifies an incoming request in the Verification Queue. Public attendance and weather never create one.", `<a class="btn primary" href="#queue">Open Verification Queue</a>`)}</section>`;
  const p = (r) => r.progress || {};
  const rows = d.items.map((r) => `<tr><td><b>${safe(r.name)}</b><br><span class="muted small">${safe(r.ref)} · ${r.code ? `NS ${safe(r.code)} · ` : ""}${safe(r.area)}</span></td>
    <td>${urgencyPill(r.urgency)}</td><td class="num">${fmt(p(r).confirmed)}</td><td class="num">${fmt(p(r).outstanding)}</td><td class="num">${fmt(p(r).reserved)}</td><td class="num">${fmt(p(r).in_transit)}</td><td class="num">${fmt(p(r).delivered)}</td>
    <td class="${dueClass(r.needed_by)}">${dt(r.needed_by)}<br><span class="muted small">valid to ${dt(r.valid_until)}</span></td><td>${pill(r.operational || "verified", undefined)}</td><td><a class="btn" href="#queue/${safe(r.ref)}">Open</a></td></tr>`).join("");
  const cards = d.items.map((r) => `<article class="dm-card"><div class="row"><b>${safe(r.name)}</b>${pill(r.operational || "verified")}</div><p class="small muted">${safe(r.ref)} · due ${dt(r.needed_by)}</p>
    <p class="small">${urgencyPill(r.urgency)} confirmed ${fmt(p(r).confirmed)} · outstanding ${fmt(p(r).outstanding)} · reserved ${fmt(p(r).reserved)} · in transit ${fmt(p(r).in_transit)} · delivered ${fmt(p(r).delivered)}</p>
    <a class="btn" href="#queue/${safe(r.ref)}">Open</a></article>`).join("");
  return bar + `<section class="card"><table class="dm-table"><thead><tr><th>Organisation</th><th>Urgency</th><th class="num">Confirmed</th><th class="num">Outstanding</th><th class="num">Reserved</th><th class="num">In transit</th><th class="num">Delivered</th><th>Deadline</th><th>Status</th><th></th></tr></thead><tbody>${rows}</tbody></table>
    <div class="dm-cards">${cards}</div>${pager(d, "verified")}</section>`;
}

export function input(e) { filterInput(e, "verified", refresh); }
export function click(e) {
  if (e.target.closest("#clearVer")) { DM.filters.verified = { page: 1, sort: "deadline", status: "verified" }; refresh(); return false; }
  common(e, refresh);
  return false;
}
