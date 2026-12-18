// One allocation summary for every officer page. The server derives it once from a single canonical snapshot (board revision,
// evaluation minute, recorded locations, one travel provider); every page that shows an allocation shows this one, so the figures
// cannot disagree. Read-only.
import { safe, num, when } from "./util.js";
import { officerGet } from "./api.js";

let cache = null, cacheAt = 0, inflight = null;
const TTL = 8000;

export function allocStrip(compact = false) {
  return `<section class="card alloc-strip${compact ? " compact" : ""}" data-alloc-strip aria-live="polite"><p class="muted small">Loading the allocation summary…</p></section>`;
}

async function load(force = false) {
  if (!force && cache && Date.now() - cacheAt < TTL) return cache;
  inflight = inflight || officerGet("/api/routes/allocation").then((d) => { cache = d; cacheAt = Date.now(); return d; }).finally(() => { inflight = null; });
  return inflight;
}

const dash = (x) => (x === null || x === undefined ? "—" : num(x));

function tiles(a) {
  const m = a.metrics;
  const geo = m.geographic, cap = m.capacity_only;
  const T = (cls, label, value, sub, note, badge = "") => `<div class="as-tile ${cls}" title="${safe(note)}"><p class="as-label">${safe(label)}${badge}</p><p class="as-value">${value}</p><p class="as-sub">${sub}</p></div>`;
  return `<div class="as-grid">
    ${T("as-geo", geo.label, dash(geo.blankets), `${dash(geo.pickups_covered)} of ${dash(geo.of_pickups)} pickups · ${geo.km === undefined ? "" : num(geo.km) + " km"}${geo.exact ? "" : " · bound " + dash(geo.upper)}`, geo.note, geo.recommended ? ` <span class="badge sev-ok">Dispatch recommendation</span>` : ` <span class="badge sev-warning">Not yet reliable</span>`)}
    ${T("as-cap", cap.label, dash(cap.blankets), `${dash(cap.pickups_covered)} of ${dash(cap.of_pickups)} pickups · upper bound, travel ignored`, cap.note, ` <span class="badge sev-info">Theoretical</span>`)}
    ${T("as-com", m.committed.label, dash(m.committed.blankets), `${dash(m.committed.moving)} on the way · ${dash(m.committed.reserved)} awaiting collection`, m.committed.note)}
    ${T("as-un", m.unallocated.label, dash(m.unallocated.blankets), `${dash(m.unallocated.uncovered_after_plan)} still uncovered after the geographic plan`, m.unallocated.note)}
    ${T("as-ver", m.needs_verification.label, dash(m.needs_verification.blankets), `${dash(m.needs_verification.pickups)} pickup${m.needs_verification.pickups === 1 ? "" : "s"} · ${dash(m.needs_verification.pairs)} volunteer pairs`, m.needs_verification.note)}
  </div>`;
}

function reasons(a) {
  const d = a.difference;
  if (!d.reasons.length && !d.by_kind.contested.pickups) return "";
  const rows = d.reasons.slice(0, 5).map((r) => `<li>${safe(r.label)}: ${num(r.pickups)} pickup${r.pickups === 1 ? "" : "s"}, ${num(r.volunteers)} volunteer${r.volunteers === 1 ? "" : "s"} ruled out</li>`).join("");
  return rows ? `<details class="as-why"><summary>Why pickups were ruled out</summary><ul class="small">${rows}</ul></details>` : "";
}

export function allocBody(a) {
  if (a.pending) return `<p class="muted small"><b>${safe(a.analysis.label)}.</b> ${safe(a.analysis.message || "")}</p>`;
  const stale = a.analysis && a.analysis.state !== "completed" ? ` · ${safe(a.analysis.label)}` : "";
  return `<h2 class="as-h">Allocation summary <span class="muted small">Revision ${num(a.revision)} · evaluated ${safe(when(a.evaluated_at))} IST${stale}${a.demo ? " · simulated data" : ""}</span></h2>
    ${tiles(a)}
    <p class="small as-explain"><b>Why the figures differ.</b> ${safe(a.difference.explanation)}</p>
    <p class="small ${a.primary === "geographic" ? "" : "warn-line"}">${safe(a.advice)}</p>
    ${reasons(a)}
    <p class="muted small as-foot">Routing: ${safe(a.provider.label || a.provider.name || "")}. Snapshot ${safe(a.snapshot)}. Derived and read-only: nothing here assigns, cancels or redirects anything.</p>`;
}

let retry = 0;
export async function mountAllocStrips(root = document) {
  const hosts = [...root.querySelectorAll("[data-alloc-strip]")];
  if (!hosts.length) return;
  try {
    const a = await load();
    for (const h of hosts) if (h.isConnected) h.innerHTML = allocBody(a);
    if (a.pending) retry = window.setTimeout(() => { cache = null; mountAllocStrips(root); }, 2500);
  } catch (e) {
    for (const h of hosts) if (h.isConnected) h.innerHTML = `<p class="muted small">The allocation summary is not available: ${safe(e.message || "error")}.</p>`;
  }
}

export const refreshAllocStrips = () => { cache = null; return mountAllocStrips(); };
