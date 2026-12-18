// Demand Overview (Duty Officer): the single place to see how incoming requests and citizen reports
// move towards verified, allocatable demand. Counts are recorded events (zero means none recorded);
// blanket totals stay unknown until a requirement has been verified.
import { safe, num, icon, when } from "../util.js";
import { sectionHead, origin } from "../components.js";
import { need, slot, summary, loading, failed, empty, pill, urgencyPill, common, fmt, refresh } from "./demand-core.js";
import { inviteDialog } from "./queue.js";

export const meta = { title: "Demand Overview", sub: "From incoming request to verified requirement. Nothing here becomes demand until a Duty Officer verifies it." };

const metric = (ico, label, value, sub, go, tone = "", src = "recorded") => `<a class="metric ${tone}" href="#${go}">
  <span class="metric-ico">${icon(ico)}</span><span class="metric-body"><span class="metric-label">${label}</span><span class="metric-value">${value}</span><span class="metric-sub">${sub}</span></span>
  <span class="metric-src src-${src === "recorded" ? "verified" : "none"}">${src === "recorded" ? "Recorded" : "Awaiting records"}</span></a>`;
const unknown = `<span class="unknown">Awaiting verified records</span>`;

function metrics(c) {
  const none = c.verified === 0;
  return `<div class="dm-metrics">
    ${metric("requests", "Pending requests", num(c.pending), "waiting to be picked up", "incoming", c.pending ? "tone-warn" : "")}
    ${metric("alert", "Citizen reports", num(c.reports_new), "awaiting review", "reports", c.reports_new ? "tone-warn" : "")}
    ${metric("clock", "Under verification", num(c.under_verification), "being confirmed", "queue")}
    ${metric("check", "Verified requirements", num(c.verified), "confirmed by an officer", "verified")}
    ${metric("alert", "Urgent verified", num(c.urgent_verified), "high or critical, still short", "verified", c.urgent_verified ? "tone-crit" : "")}
    ${metric("box", "Total outstanding demand", none || c.outstanding_blankets === null ? unknown : num(c.outstanding_blankets), "committed + unallocated", "verified", "", none ? "none" : "recorded")}
    ${metric("layers", "Committed demand", none || c.allocated_blankets === null ? unknown : num(c.allocated_blankets), c.demand_ledger?.returning_to_suppliers ? `reserved or moving to a shelter · ${num(c.demand_ledger.returning_to_suppliers)} more are on their way back` : "reserved or moving to a shelter", "deliveries", "", none ? "none" : "recorded")}
    ${metric("alert", "Remaining unallocated demand", none || c.unallocated_blankets === null ? unknown : num(c.unallocated_blankets), "still needs a delivery", "verified", "", none ? "none" : "recorded")}
    ${metric("check", "Fulfilled requests", num(c.fulfilled), "receipt confirmed", "verified")}
    ${metric("clock", "Expired requests", num(c.expired), "validity or deadline passed", "incoming")}
    ${metric("filter", "Potential duplicates", num(c.duplicates), "flagged for comparison", "queue", c.duplicates ? "tone-warn" : "")}
  </div>`;
}

const factors = (f) => `<ul class="factor-list">${f.filter((x) => x.points).map((x) => `<li><b>+${x.points}</b><span>${safe(x.label)}</span></li>`).join("")}</ul>`;

function potential(p) {
  const items = p.items.slice(0, 5);
  const body = items.length ? `<div class="prio-list">${items.map((x) => `<article class="prio-item band-${x.band}">
      <div class="row"><b><button type="button" class="link-btn" data-shelter="${safe(x.code)}">${safe(x.name)}</button></b><span class="stat-pill ${x.band === "high" ? "critical" : x.band === "medium" ? "high" : ""}">${x.band === "high" ? "▲ " : ""}${safe(x.band)} · ${x.score}</span></div>
      <p class="small">NS ${safe(x.code)} · ${safe(x.explanation)}</p>
      <details class="small"><summary>Why this score</summary>${factors(x.factors)}</details>
      <div class="controls"><button type="button" class="btn" data-dm-invite="${safe(x.code)}" data-name="${safe(x.name)}">Create verification link</button><a class="btn" href="#requests">Record a confirmed requirement</a></div></article>`).join("")}</div>`
    : empty("No shelters to follow up", p.unavailable ? "The public shelter report is not available, so nothing can be ranked." : "No shelter currently shows an attendance rise, over-capacity reading, missing report or waiting request.");
  return `<section class="card" aria-labelledby="pnHead">${sectionHead('<span id="pnHead">Potential need requiring verification</span>', "Public figures and unverified submissions. This is a list of whom to call, not demand.", origin("derived"))}
    ${p.context ? `<p class="muted small">${icon("info")} ${safe(p.context.text)}</p>` : ""}${body}
    ${p.items.length > 5 ? `<p class="small muted">Showing 5 of ${p.items.length}. <a href="#intelligence/follow">See every shelter in Shelter Intelligence</a>.</p>` : ""}
    <details class="small how"><summary>How this ranking works</summary><p>${safe(p.method)}</p></details></section>`;
}

function verified(v, supply) {
  const items = v.items.slice(0, 8);
  const body = items.length ? `<div class="prio-list">${items.map((x) => `<article class="prio-item band-${x.band}">
      <div class="row"><b>${safe(x.name)}</b><span class="stat-pill ${x.band === "high" ? "critical" : x.band === "medium" ? "high" : ""}">${x.band === "high" ? "▲ " : ""}${safe(x.band)} · ${x.score}</span></div>
      <p class="small">${fmt(x.shortage)} blankets still need allocation${x.hours_left !== null ? ` · due in ${Math.round(x.hours_left)} h` : ""} · ${urgencyPill(x.urgency)}</p>
      <p class="small muted">${safe(x.explanation)}</p><details class="small"><summary>Why this score</summary>${factors(x.factors)}</details></article>`).join("")}</div>
      <p class="small muted">${supply === null ? "No verified stock is recorded yet, so allocation cannot start." : `${num(supply)} verified blankets are currently free.`} <a href="#optimisation">Open Allocation Optimisation</a></p>`
    : empty("No verified requirements to allocate", "When a Duty Officer verifies a request, its remaining shortage is ranked here and offered to the allocation optimiser.", `<a class="btn" href="#queue">Open Verification Queue</a>`);
  return `<section class="card" aria-labelledby="vdHead">${sectionHead('<span id="vdHead">Verified demand requiring allocation</span>', "Officer-confirmed shortages only. Public attendance is not used here.", origin("derived"))}${body}
    <details class="small how"><summary>How this ranking works</summary><p>${safe(v.method)}</p></details></section>`;
}

const noteItem = (n) => `<li class="note-${safe(n.severity)}"><a href="#${safe(n.route)}"><b>${safe(n.title)}</b><span class="muted small">${safe(n.detail)}</span></a></li>`;

export function render() {
  const s = summary();
  const p = need("priority", "/api/demand/priority");
  const sl = slot("summary");
  if (!s) return sl.status === "error" ? failed(sl, "all") : loading("Loading demand figures…");
  const flow = ["Incoming request", "Human verification", "Confirmed requirement", "Verified stock", "Volunteer and route", "Optimiser review", "Pickup", "Delivery", "Receipt"]
    .map((t, i) => `<li><span class="step-n" aria-hidden="true">${i + 1}</span>${t}</li>`).join("");
  const notes = s.notifications.length ? `<ul class="plain-list note-list">${s.notifications.map(noteItem).join("")}</ul>`
    : empty("Nothing needs attention", "New requests, citizen reports and expiring requirements appear here as they happen.");
  return `<section class="card">${sectionHead("Demand pipeline", "Every step after the first needs a person. Pending, rejected, duplicate and expired requests never reach the optimiser.", `<a class="btn primary" href="#queue">Open Verification Queue</a>`)}
      <ol class="flow-strip">${flow}</ol></section>
    ${metrics(s.counts)}
    <section class="card" aria-labelledby="nxHead">${sectionHead('<span id="nxHead">Needs attention</span>', `Updated ${when(s.now)}`)}${notes}</section>
    <div class="two-col">${p ? potential(p.potential) : loading("Ranking shelters…")}${p ? verified(p.verified, p.supply) : loading("Ranking requirements…")}</div>`;
}

export function mount() {}

export function click(e) {
  if (common(e, refresh)) return false;
  const inv = e.target.closest("[data-dm-invite]");
  if (inv) { inviteDialog(inv.dataset.dmInvite, inv.dataset.name); return false; }
  return false;
}
