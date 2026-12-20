// Shared helpers. Every value rendered into HTML goes through safe().
export const $ = (id) => document.getElementById(id);

export const safe = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

const TZ = "Asia/Kolkata";
const dayFmt = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
const timeFmt = new Intl.DateTimeFormat("en-IN", {
  hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TZ,
});
const stampFmt = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TZ,
});
const numFmt = new Intl.NumberFormat("en-IN");

// "2026-12-16" -> "16 Dec" (a calendar night, no timezone shift)
export const day = (iso) => (iso ? dayFmt.format(new Date(iso.slice(0, 10) + "T00:00:00Z")) : "—");
// Full ISO timestamp with offset -> "14:05" IST
export const clock = (iso) => (iso ? timeFmt.format(new Date(iso)) : "—");
// Full ISO timestamp with offset -> "17 Dec, 14:05" IST
export const when = (iso) => (iso ? stampFmt.format(new Date(iso)) + " IST" : "—");
// Local wall-clock "2026-12-18T06:00" (already IST) -> "06:00"
export const hour = (local) => (local ? local.slice(11, 16) : "—");
export const num = (n) => (n === null || n === undefined ? "—" : numFmt.format(n));
export const dec = (n) =>
  n === null || n === undefined ? "—" : Number.isInteger(n) ? numFmt.format(n) : n.toFixed(1);
export const signed = (n) => (n === null || n === undefined ? "—" : (n > 0 ? "+" : n < 0 ? "−" : "±") + dec(Math.abs(n)));
export const temp = (c) => (c === null || c === undefined ? "—" : `${c.toFixed(1)} °C`);

export function ago(iso, nowIso) {
  if (!iso) return "never";
  const mins = Math.round((new Date(nowIso || Date.now()) - new Date(iso)) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const h = mins / 60;
  if (h < 48) return `${h < 10 ? h.toFixed(1) : Math.round(h)} h ago`;
  return `${Math.round(h / 24)} days ago`;
}

const ICONS = {
  overview: '<path d="M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z"/>',
  shelters: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
  weather: '<path d="M14 14.8V4a2 2 0 0 0-4 0v10.8a4 4 0 1 0 4 0z"/>',
  operations: '<path d="M3 7l9-4 9 4-9 4z"/><path d="M3 12l9 4 9-4"/><path d="M3 17l9 4 9-4"/>',
  sources: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  alert: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.01"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  phone: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.01"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
  command: '<path d="M4 13h6v7H4zM14 4h6v16h-6zM4 4h6v5H4z"/>',
  intelligence: '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
  collection: '<path d="M3 9l9-5 9 5v10H3z"/><path d="M8 19v-6h8v6"/>',
  requests: '<path d="M8 4h8v3H8z"/><path d="M6 6H5v15h14V6h-1"/><path d="M9 12h6M9 16h4"/>',
  volunteers: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18.5 14a6 6 0 0 1 3 6"/>',
  deliveries: '<path d="M2 6h11v10H2zM13 10h4l4 4v2h-8z"/><circle cx="6" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
  inventory: '<path d="M4 7l8-4 8 4v10l-8 4-8-4z"/><path d="M4 7l8 4 8-4M12 11v10"/>',
  activity: '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v4l3 2"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  bell: '<path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
  collapse: '<path d="M15 6l-6 6 6 6"/>',
  expand: '<path d="M9 6l6 6-6 6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  wifi: '<path d="M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h.01"/>',
  pin: '<path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  eyeoff: '<path d="M3 3l18 18"/><path d="M10.6 6.2A9.7 9.7 0 0 1 12 5c6 0 10 7 10 7a17 17 0 0 1-3.2 4M6.5 7.6A17 17 0 0 0 2 12s4 7 10 7a9.5 9.5 0 0 0 4-.9"/>',
  chevron: '<path d="M6 9l6 6 6-6"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  truck: '<path d="M2 6h11v10H2zM13 10h4l4 4v2h-8z"/><circle cx="6" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
  box: '<path d="M4 7l8-4 8 4v10l-8 4-8-4z"/><path d="M4 7l8 4 8-4M12 11v10"/>',
  layers: '<path d="M3 7l9-4 9 4-9 4z"/><path d="M3 12l9 4 9-4"/>',
  filter: '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>',
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>',
};

export const icon = (name, cls = "") =>
  `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ""}</svg>`;

// Freshness badge: shape + text, never colour alone.
const MARK = { current: "●", delayed: "◐", outdated: "▲", unavailable: "○" };
export const freshBadge = (f) =>
  f
    ? `<span class="badge fresh-${safe(f.level)}" title="${safe(f.detail)}"><span aria-hidden="true">${MARK[f.level] || "○"}</span> ${safe(f.label)}</span>`
    : "";

export const TIER_LABEL = { 1: "Contact first", 2: "Follow up", 3: "Confirm missing report" };
export const tierBadge = (t) =>
  t ? `<span class="badge tier-${t}"><span aria-hidden="true">${t === 1 ? "▲" : t === 2 ? "◆" : "○"}</span> ${TIER_LABEL[t]}</span>` : "";

// The URL hash is typed or pasted by people, so it can be malformed (a lone "%", "%E0%A4%A"). decodeURIComponent throws a URIError on those.
// Returns the decoded text, or null when it cannot be decoded, so the caller can fall back to a safe route instead of crashing the page.
export function hashText(hash = location.hash) {
  try {
    return decodeURIComponent(String(hash).replace(/^#/, ""));
  } catch {
    return null;
  }
}
