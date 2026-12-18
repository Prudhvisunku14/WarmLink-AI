// Volunteer Management (Duty Officer): every volunteer on the board, their
// availability, route offers, assignments and deliveries, plus registered volunteer
// accounts. Codes only, never names or phone numbers. Volunteers themselves use
// their own dashboard; this is the coordinator's view.
import { $, safe, num, icon, when } from "../util.js";
import { emptyState, skeleton, boardError, sectionHead, origin } from "../components.js";
import { deliveryCard, pickupCard } from "./delivery-ui.js";
import { S } from "../store.js";
import { accountsPanel, click as accountClick } from "./approvals.js";

export const meta = {
  title: "Volunteer Management",
  sub: "Registered volunteers, availability, assignments and deliveries. Volunteers are identified by code only.",
};

const SECTIONS = {
  pickups: { label: "Shared pickups", help: "Open pickups every eligible volunteer can see. Only one volunteer can claim each one; if someone claims it first you are told at once and nothing is reserved for you." },
  available: { label: "Route offers", help: "Confirmed route offers with a planner-suggested load. Reserve once the volunteer accepts." },
  mine: { label: "My active", help: "Reserved, in-transit and returning deliveries for your volunteer code." },
  upcoming: { label: "Awaiting pickup", help: "Reserved loads waiting for physical pickup. Confirm the pickup when the load leaves the centre." },
  transit: { label: "In transit", help: "Picked up and on the way, including partly delivered and returning loads. Record exactly what the shelter acknowledges." },
  completed: { label: "Completed", help: "Deliveries the shelter confirmed in full." },
  cancelled: { label: "Cancelled · returned", help: "Cancelled reservations, withdrawn route offers and returned loads." },
};
let section = "pickups";
let scope = "all";

const me = () => (S.watch || "").trim().toLocaleLowerCase();

function lists() {
  const all = S.board.ops.deliveries;
  const mine = (d) => scope === "all" || !me() || d.driver === me();
  const pickups = S.board.ops.pickups.filter((p) => p.status === "open" && (scope === "all" || !me() || p.eligible.includes(me())));
  return {
    pickups,
    available: all.filter((d) => d.state === "open" && d.kind === "route" && mine(d)),
    mine: me() ? all.filter((d) => d.driver === me() && ["reserved", "moving", "returning"].includes(d.custody)) : [],
    upcoming: all.filter((d) => d.custody === "reserved" && mine(d)),
    transit: all.filter((d) => (d.custody === "moving" || d.custody === "returning") && mine(d)),
    completed: all.filter((d) => d.closed_record && d.backend === "delivered" && mine(d)),
    cancelled: all.filter((d) => d.closed_record && ["cancelled", "withdrawn", "returned"].includes(d.backend) && mine(d)),
  };
}

function body() {
  const L = lists();
  const list = L[section];
  const tabs = `<div class="seg" role="tablist" aria-label="Volunteer sections">${Object.entries(SECTIONS)
    .map(([k, v]) => `<button type="button" role="tab" aria-selected="${k === section}" data-vsec="${k}">${v.label} <span class="count">${num(L[k].length)}</span></button>`)
    .join("")}</div>`;
  let content;
  if (section === "mine" && !me()) {
    content = emptyState("No volunteer code chosen", "Enter a volunteer code above to focus on that volunteer's assignments.");
  } else if (!list.length) {
    const empty = {
      pickups: ["No open shared pickups", "A pickup appears here after a coordinator posts one from a verified count to a confirmed shelter request.", `<button type="button" class="btn" data-action="pickup">Post a pickup</button>`],
      available: ["No route offers", "A route appears here after a coordinator confirms a volunteer's route and the planner can match stock to it.", `<button type="button" class="btn" data-action="ride">Offer a route</button>`],
      mine: ["No active assignments", "Nothing is reserved, in transit or returning for this volunteer code.", ""],
      upcoming: ["Nothing awaiting pickup", "Claimed or reserved loads waiting for pickup appear here.", ""],
      transit: ["Nothing in transit", "Loads appear here after the physical pickup is confirmed.", ""],
      completed: ["No completed deliveries", "Deliveries appear here once the shelter confirms the full load.", ""],
      cancelled: ["Nothing cancelled or returned", "Cancelled, withdrawn and returned items appear here.", ""],
    }[section];
    content = emptyState(...empty);
  } else if (section === "pickups") {
    content = `<div class="dl-grid">${list.map((p) => pickupCard(p)).join("")}</div>`;
  } else {
    content = `<div class="dl-grid">${list.map(deliveryCard).join("")}</div>`;
  }
  return `${tabs}<p class="muted small sec-help">${SECTIONS[section].help}</p><div role="tabpanel">${content}</div>`;
}

function availability() {
  const code = me();
  const v = code ? S.board.volunteers[code] : null;
  const count = Object.keys(S.board.volunteers).length;
  const line = !code
    ? `<p class="muted small">Choose a volunteer code to see or record that volunteer's availability.</p>`
    : v
      ? `<p class="small">${icon("check")} <b>${safe(code)}</b> available until ${when(v.until)} · capacity <b>${num(v.capacity)}</b> blankets${S.board.trips[code] ? " · on an active delivery" : ""}</p>
         <div class="controls"><button type="button" class="btn" data-action="available" data-key="${safe(code)}">Update</button><button type="button" class="btn" data-action="unavailable" data-key="${safe(code)}">Withdraw availability</button></div>`
      : `<p class="small">${icon("info")} No availability registered for <b>${safe(code)}</b>. Shared pickups cannot be claimed until the volunteer registers it.</p>
         <div class="controls"><button type="button" class="btn primary" data-action="available" data-key="${safe(code)}">Register availability</button></div>`;
  return `<div class="avail">${line}<p class="muted small">${num(count)} volunteer code${count === 1 ? "" : "s"} with registered availability on the board.</p></div>`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(4, 0) : boardError(S.boardError);
  return `<section class="card vol">
    ${sectionHead("Volunteer board", "Everything volunteers have recorded. The code below only filters what you see on this screen.", `${origin("team")}<button type="button" class="btn" data-action="ride">${icon("plus")} Offer a route</button>`)}
    <form class="vol-id" id="volForm">
      <label>Volunteer code to focus on<input id="volCode" maxlength="50" autocomplete="off" value="${safe(S.watch)}" placeholder="e.g. V-12"></label>
      <button type="submit" class="btn">Focus</button>
      <fieldset class="scope"><legend class="sr">Show</legend>
        <label><input type="radio" name="vscope" value="all" ${scope === "all" ? "checked" : ""}> All volunteers</label>
        <label><input type="radio" name="vscope" value="me" ${scope === "me" ? "checked" : ""} ${me() ? "" : "disabled"}> Only this code</label>
      </fieldset>
    </form>
    ${availability()}
    <div id="volBody">${body()}</div>
  </section>
  ${accountsPanel("volunteer")}
  <section class="card">
    ${sectionHead("Delivery states")}
    <dl class="state-map">${Object.entries(S.board.ops.states).map(([k, v]) => `<div><dt>${safe(v.label)}</dt><dd class="muted small">${safe(v.meaning)}</dd></div>`).join("")}</dl>
    <p class="muted small">A pickup is recorded when the load leaves the centre. A partial receipt never completes a delivery: the rest stays with the volunteer until a further receipt, an approved redirect or a confirmed return.</p>
  </section>`;
}

export function click(e) {
  const t = e.target.closest("[data-vsec]");
  if (!t) return accountClick(e);
  section = t.dataset.vsec;
  $("volBody").innerHTML = body();
  $("volBody").querySelector(`[data-vsec="${section}"]`)?.focus();
  return true;
}

export function input(e) {
  if (e.target.name === "vscope") {
    scope = e.target.value;
    $("volBody").innerHTML = body();
    return true;
  }
  return e.target.id === "volCode";
}

export function submit(e) {
  if (e.target.id !== "volForm") return false;
  const v = $("volCode").value.trim();
  if (v && !/^[\p{L}\p{N} ._()\-/]{1,50}$/u.test(v)) {
    $("volCode").setAttribute("aria-invalid", "true");
    return true;
  }
  S.watch = v;
  if (!v) scope = "all";
  return "rerender";
}
