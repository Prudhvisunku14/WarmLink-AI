// Dynamic reallocation for the Duty Officer. The server recalculates the recommended plan when the records change (a volunteer withdraws,
// stock or a requirement changes, a route closes …) and compares it with the plan the officer last reviewed. This panel shows that
// comparison and two decisions about the PLAN (approve it as the new reference, or reject it). Neither decision moves a reservation or
// custody. Confirmed reservations that no longer look deliverable are listed separately; moving one is an explicit, audited
// "reallocate" command that opens the ordinary form with the same checks as an assignment.
import { safe, num, when } from "./util.js";
import { officerGet, officerPost } from "./api.js";
import { S } from "./store.js";

let cache = null, cacheAt = 0, cacheVer = null, inflight = null, timer = 0;
const TTL = 5000;
let reviewed = "";                       // the proposal digest the officer has opened (approval needs a look first)
let note = "";                           // result of the last decision, shown once
const KIND = { replaced: "Different volunteer", new: "New pickup covered", recovered: "Recovered", lost: "No longer covered", closed: "Closed" };
const TONE = { replaced: "sev-info", new: "sev-ok", recovered: "sev-ok", lost: "sev-critical", closed: "sev-warning" };

export function reallocPanel() {
  return `<section class="card realloc-panel" data-realloc aria-live="polite"><p class="muted small">Checking whether the plan needs revising…</p></section>`;
}

async function load(force = false) {
  if (!force && cache && !cache.pending && cacheVer === S.board?.version && Date.now() - cacheAt < TTL) return cache;
  const ver = S.board?.version;
  inflight = inflight || officerGet("/api/routes/reallocation").then((d) => { cache = d; cacheAt = Date.now(); cacheVer = ver; return d; }).finally(() => { inflight = null; });
  return inflight;
}

const dist = (x) => (x === null || x === undefined ? "—" : `${x > 0 ? "+" : ""}${num(x)} km`);
const mins = (x) => (x === null || x === undefined ? "—" : `${x > 0 ? "+" : ""}${num(x)} min`);
const who = (x) => (x ? safe(String(x.volunteer).toUpperCase()) : "—");
const path = (x) => (x ? `${num(x.km)} km · ${num(x.minutes)} min` : "");

function changeRow(c) {
  const alts = (c.alternatives || []).map((a) => `${safe(a.volunteer.toUpperCase())} (${num(a.minutes)} min)`).join(", ");
  const delta = c.kind === "replaced" ? `${dist(c.extra_km)} · ${mins(c.extra_minutes)}` : c.updated ? path(c.updated) : "";
  return `<tr><td data-label="Pickup">${safe(c.pickup)}<br><span class="muted small">${safe(c.site)} · ${num(c.qty)} blankets</span></td>
    <td data-label="Change"><span class="badge ${TONE[c.kind] || "sev-info"}">${safe(KIND[c.kind] || c.kind)}</span></td>
    <td data-label="Previous">${who(c.previous)}<br><span class="muted small">${safe(path(c.previous))}</span></td>
    <td data-label="Updated">${who(c.updated)}<br><span class="muted small">${safe(delta)}</span></td>
    <td data-label="Why">${safe(c.reason || "")}${alts ? `<br><span class="muted small">Alternatives: ${alts}</span>` : ""}</td></tr>`;
}

function proposal(d) {
  const p = d.proposal, t = p.totals;
  const open = reviewed === d.digest;
  const tiles = `<div class="rp-tiles">
      <div><span class="muted small">Planned blankets</span><b>${num(t.blankets_before)} → ${num(t.blankets_after)}</b></div>
      <div><span class="muted small">Lost</span><b>${num(t.lost_blankets)}</b></div>
      <div><span class="muted small">Recovered or new</span><b>${num(t.recovered_blankets)}</b></div>
      <div><span class="muted small">Extra distance</span><b>${dist(t.extra_km)}</b></div>
      <div><span class="muted small">Extra time</span><b>${mins(t.extra_minutes)}</b></div>
      <div><span class="muted small">Shelters affected</span><b>${num(p.affected_shelters.length)}</b></div>
    </div>`;
  const events = p.events.length ? `<ul class="rp-events small">${p.events.map((e) => `<li><b>${safe(e.label)}.</b> ${safe(e.text)}</li>`).join("")}</ul>` : "";
  const table = p.changes.length
    ? `<div class="table-scroll"><table class="dm-table rp-table"><thead><tr><th>Pickup</th><th>Change</th><th>Previous plan</th><th>Updated recommendation</th><th>Reason and alternatives</th></tr></thead><tbody>${p.changes.map(changeRow).join("")}</tbody></table></div>`
    : `<p class="small">The recommended assignments are unchanged by these events.</p>`;
  const where = p.affected_shelters.length ? `<p class="small"><b>Shelters affected:</b> ${p.affected_shelters.map(safe).join(", ")}.</p>` : "";
  const comp = p.components ? `<p class="muted small">${safe(`${p.components.affected} of ${p.components.total} independent groups of pickups were touched. ${p.components.note}`)}</p>` : "";
  return `<div class="rp-block">
    <p class="small"><b>${safe(p.explanation)}</b></p>
    ${tiles}
    <div class="rp-actions">
      <button type="button" class="btn" data-rp-review aria-expanded="${open}">${open ? "Hide revised plan" : "Review revised plan"}</button>
      <button type="button" class="btn primary" data-rp-decide="approve" ${open ? "" : "disabled"} title="${open ? "" : "Review the revised plan first"}">Approve reallocation</button>
      <button type="button" class="btn" data-rp-decide="reject" ${open ? "" : "disabled"}>Reject</button>
    </div>
    <p class="muted small">Approving makes this the plan you last reviewed; rejecting hides it until the records change again. Neither assigns, cancels or moves anything: reservations stay with their volunteers until you reallocate one below.</p>
    <div class="rp-review" ${open ? "" : "hidden"}>
      <h3 class="rp-h3">What changed</h3>${events || `<p class="small muted">No record changed.</p>`}
      <h3 class="rp-h3">Revised plan against the previous one</h3>${table}${where}${comp}
    </div></div>`;
}

function alerts(d) {
  if (!d.alerts.length) return "";
  const card = (a) => {
    const cands = a.candidates.length
      ? `<ul class="rp-cands">${a.candidates.map((c) => `<li><span><b>${safe(c.volunteer.toUpperCase())}</b> <span class="muted small">${num(c.km)} km · ${num(c.minutes)} min · ${c.margin_min === null || c.margin_min === undefined ? "margin unknown" : `${num(c.margin_min)} min to spare`}${c.status === "feasible" ? "" : " · needs verification"}</span></span>
          <button type="button" class="btn" data-action="reallocate" data-key="${safe(a.delivery)}" data-ref="${safe(c.volunteer)}">Reassign to ${safe(c.volunteer.toUpperCase())}</button></li>`).join("")}</ul>`
      : `<p class="small muted">${safe(a.note || "No other volunteer can take this load as things stand.")}</p>`;
    return `<li class="rp-alert"><p class="small"><b>${safe(a.delivery)}</b> · ${num(a.qty)} blankets to ${safe(a.site)} from ${safe(a.hub)} · held by <b>${safe(a.volunteer.toUpperCase())}</b> <span class="badge sev-warning">Reservation locked</span></p>
      <ul class="small rp-why">${a.reasons.map((r) => `<li>${safe(r.text)}</li>`).join("")}</ul>${cands}</li>`;
  };
  return `<div class="rp-block"><h3 class="rp-h3">Confirmed reservations that need a decision</h3>
    <p class="muted small">These loads stay with their volunteers until you move them. Nothing is reassigned automatically.</p>
    <ul class="rp-alerts">${d.alerts.map(card).join("")}</ul></div>`;
}

function decisions(d) {
  if (!d.decisions || !d.decisions.length) return "";
  return `<details class="rp-log"><summary class="small">Recent decisions (${num(d.decisions.length)})</summary><ul class="small">${d.decisions.map((x) =>
    `<li>${safe(when(x.time))} IST · ${safe(x.officer)} ${x.decision === "approve" ? "approved" : "rejected"} a plan with ${num(x.changes)} change${x.changes === 1 ? "" : "s"} (${num(x.lost)} lost, ${num(x.recovered)} recovered).</li>`).join("")}</ul></details>`;
}

function body(d) {
  if (d.pending) return `<h2 class="as-h">Dynamic reallocation</h2><p class="muted small"><b>${safe(d.analysis.label)}.</b> ${safe(d.analysis.message || "")}</p>`;
  const quiet = !d.has_changes || (d.dismissed && !d.alerts.length);
  const head = `<h2 class="as-h">Dynamic reallocation <span class="muted small">Plan ${num(d.reference.covered)} pickups · ${num(d.reference.blankets)} blankets at the last review (${safe(when(d.reference.at))}); now ${num(d.current.covered)} · ${num(d.current.blankets)}${d.demo ? " · simulated data" : ""}</span></h2>`;
  const say = note ? `<p class="small rp-note" role="status">${safe(note)}</p>` : "";
  if (quiet) {
    const dismissed = d.dismissed && d.has_changes ? " You rejected the latest proposal; it returns if the records change again." : "";
    return `${head}${say}<p class="small">The recommended plan is unchanged since you last reviewed it.${safe(dismissed)} Recalculated when volunteers, stock, requirements, deadlines or routes change; a burst of changes is answered once.</p>${decisions(d)}`;
  }
  const showProposal = !d.dismissed && (d.proposal.events.length || d.proposal.changes.length);
  return `${head}${say}${showProposal ? proposal(d) : ""}${alerts(d)}${decisions(d)}
    <p class="muted small as-foot">Routing: ${safe(d.provider.label || d.provider.name || "")}. Derived recommendations: the plan is recalculated from the records; confirmed assignments and custody are never changed here.</p>`;
}

function paint(d) {
  for (const h of document.querySelectorAll("[data-realloc]")) if (h.isConnected) { h.innerHTML = body(d); h.dataset.digest = d.digest || ""; }
}

export async function mountReallocPanels(root = document) {
  const hosts = [...root.querySelectorAll("[data-realloc]")];
  if (!hosts.length) return;
  window.clearTimeout(timer);
  try {
    const d = await load();
    paint(d);
    if (d.pending) timer = window.setTimeout(() => { cache = null; mountReallocPanels(document); }, Math.max(1000, (d.retry_after_s || 2) * 1000));
  } catch (e) {
    for (const h of hosts) if (h.isConnected) h.innerHTML = `<p class="muted small">The reallocation check is not available: ${safe(e.message || "error")}.</p>`;
  }
}

export const refreshReallocPanels = () => { cache = null; return mountReallocPanels(document); };

async function decide(kind) {
  const d = cache;
  if (!d || !d.digest) return;
  for (const b of document.querySelectorAll("[data-rp-decide]")) b.disabled = true;
  try {
    const out = await officerPost("/api/routes/reallocation", { decision: kind, digest: d.digest });
    cache = out;
    cacheAt = Date.now();
    cacheVer = S.board?.version;
    reviewed = "";
    note = kind === "approve" ? "Approved. This plan is now the one you last reviewed. No reservation was changed." : "Rejected. The proposal is hidden until the records change again. No reservation was changed.";
    paint(out);
  } catch (e) {
    note = e.status === 409 ? "The records changed while you were reviewing. This is the latest proposal." : `Not saved: ${e.message}`;
    cache = null;
    await mountReallocPanels(document);
  }
}

// Delegated, installed once: the panel is repainted by innerHTML so its buttons come and go.
document.addEventListener("click", (e) => {
  const r = e.target.closest("[data-rp-review]");
  if (r && cache) {
    reviewed = reviewed === cache.digest ? "" : cache.digest;
    note = "";
    paint(cache);
    return;
  }
  const b = e.target.closest("[data-rp-decide]");
  if (b && !b.disabled) decide(b.dataset.rpDecide);
});
