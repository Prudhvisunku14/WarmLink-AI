// The public site: landing page, sign-in and registration. Nothing here is
// operational: it shows live public data (DUSIB shelter reports and the forecast)
// and the three ways in. A role is never chosen here; it comes from the account.
import { $, safe, day, hour, num, temp, icon, hashText } from "./util.js";
import { S } from "./store.js";
import { A, login, register, verifyContact } from "./auth.js";
import { publicOrigin, skeleton } from "./components.js";
import { requestPage, reportPage, trackPage, confirmPage, mountPublic, initPublicForms } from "./public-forms.js";

const ROLES = {
  duty_officer: { label: "Duty Officer", text: "Monitor shelters, coordinate relief and optimise blanket distribution.", icon: "command", can: "Accounts are created by invitation only.",
    points: ["Live shelter and weather monitoring", "Verified inventory and requirements", "Read-only optimisation and backups"] },
  supplier: { label: "Supplier", text: "Register blanket inventory and coordinate handovers.", icon: "inventory", can: "A Duty Officer approves new organisations before first sign-in.",
    points: ["Record physically counted stock", "See only your own collection points", "Confirm handovers to volunteers"] },
  volunteer: { label: "Volunteer", text: "Discover pickups and deliver blankets.", icon: "deliveries", can: "Register and start right away.",
    points: ["Set when you can carry blankets", "Claim a pickup that fits you", "Confirm what the shelter received"] },
};
const ORG_TYPES = { ngo: "NGO", company: "Company", community_group: "Community group", religious_body: "Religious body", school_or_college: "School or college", individual: "Individual", other: "Other" };
const VEHICLES = { none: "Walking (no vehicle)", bicycle: "Bicycle", two_wheeler: "Motorcycle or scooter", auto_rickshaw: "Auto-rickshaw", car: "Car", van: "Van", truck: "Small goods vehicle" };
const AVAILABILITY = { weekday_daytime: "Weekday daytime", weekday_evening: "Weekday evenings", night: "Nights", weekends: "Weekends", flexible: "Flexible" };

const LOGO = `<svg width="38" height="38" viewBox="0 0 34 34" aria-hidden="true"><rect width="34" height="34" rx="9" fill="#f07a1c"/><g stroke="#0f2547" stroke-width="3.4" fill="none" stroke-linecap="round"><path d="M7 12v7a5 5 0 0 0 10 0V9M17 14v5a5 5 0 0 0 10 0v-7"/></g></svg>`;

const ILLUSTRATION = `<svg class="illus" viewBox="0 0 560 400" role="img" aria-label="Illustration: a blanket collection centre, a volunteer, a delivery van and a shelter joined by one distribution route">
  <defs><marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0l10 5-10 5z" fill="#f97316"/></marker></defs>
  <circle cx="280" cy="200" r="178" fill="#ffffff" opacity=".05"/>
  <g fill="#ffffff" opacity=".55"><circle cx="70" cy="60" r="2.5"/><circle cx="150" cy="38" r="2"/><circle cx="260" cy="50" r="2.5"/><circle cx="380" cy="34" r="2"/><circle cx="480" cy="70" r="2.5"/><circle cx="520" cy="150" r="2"/><circle cx="40" cy="150" r="2"/></g>
  <rect x="0" y="318" width="560" height="82" fill="#0b1b34"/>
  <path d="M0 318h560" stroke="#2a4470" stroke-width="2"/>
  <!-- collection centre -->
  <g><rect x="34" y="188" width="150" height="130" rx="6" fill="#e8eef9"/><path d="M26 192l83-58 83 58z" fill="#f97316"/><rect x="88" y="244" width="42" height="74" rx="3" fill="#2563eb"/>
  <rect x="46" y="212" width="28" height="22" rx="2" fill="#bcd0f0"/><rect x="144" y="212" width="28" height="22" rx="2" fill="#bcd0f0"/>
  <rect x="136" y="286" width="40" height="32" rx="3" fill="#fbbf24"/><rect x="136" y="270" width="40" height="16" rx="3" fill="#f59e0b"/><path d="M142 296h28M142 304h28" stroke="#fff7e0" stroke-width="2"/></g>
  <!-- volunteer carrying a blanket -->
  <g><circle cx="236" cy="262" r="13" fill="#fcd9b6"/><path d="M222 258a14 12 0 0 1 28 0z" fill="#0f2342"/><rect x="224" y="276" width="25" height="40" rx="9" fill="#16a34a"/><rect x="226" y="316" width="8" height="12" rx="2" fill="#0f2342"/><rect x="240" y="316" width="8" height="12" rx="2" fill="#0f2342"/>
  <rect x="246" y="282" width="34" height="20" rx="3" fill="#f97316"/><path d="M250 288h26M250 295h26" stroke="#ffd9bd" stroke-width="2"/></g>
  <!-- van -->
  <g><rect x="296" y="258" width="92" height="52" rx="6" fill="#ffffff"/><path d="M388 276h30l22 22v12h-52z" fill="#dbe6f7"/><path d="M396 282h20l14 14h-34z" fill="#2563eb" opacity=".8"/><rect x="306" y="270" width="64" height="8" rx="2" fill="#f97316"/><path d="M312 290h50" stroke="#9db4d8" stroke-width="3"/>
  <circle cx="330" cy="312" r="12" fill="#0f172a"/><circle cx="330" cy="312" r="5" fill="#9db4d8"/><circle cx="412" cy="312" r="12" fill="#0f172a"/><circle cx="412" cy="312" r="5" fill="#9db4d8"/></g>
  <!-- shelter -->
  <g><rect x="446" y="214" width="96" height="104" rx="5" fill="#e8eef9"/><path d="M436 218l58-50 58 50z" fill="#2563eb"/><rect x="480" y="268" width="28" height="50" rx="3" fill="#0f2342"/><rect x="458" y="236" width="22" height="22" rx="2" fill="#fcd34d"/><rect x="508" y="236" width="22" height="22" rx="2" fill="#fcd34d"/>
  <path d="M494 196c-6-8-16-2-10 6l10 9 10-9c6-8-4-14-10-6z" fill="#f97316"/></g>
  <!-- connected workflow -->
  <path d="M110 120C180 70 300 70 370 120S470 120 494 150" fill="none" stroke="#f97316" stroke-width="3" stroke-dasharray="7 7" marker-end="url(#ar)"/>
  <g fill="#0f2342" stroke="#f97316" stroke-width="3"><circle cx="110" cy="120" r="14"/><circle cx="290" cy="82" r="14"/><circle cx="440" cy="118" r="14"/></g>
  <g fill="#fff" font-family="Segoe UI, Arial, sans-serif" font-size="14" font-weight="700" text-anchor="middle"><text x="110" y="125">1</text><text x="290" y="87">2</text><text x="440" y="123">3</text></g>
  <g fill="#c9d7ee" font-family="Segoe UI, Arial, sans-serif" font-size="13" text-anchor="middle"><text x="110" y="96">Count</text><text x="290" y="58">Collect</text><text x="440" y="94">Deliver</text></g>
</svg>`;
const opts = (map, sel = "") => Object.entries(map).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${safe(v)}</option>`).join("");

// ------------------------------------------------------------------ routing
export function siteRoute() {
  const raw = hashText();
  if (raw === null) return { name: "home" };     // a malformed address (a stray "%") shows the landing page instead of throwing a URIError
  const [path, query = ""] = raw.split("?");
  const [name = "home", role = ""] = path.split("/");
  const params = new URLSearchParams(query);
  if (name === "login" && ROLES[role]) return { name, role };
  if (name === "register" && ROLES[role]) return { name, role, token: params.get("token") || "" };
  if (name === "login" || name === "register") return { name: "choose", mode: name };
  if (name === "denied") return { name: "denied" };
  if (["request", "report", "track", "confirm"].includes(name)) return { name, arg: role };
  return { name: "home" };
}

// ------------------------------------------------------------------ live public panel
function live() {
  if (S.pubStatus === "loading" && !S.pub) return skeleton(2, 4);
  if (!S.pub) return `<div class="state-card state-error">${icon("alert")}<div><h3>Live monitoring is temporarily unavailable</h3><p class="muted">WarmLink could not reach its public data sources. Nothing is shown rather than something out of date.</p></div></div>`;
  const src = S.pub.sources, sh = S.pub.shelters, w = S.pub.weather;
  const chips = `<div class="chips">${src.shelter ? `<span class="chip"><span>DUSIB shelter report</span> ${publicOrigin(src.shelter)}</span>` : ""}${src.weather ? `<span class="chip"><span>Weather forecast</span> ${publicOrigin(src.weather)}</span>` : ""}</div>`;
  const stat = (label, value, sub) => `<div class="stat"><p class="stat-label">${label}</p><p class="stat-value">${value}</p><p class="stat-sub">${sub}</p></div>`;
  const shelters = sh
    ? [stat("Monitored shelters", num(sh.counts.shelters), "in the DUSIB report window"),
       stat(`Reporting · night of ${day(sh.latest_night)}`, num(sh.counts.reported), `${num(sh.counts.missing + sh.counts.no_reports)} missing a report`),
       stat("People reported", num(sh.counts.reported_attendance), "in reporting shelters, not blanket demand"),
       stat("Above listed capacity", num(sh.counts.over_capacity), `on the night of ${day(sh.latest_night)}`)].join("")
    : `<div class="stat stat-wide"><p class="stat-label">Shelter reports</p><p class="stat-value"><span class="unknown">Unavailable</span></p><p class="stat-sub">${safe(src.shelter?.freshness?.detail || "")}</p></div>`;
  const weather = w
    ? stat("Coldest hour tonight", temp(w.night.min_apparent_c), `feels like, at ${hour(w.night.min_apparent_time)} IST · ${safe(w.point.label)}`)
    : `<div class="stat"><p class="stat-label">Coldest hour tonight</p><p class="stat-value"><span class="unknown">Unavailable</span></p><p class="stat-sub">${safe(src.weather?.freshness?.detail || "")}</p></div>`;
  return `${chips}<div class="stats" role="list">${shelters}${weather}</div>
    <p class="muted small">Public context only. Attendance and weather never create blanket stock, requests, volunteers or deliveries. Shelter reports by <a href="https://delhishelterboard.in/occupancy-report/index-dt.php" target="_blank" rel="noopener">DUSIB</a>; weather by <a href="https://open-meteo.com/" target="_blank" rel="noopener">Open-Meteo.com</a> (CC BY 4.0).</p>`;
}

export function updateLive() {
  const el = $("livePanel");
  if (el) el.innerHTML = live();
}

// ------------------------------------------------------------------ pages
const header = () => `<header class="site-head"><div class="site-bar">
    <a class="site-brand" href="#home" aria-label="WarmLink AI home">${LOGO}<span><strong>WarmLink <span>AI</span></strong><small>Winter relief coordination</small></span></a>
    <nav class="site-nav" aria-label="Site"><a href="#request">Request blankets</a><a href="#report">Report someone in need</a><a href="#roles">Roles</a><a href="#live">Live monitoring</a><a href="#how">How it works</a></nav>
    <div class="site-actions"><a class="btn" href="#login">Log in</a>
      <details class="site-menu" id="siteMenu"><summary aria-label="Open menu">${icon("menu")}</summary>
        <nav aria-label="Site menu"><a href="#request">Request blankets</a><a href="#report">Report someone in need</a><a href="#track">Track a request</a><a href="#roles">Select your role</a><a href="#live">Live monitoring</a><a href="#how">How it works</a><a href="#tech">Data sources</a></nav></details></div>
  </div></header>`;

const footer = () => `<footer class="site-foot"><div class="foot-grid"><div><strong>WarmLink AI</strong><p class="muted small">Team BOOMERS · AWS Winter Hacks 2026</p></div>
  <div><p class="small">Coverage: Delhi (NCT). All times IST.</p><p class="muted small">Public shelter attendance and weather are context only. WarmLink never invents stock, requests, volunteers or deliveries.</p></div></div></footer>`;

function home() {
  const cards = Object.entries(ROLES).map(([k, r]) => `<article class="role-card rc-${k}" aria-labelledby="rc-${k}">
      <span class="role-ico">${icon(r.icon)}</span><h3 id="rc-${k}">${r.label.toUpperCase()}</h3><p>${r.text}</p>
      <ul class="rc-points">${r.points.map((x) => `<li>${icon("check")}<span>${x}</span></li>`).join("")}</ul><p class="muted small">${r.can}</p>
      <div class="controls">${k === "duty_officer" ? `<a class="btn primary" href="#login/${k}">Login as Duty Officer</a>` : `<a class="btn primary" href="#login/${k}">Login</a><a class="btn" href="#register/${k}">Register</a>`}</div></article>`).join("");
  const steps = [
    ["See the cold-night picture", "Public DUSIB shelter reports and the Open-Meteo forecast show where and when pressure may be highest. This is context, never stock."],
    ["Count what exists", "Suppliers record blankets they have physically counted. Shelters' requests are confirmed by a Duty Officer."],
    ["Plan the best match", "A max-flow planner finds the most blankets that can actually be assigned, with backups. A Duty Officer approves every plan."],
    ["Deliver and confirm", "Volunteers claim pickups, collect from suppliers and deliver. Shelters confirm exactly what they received."],
  ].map(([t, d], i) => `<li><span class="step-n" aria-hidden="true">${i + 1}</span><div><h3>${t}</h3><p class="muted">${d}</p></div></li>`).join("");
  const tech = [
    ["shelters", "DUSIB shelter reports", "Public night-by-night occupancy for Delhi's night shelters, fetched and validated by WarmLink."],
    ["weather", "Open-Meteo forecast", "Hourly air and apparent temperature for the coming night (CC BY 4.0)."],
    ["operations", "Exact max-flow planning", "Stock, confirmed requests and volunteer routes are matched by a maximum-flow algorithm."],
    ["check", "Role-based access", "Duty Officers, suppliers and volunteers each see only what their account allows."],
  ].map(([ic, h, d]) => `<article class="tech-card"><span class="role-ico">${icon(ic)}</span><h3>${h}</h3><p class="muted small">${d}</p></article>`).join("");
  return `${header()}<main id="siteMain" tabindex="-1">
    <section class="hero"><div class="hero-in"><div class="hero-copy"><p class="eyebrow">Delhi · Winter relief</p>
      <h1>Coordinate winter relief. Get blankets to the shelters that need them, tonight.</h1>
      <p class="lead">WarmLink AI helps duty officers, suppliers and volunteers coordinate winter blanket distribution using real public shelter reports, the live forecast and inventory that people have physically verified.</p>
      <div class="controls"><a class="btn primary big" href="#roles">Get Started</a><a class="btn ghost big" href="#live">Explore Live Monitoring</a></div></div>
      <div class="hero-art">${ILLUSTRATION}</div></div></section>
    <section class="band-section help-band" id="help" aria-labelledby="helpH"><div class="wrap"><h2 id="helpH">Need blankets or know someone who does?</h2>
      <p class="muted sec-sub">No account needed. Every request and report is checked by a Duty Officer before anything is planned.</p>
      <div class="help-grid">
        <article class="help-card hc-request" aria-labelledby="hc-req"><span class="role-ico">${icon("box")}</span><h3 id="hc-req">Request Blankets</h3>
          <p>Request blankets for a shelter, relief centre or organisation supporting people in need.</p><div class="controls"><a class="btn primary" href="#request">Request Blankets</a><a class="btn" href="#track">Track a request</a></div></article>
        <article class="help-card hc-report" aria-labelledby="hc-rep"><span class="role-ico">${icon("pin")}</span><h3 id="hc-rep">Report Someone in Need</h3>
          <p>Help a relief coordinator identify people who may require blankets or shelter assistance.</p><div class="controls"><a class="btn primary" href="#report">Report Someone in Need</a></div></article>
      </div></div></section>
    <section class="band-section" id="roles" aria-labelledby="rolesH"><div class="wrap"><h2 id="rolesH">Select your role</h2><p class="muted sec-sub">Your role is set by your account and enforced by the server.</p><div class="role-grid">${cards}</div></div></section>
    <section class="band-section alt" id="live" aria-labelledby="liveH"><div class="wrap"><h2 id="liveH">Live public monitoring · Delhi</h2><div id="livePanel">${live()}</div></div></section>
    <section class="band-section" id="how" aria-labelledby="howH"><div class="wrap"><h2 id="howH">How WarmLink works</h2><ol class="how">${steps}</ol></div></section>
    <section class="band-section alt" id="tech" aria-labelledby="techH"><div class="wrap"><h2 id="techH">Technology and data sources</h2><div class="tech-grid">${tech}</div></div></section>
    </main>${footer()}`;
}

function choose(mode) {
  const items = Object.entries(ROLES).filter(([k]) => mode === "login" || k !== "duty_officer").map(([k, r]) => `<a class="role-pick rp-${k}" href="#${mode}/${k}"><span class="role-ico">${icon(r.icon)}</span><span><b>${r.label}</b><span class="muted small">${r.text}</span></span>${icon("arrow")}</a>`).join("");
  return `${header()}<main id="siteMain" tabindex="-1"><div class="wrap narrow"><h1>${mode === "login" ? "Log in as…" : "Register as…"}</h1>
    <p class="muted">${mode === "login" ? "Choose the dashboard you use." : "Duty Officer accounts are by invitation from an existing Duty Officer."}</p><div class="role-pick-list">${items}</div><p class="small"><a href="#home">${icon("arrow", "back")} Back to home</a></p></div></main>${footer()}`;
}

const pw = (id, label, auto) => `<label>${label}<span class="pw"><input id="${id}" name="${id}" type="password" autocomplete="${auto}" minlength="${auto === "new-password" ? 10 : 1}" maxlength="128" required></span></label>`;
const f = (name, label, attrs = "", help = "") => `<label>${label}<input name="${name}" ${attrs}></label>${help ? `<small class="help">${help}</small>` : ""}`;
const showPw = `<label class="tick pw-toggle"><input type="checkbox" id="showPw"><span>${icon("eye")} Show password</span></label>`;
const group = (title, body, note = "") => `<fieldset class="fgroup"><legend>${title}</legend>${note ? `<p class="muted small">${note}</p>` : ""}${body}</fieldset>`;

// Two columns on desktop: who you are signing in as on the left, the form on the right.
function authShell(role, kind, form) {
  const r = ROLES[role];
  return `${header()}<main id="siteMain" tabindex="-1"><div class="auth-split rc-${role}">
    <aside class="auth-side" aria-label="${r.label}">
      <span class="role-badge">${icon(r.icon)} ${r.label}</span>
      <h2>${kind === "login" ? `Welcome back` : `Join WarmLink as ${role === "supplier" ? "a supplier" : role === "volunteer" ? "a volunteer" : "a Duty Officer"}`}</h2>
      <p>${r.text}</p>
      <ul class="rc-points">${r.points.map((x) => `<li>${icon("check")}<span>${x}</span></li>`).join("")}</ul>
      <div class="auth-art">${ILLUSTRATION.replace('class="illus"', 'class="illus" aria-hidden="true" focusable="false"').replace(/role="img" aria-label="[^"]*"/, "").replace('id="ar"', 'id="ar2"').replace("url(#ar)", "url(#ar2)")}</div>
    </aside>
    <div class="auth-main">${form}</div></div></main>${footer()}`;
}

function loginPage(role) {
  const r = ROLES[role];
  const notice = A.reason ? `<div class="notice" role="status">${icon("info")}<p>${safe(A.reason)}</p></div>` : "";
  A.reason = "";
  return authShell(role, "login", `<form id="authForm" class="auth-card" data-mode="login" data-role="${role}" novalidate>
    <p class="eyebrow dark">${r.label}</p><h1>${r.label} log in</h1><p class="muted">Sign in with the email and password for your ${r.label.toLowerCase()} account.</p>${notice}
    ${f("email", "Email", 'type="email" autocomplete="username" inputmode="email" maxlength="254" required')}
    ${pw("password", "Password", "current-password")}
    ${showPw}
    <div id="authError" role="alert" class="form-error"></div>
    <button type="submit" class="btn primary full" id="authSubmit">Log in</button>
    <p class="muted small">${role === "duty_officer" ? "Duty Officer accounts are created by invitation or by the system administrator." : `New here? <a href="#register/${role}">Register as a ${r.label.toLowerCase()}</a>.`}</p>
    <p class="small"><a href="#home">${icon("arrow", "back")} Back to home</a></p>
  </form>`);
}

function registerPage(role, token) {
  const r = ROLES[role];
  const creds = group("Account credentials", `${f("email", "Email", 'type="email" autocomplete="username" inputmode="email" maxlength="254" required', "Used only to sign in. It is not shown to volunteers or suppliers.")}
    ${pw("password", "Password", "new-password")}<small class="help">At least 10 characters. Avoid common passwords.</small>${showPw}`);
  let fields = "";
  if (role === "supplier") {
    fields = group("Organisation information", `${f("org_name", "Organisation name", 'maxlength="80" autocomplete="organization" required')}
      <label>Organisation type<select name="org_type" required>${opts(ORG_TYPES)}</select></label>
      ${f("org_code", "Organisation code", 'maxlength="50" autocomplete="off" required', "A short code you choose, for example your registered abbreviation. Letters, numbers and . _ ( ) - / only.")}`)
      + group("Collection information", f("collection_area", "Collection area", 'maxlength="80" autocomplete="off" required', "A neighbourhood or locality. Do not enter a phone number or email."))
      + group("Enrolment code (optional)", f("enrolment_code", "Enrolment code", 'maxlength="40" autocomplete="off" spellcheck="false"', "Only if a Duty Officer already verified your organisation and gave you a single-use code (it starts with ENR-). With a valid code your account can be approved automatically. Without one, a Duty Officer reviews your application. A matching organisation name alone is never proof."))
      + creds;
  } else if (role === "volunteer") {
    fields = group("Personal identification", f("display_name", "Display name or code", 'maxlength="50" autocomplete="off" required', "Shown on assignments. Use a name or code, never a phone number or email."))
      + group("Transportation information", `${f("service_area", "Service area", 'maxlength="80" autocomplete="off" required')}
        <label>Vehicle type<select name="vehicle_type" required>${opts(VEHICLES)}</select></label>
        <label>Carrying capacity (blankets)<input name="capacity" type="number" inputmode="numeric" min="1" max="100000" step="1" required></label>`)
      + group("Availability preferences", `<label>Usual availability<select name="availability" required>${opts(AVAILABILITY)}</select></label>`,
        "This is only a general preference. It does not make you eligible for pickups. After signing in you confirm a shift with a start and end time on the Availability screen, and only a confirmed shift lets you claim pickups.")
      + creds;
  } else {
    fields = group("Officer identification", `${f("display_name", "Name or code", 'maxlength="80" autocomplete="off" required')}${f("code", "Officer code", 'maxlength="50" autocomplete="off" required', "Recorded on every change you make.")}
      ${f("invitation", "Invitation code", `autocomplete="off" required value="${safe(token)}"`, "From the invitation link a Duty Officer sent you.")}`) + creds;
  }
  return authShell(role, "register", `<form id="authForm" class="auth-card wide" data-mode="register" data-role="${role}" novalidate>
    <p class="eyebrow dark">${r.label}</p><h1>Register as ${r.label.toLowerCase() === "supplier" ? "a supplier" : r.label.toLowerCase() === "volunteer" ? "a volunteer" : "a Duty Officer"}</h1><p class="muted">${safe(r.can)}</p>
    ${fields}
    <div id="authError" role="alert" class="form-error"></div>
    <button type="submit" class="btn primary full" id="authSubmit">Create account</button>
    <p class="muted small">Already registered? <a href="#login/${role}">Log in</a></p>
    <p class="small"><a href="#home">${icon("arrow", "back")} Back to home</a></p>
  </form>`);
}

// Volunteer contact confirmation: the one-time code sent to the registered address. In Demo Mode the code is SIMULATED and shown here.
function contactPage(email, c, message) {
  const sim = c.shown_code ? `<div class="notice-card" role="note">${icon("info")}<div><strong>SIMULATED: no email was sent.</strong><p class="small">${safe(c.note || "")} Demonstration code: <b class="ref" id="simCode">${safe(c.shown_code)}</b></p></div></div>` : "";
  return `${header()}<main id="siteMain" tabindex="-1"><div class="auth-wrap"><form id="contactForm" class="auth-card" data-email="${safe(email)}" novalidate><span class="ok-mark">${icon("check")}</span><h1>Confirm your contact details</h1>
    <p>${safe(message)}</p>${sim}
    <label>Confirmation code<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="12" required></label>
    <div id="authError" role="alert" class="form-error"></div>
    <button type="submit" class="btn primary full" id="authSubmit">Confirm and activate</button>
    <p class="muted small">Registering does not make you available for pickups. After signing in you register a shift on the Availability screen.</p></form></div></main>${footer()}`;
}

function done(role, message) {
  return `${header()}<main id="siteMain" tabindex="-1"><div class="auth-wrap"><div class="auth-card" role="status"><span class="ok-mark">${icon("check")}</span><h1>${role === "supplier" ? "Application received" : "Account created"}</h1>
    <p>${safe(message)}</p><a class="btn primary full" href="#login/${role}">Go to log in</a></div></div></main>${footer()}`;
}

export function denied(title = "Access denied", text = "Your account does not have access to this page.", home = "#") {
  return `<section class="denied card" role="alert"><h2>${safe(title)}</h2><p>${safe(text)}</p><a class="btn primary" href="${safe(home)}">Back to your dashboard</a></section>`;
}

function deniedPage() {
  return `${header()}<main id="siteMain" tabindex="-1"><div class="auth-wrap"><div class="auth-card" role="alert"><h1>Access denied</h1>
    <p>You need to sign in to use that page, or your account does not have permission to use it.</p><a class="btn primary full" href="#login">Log in</a></div></div></main>${footer()}`;
}

// ------------------------------------------------------------------ mounting
export function renderSite() {
  const r = siteRoute();
  const html = r.name === "login" ? loginPage(r.role) : r.name === "register" ? registerPage(r.role, r.token)
    : r.name === "choose" ? choose(r.mode) : r.name === "denied" ? deniedPage()
    : ["request", "report", "track", "confirm"].includes(r.name)
      ? header() + (r.name === "request" ? requestPage() : r.name === "report" ? reportPage() : r.name === "track" ? trackPage() : confirmPage(r.arg)) + footer() : home();
  const host = $("site");
  host.innerHTML = html;
  const title = { login: `${ROLES[r.role]?.label} log in`, register: `Register · ${ROLES[r.role]?.label}`, choose: r.mode === "login" ? "Log in" : "Register", denied: "Access denied", home: "Winter relief coordination",
    request: "Request blankets", report: "Report someone in need", track: "Track a request", confirm: "Confirm blanket requirements" }[r.name];
  document.title = `${title} · WarmLink AI`;
  if (["track", "confirm"].includes(r.name)) mountPublic(r.name, r.arg);
  if (r.name === "home") {
    const anchor = location.hash.replace("#", "");
    if (["live", "how", "roles", "tech", "help"].includes(anchor)) document.getElementById(anchor)?.scrollIntoView();
  }
}

function fail(text, field) {
  const e = $("authError");
  e.textContent = text;
  document.querySelectorAll("#authForm [aria-invalid]").forEach((x) => x.removeAttribute("aria-invalid"));
  if (field) { const el = document.querySelector(`#authForm [name="${field}"]`); el?.setAttribute("aria-invalid", "true"); el?.focus(); }
  else e.focus?.();
}

// Which input a server reason belongs to, so focus moves to the field to fix.
const fieldFor = (reason, role) => ({
  name: role === "supplier" ? "org_name" : "display_name",
  code: role === "supplier" ? "org_code" : "code",
  area: role === "supplier" ? "collection_area" : "service_area",
  capacity: "capacity", password: "password", email: "email", invitation: "invitation",
  org_type: "org_type", vehicle: "vehicle_type", availability: "availability", unlinked: "display_name",
})[reason];

// Inline validation: a message under each invalid field, focus on the first one.
function fieldMessage(el) {
  const v = el.validity;
  if (v.valueMissing) return "This field is required.";
  if (v.typeMismatch) return "Enter a valid email address.";
  if (v.tooShort) return `Use at least ${el.minLength} characters.`;
  if (v.rangeUnderflow || v.rangeOverflow || v.badInput) return "Enter a whole number in the allowed range.";
  return el.validationMessage || "Check this value.";
}
function mark(el) {
  const label = el.closest("label");
  let msg = label?.querySelector(".field-err");
  if (el.validity.valid) { el.removeAttribute("aria-invalid"); el.removeAttribute("aria-describedby"); msg?.remove(); return true; }
  if (!msg) { msg = document.createElement("span"); msg.className = "field-err"; msg.id = `err-${el.name}`; label.appendChild(msg); }
  msg.textContent = fieldMessage(el);
  el.setAttribute("aria-invalid", "true");
  el.setAttribute("aria-describedby", msg.id);
  return false;
}
function validateForm(form) {
  const bad = [...form.elements].filter((el) => el.willValidate && !mark(el));
  if (bad.length) { $("authError").textContent = "Please correct the highlighted fields."; bad[0].focus(); return false; }
  return true;
}

async function submit(form) {
  const mode = form.dataset.mode, role = form.dataset.role;
  const v = Object.fromEntries(new FormData(form));
  $("authError").textContent = "";
  if (!validateForm(form)) return;
  const btn = $("authSubmit");
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = mode === "login" ? "Logging in…" : "Creating account…";
  try {
    if (mode === "login") {
      const r = await login(v.email.trim(), v.password);
      if (r.status !== 200) {
        const wait = r.status === 429 && r.retry ? ` Try again in ${Math.ceil(Number(r.retry) / 60)} minute(s).` : "";
        fail((r.data.error || "Could not log in.") + wait);
      }
      return; // on success the session listener opens the dashboard
    }
    const body = { ...v, role };
    if (role === "volunteer") body.capacity = Number(v.capacity);
    const r = await register(body);
    if (r.status === 201 && role === "volunteer" && r.data.status === "pending" && r.data.contact?.available) { $("site").innerHTML = contactPage(v.email.trim(), r.data.contact, r.data.message); return; }
    if (r.status === 201) { $("site").innerHTML = done(role, r.data.message); return; }
    fail(r.data.error || "Could not create the account.", fieldFor(r.data.reason, role));
  } finally {
    const again = $("authSubmit");
    if (again) { again.disabled = false; again.textContent = label; }
  }
}

export function initSite() {
  initPublicForms();
  $("site").addEventListener("submit", async (e) => {
    if (e.target.id === "authForm") { e.preventDefault(); submit(e.target); }
    if (e.target.id === "contactForm") {
      e.preventDefault();
      const code = e.target.elements.code.value.trim();
      if (!code) { $("authError").textContent = "Enter the confirmation code."; return; }
      $("authSubmit").disabled = true;
      const r = await verifyContact({ email: e.target.dataset.email, code });
      if (r.status === 200) { $("site").innerHTML = done("volunteer", r.data.message); return; }
      $("authSubmit").disabled = false;
      $("authError").textContent = r.data.error || "That code was not accepted.";
    }
  });
  $("site").addEventListener("focusout", (e) => { if (e.target.closest?.("#authForm") && e.target.willValidate && e.target.value !== "") mark(e.target); });
  $("site").addEventListener("input", (e) => { if (e.target.getAttribute?.("aria-invalid")) mark(e.target); });
  $("site").addEventListener("change", (e) => {
    if (e.target.id === "showPw") document.querySelectorAll("#authForm input[name=password]").forEach((i) => (i.type = e.target.checked ? "text" : "password"));
  });
}
