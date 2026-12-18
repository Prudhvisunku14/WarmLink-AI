// Incoming Requests (Duty Officer): every blanket request submitted through the public form or a shelter
// link, with filters, search, sorting and pagination. Opening a request goes to the Verification Queue.
import { safe, num, icon } from "../util.js";
import { need, slot, qs, DM, loading, failed, empty, pill, urgencyPill, pager, sel, common, filterInput, refresh, dt, dueClass, ORG, STATUS, URG, SOURCE } from "./demand-core.js";

export const meta = { title: "Incoming Requests", sub: "Blanket requests submitted by shelters and organisations. All are unverified until a Duty Officer confirms them." };
DM.filters.requests = { page: 1, sort: "newest" };

const SORTS = { newest: "Newest first", oldest: "Oldest first", deadline: "Delivery deadline", urgency: "Urgency", quantity: "Quantity" };

export function filterBar(key, extra = "") {
  const f = DM.filters[key];
  return `<form class="dm-filters" role="search">
    <label class="search">Search<input type="search" id="f-q" data-dm-filter="q" value="${safe(f.q || "")}" placeholder="Name, official code, reference or area" autocomplete="off"></label>
    ${extra}
    ${sel("urgency", "Urgency", URG, f.urgency, "Any urgency")}${sel("org_type", "Organisation type", ORG, f.org_type, "Any type")}${sel("source", "Source", SOURCE, f.source, "Any source")}
    <label>Area<input type="search" id="f-area" data-dm-filter="area" value="${safe(f.area || "")}" placeholder="Locality"></label>
    <label>Submitted from<input type="date" id="f-from" data-dm-filter="from" value="${safe(f.from || "")}"></label>
    <label>Submitted to<input type="date" id="f-to" data-dm-filter="to" value="${safe(f.to || "")}"></label>
    <label>Due before<input type="datetime-local" id="f-due_before" data-dm-filter="due_before" value="${safe(f.due_before || "")}"></label>
    ${sel("sort", "Sort", SORTS, f.sort || "newest", "")}
    <button type="button" class="btn" data-dm-clear="${key}">Clear filters</button></form>`;
}

export function requestRows(items, route = "queue") {
  const table = `<table class="dm-table"><thead><tr><th>Reference</th><th>Organisation</th><th>Type</th><th>Urgency</th><th class="num">Requested</th><th>Needed by</th><th>Status</th><th><span class="sr">Open</span></th></tr></thead><tbody>
    ${items.map((r) => `<tr><td><b>${safe(r.ref)}</b><br><span class="muted small">${dt(r.created)} · ${safe(SOURCE[r.source] || r.source)}</span></td>
      <td><b>${safe(r.name)}</b><br><span class="muted small">${r.code ? `NS ${safe(r.code)} · ` : "Not in DUSIB list · "}${safe(r.area)}</span>${r.code || r.org_type === "government_shelter" ? "" : ' <span class="stat-pill">Unverified organisation</span>'}${r.flags ? ` <span class="stat-pill high">▲ ${r.flags} possible duplicate${r.flags > 1 ? "s" : ""}</span>` : ""}</td>
      <td>${safe(ORG[r.org_type] || r.org_type)}</td><td>${urgencyPill(r.urgency)}</td><td class="num">${num(r.requested)}${r.confirmed ? `<br><span class="muted small">${num(r.confirmed)} confirmed</span>` : ""}</td>
      <td class="${dueClass(r.needed_by)}">${dt(r.needed_by)}</td><td>${pill(r.status)}${r.operational && r.operational !== "verified" ? `<br>${pill(r.operational)}` : ""}</td>
      <td><a class="btn" href="#${route}/${safe(r.ref)}">Review</a></td></tr>`).join("")}</tbody></table>`;
  const cards = `<div class="dm-cards">${items.map((r) => `<article class="dm-card"><div class="row"><b>${safe(r.name)}</b>${pill(r.status)}</div>
      <p class="small muted">${safe(r.ref)} · ${r.code ? `NS ${safe(r.code)} · ` : ""}${safe(r.area)}</p>
      <p class="small">${urgencyPill(r.urgency)} ${num(r.requested)} blankets · needed by ${dt(r.needed_by)}</p>
      ${r.flags ? `<p class="small"><span class="stat-pill high">▲ ${r.flags} possible duplicate${r.flags > 1 ? "s" : ""}</span></p>` : ""}
      <a class="btn" href="#${route}/${safe(r.ref)}">Review</a></article>`).join("")}</div>`;
  return table + cards;
}

export function render() {
  const f = DM.filters.requests;
  const path = "/api/demand/requests" + qs(f);
  const d = need("requests", path);
  const s = slot("requests");
  const status = sel("status", "Status", STATUS, f.status, "Any status");
  const head = `<section class="card">${filterBar("requests", status)}</section>`;
  if (!d) return head + (s.status === "error" ? failed(s, "requests") : loading("Loading requests…"));
  const none = d.total === 0 && !Object.entries(f).some(([k, v]) => v && !["page", "sort"].includes(k) && v !== "all");
  return head + `<section class="card" id="results">${none
    ? empty("No requests yet", "Requests appear here when a shelter or organisation submits the public Request Blankets form, or answers a verification link you create. Nothing is generated for you.", `<a class="btn" href="#queue">Create a shelter verification link</a>`)
    : d.total === 0 ? empty("No requests match", "Try removing a filter.", `<button class="btn" data-dm-clear="requests">Clear filters</button>`) : requestRows(d.items) + pager(d, "requests")}</section>`;
}

export function input(e) { filterInput(e, "requests", refresh); }
export function click(e) {
  const c = e.target.closest("[data-dm-clear]");
  if (c) { DM.filters[c.dataset.dmClear] = { page: 1, sort: "newest" }; refresh(); return false; }
  common(e, refresh);
  return false;
}
