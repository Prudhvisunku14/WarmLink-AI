// Collection Centres: registration, physical counts and recounts, reservations,
// pickups, discrepancies and stock freshness. Team-confirmed records only.
import { $, safe, num, icon, when } from "../util.js";
import { recordBadge, origin, emptyState, skeleton, boardError, sectionHead, options, validity, stampText } from "../components.js";
import { S } from "../store.js";

export const meta = {
  title: "Collection Points",
  sub: "Physically verified blanket stock at each collection point. A recount replaces the previous balance.",
};

const STATUS = { all: "All statuses", current: "Current", expired: "Expired", recount: "Recount required", reconcile: "Reconciliation required" };
const f = { q: "", status: "all", sort: "attention" };
const SORT = { attention: "Needs attention first", name: "Name", available: "Most available", expiry: "Expiring soonest" };
const RANK = { reconcile: 0, recount: 1, expired: 2, current: 3 };

function rows() {
  const b = S.board;
  const q = f.q.trim().toLowerCase();
  return Object.entries(b.hubs)
    .map(([key, h]) => ({ key, h, p: b.ops.points[key] }))
    .filter(({ h, p }) => (f.status === "all" || p.status === f.status) && (!q || [h.name, h.organisation, h.area, h.by].some((v) => (v || "").toLowerCase().includes(q))))
    .sort((a, b2) => {
      if (f.sort === "name") return a.h.name.localeCompare(b2.h.name);
      if (f.sort === "available") return (b2.h.free ?? -1) - (a.h.free ?? -1);
      if (f.sort === "expiry") return a.h.until.localeCompare(b2.h.until);
      return RANK[a.p.status] - RANK[b2.p.status] || a.h.until.localeCompare(b2.h.until);
    });
}

function card({ key, h, p }) {
  const discrepancy = {
    reconcile: `On-hand count ${num(h.quantity)} is below the ${num(h.committed)} blankets reserved here. Recount and reconcile with the volunteers before any pickup.`,
    recount: `${p.returned_pending ? `${num(p.returned_pending)} blankets were returned here` : "Blankets were returned here or a late pickup was confirmed after a recount"}. A fresh physical count is required before this centre can supply new loads. Returned blankets are not available until then.`,
    expired: "The count passed its validity deadline. Expired stock is excluded from new allocations until recounted.",
  }[p.status];
  const meta = [h.organisation, h.area, (S.board.ops.cities.find((c) => c.id === (h.city || "delhi")) || {}).name].filter(Boolean).map(safe).join(" · ");
  return `<article class="rec-card ${p.status !== "current" ? "rec-attn" : ""}" aria-labelledby="hub-${safe(key)}">
    <div class="rec-head"><div><h3 id="hub-${safe(key)}">${safe(h.name)}</h3><p class="muted small">${meta || "No organisation or area recorded"}</p></div>${recordBadge(p.status)}</div>
    <dl class="rec-figs">
      <div><dt>Physical</dt><dd>${num(h.quantity)}</dd></div>
      <div><dt>Reserved</dt><dd>${num(h.committed)}</dd></div>
      <div><dt>Free</dt><dd>${h.free === null ? `<span class="unknown">Excluded</span>` : num(h.free)}</dd></div>
    </dl>
    ${discrepancy ? `<p class="warn-line">${icon("alert")} ${discrepancy}</p>` : ""}
    <dl class="rec-meta">
      <div><dt>Last physical verification</dt><dd>${stampText(h.reported)} · ${safe(h.by)}</dd></div>
      <div><dt>Valid until</dt><dd>${stampText(h.until)} · <span class="${p.hours_left <= 0 ? "alert" : p.hours_left < 6 ? "warn-text" : ""}">${validity(p.hours_left)}</span></dd></div>
      <div><dt>Posted, not yet claimed</dt><dd>${num(p.posted)} blankets</dd></div>
      <div><dt>Pending pickups</dt><dd>${p.pending_pickups ? `${num(p.pending_pickups)} (claimed or posted)` : "None"}</dd></div>
      <div><dt>Returned, awaiting recount</dt><dd>${p.returned_pending ? `<span class="warn-text">${num(p.returned_pending)} blankets</span>` : "None"}</dd></div>
      <div><dt>Collected so far</dt><dd>${p.pickups ? `${num(p.pickups)} loads · ${num(p.picked_qty)} blankets` : "None yet"}</dd></div>
    </dl>
    <div class="controls">
      <button type="button" class="btn ${p.status === "current" ? "" : "primary"}" data-action="count" data-key="${safe(key)}">Recount</button>
      ${p.status === "current" && h.free > h.posted ? `<button type="button" class="btn" data-action="pickup">Post pickup</button>` : ""}
      <button type="button" class="btn" data-hub-history="${safe(key)}">History</button>
    </div>
  </article>`;
}

function results() {
  const list = rows();
  const total = Object.keys(S.board.hubs).length;
  if (!total) return emptyState("No collection centre registered", "Register a centre by recording its first physical blanket count. Until then available stock is unknown, not zero.", `<button type="button" class="btn primary" data-action="count">Register collection centre</button>`);
  return `<p class="muted small result-count" aria-live="polite">Showing ${num(list.length)} of ${num(total)} collection centres.</p>
    ${list.length ? `<div class="rec-grid">${list.map(card).join("")}</div>` : `<div class="empty">No centre matches these filters.</div>`}`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 3) : boardError(S.boardError);
  const t = S.board.ops.totals;
  const counts = { current: 0, expired: 0, recount: 0, reconcile: 0 };
  Object.values(S.board.ops.points).forEach((p) => counts[p.status]++);
  return `<section class="card">
    ${sectionHead("Collection centres", "Available = on hand − reservations not yet collected. Expired or conflicting counts are excluded from allocation.", `${origin("team")}<button type="button" class="btn primary" data-action="count">Register collection centre</button>`)}
    <div class="status-strip" role="list">
      <span role="listitem"><b>${num(t.points)}</b> registered</span>
      <span role="listitem"><b>${num(counts.current)}</b> current</span>
      <span role="listitem"><b>${num(counts.expired)}</b> expired</span>
      <span role="listitem"><b>${num(counts.recount + counts.reconcile)}</b> discrepancies</span>
    </div>
    <form class="filters filters-3" role="search">
      <label class="search">${icon("search")}<span class="sr">Search collection centres</span><input id="cq" type="search" placeholder="Search name, organisation, area or operator" value="${safe(f.q)}" autocomplete="off"></label>
      <label><span>Status</span><select id="cStatus">${options(STATUS, f.status)}</select></label>
      <label><span>Sort</span><select id="cSort">${options(SORT, f.sort)}</select></label>
    </form>
    <div id="results">${results()}</div>
  </section>
  <section class="card">
    ${sectionHead("Inventory rules")}
    <ul class="plain-list bullets">
      <li>A recount replaces the previous on-hand figure; it is never added to it.</li>
      <li>Free = physical − reservations not yet collected. A claim reduces free stock, never the physical count.</li>
      <li>A pickup reduces both physical and reserved by the collected load. Loads in transit cannot be allocated again.</li>
      <li>Posted pickups are visible to volunteers but reserve nothing until one volunteer claims them.</li>
      <li>A count past its validity deadline is excluded from new allocations.</li>
      <li>A recount below current reservations is saved, the linked reservations are flagged for reconciliation and new claims here are blocked. No reservation is changed automatically.</li>
      <li>Returned blankets are never added automatically: the centre is recounted and the new count replaces the old one.</li>
      <li>Jackets, sweaters, socks and winter kits have their own item types in the data model and are never added to blanket quantities. Only blankets are recorded in this phase.</li>
    </ul>
  </section>`;
}

export function input(e) {
  const map = { cq: "q", cStatus: "status", cSort: "sort" };
  if (!map[e.target.id] || !$("results")) return false;
  f[map[e.target.id]] = e.target.value;
  $("results").innerHTML = results();
  return true;
}

export function click(e) {
  const b = e.target.closest("[data-hub-history]");
  if (!b) return false;
  openHistory(b.dataset.hubHistory);
  return true;
}

function openHistory(key) {
  const b = S.board;
  const h = b.hubs[key];
  if (!h) return;
  const log = b.log.filter((x) => (x.kind === "count" && x.key === key) || x.hub === key);
  const items = log.map((x) => `<li><time>${when(x.time)}</time><span><b>${safe(x.by)}</b> · ${safe(x.note)}</span><span class="muted small">revision ${num(x.revision)}</span></li>`).join("");
  const pickups = b.history.filter((x) => x.hub === key && x.picked);
  const moving = Object.values(b.trips).filter((t) => t.hub === key);
  $("detailTitle").textContent = `${h.name} · history`;
  $("detailBody").innerHTML = `
    <p class="muted small">Registered ${stampText(h.registered)} · current count ${num(h.quantity)} by ${safe(h.by)} at ${stampText(h.reported)}</p>
    <h3 class="sub">Reservations and loads in progress</h3>
    ${moving.length ? `<ul class="plain-list">${moving.map((t) => `<li><b>${safe(t.id || "")}</b><span class="muted small">${num(t.qty)} blankets · ${{ reserved: "reserved, awaiting pickup", moving: "picked up, in transit", returning: "returning to this centre" }[t.state] || t.state} · ${safe(b.sites[t.site]?.name || t.site)}</span></li>`).join("")}</ul>` : `<p class="muted small">None.</p>`}
    <h3 class="sub">Pickup history</h3>
    ${pickups.length ? `<ul class="plain-list">${pickups.map((x) => `<li><b>${safe(x.id || "")}</b><span class="muted small">${num(x.qty)} blankets picked up ${stampText(x.picked)} · ${safe(x.state)} ${stampText(x.closed)}</span></li>`).join("")}</ul>` : `<p class="muted small">No completed pickups recorded.</p>`}
    <h3 class="sub">Inventory activity</h3>
    ${items ? `<ol class="history">${items}</ol>` : `<p class="muted small">No activity in the retained log.</p>`}
    <div class="controls dialog-actions"><button type="button" class="btn primary" data-action="count" data-key="${safe(key)}">Recount</button></div>`;
  $("detail").showModal();
}
