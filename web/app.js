// WarmLink AI shell. Signed out, it shows the public site. Signed in, it builds the
// navigation and screens for the role the server reports for the account, and shows
// an "Access denied" screen for anything outside that role. None of this is a
// permission check: the server authorises every request again.
import { $, safe, day, when, icon, num, clock, hashText } from "./util.js";
import { S, settings, saveSettings, subscribe, refreshBoard, refreshPublic, refreshAnalysis, startPolling, clearPrivate } from "./store.js";
import { A, loadSession, onSession, logout } from "./auth.js";
import { initForms, openForm, checkPending } from "./forms.js";
import { publicOrigin } from "./components.js";
import { ROLES } from "./roles.js";
import { DIR, loadDirectory } from "./views/approvals.js";
import * as intelligence from "./views/intelligence.js";
import * as activity from "./views/activity.js";
import { initSite, renderSite, updateLive, denied } from "./site.js";
import { mountAllocStrips } from "./alloc-strip.js";
import { mountReallocPanels } from "./realloc-panel.js";
import { initCommandForm } from "./portal/ui.js";
import { initLocation } from "./portal/location.js";
import { initDemandDialog, summary as dmSummary, notes as dmNotes } from "./views/demand-core.js";

// Screens that hold form input never re-render underneath the person typing.
const STATIC_VIEWS = new Set(["settings", "imports", "profile", "organisation", "add-stock"]);
const ANALYSIS_VIEWS = new Set(["command", "optimisation", "backups", "readiness"]);

let R = null;          // role configuration for the signed-in account
let route = "";
let arg = "";
let pendingShelter = null;
let pendingRender = false;
let boardSig = "";
let pubSig = "";
let lastRole = "";
let booting = true;   // the first screen after a page load does not take keyboard focus
const isOfficer = () => A.account?.role === "duty_officer";
const view = () => (R && (R.views[route] || DENIED));

const DENIED = {
  meta: { title: "Access denied", sub: "This page is not part of your role." },
  render: () => denied("Access denied", "Your account does not have access to this page. Nothing was changed.", "#"),
};
const OTHER_ROLE_ROUTES = new Set(Object.values(ROLES).flatMap((r) => Object.keys(r.views)));

// ------------------------------------------------------------------ routing
function parse() {
  const decoded = hashText();
  const raw = decoded ?? "";
  let [name, a = "", b = ""] = (raw || R.home).split("/");
  let canonical = decoded === null ? R.home : null;     // a malformed address (a stray "%") falls back to the home screen instead of throwing a URIError
  if (isOfficer()) {
    if (name === "overview") { name = "command"; canonical = "command"; }
    if (name === "operations") { name = "inventory"; canonical = "inventory"; }
    if (name === "weather") { name = "intelligence"; a = "weather"; canonical = "intelligence/weather"; }
    if (name === "shelters") {
      name = "intelligence";
      if (a) { b = a; a = "ns"; canonical = `intelligence/ns/${b}`; }
      else { a = "all"; canonical = "intelligence/all"; }
    }
  }
  if (!R.views[name]) {
    // A screen that exists only for another role is refused, not silently replaced.
    if (OTHER_ROLE_ROUTES.has(name)) return { name: "denied", a: "", b: "" };
    name = R.home; canonical = R.home; a = "";
  }
  if (canonical) history.replaceState(null, "", `#${canonical}`);
  return { name, a, b };
}

function go() {
  if (!A.account) { renderSite(); return; }
  const { name, a, b } = parse();
  const changed = name !== route && !booting;
  route = name;
  arg = a;
  pendingShelter = isOfficer() && name === "intelligence" && a === "ns" && b ? b : null;
  if ($("detail").open) $("detail").close();
  closeNav();
  closeNotif();
  closeProfile();
  renderShell();
  renderView(true);
  if (changed) {
    $("view").focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
  openPending();
}

function openPending() {
  if (!pendingShelter || !S.pub?.shelters) return;
  const code = pendingShelter;
  pendingShelter = null;
  if (!$("detail").open && !$("edit").open) intelligence.openShelter(code);
}

// ------------------------------------------------------------------ session
function showApp() {
  R = ROLES[A.account.role];
  lastRole = A.account.role;
  $("site").hidden = true;
  $("app").hidden = false;
  document.querySelector(".skip").setAttribute("href", "#view");
  document.body.dataset.role = A.account.role;
  $("roleLabel").textContent = R.label;
  $("profileName").textContent = A.account.display_name;
  $("profileInitial").textContent = (A.account.display_name || "?").trim().charAt(0).toUpperCase();
  $("pmName").textContent = A.account.display_name;
  $("pmRole").textContent = `${R.label} · ${A.account.code}`;
  $("pmEmail").textContent = A.account.email;
  $("pmProfile").setAttribute("href", `#${A.account.role === "duty_officer" ? "settings" : "profile"}`);
  document.querySelector(".statusbar .city").hidden = !isOfficer();
  $("chips").hidden = !isOfficer();
  renderNav();
  applyCollapsed();
}

function showSite() {
  R = null;
  route = "";
  boardSig = pubSig = "";
  clearPrivate();
  DIR.data = null;
  DIR.status = "idle";
  DIR.audit = null;
  DIR.invite = null;
  $("app").hidden = true;
  $("site").hidden = false;
  document.querySelector(".skip").setAttribute("href", "#siteMain");
  delete document.body.dataset.role;
  closeNav();
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
  renderSite();
  window.scrollTo(0, 0);
}

let currentId = "";
function onSessionChange() {
  if (A.account && R && A.account.id === currentId) {
    // Same person, updated details (for example after saving a profile).
    showApp();
    renderShell();
    renderView(true);
    return;
  }
  if (A.account) {
    currentId = A.account.id;
    clearPrivate();
    showApp();
    if (!location.hash || /^#(login|register|home|denied|choose|live|how|roles)/.test(location.hash)) history.replaceState(null, "", `#${R.home}`);
    startPolling();
    refreshBoard(true).then(() => isOfficer() && checkPending());
    if (isOfficer()) loadDirectory();
    go();
  } else {
    currentId = "";
    const was = lastRole;
    const reason = A.reason;
    showSite();
    startPolling();
    if (reason) {
      toast(reason, reason !== "You have been signed out.");
      history.replaceState(null, "", reason === "You have been signed out." || !was ? "#home" : `#login/${was}`);
      renderSite();
      if (reason === "You have been signed out.") A.reason = "";
    }
  }
}

// ------------------------------------------------------------------ shell
const openGroups = new Set();
const isDemo = () => !!S.pub?.mode?.demo;
let navDemo = false;
function renderNav() {
  navDemo = isDemo();
  const items = R.nav.filter((i) => !i.demoOnly || navDemo);
  const link = (i) => `<a href="#${i.route}${i.arg ? "/" + i.arg : ""}" data-route="${i.route}"${i.arg ? ` data-arg="${i.arg}"` : ""}>${icon(i.icon)}<span class="nav-label">${safe(i.label)}</span>${i.count ? `<span class="nav-count" data-count="${i.count}" hidden></span>` : ""}</a>`;
  if (!R.groups) { $("nav").innerHTML = items.map(link).join(""); return; }
  // Duty Officer: the same routes, in collapsible groups.
  $("nav").innerHTML = R.groups.map((g, n) => `<div class="nav-grp" data-grp="${safe(g)}">
    <button type="button" class="nav-grp-h" aria-expanded="false" aria-controls="grp-${n}"><span>${safe(g)}</span>${icon("chevron")}</button>
    <div class="nav-grp-items" id="grp-${n}">${items.filter((i) => i.group === g).map(link).join("")}</div></div>`).join("");
}

// Demo Mode is announced by the server (/api/public). The banner sits above both the public site and the signed-in shell, on every
// screen, and the page title carries the same warning so a browser tab can never be mistaken for the real application.
function syncMode() {
  const on = isDemo();
  const b = $("demoBanner");
  if (b) { b.hidden = !on; b.textContent = on ? S.pub.mode.banner : ""; }
  document.body.classList.toggle("is-demo", on);
  if (on && !document.title.startsWith("DEMO")) document.title = `DEMO · ${document.title}`;
  if (R && on !== navDemo && A.account) { renderNav(); applyCollapsed(); renderShell(); }
}
function syncGroups() {
  const here = document.querySelector("#nav a[aria-current=page]");
  const g = here?.closest(".nav-grp");
  if (g && !g.dataset.seen) g.dataset.seen = "1";
  if (g) openGroups.add(g.dataset.grp);
  document.querySelectorAll("#nav .nav-grp").forEach((el) => {
    const open = openGroups.has(el.dataset.grp);
    el.classList.toggle("open", open);
    el.querySelector(".nav-grp-h").setAttribute("aria-expanded", String(open));
    el.classList.toggle("has-current", el === g);
  });
}

function chips() {
  // When the board lives in DynamoDB, the first chip says so and opens the persistence panel (Data Sources).
  const aws = /dynamodb/i.test(S.backend || "")
    ? `<a class="chip" href="#sources" title="Where the operational board is stored. Opens the persistence details."><span>${/local/i.test(S.backend) ? "DynamoDB Local (emulator)" : "AWS DynamoDB"} · rev ${S.board?.version ?? ""}</span> ${S.aws?.verified ? `<span class="badge origin-live"><span aria-hidden="true">✓</span> Verified</span>` : ""}</a>`
    : "";
  if (!S.pub) {
    if (aws) return aws;
    return S.pubStatus === "loading"
      ? `<span class="chip">Loading sources…</span>`
      : `<a class="chip chip-bad" href="#sources">${icon("alert")} Public data unavailable</a>`;
  }
  const s = S.pub.sources;
  const out = aws ? [aws] : [];
  if (s.shelter) out.push(`<a class="chip" href="#sources" title="${safe(s.shelter.freshness.detail)}"><span>DUSIB · ${s.shelter.latest_night ? "night of " + day(s.shelter.latest_night) : "no report"}</span> ${publicOrigin(s.shelter)}</a>`);
  if (s.weather) out.push(`<a class="chip" href="#sources" title="${safe(s.weather.freshness.detail)}"><span>Forecast</span> ${publicOrigin(s.weather)}</a>`);
  return out.join("");
}

function connection() {
  const el = $("conn");
  let cls = "conn-wait", text = "Connecting…", title = "";
  if (!navigator.onLine) { cls = "conn-bad"; text = "Offline"; title = "This device has no network connection."; }
  else if (S.boardStatus === "error") { cls = "conn-bad"; text = /AWS|DynamoDB/.test(S.boardError) ? "AWS storage unavailable" : "Board unreachable"; title = S.boardError; }
  else if (S.boardStatus === "ok" && isOfficer() && S.pubStatus === "error") { cls = "conn-warn"; text = "Public data unreachable"; title = S.pubError; }
  else if (S.boardStatus === "ok") {
    cls = "conn-ok"; text = "Connected"; title = `Last successful refresh ${when(S.boardAt)}. Connection details are under Settings.`;
    if (/dynamodb/i.test(S.backend || "")) {
      const local = /local/i.test(S.backend);
      text = `Connected · ${local ? "DynamoDB Local (emulator)" : "AWS DynamoDB"} · rev ${S.board?.version ?? ""}`;
      title += ` Board storage: ${S.backend}.`;
    }
  }
  el.className = `conn ${cls}`;
  el.title = title;
  el.innerHTML = `<span class="conn-dot" aria-hidden="true"></span><span>${safe(text)}</span>`;
}

// Notifications: officers read the board activity log; suppliers and volunteers read
// the items the server built for their own account.
function items() {
  return isOfficer() ? (S.board?.log || []) : (S.board?.notifications || []);
}
function unread() {
  if (!isOfficer()) return items();
  return items().filter((x) => (x.revision || 0) > settings.lastSeen);
}

function renderNotif() {
  if (!isOfficer()) {
    const list = items();
    const off = S.boardStatus === "error" ? `<li class="n-sys">${icon("alert")}<div><b>Board unreachable</b><span class="muted small">${safe(S.boardError)}</span></div></li>` : "";
    $("notif").innerHTML = `<div class="notif-head"><h2 id="notifTitle">Notifications</h2></div>
      <ul class="notif-list">${off}${list.map((n) => `<li class="n-new"><span class="kind kind-${n.severity === "warning" ? "count" : "other"}">${n.severity === "warning" ? "Attention" : "Update"}</span><div><span><b>${safe(n.title)}</b></span><span class="muted small">${safe(n.detail)}</span></div></li>`).join("") || `<li class="n-empty muted small">You are up to date.</li>`}</ul>
      <a class="btn full" href="#notifications">Open Notifications</a>`;
    return;
  }
  const list = items().slice(0, 25);
  const issues = S.pub ? Object.values(S.pub.sources).filter((s) => s.error) : [];
  const sys = issues.map((s) => `<li class="n-sys">${icon("alert")}<div><b>${safe(s.name)} refresh failed</b><span class="muted small">${when(s.attempt)} · ${safe(s.error)}. Showing the last good report.</span></div></li>`).join("");
  const off = S.boardStatus === "error" ? `<li class="n-sys">${icon("alert")}<div><b>Board unreachable</b><span class="muted small">${safe(S.boardError)}</span></div></li>` : "";
  const dm = dmNotes().map((n) => `<li class="n-sys"><a href="#${safe(n.route)}">${icon(n.severity === "info" ? "bell" : "alert")}<div><b>${safe(n.title)}</b><span class="muted small">${safe(n.detail)}</span></div></a></li>`).join("");
  const rows = list.map((x) => {
    const k = activity.kindOf(x);
    const isNew = (x.revision || 0) > settings.lastSeen;
    return `<li class="${isNew ? "n-new" : ""}"><span class="kind kind-${safe(k || "other")}">${safe(activity.LABEL[k] || "Change")}</span><div><span>${safe(x.note)}</span><span class="muted small">${when(x.time)} · ${safe(x.by)}${isNew ? " · <b>new</b>" : ""}</span></div></li>`;
  }).join("");
  $("notif").innerHTML = `<div class="notif-head"><h2 id="notifTitle">Notifications</h2>${unread().length ? `<button type="button" class="btn" id="markRead">Mark all read</button>` : ""}</div>
    <ul class="notif-list">${off}${sys}${dm}${rows || `<li class="n-empty muted small">No board activity yet. Counts, requests, routes and delivery confirmations appear here.</li>`}</ul>
    <a class="btn full" href="#activity">Open Activity History</a>`;
}

function renderShell() {
  if (!R) return;
  const v = view();
  document.title = `${isDemo() ? "DEMO · " : ""}${v.meta.title} · WarmLink AI`;
  $("pageTitle").textContent = v.meta.title;
  $("pageSub").textContent = v.meta.sub;
  document.querySelectorAll("#nav a").forEach((a) => {
    const here = a.dataset.route === route && (a.dataset.arg === "weather" ? arg === "weather" : a.dataset.route === "intelligence" ? arg !== "weather" : true);
    if (here) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  syncGroups();
  if (isOfficer()) $("chips").innerHTML = chips();
  connection();
  if (isOfficer()) dmSummary();
  const n = unread().length + (isOfficer() ? dmNotes().length : 0);
  $("bellCount").textContent = n ? (n > 99 ? "99+" : String(n)) : "";
  $("bellCount").hidden = !n;
  $("bell").setAttribute("aria-label", n ? `Notifications, ${n} unread` : "Notifications");
  if (!$("notif").hidden) renderNotif();
  const counts = R.counts();
  document.querySelectorAll("[data-count]").forEach((el) => {
    const c = counts[el.dataset.count];
    el.textContent = c ? String(c) : "";
    el.hidden = !c;
  });
  if (isOfficer()) {
    const cities = S.board?.ops?.cities || S.pub?.coverage || [];
    if (cities.length) $("citySel").innerHTML = cities.map((c) => `<option value="${safe(c.id)}" ${c.id === settings.city ? "selected" : ""}>${safe(c.name)}</option>`).join("");
  }
  $("sideNote").textContent = S.boardStatus === "ok" ? `Last refresh ${clock(S.boardAt)} IST` : S.boardStatus === "error" ? "Operational data unavailable" : "Connecting…";
}

const blocking = () => ["detail", "edit", "pform", "confirm", "dmForm"].some((id) => $(id).open);

function renderView(force = false) {
  if (!R) return;
  if (blocking()) { pendingRender = true; return; }
  if (!force && STATIC_VIEWS.has(route)) return;
  pendingRender = false;
  const host = $("view");
  const active = document.activeElement;
  const keep = active && host.contains(active) && active.id ? { id: active.id, s: active.selectionStart, e: active.selectionEnd } : null;
  host.innerHTML = view().render(arg);
  view().mount?.(arg);
  mountAllocStrips(host);
  mountReallocPanels(host);
  if (keep) {
    const el = $(keep.id);
    if (el) {
      el.focus({ preventScroll: true });
      try { if (keep.s !== null && keep.s !== undefined) el.setSelectionRange(keep.s, keep.e); } catch { /* not a text field */ }
    }
  }
}

// ------------------------------------------------------------------ nav & panels
function openNav() { document.body.classList.add("nav-open"); $("scrim").hidden = false; $("menuBtn").setAttribute("aria-expanded", "true"); $("nav").querySelector("a")?.focus(); }
function closeNav() {
  if (!document.body.classList.contains("nav-open")) return;
  document.body.classList.remove("nav-open"); $("scrim").hidden = true; $("menuBtn").setAttribute("aria-expanded", "false");
}
function openNotif() { closeProfile(); renderNotif(); $("notif").hidden = false; $("bell").setAttribute("aria-expanded", "true"); $("notif").querySelector("button, a")?.focus(); }
function closeNotif() { if ($("notif").hidden) return; $("notif").hidden = true; $("bell").setAttribute("aria-expanded", "false"); }
function openProfile() { closeNotif(); $("profileMenu").hidden = false; $("profileBtn").setAttribute("aria-expanded", "true"); $("profileMenu").querySelector("a, button")?.focus(); }
function closeProfile() { if ($("profileMenu").hidden) return; $("profileMenu").hidden = true; $("profileBtn").setAttribute("aria-expanded", "false"); }
function applyCollapsed() {
  document.body.classList.toggle("collapsed", settings.collapsed);
  $("collapseBtn").innerHTML = icon(settings.collapsed ? "expand" : "collapse") + `<span class="nav-label">${settings.collapsed ? "Expand" : "Collapse"} menu</span>`;
  $("collapseBtn").setAttribute("aria-expanded", String(!settings.collapsed));
  document.querySelectorAll("#nav a").forEach((a) => (a.title = settings.collapsed ? a.textContent.trim() : ""));
}

let toastTimer;
function toast(text, error = false) {
  const t = $("toast");
  t.textContent = text;
  t.dataset.error = String(error);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 7000);
}

// ------------------------------------------------------------------ data events
let analysisSig = "";
function signatureBoard() {
  if (!S.board) return S.boardStatus;
  if (!isOfficer()) {
    const b = S.board;
    return [S.boardStatus, b.version, JSON.stringify(b.totals || b.contributions || {}), (b.open_pickups || b.pickups || []).map((p) => `${p.id}:${p.status || ""}:${p.display || ""}`).join(","),
      b.active ? `${b.active.id}:${b.active.state}:${b.active.rev}` : "", (b.deliveries || []).map((d) => `${d.id}:${d.state}`).join(","), (b.notifications || []).length, b.availability?.until || ""].join("|");
  }
  const o = S.board.ops;
  return [S.boardStatus, S.board.version, o.actions.map((a) => a.kind + a.key).join(","), Object.values(o.points).map((p) => p.status).join(","), Object.values(o.requests).map((r) => r.status).join(","),
    o.deliveries.map((d) => `${d.id}:${d.state}:${d.expired ? 1 : 0}`).join(","), o.pickups.map((p) => `${p.id}:${p.display}:${p.claimable ? 1 : 0}`).join(","), (S.board.conflicts || []).length].join("|");
}
function signaturePublic() {
  if (!S.pub) return S.pubStatus;
  return [S.pubStatus, ...Object.values(S.pub.sources).map((s) => `${s.fetched}:${s.attempt}:${s.freshness.level}`)].join("|");
}

subscribe((what) => {
  if (what === "public") syncMode();
  if (what === "aws") { if (R) { renderShell(); if (route === "sources") renderView(); } return; }
  if (!R) {
    if (what === "public") updateLive();
    return;
  }
  renderShell();
  if (what === "board") {
    const sig = signatureBoard();
    if (sig !== boardSig) { boardSig = sig; if (R.boardViews.has(route)) renderView(); }
  } else if (what === "analysis") {
    const a = S.analysis;
    const sig = [S.analysisStatus, a?.revision, a?.evaluated_at?.slice(0, 16), a?.status, a?.F, a?.exact].join("|");
    if (sig !== analysisSig) { analysisSig = sig; if (ANALYSIS_VIEWS.has(route)) renderView(); }
  } else if (what === "public") {
    const sig = signaturePublic();
    if (sig !== pubSig) { pubSig = sig; if (R.publicViews.has(route)) renderView(); }
    $("banner").textContent = isOfficer() && S.pubStatus === "error" && S.pub ? "Cannot reach the WarmLink server for public data. Showing the last loaded report; it may be out of date." : "";
    openPending();
  }
});

// ------------------------------------------------------------------ wiring
document.querySelectorAll("[data-icon]").forEach((s) => (s.outerHTML = icon(s.dataset.icon)));
$("menuBtn").innerHTML = icon("menu");
$("navClose").innerHTML = icon("close");
$("detailClose").innerHTML = icon("close");
$("closeForm").innerHTML = icon("close");
$("bell").insertAdjacentHTML("afterbegin", icon("bell"));
$("reload").insertAdjacentHTML("afterbegin", icon("refresh"));

$("menuBtn").onclick = openNav;
// Selecting the page already shown fires no hashchange, so close the drawer here too.
$("nav").addEventListener("click", (e) => {
  const h = e.target.closest(".nav-grp-h");
  if (h) {
    const g = h.parentElement.dataset.grp;
    if (openGroups.has(g)) openGroups.delete(g); else openGroups.add(g);
    syncGroups();
    return;
  }
  if (e.target.closest("a")) closeNav();
});
$("navClose").onclick = closeNav;
$("scrim").onclick = closeNav;
$("collapseBtn").onclick = () => { saveSettings({ collapsed: !settings.collapsed }); applyCollapsed(); };
$("bell").onclick = () => ($("notif").hidden ? openNotif() : closeNotif());
$("profileBtn").onclick = () => ($("profileMenu").hidden ? openProfile() : closeProfile());
$("logoutBtn").onclick = async () => { closeProfile(); await logout(); };
$("detailClose").onclick = () => $("detail").close();
$("detail").addEventListener("close", () => {
  if (location.hash.includes("/ns/")) history.replaceState(null, "", "#intelligence/all");
  if (pendingRender) renderView();
});
for (const id of ["pform", "confirm"]) $(id).addEventListener("close", () => { if (pendingRender) renderView(); });
$("reload").onclick = async () => {
  $("reload").disabled = true;
  await Promise.all([isOfficer() ? refreshPublic() : null, refreshBoard(true)]);
  $("reload").disabled = false;
  toast("Reloaded.");
};
// Drop the current city's public data and load the selected city's.
function reloadPublic() {
  S.pub = null;
  S.pubStatus = "loading";
  pubSig = "";
  renderView(true);
  refreshPublic();
}
$("citySel").onchange = (e) => {
  saveSettings({ city: e.target.value });
  reloadPublic();
};

initSite();
initCommandForm();
initLocation();
initDemandDialog();
window.addEventListener("warmlink-demand", () => { if (R) renderShell(); });
initForms({
  saved: (message) => toast(message || "Saved."),
  notice: (message) => toast(message, true),
  closed: () => { if (pendingRender) renderView(); refreshBoard(); },
});

document.addEventListener("click", (e) => {
  if (!$("notif").hidden && !e.target.closest("#notif") && !e.target.closest("#bell")) closeNotif();
  if (!$("profileMenu").hidden && !e.target.closest(".profile")) closeProfile();
  if (!R) return;
  if (e.target.id === "markRead") {
    saveSettings({ lastSeen: S.board?.version || 0 });
    renderShell();
    renderNotif();
    return;
  }
  if (e.target.closest("#notif a")) closeNotif();
  // Board command buttons belong to the Duty Officer screens only. For other roles the
  // server would refuse the command anyway; the button is simply never wired.
  const act = isOfficer() ? e.target.closest("button[data-action]") : null;
  if (act && !act.closest("#edit")) {
    if (!openForm(act.dataset.action, act.dataset.key || "", { ref: act.dataset.ref })) {
      toast(S.boardStatus === "ok" ? "That record changed. Review the latest board." : "The board is unavailable. Reconnect before recording anything.", true);
      refreshBoard(true);
    }
    return;
  }
  const sh = isOfficer() ? e.target.closest("[data-shelter]") : null;
  if (sh) { intelligence.openShelter(sh.dataset.shelter); return; }
  const g = e.target.closest("[data-go]");
  if (g) { location.hash = g.dataset.go; return; }
  const r = e.target.closest("[data-retry]");
  if (r) { r.dataset.retry === "board" ? refreshBoard(true) : r.dataset.retry === "analysis" ? refreshAnalysis(true) : refreshPublic(); return; }
  if (e.target.closest("[data-close-detail]")) { $("detail").close(); return; }
  if (e.target.closest("#view") || e.target.closest("#detail")) {
    const res = view().click?.(e);
    if (res === "rerender") renderView(true);
    if (res === "reset") { applyCollapsed(); startPolling(); renderShell(); renderView(true); toast("Settings restored to defaults."); }
  }
});

$("view").addEventListener("input", (e) => view()?.input?.(e));
$("view").addEventListener("submit", (e) => {
  e.preventDefault();
  const res = view().submit?.(e);
  if (typeof res !== "string") return;
  if (res === "rerender") renderView(true);
  if (res === "polling" || res === "city") { startPolling(); toast("Settings saved."); }
  if (res === "city") reloadPublic();
  renderShell();
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (document.body.classList.contains("nav-open")) { closeNav(); $("menuBtn").focus(); }
  if (!$("notif").hidden) { closeNotif(); $("bell").focus(); }
  if (!$("profileMenu").hidden) { closeProfile(); $("profileBtn").focus(); }
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) { refreshBoard(); refreshPublic(); } });
window.addEventListener("online", async () => { if (R) connection(); await refreshBoard(true); refreshPublic(); if (isOfficer()) checkPending(); });
window.addEventListener("offline", () => R && connection());
window.addEventListener("hashchange", go);
// Redraws asked for by account tools. Never while someone is typing in a field.
window.addEventListener("warmlink-rerender", () => {
  if (!R || !R.boardViews.has(route)) return;
  const a = document.activeElement;
  if (a && $("view").contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName)) return;
  renderView();
});
// A screen asked to be drawn again (for example the import page after a file was read).
window.addEventListener("warmlink-redraw", () => renderView(true));
window.addEventListener("warmlink-refresh", async () => { await refreshBoard(true); renderView(true); });
window.addEventListener("warmlink-toast", (e) => toast(e.detail.text, e.detail.error));

// ------------------------------------------------------------------ start
onSession(onSessionChange);
refreshPublic();
startPolling();
loadSession().then(() => { booting = false; }); // announces the result through onSession: dashboard if signed in, public site if not
