// Supplier dashboard. The board here is the supplier view built by the server: it
// holds only this organisation's collection points, pickups, handovers and history.
// Nothing on this page decides what the account may do; the server checks every
// command against the signed-in account and the collection points it owns.
import { safe, num, when, icon } from "../util.js";
import { emptyState, skeleton, boardError, sectionHead, tile, recordBadge, origin } from "../components.js";
import { S } from "../store.js";
import { A, updateProfile } from "../auth.js";
import { openCommandForm, openCodeForm, field, dateTimeField, tableOf, stateTag, toast } from "./ui.js";
import { officerGet as getJson } from "../api.js";
import { passwordCard, passwordSubmit } from "../views/settings.js";
import { orgLabel } from "../views/approvals.js";
import { locationPanel, mountLocationPanel } from "./location.js";

export const NAV = [
  { route: "dashboard", label: "Dashboard", icon: "command" },
  { route: "organisation", label: "My Organisation", icon: "collection" },
  { route: "inventory", label: "My Inventory", icon: "inventory" },
  { route: "add-stock", label: "Add Blanket Stock", icon: "plus" },
  { route: "pickups", label: "Pickup Requests", icon: "requests" },
  { route: "collections", label: "Scheduled Collections", icon: "clock" },
  { route: "handover", label: "Handover Confirmation", icon: "check", count: "handovers" },
  { route: "history", label: "Donation History", icon: "activity" },
  { route: "notifications", label: "Notifications", icon: "bell", count: "notes" },
  { route: "profile", label: "Profile", icon: "settings" },
];
export const HOME = "dashboard";
export const COUNTS = () => ({ handovers: S.board?.totals?.handovers_due || 0, notes: (S.board?.notifications || []).length });

const gate = () => (!S.board ? (S.boardStatus === "loading" ? skeleton(4, 4) : boardError(S.boardError)) : "");
const hubs = () => Object.values(S.board?.hubs || {});
const hubStatus = (h) => (h.recount ? "recount" : h.issue ? (/below/i.test(h.issue) ? "reconcile" : "expired") : "current");
// Loads waiting for collection, one entry for each handover: a multi-stop trip is handed over once, however many shelters it serves.
const dueUnits = () => {
  const out = [], seen = new Set();
  for (const d of S.board.deliveries.filter((x) => x.state === "reserved")) {
    if (!d.journey) { out.push({ single: d }); continue; }
    if (seen.has(d.journey)) continue;
    seen.add(d.journey);
    const loads = S.board.deliveries.filter((x) => x.journey === d.journey && x.state === "reserved").sort((a, b) => (a.seq || 0) - (b.seq || 0));
    out.push({ trip: d.journey, loads, qty: loads.reduce((n, x) => n + x.qty, 0), volunteer: d.volunteer });
  }
  return out;
};
const unknown = (n, text = "Not counted yet") => (n === null || n === undefined ? `<span class="unknown">${text}</span>` : num(n));

// ------------------------------------------------------------------ dashboard
const metric = (ico, label, value, sub, go, tone = "") => `<a class="metric ${tone}" href="#${go}"><span class="metric-ico">${icon(ico)}</span><span class="metric-body"><span class="metric-label">${label}</span><span class="metric-value">${value}</span><span class="metric-sub">${sub}</span></span></a>`;

const dashboard = {
  meta: { title: "Dashboard", sub: "Your stock, collections and handovers." },
  render() {
    const g = gate(); if (g) return g;
    const t = S.board.totals, o = S.board.organisation;
    const list = hubs();
    const none = !list.length;
    const upcoming = S.board.pickups.filter((p) => ["open", "reserved"].includes(p.status)).length;
    const due = dueUnits();
    const first = due[0] && (due[0].single || due[0]);
    const status = A.account?.status === "active" ? `<span class="badge sev-ok"><span aria-hidden="true">✓</span> Approved</span>` : `<span class="badge sev-warning">${safe(A.account?.status || "")}</span>`;
    const recount = list.length === 1 ? `<button type="button" class="btn" data-p="count" data-key="${safe(list[0].key)}">Update physical count</button>` : `<a class="btn" href="#inventory">Update physical count</a>`;
    const dueBanner = due.length ? `<section class="priority" aria-label="Handover due"><span class="priority-ico">${icon("alert")}</span><div><b>${due.length} handover${due.length === 1 ? "" : "s"} due</b><span class="muted small">${safe(first.volunteer)} is due to collect ${num(first.qty)} blankets${due[0].trip ? ` in ${due[0].loads.length} loads for ${due[0].loads.length} shelters` : ""}${due.length > 1 ? ` and ${due.length - 1} more handover${due.length > 2 ? "s" : ""}` : ""}. Confirm once they leave with the load.</span></div><a class="btn primary" href="#handover">Confirm handover</a></section>` : "";
    const log = S.board.log.slice(0, 5).map((x) => `<li><span>${safe(x.note)}</span><span class="muted small">${when(x.time)}</span></li>`).join("");
    return `<section class="hero-card"><div class="hero-card-main"><p class="eyebrow dark">${safe(o.name)} ${status}</p><h2>${none ? "Start by adding your blanket stock" : "Your blanket stock"}</h2>
        <p class="muted">${none ? "Nothing is shown until you record a physically verified count." : `${num(list.length)} collection point${list.length === 1 ? "" : "s"} registered to your organisation.`}</p></div>
      <div class="hero-card-act"><button type="button" class="btn primary big" data-p="count">${icon("plus")} Add Blanket Stock</button></div></section>
    ${dueBanner}
    <div class="metrics">
      ${metric("inventory", "Blankets on hand", unknown(t.on_hand), "From your latest physical counts", "inventory")}
      ${metric("check", "Available", unknown(t.available), "On hand minus reserved", "inventory")}
      ${metric("collection", "Reserved", unknown(t.reserved), "Waiting for a volunteer", "collections")}
      ${metric("clock", "Upcoming collections", num(upcoming), "Open or reserved pickups", "pickups")}
      ${metric("deliveries", "Pending handovers", num(t.handovers_due), t.handovers_due ? "Confirm when collected" : "Nothing waiting", "handover", t.handovers_due ? "tone-warn" : "")}
      ${metric("activity", "Completed donations", num(t.donated_qty), "Blankets confirmed by shelters", "history")}
    </div>
    <section class="card">${sectionHead("Quick actions")}<div class="controls">
      <button type="button" class="btn" data-p="count">${icon("plus")} Add stock</button>${none ? "" : recount}
      <a class="btn" href="#pickups">View pickup requests</a><a class="btn" href="#handover">Confirm handover</a><a class="btn" href="#history">View donation history</a></div></section>
    <section class="card">${sectionHead("Recent activity", "Recorded events on your collection points.")}
      ${log ? `<ul class="plain-list">${log}</ul>` : emptyState("No activity yet", "Add blanket stock to record your first count.", `<button type="button" class="btn primary" data-p="count">${icon("plus")} Add blanket stock</button>`)}</section>
    ${S.board.notifications.length ? `<section class="card">${sectionHead("Needs your attention")}<ul class="plain-list">${S.board.notifications.slice(0, 3).map(noteItem).join("")}</ul><a class="btn" href="#notifications">All notifications</a></section>` : ""}`;
  },
};

const noteItem = (n) => `<li class="note-${safe(n.severity)}"><span class="badge ${n.severity === "warning" ? "sev-warning" : "sev-info"}"><span aria-hidden="true">${n.severity === "warning" ? "◆" : "●"}</span> ${n.severity === "warning" ? "Needs attention" : "Update"}</span> <b>${safe(n.title)}</b><span class="muted small">${safe(n.detail)}</span></li>`;

// ------------------------------------------------------------------ organisation + profile
const orgFields = () => {
  const o = S.board?.organisation || {};
  const types = ["ngo", "company", "community_group", "religious_body", "school_or_college", "individual", "other"];
  return `<form id="orgForm" class="card settings" novalidate>
    ${sectionHead("Collection details", "Shown to Duty Officers. Volunteers see only the general area until they claim a pickup.")}
    <label>Organisation type<select name="org_type">${types.map((t) => `<option value="${t}" ${t === o.org_type ? "selected" : ""}>${safe(orgLabel(t))}</option>`).join("")}</select></label>
    <label>Collection area<input name="collection_area" maxlength="80" autocomplete="off" value="${safe(o.collection_area || "")}" required></label>
    <label>Collection availability <span class="muted small">(optional, for example “Weekdays 10:00–18:00”)</span><input name="collection_window" maxlength="80" autocomplete="off" value="${safe(o.collection_window || "")}"></label>
    <div id="orgMsg" role="alert" class="inline-ok"></div>
    <div class="controls"><button type="submit" class="btn primary">Save details</button></div>
  </form>`;
};

const organisation = {
  meta: { title: "My Organisation", sub: "Who you are registered as, and when you can hand blankets over." },
  render() {
    const g = gate(); if (g) return g;
    const o = S.board.organisation;
    return `<section class="card">${sectionHead("Organisation", "Approved by a Duty Officer. To change the name or code, ask a Duty Officer.")}
      <dl class="kv"><div><dt>Name</dt><dd>${safe(o.name)}</dd></div><div><dt>Organisation code</dt><dd>${safe(o.code)}</dd></div>
      <div><dt>Type</dt><dd>${safe(orgLabel(o.org_type))}</dd></div><div><dt>Collection area</dt><dd>${safe(o.collection_area || "—")}</dd></div>
      <div><dt>Collection availability</dt><dd>${safe(o.collection_window || "Not specified")}</dd></div>
      <div><dt>Collection points</dt><dd>${num(hubs().length)}</dd></div></dl></section>${orgFields()}${locationPanel("supplier")}`;
  },
  mount: mountLocationPanel,
  async submit(e) {
    if (e.target.id !== "orgForm") return false;
    const v = Object.fromEntries(new FormData(e.target));
    const r = await updateProfile({ org_type: v.org_type, collection_area: v.collection_area, collection_window: v.collection_window });
    if (r.status === 200) { toast("Details saved."); window.dispatchEvent(new Event("warmlink-refresh")); }
    else { const m = document.getElementById("orgMsg"); m.className = "inline-err"; m.textContent = r.data.error || "Not saved."; }
    return false;
  },
};

// ------------------------------------------------------------------ inventory
function countForm(key = "") {
  const h = key ? S.board.hubs[key] : null;
  openCommandForm({
    title: h ? `Recount ${h.name}` : "Add blanket stock",
    hint: h ? "Count every usable blanket physically at this point now, including those reserved but not yet collected. The new count replaces the previous one."
            : "Record a physical count at one of your collection points. The name becomes the point's identifier. You will own it, and only you and Duty Officers can see its stock.",
    fields: `${field("name", "Collection point name or code", `maxlength="120" autocomplete="off" required ${h ? "readonly" : ""} value="${safe(h?.name || "")}"`)}
      ${field("area", "Collection area <span class=\"muted small\">(optional)</span>", `maxlength="80" autocomplete="off" value="${safe(h?.area || S.board.organisation.collection_area || "")}"`)}
      ${field("quantity", "Blankets physically on site", 'type="number" inputmode="numeric" min="0" step="1" required')}
      ${dateTimeField("until", "Count valid until", "After this time the count is excluded from planning until you recount.", 72)}
      ${h ? field("reason", "Reason for the change <span class=\"muted small\">(optional)</span>", 'maxlength="120" autocomplete="off"') : ""}`,
    attest: "I physically counted these blankets at this location just now.",
    build: (f) => {
      const q = Number(f.quantity);
      if (!Number.isInteger(q) || q < 0) return { error: "Enter a whole number of blankets, zero or more." };
      return { action: "count", name: f.name.trim(), area: (f.area || "").trim(), quantity: q, until: f.until, ...(f.reason?.trim() ? { reason: f.reason.trim() } : {}) };
    },
  });
}

const inventory = {
  meta: { title: "My Inventory", sub: "Blankets you have physically counted at your collection points." },
  render() {
    const g = gate(); if (g) return g;
    const rows = hubs().map((h) => `<tr class="${hubStatus(h) !== "current" ? "row-attn" : ""}"><th scope="row"><span class="cell-name">${safe(h.name)}</span><span class="muted small">${safe(h.area || "Area not given")}</span></th>
      <td>${recordBadge(hubStatus(h))}</td><td class="num">${num(h.quantity)}</td><td class="num">${num(h.committed)}</td><td class="num">${h.free === null ? '<span class="unknown">Excluded</span>' : num(h.free)}</td>
      <td class="hide-md">${when(h.until)}</td><td><button type="button" class="btn" data-p="count" data-key="${safe(h.key)}">Recount</button></td></tr>`);
    return `<section class="card">${sectionHead("Collection points", "Counts are physically verified by you. An expired count is excluded from planning until you recount.", `${origin("team")}<button type="button" class="btn primary" data-p="count">${icon("plus")} Add blanket stock</button>`)}
      ${tableOf(["Collection point", "Status", "<span class=\"num\">On hand</span>", "<span class=\"num\">Reserved</span>", "<span class=\"num\">Available</span>", "<span class=\"hide-md\">Valid until</span>", "<span class=\"sr\">Action</span>"], rows,
        emptyState("No collection points yet", "You have not recorded any stock. Use Add blanket stock after counting blankets physically."))}</section>`;
  },
  click: (e) => pClick(e),
};

const addStock = {
  meta: { title: "Add Blanket Stock", sub: "Record a physical count. Only counts you have verified are ever shown." },
  render() {
    const g = gate(); if (g) return g;
    return `<section class="card">${sectionHead("Record a physical count", "")}
      <ol class="steps"><li>Count the usable blankets at the collection point.</li><li>Enter the number and how long the count stays valid.</li><li>Confirm the count. A Duty Officer sees it in planning straight away.</li></ol>
      <div class="controls"><button type="button" class="btn primary" data-p="count">${icon("plus")} Add blanket stock</button></div>
      ${hubs().length ? `<p class="muted small">To update a point you already have, use Recount in <a href="#inventory">My Inventory</a>.</p>` : ""}</section>`;
  },
  click: (e) => pClick(e),
};

// ------------------------------------------------------------------ pickups, collections, handover
const PICK = { open: "open", reserved: "reserved", collected: "collected", closed: "closed", cancelled: "cancelled", expired: "expired", lapsed: "lapsed" };

const pickups = {
  meta: { title: "Pickup Requests", sub: "Pickups a Duty Officer has posted from your collection points." },
  render() {
    const g = gate(); if (g) return g;
    const rows = S.board.pickups.filter((p) => ["open", "reserved"].includes(p.status)).map((p) => `<tr><th scope="row"><span class="cell-name">${safe(p.id)}</span><span class="muted small">${safe(p.hub_name)} → ${safe(p.site_name)}</span></th>
      <td class="num">${num(p.quantity)}</td><td>${when(p.pickup_by)}</td><td class="hide-sm">${when(p.deliver_by)}</td><td>${stateTag(p.display)}</td><td class="hide-sm">${p.volunteer ? safe(p.volunteer) : "—"}</td></tr>`);
    return `<section class="card">${sectionHead("Open and reserved pickups", "Volunteers claim an open pickup; only one can. You will be asked to confirm the handover once it is collected.")}
      ${tableOf(["Pickup", "<span class=\"num\">Blankets</span>", "Collect by", "<span class=\"hide-sm\">Deliver by</span>", "Status", "<span class=\"hide-sm\">Volunteer</span>"], rows,
        emptyState("No pickup requests", "A pickup appears here when a Duty Officer plans a collection from one of your collection points."))}</section>`;
  },
};

const collections = {
  meta: { title: "Scheduled Collections", sub: "Loads reserved by a volunteer, collected, or on the way back." },
  render() {
    const g = gate(); if (g) return g;
    const rows = S.board.deliveries.map((d) => `<tr><th scope="row"><span class="cell-name">${safe(d.id || "—")}</span><span class="muted small">${safe(d.hub_name)} → ${safe(d.site_name)}${d.journey ? ` · stop ${num(d.seq)} of trip ${safe(d.journey)}` : ""}</span></th>
      <td>${safe(d.volunteer)}</td><td class="num">${num(d.qty)}</td><td>${d.state === "reserved" ? "Collect by " + when(d.expires || d.depart) : d.picked ? "Collected " + when(d.picked) : "—"}</td><td>${stateTag(d.state)}</td></tr>`);
    return `<section class="card">${sectionHead("Collections in progress", "A reserved load is waiting for the volunteer. Volunteers are identified by code only.", `<a class="btn" href="#handover">Handover Confirmation</a>`)}
      ${tableOf(["Delivery", "Volunteer", "<span class=\"num\">Blankets</span>", "When", "Status"], rows, emptyState("No collections scheduled", "Nothing is reserved against your stock right now."))}</section>`;
  },
};

// Handover and return are confirmed with the volunteer's one-time code (shown on the volunteer's own screen), so they cannot be confirmed from a distance.
const VS = { data: null, at: 0, pending: false };
function verifyUnits() {
  if (!VS.pending && Date.now() - VS.at > 15000) {
    VS.pending = true;
    getJson("/api/verify/supplier").then((d) => { VS.data = d; }).catch(() => { VS.data = null; }).finally(() => { VS.at = Date.now(); VS.pending = false; window.dispatchEvent(new Event("warmlink-rerender")); });
  }
  return VS.data?.units || [];
}
const statusOf = (u) => (u.dispute ? "A problem was reported; a Duty Officer is reviewing it." : u.locked ? "The code is locked; ask a Duty Officer for a new one."
  : u.supplier_confirmed ? `You confirmed ${num(u.supplier_confirmed.qty)}. Waiting for the volunteer to confirm what they received.` : "Waiting for you: ask the volunteer for the code on their screen.");
function codeHandover(unit, qty, who) {
  openCodeForm({
    title: "Confirm handover", path: "/api/verify/handover",
    hint: `${who} Ask the volunteer for the code on THEIR screen and type it with the quantity you actually handed over. If it is fewer than reserved, the rest stays in your stock.`,
    fields: `${field("code", "Volunteer's handover code", 'inputmode="numeric" autocomplete="off" maxlength="12" required', "Six digits, single use, locked after five wrong attempts.")}
      ${field("quantity", "Blankets handed over", `type="number" inputmode="numeric" min="1" max="${qty}" step="1" value="${qty}" required`, `Reserved: ${num(qty)}.`)}`,
    attest: "The volunteer is here and has physically taken this quantity from my collection point.",
    build: (f) => { const q = Number(f.quantity); return Number.isInteger(q) && q >= 1 && q <= qty ? { unit, code: f.code.trim(), qty: q } : { error: `Enter a whole number from 1 to ${qty}.` }; },
  });
}
function codeReturn(u) {
  openCodeForm({
    title: "Confirm returned blankets", path: "/api/verify/return",
    hint: "The volunteer is bringing undelivered blankets back. Ask for the return code on their screen and type it with the quantity you received back. The collection point is then flagged for a fresh count.",
    fields: `${field("code", "Volunteer's return code", 'inputmode="numeric" autocomplete="off" maxlength="12" required')}
      ${field("quantity", "Blankets received back", `type="number" inputmode="numeric" min="0" max="${u.qty}" step="1" value="${u.qty}" required`, `Expected up to ${num(u.qty)}.`)}`,
    attest: "The volunteer is here and I counted these blankets back into my stock.",
    build: (f) => { const q = Number(f.quantity); return Number.isInteger(q) && q >= 0 && q <= u.qty ? { delivery: u.unit, code: f.code.trim(), qty: q } : { error: `Enter a whole number from 0 to ${u.qty}.` }; },
  });
}

function tripHandoverForm(jid) {
  const unit = dueUnits().find((u) => u.trip === jid);
  if (!unit) { toast("That collection changed. Review the latest list.", true); return; }
  if (unit) { codeHandover(jid, unit.qty, `One volunteer collects every load of this trip (${num(unit.loads.length)} loads) in one handover.`); return; }
  openCommandForm({
    title: "Confirm handover of the whole trip",
    hint: `One volunteer collects every load of this trip at once. If any load was not handed over in full, close this and confirm each load separately.`,
    fields: `<dl class="summary"><div><dt>Volunteer</dt><dd>${safe(unit.volunteer)}</dd></div><div><dt>Total</dt><dd>${num(unit.qty)} blankets in ${num(unit.loads.length)} loads</dd></div></dl>
      <ol class="mt-stops" aria-label="Loads of this trip">${unit.loads.map((d) => `<li><span><b>${safe(d.site_name)}</b> <span class="muted small">${num(d.qty)} blankets · ${safe(d.id)}</span></span></li>`).join("")}</ol>`,
    attest: "The volunteer has physically collected every load of this trip from my collection point.",
    build: () => ({ action: "journey_pick", journey: jid }),
  });
}

function handoverForm(id) {
  const d = S.board.deliveries.find((x) => x.id === id);
  if (!d || d.state !== "reserved") { toast("That collection changed. Review the latest list.", true); return; }
  if (d) { codeHandover(d.id, d.qty, `${d.hub_name} → ${d.site_name}.`); return; }
  openCommandForm({
    title: "Confirm handover",
    hint: `${d.hub_name} → ${d.site_name}. Record what the volunteer actually took. If it is fewer than reserved, the rest stays in your stock.`,
    fields: `<dl class="summary"><div><dt>Volunteer</dt><dd>${safe(d.volunteer)}</dd></div><div><dt>Reserved</dt><dd>${num(d.qty)} blankets</dd></div></dl>
      ${field("quantity", "Blankets handed over", `type="number" inputmode="numeric" min="1" max="${d.qty}" step="1" value="${d.qty}" required`, `Between 1 and ${num(d.qty)}.`)}`,
    attest: "The volunteer has physically collected this load from my collection point.",
    build: (f) => {
      const q = Number(f.quantity);
      if (!Number.isInteger(q) || q < 1 || q > d.qty) return { error: `Enter a whole number from 1 to ${d.qty}.` };
      return { action: "pick", delivery: d.id, delivery_rev: d.rev, quantity: q };
    },
  });
}

const handover = {
  meta: { title: "Handover Confirmation", sub: "Confirm when a volunteer has physically collected a reserved load." },
  render() {
    const g = gate(); if (g) return g;
    const cards = dueUnits().map((u) => u.trip ? `<article class="dl-card"><div class="rec-head"><div><h3>Trip ${safe(u.trip)}</h3><p class="muted small">${safe(u.loads[0].hub_name)} → ${num(u.loads.length)} shelters</p></div>${stateTag("reserved")}</div>
      <p class="small"><b>${num(u.qty)}</b> blankets in ${num(u.loads.length)} loads reserved for volunteer <b>${safe(u.volunteer)}</b> · collect by ${when(u.loads[0].expires || u.loads[0].depart)}</p>
      <ol class="mt-stops" aria-label="Loads of this trip">${u.loads.map((d) => `<li><span><b>${safe(d.site_name)}</b> <span class="muted small">${num(d.qty)} blankets</span></span></li>`).join("")}</ol>
      <div class="controls"><button type="button" class="btn primary" data-p="trip-handover" data-id="${safe(u.trip)}">Confirm handover of the whole trip (code)</button></div></article>` : ((d) => `<article class="dl-card"><div class="rec-head"><div><h3>${safe(d.id)}</h3><p class="muted small">${safe(d.hub_name)} → ${safe(d.site_name)}</p></div>${stateTag("reserved")}</div>
      <p class="small"><b>${num(d.qty)}</b> blankets reserved for volunteer <b>${safe(d.volunteer)}</b> · collect by ${when(d.expires || d.depart)}</p>
      <div class="controls"><button type="button" class="btn primary" data-p="handover" data-id="${safe(d.id)}">Confirm handover (code)</button></div></article>`)(u.single)).join("");
    const back = verifyUnits().filter((u) => u.stage === "return").map((u) => `<article class="dl-card"><div class="rec-head"><div><h3>Return ${safe(u.unit)}</h3><p class="muted small">${safe(u.hub)}</p></div>${stateTag("returning")}</div>
      <p class="small">Volunteer <b>${safe(u.volunteer)}</b> is bringing back up to <b>${num(u.qty)}</b> blankets. ${safe(statusOf(u))}</p>
      <div class="controls"><button type="button" class="btn primary" data-p="return" data-id="${safe(u.unit)}">Confirm returned blankets (code)</button></div></article>`).join("");
    const waiting = verifyUnits().filter((u) => u.stage === "handover" && u.supplier_confirmed && !u.volunteer_confirmed).map((u) => `<li>${safe(u.unit)}: ${safe(statusOf(u))}</li>`).join("");
    return `<section class="card">${sectionHead("Waiting for collection", "Confirm with the volunteer's one-time code, only when they are at your collection point and the blankets are leaving.")}
      ${waiting ? `<ul class="plain-list" role="status">${waiting}</ul>` : ""}
      ${cards ? `<div class="dl-grid">${cards}</div>` : emptyState("No handovers due", "When a volunteer reserves a load from your stock it appears here.")}</section>
      ${back ? `<section class="card">${sectionHead("Returns to confirm", "Blankets a volunteer could not deliver and is bringing back.")}<div class="dl-grid">${back}</div></section>` : ""}`;
  },
  click: (e) => pClick(e),
};

// ------------------------------------------------------------------ history, notifications, profile
const history = {
  meta: { title: "Donation History", sub: "Loads from your collection points that were delivered, returned or cancelled." },
  render() {
    const g = gate(); if (g) return g;
    const rows = S.board.history.map((h) => `<tr><th scope="row"><span class="cell-name">${safe(h.id || "—")}</span><span class="muted small">${safe(h.hub_name)} → ${safe(h.site_name)}</span></th>
      <td>${safe(h.volunteer || "—")}</td><td class="num">${num(h.qty)}</td><td class="num">${num(h.delivered)}</td><td class="num hide-sm">${num(h.returned)}</td><td>${stateTag(h.status)}</td><td class="hide-md">${h.closed ? when(h.closed) : "—"}</td></tr>`);
    return `<section class="card">${sectionHead("Closed deliveries", `Blankets confirmed delivered from your stock: <b>${num(S.board.totals.donated_qty)}</b>.`)}
      ${tableOf(["Delivery", "Volunteer", "<span class=\"num\">Loaded</span>", "<span class=\"num\">Delivered</span>", "<span class=\"num hide-sm\">Returned</span>", "Outcome", "<span class=\"hide-md\">Closed</span>"], rows,
        emptyState("No donation history yet", "Closed deliveries appear here once a shelter has confirmed what it received."))}</section>`;
  },
};

const notifications = {
  meta: { title: "Notifications", sub: "What needs your attention, and your recent activity." },
  render() {
    const g = gate(); if (g) return g;
    const log = S.board.log.map((x) => `<li><span>${safe(x.note)}</span><span class="muted small">${when(x.time)}</span></li>`).join("");
    return `<section class="card">${sectionHead("Needs attention")}${S.board.notifications.length ? `<ul class="plain-list">${S.board.notifications.map(noteItem).join("")}</ul>` : emptyState("You're up to date", "Nothing needs your attention.")}</section>
      <section class="card">${sectionHead("Recent activity on your collection points")}${log ? `<ul class="plain-list">${log}</ul>` : emptyState("No activity yet", "Counts, handovers and deliveries involving your stock appear here.")}</section>`;
  },
};

const profile = {
  meta: { title: "Profile", sub: "Your account and password." },
  render() {
    const a = A.account;
    return `<section class="card" id="profile">${sectionHead("Account", "Your role is fixed by your account. It cannot be changed from the browser.")}
      <dl class="kv"><div><dt>Organisation</dt><dd>${safe(a.display_name)}</dd></div><div><dt>Code</dt><dd>${safe(a.code)}</dd></div><div><dt>Role</dt><dd>${safe(a.role_label)}</dd></div><div><dt>Login email</dt><dd>${safe(a.email)}</dd></div></dl>
      <p class="muted small">Edit collection details under <a href="#organisation">My Organisation</a>.</p></section>${passwordCard()}`;
  },
  submit(e) { if (e.target.id === "pwForm") passwordSubmit(e.target); return false; },
};

function pClick(e) {
  const b = e.target.closest("[data-p]");
  if (!b) return false;
  if (b.dataset.p === "count") countForm(b.dataset.key || "");
  if (b.dataset.p === "handover") handoverForm(b.dataset.id);
  if (b.dataset.p === "trip-handover") tripHandoverForm(b.dataset.id);
  if (b.dataset.p === "return") { const u = verifyUnits().find((x) => x.unit === b.dataset.id && x.stage === "return"); if (u) codeReturn(u); }
  return false;
}
for (const v of [dashboard, collections, pickups, history]) v.click = pClick;

export const VIEWS = { dashboard, organisation, inventory, "add-stock": addStock, pickups, collections, handover, history, notifications, profile };
