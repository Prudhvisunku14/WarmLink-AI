// "Which pickup needs a backup?": read-only derived analysis (Phase 4).
// Everything shown comes from GET /api/analysis. Nothing here sends a command,
// and no figure is computed in the browser except bar widths.
import { safe, num, icon, when } from "../util.js";
import { tile, skeleton, sectionHead } from "../components.js";
import { S } from "../store.js";
import { allocStrip } from "../alloc-strip.js";
import { reallocPanel } from "../realloc-panel.js";

const SEV = {
  critical: ["▲", "sev-critical", "Needs a backup now"],
  high: ["◆", "sev-warning", "Backup would cost capacity"],
  watch: ["●", "sev-info", "Capacity kept, pickup uncovered"],
  ok: ["✓", "sev-ok", "Backup verified"],
  unassigned: ["–", "sev-none", "Not in the optimal plan"],
};
const UNPROVEN = ["◆", "sev-warning", "Backup not established"];
const OPT = {
  feasible: ["sev-ok", "✓ Feasible backup"],
  feasible_capacity_loss: ["sev-warning", "◆ Feasible backup with capacity loss"],
  infeasible: ["sev-none", "✕ Infeasible backup"],
  unverified: ["sev-warning", "? Unverified backup"],
  timeout: ["sev-warning", "◷ Solver timeout"],
};
const sevBadge = (s, p) => {
  const [mark, cls, label] = p?.backup_status === "unverified" ? UNPROVEN : SEV[s] || SEV.unassigned;
  return `<span class="badge ${cls}"><span aria-hidden="true">${mark}</span> ${label}</span>`;
};
const hm = (iso) => (iso ? safe(iso.slice(5, 16).replace("T", " ")) : "—");
const unknown = (t = "Unknown") => `<span class="unknown">${t}</span>`;
const val = (n) => (n === null || n === undefined ? unknown() : num(n));
const range = (r, unit = "") => (r ? `${num(r[0])}–${num(r[1] ?? r[0])}${unit} <small>(not proven)</small>` : unknown());
// Exact value only when proven; otherwise a proven range, otherwise unavailable.
const crit = (v) => (v.criticality !== null && v.criticality !== undefined ? num(v.criticality)
  : v.criticality_upper !== null && v.criticality_upper !== undefined ? range([v.criticality_lower, v.criticality_upper])
  : unknown("Unavailable"));
export const PROV = {
  live: ["badge sev-info", "Live public data"],
  verified: ["badge sev-ok", "Verified operational"],
  derived: ["badge sev-info", "Derived optimisation"],
  travel: ["badge sev-warning", "Travel feasibility unverified"],
  missing: ["badge sev-none", "Missing information"],
  expired: ["badge sev-critical", "Expired information"],
};
export const prov = (k) => `<span class="${PROV[k][0]} prov" data-prov="${k}">${PROV[k][1]}</span>`;

const TITLES = { all: "Which pickup needs a backup?", backup: "Which pickup needs a backup?", allocation: "Allocation optimisation" };
const SUBS = {
  allocation: "The most blankets assignable now and how much each volunteer matters. Read-only.",
  backup: "Read-only. Nothing is assigned, cancelled or redirected.",
};

function head(a, mode = "all") {
  const badge = a?.status === "ok"
    ? (a.exact ? `<span class="badge sev-ok"><span aria-hidden="true">✓</span> Proven optimum</span>`
      : `<span class="badge sev-warning"><span aria-hidden="true">◆</span> Feasible, not proven optimal</span>`)
    : "";
  return sectionHead(TITLES[mode],
    SUBS[mode] || "What-if scenarios on confirmed records. Read-only.",
    `${prov("derived")}${a?.status === "ok" ? prov("travel") : ""}${badge}`);
}

// One readiness checklist: each missing item has exactly one permitted next step.
const READY = {
  hub: ["Verified inventory", "collection", "Record a count"],
  site: ["Confirmed shelter requirements", "requests", "Add a requirement"],
  volunteer: ["Eligible volunteers", "volunteers", "Open volunteers"],
  pickup: ["Valid pickups or routes", "pickups", "Post a pickup"],
};
const READY_ORDER = ["hub", "site", "volunteer", "pickup"];
function checklist(a) {
  const byKey = Object.fromEntries(a.checklist.map((c) => [c.key, c]));
  const rows = READY_ORDER.filter((k) => byKey[k]).map((k) => {
    const c = byKey[k], [label, route, btn] = READY[k];
    return `<li class="${c.have ? "have" : "need"}"><span class="chk" aria-hidden="true">${c.have ? "✓" : "○"}</span>
      <div class="chk-main"><b>${label}</b> <span class="sr-only">${c.have ? "available" : "missing"}</span><span class="muted small">${safe(c.detail)}</span></div>
      ${c.have ? `<span class="badge sev-ok">✓ Ready</span>` : `<a class="btn" href="#${route}">${btn}</a>`}</li>`;
  }).join("");
  return `<ul class="checklist" aria-label="Readiness checklist">${rows}</ul>`;
}

function bars(rows, max, unit) {
  return rows.map((r) => {
    const w = max ? Math.round((100 * r.value) / max) : 0;
    return `<div class="bar-row"><span class="bar-label">${safe(r.label)}</span>
      <span class="bar" role="img" aria-label="${safe(r.label)}: ${r.value} ${unit}"><span class="bar-fill ${r.tone || ""}" style="width:${w}%"></span></span>
      <span class="bar-val">${num(r.value)}${r.note ? ` <small>${safe(r.note)}</small>` : ""}</span></div>`;
  }).join("");
}

function compare(a) {
  if (a.worst_remaining === null || a.worst_remaining === undefined) return "";
  const max = Math.max(a.F, 1);
  return `<div class="bar-chart" aria-label="Current versus remaining capacity">
    <h3 class="mini">Current versus remaining capacity</h3>
    ${bars([{ label: a.exact ? "Assignable now" : "Assignable now (at least)", value: a.F, tone: "good" },
      { label: a.worst_volunteer ? `If ${a.worst_volunteer} withdrew` : a.worst_tied?.length > 1 ? `If any one of ${a.worst_tied.length} tied volunteers withdrew` : "Worst single withdrawal", value: a.worst_remaining, tone: a.at_risk ? "warn" : "good", note: a.at_risk ? `−${a.at_risk}` : "no loss" }], max, "blankets")}</div>`;
}

function ranking(a) {
  const max = Math.max(1, ...a.volunteers.map((v) => v.criticality || 0));
  const rows = a.volunteers.map((v) => ({
    label: `${v.rank}${v.tied_with?.length ? "=" : "."} ${v.code}`, value: v.criticality ?? v.criticality_lower ?? 0, tone: (v.criticality ?? v.criticality_lower) ? "warn" : "good",
    note: v.criticality === null ? (v.criticality_upper === null ? "unavailable" : `${v.criticality_lower}–${v.criticality_upper} not proven`) : v.criticality ? `${v.capacity_loss_pct ?? "?"}% of F${v.exact ? "" : " · not proven"}` : "none",
  }));
  const table = a.volunteers.map((v) => `<tr><td>${v.rank}${v.tied_with?.length ? "=" : ""}</td><td>${safe(v.code)}</td><td class="num">${crit(v)}</td><td class="num">${v.without === null || v.without === undefined ? (v.without_upper === null || v.without_upper === undefined ? unknown() : range([v.without_lower, v.without_upper])) : num(v.without)}</td>
    <td>${hm(v.earliest)}</td><td>${v.assigned.length ? safe(v.assigned.join(", ")) : v.ride_load ? `route load ${v.ride_load}` : "not in the plan"}</td><td class="small">${safe(v.why)}</td></tr>`).join("");
  return `<div class="bar-chart"><h3 class="mini">Volunteer criticality (blankets lost if unavailable)</h3>${bars(rows, max, "blankets")}${a.volunteers.some((v) => v.tied_with?.length) ? `<p class="muted small">"=" marks a tied rank. Volunteers who tie are equally critical; the order among them is only alphabetical or by departure time.</p>` : ""}</div>
    <details class="table-view"><summary>Table view</summary><div class="table-scroll"><table class="data">
    <thead><tr><th>#</th><th>Volunteer</th><th>Criticality</th><th>F without</th><th>Earliest</th><th>Carries</th><th>Why</th></tr></thead><tbody>${table}</tbody></table></div></details>`;
}

function option(o) {
  const checks = o.checks.map((c) => `<li class="${c.ok ? "ok" : c.ok === null ? "unk" : "no"}"><span aria-hidden="true">${c.ok ? "✓" : c.ok === null ? "?" : "✕"}</span> ${safe(c.name)} <span class="muted small">· ${safe(c.detail)}</span></li>`).join("");
  const [cls, label] = OPT[o.status] || OPT.unverified;
  return `<details class="opt ${o.verified ? "verified" : ""}" data-backup-status="${safe(o.status)}"><summary><b>${safe(o.volunteer)}</b>
    <span class="badge ${cls}">${label}</span>
    <span class="muted small">${safe(o.explanation)}${o.uncovered.length ? ` Uncovered: ${safe(o.uncovered.join(", "))}.` : ""}</span></summary><ul class="checks">${checks}</ul></details>`;
}

function pickupCard(p) {
  const opts = p.options.length ? p.options.map(option).join("") : `<p class="muted small">No other eligible volunteer to test.</p>`;
  return `<article class="bk-card sev-${p.severity}" aria-label="Pickup ${safe(p.id)}">
    <div class="bk-head"><div><h3>${safe(p.id)} · ${num(p.qty)} blankets</h3>
    <p class="muted small">${safe(p.hub_name)} → ${safe(p.site_name)} · pick up by ${hm(p.pickup_by)} · deliver by ${hm(p.deliver_by)} IST</p></div>${sevBadge(p.severity, p)}</div>
    <p class="small"><b>Assigned in the optimal plan:</b> ${p.assigned ? safe(p.assigned) : "nobody"}${p.severity === "unassigned" ? "" : ` · criticality ${p.criticality !== null && p.criticality !== undefined ? num(p.criticality) : p.criticality_range && p.criticality_range[1] !== null ? range(p.criticality_range) : unknown("unavailable")}`}</p>
    <p class="small">${prov("derived")} ${prov("travel")}</p>
    <ul class="why">${p.reasons.map((r) => `<li>${safe(r)}</li>`).join("")}</ul>
    ${p.severity === "unassigned" ? "" : `<div class="opts"><h4>Backup options (derived)</h4>${opts}</div>`}
    ${p.ineligible && p.ineligible.length ? `<details class="all"><summary>Why other volunteers are ineligible (${p.ineligible.length})</summary><ul class="why">${p.ineligible.map((x) => `<li><b>${safe(x.volunteer)}</b>: ${safe(x.reason)}</li>`).join("")}</ul></details>` : ""}
    <p class="action">${icon("arrow")} <span><b>Suggested coordinator action:</b> ${safe(p.action)}</span></p></article>`;
}

function registered(a) {
  const rows = (a.registered || []).map((v) => `<tr><td>${safe(v.code)}</td><td>${v.eligible_for.length ? safe(v.eligible_for.join(", ")) : unknown("none")}</td>
    <td class="small">${v.ineligible.length ? v.ineligible.map((x) => `${safe(x.pickup)}: ${safe(x.reason)}`).join("<br>") : "—"}</td></tr>`).join("");
  if (!rows) return "";
  return `<details class="all"><summary>Registered volunteers and eligibility (${a.registered.length})</summary><div class="table-scroll"><table class="data">
    <thead><tr><th>Volunteer</th><th>Eligible for</th><th>Why ineligible</th></tr></thead><tbody>${rows}</tbody></table></div></details>`;
}

function unavailable(a) {
  if (!a.unavailable) return "";
  return `<div class="notice">${icon("info")}<div><p><b>Why this is not fully available.</b> ${safe(a.unavailable.why)}</p>
    ${a.unavailable.needed.length ? `<p class="small"><b>What is needed next:</b></p><ul class="plain-list small">${a.unavailable.needed.map((n) => `<li>${safe(n)}</li>`).join("")}</ul>` : ""}</div></div>`;
}

function assignment(a) {
  const rows = a.pickups.map((p) => `<tr><td>${safe(p.id)}</td><td>${safe(p.hub_name)} → ${safe(p.site_name)}</td><td class="num">${num(p.qty)}</td>
    <td>${p.assigned ? safe(p.assigned) : unknown("none")}</td><td>${p.eligible.length ? safe(p.eligible.join(", ")) : unknown("no one eligible")}</td><td>${sevBadge(p.severity, p)}</td></tr>`).join("");
  const rides = a.ride_loads.map((r) => `<li>${safe(r.volunteer)}: route load ${num(r.qty)} (existing confirmed route, shared pool)</li>`).join("");
  return `<h3 class="mini">Pickup and volunteer assignment (optimal plan)</h3>
    <div class="table-scroll"><table class="data"><thead><tr><th>Pickup</th><th>Route</th><th>Blankets</th><th>Assigned</th><th>Eligible</th><th>Backup coverage</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${rides ? `<ul class="plain-list small">${rides}</ul>` : ""}`;
}

function analysisPanel(mode) {
  const a = S.analysis;
  if (S.analysisStatus === "loading" && !a) return `<section class="card" id="backup">${head(null, mode)}${skeleton(2, 0)}</section>`;
  if (!a) {
    return `<section class="card" id="backup">${head(null, mode)}<div class="state-card state-error">${icon("alert")}<div><h2>Analysis unavailable</h2>
      <p class="muted">${safe(S.analysisError)} Nothing is estimated in its place.</p>
      <div class="controls state-actions"><button type="button" class="btn" data-retry="analysis">${icon("refresh")} Try again</button></div></div></div></section>`;
  }
  const meta = `<p class="muted small meta-line">Evaluated ${when(a.evaluated_at)}${a.status === "ok" ? ` · oldest count or request ${a.freshness.oldest_report ? when(a.freshness.oldest_report) : "—"} · soonest expiry ${a.freshness.soonest_expiry ? when(a.freshness.soonest_expiry) : "—"}` : ""}${a.cache === "hit" ? " · reused: nothing relevant changed" : ""}</p>`;
  if (a.status !== "ok") {
    return `<section class="card" id="backup">${head(a, mode)}<p class="muted">Awaiting verified records. The analysis runs when all four items below are ready. Missing figures are unknown, never zero.</p>${checklist(a)}${meta}</section>`;
  }
  const top = a.top.map((id) => a.pickups.find((p) => p.id === id)).filter(Boolean);
  const atRisk = a.at_risk_range ? tile("Blankets at risk", range(a.at_risk_range), "proven range; not an exact figure", { tone: "tone-warn" })
    : a.at_risk
      ? tile("Blankets at risk", num(a.at_risk), `most lost if ${safe(a.worst_volunteer)} were unavailable`, { tone: "tone-alert" })
      : tile("Blankets at risk", "0", "no single withdrawal reduces what is assignable");
  const warn = a.exact ? "" : `<div class="notice">${icon("alert")}<p><b>Not proven optimal.</b> ${safe(a.message)} Exact criticality is shown only where it is proven; elsewhere a valid range or "unavailable".</p></div>${unavailable(a)}`;
  const tiles = mode === "backup"
    ? `<div class="tiles tiles-4">${tile("Pickups needing a backup", num(top.length), top.length ? "top three shown below" : "all backed up or absorbed")}
        ${tile("Maximum assignable", a.exact ? num(a.F) : `${num(a.F)}–${num(a.F_upper)}`, a.exact ? "blankets now, in the optimal plan" : "proven range, not a single optimum")}</div>`
    : `<div class="tiles tiles-4">
      ${tile("Maximum assignable", a.exact ? num(a.F) : `${num(a.F)}–${num(a.F_upper)}`, a.exact ? "blankets now, in the optimal plan" : "blankets: proven range, not a single optimum")}
      ${tile("Worst remaining", a.worst_range ? range(a.worst_range) : val(a.worst_remaining), "after any one volunteer withdraws")}
      ${atRisk}
      ${tile("Pickups needing a backup", num(top.length), top.length ? "top three shown below" : "all backed up or absorbed")}
    </div>`;
  const allocation = `<p class="small limit"><b>What limits allocation:</b> ${safe(a.limiting)}</p>
    <div class="bk-grid">${compare(a)}${ranking(a)}</div>`;
  const backups = `<h3 class="mini">Top pickups requiring a backup</h3>
    <div class="bk-cards">${top.length ? top.map(pickupCard).join("") : `<p class="muted">No pickup currently needs a backup: every assigned pickup either has a verified replacement that keeps total capacity or its volunteer is not critical.</p>`}</div>`;
  const details = `${mode === "backup" ? "" : registered(a)}
    <details class="all"><summary>All pickups and volunteer assignment (${a.pickups.length})</summary>${assignment(a)}</details>
    <details class="all"><summary>Records used and checklist</summary>${checklist(a)}
      <p class="muted small">Used: ${a.records.hubs.length} count(s), ${a.records.sites.length} request(s), ${a.records.pickups.length} open pickup(s), ${a.records.volunteers.length} eligible volunteer(s), ${a.records.rides.length} confirmed route(s). Active deliveries preserved: ${a.records.active_deliveries_preserved.length}.${a.excluded.length ? ` Excluded: ${a.excluded.map((e) => `${safe(e.pickup)} (${safe(e.reason)})`).join("; ")}.` : ""}</p></details>`;
  return `<section class="card" id="backup" aria-labelledby="bkHead">
    ${head(a, mode).replace("<h2>", '<h2 id="bkHead">')}
    ${warn}
    ${tiles}
    ${mode === "backup" ? "" : allocation}
    ${mode === "allocation" ? "" : backups}
    ${details}
    ${meta}
    <p class="muted small">${safe(a.label)} Solver: ${safe(a.solver)}; ${a.solves.count} scenario solves in ${a.solves.seconds}s (${a.solves.saved?.inferred_unused ?? 0} inferred without a re-solve, ${a.solves.saved?.memo_hits ?? 0} reused from memory). ${safe(a.travel_note)} No cancellation probabilities, accuracy or delivery outcomes are claimed.</p>
  </section>`;
}

export const backupPanel = () => analysisPanel("all");
export const allocationPanel = () => allocStrip() + reallocPanel() + analysisPanel("allocation");
export const backupCardsPanel = () => allocStrip(true) + analysisPanel("backup");
