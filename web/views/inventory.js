// Inventory: the blanket ledger across collection centres, the planner's
// suggested loads on confirmed routes, and item types kept apart by design.
import { safe, num, icon } from "../util.js";
import { recordBadge, origin, emptyState, skeleton, boardError, sectionHead, stampText, validity, qty } from "../components.js";
import { S } from "../store.js";

export const meta = {
  title: "Inventory",
  sub: "Blanket ledger across collection centres and the route plan built from it.",
};

function ledger() {
  const b = S.board;
  const entries = Object.entries(b.hubs);
  if (!entries.length) {
    return emptyState("Awaiting verified inventory", "No collection centre has recorded a physical count, so stock is unknown rather than zero.", `<button type="button" class="btn primary" data-action="count">Record first count</button>`);
  }
  const out = {};
  // Still with volunteers (moving or returning): picked up − delivered − returned.
  Object.values(b.trips).forEach((t) => { if (t.state !== "reserved") out[t.hub] = (out[t.hub] || 0) + t.qty - (t.delivered || 0) - (t.returned || 0); });
  const t = b.ops.totals;
  const rows = entries.map(([k, h]) => {
    const p = b.ops.points[k];
    return `<tr class="${p.status !== "current" ? "row-attn" : ""}">
      <th scope="row"><span class="cell-name">${safe(h.name)}</span><span class="muted small sm-only">${recordBadge(p.status)}</span></th>
      <td class="hide-sm">${recordBadge(p.status)}</td>
      <td class="num">${num(h.quantity)}</td>
      <td class="num">${num(h.committed)}</td>
      <td class="num">${h.free === null ? `<span class="unknown">Excluded</span>` : num(h.free)}</td>
      <td class="num hide-sm">${num(out[k] || 0)}</td>
      <td class="hide-md">${stampText(h.until)}<br><span class="muted small">${validity(p.hours_left)}</span></td>
      <td><button type="button" class="btn" data-action="count" data-key="${safe(k)}">Recount</button></td></tr>`;
  }).join("");
  return `<div class="table-scroll"><table class="data ledger-table">
    <caption class="sr">Blanket ledger by collection centre</caption>
    <thead><tr><th scope="col">Collection centre</th><th scope="col" class="hide-sm">Status</th><th scope="col" class="num">On hand</th><th scope="col" class="num">Reserved</th><th scope="col" class="num">Available</th><th scope="col" class="num hide-sm">In transit out</th><th scope="col" class="hide-md">Count valid until</th><th scope="col"><span class="sr">Actions</span></th></tr></thead>
    <tbody>${rows}</tbody>
    <tfoot><tr><th scope="row">Current centres (${num(t.points_current)} of ${num(t.points)})</th><td class="hide-sm"></td><td class="num">${qty(t.on_hand, "—")}</td><td class="num">${qty(t.reserved, "—")}</td><td class="num">${qty(t.available, "—")}</td><td class="num hide-sm">${qty(t.in_transit, "—")}</td><td class="hide-md"></td><td></td></tr></tfoot>
  </table></div>
  <p class="muted small">Totals include current centres only. Reserved and in transit cover every active delivery. Centres that are expired, conflicting or awaiting a recount are excluded from available stock.</p>`;
}

function plan() {
  const b = S.board;
  const routes = Object.entries(b.rides);
  const t = b.ops.totals;
  const head = sectionHead("Route plan", "Maximum blankets that confirmed routes can move from current stock to current requests, computed by max-flow over capacities and time windows. Suggestions only; a reservation needs the volunteer's acceptance.", t.suggested === null ? "" : `<span class="badge origin-team"><span aria-hidden="true">■</span> ${num(t.suggested)} suggested</span>`);
  if (!routes.length) {
    return `<section class="card">${head}${emptyState("No confirmed routes", "Add a volunteer route between a collection centre and a shelter request to get a suggested load.", `<button type="button" class="btn" data-action="ride">Confirm volunteer route</button>`)}</section>`;
  }
  const rows = routes.map(([k, r]) => `<tr>
    <th scope="row">${safe(r.id || k)}<span class="muted small block">volunteer ${safe(k)}</span></th>
    <td>${safe(b.hubs[r.hub]?.name || r.hub)} ${icon("arrow")} ${safe(b.sites[r.site]?.name || r.site)}</td>
    <td class="num">${num(r.quantity)}</td>
    <td class="num">${r.issue ? `<span class="unknown">${safe(r.issue)}</span>` : num(r.load)}</td>
    <td>${r.load && !r.issue ? `<button type="button" class="btn primary" data-action="reserve" data-key="${safe(k)}">Reserve ${num(r.load)}</button>` : ""}</td></tr>`).join("");
  return `<section class="card">${head}
    <div class="table-scroll"><table class="data"><caption class="sr">Suggested loads on confirmed routes</caption>
    <thead><tr><th scope="col">Route</th><th scope="col">From → to</th><th scope="col" class="num">Capacity</th><th scope="col" class="num">Suggested load</th><th scope="col"><span class="sr">Actions</span></th></tr></thead>
    <tbody>${rows}</tbody></table></div></section>`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(5, 0) : boardError(S.boardError);
  const items = S.board.ops.items;
  return `<section class="card">
    ${sectionHead("Blanket ledger", "Available = on hand − reservations not yet collected. A pickup reduces on hand and reserved together.", origin("team"))}
    ${ledger()}
  </section>
  ${plan()}
  <section class="card">
    ${sectionHead("Item types", "Each item has its own quantities and is never added to another item.")}
    <ul class="item-list">${Object.entries(items).map(([k, v]) => `<li><b>${safe(v.label)}</b><span class="muted small">unit: ${safe(v.unit)}</span>${v.enabled ? `<span class="badge origin-team"><span aria-hidden="true">■</span> Recording</span>` : `<span class="badge tier-none">In data model · not recorded in this phase</span>`}</li>`).join("")}</ul>
  </section>`;
}
