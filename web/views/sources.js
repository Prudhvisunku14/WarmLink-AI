// Data Sources: provenance, freshness and validation of each public source,
// the operational board connection, coverage, and what each indicator means.
import { safe, day, hour, num, when, ago, icon } from "../util.js";
import { origin, ORIGIN_HELP, publicOrigin, publicError, skeleton, sectionHead } from "../components.js";
import { S, emit, refreshAws } from "../store.js";
import { officerPost } from "../api.js";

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

// AWS Lambda audit: the application's own inventory rules, run by Lambda over the board exactly as DynamoDB holds it.
let auditState = { busy: false, error: "", result: null };
function auditHtml(a) {
  const au = a.audit;
  if (!au || !au.enabled) return "";
  const latest = auditState.result || au.recent?.[0];
  const line = (v) => `<li class="${v.ok ? "" : "bad"}">${icon(v.ok ? "check" : "alert")}<span><b>${v.ok ? "Passed" : `${num(v.problem_count)} problem${v.problem_count === 1 ? "" : "s"}`}</b> on stored revision ${num(v.revision)}: ${num(v.totals.blankets_in_stock)} blankets in stock at ${num(v.totals.collection_points)} collection points, ${num(v.totals.blankets_reserved_for_pickup)} reserved, ${num(v.totals.blankets_requested)} requested by ${num(v.totals.shelters)} shelters. <span class="muted small">${safe(v.checked_by)} · ${when(v.checked_at)}</span>${v.problems?.length ? `<br>${v.problems.map(safe).join("<br>")}` : ""}</span></li>`;
  const history = (au.recent || []).filter((v) => v !== latest).slice(0, 3);
  return `<h3 class="sub">Stock-conservation audit in AWS Lambda</h3>
    <p class="muted small">Lambda <b>${safe(au.function)}</b> reads the stored board from DynamoDB, verifies its hash, runs the application's inventory and delivery rules over it, and writes its verdict back to DynamoDB.</p>
    <div class="controls"><button type="button" class="btn primary" id="awsAudit" ${auditState.busy ? "disabled" : ""}>${auditState.busy ? "Running in AWS Lambda…" : "Run audit in AWS Lambda"}</button></div>
    ${auditState.error ? `<p class="alert small" role="alert">${safe(auditState.error)}</p>` : ""}
    <ul class="checks" aria-live="polite">${latest ? line(latest) : `<li>${icon("info")}<span class="muted">No audit has been recorded yet.</span></li>`}${history.map(line).join("")}</ul>`;
}

export function mount() {
  const b = document.getElementById("awsAudit");
  if (!b) return;
  b.onclick = async () => {
    auditState = { ...auditState, busy: true, error: "" };
    emit("aws");
    try {
      auditState.result = await officerPost("/api/aws/audit", {});
    } catch (e) {
      auditState.error = e.message;
    }
    auditState.busy = false;
    await refreshAws(-1);   // the verdict is now a stored record: re-read the panel from DynamoDB
    emit("aws");
  };
}

// The board stored in Amazon DynamoDB, read back by the server just now (HEAD record, chunks, SHA-256). Shown only when the board really is in DynamoDB.
function awsCard() {
  if (!/dynamodb/i.test(S.backend || "")) return "";
  const a = S.aws;
  const emulator = a?.mode === "local-emulator" || /local/i.test(S.backend);
  const head = sectionHead("Persisted in Amazon DynamoDB", "The operational board is stored in DynamoDB and read back from it. Every Supplier, Volunteer and Duty Officer action is a conditional write on the revision.",
    a?.verified ? origin("verified", "The stored bytes were read back and their SHA-256 matches the record.") : origin("unavailable"));
  if (!a) {
    return `<section class="card" id="awsCard">${head}<p class="muted small" role="status">${S.awsError ? `<span class="alert">${safe(S.awsError)}</span>` : "Reading the stored record from DynamoDB…"}</p></section>`;
  }
  const rows = (a.history || []).map((r) => `<tr><th scope="row">${num(r.revision)}</th><td>${when(r.written)}</td><td class="num">${num(r.bytes)} B</td></tr>`).join("");
  return `<section class="card" id="awsCard">${head}
    ${emulator ? `<p class="inline-note">${icon("info")} <span>This session uses the <b>official DynamoDB Local emulator</b> on this computer. It is the same API and the same code as AWS, but it is <b>not</b> the AWS cloud.</span></p>` : ""}
    <dl class="facts">
      <div><dt>Service</dt><dd>${safe(a.service || "")}${emulator ? " (local emulator)" : ` · region ${safe(a.region)}`}</dd></div>
      <div><dt>Table</dt><dd>${safe(a.table || "")}</dd></div>
      <div><dt>Board record</dt><dd>${safe(a.board_key || "")}</dd></div>
      <div><dt>Stored revision</dt><dd>${num(a.revision)} <span class="muted small">(this screen: ${num(S.board?.version)})</span></dd></div>
      <div><dt>Integrity</dt><dd>${a.verified ? "SHA-256 of the stored chunks matches" : '<span class="alert">stored bytes could not be verified</span>'} <span class="muted small">${safe(a.sha256 || "")}</span></dd></div>
      <div><dt>Size</dt><dd>${num(a.bytes)} bytes compressed, ${num(a.chunks)} chunk${a.chunks === 1 ? "" : "s"}</dd></div>
      <div><dt>Last written</dt><dd>${a.written ? when(a.written) : "—"}</dd></div>
      <div><dt>Data</dt><dd>${safe(a.data || "")}. Nothing here is a real person, stock or delivery.</dd></div>
    </dl>
    ${rows ? `<h3 class="sub">Recent revisions in DynamoDB</h3><div class="table-scroll"><table class="data"><thead><tr><th scope="col">Revision</th><th scope="col">Written</th><th scope="col">Stored size</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}
    ${auditHtml(a)}
    ${S.awsError ? `<p class="alert small" role="alert">${safe(S.awsError)}</p>` : ""}</section>`;
}

export function render() {
  if (S.pubStatus === "loading" && !S.pub) return skeleton(6, 0);
  const pub = S.pub
    ? `<div class="grid-2">${Object.keys(S.pub.sources).map(sourceCard).join("")}</div>`
    : publicError(S.pubError);
  const cov = (S.pub?.coverage || []).map((c) => `<tr><th scope="row">${safe(c.name)}</th><td>${safe(c.region)}</td><td>${c.shelters ? "DUSIB night report" : "No public shelter source connected"}</td><td>${c.weather ? "Open-Meteo, one city point" : "Not connected"}</td></tr>`).join("");
  return `${pub}
    ${awsCard()}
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
