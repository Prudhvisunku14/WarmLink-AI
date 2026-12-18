// Command forms for the operational board. One modal dialog (#edit) hosts every
// form. Each open form keeps the board revision it was built on and one request
// ID: a retry after a lost response reuses the ID, so the server applies it at
// most once; a stale revision keeps the entries and asks for a fresh review.
import { $, safe, icon, num, signed, when } from "./util.js";
import { S, settings, saveSettings, acceptBoard, announce, subscribe } from "./store.js";
import { sendCommand, newCommandId } from "./api.js";
import { validate, showErrors, istDate } from "./validate.js";
import { dateField, cityField, itemField, reasonField, by } from "./fields.js";
import { buildWorkflow, WORKFLOW_ACTIONS, REASON_HELP, TERMINAL } from "./workflows.js";

// A write whose reply never arrived is remembered for this tab only, so a
// refresh can ask the server whether it committed. It is never resubmitted.
const PENDING_KEY = "warmlink.pending.v1";
const PENDING_MAX_AGE = 6 * 3600 * 1000;
function rememberPending(entry) {
  try { sessionStorage.setItem(PENDING_KEY, JSON.stringify(entry)); } catch { /* storage blocked */ }
}
function forgetPending() {
  try { sessionStorage.removeItem(PENDING_KEY); } catch { /* storage blocked */ }
}
function readPending() {
  try {
    const p = JSON.parse(sessionStorage.getItem(PENDING_KEY) || "null");
    return p && Date.now() - p.at < PENDING_MAX_AGE ? p : null;
  } catch {
    return null;
  }
}

const ATTEST = {
  count: "I confirm the team has just physically counted these blankets at this location.",
  request: "The shelter confirmed this outstanding requirement directly with the team.",
  ride: "I checked the route, carrying capacity and timing with this volunteer.",
  reserve: "This volunteer has accepted this assignment. Reserve the blankets once.",
  withdraw: "The volunteer has withdrawn this route offer.",
  cancel: "The pickup did not happen. Release the reservation.",
  pick: "The volunteer has physically collected this load.",
  receive: "The shelter confirmed receipt of this entire load.",
  return: "The blankets are physically back at the collection centre. A new count is required.",
};
const TITLE = {
  reserve: "Reserve load",
  withdraw: "Withdraw route offer",
  cancel: "Cancel reservation",
  pick: "Confirm physical pickup",
  receive: "Confirm shelter receipt",
  return: "Confirm physical return",
};

let F = null; // the open form: { action, key, version, id, rev }
let hooks = { saved: () => {}, notice: () => {} };

// Active deliveries linked to a count or request: shown before a change that
// would leave them over-committed.
function linked(table, key) {
  return (S.board?.ops?.deliveries || []).filter((d) => !d.closed_record && d.state !== "open"
    && (table === "hubs" ? d.hub === key && d.custody === "reserved" : d.site === key && d.custody !== "returning"));
}

// ------------------------------------------------------------------ builders
function buildCount(key) {
  const h = key ? S.board.hubs[key] : null;
  $("editTitle").textContent = h ? `Recount ${h.name}` : "Register collection centre";
  return {
    hint: h
      ? "Count every usable blanket physically at the centre now, including reserved blankets not yet collected. Exclude loads already picked up. The new count replaces the previous balance."
      : "Register a collection centre by recording its first physical count. The centre name or code becomes its identifier.",
    html: `
      <label>Collection centre name or code<input name="name" maxlength="120" autocomplete="off" value="${safe(h?.name || "")}" ${h ? "readonly" : ""}></label>
      <p id="dupNote" class="inline-note" hidden></p>
      <label>Organisation <span class="muted small">(optional, only if authorised to name it)</span><input name="organisation" maxlength="80" autocomplete="off" value="${safe(h?.organisation || "")}"></label>
      <label>Collection area <span class="muted small">(optional)</span><input name="area" maxlength="80" autocomplete="off" value="${safe(h?.area || "")}"></label>
      ${cityField(h?.city)}
      ${itemField()}
      <label>Blankets physically on site<input name="quantity" type="number" inputmode="numeric" min="0" step="1"></label>
      <div id="preview" class="preview" aria-live="polite"></div>
      ${dateField("until", "Count valid until", "After this time the count is excluded from new allocations until it is recounted.")}
      ${h ? reasonField(false, "", "Reason for the change") : ""}`,
    spec: { name: ["place"], organisation: ["optionalPlace"], area: ["optionalPlace"], quantity: ["wholeNumber"], until: ["future"], reason: ["optionalReason"] },
    preview(form) {
      const q = form.elements.quantity.value;
      const dup = $("dupNote");
      if (!h) {
        const k = form.elements.name.value.trim().replace(/\s+/g, " ").toLocaleLowerCase();
        const existing = k && S.board.hubs[k];
        dup.hidden = !existing;
        if (existing) dup.innerHTML = `${icon("info")} <span><b>${safe(existing.name)}</b> is already registered. Saving records a recount that replaces its balance of ${num(existing.quantity)}.</span>`;
        return "";
      }
      const n = /^\d+$/.test(q) ? Number(q) : null;
      const lines = [`Previous count <b>${num(h.quantity)}</b> recorded ${when(h.reported)} by ${safe(h.by)}`, `Reserved here, not yet collected: <b>${num(h.committed)}</b>`];
      if (n !== null) lines.push(`Difference: <b>${signed(n - h.quantity)}</b>`);
      if (h.returned_pending) lines.push(`Returned, awaiting this recount: <b>${num(h.returned_pending)}</b>`);
      const hit = linked("hubs", key);
      const warn = n !== null && n < h.committed
        ? `<p class="warn-line">${icon("alert")} This is below the ${num(h.committed)} blankets reserved here. It will be saved and these reservations flagged for reconciliation: ${hit.map((d) => safe(d.id)).join(", ") || "none"}. New claims at this centre are blocked until reconciled. Nothing is cancelled automatically.</p>`
        : "";
      return `<p>${lines.join(" · ")}</p>${warn}`;
    },
    request(f) {
      return { name: f.name, organisation: f.organisation, area: f.area, city: f.city, quantity: Number(f.quantity), until: f.until, reason: f.reason?.trim() || undefined };
    },
  };
}

function shelterOptions(q) {
  const rows = S.pub?.shelters?.rows || [];
  const t = q.trim().toLowerCase();
  if (!t) return [];
  return rows.filter((r) => r.code.includes(t) || r.name.toLowerCase().includes(t)).slice(0, 8);
}

function buildRequest(key, preset = {}) {
  const s = key ? S.board.sites[key] : null;
  const publicList = Boolean(S.pub?.shelters?.rows?.length);
  $("editTitle").textContent = s ? `Update request · ${s.name}` : "Record shelter request";
  const ref = s?.ref?.code || preset.ref || "";
  const presetRow = ref ? (S.pub?.shelters?.rows || []).find((r) => r.code === ref) : null;
  const name = s?.name || presetRow?.name || "";
  const picker = s
    ? `<label>Shelter<input name="name" value="${safe(s.name)}" readonly></label>${ref ? `<p class="muted small">Official code NS ${safe(ref)} · DUSIB</p>` : ""}`
    : `${publicList ? `<div class="picker">
          <label>Find the shelter in the DUSIB public list<input id="pickQ" type="search" placeholder="Search by name or NS code" autocomplete="off" aria-controls="pickList" aria-describedby="pickCount"></label>
          <p id="pickCount" class="sr" aria-live="polite"></p>
          <ul id="pickList" class="pick-list"></ul>
        </div>
        <label class="tick inline"><input type="checkbox" id="manualName" ${publicList ? "" : "checked disabled"}><span>This shelter is not in the public list</span></label>` : `<p class="inline-note">${icon("info")} <span>The public shelter list is unavailable right now. Enter the name exactly as confirmed by the shelter.</span></p>`}
        <label>Shelter name<input name="name" maxlength="120" autocomplete="off" value="${safe(name)}" ${publicList ? "readonly" : ""}></label>
        <p id="refNote" class="muted small">${ref ? `Official code NS ${safe(ref)} · DUSIB` : publicList ? "Choose a shelter above." : ""}</p>`;
  return {
    hint: "Enter the quantity the shelter confirmed it still needs now, including committed loads that have not arrived. Exclude blankets already received. Attendance figures are never a request.",
    html: `${picker}<input type="hidden" name="ref" value="${safe(ref)}">
      ${cityField(s?.city)}
      ${itemField()}
      <label>Confirmed outstanding blankets<input name="quantity" type="number" inputmode="numeric" min="0" step="1"></label>
      <div id="preview" class="preview" aria-live="polite"></div>
      ${dateField("until", "Receive by", "After this deadline the request is excluded from new allocations until the shelter reconfirms it.")}
      ${s ? reasonField(false, "", "Reason for the change") : ""}`,
    spec: { name: ["place"], quantity: ["wholeNumber"], until: ["future"], reason: ["optionalReason"] },
    extra(form) {
      const manual = $("manualName");
      if (!s && publicList && !manual?.checked && !form.elements.ref.value) return { name: "Choose a shelter from the list, or tick “not in the public list”." };
      return {};
    },
    preview(form) {
      const code = form.elements.ref.value;
      const target = s || (code ? S.board.sites[`ns-${code}`] : S.board.sites[form.elements.name.value.trim().replace(/\s+/g, " ").toLocaleLowerCase()]);
      const q = form.elements.quantity.value;
      const n = /^\d+$/.test(q) ? Number(q) : null;
      if (!target) return "";
      const head = s ? "" : `<p>${icon("info")} This shelter already has a request. Saving updates it.</p>`;
      const lines = `<p>Current request <b>${num(target.quantity)}</b> confirmed ${when(target.reported)} · committed (reserved or moving) <b>${num(target.committed)}</b></p>`;
      const tkey = s ? key : Object.keys(S.board.sites).find((k) => S.board.sites[k] === target);
      const hit = linked("sites", tkey);
      const before = hit.filter((d) => d.custody === "reserved"), after = hit.filter((d) => d.custody === "moving");
      const warn = n !== null && n < target.committed
        ? `<div class="warn-line">${icon("alert")} <div><p>This is ${num(target.committed - n)} below the ${num(target.committed)} blankets already committed. Saving flags these deliveries for reconciliation; nothing is cancelled or moved automatically:</p>
            <ul class="plain-list">${before.map((d) => `<li>${safe(d.id)} · ${num(d.qty)} reserved, not collected → a coordinator can reduce or cancel it</li>`).join("")}${after.map((d) => `<li>${safe(d.id)} · ${num(d.remaining)} already with volunteer ${safe(d.driver)} → stays in custody; record a partial receipt, redirect or return</li>`).join("")}</ul></div></div>`
        : "";
      return head + lines + warn;
    },
    request(f) {
      return { name: f.name, ref: f.ref || undefined, city: f.city, quantity: Number(f.quantity), until: f.until, reason: f.reason?.trim() || undefined };
    },
  };
}

function buildRide(key) {
  const b = S.board;
  const t = key ? b.rides[key] : null;
  $("editTitle").textContent = t ? `Update route · ${t.id || key}` : "Confirm volunteer route";
  const hubOpts = Object.entries(b.hubs).map(([k, h]) => `<option value="${safe(k)}" ${t?.hub === k ? "selected" : ""} ${h.issue ? "disabled" : ""}>${safe(h.name)} · ${h.issue ? safe(h.issue) : num(h.free) + " available"}</option>`).join("");
  const siteOpts = Object.entries(b.sites).map(([k, s]) => `<option value="${safe(k)}" ${t?.site === k ? "selected" : ""} ${s.issue ? "disabled" : ""}>${safe(s.name)} · ${s.issue ? safe(s.issue) : num(s.free) + " open"}</option>`).join("");
  return {
    hint: "Record the volunteer's confirmed availability. One active route per volunteer code; re-entering a code updates that offer. Use a volunteer code, never a name or phone number.",
    html: `
      <label>Volunteer code<input name="driver" maxlength="50" autocomplete="off" value="${safe(key || S.watch || "")}" ${t ? "readonly" : ""}></label>
      ${cityField(t?.city)}
      <label>Collection point (pickup)<select name="hub"><option value="">Choose a collection centre</option>${hubOpts}</select></label>
      <label>Destination shelter<select name="site"><option value="">Choose a shelter request</option>${siteOpts}</select></label>
      ${itemField()}
      <label>Carrying capacity (blankets)<input name="quantity" type="number" inputmode="numeric" min="1" step="1" value="${t ? t.quantity : ""}"></label>
      ${dateField("depart", "Confirmed departure")}
      ${dateField("arrival", "Expected arrival")}
      <div id="preview" class="preview" aria-live="polite"></div>`,
    spec: { driver: ["code"], hub: ["required"], site: ["required"], quantity: ["positive"], depart: ["future"], arrival: ["future"] },
    extra(form, errors) {
      const out = {};
      const d = form.elements.depart.value, a = form.elements.arrival.value;
      if (d && a && !errors.arrival && istDate(a) <= istDate(d)) out.arrival = "Arrival must follow departure.";
      const h = b.hubs[form.elements.hub.value], s = b.sites[form.elements.site.value];
      if (h && d && !errors.depart && istDate(d) > new Date(h.until)) out.depart = `Departure must be before this centre's count expires (${when(h.until)}).`;
      if (s && a && !out.arrival && !errors.arrival && istDate(a) > new Date(s.until)) out.arrival = `Arrival must be before the shelter's receive-by time (${when(s.until)}).`;
      const driver = form.elements.driver.value.trim().toLocaleLowerCase();
      if (!t && driver && b.trips[driver]) out.driver = "This volunteer already has an active delivery. Finish or cancel it first.";
      return out;
    },
    preview(form) {
      const h = b.hubs[form.elements.hub.value], s = b.sites[form.elements.site.value];
      if (!h || !s) return "";
      return `<p>${safe(h.name)} has <b>${num(h.free)}</b> available · ${safe(s.name)} has <b>${num(s.free)}</b> unassigned. The planner suggests a load after saving; nothing is reserved until the volunteer accepts.</p>`;
    },
    request(f) {
      return { driver: f.driver, city: f.city, hub: f.hub, site: f.site, quantity: Number(f.quantity), depart: f.depart, arrival: f.arrival };
    },
  };
}

function buildLifecycle(action, key) {
  const b = S.board;
  const t = action === "reserve" || action === "withdraw" ? b.rides[key] : b.trips[key];
  if (!t) return null;
  $("editTitle").textContent = TITLE[action];
  const from = b.hubs[t.hub]?.name || t.hub, to = b.sites[t.site]?.name || t.site;
  const amount = action === "reserve" ? t.load : action === "withdraw" ? t.quantity : t.qty;
  const note = {
    reserve: `Reserves ${num(t.load)} blankets at ${safe(from)}. Available stock there falls by the same amount until pickup or cancellation.`,
    withdraw: "Removes this route offer. Nothing has been reserved on it.",
    cancel: "Releases the reserved blankets back to the centre's available balance.",
    pick: "Reduces the centre's on-hand balance and its reservation. The load cannot be allocated again while in transit.",
    receive: "Reduces the shelter's outstanding request by the delivered quantity and closes the delivery.",
    return: "Closes the delivery as returned. The centre is flagged for a fresh physical count before it can supply new loads.",
  }[action];
  return {
    hint: note,
    html: `<dl class="summary">
        <div><dt>${action === "reserve" || action === "withdraw" ? "Route" : "Delivery"}</dt><dd>${safe(t.id || key)}</dd></div>
        <div><dt>Volunteer</dt><dd>${safe(key)}</dd></div>
        <div><dt>From</dt><dd>${safe(from)}</dd></div>
        <div><dt>To</dt><dd>${safe(to)}</dd></div>
        <div><dt>${action === "withdraw" ? "Capacity" : "Blankets"}</dt><dd>${num(amount)}</dd></div>
        <div><dt>Window</dt><dd>${when(t.depart)} → ${when(t.arrival)}</dd></div>
      </dl>`,
    spec: {},
    request() {
      return action === "reserve" ? { driver: key, quantity: t.load } : { driver: key };
    },
  };
}

// ------------------------------------------------------------------ open
export function openForm(action, key = "", preset = {}) {
  if (!S.board || S.boardStatus !== "ok") return false;
  if ($("detail").open) $("detail").close();
  const form = $("entry");
  form.reset();
  form.querySelectorAll(".field-error").forEach((e) => e.remove());
  $("formError").innerHTML = "";
  let spec;
  if (action === "count") spec = buildCount(key);
  else if (action === "request") spec = buildRequest(key, preset);
  else if (action === "ride") {
    if (!Object.keys(S.board.hubs).length || !Object.keys(S.board.sites).length) {
      $("editTitle").textContent = "Confirm volunteer route";
      spec = {
        blocked: true,
        hint: "A route connects a collection centre with a confirmed count to a shelter with a confirmed request. Record both first.",
        html: `<div class="controls">${!Object.keys(S.board.hubs).length ? '<a class="btn" href="#collection" data-close-form>Register a collection point</a>' : ""}${!Object.keys(S.board.sites).length ? '<a class="btn" href="#requests" data-close-form>Open Shelter Requests</a>' : ""}</div>`,
      };
    } else spec = buildRide(key);
  } else if (WORKFLOW_ACTIONS.has(action)) {
    spec = buildWorkflow(action, key, preset);
    if (spec) $("editTitle").textContent = spec.title;
  } else if (ATTEST[action]) spec = buildLifecycle(action, key);
  if (!spec) return false;
  F = { action, key, version: S.board.version, id: newCommandId(), spec, rev: spec.rev?.value };
  $("formHint").textContent = spec.hint || "";
  $("inputs").innerHTML = spec.html;
  $("common").hidden = Boolean(spec.blocked);
  $("save").hidden = Boolean(spec.blocked);
  $("attest").textContent = spec.attest || ATTEST[action];
  form.elements.by.value = by();
  form.elements.by.readOnly = true;
  revNote();
  paintPreview();
  $("edit").showModal();
  const first = form.querySelector("input:not([readonly]):not([type=hidden]):not([type=checkbox]), select");
  first?.focus();
  return true;
}

function paintPreview() {
  const p = $("preview");
  if (p && F?.spec?.preview) p.innerHTML = F.spec.preview($("entry")) || "";
}

function revNote(extra = "") {
  if (!F) return;
  const rec = F.spec.rev ? ` · ${F.spec.rev.field === "pickup_rev" ? "pickup" : "delivery"} revision ${F.rev}` : "";
  $("revNote").textContent = `Built on board revision ${F.version}${rec}.${extra ? " " + extra : ""}`;
}

// ------------------------------------------------------------------ submit
async function submit(e) {
  e.preventDefault();
  if (!F || F.spec.blocked || F.sending) return; // one request in flight per form
  const form = $("entry");
  const errors = validate(form, { ...F.spec.spec, by: ["code"], confirmed: ["ticked"] }, (f, errs) => (F.spec.extra ? F.spec.extra(f, errs) : {}));
  $("formError").innerHTML = "";
  if (!showErrors(form, errors)) return;
  const fields = Object.fromEntries(new FormData(form));
  const cmd = {
    action: F.action,
    version: F.version,
    id: F.id,
    by: fields.by.trim(),
    confirmed: true,
    item: "blankets",
    city: fields.city || settings.city,
    ...F.spec.request(fields),
  };
  if (F.spec.rev) cmd[F.spec.rev.field] = F.rev;
  Object.keys(cmd).forEach((k) => cmd[k] === undefined && delete cmd[k]);
  const sent = F;
  sent.sending = true;
  setBusy(true);
  rememberPending({ id: cmd.id, action: cmd.action, title: $("editTitle").textContent, at: Date.now() });
  try {
    const { status, data } = await sendCommand(cmd);
    forgetPending();
    if (status === 200) {
      acceptBoard(data);
      announce(data.state.version);
      F = null;
      $("edit").close();
      hooks.saved(data.message, false);
      return;
    }
    rejected(data, form);
  } catch (err) {
    // Network failure or lost response: keep the same request ID so a retry is
    // applied at most once. Nothing is resubmitted without the user.
    $("formError").innerHTML = `<p><b>${safe(err.message)}</b></p><p>Select Confirm again to retry safely: this form reuses the same request ID, so the server applies it at most once.</p>`;
  } finally {
    sent.sending = false;
    setBusy(false);
    // A server-side message sits near the buttons; bring it into view on long forms.
    if ($("edit").open && $("formError").innerHTML) $("formError").scrollIntoView({ block: "nearest" });
  }
}

// A 400 or 409 reply: the board in the reply is the latest. Keep the user's
// entries, explain the reason in plain words and say what to do next.
function rejected(data, form) {
  const reason = data.reason || "";
  const latest = data.state?.version;
  if (data.state) acceptBoard(data);
  const help = REASON_HELP[reason] || "";
  if (TERMINAL.has(reason)) {
    F.blockedSave = true;
    $("formError").innerHTML = `<p><b>${safe(data.message)}</b></p>${help && help !== data.message ? `<p>${safe(help)}</p>` : ""}
      <p><button type="button" class="btn" data-close-form>Close and show the latest board</button></p>`;
    return;
  }
  const was = F.version, wasRev = F.rev;
  const moved = latest !== undefined && latest !== F.version;
  if (moved) F.version = latest;
  if (F.spec.rev && data.state) {
    const now = F.spec.rev.get(data.state);
    if (now === undefined) {
      F.blockedSave = true;
      $("formError").innerHTML = `<p><b>${safe(data.message)}</b></p><p>This record is no longer active. Close the form and review the latest board.</p>`;
      return;
    }
    F.rev = now;
  }
  const stale = moved || F.rev !== wasRev || ["stale_revision", "pickup_changed", "delivery_changed"].includes(reason);
  if (stale) {
    form.elements.confirmed.checked = false;
    revNote();
    const gone = ATTEST[F.action] && !WORKFLOW_ACTIONS.has(F.action) && !["count", "request", "ride"].includes(F.action)
      && !(F.action === "reserve" || F.action === "withdraw" ? data.state.rides[F.key] : data.state.trips[F.key]);
    if (gone) F.blockedSave = true;
    $("formError").innerHTML = `<p><b>${safe(help || "The board changed while this form was open.")}</b> ${moved ? `(board revision ${was} → ${latest})` : ""}</p>
      <p>${safe(data.message)}</p>
      <p>${gone ? "This record is no longer in the state this form expects. Close the form and review the latest board."
        : "Your entries are kept. Review the updated figures, tick the confirmation again and select Confirm."}</p>`;
    paintPreview();
    return;
  }
  $("formError").innerHTML = `<p><b>${safe(data.message || "The server rejected this entry.")}</b></p>${help ? `<p>${safe(help)}</p>` : ""}`;
}

// After a refresh or reconnect: did a write whose reply was lost commit?
// Asks the server with a read-only status command. Never resubmits.
export async function checkPending() {
  const p = readPending();
  if (!p || $("edit").open || S.boardStatus !== "ok") return;
  try {
    const { status, data } = await sendCommand({ action: "status", id: newCommandId(), version: S.board.version, request: p.id });
    if (status !== 200) return;
    forgetPending();
    acceptBoard(data);
    const at = new Date(p.at).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" });
    if (data.reason === "committed") hooks.saved(`Your “${p.title}” from ${at} was saved before the connection dropped. ${data.message}`);
    else hooks.notice(`Your “${p.title}” from ${at} did not reach the board. It was not resubmitted: open the form again if it is still needed.`);
  } catch {
    /* still offline: try again on the next reconnect */
  }
}

function setBusy(on) {
  $("save").textContent = on ? "Saving…" : "Confirm";
  $("cancelForm").disabled = on;
  $("closeForm").disabled = on;
  $("save").disabled = on || Boolean(F?.blockedSave);
}

// ------------------------------------------------------------------ picker
function pickerInput(q) {
  const list = $("pickList");
  if (!list) return;
  const found = shelterOptions(q);
  list.innerHTML = found
    .map((r) => {
      const has = S.board.sites[`ns-${r.code}`];
      return `<li><button type="button" data-pick="${safe(r.code)}"><b>${safe(r.name)}</b><small>NS ${safe(r.code)} · ${safe(r.type || "Type not listed")}${has ? " · has a request" : ""}</small></button></li>`;
    })
    .join("");
  $("pickCount").textContent = q.trim() ? `${found.length} shelters found` : "";
}

function pick(code) {
  const r = (S.pub?.shelters?.rows || []).find((x) => x.code === code);
  if (!r) return;
  const form = $("entry");
  form.elements.name.value = r.name;
  form.elements.ref.value = r.code;
  $("refNote").textContent = `Official code NS ${r.code} · DUSIB`;
  $("pickList").innerHTML = "";
  $("pickQ").value = "";
  $("manualName").checked = false;
  form.elements.name.readOnly = true;
  paintPreview();
  form.elements.quantity.focus();
}

export function initForms(opts) {
  hooks = { ...hooks, ...opts };
  const form = $("entry");
  form.addEventListener("submit", submit);
  form.addEventListener("input", (e) => {
    if (e.target.id === "pickQ") return pickerInput(e.target.value);
    paintPreview();
  });
  form.addEventListener("change", (e) => {
    if (e.target.id === "manualName") {
      const manual = e.target.checked;
      form.elements.name.readOnly = !manual;
      form.elements.ref.value = "";
      if (manual) {
        form.elements.name.value = "";
        form.elements.name.focus();
      }
      $("refNote").textContent = manual ? "No official code. The name you enter becomes the identifier." : "Choose a shelter above.";
    }
    paintPreview();
  });
  form.addEventListener("click", (e) => {
    const b = e.target.closest("[data-pick]");
    if (b) pick(b.dataset.pick);
    if (e.target.closest("[data-close-form]")) $("edit").close();
    const sw = e.target.closest("[data-switch]");
    if (sw && F) {
      const key = F.key;
      $("edit").close();
      openForm(sw.dataset.switch, key);
    }
  });
  // Another tab saved a newer revision while this form is open: say so now,
  // without touching the entries. The server still decides on submit.
  subscribe((what, version) => {
    if (what === "remote" && F && version > F.version) revNote(`Another tab has since saved revision ${version}; you will be asked to review if it affects this form.`);
  });
  form.addEventListener("keydown", (e) => {
    if (e.target.id === "pickQ" && e.key === "ArrowDown") {
      $("pickList")?.querySelector("button")?.focus();
      e.preventDefault();
    }
    if (e.target.closest?.("#pickList") && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      const btns = [...$("pickList").querySelectorAll("button")];
      const i = btns.indexOf(e.target.closest("button"));
      const next = e.key === "ArrowDown" ? btns[i + 1] : i ? btns[i - 1] : $("pickQ");
      next?.focus();
      e.preventDefault();
    }
  });
  $("cancelForm").onclick = () => $("edit").close();
  $("closeForm").onclick = () => $("edit").close();
  $("edit").addEventListener("cancel", (e) => {
    if ($("save").textContent === "Saving…") e.preventDefault();
  });
  $("edit").addEventListener("close", () => {
    if (F?.sending) return; // a reply is still due; the form object stays until it lands
    F = null;
    $("save").disabled = false;
    $("save").textContent = "Confirm";
    $("cancelForm").disabled = false;
    $("closeForm").disabled = false;
    hooks.closed?.();
    // A form closed after a lost reply: ask (read-only) whether it committed.
    setTimeout(checkPending, 0);
  });
}
