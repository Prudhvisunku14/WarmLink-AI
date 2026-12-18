// Delivery Tracking: every route offer, reservation, pickup and closed delivery
// on the board, filterable by state, with the next allowed confirmation.
import { $, safe, num, icon } from "../util.js";
import { emptyState, skeleton, boardError, sectionHead, origin, options } from "../components.js";
import { deliveryCard, pickupCard } from "./delivery-ui.js";
import { S } from "../store.js";

export const meta = {
  title: "Delivery Tracking",
  sub: "Every shared pickup, route offer and delivery from reservation to confirmed receipt.",
};

const f = { q: "", state: "active" };
const FILTERS = {
  active: "Active (reserved, in transit, partial, return pending, reconciliation)",
  all: "All",
  open: "Open route offers",
  reserved: "Reserved",
  in_transit: "In transit",
  partial: "Partly delivered",
  return_pending: "Return pending",
  reconcile: "Reconciliation required",
  delivered: "Delivered",
  closed: "Cancelled, withdrawn or returned",
};
const ACTIVE = ["reserved", "in_transit", "partial", "return_pending", "reconcile"];

function list() {
  const q = f.q.trim().toLowerCase();
  const b = S.board;
  return b.ops.deliveries.filter((d) => {
    const ok = {
      active: ACTIVE.includes(d.state) && !d.closed_record,
      all: true,
      closed: ["cancelled", "withdrawn", "returned"].includes(d.state),
    }[f.state] ?? d.state === f.state;
    if (!ok) return false;
    if (!q) return true;
    const hay = [d.id, d.route, d.pickup, d.driver, b.hubs[d.hub]?.name || d.hub_name, b.sites[d.site]?.name || d.site_name].join(" ").toLowerCase();
    return hay.includes(q);
  });
}

export function pickupSection() {
  const rows = S.board.ops.pickups;
  const live = rows.filter((p) => ["open", "reserved", "collected"].includes(p.status) || p.display === "lapsed" || p.status === "expired");
  return `<section class="card">
    ${sectionHead("Shared pickups", "Posted from a verified count to a confirmed request. Visible to every eligible volunteer; one claim succeeds and reserves the stock once.", `<button type="button" class="btn primary" data-action="pickup">${icon("plus")} Post pickup</button>`)}
    ${live.length ? `<div class="dl-grid">${live.map((p) => pickupCard(p, { coordinator: true })).join("")}</div>`
      : emptyState("No active shared pickups", rows.length ? `${num(rows.length)} finished pickups are kept in the delivery history.` : "Post a pickup once a collection centre has a current count and a shelter has a confirmed request.")}
  </section>`;
}

function results() {
  const L = list();
  if (!S.board.ops.deliveries.length) {
    return emptyState("No deliveries yet", "Deliveries start when a volunteer claims a shared pickup, or a coordinator reserves the load on a confirmed route.", `<button type="button" class="btn primary" data-action="pickup">Post shared pickup</button><button type="button" class="btn" data-action="ride">Confirm volunteer route</button>`);
  }
  return `<p class="muted small result-count" aria-live="polite">${num(L.length)} of ${num(S.board.ops.deliveries.length)} items.</p>
    ${L.length ? `<div class="dl-grid">${L.map(deliveryCard).join("")}</div>` : `<div class="empty">Nothing matches these filters. <button type="button" class="link-btn" data-dl-all>Show all</button></div>`}`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 4) : boardError(S.boardError);
  const counts = {};
  S.board.ops.deliveries.forEach((d) => (counts[d.state] = (counts[d.state] || 0) + 1));
  const strip = ["open", "reserved", "in_transit", "partial", "return_pending", "reconcile", "delivered"].map((k) => `<span role="listitem"><b>${num(counts[k] || 0)}</b> ${safe(S.board.ops.states[k].label.toLowerCase())}</span>`).join("");
  return `${pickupSection()}<section class="card">
    ${sectionHead("Deliveries", "Open → reserved → in transit → partly delivered → delivered. Before pickup a reservation can be reduced or cancelled. After pickup goods stay with the volunteer until a shelter confirms receipt, a coordinator-approved redirect, or a confirmed return (which requires a recount).", origin("team"))}
    <div class="status-strip" role="list">${strip}</div>
    <form class="filters filters-2" role="search">
      <label class="search">${icon("search")}<span class="sr">Search deliveries</span><input id="dq" type="search" placeholder="Search ID, volunteer code or location" value="${safe(f.q)}" autocomplete="off"></label>
      <label><span>State</span><select id="dState">${options(FILTERS, f.state)}</select></label>
    </form>
    <div id="results">${results()}</div>
  </section>`;
}

export function input(e) {
  const map = { dq: "q", dState: "state" };
  if (!map[e.target.id] || !$("results")) return false;
  f[map[e.target.id]] = e.target.value;
  $("results").innerHTML = results();
  return true;
}

export function click(e) {
  if (!e.target.closest("[data-dl-all]")) return false;
  f.state = "all";
  f.q = "";
  return "rerender";
}
