// Activity History: the board's audit log, newest first, with filters, plus the
// separate log of rejected writes (conflicts), which never change the board.
import { $, safe, num, when, icon } from "../util.js";
import { emptyState, skeleton, boardError, sectionHead, options, origin } from "../components.js";
import { S } from "../store.js";

export const meta = {
  title: "Activity History",
  sub: "Every confirmed change to the board, newest first, and every rejected write. Public data refreshes are listed under Data Sources.",
};

const KINDS = {
  all: "All activity",
  count: "Counts and recounts",
  request: "Shelter requirements",
  pickup: "Shared pickups posted",
  claim: "Claims",
  available: "Volunteer availability",
  ride: "Route offers",
  withdraw: "Withdrawn routes",
  reserve: "Route reservations",
  adjust: "Reservation adjustments",
  review: "Expiry reviews",
  pick: "Pickups",
  receive: "Receipts",
  redirect: "Redirects",
  cancel: "Cancellations",
  return: "Returns",
  conflicts: "Rejected writes (conflicts)",
};
const LABEL = {
  count: "Count", request: "Requirement", pickup: "Pickup posted", pickup_cancel: "Pickup cancelled", reopen: "Pickup reopened",
  claim: "Claimed", available: "Available", unavailable: "Unavailable", ride: "Route", withdraw: "Withdrawn", reserve: "Reserved",
  adjust: "Adjusted", review: "Expiry review", pick: "Picked up", receive: "Received", redirect: "Redirected", cancel: "Cancelled",
  return_start: "Return approved", return: "Returned",
};
const GROUP = { pickup_cancel: "pickup", reopen: "pickup", unavailable: "available", return_start: "return" };
const REASON = {
  stale_revision: "stale board revision", pickup_changed: "pickup changed", delivery_changed: "delivery changed",
  pickup_claimed: "already claimed by another volunteer", already_yours: "already held by this volunteer",
  invalid_transition: "invalid state transition", not_found: "record not found", insufficient_stock: "insufficient stock",
  insufficient_demand: "insufficient demand", reconciliation_required: "reconciliation required",
  request_id_reused: "request ID reused", volunteer_unavailable: "volunteer unavailable", volunteer_busy: "volunteer busy",
  capacity: "capacity", window: "time window", invariant: "inventory rule", contention: "contention",
};
const f = { q: "", kind: "all" };

function kindOf(x) {
  if (x.kind) return x.kind;
  // Entries written before Phase 2 carry only the note text.
  const n = x.note || "";
  if (/counted on site/.test(n)) return "count";
  if (/outstanding request/.test(n)) return "request";
  if (/confirmed route/.test(n)) return "ride";
  if (/route withdrawn/.test(n)) return "withdraw";
  if (/· reserved /.test(n)) return "reserve";
  if (/· collected /.test(n)) return "pick";
  if (/receipt of/.test(n)) return "receive";
  if (/cancelled before pickup/.test(n)) return "cancel";
  if (/physically returned/.test(n)) return "return";
  return "";
}

const stateText = (s) => (s ? String(s).replace(/_/g, " ").toLowerCase() : "");

function details(x) {
  const parts = [];
  if (x.revision) parts.push(`revision ${num(x.revision)}`);
  if (x.pickup) parts.push(`pickup ${safe(x.pickup)}`);
  if (x.id) parts.push(`${String(x.id).startsWith("RT-") ? "route" : "delivery"} ${safe(x.id)}`);
  if (x.from_state || x.to_state) parts.push(`${safe(stateText(x.from_state) || "—")} → <b>${safe(stateText(x.to_state) || "—")}</b>`);
  if (x.qty !== undefined && x.qty !== null) parts.push(`qty ${num(x.qty)}`);
  if (x.prev !== undefined && x.prev !== null && (x.kind === "count" || x.kind === "request")) parts.push(`previously ${num(x.prev)}`);
  if (x.affected?.length) parts.push(`flagged ${x.affected.map(safe).join(", ")}`);
  if (x.cleared?.length) parts.push(`reconciled ${x.cleared.map(safe).join(", ")}`);
  return parts.join(" · ");
}

function conflictRows() {
  const list = S.board.conflicts || [];
  const q = f.q.trim().toLowerCase();
  const L = list.filter((c) => !q || `${c.action} ${c.reason} ${c.pickup || ""} ${c.delivery || ""}`.toLowerCase().includes(q));
  if (!list.length) return emptyState("No rejected writes in the last 24 hours", "When two people act on the same record at once, the losing write is refused, nothing changes on the board, and it is listed here.");
  return `<p class="muted small result-count" aria-live="polite">${num(L.length)} rejected writes in the last 24 hours (the board was not changed by any of them).</p>
    <ol class="history activity">${L.map((c) => `<li><time datetime="${safe(c.time)}">${when(c.time)}</time>
      <div><span class="kind kind-conflict">Refused</span> ${safe(LABEL[c.action] || c.action)} · ${safe(REASON[c.reason] || c.reason)}</div>
      <span class="muted small">board revision ${num(c.revision)}${c.pickup ? ` · pickup ${safe(c.pickup)}` : ""}${c.delivery ? ` · delivery ${safe(c.delivery)}` : ""}</span></li>`).join("")}</ol>`;
}

function results() {
  if (f.kind === "conflicts") return conflictRows();
  const log = S.board.log;
  if (!log.length) return emptyState("No activity yet", "Counts, requests, pickups, claims and delivery confirmations will appear here as the team records them.", `<button type="button" class="btn" data-action="count">Record a count</button>`);
  const q = f.q.trim().toLowerCase();
  const L = log.filter((x) => {
    const k = kindOf(x);
    if (f.kind !== "all" && k !== f.kind && GROUP[k] !== f.kind) return false;
    return !q || `${x.by} ${x.note} ${x.id || ""} ${x.pickup || ""} ${x.reason || ""}`.toLowerCase().includes(q);
  });
  const rows = L.map((x) => {
    const k = kindOf(x);
    return `<li><time datetime="${safe(x.time)}">${when(x.time)}</time>
      <div><span class="kind kind-${safe(GROUP[k] || k || "other")}">${safe(LABEL[k] || "Change")}</span> <b>${safe(x.by)}</b> · ${safe(x.note)}${x.reason ? `<br><span class="muted small">Reason: ${safe(x.reason)}</span>` : ""}</div>
      <span class="muted small">${details(x)}</span></li>`;
  }).join("");
  return `<p class="muted small result-count" aria-live="polite">${num(L.length)} of ${num(log.length)} retained entries (the board keeps the latest ${num(S.board.limits?.log || 150)}).</p>
    ${L.length ? `<ol class="history activity">${rows}</ol>` : `<div class="empty">No entry matches these filters.</div>`}`;
}

export function render() {
  if (!S.board) return S.boardStatus === "loading" ? skeleton(8, 0) : boardError(S.boardError);
  return `<section class="card">
    ${sectionHead("Board activity", `Recorded events with team codes only, no contact details`, origin("team"))}
    <form class="filters filters-2" role="search">
      <label class="search">${icon("search")}<span class="sr">Search activity</span><input id="aq" type="search" placeholder="Search team code, location, pickup or delivery ID" value="${safe(f.q)}" autocomplete="off"></label>
      <label><span>Type</span><select id="aKind">${options(KINDS, f.kind)}</select></label>
    </form>
    <div id="results">${results()}</div>
  </section>`;
}

export function input(e) {
  const map = { aq: "q", aKind: "kind" };
  if (!map[e.target.id] || !$("results")) return false;
  f[map[e.target.id]] = e.target.value;
  $("results").innerHTML = results();
  return true;
}

export { kindOf, LABEL };
