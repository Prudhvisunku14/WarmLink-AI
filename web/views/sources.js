// Data Sources: provenance, freshness and validation of each public source,
// the operational board connection, coverage, and what each indicator means.
import { safe, day, hour, num, when, ago, icon } from "../util.js";
import { origin, ORIGIN_HELP, publicOrigin, publicError, skeleton, sectionHead } from "../components.js";
import { S } from "../store.js";

export const meta = {
  title: "Data Sources",
  sub: "Where each figure comes from, when it was retrieved and how it was checked.",
};

function sourceCard(key) {
  const s = S.pub.sources[key];
  const checks = (s.checks || []).map((c) => `<li class="${c.ok === false ? "bad" : ""}">${icon(c.ok === false ? "alert" : c.ok === null ? "info" : "check")}<span><b>${safe(c.name)}</b>: ${c.ok === false ? "mismatch" : c.ok === null ? "not available" : "passed"}. <span class="muted">${safe(c.detail)}</span></span></li>`).join("");
  const rows = [
    ["Publisher", safe(s.publisher)],
    ["Status", `${publicOrigin(s)} <span class="muted small">${safe(s.freshness.label)}. ${safe(s.freshness.detail)}</span>`],
    key === "shelter" ? ["Latest night in report", s.latest_night ? `${day(s.latest_night)} (window ${day(s.window[0])} – ${day(s.window[1])}, ${num(s.records)} shelters)` : "—"] : ["Forecast night", s.night ? `${hour(s.night[0])} ${day(s.night[0])} – ${hour(s.night[1])} ${day(s.night[1])}` : "—"],
    ["Last successful retrieval", s.fetched ? `${when(s.fetched)} <span class="muted">(${ago(s.fetched, S.pub.now)})</span>` : "None"],
    ["Last attempt", s.attempt ? `${when(s.attempt)}${s.error ? ` <span class="alert">failed: ${safe(s.error)}${s.detail ? " – " + safe(s.detail) : ""}</span>` : " · succeeded"}` : "Not attempted"],
    ["Refresh", `${safe(s.cadence)}${s.next_check ? ` · next check about ${when(s.next_check)}` : ""}`],
    key === "shelter" && s.page_generated ? ["Page timestamp", `${when(s.page_generated)} <span class="muted">(when the page was rendered, not the report date)</span>`] : null,
    ["Stored fields", safe(s.retained)],
    ["Licence and use", s.licence_url ? `<a href="${safe(s.licence_url)}" target="_blank" rel="noopener">${safe(s.licence)}</a>` : safe(s.licence)],
  ].filter(Boolean);
  return `<section class="card"><div class="card-head"><h2>${safe(s.name)}</h2><a class="btn" href="${safe(s.url)}" target="_blank" rel="noopener">Open source</a></div>
    <dl class="facts">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
    ${checks ? `<h3 class="sub">Validation checks on the stored report</h3><ul class="checks">${checks}</ul>` : ""}</section>`;
}

function boardCard() {
  const ok = S.boardStatus === "ok";
  return `<section class="card">${sectionHead("Connection details and diagnostics", "Technical details of the operational board connection.", ok ? origin("team") : origin("unavailable"))}
    <dl class="facts">
      <div><dt>Storage</dt><dd>${ok ? safe(S.backend) : "Unavailable"}</dd></div>
      <div><dt>Revision</dt><dd>${ok ? num(S.board.version) : "—"}</dd></div>
      <div><dt>Last read</dt><dd>${S.boardAt ? when(S.boardAt) : "—"}${S.boardError ? ` <span class="alert">${safe(S.boardError)}</span>` : ""}</dd></div>
      <div><dt>Writes</dt><dd>Compare-and-swap on the revision. A form built on an older revision is rejected and kept open for review.</dd></div>
      <div><dt>Separation</dt><dd>Public reports are stored as separate records and never change the board revision. The ledger and planner never read them.</dd></div>
    </dl></section>`;
}

export function render() {
  if (S.pubStatus === "loading" && !S.pub) return skeleton(6, 0);
  const pub = S.pub
    ? `<div class="grid-2">${Object.keys(S.pub.sources).map(sourceCard).join("")}</div>`
    : publicError(S.pubError);
  const cov = (S.pub?.coverage || []).map((c) => `<tr><th scope="row">${safe(c.name)}</th><td>${safe(c.region)}</td><td>${c.shelters ? "DUSIB night report" : "No public shelter source connected"}</td><td>${c.weather ? "Open-Meteo, one city point" : "Not connected"}</td></tr>`).join("");
  return `${pub}
    <div class="grid-2">${boardCard()}
    <section class="card">${sectionHead("What the indicators mean")}
      <dl class="legend-list">${["live", "cached", "team", "expired", "unavailable"].map((k) => `<div><dt>${origin(k)}</dt><dd class="muted small">${ORIGIN_HELP[k]}</dd></div>`).join("")}</dl>
    </section></div>
    <section class="card"><h2>Coverage</h2><p class="muted small">Only the cities below are monitored. Other cities are not shown as covered until a validated public source is connected.</p>
      ${cov ? `<div class="table-scroll"><table class="data"><thead><tr><th scope="col">City</th><th scope="col">Region</th><th scope="col">Shelter attendance</th><th scope="col">Weather</th></tr></thead><tbody>${cov}</tbody></table></div>` : `<p class="muted small">Coverage unavailable while the server is unreachable.</p>`}</section>
    <section class="card"><h2>How public data is kept apart from inventory</h2>
      <ul class="plain-list bullets">
        <li>Public reports are stored as separate records from the operational board and never change its revision.</li>
        <li>The stock ledger and route planner read only team-confirmed counts, shelter requests and volunteer routes.</li>
        <li>Attendance is shown as people reported by a shelter. It is not converted into blankets needed.</li>
        <li>A failed retrieval keeps the last good report, labelled with its age and the error. No default values are substituted.</li>
      </ul></section>`;
}
