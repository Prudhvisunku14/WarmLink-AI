// Operational Data Readiness + coordinator-only real-data import.
// Readiness is derived on the server from board records. A category with no
// record is MISSING (unknown), never a zero. Import validates and previews a
// file without writing; only the explicit Commit sends rows, and the server
// applies them through the same command path as the forms.
import { safe, num, icon, when } from "../util.js";
import { sectionHead } from "../components.js";
import { S, refreshBoard, settings } from "../store.js";
import { importPreview, importCommit } from "../api.js";
import { prov } from "./backup.js";

const KINDS = {
  inventory: ["Inventory counts", "name, organisation, area, quantity, valid_until"],
  requests: ["Shelter requests", "shelter_code, name, quantity, valid_until"],
  volunteers: ["Volunteer availability", "volunteer_code, capacity, available_from, available_until"],
  routes: ["Confirmed routes", "volunteer_code, collection_point, shelter, capacity, depart, arrival"],
};
const FORMS = new Set(["count", "request", "available", "ride", "pickup"]);
const STATUS = {
  missing: ["sev-none", "–", "Missing: not yet recorded"],
  expired: ["sev-critical", "▲", "All expired"],
  attention: ["sev-warning", "◆", "Needs attention"],
  ready: ["sev-ok", "✓", "Confirmed"],
};

const IMP = { kind: "inventory", fmt: "csv", name: "", text: "", by: "", preview: null, result: null, busy: false, error: "", open: false };

function row(r) {
  const [cls, mark, text] = STATUS[r.status];
  const flags = [
    ...(r.status === "missing" ? [prov("missing")] : [prov("verified")]),
    ...(r.expired ? [prov("expired")] : []),
    ...(r.key === "routes" ? [prov("travel")] : []),
  ].join(" ");
  const btn = FORMS.has(r.form)
    ? `<button type="button" class="btn" data-action="${safe(r.form)}">Open form</button>`
    : "";
  return `<tr data-readiness="${safe(r.key)}">
    <th scope="row">${safe(r.label)}<div class="muted small">${safe(r.note)}</div><div class="prov-row">${flags}</div></th>
    <td><span class="badge ${cls}"><span aria-hidden="true">${mark}</span> ${text}</span></td>
    <td class="num">${r.status === "missing" ? `<span class="unknown">Unknown</span>` : num(r.confirmed)}<div class="muted small">${r.count ? `${num(r.count)} recorded` : "none recorded"}</div></td>
    <td>${r.verified_at ? when(r.verified_at) : `<span class="unknown">Never</span>`}</td>
    <td class="small">${r.missing.length ? safe(r.missing.join("; ")) : "—"}</td>
    <td class="num">${r.expired ? num(r.expired) : "0"}</td>
    <td class="small">${safe(r.next)}</td>
    <td>${btn} <a class="btn" href="#${safe(r.route)}">Open page</a></td></tr>`;
}

function previewTable(pv) {
  if (!pv) return "";
  const errs = pv.file_errors.map((e) => `<li>${safe(e)}</li>`).join("");
  const rows = pv.rows.map((r) => `<tr class="${r.status === "ok" ? "" : "row-bad"}"><td>${r.n}</td>
    <td>${r.status === "ok" ? `<span class="badge sev-ok">✓ Valid</span>` : `<span class="badge sev-critical">✕ Rejected</span>`}</td>
    <td class="small">${[...r.errors, ...r.warnings.map((w) => `Note: ${w}`)].map(safe).join("<br>") || "—"}</td></tr>`).join("");
  const dup = pv.duplicate ? `<div class="notice">${icon("alert")}<p><b>This exact file was already imported</b> (${when(pv.duplicate.time)}). It cannot be imported again.</p></div>` : "";
  return `${dup}${errs ? `<div class="notice">${icon("alert")}<div><b>File problems</b><ul class="plain-list small">${errs}</ul></div></div>` : ""}
    <p class="small" id="impSummary"><b>Preview, nothing saved yet:</b> ${num(pv.counts.rows)} row(s), ${num(pv.counts.valid)} valid, ${num(pv.counts.invalid)} rejected, ${num(pv.counts.warnings)} note(s).</p>
    ${rows ? `<div class="table-scroll"><table class="data"><thead><tr><th>Row</th><th>Result</th><th>Details</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}`;
}

function resultBox(r) {
  if (!r) return "";
  return `<div class="notice" role="status">${icon(r.failed ? "alert" : "check")}<p><b>${r.failed ? "Import stopped" : "Import complete"}:</b> ${num(r.committed)} of ${num(r.counts?.rows ?? 0)} row(s) saved through the normal command path.${r.failed ? ` Row ${r.failed.row}: ${safe(r.failed.message)}` : ""}</p></div>`;
}

function importPanel(force = false) {
  const templates = Object.entries(KINDS).map(([k, [label]]) => `<a class="btn" href="/api/import/template?kind=${k}" download>${safe(label)} template (CSV)</a>`).join(" ");
  const kinds = Object.entries(KINDS).map(([k, [label]]) => `<option value="${k}" ${IMP.kind === k ? "selected" : ""}>${safe(label)}</option>`).join("");
  const pv = IMP.preview;
  return `<details class="all" id="importPanel" ${force || IMP.open || IMP.preview ? "open" : ""}><summary>Import real records from a file (coordinator, this computer only)</summary>
    <p class="muted small">Import verified records you already hold: a count you took, a request a shelter confirmed. Do not import estimates. Templates contain headers only. No phone numbers or personal details are accepted; files with extra columns are rejected. Rows go through the same checks as the forms. A file that was already imported is refused.</p>
    <div class="controls">${templates}</div>
    <div class="form-grid">
      <label>Record type<select id="impKind">${kinds}</select></label>
      <label>File (CSV or JSON, up to 64 KB, 100 rows)<input id="impFile" type="file" accept=".csv,.json,text/csv,application/json"></label>
    </div>
    ${IMP.name ? `<p class="small">Selected: <b>${safe(IMP.name)}</b></p>` : ""}
    <div class="controls"><button type="button" class="btn" id="impPreview" ${IMP.text && !IMP.busy ? "" : "disabled"}>Check file (preview)</button>
      <button type="button" class="btn primary" id="impCommit" ${pv?.can_commit && !IMP.busy ? "" : "disabled"}>Confirm and import ${pv?.can_commit ? num(pv.counts.valid) : ""} row(s)</button></div>
    ${IMP.error ? `<div class="notice" role="alert">${icon("alert")}<p>${safe(IMP.error)}</p></div>` : ""}
    ${previewTable(pv)}${resultBox(IMP.result)}
  </details>`;
}

export function readinessPanel() {
  const rows = S.board?.ops?.readiness;
  if (!rows) return "";
  const missing = rows.filter((r) => r.status === "missing").length;
  return `<section class="card band" id="readiness" aria-labelledby="rdHead">
    ${sectionHead('<span id="rdHead">Operational data readiness</span>', `${missing ? `${missing} of ${rows.length} categories have no confirmed record yet. ` : ""}Missing means unknown, never zero stock or zero demand. Derived from board records only.`, prov("verified"))}
    <div class="table-scroll"><table class="data readiness"><thead><tr><th>Category</th><th>Status</th><th>Confirmed</th><th>Last verified</th><th>Missing information</th><th>Expired</th><th>Next action</th><th>Go to</th></tr></thead><tbody>${rows.map(row).join("")}</tbody></table></div>
    <p class="small">Have verified records in a file? <a href="#imports">Import CSV or JSON</a> (Duty Officer only).</p>
  </section>`;
}

export function importSection() {
  return `<section class="card band" id="imports" aria-labelledby="impHead">
    ${sectionHead('<span id="impHead">CSV and JSON imports</span>', "Records you already hold and have verified. Every file is checked and previewed before anything is saved.", prov("verified"))}
    ${importPanel(true)}
  </section>`;
}

export function input(e) {
  const t = e.target;
  if (t.id === "impKind") { IMP.kind = t.value; IMP.preview = null; IMP.result = null; IMP.error = ""; IMP.open = true; return "rerender"; }
  if (t.id === "impFile") {
    const f = t.files?.[0];
    if (!f) return;
    IMP.open = true; IMP.preview = null; IMP.result = null; IMP.error = "";
    if (f.size > 64 * 1024) { IMP.error = "The file is larger than 64 KB."; IMP.text = ""; IMP.name = f.name; return "rerender"; }
    IMP.fmt = f.name.toLowerCase().endsWith(".json") ? "json" : "csv";
    IMP.name = f.name;
    f.text().then((txt) => { IMP.text = txt; redraw(); });
  }
}

async function send(fn) {
  IMP.busy = true; IMP.error = "";
  try {
    return await fn({ kind: IMP.kind, format: IMP.fmt, text: IMP.text, by: "" });
  } catch (e) {
    IMP.error = e.status === 404 ? "Import is available only on the trusted local coordinator server." : e.message;
    return null;
  } finally { IMP.busy = false; }
}

const redraw = () => window.dispatchEvent(new Event("warmlink-redraw"));

export function click(e) {
  const id = e.target.closest("button")?.id;
  if (id === "impPreview") {
    send(importPreview).then((r) => { if (r) { IMP.preview = r.preview; IMP.result = null; } redraw(); });
    redraw();
  } else if (id === "impCommit") {
    send(importCommit).then(async (r) => {
      if (r) { IMP.result = r.result; IMP.preview = null; IMP.text = ""; IMP.name = ""; await refreshBoard(true); }
      redraw();
    });
    redraw();
  }
}
