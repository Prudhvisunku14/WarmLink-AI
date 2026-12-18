// Command Centre: an operational view in a fixed order. What needs doing first,
// then key figures, shelter intelligence (public), the distribution picture
// (team-confirmed), recommendations (derived) and recent activity (recorded events).
// Public and confirmed figures stay visibly separate and are never combined.
import { $, safe, day, hour, num, temp, icon, tierBadge, when } from "../util.js";
import { mountLine, tableView } from "../charts.js";
import { origin, publicOrigin, publicLabel, severityBadge, skeleton, boardError, publicError, stateCard, sectionHead, emptyState } from "../components.js";
import { S } from "../store.js";
import { DIR } from "./approvals.js";
import * as activity from "./activity.js";
import { previewCard, mountPreview } from "../map/preview.js";
import { allocStrip } from "../alloc-strip.js";
import { reallocPanel } from "../realloc-panel.js";

export const meta = {
  title: "Command Centre",
  sub: "What needs action now, and the state of shelters and relief supplies.",
};

const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const unknown = (t) => `<span class="unknown">${t}</span>`;

// ------------------------------------------------------------------ 2. action required
function actions() {
  const out = [];
  const sh = S.pub?.shelters;
  const rows = sh ? Object.fromEntries(sh.rows.map((r) => [r.code, r])) : {};
  if (sh && sh.counts.tier1) {
    const names = sh.follow_up.map((c) => rows[c]).filter((r) => r && r.tier === 1).slice(0, 3);
    out.push({ sev: "critical", title: `${num(sh.counts.tier1)} shelter${sh.counts.tier1 === 1 ? "" : "s"} to contact first`,
      reason: `${names.map((r) => `${safe(r.name)} (NS ${safe(r.code)})`).join(" · ")}${sh.counts.tier1 > names.length ? " …" : ""}`, raw: true,
      go: "intelligence/follow", label: "Review shelters" });
  }
  if (DIR.data?.pending?.length) {
    const n = DIR.data.pending.length;
    out.push({ sev: "warning", title: `${num(n)} supplier approval${n === 1 ? "" : "s"} waiting`, reason: "Suppliers cannot record stock until a Duty Officer approves them.", go: "approvals", label: "Review requests" });
  }
  const b = S.board?.ops;
  if (b) {
    const t = b.totals;
    if (t.expired_reservations || t.expiring_reservations) {
      out.push({ sev: t.expired_reservations ? "critical" : "warning", title: t.expired_reservations ? `${num(t.expired_reservations)} reservation${t.expired_reservations === 1 ? "" : "s"} expired` : `${num(t.expiring_reservations)} reservation${t.expiring_reservations === 1 ? "" : "s"} expiring within an hour`,
        reason: "Check custody and release or confirm the pickup.", go: "deliveries", label: "Open deliveries" });
    }
    if (t.reconciliation) out.push({ sev: "critical", title: `${num(t.reconciliation)} delivery exception${t.reconciliation === 1 ? "" : "s"}`, reason: "A count, request or delivery fell below its commitment.", go: "deliveries", label: "Resolve" });
    for (const a of b.actions) {
      if (["reconciliation", "expired", "expiring"].some((k) => String(a.kind).includes(k))) continue;
      out.push({ sev: a.severity, title: a.title, reason: a.reason, button: a.button, key: a.key });
    }
  }
  const an = S.analysis;
  if (an?.status === "ok" && an.top?.length) out.push({ sev: "warning", title: `${num(an.top.length)} pickup${an.top.length === 1 ? "" : "s"} need a backup`, reason: "Derived analysis. Nothing is assigned automatically.", go: "backups", label: "See backups" });
  const rank = { critical: 0, warning: 1, info: 2 };
  out.sort((x, y) => rank[x.sev] - rank[y.sev]);
  return out;
}

function actionSection() {
  if (S.boardStatus === "loading" && !S.board) return skeleton(2, 0);
  const list = actions();
  const row = (a) => {
    const btn = a.button?.action ? `<button type="button" class="btn" data-action="${safe(a.button.action)}" data-key="${safe(a.key || "")}">${safe(a.button.label)}</button>`
      : `<a class="btn" href="#${safe(a.go || a.button?.route || "command")}">${safe(a.label || a.button?.label || "Open")}</a>`;
    return `<li class="act sev-row-${safe(a.sev)}">${severityBadge(a.sev)}<div class="act-main"><b>${safe(a.title)}</b><span class="muted small">${a.raw ? a.reason : safe(a.reason)}</span></div>${btn}</li>`;
  };
  const top = list.slice(0, 4).map(row).join("");
  const rest = list.slice(4).map(row).join("");
  const crit = list.filter((a) => a.sev === "critical").length;
  const body = list.length
    ? `<ul class="act-list">${top}</ul>${rest ? `<details class="act-more"><summary>Show ${list.length - 4} more</summary><ul class="act-list">${rest}</ul></details>` : ""}`
    : emptyState("Nothing urgent right now", S.board ? "Next step: record a physical count or a shelter-confirmed request when you have one." : "Operational data is not available yet.",
      `<a class="btn primary" href="#collection">Record a count</a><a class="btn" href="#requests">Shelter Requirements</a>`);
  return `<section class="card act-card" aria-labelledby="arHead">${sectionHead('<span id="arHead">Action required</span>', list.length ? `${crit} critical · ${list.length - crit} other` : "", "")}${body}</section>`;
}

// ------------------------------------------------------------------ 3. key metrics
const metric = (ico, label, value, sub, kind, go, tone = "") => `<a class="metric ${tone}" href="#${go}">
  <span class="metric-ico">${icon(ico)}</span><span class="metric-body"><span class="metric-label">${label}</span><span class="metric-value">${value}</span><span class="metric-sub">${sub}</span></span>
  <span class="metric-src src-${kind}">${kind === "public" ? safe(publicLabel(S.pub?.sources?.shelter)) : kind === "verified" ? (S.pub?.mode?.demo ? "Simulated" : "Verified") : "Awaiting records"}</span></a>`;

function metrics() {
  const sh = S.pub?.shelters;
  const t = S.board?.ops?.totals;
  const none = !t || t.points === 0;
  const aw = unknown("Awaiting records");
  const need = !t ? aw : t.need === null ? (t.requests ? unknown("Needs reconfirmation") : aw) : num(t.need);
  const dl = t?.demand, vc = t?.volunteers;
  return `<section class="metrics" aria-label="Key metrics">
    ${metric("shelters", "Shelters monitored", sh ? num(sh.counts.shelters) : unknown("Unavailable"), sh ? `${num(sh.counts.reported)} reported on ${day(sh.latest_night)}` : "DUSIB report", "public", "intelligence/all")}
    ${metric("alert", "Need follow-up", sh ? num(sh.counts.tier1 + sh.counts.tier2) : unknown("Unavailable"), sh ? `${num(sh.counts.tier1)} contact first` : "", "public", "intelligence/follow", sh?.counts.tier1 ? "tone-alert" : "")}
    ${metric("inventory", "Available blankets", none ? aw : (t.available === null ? unknown("Needs recount") : num(t.available)), none ? "No physical count yet" : "on hand minus reserved", none ? "none" : "verified", "inventory")}
    ${metric("requests", "Remaining unallocated demand", need, dl && dl.total_outstanding !== null ? `${num(dl.total_outstanding)} outstanding − ${num(dl.committed)} committed` : t && t.requests ? `${num(t.requests_current)} of ${num(t.requests)} requests current` : "No shelter-confirmed request", t && t.need !== null ? "verified" : "none", "requests")}
    ${metric("volunteers", "Volunteers free now", vc ? num(vc.free_now) : aw, vc ? `${num(vc.active_shift)} with an active shift · ${num(vc.assigned)} on a delivery` : "", t ? "verified" : "none", "volunteers")}
    ${metric("deliveries", "Active deliveries", t ? num(t.active_deliveries) : aw, "reserved or in transit", t ? "verified" : "none", "deliveries")}
  </section>`;
}

// ------------------------------------------------------------------ 4. shelter intelligence
function intelligence() {
  if (S.pubStatus === "loading" && !S.pub) return skeleton(2, 0);
  if (!S.pub) return publicError(S.pubError);
  const sh = S.pub.shelters, w = S.pub.weather, src = S.pub.sources;
  if (!sh) return `<section class="card">${sectionHead("Shelter intelligence", "", publicOrigin(src.shelter))}${stateCard("unavailable", "Shelter report unavailable", `${safe(src.shelter.freshness.detail)} No figures are substituted.`)}</section>`;
  const rows = Object.fromEntries(sh.rows.map((r) => [r.code, r]));
  const top = sh.follow_up.slice(0, 5).map((c) => rows[c]).filter(Boolean).map((r) => `<li><div class="follow-top"><button type="button" class="link-btn" data-shelter="${safe(r.code)}">${safe(r.name)}</button>${tierBadge(r.tier)}</div>
    <span class="muted small">NS ${safe(r.code)} · ${num(r.latest)} people on ${day(sh.latest_night)}${r.median === null ? "" : ` · median ${num(Math.round(r.median))}`}</span></li>`).join("");
  const stale = src.shelter.freshness.level !== "current" ? `<div class="notice">${icon("alert")}<p><b>${safe(src.shelter.freshness.label)} public report.</b> ${safe(src.shelter.freshness.detail)}</p></div>` : "";
  const wx = w ? `<div class="wx"><span class="wx-ico">${icon("weather")}</span><div><span class="muted small">Coldest hour tonight (feels like)</span><b class="wx-v">${temp(w.night.min_apparent_c)}</b><span class="muted small">at ${hour(w.night.min_apparent_time)} IST · ${safe(w.point.label)}</span></div>${publicOrigin(src.weather)}</div>`
    : `<div class="wx">${icon("weather")}<div><span class="muted small">Forecast</span><b class="wx-v">${unknown("Unavailable")}</b></div>${publicOrigin(src.weather)}</div>`;
  return `<section class="card" aria-labelledby="siHead">${sectionHead('<span id="siHead">Shelter intelligence</span>', `${safe(S.pub.city.name)} · DUSIB night reports and Open-Meteo. Attendance is people reported, not blanket demand.`, publicOrigin(src.shelter))}
    ${stale}
    <div class="si-grid">
      <div class="si-charts">
        <figure class="chart-fig"><figcaption><b>Occupancy trend</b><span class="muted small">People reported per night, reporting shelters only</span></figcaption><div class="chart" id="trendPeople"></div><div id="trendPeopleTable"></div></figure>
        <figure class="chart-fig"><figcaption><b>Shelter reporting trend</b><span class="muted small">Night reports received. Gaps are missing reports, not zeros</span></figcaption><div class="chart" id="trendReports"></div><div id="trendReportsTable"></div></figure>
      </div>
      <div class="si-side">
        ${wx}
        <h3 class="mini">Top priority shelters</h3>
        ${top ? `<ul class="plain-list">${top}</ul>` : `<p class="muted small">No shelter crossed a follow-up rule on the latest night.</p>`}
        <a class="btn primary full" href="#intelligence/all">View all shelters</a>
      </div>
    </div></section>`;
}

// ------------------------------------------------------------------ 5. distribution overview
function distribution() {
  if (S.boardStatus === "loading" && !S.board) return skeleton(2, 0);
  if (!S.board) return boardError(S.boardError);
  const t = S.board.ops.totals;
  const none = t.points === 0;
  const aw = unknown("Awaiting records");
  const cell = (label, value, sub, go) => `<a class="dist" href="#${go}"><span class="dist-label">${label}</span><span class="dist-value">${value}</span><span class="muted small">${sub}</span></a>`;
  const head = none ? origin("pending") : origin("team", "Physically verified counts and confirmed records");
  return `<section class="card" aria-labelledby="dsHead">${sectionHead('<span id="dsHead">Distribution overview</span>', none ? "No operational records available yet. Figures appear after the first verified count." : "Recorded counts, reservations and confirmed receipts.", head)}
    <div class="dist-grid">
      ${cell("Inventory on hand", none ? aw : (t.on_hand === null ? unknown("Counts expired") : num(t.on_hand)), none ? "No physical count" : `${num(t.points_current)} of ${num(t.points)} points current`, "inventory")}
      ${cell("Reserved", none ? aw : (t.reserved === null ? unknown("Unknown") : num(t.reserved)), "held for accepted assignments", "pickups")}
      ${cell("With volunteers", none ? aw : (t.in_transit === null ? unknown("Unknown") : num(t.in_transit)), t.demand?.returning_to_suppliers ? `${num(t.demand.moving_to_shelters)} to shelters · ${num(t.demand.returning_to_suppliers)} on their way back` : `${num(t.in_transit_count)} load${t.in_transit_count === 1 ? "" : "s"} moving to shelters`, "deliveries")}
      ${cell("Confirmed deliveries", num(t.delivered_count), t.delivered_count ? `${num(t.delivered_qty)} blankets received` : "no receipt recorded yet", "deliveries")}
      ${cell("Pending verification", num(t.awaiting_receipt), "picked up, receipt not yet recorded", "deliveries")}
    </div></section>`;
}

// ------------------------------------------------------------------ 6. recommendations
function recommendations() {
  const a = S.analysis, rd = S.board?.ops?.readiness;
  const miss = rd ? rd.filter((r) => r.status === "missing").length : null;
  const ok = a?.status === "ok";
  const card = (ico, title, value, sub, go, kind = "derived") => `<a class="rec" href="#${go}"><span class="metric-ico">${icon(ico)}</span><span class="rec-body"><b>${title}</b><span class="rec-v">${value}</span><span class="muted small">${sub}</span><span class="rec-tag tag-${kind}">${kind === "derived" ? "Derived" : "Awaiting records"}</span></span></a>`;
  const wait = unknown("Awaiting verified records");
  const top = ok ? a.volunteers.find((v) => v.criticality) : null;
  return `<section class="card" aria-labelledby="rcHead">${sectionHead('<span id="rcHead">Intelligent recommendations</span>', "Read-only analysis of verified records. Nothing is assigned automatically.", origin("derived"))}
    <div class="rec-grid">
      ${card("operations", "Allocation optimisation", ok ? (a.exact ? `${num(a.F)} blankets assignable` : `${num(a.F)}–${num(a.F_upper)} blankets (range, not proven)`) : wait, ok ? (a.exact ? "Proven maximum" : "Feasible with proven bounds") : "Needs stock, a request, a pickup and a volunteer", "optimisation", ok ? "derived" : "none")}
      ${card("volunteers", "Volunteer criticality", ok ? (top ? (top.tied_with?.length ? `${num(top.tied_with.length + 1)} volunteers tie as most critical` : `${safe(top.code)} matters most`) : "No single volunteer is critical") : wait, ok ? "Blankets lost if one volunteer withdraws" : "Needs eligible volunteers and pickups", "backups", ok ? "derived" : "none")}
      ${card("alert", "Backup recommendations", ok ? `${num(a.top.length)} pickup${a.top.length === 1 ? "" : "s"} need a backup` : wait, ok ? "Verified replacement options" : "Needs an assigned pickup", "backups", ok ? "derived" : "none")}
      ${card("check", "Operational data readiness", rd ? `${num(rd.length - miss)} of ${num(rd.length)} categories ready` : wait, rd ? (miss ? `${num(miss)} missing` : "All categories confirmed") : "", "readiness", miss ? "none" : "derived")}
    </div></section>`;
}

// ------------------------------------------------------------------ 7. recent activity
function recent() {
  if (!S.board) return "";
  const log = (S.board.log || []).slice(0, 6);
  const rows = log.map((x) => { const k = activity.kindOf(x); return `<li><span class="kind kind-${safe(k || "other")}">${safe(activity.LABEL[k] || "Change")}</span><div><span>${safe(x.note)}</span><span class="muted small">${when(x.time)} · ${safe(x.by)}</span></div></li>`; }).join("");
  return `<section class="card" aria-labelledby="raHead">${sectionHead('<span id="raHead">Recent activity</span>', "Recorded events only.", log.length ? `<a class="btn" href="#activity">Activity History</a>` : "")}
    ${rows ? `<ul class="notif-list flat">${rows}</ul>` : emptyState("No recorded activity yet", "Events appear here after the first count, request or delivery.", `<a class="btn primary" href="#collection">Record a count</a><a class="btn" href="#imports">Import records</a>`)}</section>`;
}

export function render() {
  return `${actionSection()}${metrics()}${allocStrip(true)}${reallocPanel()}${previewCard()}${intelligence()}${distribution()}${recommendations()}${recent()}`;
}

export function mount() {
  mountPreview();
  const sh = S.pub?.shelters;
  if (!sh || !S.pub.per_night || !$("trendReports")) return;
  const labels = sh.nights.map(day);
  const rep = S.pub.per_night.reported;
  const reported = rep.map((v) => (v ? v : null));
  const people = S.pub.per_night.attendance.map((v, i) => (rep[i] ? v : null));
  const s1 = [{ name: "Shelters reporting", values: reported, color: css("--series-1") }];
  const s2 = [{ name: "People reported", values: people, color: css("--series-1") }];
  const refs = sh.counts.shelters ? [{ label: `${num(sh.counts.shelters)} monitored`, value: sh.counts.shelters }] : [];
  mountLine($("trendReports"), { labels, series: s1, refs, zero: true, height: 170, aria: `Night reports received for ${labels.length} nights`, missingText: "No reports" });
  mountLine($("trendPeople"), { labels, series: s2, zero: true, height: 170, aria: `People reported in shelters for ${labels.length} nights`, missingText: "No reports" });
  $("trendReportsTable").innerHTML = tableView("Night", labels, s1);
  $("trendPeopleTable").innerHTML = tableView("Night", labels, s2);
}
