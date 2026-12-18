// Shelter Intelligence: Phase 1 public monitoring (follow-up list, every shelter,
// tonight's forecast) preserved as three tabs. Public data only: nothing here
// becomes a request, a count or a delivery.
import { $, safe, day, clock, hour, num, dec, signed, temp, ago, icon, tierBadge } from "../util.js";
import { mountLine, legend, tableView, sparkline } from "../charts.js";
import { stateCard, publicOrigin, publicError, skeleton, tile, options } from "../components.js";
import { S } from "../store.js";

export const meta = {
  title: "Shelter Intelligence",
  sub: "Public DUSIB night reports and the city forecast. Context for coordinators, never a blanket count.",
};

const TABS = { follow: "Follow-up", all: "All shelters", weather: "Weather" };
const STATUS_FILTERS = {
  all: "All shelters",
  attention: "Contact first and follow up",
  t1: "Contact first",
  t2: "Follow up",
  over: "Above listed capacity",
  missing: "Missing latest report",
  no_reports: "No reports in window",
  insufficient: "Not enough history",
  quiet: "Reported, no follow-up signal",
};
const SORTS = { priority: "Priority", change: "Attendance change", latest: "Occupancy (latest attendance)", utilisation: "Share of capacity", code: "NS code" };
const CAP_FILTERS = { all: "Any capacity status", ok: "Within listed capacity", near: "Near capacity (90%+)", over: "Above listed capacity", unverified: "Capacity requires verification" };
// A published capacity of 0 is kept exactly as the source lists it, but it is not a usable limit.
const capUnverified = (r) => !(r.capacity > 0);
const capText = (r) => (capUnverified(r) ? `<span class="unknown" title="DUSIB lists a capacity of ${num(r.capacity)} for this shelter. The value is kept as published and is not used for percentages.">Capacity requires verification</span>` : num(r.capacity));
const capStatus = (r) => (capUnverified(r) ? "unverified" : has(r, "over_capacity") ? "over" : has(r, "near_capacity") ? "near" : r.status === "reported" ? "ok" : "none");

let tab = "follow";
export const filters = { q: "", status: "all", cap: "all", type: "all", sort: "priority", limit: 20 };
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const rowsByCode = () => Object.fromEntries((S.pub?.shelters?.rows || []).map((r) => [r.code, r]));
const has = (r, code) => r.signals.some((s) => s.code === code);
const primary = (r) => r.signals.find((s) => s.tier === r.tier) || r.signals[0];

export function sourceUnavailable(key) {
  const s = S.pub?.sources?.[key];
  if (!s) return stateCard("unavailable", "Not connected", "This source is not configured for this city.");
  const f = s.freshness;
  const next = s.next_check ? ` Next automatic check around ${clock(s.next_check)} IST.` : "";
  const why = s.error ? ` Last attempt failed (${safe(s.error)}${s.detail ? ": " + safe(s.detail) : ""}).` : "";
  return stateCard("unavailable", `${s.name}: ${f.label.toLowerCase()}`, `${safe(f.detail)}${why}${next} No values are substituted.`);
}

function followCard(r) {
  const p = primary(r);
  const more = r.signals.filter((s) => s !== p && s.tier).map((s) => `<li>${safe(s.text)}</li>`).join("");
  return `<li class="follow">
    <div class="follow-rank" aria-hidden="true">${r.rank}</div>
    <div class="follow-main">
      <div class="follow-top"><button type="button" class="link-btn" data-shelter="${safe(r.code)}">${safe(r.name)}</button>${tierBadge(r.tier)}</div>
      <p class="muted small">NS ${safe(r.code)} · ${safe(r.type || "Type not listed")} · capacity ${capText(r)}</p>
      <p class="reason">${safe(p.text)}</p>
      ${more ? `<ul class="more-reasons">${more}</ul>` : ""}
    </div>
    <div class="follow-fig">
      <span class="fig"><b>${num(r.latest)}</b><small>night of ${day(S.pub.shelters.latest_night)}</small></span>
      <span class="fig"><b>${r.median === null ? "—" : dec(r.median)}</b><small>7-night median</small></span>
      ${sparkline(r.nights, css("--series-1"))}
    </div></li>`;
}

export function rulesText(R) {
  return `<ol class="rule-list">
    <li><b>Latest night</b> is the newest date column in the DUSIB report that contains night reports. Day and Average columns are never used.</li>
    <li><b>Change</b> = latest night attendance − median of the ${R.baseline_nights} preceding calendar nights. It is calculated only when at least ${R.min_valid_nights} of those nights have a published value. NA stays unknown; a published 0 counts as 0.</li>
    <li><b>Contact first</b>: attendance above the listed capacity, or a rise of at least ${R.sharp_abs} people and ${Math.round(R.sharp_rel * 100)}% of the median.</li>
    <li><b>Follow up</b>: a rise of at least ${R.rise_abs} people and ${Math.round(R.rise_rel * 100)}% of the median, or attendance at ${Math.round(R.near_capacity * 100)}% of capacity or more.</li>
    <li><b>Confirm missing report</b>: no report for the latest night but a report within the previous ${R.recent_nights} nights. Listed separately.</li>
    <li>Within a group, shelters with more signals come first, then the larger number of additional people, then larger attendance, then NS code.</li>
    <li>None of these figures is a blanket count or a blanket request. Needs are confirmed with the shelter and recorded in Shelter Requests.</li></ol>`;
}

function matches(r) {
  const f = filters;
  if (f.type !== "all" && (r.type || "") !== f.type) return false;
  if (f.cap !== "all" && capStatus(r) !== f.cap) return false;
  const q = f.q.trim().toLowerCase();
  if (q && !r.name.toLowerCase().includes(q) && !r.code.includes(q)) return false;
  switch (f.status) {
    case "attention": return r.tier === 1 || r.tier === 2;
    case "t1": return r.tier === 1;
    case "t2": return r.tier === 2;
    case "over": return has(r, "over_capacity");
    case "missing": return r.status === "missing";
    case "no_reports": return r.status === "no_reports";
    case "insufficient": return has(r, "insufficient_history");
    case "quiet": return r.status === "reported" && !r.tier;
    default: return true;
  }
}

function sorted(list) {
  const rank = (r) => r.rank ?? (r.tier === 3 ? 9000 : r.status === "reported" ? 10000 : r.status === "missing" ? 20000 : 30000);
  const by = {
    priority: (a, b) => rank(a) - rank(b) || a.code.localeCompare(b.code),
    change: (a, b) => (b.change ?? -Infinity) - (a.change ?? -Infinity) || a.code.localeCompare(b.code),
    latest: (a, b) => (b.latest ?? -1) - (a.latest ?? -1) || a.code.localeCompare(b.code),
    utilisation: (a, b) => (b.utilisation ?? -1) - (a.utilisation ?? -1) || a.code.localeCompare(b.code),
    code: (a, b) => a.code.localeCompare(b.code, undefined, { numeric: true }),
  };
  return [...list].sort(by[filters.sort] || by.priority);
}

function statusCell(r) {
  if (r.tier) return tierBadge(r.tier);
  if (r.status === "no_reports") return `<span class="badge tier-none">No reports</span>`;
  if (has(r, "insufficient_history")) return `<span class="badge tier-none">Too few nights</span>`;
  if (has(r, "fall")) return `<span class="badge tier-none">Lower</span>`;
  return `<span class="badge tier-none">Steady</span>`;
}

export function shelterRows() {
  const all = S.pub.shelters.rows;
  const list = sorted(all.filter(matches));
  const shown = list.slice(0, filters.limit);
  const color = css("--series-1");
  const body = shown.map((r) => `<tr>
      <td class="num code hide-sm">${safe(r.code)}</td>
      <td class="name"><button type="button" class="link-btn" data-shelter="${safe(r.code)}">${safe(r.name)}</button><span class="muted small row-type"><span class="sm-only">NS ${safe(r.code)} · </span>${safe(r.type || "")}</span><span class="sm-only sm-status">${statusCell(r)}</span>
        <details class="sm-only more-sm"><summary>Details and reason</summary><p class="small">Capacity: ${capText(r)}<br>7-night median: ${r.median === null ? "—" : dec(r.median)} · change ${signed(r.change)}</p><p class="small reason">${safe((primary(r) || { text: "" }).text)}</p></details></td>
      <td class="num hide-sm">${capText(r)}</td>
      <td class="num">${r.latest === null ? `<span class="muted">NA</span>` : num(r.latest)}</td>
      <td class="num hide-sm">${r.median === null ? "—" : dec(r.median)}</td>
      <td class="num">${signed(r.change)}</td>
      <td class="hide-md">${sparkline(r.nights, color)}</td>
      <td class="hide-sm">${statusCell(r)}</td>
      <td class="hide-sm"><button type="button" class="btn small-btn" data-shelter="${safe(r.code)}">View details</button></td></tr>`).join("");
  return `<p class="muted small result-count" aria-live="polite">Showing ${num(shown.length)} of ${num(list.length)} matching shelters (${num(all.length)} in the report).</p>
    ${list.length ? `<div class="table-scroll"><table class="data shelters">
      <caption class="sr">Shelters in the DUSIB report for the night of ${day(S.pub.shelters.latest_night)}</caption>
      <thead><tr><th scope="col" class="hide-sm">Official code</th><th scope="col">Shelter</th><th scope="col" class="num hide-sm">Listed capacity</th>
      <th scope="col" class="num">Latest attendance</th><th scope="col" class="num hide-sm">7-night median</th>
      <th scope="col" class="num">Attendance change</th><th scope="col" class="hide-md">${S.pub.shelters.nights.length} nights</th><th scope="col" class="hide-sm">Priority</th><th scope="col" class="hide-sm"><span class="sr">Actions</span></th></tr></thead>
      <tbody>${body}</tbody></table></div>` : `<div class="empty">No shelter matches these filters. <button type="button" class="link-btn" data-reset-filters>Clear filters</button></div>`}
    ${list.length > shown.length ? `<button type="button" class="btn full" id="more">Load ${Math.min(20, list.length - shown.length)} more (${num(list.length - shown.length)} remaining)</button>` : ""}`;
}

function viewFollow() {
  const sh = S.pub.shelters, src = S.pub.sources;
  if (!sh) return sourceUnavailable("shelter");
  const c = sh.counts, rows = rowsByCode();
  const stale = src.shelter.freshness.level !== "current"
    ? `<div class="notice">${icon("alert")}<p><b>${safe(src.shelter.freshness.label)} shelter report.</b> ${safe(src.shelter.freshness.detail)} Recommendations below are based on the night of ${day(sh.latest_night)}.</p></div>`
    : "";
  const follow = sh.follow_up.map((code) => followCard(rows[code])).join("");
  const missing = sh.missing.slice(0, 10).map((code) => {
    const r = rows[code];
    return `<li><button type="button" class="link-btn" data-shelter="${safe(r.code)}">${safe(r.name)}</button>
      <span class="muted small">NS ${safe(r.code)} · last reported ${day(r.last_reported)}: ${num(r.last_value)} people</span></li>`;
  }).join("");
  return `${stale}
  <div class="tiles">
    ${tile("Contact first", num(c.tier1), `${num(c.tier2)} more to follow up`, { tone: "tone-alert" })}
    ${tile("Above listed capacity", num(c.over_capacity), `on the night of ${day(sh.latest_night)}`)}
    ${tile("Missing latest report", num(c.missing), `${num(c.no_reports)} sent no report in ${sh.nights.length} nights`)}
    ${tile("Too little history", num(c.insufficient_history), `fewer than ${sh.rules.min_valid_nights} valid earlier nights`)}
  </div>
  <div class="grid-main">
    <section class="card">
      <div class="card-head"><div><h2>Contact these shelters first</h2>
        <p class="muted small">Ranked from the DUSIB report for the night of ${day(sh.latest_night)}. ${safe(sh.action)}</p></div>${publicOrigin(src.shelter)}</div>
      ${follow ? `<ol class="follow-list">${follow}</ol>` : `<div class="empty">No shelter in the latest report rose above its seven-night median or reached its listed capacity.</div>`}
      <details class="rules"><summary>How this list is built</summary>${rulesText(sh.rules)}</details>
    </section>
    <section class="card">
      <div class="card-head"><div><h2>Missing latest report</h2><p class="muted small">${num(c.missing)} shelters reported earlier in the window but not for ${day(sh.latest_night)}.</p></div>
      <a class="btn" href="#intelligence/all" data-filter="missing">All ${num(c.missing)}</a></div>
      ${missing ? `<ul class="plain-list">${missing}</ul>` : `<div class="empty">Every shelter that reported recently also reported for ${day(sh.latest_night)}.</div>`}
    </section>
  </div>`;
}

function viewAll() {
  if (!S.pub.shelters) return sourceUnavailable("shelter");
  const types = [...new Set(S.pub.shelters.rows.map((r) => r.type).filter(Boolean))];
  return `<section class="card">
    <div class="card-head"><div><h2>Every shelter in the latest report</h2><p class="muted small">Select a name for its ${S.pub.shelters.nights.length}-night trend.</p></div>${publicOrigin(S.pub.sources.shelter)}</div>
    <form class="filters" id="filters" role="search">
      <label class="search">${icon("search")}<span class="sr">Search shelters</span><input id="q" type="search" placeholder="Search by name or NS code" value="${safe(filters.q)}" autocomplete="off"></label>
      <label><span>Priority and reporting</span><select id="fStatus">${options(STATUS_FILTERS, filters.status)}</select></label>
      <label><span>Capacity</span><select id="fCap">${options(CAP_FILTERS, filters.cap)}</select></label>
      <label><span>Type</span><select id="fType"><option value="all">All types</option>${types.map((t) => `<option ${t === filters.type ? "selected" : ""}>${safe(t)}</option>`).join("")}</select></label>
      <label><span>Sort</span><select id="fSort">${options(SORTS, filters.sort)}</select></label>
    </form>
    <div id="results">${shelterRows()}</div>
  </section>`;
}

function viewWeather() {
  const w = S.pub.weather, s = S.pub.sources.weather;
  if (!w) return sourceUnavailable("weather");
  const n = w.night;
  return `<div class="tiles">
      ${tile("Coldest hour, feels like", temp(n.min_apparent_c), `at ${hour(n.min_apparent_time)} on ${day(n.min_apparent_time)}`, { tone: "tone-cold" })}
      ${tile("Air temperature low", temp(n.min_temperature_c), `between ${hour(n.start)} and ${hour(n.end)}`)}
      ${w.current ? tile(`Now · ${hour(w.current.time)}`, temp(w.current.apparent_c), `feels like · air ${temp(w.current.temperature_c)}`) : tile("Now", "Unavailable", "No current value in this response")}
      ${tile("Forecast retrieved", clock(s.fetched), `${ago(s.fetched, S.pub.now)} · ${safe(s.freshness.label)}`)}
    </div>
    <section class="card">
      <div class="card-head"><div><h2>Night of ${day(n.start)} to ${day(n.end)}, hourly</h2>
      <p class="muted small">${safe(w.point.label)} reference point (${w.point.lat}, ${w.point.lon}); Open-Meteo grid cell ${w.grid.lat}, ${w.grid.lon}, ${w.grid.elevation_m ?? "—"} m.</p></div>${publicOrigin(s)}</div>
      <div id="wxLegend"></div>
      <div class="chart" id="wxChart"></div>
      <div id="wxTable"></div>
      <p class="muted small">Apparent temperature combines air temperature, humidity and wind. This is a model forecast for one city point, not a measurement at any shelter, and no official cold-wave alert is inferred from it. It is not used to rank shelters.</p>
    </section>`;
}

export function render(arg) {
  if (TABS[arg]) tab = arg;
  if (S.pubStatus === "loading" && !S.pub) return skeleton(6);
  if (!S.pub) return publicError(S.pubError);
  const tabs = `<div class="tabs" role="tablist" aria-label="Shelter Intelligence views">${Object.entries(TABS)
    .map(([k, v]) => `<a role="tab" href="#intelligence/${k}" aria-selected="${k === tab}" ${k === tab ? 'aria-current="page"' : ""}>${v}</a>`)
    .join("")}</div>`;
  const body = tab === "all" ? viewAll() : tab === "weather" ? viewWeather() : viewFollow();
  return `${tabs}<div role="tabpanel">${body}</div>`;
}

export function mount() {
  if (tab === "weather" && S.pub?.weather) mountWeather();
}

function mountWeather() {
  const n = S.pub.weather.night;
  const series = [
    { name: "Feels like (apparent)", short: "Feels like", values: n.hours.map((h) => h.apparent_c), color: css("--series-2") },
    { name: "Air temperature", short: "Air", values: n.hours.map((h) => h.temperature_c), color: css("--series-1") },
  ];
  const labels = n.hours.map((h) => hour(h.time));
  $("wxLegend").innerHTML = legend(series);
  mountLine($("wxChart"), {
    labels, series, zero: false, height: 240, fmt: (v) => `${v.toFixed(1)} °C`, tick: (v) => `${v}°`,
    tipLabels: n.hours.map((h) => `${hour(h.time)} · ${day(h.time)}`),
    aria: `Hourly air and apparent temperature from ${labels[0]} to ${labels[labels.length - 1]}`,
  });
  $("wxTable").innerHTML = tableView("Hour (IST)", labels, series, (v) => `${v.toFixed(1)} °C`);
}

// Filter controls on the All shelters tab update only the results block.
export function input(e) {
  const map = { q: "q", fStatus: "status", fCap: "cap", fType: "type", fSort: "sort" };
  const key = map[e.target.id];
  if (!key || !$("results")) return false;
  filters[key] = e.target.value;
  filters.limit = 20;
  $("results").innerHTML = shelterRows();
  return true;
}

export function click(e) {
  if (e.target.id === "more") {
    filters.limit += 20;
    $("results").innerHTML = shelterRows();
    return true;
  }
  if (e.target.closest("[data-reset-filters]")) {
    Object.assign(filters, { q: "", status: "all", cap: "all", type: "all", sort: "priority", limit: 20 });
    return "rerender";
  }
  const f = e.target.closest("a[data-filter]");
  if (f) {
    Object.assign(filters, { q: "", status: f.dataset.filter, cap: "all", type: "all", sort: "priority", limit: 20 });
  }
  return false;
}

// ------------------------------------------------------------- shelter detail
export function openShelter(code) {
  const r = rowsByCode()[code];
  if (!r) return false;
  const sh = S.pub.shelters;
  $("detailTitle").textContent = r.name;
  const labels = sh.nights.map(day);
  const series = [{ name: "Night attendance", values: r.nights, color: css("--series-1") }];
  const refs = [];
  if (r.median !== null) refs.push({ label: `Median ${dec(r.median)}`, value: r.median });
  const maxV = Math.max(...r.nights.filter((v) => v !== null), 0);
  const capInRange = !capUnverified(r) && r.capacity <= Math.max(maxV, r.median || 0) * 1.6;
  if (capInRange && r.capacity === r.median) refs[0].label = `Median = capacity ${num(r.capacity)}`;
  else if (capInRange) refs.push({ label: `Capacity ${num(r.capacity)}`, value: r.capacity });
  const signals = r.signals.map((s) => `<li class="${s.tier ? "sig-" + s.tier : ""}">${icon(s.code === "missing_latest" || s.code === "no_reports" ? "clock" : s.tier ? "alert" : "info")}<span>${safe(s.text)}</span></li>`).join("");
  const site = S.board?.sites?.[`ns-${r.code}`];
  const opsLine = S.boardStatus !== "ok"
    ? ""
    : site
      ? `<div class="notice-plain">${icon("requests")}<span>A team-confirmed request exists: <b>${num(site.quantity)}</b> blankets outstanding, confirmed ${safe(site.reported.slice(0, 16).replace("T", " "))} IST. <a href="#requests" data-close-detail>Open Shelter Requests</a></span></div>`
      : `<div class="notice-plain">${icon("phone")}<span>${safe(sh.action)}</span><button type="button" class="btn" data-action="request" data-ref="${safe(r.code)}">Record confirmed request</button></div>`;
  $("detailBody").innerHTML = `
    <p class="muted small">NS ${safe(r.code)} · ${safe(r.type || "Type not listed")} · listed capacity ${capText(r)} ${capInRange || capUnverified(r) ? "" : "(not drawn: outside the chart range)"} · DUSIB report, night of ${day(sh.latest_night)} ${publicOrigin(S.pub.sources.shelter)}</p>
    <div class="detail-figs">
      <span><small>Night of ${day(sh.latest_night)}</small><b>${r.latest === null ? "NA" : num(r.latest)}</b></span>
      <span><small>Median ${day(r.baseline_dates[0])}–${day(r.baseline_dates[1])}</small><b>${r.median === null ? "—" : dec(r.median)}</b></span>
      <span><small>Change</small><b>${signed(r.change)}</b></span>
      <span><small>Valid earlier nights</small><b>${r.valid_prior} of 7</b></span>
    </div>
    ${r.tier ? `<p>${tierBadge(r.tier)}</p>` : ""}
    <ul class="signals">${signals}</ul>
    <div class="chart" id="detailChart"></div>
    <p class="muted small">Hollow markers on the baseline are nights with no published report (NA). Gaps in the line are not zeros.</p>
    ${tableView("Night", labels, series)}
    ${opsLine}
    <p class="muted small">Attendance is people reported by the shelter. It is never converted into a blanket request; a request is recorded only after the shelter confirms it.</p>`;
  $("detail").showModal();
  mountLine($("detailChart"), {
    labels, series, refs, zero: true, height: 230, markMissing: true, missingText: "No report (NA)",
    aria: `Night attendance at ${r.name} for ${labels.length} nights`,
  });
  return true;
}
