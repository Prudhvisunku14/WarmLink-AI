// Approval Automation (Duty Officer). Every automatic decision is listed with the rules that produced it, in plain words, and an officer can
// review, override or revoke it with a recorded reason. The rules decide; nothing here shows a probability, and the optional advisory text
// is labelled as advisory. In Demo Mode the scenarios and every record they create are marked SIMULATED.
import { safe, num, when, icon } from "../util.js";
import { officerGet, officerPost } from "../api.js";
import { toast } from "../portal/ui.js";
import { openAction } from "./demand-core.js";

export const meta = { title: "Approval Automation", sub: "What the rules approved on their own, what is waiting for an officer, and why. Every decision can be reviewed, overridden or revoked." };

const st = { tab: "decisions", bucket: "", kind: "", q: "", summary: null, list: null, detail: null, selected: "", orgs: null, stock: null, dispatch: null, delivery: null, audit: null,
  demo: null, error: "", at: 0, busy: "", fetching: false, notice: "", result: null, enrol: null };
const redraw = () => {
  window.dispatchEvent(new Event("warmlink-redraw"));
  if (st.keepFocus) { st.keepFocus = false; const el = document.querySelector("[data-au-q]"); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }
};
const TABS = [["decisions", "Decisions"], ["orgs", "Verified organisations"], ["stock", "Stock provenance"], ["dispatch", "Dispatch"], ["delivery", "Delivery verification"], ["audit", "Audit trail"]];
const DEC = { auto_approved: ["✓", "sev-ok"], pending_verification: ["◐", "sev-info"], flagged: ["▲", "sev-warning"], rejected: ["✕", "sev-critical"], duplicate: ["⧉", "sev-none"], escalated: ["⚑", "sev-critical"] };
const BUCKETS = [["", "All"], ["auto_approved", "Auto-approved"], ["pending_verification", "Pending verification"], ["flagged", "Flagged"], ["rejected", "Rejected after validation"], ["duplicate", "Duplicates"], ["escalated", "Urgent escalations"], ["overridden", "Overridden or revoked"]];
const KINDS = { supplier_registration: "Supplier registration", volunteer_registration: "Volunteer registration", shelter_request: "Shelter request", citizen_report: "Citizen report", inventory_update: "Inventory update", delivery_confirmation: "Delivery confirmation" };
const LABEL = { auto_approved: "Automatically approved", pending_verification: "Pending verification", flagged: "Flagged for review", rejected: "Rejected after validation", duplicate: "Duplicate", escalated: "Urgent escalation" };
const badge = (d, label) => { const [m, c] = DEC[d] || ["○", "sev-none"]; return `<span class="badge ${c}"><span aria-hidden="true">${m}</span> ${safe(label || LABEL[d] || d)}</span>`; };
const sim = (x) => (x ? ` <span class="badge sev-warning" title="Created in Demo Mode. Not a real approval.">SIMULATED</span>` : "");
const words = (k) => safe(String(k).replace(/_/g, " "));

async function load(tab = st.tab) {
  if (st.fetching) return;
  st.fetching = true;
  try {
    st.summary = await officerGet("/api/automation/summary");
    if (tab === "decisions") st.list = await officerGet(`/api/automation/evaluations?bucket=${encodeURIComponent(st.bucket)}&kind=${encodeURIComponent(st.kind)}&q=${encodeURIComponent(st.q)}`);
    if (tab === "decisions" && st.selected) st.detail = await officerGet(`/api/automation/evaluation?id=${encodeURIComponent(st.selected)}`).catch(() => null);
    if (tab === "orgs") st.orgs = await officerGet("/api/automation/orgs");
    if (tab === "stock") st.stock = await officerGet("/api/automation/stock");
    if (tab === "dispatch") st.dispatch = await officerGet("/api/automation/dispatch");
    if (tab === "delivery") st.delivery = await officerGet("/api/automation/delivery");
    if (tab === "audit") st.audit = await officerGet("/api/automation/audit");
    if (st.summary.mode.demo && !st.demo) st.demo = await officerGet("/api/demo/status").catch(() => null);
    st.error = "";
  } catch (e) { st.error = e.message; }
  st.fetching = false;
  st.at = Date.now();
  redraw();
}
const reload = () => { st.at = 0; load(); };

// ------------------------------------------------------------------ summary
function summaryCards() {
  const s = st.summary, b = s.buckets, r = s.runs;
  const tile = (key, label, n, note) => `<button type="button" class="metric tile-btn${st.bucket === key ? " on" : ""}" data-au-bucket="${safe(key)}"><span class="metric-body"><span class="metric-label">${label}</span><span class="metric-value">${num(n)}</span><span class="metric-sub">${note}</span></span></button>`;
  return `<div class="metric-grid" role="group" aria-label="Decisions by outcome">
    ${tile("auto_approved", "Auto-approved", b.auto_approved, "All rules passed")}${tile("pending_verification", "Pending verification", b.pending_verification, "Waiting for an officer")}
    ${tile("flagged", "Flagged", b.flagged, "Inconsistent or unusual")}${tile("rejected", "Rejected after validation", b.rejected, "Cannot be accepted as submitted")}
    ${tile("duplicate", "Duplicates", b.duplicate, "Held, never discarded")}${tile("escalated", "Urgent escalations", b.escalated, "Top of the list")}
    ${tile("overridden", "Overridden or revoked", s.counts.overridden, "An officer changed it")}</div>
    <p class="muted small">Automation ran ${num(r.evaluations)} evaluation${r.evaluations === 1 ? "" : "s"}: ${num(r.evaluations - r.errors > 0 ? r.evaluations : 0)} completed, <b>${num(r.errors)}</b> failed (a failure leaves the record exactly as it was and asks an officer). ${num(s.urgent_tasks)} urgent task${s.urgent_tasks === 1 ? "" : "s"} open.</p>`;
}

function settingsCard() {
  const s = st.summary.settings;
  if (s.master_off) return `<div class="notice-card" role="alert">${icon("alert")}<div><strong>Automation is switched off for this installation.</strong><p class="small">WARMLINK_AUTOMATION=off: every record is handled by an officer exactly as before Phase 5B.2.</p></div></div>`;
  const sw = (k, label, hint) => `<label class="tick"><input type="checkbox" data-au-setting="${k}" ${s[k] ? "checked" : ""}><span><b>${label}</b> <span class="muted small">${hint}</span></span></label>`;
  return `<details class="card settings-card"><summary><b>Automation settings</b> <span class="muted small">Each switch only decides whether the rules run; the rules themselves are fixed.</span></summary>
    ${sw("supplier", "Supplier registrations", "auto-approve only with a valid enrolment code")}${sw("volunteer", "Volunteer registrations", "activate after contact verification")}
    ${sw("shelter_request", "Shelter requests", "auto-verify only through an officer-issued shelter link")}${sw("inventory", "Inventory updates", "hold unusual counts for review")}${sw("citizen_report", "Citizen reports", "assess urgency and create a task")}
    <label>Dispatch <select data-au-select="dispatch"><option value="off" ${s.dispatch === "off" ? "selected" : ""}>Off</option><option value="recommend" ${s.dispatch === "recommend" ? "selected" : ""}>Recommend only</option><option value="post" ${s.dispatch === "post" ? "selected" : ""}>Post unclaimed pickups automatically</option></select></label>
    <label>Delivery confirmation <select data-au-select="delivery_verification"><option value="required" ${s.delivery_verification === "required" ? "selected" : ""}>One-time code required</option><option value="optional" ${s.delivery_verification === "optional" ? "selected" : ""}>Buttons allowed (legacy)</option></select></label>
    <p class="muted small">Contact verification: ${safe(st.summary.providers.contact)}. Advisory text: ${safe(st.summary.providers.advisory)}. The advisory text never approves anything.</p></details>`;
}

// ------------------------------------------------------------------ decisions
function row(r) {
  return `<tr class="${st.selected === r.id ? "sel" : ""}"><td>${badge(r.decision, r.decision_label)}${r.urgent ? ` <span class="badge sev-critical">Urgent</span>` : ""}${r.state !== "active" ? ` <span class="badge sev-info">${words(r.state)}</span>` : ""}</td>
    <td><b>${safe(r.kind_label)}</b>${sim(r.simulated)}<br><span class="muted small">${safe(r.subject)}</span></td><td class="small">${safe(r.rule_outcome)}</td>
    <td class="small">${when(r.time)}<br><span class="muted">${safe(r.actor)}</span></td><td><button type="button" class="btn" data-au-open="${safe(r.id)}">Why? Review</button></td></tr>`;
}
function filters() {
  return `<form class="dm-filters" role="search"><label class="search">Search<input type="search" data-au-q value="${safe(st.q)}" placeholder="Record or name" autocomplete="off"></label>
    <label>Type<select data-au-kind><option value="">Any</option>${Object.entries(KINDS).map(([k, v]) => `<option value="${k}" ${st.kind === k ? "selected" : ""}>${v}</option>`).join("")}</select></label>
    <label>Outcome<select data-au-bucketsel>${BUCKETS.map(([k, v]) => `<option value="${k}" ${st.bucket === k ? "selected" : ""}>${v}</option>`).join("")}</select></label></form>`;
}
function detailPanel() {
  const d = st.detail;
  if (!d) return "";
  const rules = d.rules.map((r) => `<tr><td>${r.passed ? '<span class="badge sev-ok">✓ Passed</span>' : `<span class="badge ${r.on_fail === "info" ? "sev-none" : "sev-warning"}">✕ ${r.on_fail === "info" ? "Not met (info)" : "Failed"}</span>`}</td><td><b>${safe(r.label)}</b> <span class="muted small">${safe(r.id)}</span></td><td class="small">${safe(r.detail)}</td></tr>`).join("");
  const can = d.can.map((a) => `<button type="button" class="btn ${a === "approve" ? "primary" : ""}" data-au-act="${a}" data-id="${safe(d.id)}">${{ approve: "Approve (override)", reject: "Reject (override)", revoke: "Revoke approval", review: "Mark reviewed", dismiss: "Dismiss", resolve: "Resolve" }[a]}</button>`).join("");
  const hist = d.history.length > 1 ? `<h4>Earlier evaluations of this record</h4><ul class="plain-list">${d.history.map((h) => `<li>${badge(h.decision, h.decision_label)} ${safe(h.rule_outcome)} <span class="muted small">${when(h.time)} · ${safe(h.actor)}${h.review ? ` · officer ${safe(h.review.action)}: ${safe(h.review.reason)} (${safe(h.review.by)})` : ""}</span></li>`).join("")}</ul>` : "";
  const extra = d.extra?.urgency ? `<h4>Urgency, by transparent points</h4><ul class="plain-list">${d.extra.urgency.points.map((p) => `<li>+${p.points} · ${safe(p.why)}</li>`).join("")}<li><b>Total ${d.extra.urgency.total} → ${safe(d.extra.urgency.level)}</b></li></ul>`
    + (d.extra.locality ? `<p class="small">Location: ${safe(d.extra.locality.name)} (${safe(d.extra.locality.source)}).</p>` : "") + (d.extra.nearby_shelters?.length ? `<p class="small">Known shelters nearby: ${d.extra.nearby_shelters.map((x) => `${safe(x.name)} (${x.km} km)`).join("; ")}. A nearby shelter is context, not demand.</p>` : "") : "";
  const adv = d.advisory ? `<p class="small advisory"><b>Advisory (${safe(d.advisory.provider)}):</b> ${safe(d.advisory.summary)} <span class="muted">${safe(d.advisory.note)}</span></p>` : "";
  const review = d.review && d.review.by ? `<p class="small"><b>Officer ${safe(d.review.action)}</b> by ${safe(d.review.by)} on ${when(d.review.at)}: ${safe(d.review.reason)}</p>` : "";
  return `<section class="card" id="auDetail" aria-label="Decision detail"><div class="row"><div><h3>${safe(d.kind_label)}${sim(d.simulated)}</h3><p class="muted small">${safe(d.subject)} · ${safe(d.id)} · record ${safe(d.record_id)}</p></div>${badge(d.decision, d.decision_label)}</div>
    <p><b>Rule outcome:</b> ${safe(d.rule_outcome)}. <span class="muted small">Validation: ${safe(d.validation)} · Eligibility: ${words(d.eligibility)}. Each rule is a pass or a fail; no probability is calculated.</span></p>
    <ul class="plain-list">${d.explanation.map((l) => `<li>${safe(l)}</li>`).join("")}</ul>
    <p><b>Required next action:</b> ${safe(d.next_action)}</p>${review}${adv}${extra}
    <div class="table-wrap"><table class="dm-table"><thead><tr><th>Result</th><th>Rule</th><th>What was checked</th></tr></thead><tbody>${rules}</tbody></table></div>${hist}
    <div class="controls">${can}<button type="button" class="btn" data-au-explain="${safe(d.id)}">Plain-language note (advisory)</button><button type="button" class="btn" data-au-close>Close</button></div>
    <div id="auExplain" class="small" role="status"></div></section>`;
}
function decisions() {
  const l = st.list;
  const body = !l ? `<div class="skeleton-block" aria-busy="true">Loading…</div>` : l.items.length ? `<div class="table-wrap"><table class="dm-table"><thead><tr><th>Outcome</th><th>Record</th><th>Rules</th><th>When</th><th></th></tr></thead><tbody>${l.items.map(row).join("")}</tbody></table></div>`
    : `<p class="muted">Nothing here yet. Decisions appear as people register, submit requests and reports, update stock and confirm deliveries.</p>`;
  const tasks = (st.summary.tasks || []).slice(0, 8).map((t) => `<li>${t.priority === "urgent" ? '<span class="badge sev-critical">Urgent</span> ' : ""}<b>${safe(t.title)}</b> <span class="muted small">${safe(t.next_action)}</span></li>`).join("");
  return `${summaryCards()}${settingsCard()}${tasks ? `<section class="card"><h3>Waiting for an officer</h3><ul class="plain-list">${tasks}</ul></section>` : ""}
    <section class="card"><h3>Decisions</h3>${filters()}${body}</section>${detailPanel()}`;
}

// ------------------------------------------------------------------ other tabs
function orgs() {
  const o = st.orgs;
  const add = `<form id="auOrgForm" class="card" novalidate><h3>Add an independently verified organisation</h3><p class="muted small">Record an organisation only after you verified it yourself (registration document, a call to the registrar, a known partner). A supplier's own claim is never enough. The evidence you describe is stored with your name.</p>
    <div class="grid-2"><label>Registered name<input name="name" maxlength="80" required></label><label>Type<select name="org_type"><option value="ngo">NGO</option><option value="company">Company</option><option value="community_group">Community group</option><option value="religious_body">Religious body</option><option value="school_or_college">School or college</option><option value="other">Other</option></select></label>
    <label>Registration reference<input name="registration_ref" maxlength="60" required></label><label>How you verified it<input name="evidence" maxlength="300" required></label></div>
    <div class="controls"><button type="submit" class="btn primary">Add to the verified register</button></div></form>`;
  const enrol = st.enrol ? `<div class="notice-card" role="status">${icon("check")}<div><strong>Enrolment code for ${safe(st.enrol.org)}</strong><p>Give this single-use code to the supplier over a channel you trust: <b class="ref" id="enrolCode">${safe(st.enrol.token)}</b></p><p class="small muted">Shown once. Only its hash is kept. Valid until ${when(st.enrol.expires)}. The supplier enters it when registering; the account is then linked to this organisation and approved automatically only if the declared name matches.</p></div></div>` : "";
  const rows = !o ? `<tr><td colspan="6">Loading…</td></tr>` : o.orgs.map((x) => `<tr><td><b>${safe(x.name)}</b>${sim(x.simulated)}<br><span class="muted small">${safe(x.id)} · ${safe(x.org_type || "")}</span></td><td class="small">${safe(x.registration_ref)}<br><span class="muted">${safe(x.evidence)}</span></td><td>${x.status === "verified" ? badge("auto_approved", "Verified") : badge("rejected", "Withdrawn")}<br><span class="muted small">${safe(x.verified_by)} · ${when(x.verified_at)}</span></td><td class="num">${num(x.accounts)}</td><td class="num">${num(x.open_codes)}</td>
    <td>${x.status === "verified" ? `<button type="button" class="btn" data-au-enrol="${safe(x.id)}">Issue enrolment code</button><button type="button" class="btn" data-au-revoke-org="${safe(x.id)}">Withdraw</button>` : ""}</td></tr>`).join("");
  return `${enrol}<section class="card"><h3>Verified organisations</h3><div class="table-wrap"><table class="dm-table"><thead><tr><th>Organisation</th><th>Registration and evidence</th><th>Status</th><th class="num">Accounts</th><th class="num">Open codes</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="muted small">A supplier is approved automatically only when it presents a valid, unused enrolment code for an organisation listed here and declares that organisation's name. Anything else waits for an officer.</p></section>${add}`;
}
function stock() {
  const s = st.stock;
  if (!s) return `<div class="skeleton-block" aria-busy="true">Loading…</div>`;
  const rows = s.hubs.map((h) => `<tr><td><b>${safe(h.name)}</b><br><span class="muted small">${safe(h.organisation)}</span></td><td class="num">${num(h.on_hand)}</td><td class="small">${safe(h.label)}${h.verified ? `<br><span class="muted">${safe(h.verified.by)} · ${when(h.verified.time)} · ${safe(h.verified.note)}</span>` : ""}</td><td class="small">${when(h.reported)}<br><span class="muted">${safe(h.by)}</span></td>
    <td><button type="button" class="btn" data-au-verify-stock="${safe(h.hub)}" data-name="${safe(h.name)}" data-qty="${h.on_hand}">Mark physically verified</button></td></tr>`).join("");
  return `<section class="card"><h3>Stock and where each figure came from</h3><p class="muted small">Supplier-reported stock is published automatically when it passes the checks, labelled as the supplier's own count. Only an officer who checked the stock in person can mark it physically verified. A newer supplier count removes that mark.</p>
    <div class="table-wrap"><table class="dm-table"><thead><tr><th>Collection point</th><th class="num">On hand</th><th>Provenance</th><th>Last count</th><th></th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
}
function dispatch() {
  const d = st.dispatch, last = d?.last;
  const run = `<div class="controls"><button type="button" class="btn primary" data-au-dispatch ${st.busy ? "disabled" : ""}>Re-plan now</button><span class="muted small">Mode: <b>${safe(d?.mode || "")}</b>. Dispatch never claims a pickup for a volunteer and never moves custody.</span></div>`;
  const created = (last?.created || []).map((c) => `<li><b>${safe(c.hub)} → ${safe(c.site)}</b> ${num(c.qty)} blankets, pickup <b>${safe(c.pickup)}</b>, posted <b>unclaimed</b>. ${safe(c.why)} Best fit ${safe(c.volunteer)}; backups ${safe((c.backups || []).join(", ") || "none free")}.</li>`).join("");
  const opps = (last?.opportunities || []).map((c) => `<li><b>${safe(c.hub)} → ${safe(c.site)}</b> ${num(c.qty)} blankets. ${safe(c.why)} <button type="button" class="btn" data-au-post="${safe(c.id)}">Post this pickup</button></li>`).join("");
  const skipped = (last?.skipped || []).slice(0, 12).map((c) => `<li><b>${safe(c.hub)} → ${safe(c.site)}</b> ${num(c.qty)}: ${safe(c.reason)}</li>`).join("");
  const rec = last?.recommendations?.rows || [];
  const recRows = rec.map((r) => `<tr><td>${safe(r.pickup)}<br><span class="muted small">${safe(r.hub)} → ${safe(r.site)}</span></td><td class="num">${num(r.qty)}</td><td>${r.recommended_volunteer ? `<b>${safe(r.recommended_volunteer)}</b>` : '<span class="muted">none</span>'}<br><span class="muted small">${r.margin_min != null ? `${Math.round(r.margin_min)} min to spare` : ""}</span></td><td class="small">${safe((r.backups || []).join(", ") || "none")} <span class="muted">(${num(r.spare_backups)} spare)</span></td><td class="small">${safe(r.action)}</td></tr>`).join("");
  return `<section class="card"><h3>Automated dispatch</h3>${run}${last ? `<p class="muted small">Last run ${when(last.time)} (${safe(last.trigger)}).${last.error ? ` <b>Failed: ${safe(last.error)}</b>` : ""}${last.note ? ` ${safe(last.note)}` : ""}</p>` : `<p class="muted">Not run since this server started. Press Re-plan now.</p>`}
    ${created ? `<h4>Posted automatically (unclaimed)</h4><ul class="plain-list">${created}</ul>` : ""}${opps ? `<h4>Recommended pickups for you to post</h4><ul class="plain-list">${opps}</ul>` : ""}
    ${skipped ? `<details><summary>Combinations the planner declined, and why (${(last.skipped || []).length})</summary><ul class="plain-list">${skipped}</ul></details>` : ""}</section>
    ${rec.length ? `<section class="card"><h3>Recommendations for open pickups</h3><div class="table-wrap"><table class="dm-table"><thead><tr><th>Pickup</th><th class="num">Qty</th><th>Recommended volunteer</th><th>Backups</th><th>Action</th></tr></thead><tbody>${recRows}</tbody></table></div><p class="muted small">Volunteers are shown by code only. A recommendation is advice: only a volunteer's own claim reserves a pickup.</p></section>` : ""}
    <section class="card"><h3>Recent dispatch activity</h3><ul class="plain-list">${(d?.log || []).slice(0, 10).map((l) => `<li>${when(l.created)} · ${safe(l.kind)} · ${safe(l.status)} · ${safe(l.hub)} → ${safe(l.site)} · ${num(l.qty)}</li>`).join("") || "<li class='muted'>None yet.</li>"}</ul></section>`;
}
function delivery() {
  const d = st.delivery;
  if (!d) return `<div class="skeleton-block" aria-busy="true">Loading…</div>`;
  const rows = d.units.map((u) => `<tr><td><b>${safe(u.unit)}</b><br><span class="muted small">${safe(u.hub)}${u.site ? ` → ${safe(u.site)}` : ""}</span></td><td>${safe(u.label)}</td><td class="num">${num(u.qty)}</td><td>${safe(u.volunteer)}</td><td class="small">${u.code_state === "locked" ? badge("flagged", "Locked") : u.code_state === "used" ? badge("auto_approved", "Used") : u.code_state === "active" ? badge("pending_verification", "Active") : "—"}${u.attempts ? ` <span class="muted">${u.attempts} wrong</span>` : ""}${u.dispute ? " " + badge("escalated", "Dispute") : ""}</td>
    <td><button type="button" class="btn" data-au-reissue="${safe(u.unit)}" data-stage="${safe(u.stage)}">Reissue code</button></td></tr>`).join("");
  const dis = d.disputes.map((x) => `<li><b>${safe(x.unit)}</b> raised by ${safe(x.party)} (${safe(x.raised_by)}): ${safe(x.reason)} <span class="muted small">${when(x.created)}</span> <button type="button" class="btn" data-au-resolve="${safe(x.id)}">Resolve</button></li>`).join("");
  return `<section class="card"><h3>Disputes</h3>${dis ? `<ul class="plain-list">${dis}</ul>` : `<p class="muted">No open disputes.</p>`}<p class="muted small">While a dispute is open, no further automatic confirmation happens for that delivery. Resolve it after speaking to the parties; use Delivery Tracking to redirect, return or correct the load.</p></section>
    <section class="card"><h3>Deliveries and their codes</h3><p class="muted small">Codes are single-use, expire, and lock after five wrong attempts. Codes are never shown here; a volunteer and a shelter each see only their own. GPS never confirms a delivery.</p>
    <div class="table-wrap"><table class="dm-table"><thead><tr><th>Delivery</th><th>Step</th><th class="num">Blankets</th><th>Volunteer</th><th>Code</th><th></th></tr></thead><tbody>${rows || `<tr><td colspan="6" class="muted">Nothing is waiting for a code right now.</td></tr>`}</tbody></table></div></section>`;
}
function audit() {
  const a = st.audit;
  if (!a) return `<div class="skeleton-block" aria-busy="true">Loading…</div>`;
  return `<section class="card"><h3>Audit trail</h3><p class="muted small">Every evaluation, officer decision, code event and dispatch run. Entries are only ever added.</p><div class="table-wrap"><table class="dm-table"><thead><tr><th>When</th><th>By</th><th>Event</th><th>Record</th></tr></thead><tbody>${a.audit.map((x) => `<tr><td class="small">${when(x.time)}</td><td>${safe(x.actor)}</td><td>${words(x.action)}</td><td class="small">${safe(x.record_id)} ${x.evaluation ? `<span class="muted">${safe(x.evaluation)}</span>` : ""}</td></tr>`).join("")}</tbody></table></div></section>`;
}
function scenarios() {
  const s = st.demo?.automation_scenarios;
  if (!s) return "";
  const r = st.result;
  const res = r ? `<div class="notice-card" role="status">${icon(r.ok ? "check" : "alert")}<div><strong>${safe(r.title)} <span class="badge sev-warning">SIMULATED</span></strong><p class="small">${safe(r.note)}</p><ol class="small">${r.steps.map((x) => `<li>${safe(x)}</li>`).join("")}</ol>
    ${(r.evaluations || []).filter(Boolean).map((e) => `<p class="small">${badge(e.decision)} ${safe(e.rule_outcome)} · <button type="button" class="btn" data-au-open="${safe(e.id)}">Show the rules</button></p>`).join("")}</div></div>` : "";
  return `<section class="card" id="auScenarios"><h3>Simulated scenarios <span class="badge sev-warning">Demo Mode</span></h3><p class="muted small">Each scenario runs the real rules on simulated people, requests and stock in the demonstration stores. Nothing here touches live data, sends a message or creates a real approval.</p>
    <ul class="scn-list">${s.map((x) => `<li class="scn"><div><b>${safe(x.title)}</b></div><button type="button" class="btn" data-au-scn="${safe(x.key)}" ${st.busy ? "disabled" : ""}>Run</button></li>`).join("")}</ul>${st.busy ? `<p class="muted" role="status">Working: ${safe(st.busy)}…</p>` : ""}${res}</section>`;
}

export function render() {
  if (!st.summary && !st.error) { if (!st.fetching) load(); return `<div class="card"><div class="skeleton-block" aria-busy="true">Loading Approval Automation…</div></div>`; }
  if (st.error && !st.summary) return `<div class="state-card state-error">${icon("alert")}<div><h3>Approval Automation is not available</h3><p class="muted">${safe(st.error)}</p><div class="controls"><button type="button" class="btn" data-au-reload>Try again</button></div></div></div>`;
  if (Date.now() - st.at > 20000) load();
  const banner = st.summary.mode.demo ? `<div class="notice-card" role="note">${icon("info")}<div><strong>Demo Mode: everything created here is simulated.</strong><p class="small">Demonstration records are flagged SIMULATED and are kept in separate storage. No email, SMS or other notification is ever sent.</p></div></div>` : "";
  const nav = `<nav class="tabs" aria-label="Approval Automation sections">${[...TABS, ...(st.summary.mode.demo ? [["scenarios", "Simulated scenarios"]] : [])].map(([k, v]) => `<button type="button" class="tab${st.tab === k ? " on" : ""}" data-au-tab="${k}" ${st.tab === k ? 'aria-current="page"' : ""}>${v}</button>`).join("")}</nav>`;
  const body = { decisions, orgs, stock, dispatch, delivery, audit, scenarios }[st.tab]();
  return `${banner}${nav}${st.error ? `<p class="inline-err" role="alert">${safe(st.error)}</p>` : ""}${body}`;
}

// ------------------------------------------------------------------ actions
const reasonField = (hint) => `<label>Reason (recorded with your name)<textarea name="reason" rows="3" maxlength="300" required minlength="5" placeholder="${safe(hint)}"></textarea></label>`;
async function busy(label, fn) {
  st.busy = label; redraw();
  try { await fn(); } catch (e) { toast(e.message, true); st.error = ""; }
  st.busy = ""; st.at = 0; st.fetching = false; await load();
}

export function click(e) {
  const t = e.target;
  if (t.closest("[data-au-reload]")) { st.error = ""; reload(); return false; }
  const tab = t.closest("[data-au-tab]");
  if (tab) { st.tab = tab.dataset.auTab; st.at = 0; st.fetching = false; load(st.tab); return false; }
  const bk = t.closest("[data-au-bucket]");
  if (bk) { st.tab = "decisions"; st.bucket = st.bucket === bk.dataset.auBucket ? "" : bk.dataset.auBucket; st.list = null; st.fetching = false; load("decisions"); return false; }
  const open = t.closest("[data-au-open]");
  if (open) { st.tab = "decisions"; st.selected = open.dataset.auOpen; st.detail = null; st.fetching = false; load("decisions").then(() => document.getElementById("auDetail")?.scrollIntoView({ block: "nearest" })); return false; }
  if (t.closest("[data-au-close]")) { st.selected = ""; st.detail = null; redraw(); return false; }
  const act = t.closest("[data-au-act]");
  if (act) {
    const action = act.dataset.auAct, id = act.dataset.id;
    openAction({
      title: { approve: "Approve this record (override)", reject: "Reject this record (override)", revoke: "Revoke this automatic approval", review: "Mark as reviewed", dismiss: "Dismiss", resolve: "Resolve" }[action],
      hint: action === "revoke" ? "The approval is withdrawn through the normal command (an account is suspended, a requirement is sent back for reconfirmation, a count is restored). Nothing is deleted." : "Your decision replaces the automatic one. It and your reason stay in the history.",
      fields: reasonField("Say what you checked, for example: called the shelter warden on the official number"), attest: "I checked this myself and take responsibility for this decision.", submit: "Record decision",
      run: async (v) => { await officerPost("/api/automation/decision", { id, action, reason: v.reason }); toast("Decision recorded."); window.dispatchEvent(new Event("warmlink-refresh")); reload(); },
    });
    return false;
  }
  const ex = t.closest("[data-au-explain]");
  if (ex) { officerPost("/api/automation/ai/explain", { id: ex.dataset.auExplain }).then((r) => { const el = document.getElementById("auExplain"); if (el) el.innerHTML = `<b>Advisory (${safe(r.provider)}):</b> ${safe(r.text)} <span class="muted">${safe(r.note)}</span>`; }).catch((er) => toast(er.message, true)); return false; }
  const en = t.closest("[data-au-enrol]");
  if (en) { busy("issuing a code", async () => { st.enrol = await officerPost("/api/automation/enrolment", { org: en.dataset.auEnrol }); }); return false; }
  const ro = t.closest("[data-au-revoke-org]");
  if (ro) { openAction({ title: "Withdraw this organisation's verification", hint: "Unused enrolment codes stop working. Existing accounts are not changed; review them in Approval Requests.", fields: reasonField("Why is it no longer verified?"), attest: "", submit: "Withdraw",
    run: async (v) => { await officerPost("/api/automation/org/revoke", { id: ro.dataset.auRevokeOrg, reason: v.reason }); toast("Verification withdrawn."); reload(); } }); return false; }
  const vs = t.closest("[data-au-verify-stock]");
  if (vs) { openAction({ title: `Mark ${vs.dataset.name} physically verified`, hint: `Current figure: ${vs.dataset.qty} blankets. Record how you checked it.`, fields: `<label>How you checked<textarea name="note" rows="2" minlength="5" maxlength="200" required></textarea></label>`, attest: "I counted or inspected this stock in person.", submit: "Record verification",
    run: async (v) => { await officerPost("/api/automation/stock/verify", { hub: vs.dataset.auVerifyStock, note: v.note, attested: v.attested }); toast("Marked physically verified."); reload(); } }); return false; }
  if (t.closest("[data-au-dispatch]")) { busy("planning", async () => { await officerPost("/api/automation/dispatch/run", {}); }); return false; }
  const po = t.closest("[data-au-post]");
  if (po) { busy("posting the pickup", async () => { await officerPost("/api/automation/dispatch/post", { id: po.dataset.auPost }); toast("Pickup posted, unclaimed."); window.dispatchEvent(new Event("warmlink-refresh")); }); return false; }
  const ri = t.closest("[data-au-reissue]");
  if (ri) { openAction({ title: "Reissue the code", hint: "The old code stops working. Use this after you spoke to both parties.", fields: reasonField("Why a new code is needed"), attest: "", submit: "Reissue", run: async (v) => { await officerPost("/api/automation/otp/reissue", { unit: ri.dataset.auReissue, stage: ri.dataset.stage, reason: v.reason }); toast("A new code was issued."); reload(); } }); return false; }
  const rs = t.closest("[data-au-resolve]");
  if (rs) { openAction({ title: "Resolve the dispute", hint: "Record what you found and decided.", fields: reasonField("How it was resolved"), attest: "", submit: "Resolve", run: async (v) => { await officerPost("/api/automation/dispute/resolve", { id: rs.dataset.auResolve, reason: v.reason }); toast("Dispute resolved."); reload(); } }); return false; }
  const sc = t.closest("[data-au-scn]");
  if (sc) { busy("running the simulated scenario", async () => { st.result = await officerPost("/api/demo/automation", { scenario: sc.dataset.auScn }); window.dispatchEvent(new Event("warmlink-refresh")); }); return false; }
  return false;
}

// The app's input listener also receives select and checkbox changes, so one handler covers search, filters and settings.
export function input(e) {
  const t = e.target;
  if (t.matches("[data-au-q]")) { st.q = t.value; st.keepFocus = true; clearTimeout(input.t); input.t = setTimeout(() => { st.fetching = false; load("decisions"); }, 300); }
  if (t.matches("[data-au-kind]")) { st.kind = t.value; st.fetching = false; load("decisions"); }
  if (t.matches("[data-au-bucketsel]")) { st.bucket = t.value; st.fetching = false; load("decisions"); }
  if (t.matches("[data-au-setting]")) { officerPost("/api/automation/settings", { [t.dataset.auSetting]: t.checked }).then(() => { toast("Setting saved."); reload(); }).catch((er) => toast(er.message, true)); }
  if (t.matches("[data-au-select]")) { officerPost("/api/automation/settings", { [t.dataset.auSelect]: t.value }).then(() => { toast("Setting saved."); reload(); }).catch((er) => toast(er.message, true)); }
  return false;
}

export function submit(e) {
  if (e.target.id === "auOrgForm") {
    e.preventDefault?.();
    const v = Object.fromEntries(new FormData(e.target));
    busy("adding the organisation", async () => { await officerPost("/api/automation/org", v); e.target.reset(); toast("Organisation added to the verified register."); });
  }
  return false;
}

// Number of items waiting for an officer, for the navigation badge (known once the screen or the bell has loaded it).
export const openCount = () => (st.summary ? (st.summary.tasks || []).length : 0);
