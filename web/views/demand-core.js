// Shared pieces of the Demand Management screens (Duty Officer only): one small data layer
// with stale-while-revalidate loading, filter bar and pager, status pills and one action
// dialog. Everything here is presentation: the server authorises and enforces every action,
// and the board stays the only ledger of confirmed demand.
import { $, safe, num, when, icon } from "../util.js";
import { officerGet, officerPost } from "../api.js";
import { toast } from "../portal/ui.js";

export const ORG = { government_shelter: "Government night shelter", ngo_shelter: "NGO-operated shelter", community_centre: "Community relief centre", other_authorised: "Other relief organisation" };
export const URG = { low: "Low", normal: "Normal", high: "High", critical: "Critical" };
export const STATUS = { pending: "Pending", under_verification: "Under verification", verified: "Verified", rejected: "Rejected", duplicate: "Duplicate", expired: "Expired" };
export const OPS = { verified: "Verified", partially_allocated: "Partially allocated", allocated: "Allocated", in_transit: "In transit", partially_fulfilled: "Partially fulfilled", fulfilled: "Fulfilled", expired: "Expired" };
export const SOURCE = { public_form: "Public form", shelter_link: "Shelter link", demo_seed: "Simulated (demonstration)" };
export const METHODS = { telephone: "Confirmed telephone communication", organisation: "Authorised organisation confirmation", field_visit: "Physical field verification", representative: "Official shelter representative confirmation" };
export const ASSIST = { blankets: "Blankets", shelter: "Shelter assistance", both: "Blankets and shelter", other: "Other (officer review)" };
export const LOC = { pavement: "Pavement or roadside", transport: "Bus stand, metro or railway", bridge: "Under a bridge or flyover", market: "Market or commercial area", park: "Park or open ground", building: "Outside a building", other: "Somewhere else" };
export const REPORT = { new: "New", reviewed: "Reviewed", follow_up: "Follow-up needed", dismissed: "Dismissed" };

// Only a Demand screen is redrawn when data arrives: other screens (and any form open on them) are left alone.
const HERE = /^#(demand|incoming|reports|queue|verified|demandmap|analytics)(\/|$)/;
const redraw = () => { if (HERE.test(location.hash)) window.dispatchEvent(new Event("warmlink-redraw")); };

// ------------------------------------------------------------------ data layer
export const DM = { slots: {}, filters: { requests: {}, reports: {} } };
const TTL = 20000;

/** Return the cached payload for `path` (or null while it loads). Refreshes quietly when stale. */
export function need(slot, path, force = false) {
  const s = (DM.slots[slot] ||= { status: "idle", data: null, path: "", at: 0, error: "" });
  const changed = s.path !== path;
  if (s.status !== "loading" && (force || changed || Date.now() - s.at > TTL)) {
    s.status = "loading";
    s.path = path;
    officerGet(path).then((d) => { s.data = d; s.status = "ok"; s.error = ""; s.at = Date.now(); })
      .catch((e) => { s.status = "error"; s.error = e.message; s.at = Date.now(); })
      .finally(() => { window.dispatchEvent(new Event("warmlink-demand")); redraw(); });
  }
  return changed && s.status === "loading" && !s.data ? null : s.data;
}
export const slot = (name) => DM.slots[name] || { status: "idle", data: null, error: "" };
export const invalidate = () => { for (const s of Object.values(DM.slots)) s.at = 0; };
export const summary = (force = false) => need("summary", "/api/demand/summary", force);
export const notes = () => slot("summary").data?.notifications || [];

export function qs(obj) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(obj)) if (v !== undefined && v !== null && v !== "" && v !== "all") p.set(k, v);
  const t = p.toString();
  return t ? `?${t}` : "";
}

/** Run a POST, toast the outcome, refresh everything. Returns the response or null. */
export async function post(path, body, done) {
  try {
    const r = await officerPost(path, body);
    if (done) toast(done);
    invalidate();
    summary(true);
    return r;
  } catch (e) {
    toast(e.message, true);
    throw e;
  }
}

// ------------------------------------------------------------------ pieces
export const pill = (status, label) => `<span class="stat-pill ${safe(status)}">${safe(label || STATUS[status] || OPS[status] || status)}</span>`;
export const urgencyPill = (u) => `<span class="stat-pill ${u === "critical" ? "critical" : u === "high" ? "high" : ""}">${u === "critical" || u === "high" ? "▲ " : ""}${safe(URG[u] || u)}</span>`;
export const opts = (map, sel = "", all = "") => (all ? `<option value="all">${all}</option>` : "") + Object.entries(map).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${safe(v)}</option>`).join("");

export function loading(text = "Loading…") { return `<div class="card"><div class="skeleton-block" aria-busy="true">${text}</div></div>`; }
export function failed(s, retry) {
  return `<div class="state-card state-error">${icon("alert")}<div><h3>Could not load this</h3><p class="muted">${safe(s.error)}</p><div class="controls"><button type="button" class="btn" data-dm-reload="${retry || ""}">Try again</button></div></div></div>`;
}
export const empty = (title, text, actions = "") => `<div class="state-card">${icon("info")}<div><h3>${title}</h3><p class="muted">${text}</p>${actions ? `<div class="controls">${actions}</div>` : ""}</div></div>`;

export function pager(d, key) {
  if (!d || d.pages <= 1) return d ? `<p class="muted small">${num(d.total)} result${d.total === 1 ? "" : "s"}</p>` : "";
  return `<div class="pager"><span class="muted small">${num(d.total)} results · page ${d.page} of ${d.pages}</span>
    <span class="controls"><button type="button" class="btn" data-dm-page="${key}:${d.page - 1}" ${d.page <= 1 ? "disabled" : ""}>Previous</button>
    <button type="button" class="btn" data-dm-page="${key}:${d.page + 1}" ${d.page >= d.pages ? "disabled" : ""}>Next</button></span></div>`;
}

export const sel = (name, label, map, value, all) => `<label>${label}<select id="f-${name}" data-dm-filter="${name}">${opts(map, value, all)}</select></label>`;

// ------------------------------------------------------------------ action dialog
let current = null;
/** Open the shared action dialog. `fields` is form HTML; `run(values)` performs the action. */
export function openAction({ title, hint = "", fields = "", attest = "", submit = "Confirm", run }) {
  current = { run };
  $("dmTitle").textContent = title;
  $("dmHint").textContent = hint;
  $("dmInputs").innerHTML = fields;
  $("dmAttestRow").hidden = !attest;
  $("dmAttest").textContent = attest;
  $("dmError").textContent = "";
  $("dmSave").textContent = submit;
  $("dmEntry").reset();
  const dlg = $("dmForm");
  dlg.showModal();
  dlg.querySelector("input:not([type=checkbox]):not([hidden]), select, textarea")?.focus();
}

export function initDemandDialog() {
  $("dmClose").innerHTML = icon("close");
  const close = () => { current = null; $("dmForm").close(); };
  $("dmClose").onclick = $("dmCancel").onclick = close;
  $("dmEntry").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!current) return;
    const f = $("dmEntry");
    if (!f.checkValidity()) { f.reportValidity(); return; }
    if (!$("dmAttestRow").hidden && !f.elements.attested.checked) { $("dmError").textContent = "Tick the confirmation to continue."; return; }
    const values = Object.fromEntries(new FormData(f));
    values.attested = !!f.elements.attested?.checked;
    $("dmSave").disabled = true;
    try {
      await current.run(values);
      close();
    } catch (err) {
      $("dmError").textContent = err.message || "The action was not accepted.";
    } finally {
      $("dmSave").disabled = false;
    }
  });
}

/** Common click handling for pagers, filters and retries; returns true when the click was handled. */
export function common(e, reload) {
  const pg = e.target.closest("[data-dm-page]");
  if (pg) {
    const [k, n] = pg.dataset.dmPage.split(":");
    DM.filters[k].page = Number(n);
    reload();
    return true;
  }
  if (e.target.closest("[data-dm-reload]")) { invalidate(); reload(true); return true; }
  return false;
}

let timer = 0;
export function filterInput(e, key, reload) {
  const f = e.target.dataset?.dmFilter;
  if (!f) return false;
  DM.filters[key][f] = e.target.value;
  DM.filters[key].page = 1;
  clearTimeout(timer);
  timer = setTimeout(reload, e.target.type === "search" ? 280 : 0);
  return true;
}

export const refresh = () => window.dispatchEvent(new Event("warmlink-redraw"));
export const dt = (iso) => (iso ? when(iso) : "—");
export const dueClass = (iso) => (iso && new Date(iso) - Date.now() < 24 * 3600 * 1000 ? "due-soon" : "");
export const fmt = (n) => (n === null || n === undefined ? "—" : num(n));
