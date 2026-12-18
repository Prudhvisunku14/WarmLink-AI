// Shared delivery and pickup rendering for Volunteer Centre, Delivery Tracking,
// Shelter Requests and Collection Centres. The buttons offered for a delivery
// are exactly the commands the backend reports as allowed (`next`, from
// app/plan.py ALLOWED); the backend still re-checks every one.
import { safe, num, when, icon } from "../util.js";
import { stateBadge } from "../components.js";
import { S, settings } from "../store.js";

const hubName = (d) => S.board.hubs[d.hub]?.name || d.hub_name || d.hub;
const siteName = (d) => S.board.sites[d.site]?.name || d.site_name || d.site;
const btn = (action, label, key, cls = "") => `<button type="button" class="btn ${cls}" data-action="${action}" data-key="${safe(key)}">${label}</button>`;

const STEP = {
  pick: ["Confirm pickup", "primary"],
  review: ["Review expired reservation", "primary"],
  receive: ["Confirm receipt", "primary"],
  adjust: ["Reduce reservation", ""],
  cancel: ["Cancel reservation", ""],
  redirect: ["Redirect (approval)", ""],
  return_start: ["Approve return", ""],
  return: ["Confirm return", ""],
};
const ORDER = ["review", "pick", "receive", "return", "redirect", "return_start", "adjust", "cancel"];

// The stops of one multi-stop trip, in delivery order, as the board lists them.
const stopsOf = (d) => S.board.ops.deliveries.filter((x) => d.journey && x.journey === d.journey && !x.closed_record).sort((a, c) => (a.seq || 0) - (c.seq || 0));
// Steps on a stop are addressed by delivery id (the volunteer has several deliveries); an ordinary delivery by the volunteer's code.
const target = (d) => (d.journey ? d.id : d.driver);

export function nextActions(d) {
  const b = S.board;
  if (d.state === "open" && d.kind === "route") {
    return [
      d.eligible ? btn("reserve", `Reserve ${num(d.qty)}`, d.driver, "primary") : "",
      btn("ride", "Edit route", d.driver),
      btn("withdraw", "Withdraw", d.driver),
    ].join("");
  }
  if (d.next) {
    let steps = ORDER.filter((a) => d.next.includes(a));
    // While a reconciliation is open on a moving load, receipt, redirect and return are the options.
    if (d.custody === "returning") steps = steps.filter((a) => a === "return");
    const primary = steps[0];
    const trip = stopsOf(d);
    const first = d.journey && d.custody === "reserved" && trip.filter((x) => x.custody === "reserved")[0]?.id === d.id;
    const whole = first && trip.filter((x) => x.custody === "reserved").length > 1 ? btn("journey_pick", `Confirm the whole trip collected (${trip.filter((x) => x.custody === "reserved").length} loads)`, d.journey, "primary") : "";
    const html = whole + steps.map((a) => btn(a, STEP[a][0], target(d), a === primary && !whole ? "primary" : "")).join("");
    const fix = d.custody === "reserved" && b.hubs[d.hub]?.issue === "Reported below commitments" ? btn("count", "Recount centre", d.hub) : "";
    return html + fix;
  }
  if (d.state === "returned" && b.hubs[d.hub]?.recount) return btn("count", "Recount centre", d.hub, "primary");
  return "";
}

function quantities(d) {
  if (d.kind === "route" || d.state === "withdrawn") return "";
  if (d.custody === "reserved") {
    return `<p class="small"><b>${num(d.qty)}</b> reserved${d.reserved_qty && d.reserved_qty !== d.qty ? ` (originally ${num(d.reserved_qty)})` : ""}${d.capacity ? ` · capacity ${num(d.capacity)}` : ""}</p>`;
  }
  const picked = d.qty ?? 0;
  const got = d.delivered ?? (d.state === "delivered" ? picked : 0);
  const back = d.returned ?? (d.state === "returned" ? picked : 0);
  const left = d.remaining ?? 0;
  if (d.state === "cancelled") return `<p class="small">${num(picked)} released before pickup</p>`;
  // Conservation, shown: picked = delivered + still in transit + returned.
  return `<p class="conserve small" aria-label="Picked up ${picked}, delivered ${got}, still in transit ${left}, returned ${back}">
    <span><b>${num(picked)}</b> picked up</span> = <span><b>${num(got)}</b> delivered</span> + <span><b>${num(left)}</b> in transit</span> + <span><b>${num(back)}</b> returned</span></p>`;
}

function timeline(d) {
  if (d.events?.length) {
    return `<details class="events"><summary>History (${d.events.length})</summary><ol class="timeline">${d.events.map((e) =>
      `<li><b>${safe(label(e.from))} → ${safe(label(e.to))}</b>${e.qty !== null && e.qty !== undefined ? ` · ${num(e.qty)}` : ""} <span class="muted">${when(e.time)} · ${safe(e.by)}</span>${e.note ? `<br><span class="muted small">${safe(e.note)}</span>` : ""}${e.reason && e.reason !== e.note ? `<br><span class="muted small">Reason: ${safe(e.reason)}</span>` : ""}</li>`).join("")}</ol></details>`;
  }
  const steps = [];
  if (d.claimed) steps.push(["Reserved", d.claimed]);
  if (d.picked) steps.push(["Picked up", d.picked]);
  if (d.closed) steps.push([{ delivered: "Received", cancelled: "Cancelled", withdrawn: "Withdrawn", returned: "Returned" }[d.backend] || "Closed", d.closed]);
  if (!steps.length) return "";
  return `<ol class="timeline">${steps.map(([k, v]) => `<li><b>${k}</b> <span class="muted">${when(v)}</span></li>`).join("")}</ol>`;
}

const label = (status) => {
  const key = Object.entries(S.board.ops.states).find(([, v]) => v.status === status)?.[0];
  return key ? S.board.ops.states[key].label : String(status || "").replace(/_/g, " ").toLowerCase();
};

export function deliveryCard(d) {
  const states = S.board.ops.states;
  const actions = nextActions(d);
  const isRoute = d.kind === "route" || d.backend === "withdrawn";
  const amount = isRoute
    ? `<p class="small">${d.state === "open" ? `${d.eligible ? `${num(d.qty)} suggested` : "No load matched"} · ` : ""}capacity ${num(d.capacity)} · Blankets</p>`
    : quantities(d);
  const deadline = d.custody === "reserved" && d.expires
    ? `<p class="small ${d.expired ? "warn-text" : "muted"}">${d.expired ? `${icon("alert")} Pickup deadline passed ${when(d.expires)}` : `Collect by ${when(d.expires)}`}</p>`
    : `<p class="muted small">Departure ${when(d.depart)} · arrival ${when(d.arrival)}</p>`;
  const redirected = (d.redirects || []).map((r) => `<p class="muted small">${icon("arrow")} Redirected ${num(r.qty)} from ${safe(S.board.sites[r.from]?.name || r.from)} · ${when(r.time)} · ${safe(r.reason)}</p>`).join("");
  return `<article class="dl-card ${d.state === "reconcile" ? "rec-attn" : ""}">
    <div class="rec-head"><div><h3>${safe(d.id || d.driver)}</h3><p class="muted small">${isRoute ? "Route offer" : d.journey ? `Stop ${num(d.seq)} of ${num(stopsOf(d).length)} · trip ${safe(d.journey)}` : "Delivery"}${d.pickup ? ` · pickup ${safe(d.pickup)}` : ""}${d.route && d.route !== d.id ? ` · route ${safe(d.route)}` : ""} · volunteer <b>${safe(d.driver)}</b></p></div>${stateBadge(d.state, states)}</div>
    <p class="dl-path"><span>${safe(hubName(d))}</span>${icon("arrow")}<span>${safe(siteName(d))}</span></p>
    ${amount}
    ${deadline}
    ${redirected}
    ${d.issue ? `<p class="warn-line">${icon("alert")} ${safe(d.issue)}${d.custody && d.custody !== "reserved" && d.state === "reconcile" ? " Custody: the goods are still with the volunteer." : ""}</p>` : ""}
    ${timeline(d)}
    ${actions ? `<div class="controls">${actions}</div>` : ""}
  </article>`;
}

// ------------------------------------------------------------------ shared pickups
const PICKUP_BADGE = {
  open: ["○", "st-open", "Open · claimable"],
  lapsed: ["▲", "st-reconcile", "Not claimed in time"],
  reserved: ["◆", "st-reserved", "Claimed"],
  collected: ["▶", "st-transit", "Collected"],
  closed: ["✓", "st-delivered", "Closed"],
  cancelled: ["✕", "st-closed", "Cancelled"],
  expired: ["▲", "st-closed", "Expired"],
};
export function pickupBadge(p) {
  const [mark, cls, text] = PICKUP_BADGE[p.display] || ["○", "st-closed", p.display];
  return `<span class="badge ${cls}"><span aria-hidden="true">${mark}</span> ${text}</span>`;
}

export function pickupCard(p, opts = {}) {
  const me = (S.watch || "").trim().toLocaleLowerCase();
  const mine = me && p.assigned === me;
  const eligibleMe = me && p.eligible.includes(me);
  let actions = "";
  if (p.status === "open" && !p.lapsed) {
    // Only a volunteer claims a pickup, for themselves. A Duty Officer can assign one: a separate action with a recorded reason.
    actions += btn("assign", "Assign volunteer", p.id);
  }
  if (opts.coordinator) {
    if (p.lapsed || p.status === "expired") actions += btn("reopen", "Reopen", p.id);
    if (["open", "reserved", "expired"].includes(p.status)) actions += btn("pickup_cancel", "Cancel pickup", p.id);
  }
  const who = p.status === "open"
    ? `<p class="muted small">${num(p.eligible.length)} eligible volunteer${p.eligible.length === 1 ? "" : "s"}${me ? ` · ${eligibleMe ? "<b>you are eligible</b>" : "you are not eligible now"}` : ""}</p>`
    : p.assigned ? `<p class="muted small">Held by <b>${safe(p.assigned)}</b>${mine ? " (you)" : ""}${p.delivery ? ` · delivery ${safe(p.delivery)}` : ""}</p>` : "";
  return `<article class="dl-card ${p.display === "lapsed" ? "rec-attn" : ""}">
    <div class="rec-head"><div><h3>${safe(p.id)}</h3><p class="muted small">Shared pickup · revision ${num(p.rev)}</p></div>${pickupBadge(p)}</div>
    <p class="dl-path"><span>${safe(p.hub_name)}</span>${icon("arrow")}<span>${safe(p.site_name)}</span></p>
    <p class="small"><b>${num(p.quantity)}</b> blankets · collect by ${when(p.pickup_by)} · deliver by ${when(p.deliver_by)}</p>
    ${who}
    ${p.blockers.length ? `<p class="warn-line">${icon("alert")} ${safe(p.blockers.join(" · "))}</p>` : ""}
    ${actions ? `<div class="controls">${actions}</div>` : ""}
  </article>`;
}
