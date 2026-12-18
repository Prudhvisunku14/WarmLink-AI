// Phase 3 command forms: shared pickups, claims, availability, partial receipt,
// adjustment, expiry review, redirect and return. Each form carries the
// revision of the record it acts on (pickup_rev / delivery_rev); the server
// re-checks every rule and is authoritative.
import { safe, num, when, icon } from "./util.js";
import { S, settings } from "./store.js";
import { dateField, istValue, reasonField, by } from "./fields.js";
import { istDate } from "./validate.js";

// A stop of a multi-stop trip is addressed by its delivery id (the volunteer has several); an ordinary delivery by the volunteer's code.
const activeRow = (key) => {
  const rows = S.board.ops.deliveries.filter((d) => !d.closed_record && d.state !== "open");
  return rows.find((d) => d.id === key) || rows.find((d) => d.driver === key);
};
const hubName = (k) => S.board.hubs[k]?.name || k;
const siteName = (k) => S.board.sites[k]?.name || k;
const tripRev = (id) => (state) => Object.values(state.trips || {}).find((t) => t.id === id)?.rev;
const pickupRev = (id) => (state) => state.pickups?.[id]?.rev;
const asInt = (v) => (/^\d+$/.test(String(v ?? "").trim()) ? Number(v) : null);

function summary(d) {
  return `<dl class="summary">
    <div><dt>Delivery</dt><dd>${safe(d.id)}${d.pickup ? ` <span class="muted small">· pickup ${safe(d.pickup)}</span>` : ""}</dd></div>
    <div><dt>Volunteer</dt><dd>${safe(d.driver)}</dd></div>
    <div><dt>From</dt><dd>${safe(hubName(d.hub))}</dd></div>
    <div><dt>To</dt><dd>${safe(siteName(d.site))}</dd></div>
    <div><dt>${d.custody === "reserved" ? "Reserved" : "Picked up"}</dt><dd>${num(d.qty)}</dd></div>
    ${d.custody !== "reserved" ? `<div><dt>Received · returned · still with volunteer</dt><dd>${num(d.delivered)} · ${num(d.returned)} · <b>${num(d.remaining)}</b></dd></div>` : ""}
    <div><dt>Status</dt><dd>${safe(S.board.ops.states[d.state]?.label || d.status)} <span class="muted small">· revision ${num(d.rev)}</span></dd></div>
  </dl>${d.issue ? `<p class="warn-line">${icon("alert")} ${safe(d.issue)}</p>` : ""}`;
}

function qtyField(name, label, max, value, help) {
  return `<label>${label}<input name="${name}" type="number" inputmode="numeric" min="1" max="${max}" step="1" value="${value ?? ""}"></label>${help ? `<small class="help">${help}</small>` : ""}`;
}

function bounded(name, low, high, message) {
  return (form) => {
    const n = asInt(form.elements[name].value);
    return n === null || n < low || n > high ? { [name]: message } : {};
  };
}

// ------------------------------------------------------------------ delivery steps
const DELIVERY = {
  pick: {
    title: "Confirm physical pickup",
    attest: "The volunteer has physically collected this load from the collection centre.",
    build(d) {
      return {
        hint: "Record what actually left the centre. If the volunteer took fewer blankets, the rest stay at the centre and their reservation is released.",
        html: summary(d) + qtyField("quantity", "Blankets collected", d.qty, d.qty, `Reserved: ${num(d.qty)}.`) + `<div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { quantity: ["positive"] },
        extra: bounded("quantity", 1, d.qty, `Enter 1 to ${d.qty}.`),
        preview(form) {
          const n = asInt(form.elements.quantity.value);
          if (n === null) return "";
          return `<p>${safe(hubName(d.hub))} on-hand falls by <b>${num(n)}</b>${n < d.qty ? ` · ${num(d.qty - n)} not collected return to available stock` : ""}.</p>`;
        },
        request: (f) => ({ quantity: Number(f.quantity) }),
      };
    },
  },
  receive: {
    title: "Confirm shelter receipt",
    attest: "The receiving shelter acknowledged exactly this quantity.",
    build(d) {
      const outstanding = S.board.sites[d.site]?.quantity;
      return {
        hint: "Enter the quantity the shelter actually received. A partial receipt keeps the rest in transit with the volunteer until a further receipt, a redirect or a return is confirmed.",
        html: summary(d) + qtyField("quantity", "Blankets received by the shelter", d.remaining, d.remaining, `Still with the volunteer: ${num(d.remaining)} · shelter's outstanding request: ${outstanding ?? "unknown"}.`) + `<div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { quantity: ["positive"] },
        extra: bounded("quantity", 1, d.remaining, `Enter 1 to ${d.remaining} (still in transit).`),
        preview(form) {
          const n = asInt(form.elements.quantity.value);
          if (n === null || n < 1) return "";
          const left = d.remaining - n;
          const over = outstanding !== undefined && n > outstanding;
          return `<p>${left > 0 ? `Partial receipt: <b>${num(left)}</b> stay in transit. The delivery is not completed.` : "Receipt completes the delivery."} Outstanding request ${num(outstanding)} → <b>${num(Math.max((outstanding ?? 0) - n, 0))}</b>.</p>${over ? `<p class="warn-line">${icon("alert")} This is more than the shelter's outstanding request. The server will refuse it: record what the shelter accepted, then redirect or return the rest.</p>` : ""}`;
        },
        request: (f) => ({ quantity: Number(f.quantity) }),
      };
    },
  },
  cancel: {
    title: "Cancel reservation",
    attest: "The pickup did not happen. The blankets are still at the collection centre.",
    build(d) {
      return {
        hint: "Releases the reservation before pickup. A shared pickup reopens for other volunteers while its deadline is ahead.",
        html: summary(d) + reasonField(false, "Volunteer withdrew"),
        spec: { reason: ["optionalReason"] },
        request: (f) => ({ reason: f.reason?.trim() || undefined }),
      };
    },
  },
  adjust: {
    title: "Reduce reservation",
    attest: "The coordinator approved this change to committed inventory.",
    build(d) {
      return {
        hint: "Lower the reserved quantity before pickup, for example after the shelter reduced its requirement. The difference returns to available stock in the same update. To release all of it, cancel the reservation.",
        html: summary(d) + qtyField("quantity", "New reserved quantity", d.qty - 1, "", `Currently reserved: ${num(d.qty)}.`) + reasonField(true) + `<div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { quantity: ["positive"], reason: ["reason"] },
        extra: bounded("quantity", 1, d.qty - 1, `Enter 1 to ${d.qty - 1}. To release everything, cancel instead.`),
        preview(form) {
          const n = asInt(form.elements.quantity.value);
          return n && n < d.qty ? `<p>Releases <b>${num(d.qty - n)}</b> at ${safe(hubName(d.hub))}.</p>` : "";
        },
        request: (f) => ({ quantity: Number(f.quantity), reason: f.reason.trim() }),
      };
    },
  },
  review: {
    title: "Review expired reservation",
    attest: "I checked where the goods physically are before choosing.",
    build(d) {
      return {
        hint: "The pickup deadline passed without a pickup confirmation. A missed confirmation does not prove the goods stayed at the centre: check first. Nothing has been released automatically.",
        html: summary(d) + `<fieldset class="choice"><legend>Where are the goods now?</legend>
          <label class="tick"><input type="radio" name="outcome" value="not_collected"><span><b>Still at the collection centre.</b> Release the reservation. A shared pickup is marked expired and can be reopened.</span></label>
          <label class="tick"><input type="radio" name="outcome" value="collected"><span><b>The volunteer collected them.</b> Record the late pickup; the load becomes in transit.</span></label>
        </fieldset>` + reasonField(false),
        spec: { outcome: ["choice"], reason: ["optionalReason"] },
        request: (f) => ({ outcome: f.outcome, reason: f.reason?.trim() || undefined }),
      };
    },
  },
  redirect: {
    title: "Redirect load (coordinator approval)",
    attest: "The coordinator approved this change of destination with the volunteer and the new shelter.",
    build(d) {
      const alts = d.alternatives || [];
      const fits = alts.filter((a) => a.fits);
      const list = alts.length
        ? `<ul class="plain-list alt-list">${alts.map((a) => `<li><b>${safe(a.name)}</b> <span class="muted small">· room for ${num(a.room)} · receive by ${when(a.until)}</span> ${a.fits ? '<span class="badge rs-ok">Fits</span>' : '<span class="badge rs-warn">Too small</span>'}</li>`).join("")}</ul>`
        : `<p class="muted small">No other shelter has a current, verified request.</p>`;
      return {
        hint: `The goods stay with the volunteer until a shelter confirms receipt. Redirecting never marks anything delivered. Candidates are shelters with current verified requests and room for all ${num(d.remaining)} still in transit.`,
        html: summary(d) + `<h3 class="form-sub">Verified alternatives</h3>${list}` +
          (fits.length
            ? `<label>New destination<select name="site"><option value="">Choose a shelter</option>${fits.map((a) => `<option value="${safe(a.key)}">${safe(a.name)} · room for ${num(a.room)}</option>`).join("")}</select></label>
               ${dateField("arrival", "Expected arrival at the new shelter", "Must be before that shelter's receive-by time and within the volunteer's availability.")}
               ${reasonField(true)}`
            : `<p class="inline-note">${icon("info")} <span>No destination fits. Approve a return to the collection centre instead.</span></p>
               <div class="controls"><button type="button" class="btn primary" data-switch="return_start">Approve return instead</button></div>`),
        blocked: !fits.length,
        spec: { site: ["required"], arrival: ["future"], reason: ["reason"] },
        extra(form, errs) {
          const a = alts.find((x) => x.key === form.elements.site?.value);
          const v = form.elements.arrival?.value;
          return a && v && !errs.arrival && istDate(v) > new Date(a.until) ? { arrival: `Arrive before ${when(a.until)}.` } : {};
        },
        request: (f) => ({ site: f.site, arrival: f.arrival, reason: f.reason.trim() }),
      };
    },
  },
  return_start: {
    title: "Approve return to collection centre",
    attest: "The coordinator approved returning these goods to the collection centre.",
    build(d) {
      return {
        hint: `The ${num(d.remaining)} blankets still with the volunteer go back to ${safe(hubName(d.hub))}. Custody stays with the volunteer until the centre confirms the physical return.`,
        html: summary(d) + reasonField(true),
        spec: { reason: ["reason"] },
        request: (f) => ({ reason: f.reason.trim() }),
      };
    },
  },
  return: {
    title: "Confirm physical return",
    attest: "These blankets are physically back at the collection centre.",
    build(d) {
      return {
        hint: "Enter what physically arrived back. The centre is flagged for a fresh count; returned blankets are not available again until it is recounted.",
        html: summary(d) + qtyField("quantity", "Blankets returned", d.remaining, d.remaining, `Still with the volunteer: ${num(d.remaining)}.`) + reasonField(false),
        spec: { quantity: ["positive"], reason: ["optionalReason"] },
        extra: bounded("quantity", 1, d.remaining, `Enter 1 to ${d.remaining}.`),
        request: (f) => ({ quantity: Number(f.quantity), reason: f.reason?.trim() || undefined }),
      };
    },
  },
};

// ------------------------------------------------------------------ pickups and volunteers
function pickupSummary(p) {
  return `<dl class="summary">
    <div><dt>Pickup</dt><dd>${safe(p.id)}</dd></div>
    <div><dt>From</dt><dd>${safe(p.hub_name)}</dd></div>
    <div><dt>To</dt><dd>${safe(p.site_name)}</dd></div>
    <div><dt>Blankets</dt><dd>${num(p.quantity)}</dd></div>
    <div><dt>Collect by · deliver by</dt><dd>${when(p.pickup_by)} · ${when(p.deliver_by)}</dd></div>
    <div><dt>Status</dt><dd>${safe(p.display)} <span class="muted small">· revision ${num(p.rev)}</span></dd></div>
  </dl>`;
}
const pickupRow = (id) => S.board.ops.pickups.find((p) => p.id === id);

// Shown on every assignment form. Ticking it is only meaningful when the server says the journey cannot be confirmed from the records;
// it never overrides a deadline or distance the records show cannot be met, nor stock, custody or capacity.
const manualVerify = () => `<details class="manual-verify"><summary>The journey cannot be confirmed from the records</summary>
            <p class="small muted">Journey distance, deadlines, the vehicle and the account are checked for every assignment. Where a fact is missing (a travel time, a confirmed starting point, an unlinked account) you may assign only after checking it yourself. This is recorded with your code and the reason below. It never overrides a deadline or distance the records show cannot be met, and never overrides stock, custody or capacity.</p>
            <label class="check"><input type="checkbox" name="mv_confirm" value="yes"> I have verified this journey myself</label>
            <label>How did you verify it?<input name="mv_reason" maxlength="160" autocomplete="off" placeholder="e.g. Spoke to the volunteer; they confirmed the start point and route"></label>
          </details>`;

const PICKUP = {
  pickup: {
    title: "Post shared pickup",
    attest: "I confirmed this pickup with the collection centre and the receiving shelter.",
    build(key) {
      const b = S.board;
      const preset = b.sites[key] ? key : "";
      const hubOpts = Object.entries(b.hubs).map(([k, h]) => `<option value="${safe(k)}" ${h.issue ? "disabled" : ""}>${safe(h.name)} · ${h.issue ? safe(h.issue) : `${num(h.free - h.posted)} unposted`}</option>`).join("");
      const siteOpts = Object.entries(b.sites).map(([k, s]) => `<option value="${safe(k)}" ${k === preset ? "selected" : ""} ${s.issue ? "disabled" : ""}>${safe(s.name)} · ${s.issue ? safe(s.issue) : `${num(s.free - s.posted)} uncovered`}</option>`).join("");
      return {
        hint: "A shared pickup is visible to every eligible volunteer. Nothing is reserved until one volunteer claims it; only one claim can succeed.",
        html: `<label>Collection centre<select name="hub"><option value="">Choose a collection centre</option>${hubOpts}</select></label>
          <label>Destination shelter<select name="site"><option value="">Choose a shelter request</option>${siteOpts}</select></label>
          <label>Blankets<input name="quantity" type="number" inputmode="numeric" min="1" step="1"></label>
          ${dateField("pickup_by", "Collect by", "After this deadline an unclaimed pickup cannot be claimed; a claimed one needs a custody review.")}
          ${dateField("deliver_by", "Deliver by")}
          <div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { hub: ["required"], site: ["required"], quantity: ["positive"], pickup_by: ["future"], deliver_by: ["future"] },
        extra(form, errs) {
          const out = {};
          const h = b.hubs[form.elements.hub.value], s = b.sites[form.elements.site.value];
          const n = asInt(form.elements.quantity.value);
          const pb = form.elements.pickup_by.value, db = form.elements.deliver_by.value;
          if (h && n !== null && n > h.free - h.posted) out.quantity = `Only ${h.free - h.posted} at this centre are neither reserved nor posted.`;
          else if (s && n !== null && n > s.free - s.posted) out.quantity = `Only ${s.free - s.posted} of this request are neither committed nor posted.`;
          if (pb && db && !errs.deliver_by && istDate(db) <= istDate(pb)) out.deliver_by = "Deliver-by must follow collect-by.";
          if (h && pb && !errs.pickup_by && istDate(pb) > new Date(h.until)) out.pickup_by = `Collect before the centre's count expires (${when(h.until)}).`;
          if (s && db && !out.deliver_by && !errs.deliver_by && istDate(db) > new Date(s.until)) out.deliver_by = `Deliver before the shelter's receive-by time (${when(s.until)}).`;
          return out;
        },
        preview(form) {
          const h = b.hubs[form.elements.hub.value], s = b.sites[form.elements.site.value];
          if (!h || !s) return "";
          return `<p>${safe(h.name)}: <b>${num(h.free)}</b> unreserved, ${num(h.posted)} already posted · ${safe(s.name)}: <b>${num(s.free)}</b> uncommitted, ${num(s.posted)} already posted.</p>`;
        },
        request: (f) => ({ hub: f.hub, site: f.site, quantity: Number(f.quantity), pickup_by: f.pickup_by, deliver_by: f.deliver_by }),
      };
    },
  },
  assign: {
    title: "Assign a volunteer",
    attest: "The volunteer agreed to collect this load before the collection deadline.",
    build(id, preset = {}) {
      const p = pickupRow(id);
      if (!p) return null;
      // Route Intelligence opens this form for a particular volunteer; otherwise the first eligible code is offered.
      const code = preset.ref || p.eligible[0] || "";
      return {
        hint: "Volunteers normally claim pickups themselves. Assigning one on their behalf is recorded with your code and your reason. The same checks as a claim apply.",
        html: pickupSummary(p) + `<label>Volunteer code<input name="driver" maxlength="50" autocomplete="off" value="${safe(code)}"></label>${reasonField(true)}
          ${p.blockers.length ? `<p class="warn-line">${icon("alert")} ${safe(p.blockers.join(" · "))}</p>` : ""}
          ${manualVerify()}
          <div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { driver: ["code"], reason: ["reason"] },
        preview(form) {
          const c = form.elements.driver.value.trim().toLocaleLowerCase();
          if (!c) return "";
          const v = S.board.volunteers[c];
          if (!v) return `<p class="warn-line">${icon("alert")} No availability is registered for ${safe(c)}. Register availability first.</p>`;
          return p.eligible.includes(c)
            ? `<p>${icon("check")} ${safe(c)} is eligible: capacity ${num(v.capacity)}, available until ${when(v.until)}.</p>`
            : `<p class="warn-line">${icon("alert")} ${safe(c)} is not currently eligible (capacity ${num(v.capacity)}, available until ${when(v.until)}${S.board.trips[c] ? ", already on a delivery" : ""}).</p>`;
        },
        rev: { field: "pickup_rev", value: p.rev, get: pickupRev(id) },
        request: (f) => ({ pickup: id, driver: f.driver.trim(), reason: f.reason.trim(),
          manual_verification: f.mv_confirm ? { confirmed: true, reason: (f.mv_reason || "").trim() } : undefined }),
      };
    },
  },
  journey_assign: {
    title: "Assign a multi-stop trip",
    attest: "The volunteer agreed to collect all of these loads in one trip and to deliver them in the order shown.",
    build(code, preset = {}) {
      const ids = String(preset.ref || "").split(",").filter(Boolean);
      const rows = ids.map(pickupRow);
      if (rows.length < 2 || rows.some((p) => !p || p.status !== "open")) return null; // a pickup was claimed or removed since the plan was drawn
      const total = rows.reduce((n, p) => n + p.quantity, 0);
      return {
        hint: "One volunteer collects every load at once and delivers them in this order. The server checks capacity, every deadline and the volunteer's shift for the whole trip, and reserves all of it or none of it.",
        html: `<dl class="summary"><div><dt>Volunteer</dt><dd>${safe(code)}</dd></div><div><dt>Collect from</dt><dd>${safe(rows[0].hub_name)}</dd></div>
            <div><dt>Total</dt><dd>${num(total)} blankets in ${num(rows.length)} stops</dd></div></dl>
          <ol class="mt-stops" aria-label="Delivery order">${rows.map((p) => `<li><span><b>${safe(p.site_name)}</b> <span class="muted small">${num(p.quantity)} blankets · pickup ${safe(p.id)} · deliver by ${when(p.deliver_by)}</span></span></li>`).join("")}</ol>
          ${reasonField(true)}
          ${manualVerify()}
          <div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { reason: ["reason"] },
        preview(form) {
          const v = S.board.volunteers[code];
          if (!v) return `<p class="warn-line">${icon("alert")} No availability is registered for ${safe(code)}.</p>`;
          return v.capacity >= total
            ? `<p>${icon("check")} ${safe(code)} carries ${num(v.capacity)}; this trip needs ${num(total)}. Available until ${when(v.until)}.</p>`
            : `<p class="warn-line">${icon("alert")} ${safe(code)} carries ${num(v.capacity)} but the trip is ${num(total)}; loads cannot be split.</p>`;
        },
        request: (f) => ({ driver: code, pickups: ids, reason: f.reason.trim(),
          manual_verification: f.mv_confirm ? { confirmed: true, reason: (f.mv_reason || "").trim() } : undefined }),
      };
    },
  },
  journey_pick: {
    title: "Confirm the whole trip was collected",
    attest: "The volunteer has physically collected every load of this trip from the collection centre.",
    build(jid) {
      const rows = S.board.ops.deliveries.filter((d) => d.journey === jid && d.custody === "reserved" && !d.closed_record).sort((a, b) => (a.seq || 0) - (b.seq || 0));
      if (!rows.length) return null;
      const total = rows.reduce((n, d) => n + d.qty, 0);
      return {
        hint: "Every load of the trip is recorded as collected in one step, and the collection centre's count falls by the trip's total. Receipts are still confirmed at each shelter separately.",
        html: `<dl class="summary"><div><dt>Trip</dt><dd>${safe(jid)}</dd></div><div><dt>Volunteer</dt><dd>${safe(rows[0].driver)}</dd></div><div><dt>From</dt><dd>${safe(hubName(rows[0].hub))}</dd></div>
            <div><dt>Collected</dt><dd>${num(total)} blankets in ${num(rows.length)} loads</dd></div></dl>
          <ol class="mt-stops" aria-label="Delivery order">${rows.map((d) => `<li><span><b>${safe(siteName(d.site))}</b> <span class="muted small">${num(d.qty)} blankets · ${safe(d.id)}</span></span></li>`).join("")}</ol>`,
        spec: {},
        request: () => ({ journey: jid, driver: rows[0].driver }),
      };
    },
  },
  reallocate: {
    title: "Reallocate before collection",
    attest: "The new volunteer agreed to collect this load, and the volunteer who held it has been told.",
    build(did, preset = {}) {
      const d = S.board.ops.deliveries.find((x) => x.id === did && x.custody === "reserved" && !x.closed_record);
      if (!d || d.journey) return null; // collected goods are never reallocated; a trip stop is released with its whole trip
      return {
        hint: "The load is released from its volunteer and reserved for the new one in a single update, so it is never held twice and never left unheld. Every check an assignment has is repeated for the new volunteer. Collected goods cannot be reallocated.",
        html: `<dl class="summary"><div><dt>Delivery</dt><dd>${safe(d.id)}</dd></div><div><dt>Held by</dt><dd>${safe(d.driver)}</dd></div>
            <div><dt>Load</dt><dd>${num(d.qty)} blankets from ${safe(hubName(d.hub))} to ${safe(siteName(d.site))}</dd></div></dl>
          <label>New volunteer code<input name="driver" maxlength="50" autocomplete="off" value="${safe(preset.ref || "")}"></label>${reasonField(true)}
          ${manualVerify()}
          <div id="preview" class="preview" aria-live="polite"></div>`,
        spec: { driver: ["code"], reason: ["reason"] },
        preview(form) {
          const c = form.elements.driver.value.trim().toLocaleLowerCase();
          if (!c) return "";
          if (c === d.driver) return `<p class="warn-line">${icon("alert")} ${safe(c)} already holds this load.</p>`;
          const v = S.board.volunteers[c];
          if (!v) return `<p class="warn-line">${icon("alert")} No availability is registered for ${safe(c)}.</p>`;
          return v.capacity >= d.qty
            ? `<p>${icon("check")} ${safe(c)} carries ${num(v.capacity)} and is available until ${when(v.until)}. Deadlines and the route are checked when you confirm.</p>`
            : `<p class="warn-line">${icon("alert")} ${safe(c)} carries ${num(v.capacity)}; this load is ${num(d.qty)}.</p>`;
        },
        rev: { field: "delivery_rev", value: d.rev, get: tripRev(did) },
        request: (f) => ({ delivery: did, driver: f.driver.trim(), reason: f.reason.trim(),
          manual_verification: f.mv_confirm ? { confirmed: true, reason: (f.mv_reason || "").trim() } : undefined }),
      };
    },
  },
  pickup_cancel: {
    title: "Cancel shared pickup",
    attest: "The coordinator approved cancelling this pickup.",
    build(id) {
      const p = pickupRow(id);
      if (!p) return null;
      return {
        hint: p.status === "reserved"
          ? `Volunteer ${p.assigned} holds this pickup. Cancelling releases the reservation in the same update. Collected goods cannot be cancelled: redirect or return them.`
          : "Removes the pickup from every volunteer's list.",
        html: pickupSummary(p) + reasonField(true),
        spec: { reason: ["reason"] },
        rev: { field: "pickup_rev", value: p.rev, get: pickupRev(id) },
        request: (f) => ({ pickup: id, reason: f.reason.trim() }),
      };
    },
  },
  reopen: {
    title: "Reopen pickup",
    attest: "The collection centre and shelter confirmed the new deadlines.",
    build(id) {
      const p = pickupRow(id);
      if (!p) return null;
      return {
        hint: "Gives an expired pickup new deadlines. Stock, demand and windows are checked again; nothing is reserved until a volunteer claims it.",
        html: pickupSummary(p) + dateField("pickup_by", "New collect-by") + dateField("deliver_by", "New deliver-by") + reasonField(true),
        spec: { pickup_by: ["future"], deliver_by: ["future"], reason: ["reason"] },
        extra(form, errs) {
          const pb = form.elements.pickup_by.value, db = form.elements.deliver_by.value;
          return pb && db && !errs.deliver_by && istDate(db) <= istDate(pb) ? { deliver_by: "Deliver-by must follow collect-by." } : {};
        },
        rev: { field: "pickup_rev", value: p.rev, get: pickupRev(id) },
        request: (f) => ({ pickup: id, pickup_by: f.pickup_by, deliver_by: f.deliver_by, reason: f.reason.trim() }),
      };
    },
  },
  available: {
    title: "Register availability",
    attest: "The volunteer confirmed this availability and carrying capacity.",
    build(key) {
      const code = key || (S.watch || "").trim();
      const v = S.board.volunteers[code.toLocaleLowerCase()];
      return {
        hint: "Eligible volunteers can claim shared pickups that fit their capacity and availability. Use a volunteer code, never a name or phone number.",
        html: `<label>Volunteer code<input name="driver" maxlength="50" autocomplete="off" value="${safe(code)}"></label>
          <label>Carrying capacity (blankets)<input name="quantity" type="number" inputmode="numeric" min="1" step="1" value="${v ? v.capacity : ""}"></label>
          ${dateField("until", "Available until", "", v ? istValue(v.until) : "")}`,
        spec: { driver: ["code"], quantity: ["positive"], until: ["future"] },
        request: (f) => ({ driver: f.driver.trim(), quantity: Number(f.quantity), until: f.until }),
      };
    },
  },
  unavailable: {
    title: "Withdraw availability",
    attest: "The volunteer is no longer available for new pickups.",
    build(code) {
      const v = S.board.volunteers[code];
      if (!v) return null;
      return {
        hint: S.board.trips[code] ? "An active delivery is not affected. Cancel or complete it separately." : "The volunteer stops appearing as eligible for shared pickups.",
        html: `<dl class="summary"><div><dt>Volunteer</dt><dd>${safe(code)}</dd></div><div><dt>Capacity</dt><dd>${num(v.capacity)}</dd></div><div><dt>Available until</dt><dd>${when(v.until)}</dd></div></dl>`,
        spec: {},
        request: () => ({ driver: code }),
      };
    },
  },
};

// Build a Phase 3 form. Returns null when the target record is gone.
export function buildWorkflow(action, key, preset = {}) {
  if (DELIVERY[action]) {
    const d = activeRow(key);
    if (!d || !(d.next || []).includes(action)) return null;
    const spec = DELIVERY[action].build(d);
    return {
      ...spec,
      title: DELIVERY[action].title,
      attest: DELIVERY[action].attest,
      rev: { field: "delivery_rev", value: d.rev, get: tripRev(d.id) },
      request: (f) => ({ driver: d.driver, delivery: d.id, ...spec.request(f) }),
    };
  }
  if (PICKUP[action]) {
    const spec = PICKUP[action].build(key, preset);
    return spec && { ...spec, title: PICKUP[action].title, attest: PICKUP[action].attest };
  }
  return null;
}

export const WORKFLOW_ACTIONS = new Set([...Object.keys(DELIVERY), ...Object.keys(PICKUP)]);

// Plain-language follow-up for each server reason code.
export const REASON_HELP = {
  stale_revision: "The board changed while this form was open.",
  pickup_changed: "This pickup changed while the form was open.",
  delivery_changed: "This delivery changed while the form was open, for example another receipt or step was already recorded.",
  pickup_claimed: "Nothing was reserved for you. Close this form and choose another pickup.",
  already_yours: "You already hold this pickup. Nothing changed.",
  invalid_transition: "This step is no longer possible in the current state. Close the form to see the latest status.",
  not_found: "The record is no longer on the board. Close the form and review the latest board.",
  insufficient_stock: "Not enough unreserved stock. Lower the quantity or recount the centre.",
  insufficient_demand: "The shelter's request cannot take this quantity.",
  reconciliation_required: "A linked count or request needs reconciliation first.",
  volunteer_unavailable: "Register or extend the volunteer's availability first.",
  volunteer_busy: "Finish or cancel the volunteer's active delivery first.",
  capacity: "The volunteer's registered capacity is too small for this pickup.",
  window: "The deadlines do not fit the current count or request windows.",
  expired: "The deadline passed. Use the expired-reservation review instead.",
  invariant: "The server refused a change that would break an inventory rule. Nothing was saved.",
  request_id_reused: "An earlier submission from this form was already saved before its reply was lost, so the changed entries were not applied. Close the form, check the latest board, and open a new form only if another change is still needed.",
  contention: "Several updates arrived at once. Nothing was saved; confirm again.",
  journey_infeasible: "The route, deadlines or shift cannot be met as things stand. Nothing was reserved. Choose another volunteer or a different set of pickups.",
  manual_verification_required: "A fact the trip depends on is not in the records. Verify it yourself, tick the confirmation and say how you checked it.",
  gate_stale: "The records changed while the trip was being checked. Nothing was reserved; confirm again.",
  journey_hubs: "Every stop of one trip must be collected at the same collection point.",
  journey: "A trip has two to six different pickups.",
  stale_proposal: "The records changed after this revised plan was drawn. Review the latest one.",
};
// Codes after which the same form cannot succeed without closing it.
// request_id_reused: the server only keeps receipts of COMMITTED writes, so the
// first submission from this form was applied. Re-sending the edited form under
// a fresh ID would apply a second, stale intention; the user must start again.
export const TERMINAL = new Set(["pickup_claimed", "already_yours", "invalid_transition", "not_found", "request_id_reused"]);
