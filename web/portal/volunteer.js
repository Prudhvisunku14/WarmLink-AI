// Volunteer dashboard. The board here is the volunteer view built by the server:
// only open pickups this volunteer is eligible for (with the collection point's
// name and exact place hidden), this volunteer's own active delivery, and their own
// history. Claims go through the same atomic command as before: if another
// volunteer is first, the server says so and nothing is reserved.
import { safe, num, when, icon } from "../util.js";
import { emptyState, skeleton, boardError, sectionHead, tile, origin } from "../components.js";
import { S, refreshBoard } from "../store.js";
import { A, updateProfile } from "../auth.js";
import { openCommandForm, openCodeForm, field, dateTimeField, tableOf, stateTag, toast } from "./ui.js";
import { passwordCard, passwordSubmit } from "../views/settings.js";
import { locationPanel, mountLocationPanel } from "./location.js";
import { officerGet as getJson } from "../api.js";
import { frame, mountRouteMap, segments } from "../map/routemap.js";

export const NAV = [
  { route: "dashboard", label: "Dashboard", icon: "command" },
  { route: "pickups", label: "Available Pickups", icon: "requests", count: "pickups" },
  { route: "availability", label: "My Availability", icon: "clock" },
  { route: "assignments", label: "My Assignments", icon: "volunteers" },
  { route: "active", label: "Active Delivery", icon: "deliveries", count: "active" },
  { route: "history", label: "Delivery History", icon: "activity" },
  { route: "contributions", label: "My Contributions", icon: "check" },
  { route: "notifications", label: "Notifications", icon: "bell", count: "notes" },
  { route: "profile", label: "Profile", icon: "settings" },
];
export const HOME = "dashboard";
export const COUNTS = () => ({ pickups: (S.board?.open_pickups || []).length, active: S.board?.active ? 1 : 0, notes: (S.board?.notifications || []).length });

const gate = () => (!S.board ? (S.boardStatus === "loading" ? skeleton(4, 3) : boardError(S.boardError)) : "");
const code = () => A.account?.code || "";
const VEH = { none: "Walking (no vehicle)", bicycle: "Bicycle", two_wheeler: "Motorcycle or scooter", auto_rickshaw: "Auto-rickshaw", car: "Car", van: "Van", truck: "Small goods vehicle" };
const AVAIL = { weekday_daytime: "Weekday daytime", weekday_evening: "Weekday evenings", night: "Nights", weekends: "Weekends", flexible: "Flexible" };
const noteItem = (n) => `<li><span class="badge ${n.severity === "warning" ? "sev-warning" : "sev-info"}"><span aria-hidden="true">${n.severity === "warning" ? "◆" : "●"}</span> ${n.severity === "warning" ? "Needs attention" : "Update"}</span> <b>${safe(n.title)}</b><span class="muted small">${safe(n.detail)}</span></li>`;
const avail = () => S.board.availability;
const isAvail = () => avail() && avail().until > S.board.now;

// ------------------------------------------------------------------ dashboard
// Delivery progress uses the real lifecycle: reserved -> moving (picked up and in transit) -> closed.
// The shelter's receipt is recorded by the volunteer; a Duty Officer verifies it afterwards.
const STEPS = ["Assigned", "Picked up", "In transit", "Delivered"];
function progress(a) {
  const at = a.state === "reserved" ? 0 : a.state === "moving" ? 2 : a.state === "returning" ? 2 : 0;
  const li = STEPS.map((s, i) => `<li class="${i < at ? "done" : i === at ? "now" : ""}" ${i === at ? 'aria-current="step"' : ""}><span class="dot" aria-hidden="true">${i < at ? "✓" : i + 1}</span><span>${s}</span></li>`).join("");
  return `<ol class="progress" aria-label="Delivery progress">${li}</ol><p class="muted small">${a.delivered ? `${num(a.delivered)} blankets already confirmed received. ` : ""}After delivery, a Duty Officer verifies the shelter receipt.</p>`;
}

const dashboard = {
  meta: { title: "Dashboard", sub: "Your next step." },
  render() {
    const g = gate(); if (g) return g;
    const b = S.board, a = b.active;
    const next = a
      ? `<section class="hero-card tone-active" aria-label="Active delivery"><div class="hero-card-main"><p class="eyebrow dark">Active delivery ${stateTag(a.state === "reserved" ? "reserved" : a.state === "returning" ? "returning" : "moving")}</p>
          <h2>${num(a.qty)} blankets for ${safe(a.site_name)}</h2><p class="muted">${a.state === "reserved" ? `Collect from ${safe(a.hub_name)} by ${when(a.expires || a.depart)}.` : a.state === "moving" ? `Deliver by ${when(a.arrival)}, then confirm what the shelter received.` : "Return approved. Take the blankets back to the collection point."}</p>${progress(a)}</div>
          <div class="hero-card-act"><a class="btn primary big" href="#active">Open Active Delivery</a></div></section>`
      : !isAvail()
        ? `<section class="hero-card" aria-label="Set availability"><div class="hero-card-main"><p class="eyebrow dark">Availability ${avail() ? "ended" : "not set"}</p><h2>${avail() ? "Your shift has ended" : "Tell us when you can carry blankets"}</h2>
            <p class="muted">Pickups appear once you confirm a shift with a capacity and an end time.</p></div>
            <div class="hero-card-act"><button type="button" class="btn primary big" data-v="avail">${icon("clock")} Set Availability</button></div></section>`
        : `<section class="hero-card" aria-label="Open pickups"><div class="hero-card-main"><p class="eyebrow dark">Shift confirmed ${stateTag("open").replace("Open", "Available")}</p><h2>${b.open_pickups.length ? `${num(b.open_pickups.length)} pickup${b.open_pickups.length === 1 ? "" : "s"} you can claim` : "No pickups fit your shift right now"}</h2>
            <p class="muted">${b.open_pickups.length ? "Claim one to see the collection details." : "This list updates automatically."}</p></div>
            <div class="hero-card-act"><a class="btn primary big" href="#pickups">View Available Pickups</a></div></section>`;
    const shift = isAvail() ? `${when(avail().from)} – ${when(avail().until)}` : null;
    return `${next}
    <div class="metrics">
      <a class="metric ${isAvail() ? "" : "tone-warn"}" href="#availability"><span class="metric-ico">${icon("clock")}</span><span class="metric-body"><span class="metric-label">Confirmed shift</span><span class="metric-value">${isAvail() ? "Confirmed" : avail() ? "Ended" : "Not set"}</span><span class="metric-sub">${shift ? safe(shift) : "Set it to see pickups"}</span></span></a>
      <a class="metric" href="#availability"><span class="metric-ico">${icon("box")}</span><span class="metric-body"><span class="metric-label">Carrying capacity</span><span class="metric-value">${avail() ? num(avail().capacity) : "—"}</span><span class="metric-sub">${avail() ? "blankets, for this shift" : "Confirmed with your shift"}</span></span></a>
      <a class="metric" href="#pickups"><span class="metric-ico">${icon("requests")}</span><span class="metric-body"><span class="metric-label">Eligible pickups</span><span class="metric-value">${num(b.open_pickups.length)}</span><span class="metric-sub">Fit your capacity and times</span></span></a>
      <a class="metric" href="#contributions"><span class="metric-ico">${icon("check")}</span><span class="metric-body"><span class="metric-label">Blankets delivered</span><span class="metric-value">${num(b.contributions.blankets_delivered)}</span><span class="metric-sub">Confirmed by shelters</span></span></a>
    </div>
    <div class="controls vol-links"><a class="btn" href="#assignments">My Assignments</a><a class="btn" href="#history">Delivery History</a><a class="btn" href="#contributions">My Contributions</a></div>
    ${b.notifications.length ? `<section class="card">${sectionHead("Needs your attention")}<ul class="plain-list">${b.notifications.map(noteItem).join("")}</ul></section>` : ""}`;
  },
};

// ------------------------------------------------------------------ journey estimates for this volunteer
// Built by the server for the signed-in volunteer only. Before a claim it carries rounded totals and no position;
// the collection point and the route appear only for a reservation this volunteer holds.
const R = { key: "", data: null, at: 0, pending: "" };
function mine() {
  const key = `${A.account?.id || ""}:${S.board?.version ?? ""}`;
  if (R.key && !R.key.startsWith(`${A.account?.id || ""}:`)) { R.key = ""; R.data = null; }
  if ((R.key !== key || Date.now() - R.at > 60000) && R.pending !== key) {
    R.pending = key;
    getJson("/api/routes/mine")
      .then((d) => { R.data = d; })
      .catch(() => { R.data = null; }) // estimates are optional: claiming and delivering work without them
      .finally(() => {
        R.key = key; R.at = Date.now(); R.pending = "";
        window.dispatchEvent(new Event("warmlink-rerender"));
      });
  }
  return R.data;
}
const span = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`);
function estimate(p) {
  const e = mine()?.pickups?.[p.id];
  if (!e) return "";
  const nums = [e.km != null ? `<span>${safe(e.km_band ? e.km_band[0].toUpperCase() + e.km_band.slice(1) : `About ${num(e.km)} km`)}${e.kind === "straight_line" ? ", straight line" : ""}</span>` : "", e.minutes != null ? `<span>About ${span(e.minutes)}</span>` : ""].join("");
  return `<div class="vr-est" data-vr-status="${safe(e.status)}">${nums ? `<div class="vr-nums">${nums}</div>` : ""}<p>${safe(e.explanation)}</p>${nums ? `<p class="small">${safe(e.label)}</p>` : ""}</div>`;
}

// ------------------------------------------------------------------ pickups + claim
function pickupCard(p) {
  const e = mine()?.pickups?.[p.id];
  const blocked = e && !e.claimable;
  const cap = avail() ? `<span class="badge sev-ok">✓ Fits your capacity of ${num(avail().capacity)}</span>` : "";
  return `<article class="dl-card pickup"><div class="rec-head"><div><h3>${num(p.quantity)} blankets</h3><p class="muted small">Pickup ${safe(p.id)}</p></div>${cap}</div>
    <p class="dl-path"><span><small class="muted">Collect near</small><b>${safe(p.area)}</b></span>${icon("arrow")}<span><small class="muted">Deliver to</small><b>${safe(p.site_name)}</b></span></p>
    <dl class="mini-kv"><div><dt>Pickup window</dt><dd>until ${when(p.pickup_by)}</dd></div><div><dt>Delivery deadline</dt><dd>${when(p.deliver_by)}</dd></div></dl>
    ${estimate(p)}
    <p class="muted small">The collection point's name and exact place are shown after you claim this pickup.</p>
    <div class="controls"><button type="button" class="btn primary" data-v="claim" data-id="${safe(p.id)}"${blocked ? " disabled" : ""}>Claim pickup</button></div></article>`;
}

// A trip the plan gives this volunteer: several shelters, one collection point (not named until the trip is claimed).
function recommendedTrip() {
  const t = mine()?.recommended_trip;
  if (!t || !t.pickups.every((id) => S.board.open_pickups.some((p) => p.id === id))) return "";
  return `<section class="card vr-trip" aria-labelledby="vrTripH" data-vr-recommended-trip>${sectionHead("Recommended trip", "One trip that carries several loads from one collection point to several shelters.", origin("team"))}
    <h3 id="vrTripH">${num(t.load)} blankets to ${num(t.stops.length)} shelters</h3>
    <p class="small">${safe(t.explanation)} You would still have room for ${num(t.spare)} more blankets.</p>
    <ol class="mt-stops" aria-label="Delivery order">${t.stops.map((s) => `<li><span><b>${safe(s.destination_area || "Shelter")}</b> <span class="muted small">${num(s.qty)} blankets · pickup ${safe(s.pickup)}</span></span></li>`).join("")}</ol>
    <p class="small">${t.km != null ? safe(t.km_band || `About ${num(t.km)} km`) : "—"}${t.minutes != null ? ` · about ${span(t.minutes)} in total` : ""}. ${t.label ? safe(t.label) + "." : ""} The collection point's name and exact place are shown after you claim the trip.</p>
    <div class="controls"><button type="button" class="btn primary" data-v="claim-trip">Claim this trip</button></div></section>`;
}

const pickups = {
  meta: { title: "Available Pickups", sub: "Open pickups that fit your capacity and shift. One volunteer can claim each." },
  render() {
    const g = gate(); if (g) return g;
    const b = S.board;
    if (b.active) return `<section class="card">${emptyState("You already have a delivery", "Finish or release your current delivery before claiming another.", `<a class="btn primary" href="#active">Open Active Delivery</a>`)}</section>`;
    if (!avail()) return `<section class="card">${emptyState("Set your availability first", "Pickups appear once WarmLink knows your carrying capacity and how long you are available.", `<button type="button" class="btn primary" data-v="avail">Set Availability</button>`)}</section>`;
    return `${recommendedTrip()}<section class="card">${sectionHead("Open pickups", "Only pickups you can carry, within your shift, appear here.", origin("team"))}
      ${b.open_pickups.length ? `<div class="dl-grid">${b.open_pickups.map(pickupCard).join("")}</div>` : emptyState("No pickups available", "Nothing open fits your capacity and times right now. This list updates automatically.")}</section>`;
  },
};

function claim(id) {
  const p = S.board.open_pickups.find((x) => x.id === id);
  if (!p) { toast("That pickup is no longer available.", true); refreshBoard(true); return; }
  openCommandForm({
    title: "Claim pickup",
    hint: "Only one volunteer can hold a pickup. If another volunteer claims it first, nothing is reserved for you and you are told at once.",
    fields: `<dl class="summary"><div><dt>Pickup</dt><dd>${safe(p.id)}</dd></div><div><dt>Blankets</dt><dd>${num(p.quantity)}</dd></div><div><dt>Collect by</dt><dd>${when(p.pickup_by)}</dd></div></dl>`,
    attest: "I will collect this load myself before the collection deadline.",
    build: () => ({ action: "claim", pickup: p.id, pickup_rev: p.rev, driver: code() }),
    saved: () => { location.hash = "#active"; },
  });
}

function claimTrip() {
  const t = mine()?.recommended_trip;
  const rows = t ? t.pickups.map((id) => S.board.open_pickups.find((p) => p.id === id)) : [];
  if (!t || rows.some((p) => !p)) { toast("That trip is no longer available.", true); refreshBoard(true); return; }
  openCommandForm({
    title: "Claim this trip",
    hint: "All of it is reserved for you, or none of it. If another volunteer takes any one of these pickups first, nothing is reserved and you are told at once.",
    fields: `<dl class="summary"><div><dt>Blankets</dt><dd>${num(t.load)} in ${num(rows.length)} loads</dd></div><div><dt>Collect all by</dt><dd>${when(rows.map((p) => p.pickup_by).sort()[0])}</dd></div></dl>
      <ol class="mt-stops" aria-label="Delivery order">${rows.map((p) => `<li><span><b>${safe(p.site_name)}</b> <span class="muted small">${num(p.quantity)} blankets · deliver by ${when(p.deliver_by)}</span></span></li>`).join("")}</ol>`,
    attest: "I will collect all of these loads in one trip and deliver them in the order shown.",
    build: () => ({ action: "journey_claim", pickups: t.pickups, driver: code() }),
    saved: () => { location.hash = "#active"; },
  });
}

// ------------------------------------------------------------------ availability
function availabilityForm() {
  const a = avail(), p = S.board.profile;
  openCommandForm({
    title: a ? "Update availability" : "Register availability",
    hint: "Eligible volunteers can claim open pickups that fit their capacity and times.",
    fields: `${field("quantity", "Carrying capacity (blankets)", `type="number" inputmode="numeric" min="1" max="100000" step="1" required value="${safe(String(a?.capacity ?? p.capacity ?? ""))}"`)}
      ${dateTimeField("until", "Available until", "You stop appearing as eligible after this time.", 8)}`,
    attest: "I can carry this many blankets and I am available until the time above.",
    build: (f) => {
      const q = Number(f.quantity);
      if (!Number.isInteger(q) || q < 1) return { error: "Enter a whole number of blankets, at least 1." };
      return { action: "available", driver: code(), quantity: q, until: f.until };
    },
  });
}

const availability = {
  meta: { title: "My Availability", sub: "Confirm a shift: when you can carry blankets, and how many." },
  render() {
    const g = gate(); if (g) return g;
    const a = avail(), p = S.board.profile;
    return `<section class="card">${sectionHead("Current availability", "This is what Duty Officers and the pickup list use. Your registration profile does not count until you record it here.")}
      ${a ? `<dl class="kv"><div><dt>Status</dt><dd>${isAvail() ? stateTag("open").replace("Open", "Available") : '<span class="badge rs-warn">▲ Ended</span>'}</dd></div><div><dt>Capacity</dt><dd>${num(a.capacity)} blankets</dd></div><div><dt>Available until</dt><dd>${when(a.until)}</dd></div><div><dt>Recorded</dt><dd>${when(a.reported)}</dd></div></dl>
      <div class="controls"><button type="button" class="btn primary" data-v="avail">Update availability</button><button type="button" class="btn" data-v="unavail">Withdraw availability</button></div>`
        : emptyState("No availability recorded", "Pickups appear once you record your capacity and how long you are available.", `<button type="button" class="btn primary" data-v="avail">Register availability</button>`)}</section>
      <section class="card">${sectionHead("From your registration")}<dl class="kv"><div><dt>Service area</dt><dd>${safe(p.service_area || "—")}</dd></div><div><dt>Vehicle</dt><dd>${safe(VEH[p.vehicle_type] || "—")}</dd></div><div><dt>Usual availability</dt><dd>${safe(AVAIL[p.availability] || "—")}</dd></div><div><dt>Usual capacity</dt><dd>${num(p.capacity)} blankets</dd></div></dl>
      <p class="muted small">Change these under <a href="#profile">Profile</a>.</p></section>${locationPanel("volunteer")}`;
  },
  mount: mountLocationPanel,
};

function withdraw() {
  openCommandForm({
    title: "Withdraw availability",
    hint: "You stop appearing as eligible for open pickups. An active delivery is not affected.",
    fields: "",
    attest: "I am no longer available for new pickups.",
    build: () => ({ action: "unavailable", driver: code() }),
  });
}

// ------------------------------------------------------------------ assignments + active delivery
const assignments = {
  meta: { title: "My Assignments", sub: "Your current load and your past deliveries. Only yours are shown." },
  render() {
    const g = gate(); if (g) return g;
    const b = S.board, a = b.active;
    return `<section class="card">${sectionHead("Current", "")}${a ? activeCard(a, true) : emptyState("No current assignment", "Claim a pickup to receive one.", `<a class="btn" href="#pickups">Available Pickups</a>`)}</section>
      <section class="card">${sectionHead("Earlier", "")}${historyTable()}</section>`;
  },
};

const STATE_LABEL = { reserved: "Collect the load", moving: "Deliver to the shelter", returning: "Return approved" };
function activeCard(a, compact = false) {
  return `<article class="dl-card"><div class="rec-head"><div><h3>${safe(a.id || a.pickup || "Delivery")}</h3><p class="muted small">${safe(STATE_LABEL[a.state] || a.state)}</p></div>${stateTag(a.state === "moving" ? "moving" : a.state)}</div>
    <p class="dl-path"><span>${safe(a.hub_name)}</span>${icon("arrow")}<span>${safe(a.site_name)}</span></p>
    <p class="small"><b>${num(a.qty)}</b> blankets · delivered <b>${num(a.delivered)}</b> · returned <b>${num(a.returned)}</b> · still with you <b>${num(a.remaining)}</b></p>
    ${compact ? `<a class="btn" href="#active">Open Active Delivery</a>` : ""}</article>`;
}

// ------------------------------------------------------------------ one-time codes (handover, collection, receipt)
// The volunteer SHOWS the handover code to the supplier and TYPES the shelter's receipt code. Neither step is a button press any more.
const V = { data: null, at: 0, pending: false };
function codes() {
  if (!V.pending && Date.now() - V.at > 15000) {
    V.pending = true;
    getJson("/api/verify/mine").then((d) => { V.data = d; }).catch(() => { V.data = null; }).finally(() => { V.at = Date.now(); V.pending = false; window.dispatchEvent(new Event("warmlink-rerender")); });
  }
  return V.data;
}
// A code form is opened only after the volunteer's own codes have been fetched, so it never opens on "Loading your handover code…" and stays there.
const loadCodes = () => getJson("/api/verify/mine").then((d) => { V.data = d; V.at = Date.now(); return d; }).catch(() => null);
const codeFor = (unit) => codes()?.codes.find((c) => c.unit === unit && c.stage === "handover");
function handoverCard(unit) {
  const c = codeFor(unit);
  if (!c) return `<p class="muted small" role="status">Loading your handover code…</p>`;
  const state = c.dispute ? `<p class="small"><b>A problem was reported on this delivery.</b> A Duty Officer is reviewing it.</p>`
    : c.locked ? `<p class="small"><b>This code is locked.</b> Ask a Duty Officer for a new one.</p>`
    : c.used ? `<p class="small">The supplier confirmed the handover${c.volunteer_confirmed ? " and you confirmed what you collected" : ". Now confirm what you collected"}.</p>`
    : `<p>Show this code to the supplier: <b class="ref code-big" data-handover-code>${safe(c.code)}</b></p><p class="muted small">Single use. Expires ${when(c.expires)}. ${c.attempts_left < 5 ? `${c.attempts_left} attempts left. ` : ""}Show it only when you are at the collection point.</p>`;
  return `<div class="notice-card code-card" role="note">${icon("check")}<div><strong>Handover code</strong>${state}</div></div>`;
}
function collectForm(unit, qty, label) {
  openCodeForm({
    title: "Confirm collection", path: "/api/verify/collect",
    hint: `${label} The supplier types your handover code and the quantity they handed over; you confirm the quantity you received. The load moves into your custody only when both agree.`,
    fields: `${handoverCard(unit)}${field("quantity", "Blankets you received", `type="number" inputmode="numeric" min="1" max="${qty}" step="1" value="${qty}" required`, `Reserved: ${num(qty)}.`)}`,
    attest: "I have physically received exactly this quantity at the collection point.",
    build: (f) => { const q = Number(f.quantity); return Number.isInteger(q) && q >= 1 && q <= qty ? { unit, qty: q } : { error: `Enter a whole number from 1 to ${qty}.` }; },
  });
}
function receiptForm(a) {
  openCodeForm({
    title: "Confirm shelter receipt", path: "/api/verify/receipt",
    hint: "Ask the shelter to count the blankets, then to read out the receipt code shown on its tracking page. Type it here with the quantity the shelter received. A partial receipt gives the shelter a new code for the rest.",
    fields: `${field("code", "Shelter receipt code", 'inputmode="numeric" autocomplete="off" maxlength="12" required', "Six digits. Single use, and locked after five wrong attempts.")}
      ${field("quantity", "Blankets the shelter received", `type="number" inputmode="numeric" min="1" max="${a.remaining}" step="1" value="${a.remaining}" required`, `Still with you: ${num(a.remaining)}.`)}`,
    attest: "The shelter counted and acknowledged exactly this quantity.",
    build: (f) => { const q = Number(f.quantity); return Number.isInteger(q) && q >= 1 && q <= a.remaining ? { delivery: a.id, code: f.code.trim(), qty: q } : { error: `Enter a whole number from 1 to ${a.remaining}.` }; },
  });
}
function failedForm(a) {
  openCodeForm({
    title: "Report a failed delivery", path: "/api/verify/failed",
    hint: "Use this if the shelter could not be reached or refused the load. Nothing changes hands: the load stays with you, a Duty Officer is told at once, and they decide whether to redirect or return it.",
    fields: field("reason", "What happened", 'maxlength="200" autocomplete="off" required'),
    attest: "I could not complete this delivery and have not handed the blankets to anyone else.",
    build: (f) => ({ delivery: a.id, reason: f.reason.trim() }),
  });
}

function stopAsActive(id) {
  const s = S.board.journey?.stops.find((x) => x.delivery === id);
  return s && { id: s.delivery, rev: s.rev, qty: s.qty, remaining: s.remaining, site_name: s.site_name };
}
function tripForm(kind) {
  const j = S.board.journey;
  if (!j) { toast("You have no active trip.", true); return; }
  const open = j.stops.filter((s) => s.state !== "closed");
  const list = `<ol class="mt-stops" aria-label="Delivery order">${open.map((s) => `<li><span><b>${safe(s.site_name)}</b> <span class="muted small">${num(s.remaining)} blankets</span></span></li>`).join("")}</ol>`;
  if (kind === "trip-pick") { loadCodes().then(() => collectForm(j.id, open.reduce((n, s) => n + s.qty, 0), `One handover for the whole trip (${open.length} loads).`)); return; }
  const forms = {
    "trip-pick": { title: "Confirm collection of the whole trip", hint: "Every load of the trip is recorded as collected in one step. Each shelter's receipt is still confirmed separately.",
      attest: "I have physically collected every load of this trip from the collection point.", make: () => ({ action: "journey_pick", journey: j.id, driver: code() }) },
    "trip-release": { title: "Release the whole trip", hint: "Only possible before you collect. Every pickup of the trip goes back to the open list.",
      attest: "I am not able to collect this trip.", reason: true, make: (f) => ({ action: "journey_cancel", journey: j.id, driver: code(), ...(f.reason?.trim() ? { reason: f.reason.trim() } : {}) }) },
  }[kind];
  openCommandForm({
    title: forms.title, hint: forms.hint, attest: forms.attest,
    fields: list + (forms.reason ? field("reason", "Reason <span class=\"muted small\">(optional)</span>", 'maxlength="120" autocomplete="off"') : ""),
    build: (f) => forms.make(f),
  });
}

function actForm(kind, stop) {
  const a = stop ? stopAsActive(stop) : S.board.active;
  if (!a) { toast("You have no active delivery.", true); return; }
  if (kind === "pick") { loadCodes().then(() => collectForm(a.id, a.qty, `${num(a.qty)} blankets reserved.`)); return; }
  if (kind === "receive") { receiptForm(a); return; }
  if (kind === "failed") { failedForm(a); return; }
  const base = { delivery: a.id, delivery_rev: a.rev };
  const forms = {
    pick: { title: "Confirm collection", hint: "Record what you actually collected. If it is fewer than reserved, the rest stays with the supplier.",
      fields: field("quantity", "Blankets collected", `type="number" inputmode="numeric" min="1" max="${a.qty}" step="1" value="${a.qty}" required`, `Between 1 and ${num(a.qty)}.`),
      attest: "I have physically collected this load from the collection point.", max: a.qty, make: (q) => ({ action: "pick", quantity: q }) },
    receive: { title: "Confirm shelter receipt", hint: "Enter exactly what the shelter acknowledged. A partial receipt keeps the rest with you until a further receipt or an approved return.",
      fields: field("quantity", "Blankets received by the shelter", `type="number" inputmode="numeric" min="1" max="${a.remaining}" step="1" value="${a.remaining}" required`, `Still with you: ${num(a.remaining)}.`),
      attest: "The receiving shelter acknowledged exactly this quantity.", max: a.remaining, make: (q) => ({ action: "receive", quantity: q }) },
    return: { title: "Ask to return the load", hint: "Use this if the shelter cannot take the blankets. A Duty Officer confirms the return when you are back at the collection point.",
      fields: field("reason", "Short reason", 'maxlength="120" autocomplete="off" required'),
      attest: "I could not deliver this load and will take it back.", make: (_q, f) => ({ action: "return_start", reason: f.reason.trim() }) },
    cancel: { title: "Release this reservation", hint: "Only possible before you collect. The blankets go back into the supplier's available stock.",
      fields: field("reason", "Reason <span class=\"muted small\">(optional)</span>", 'maxlength="120" autocomplete="off"'),
      attest: "I am not able to collect this load.", make: (_q, f) => ({ action: "cancel", ...(f.reason?.trim() ? { reason: f.reason.trim() } : {}) }) },
  }[kind];
  openCommandForm({
    title: forms.title, hint: forms.hint, fields: forms.fields, attest: forms.attest,
    build: (f) => {
      let q = null;
      if (forms.max) {
        q = Number(f.quantity);
        if (!Number.isInteger(q) || q < 1 || q > forms.max) return { error: `Enter a whole number from 1 to ${forms.max}.` };
      }
      return { ...base, ...forms.make(q, f) };
    },
  });
}

// The whole trip: stops in delivery order, what is carried now, what is left, and one action per stop.
function tripCard() {
  const j = S.board.journey;
  if (!j) return "";
  const est = mine()?.journey;
  const eta = (id) => est?.stops.find((s) => s.delivery === id);
  const rows = j.stops.map((s) => {
    const e = eta(s.delivery), done = s.state === "closed";
    const acts = s.state === "moving"
      ? `<button type="button" class="btn ${s.current ? "primary" : ""}" data-v="receive" data-stop="${safe(s.delivery)}">Confirm receipt (code)</button><button type="button" class="btn" data-v="failed" data-stop="${safe(s.delivery)}">Failed delivery</button><button type="button" class="btn" data-v="return" data-stop="${safe(s.delivery)}">Ask to return</button>`
      : "";
    return `<li class="${done ? "done" : s.current ? "now" : ""}"${s.current ? ' aria-current="step"' : ""}>
      <span><b>${safe(s.site_name)}</b> <span class="muted small">${num(s.qty)} blankets${s.delivered ? ` · ${num(s.delivered)} received` : ""}${done ? " · finished" : s.current ? " · next destination" : ""}</span>
        ${e && e.eta ? `<br><span class="small">Expected ${when(e.eta)}${e.margin_min != null ? ` · ${e.margin_min >= 0 ? `${span(e.margin_min)} to spare` : `${span(-e.margin_min)} after the deadline`}` : ""}</span>` : ""}
        ${acts ? `<div class="controls">${acts}</div>` : ""}</span>
      <span class="mt-eta small muted">${done ? "✓" : e?.deadline ? `by ${when(e.deadline)}` : ""}</span></li>`;
  }).join("");
  const lead = j.collected ? "" : `<div class="controls">${handoverCard(j.id)}<button type="button" class="btn primary" data-v="trip-pick">Confirm collection of the whole trip (code)</button><button type="button" class="btn" data-v="trip-release">Release the whole trip</button></div>`;
  return `<section class="card vr-trip" id="vrTrip" aria-labelledby="vrTripH">${sectionHead("Your trip", `${num(j.stops.length)} stops from one collection point. Details are visible to you because you hold this trip.`)}
    <dl class="kv"><div><dt>Carrying now</dt><dd>${num(j.carrying)} blankets</dd></div><div><dt>Still to deliver</dt><dd>${num(j.to_deliver)} blankets</dd></div>
      <div><dt>Vehicle capacity</dt><dd>${j.capacity != null ? num(j.capacity) : "—"} · spare ${j.spare_capacity != null ? num(j.spare_capacity) : "—"}</dd></div>
      ${est && est.finish ? `<div><dt>Expected to finish</dt><dd>${when(est.finish)} <span class="muted small">(estimate)</span></dd></div>` : ""}</dl>
    <ol class="mt-stops vr-stoplist" aria-label="Stops in delivery order">${rows}</ol>${lead}
    <p class="muted small">Steps change only when something is recorded. WarmLink does not track your position. ${est && est.stops[0]?.label ? safe(est.stops[0].label) + "." : ""}</p></section>`;
}

function steps(t) {
  return `<ol class="vr-steps" aria-label="Delivery progress">${t.map((x, i) => `<li class="${x.done ? "done" : x.current ? "now" : ""}" data-vr-step="${safe(x.key)}" ${x.current ? 'aria-current="step"' : ""}><span class="dot" aria-hidden="true">${x.done ? "✓" : i + 1}</span><span>${safe(x.label)}<small>${x.done ? (x.time ? when(x.time) : "Done") : x.current ? "Current step" : "Not yet"}</small></span></li>`).join("")}</ol>
    <p class="muted small">Steps change only when something is recorded. WarmLink does not track your position. A Duty Officer verifies the shelter receipt separately.</p>`;
}
function routeCard(r, deadline) {
  const leg = r.legs[0];
  const late = r.expected_arrival && deadline && Date.parse(r.expected_arrival) > Date.parse(deadline);
  return `<section class="card" id="vrRoute">${sectionHead("Your route", leg ? safe(leg.label) : "")}
    ${late ? `<p class="vr-late" role="status"><b>This estimate arrives after the delivery deadline (${when(deadline)}).</b> Contact your Duty Officer before you set off.</p>` : ""}
    ${frame("vrMap", { label: "Map of your delivery route" })}
    <dl class="kv"><div><dt>Expected at the shelter</dt><dd>${r.expected_arrival ? `${when(r.expected_arrival)} <span class="muted small">(estimate, if you set off now)</span>` : "No arrival time can be estimated"}</dd></div>
    ${r.legs.map((l, i) => `<div><dt>${r.legs.length === 2 && i === 0 ? "To the collection point" : "To the shelter"}</dt><dd>${l.km != null ? `${l.km.toFixed(1)} km${l.minutes != null ? ` · about ${span(l.minutes)}` : " in a straight line"}` : safe(l.detail || "Not available")}</dd></div>`).join("")}
    <div><dt>Contact</dt><dd>${safe(r.contact)}</dd></div></dl></section>`;
}
let routeMap = null;
async function mountRoute() {
  routeMap?.destroy();
  routeMap = null;
  const root = document.getElementById("vrMap");
  const r = R.data?.active;
  if (!root || !r) return;
  const trip = R.data?.journey;
  try {
    const m = await mountRouteMap(root, S.pub?.map);
    if (!m) return;
    if (!root.isConnected) { m.destroy(); return; }
    routeMap?.destroy();
    routeMap = m;
    const sim = !!R.data.demo, points = [];
    if (r.start && r.state === "reserved") points.push({ type: "start", lat: r.start.lat, lon: r.start.lon, label: "Your confirmed starting point", simulated: sim });
    if (r.hub.loc) points.push({ type: "hub", lat: r.hub.loc.lat, lon: r.hub.loc.lon, label: r.hub.name, simulated: sim });
    if (r.site.loc) points.push({ type: "site", lat: r.site.loc.lat, lon: r.site.loc.lon, label: r.site.name, simulated: sim });
    if (trip && trip.stops.length) {  // the whole trip: collection point, then every remaining shelter in order, numbered
      const pts = [];
      if (trip.legs[0]?.start && !trip.collected) pts.push({ type: "start", lat: trip.legs[0].start.lat, lon: trip.legs[0].start.lon, label: "Your confirmed starting point", simulated: sim });
      if (trip.hub.loc) pts.push({ type: "hub", lat: trip.hub.loc.lat, lon: trip.hub.loc.lon, label: trip.hub.name, simulated: sim });
      trip.stops.forEach((s) => { if (s.loc) pts.push({ type: "site", lat: s.loc.lat, lon: s.loc.lon, label: s.site_name, simulated: sim, n: s.seq }); });
      m.show([{ role: "own", label: "Your trip", segments: segments(trip.legs) }], pts);
      return;
    }
    m.show([{ role: "own", label: "Your route", segments: segments(r.legs, r.legs.length === 2 ? 1 : 2) }], points);
  } catch {
    root.querySelector("[data-rm-map]").textContent = "The map could not be drawn. The distances are listed below.";
  }
}

const active = {
  mount: mountRoute,
  meta: { title: "Active Delivery", sub: "The load you hold now: where to collect it, where to deliver it, and what to confirm." },
  render() {
    const g = gate(); if (g) return g;
    const a = S.board.active;
    const r = a && mine()?.active?.id === a.id ? mine().active : null;
    if (!a) return `<section class="card">${emptyState("No active delivery", "When you claim a pickup, its collection details and next steps appear here.", `<a class="btn primary" href="#pickups">Available Pickups</a>`)}</section>`;
    const trip = S.board.journey;
    const acts = trip ? "" : a.state === "reserved"
      ? `${handoverCard(a.id)}<button type="button" class="btn primary" data-v="pick">Confirm collection with the supplier's code</button><button type="button" class="btn" data-v="cancel">Release reservation</button>`
      : a.state === "moving"
        ? `<button type="button" class="btn primary" data-v="receive">Confirm shelter receipt (code)</button><button type="button" class="btn" data-v="failed">Report a failed delivery</button><button type="button" class="btn" data-v="return">Ask to return the load</button>`
        : `<p class="muted small">A Duty Officer approved the return. Take the blankets back to the collection point; the Duty Officer confirms it.</p>`;
    return `<section class="card">${sectionHead("Your delivery", "Details are visible to you because you hold this reservation.", stateTag(a.state === "moving" ? "moving" : a.state))}
      ${r ? steps(r.timeline) : progress(a)}<dl class="kv"><div><dt>Collect from</dt><dd><b>${safe(a.hub_name)}</b>${a.organisation ? `<br>${safe(a.organisation)}` : ""}${a.area ? `<br><span class="muted small">${safe(a.area)}</span>` : ""}</dd></div>
        <div><dt>Deliver to</dt><dd>${safe(a.site_name)}</dd></div><div><dt>Blankets</dt><dd>${num(a.qty)} · still with you ${num(a.remaining)}</dd></div>
        <div><dt>Collect by</dt><dd>${when(a.expires || a.depart)}</dd></div><div><dt>Deliver by</dt><dd>${when(a.arrival)}</dd></div>
        ${a.collection_window ? `<div><dt>Supplier's collection times</dt><dd>${safe(a.collection_window)}</dd></div>` : ""}</dl>
      <div class="controls">${acts}</div></section>
      ${trip ? tripCard() : ""}
      ${r ? routeCard(r, a.arrival) : ""}
      ${a.events.length ? `<section class="card">${sectionHead("Progress")}<ol class="timeline">${a.events.map((e) => `<li><span>${safe(e.note || e.to || e.state || "Update")}</span><span class="muted small">${e.time ? when(e.time) : ""}</span></li>`).join("")}</ol></section>` : ""}`;
  },
};

// ------------------------------------------------------------------ history + contributions
function historyTable() {
  const checked = new Set((mine()?.completed || []).filter((x) => x.receipt_verified).map((x) => x.id));
  const rows = S.board.history.map((h) => `<tr><th scope="row"><span class="cell-name">${safe(h.id || "—")}</span><span class="muted small">${safe(h.hub_name)} → ${safe(h.site_name)}${checked.has(h.id) ? " · receipt verified" : ""}</span></th>
    <td class="num">${num(h.qty)}</td><td class="num">${num(h.delivered)}</td><td class="num hide-sm">${num(h.returned)}</td><td>${stateTag(h.status)}</td><td class="hide-md">${h.closed ? when(h.closed) : "—"}</td></tr>`);
  return tableOf(["Delivery", "<span class=\"num\">Loaded</span>", "<span class=\"num\">Delivered</span>", "<span class=\"num hide-sm\">Returned</span>", "Outcome", "<span class=\"hide-md\">Closed</span>"], rows,
    emptyState("No deliveries yet", "Completed deliveries appear here."));
}
const history = {
  meta: { title: "Delivery History", sub: "Deliveries you have finished." },
  render() { const g = gate(); return g || `<section class="card">${sectionHead("Your closed deliveries")}${historyTable()}</section>`; },
};
const contributions = {
  meta: { title: "My Contributions", sub: "What your deliveries have added up to, counted from confirmed receipts only." },
  render() {
    const g = gate(); if (g) return g;
    const c = S.board.contributions;
    return `<div class="tiles">${tile("Blankets delivered", num(c.blankets_delivered), "Confirmed by shelters")}${tile("Deliveries completed", num(c.deliveries), "Fully received")}${tile("Assignments taken", num(c.assignments), "Including current")}</div>
      <p class="muted small">Only confirmed deliveries are counted. Nothing here is estimated.</p>`;
  },
};
const notifications = {
  meta: { title: "Notifications", sub: "What needs your attention." },
  render() {
    const g = gate(); if (g) return g;
    return `<section class="card">${sectionHead("Needs attention")}${S.board.notifications.length ? `<ul class="plain-list">${S.board.notifications.map(noteItem).join("")}</ul>` : emptyState("You're up to date", "Nothing needs your attention.")}</section>`;
  },
};

// ------------------------------------------------------------------ profile
const profile = {
  meta: { title: "Profile", sub: "Your volunteer details and password." },
  render() {
    const a = A.account, p = a.profile || {};
    const sel = (map, cur) => Object.entries(map).map(([k, v]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${safe(v)}</option>`).join("");
    return `<section class="card" id="profile">${sectionHead("Account", "Your role is fixed by your account. It cannot be changed from the browser.")}
      <dl class="kv"><div><dt>Volunteer name or code</dt><dd>${safe(a.display_name)}</dd></div><div><dt>Role</dt><dd>${safe(a.role_label)}</dd></div><div><dt>Login email</dt><dd>${safe(a.email)}</dd></div></dl></section>
      <form id="volProfile" class="card settings" novalidate>${sectionHead("Service details", "Used by Duty Officers. Your recorded availability is set under My Availability.")}
        <label>Service area<input name="service_area" maxlength="80" autocomplete="off" value="${safe(p.service_area || "")}" required></label>
        <label>Vehicle<select name="vehicle_type">${sel(VEH, p.vehicle_type)}</select></label>
        <label>Usual carrying capacity (blankets)<input name="capacity" type="number" inputmode="numeric" min="1" max="100000" step="1" value="${safe(String(p.capacity ?? ""))}" required></label>
        <label>Usual availability<select name="availability">${sel(AVAIL, p.availability)}</select></label>
        <div id="vpMsg" role="alert" class="inline-ok"></div><div class="controls"><button type="submit" class="btn primary">Save</button></div></form>${passwordCard()}`;
  },
  async submit(e) {
    if (e.target.id === "pwForm") { passwordSubmit(e.target); return false; }
    if (e.target.id !== "volProfile") return false;
    const v = Object.fromEntries(new FormData(e.target));
    const r = await updateProfile({ service_area: v.service_area, vehicle_type: v.vehicle_type, capacity: Number(v.capacity), availability: v.availability });
    const m = document.getElementById("vpMsg");
    if (r.status === 200) { m.className = "inline-ok"; m.textContent = "Saved."; window.dispatchEvent(new Event("warmlink-refresh")); }
    else { m.className = "inline-err"; m.textContent = r.data.error || "Not saved."; }
    return false;
  },
};

function vClick(e) {
  const b = e.target.closest("[data-v]");
  if (!b) return false;
  const k = b.dataset.v;
  if (k === "claim") claim(b.dataset.id);
  else if (k === "claim-trip") claimTrip();
  else if (k === "trip-pick" || k === "trip-release") tripForm(k);
  else if (k === "avail") availabilityForm();
  else if (k === "unavail") withdraw();
  else actForm(k, b.dataset.stop);
  return false;
}
for (const v of [dashboard, pickups, availability, active, assignments]) v.click = vClick;

export const VIEWS = { dashboard, pickups, availability, assignments, active, history, contributions, notifications, profile };
