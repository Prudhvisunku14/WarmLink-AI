// Reusable dashboard pieces: data-origin badges, state cards, skeletons,
// empty states, metric tiles and delivery state badges. Every value goes
// through safe(); status is always shape + text, never colour alone.
import { safe, icon, num, when, ago } from "./util.js";

// ------------------------------------------------------------ data origin
// Five distinct indicators. "Live public" only when the stored public report
// is current; anything older is "Cached public" or "Expired public".
const ORIGIN = {
  live: { mark: "●", label: "Live public", cls: "origin-live" },
  cached: { mark: "◐", label: "Cached public", cls: "origin-cached" },
  team: { mark: "■", label: "Team-confirmed", cls: "origin-team" },
  expired: { mark: "▲", label: "Expired", cls: "origin-expired" },
  offline: { mark: "◌", label: "Offline · stored copy", cls: "origin-cached" },
  unavailable: { mark: "○", label: "Unavailable", cls: "origin-unavailable" },
  pending: { mark: "○", label: "Awaiting verified records", cls: "origin-unavailable" },
  derived: { mark: "◇", label: "Derived analysis", cls: "origin-derived" },
  verified: { mark: "✓", label: "Verified", cls: "origin-live" },
};
export const ORIGIN_HELP = {
  live: "Public report retrieved within its refresh interval and covering the expected latest night.",
  cached: "Last good public retrieval kept after a delay or a failed refresh. Shown with its age.",
  team: "Physically verified count, shelter-confirmed request or volunteer-confirmed route entered by the team.",
  expired: "A public report or team confirmation past its validity. Excluded from new allocations.",
  unavailable: "No usable value. Nothing is substituted, and unknown is never shown as zero.",
};

export function origin(kind, title = "") {
  // An empty operational board must never wear a green confirmed label.
  if (kind === "team" && globalThis.WL_OPS_EMPTY) kind = "pending";
  const o = ORIGIN[kind] || ORIGIN.unavailable;
  return `<span class="badge ${o.cls}" ${title ? `title="${safe(title)}"` : ""}><span aria-hidden="true">${o.mark}</span> ${o.label}</span>`;
}

// Map a public source freshness level to an origin badge.
export function publicOrigin(source) {
  if (!source) return origin("unavailable");
  return origin(publicKind(source), source.freshness.detail + (source.fetched ? ` Retrieved ${when(source.fetched)}.` : ""));
}

// "Live" needs a current copy AND a last attempt that worked. A stored copy behind a failed attempt is "Offline";
// a forecast for a night that has ended is "Expired", whatever else is true.
export function publicKind(source) {
  if (!source) return "unavailable";
  const f = source.freshness;
  if (f.label === "Expired" || f.level === "outdated") return "expired";
  if (f.level === "unavailable") return "unavailable";
  if (source.error) return "offline";
  return f.level === "current" ? "live" : "cached";
}
export const publicLabel = (source) => ORIGIN[publicKind(source)].label;

// ------------------------------------------------------------ delivery states
const STATE_MARK = {
  open: ["○", "st-open"],
  reserved: ["◆", "st-reserved"],
  in_transit: ["▶", "st-transit"],
  partial: ["◐", "st-transit"],
  return_pending: ["↩", "st-reserved"],
  delivered: ["✓", "st-delivered"],
  cancelled: ["✕", "st-closed"],
  withdrawn: ["✕", "st-closed"],
  returned: ["↩", "st-closed"],
  reconcile: ["▲", "st-reconcile"],
};
export function stateBadge(state, states) {
  const [mark, cls] = STATE_MARK[state] || ["○", "st-closed"];
  const label = states?.[state]?.label || state;
  return `<span class="badge ${cls}"><span aria-hidden="true">${mark}</span> ${safe(label)}</span>`;
}

const REC_STATUS = {
  current: ["●", "rs-ok", "Current"],
  open: ["●", "rs-warn", "Open"],
  committed: ["◆", "rs-ok", "Fully committed"],
  fulfilled: ["✓", "rs-ok", "Fulfilled"],
  expired: ["▲", "rs-warn", "Expired"],
  recount: ["▲", "rs-warn", "Recount required"],
  reconcile: ["▲", "rs-crit", "Reconciliation required"],
};
export function recordBadge(status) {
  const [mark, cls, label] = REC_STATUS[status] || ["○", "rs-none", status];
  return `<span class="badge ${cls}"><span aria-hidden="true">${mark}</span> ${label}</span>`;
}

const SEVERITY = { critical: ["▲", "sev-critical", "Critical"], warning: ["◆", "sev-warning", "Needs attention"], info: ["●", "sev-info", "To do"] };
export function severityBadge(s) {
  const [mark, cls, label] = SEVERITY[s] || SEVERITY.info;
  return `<span class="badge ${cls}"><span aria-hidden="true">${mark}</span> ${label}</span>`;
}

// ------------------------------------------------------------ figures
// A quantity that may be unknown. null/undefined is never rendered as 0.
export const qty = (n, unknown = "Unreported") => (n === null || n === undefined ? `<span class="unknown">${safe(unknown)}</span>` : num(n));

export function tile(label, value, sub = "", opts = {}) {
  const attrs = opts.go ? ` data-go="${safe(opts.go)}"` : "";
  const tag = opts.go ? "button" : "div";
  return `<${tag} ${opts.go ? 'type="button"' : ""} class="tile ${opts.tone || ""} ${opts.go ? "tile-link" : ""}"${attrs}>
    <p class="tile-label">${label}</p><p class="tile-value">${value}</p>${sub ? `<p class="tile-sub">${sub}</p>` : ""}</${tag}>`;
}

// ------------------------------------------------------------ states
export function stateCard(kind, title, text, actionHtml = "") {
  const ic = kind === "loading" ? "clock" : kind === "error" ? "alert" : "info";
  return `<div class="state-card state-${kind}" ${kind === "loading" ? 'aria-busy="true"' : ""}>${icon(ic)}<div><h2>${safe(title)}</h2><p class="muted">${text}</p>${actionHtml ? `<div class="controls state-actions">${actionHtml}</div>` : ""}</div></div>`;
}

export function emptyState(title, text, actionHtml = "") {
  return `<div class="empty-state">${icon("info")}<div><h3>${safe(title)}</h3><p class="muted small">${text}</p>${actionHtml ? `<div class="controls">${actionHtml}</div>` : ""}</div></div>`;
}

export function skeleton(rows = 3, tiles = 4) {
  const t = tiles ? `<div class="tiles">${'<div class="tile sk"><span class="sk-line w40"></span><span class="sk-line w60 tall"></span><span class="sk-line w80"></span></div>'.repeat(tiles)}</div>` : "";
  const r = `<div class="card sk-card">${'<span class="sk-line w100"></span>'.repeat(rows)}</div>`;
  return `<div class="skeleton" aria-busy="true" aria-label="Loading">${t}${r}</div>`;
}

export function boardError(message) {
  return stateCard("error", "Operational board unavailable", `${safe(message)} Figures are not shown rather than shown out of date.`,
    `<button type="button" class="btn" data-retry="board">${icon("refresh")} Try again</button>`);
}

export function publicError(message) {
  return stateCard("error", "Public monitoring unavailable", `${safe(message)} Check that <code>run.py</code> is running.`,
    `<button type="button" class="btn" data-retry="public">${icon("refresh")} Try again</button>`);
}

// Button that opens a board command form.
export const actionBtn = (action, label, key = "", cls = "") =>
  `<button type="button" class="btn ${cls}" data-action="${safe(action)}" data-key="${safe(key)}">${label}</button>`;

export const goBtn = (route, label, cls = "") => `<a class="btn ${cls}" href="#${safe(route)}">${label}</a>`;

// Section heading used across views.
export const sectionHead = (title, sub = "", right = "") =>
  `<div class="card-head"><div><h2>${title}</h2>${sub ? `<p class="muted small">${sub}</p>` : ""}</div>${right ? `<div class="controls">${right}</div>` : ""}</div>`;

export const stampText = (iso) => (iso ? when(iso) : "—");
export const ageText = (iso, now) => (iso ? ago(iso, now) : "never");

// Simple <select> from {value: label}.
export const options = (map, sel) =>
  Object.entries(map).map(([k, v]) => `<option value="${safe(k)}" ${k === sel ? "selected" : ""}>${safe(v)}</option>`).join("");

// Hours remaining as readable text.
export function validity(hours) {
  if (hours === null || hours === undefined) return "—";
  if (hours <= 0) return `Expired ${hoursText(-hours)} ago`;
  return `${hoursText(hours)} left`;
}
function hoursText(h) {
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} min`;
  if (h < 48) return `${h < 10 ? h.toFixed(1) : Math.round(h)} h`;
  return `${Math.round(h / 24)} days`;
}
