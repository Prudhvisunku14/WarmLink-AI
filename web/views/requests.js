// Shelter Requests: needs confirmed directly by shelters, linked to the DUSIB
// list by official code when one exists. Occupancy never creates a request.
import { $, safe, num, icon, when } from "../util.js";
import { recordBadge, origin, emptyState, skeleton, boardError, sectionHead, options, stampText, stateBadge } from "../components.js";
import { S } from "../store.js";

export const meta = {
  title: "Shelter Requests",
  sub: "Outstanding blanket needs confirmed by each shelter, with commitments and deliveries against them.",
};

const STATUS = { all: "All statuses", open: "Open", committed: "Fully committed", fulfilled: "Fulfilled", expired: "Expired", reconcile: "Reconciliation required" };
const RANK = { reconcile: 0, expired: 1, open: 2, committed: 3, fulfilled: 4 };
const f = { q: "", status: "all" };

function rows() {
  const b = S.board;
  const q = f.q.trim().toLowerCase();
  return Object.entries(b.sites)
    .map(([key, s]) => ({ key, s, r: b.ops.requests[key] }))
    .filter(({ s, r }) => (f.status === "all" || r.status === f.status) && (!q || s.name.toLowerCase().includes(q) || (s.ref?.code || "").includes(q)))
    .sort((a, c) => RANK[a.r.status] - RANK[c.r.status] || a.s.until.localeCompare(c.s.until));
}

function card({ key, s, r }) {
  const b = S.board;
  const city = (b.ops.cities.find((c) => c.id === (s.city || "delhi")) || {}).name || s.city;
  const conflict = r.status === "reconcile"
    ? `<p class="warn-line">${icon("alert")} The confirmed request (${num(s.quantity)}) is below the ${num(r.committed)} blankets already committed. Linked deliveries are flagged: reservations not yet collected can be reduced or cancelled; loads already with a volunteer stay in custody until a partial receipt, an approved redirect or a return.</p>`
    : r.status === "expired" ? `<p class="warn-line">${icon("clock")} The receive-by deadline has passed. Reconfirm the outstanding need with the shelter.</p>` : "";
  const uncovered = (r.remaining ?? 0) - r.posted;
  const noRoute = r.status === "open" && uncovered > 0 && r.routable === 0;
  const incoming = r.in_transit;
  return `<article class="rec-card ${r.status === "reconcile" || r.status === "expired" ? "rec-attn" : ""}" aria-labelledby="site-${safe(key)}">
    <div class="rec-head"><div><h3 id="site-${safe(key)}">${safe(s.name)}</h3><p class="muted small">${s.ref ? `NS ${safe(s.ref.code)} · DUSIB` : "No official code"} · ${safe(city)} · Blankets</p></div>${recordBadge(r.status)}</div>
    <dl class="rec-figs">
      <div><dt>Confirmed outstanding</dt><dd>${num(s.quantity)}</dd></div>
      <div><dt>Reserved · in transit</dt><dd>${num(r.reserved)} · ${num(incoming)}</dd></div>
      <div><dt>Uncommitted</dt><dd>${r.remaining === null ? `<span class="unknown">Excluded</span>` : num(r.remaining)}</dd></div>
    </dl>
    ${conflict}
    ${noRoute ? `<p class="inline-note">${icon("info")} <span>No transport yet for ${num(uncovered)}: post a shared pickup or confirm a volunteer route.</span></p>` : ""}
    <dl class="rec-meta">
      <div><dt>Receive by</dt><dd>${stampText(s.until)}</dd></div>
      <div><dt>Confirmed</dt><dd>${stampText(s.reported)} · ${safe(s.by)}</dd></div>
      <div><dt>Received so far</dt><dd>${r.received_count ? `${num(r.received_qty)} blankets in ${num(r.received_count)} receipt${r.received_count === 1 ? "" : "s"}` : "None recorded"}</dd></div>
      <div><dt>Incoming deliveries</dt><dd>${r.active.length ? `${num(r.active.length)}${r.posted ? ` · ${num(r.posted)} posted, unclaimed` : ""}` : r.posted ? `${num(r.posted)} posted, unclaimed` : "None"}</dd></div>
    </dl>
    <div class="controls">
      <button type="button" class="btn ${r.status === "reconcile" || r.status === "expired" ? "primary" : ""}" data-action="request" data-key="${safe(key)}">Update requirement</button>
      <button type="button" class="btn ${incoming ? "primary" : ""}" data-site-detail="${safe(key)}">${incoming ? "Confirm receipts" : "Incoming and received"}</button>
      ${noRoute ? `<button type="button" class="btn" data-action="pickup" data-key="${safe(key)}">Post pickup</button>` : ""}
    </div>
  </article>`;
}

function results() {
  const total = Object.keys(S.board.sites).length;
  if (!total) return emptyState("No shelter request recorded", "Record a request only after a shelter confirms how many blankets it still needs. Attendance in the public report is not a request.", `<button type="button" class="btn primary" data-action="request">Record shelter request</button><a class="btn" href="#intelligence/follow">See shelters to contact</a>`);
  const list = rows();
  return `<p class="muted small result-count" aria-live="polite">Showing ${num(list.length)} of ${num(total)} requests.</p>
    ${list.length ? `<div class="rec-grid">${list.map(card).join("")}</div>` : `<div class="empty">No request matches these filters.</div>`}`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 3) : boardError(S.boardError);
  const t = S.board.ops.totals;
  return `<p class="note-unverified">${icon("info")} These are the confirmed requirements the planner uses: the single ledger of verified demand. Requests from shelters and the public arrive in <a href="#incoming">Demand Management</a> and appear here only after a Duty Officer verifies them in the <a href="#queue">Verification Queue</a>.</p>
  <section class="card">
    ${sectionHead("Shelter requests", `${num(t.requests_current)} of ${num(t.requests)} requests current · confirmed outstanding demand ${t.need === null ? "unreported" : num(t.need) + " blankets unassigned"}.`, `${origin("team")}<button type="button" class="btn primary" data-action="request">Record shelter request</button>`)}
    <form class="filters filters-2" role="search">
      <label class="search">${icon("search")}<span class="sr">Search requests</span><input id="rq" type="search" placeholder="Search shelter name or NS code" value="${safe(f.q)}" autocomplete="off"></label>
      <label><span>Status</span><select id="rStatus">${options(STATUS, f.status)}</select></label>
    </form>
    <div id="results">${results()}</div>
  </section>
  <section class="card">
    ${sectionHead("How requests work")}
    <ul class="plain-list bullets">
      <li>Choose the shelter from the DUSIB public list so the request carries its official NS code. Shelters outside the list can be entered by name.</li>
      <li>Uncommitted = confirmed outstanding − reserved − in transit.</li>
      <li>The shelter confirms the actual quantity received. A partial receipt reduces the outstanding request by that amount only; the rest stays in transit with the volunteer.</li>
      <li>A requirement reduced below its commitments is saved and the linked deliveries are flagged. Before pickup a coordinator can reduce or cancel a reservation. After pickup the goods stay with the volunteer; a coordinator can approve a redirect to another verified request or a return. Nothing is redirected or marked delivered automatically.</li>
    </ul>
  </section>`;
}

export function input(e) {
  const map = { rq: "q", rStatus: "status" };
  if (!map[e.target.id] || !$("results")) return false;
  f[map[e.target.id]] = e.target.value;
  $("results").innerHTML = results();
  return true;
}

export function click(e) {
  const b = e.target.closest("[data-site-detail]");
  if (!b) return false;
  openSite(b.dataset.siteDetail);
  return true;
}

function openSite(key) {
  const b = S.board;
  const s = b.sites[key];
  if (!s) return;
  const states = b.ops.states;
  const mine = b.ops.deliveries.filter((d) => d.site === key);
  const active = mine.filter((d) => !d.closed_record && (d.custody === "reserved" || d.custody === "moving"));
  const routes = mine.filter((d) => d.state === "open");
  const posted = b.ops.pickups.filter((p) => p.site === key && p.status === "open");
  const receipts = [];
  b.ops.deliveries.forEach((d) => (d.receipts || []).forEach((r) => r.site === key && receipts.push({ ...r, id: d.id, driver: d.driver })));
  receipts.sort((x, y) => y.time.localeCompare(x.time));
  const legacy = mine.filter((d) => d.backend === "delivered" && !(d.receipts || []).length);
  const amount = (d) => d.custody === "moving" ? `${num(d.remaining)} in transit${d.delivered ? ` (${num(d.delivered)} already received)` : ""}` : `${num(d.qty)} reserved, awaiting pickup`;
  const row = (d, btn = "") => `<li class="dl-row"><div><b>${safe(d.id || d.driver)}</b> ${stateBadge(d.state, states)}<span class="muted small">${d.kind === "route" ? `${num(d.qty)} suggested` : amount(d)} from ${safe(b.hubs[d.hub]?.name || d.hub_name || d.hub)} · volunteer ${safe(d.driver)} · arrival ${when(d.arrival)}</span>${d.issue ? `<span class="alert small">${safe(d.issue)}</span>` : ""}</div>${btn}</li>`;
  $("detailTitle").textContent = s.name;
  $("detailBody").innerHTML = `
    <p class="muted small">${s.ref ? `NS ${safe(s.ref.code)} · DUSIB · ` : ""}request ${num(s.quantity)} confirmed ${stampText(s.reported)} by ${safe(s.by)} · receive by ${stampText(s.until)}</p>
    <h3 class="sub">Incoming deliveries</h3>
    ${active.length ? `<ul class="plain-list">${active.map((d) => row(d, (d.next || []).includes("receive") ? `<button type="button" class="btn primary" data-action="receive" data-key="${safe(d.journey ? d.id : d.driver)}">Confirm receipt (full or partial)</button>` : "")).join("")}</ul>` : `<p class="muted small">None.</p>`}
    <h3 class="sub">Posted pickups, not yet claimed</h3>
    ${posted.length ? `<ul class="plain-list">${posted.map((p) => `<li><b>${safe(p.id)}</b> <span class="muted small">${num(p.quantity)} from ${safe(p.hub_name)} · collect by ${when(p.pickup_by)}</span></li>`).join("")}</ul>` : `<p class="muted small">None.</p>`}
    <h3 class="sub">Volunteer routes to this shelter</h3>
    ${routes.length ? `<ul class="plain-list">${routes.map((d) => row(d)).join("")}</ul>` : `<p class="muted small">No open route offers end here.</p>`}
    <h3 class="sub">Confirmed receipts</h3>
    ${receipts.length || legacy.length ? `<ul class="plain-list">${receipts.map((r) => `<li><b>${num(r.qty)}</b> received · ${safe(r.id)} <span class="muted small">${when(r.time)} · confirmed by ${safe(r.by)}</span></li>`).join("")}${legacy.map((d) => row(d)).join("")}</ul>` : `<p class="muted small">No receipt recorded yet.</p>`}
    <div class="controls dialog-actions"><button type="button" class="btn primary" data-action="request" data-key="${safe(key)}">Update request</button></div>`;
  $("detail").showModal();
}
