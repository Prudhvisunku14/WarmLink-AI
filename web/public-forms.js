// Public, sessionless pages: Request Blankets, Report Someone in Need, Track a Request and the
// shelter confirmation link. None of these grants access to a dashboard: they post to
// /api/public/* and receive a reference (and, for requests, a private tracking token) only.
// The token is shown once on screen. It is never written to localStorage or sessionStorage.
import { $, safe, num, when, icon } from "./util.js";
import { S } from "./store.js";
import { apiUrl } from "./runtime-config.js";

const ORG = { government_shelter: "Government night shelter (DUSIB)", ngo_shelter: "NGO-operated shelter", community_centre: "Community relief centre", other_authorised: "Other authorised relief organisation" };
const URG = { low: "Low: can wait several days", normal: "Normal: within a few days", high: "High: within a day", critical: "Critical: tonight" };
const CONTACT = { phone: "Telephone", email: "Email", official_channel: "Reach me through the shelter's official channel (store nothing)" };
const LOC = { pavement: "Pavement or roadside", transport: "Bus stand, metro or railway area", bridge: "Under a bridge or flyover", market: "Market or commercial area", park: "Park or open ground", building: "Outside a building", other: "Somewhere else" };
const ASSIST = { blankets: "Blankets", shelter: "Shelter assistance", both: "Both blankets and shelter assistance", other: "Other assistance (needs officer review)" };
const STATUS_TONE = { pending: "grey", under_verification: "blue", verified: "green", partially_allocated: "blue", allocated: "blue", in_transit: "blue", partially_fulfilled: "green", fulfilled: "green", rejected: "red", duplicate: "grey", expired: "red" };

const opts = (map, sel = "") => Object.entries(map).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${safe(v)}</option>`).join("");
const id = () => crypto.randomUUID().replace(/-/g, "");
const form = { submission: "", opened: 0, geo: null, code: "" };

function fresh() { form.submission = id(); form.opened = Date.now(); form.geo = null; form.code = ""; }

const field = (name, label, attrs = "", help = "") =>
  `<label class="pf">${label}<input name="${name}" ${attrs}>${help ? `<small class="help">${help}</small>` : ""}<span class="field-err" id="err-${name}" aria-live="polite"></span></label>`;
const select = (name, label, map, help = "", blank = "Choose…") =>
  `<label class="pf">${label}<select name="${name}" required><option value="">${blank}</option>${opts(map)}</select>${help ? `<small class="help">${help}</small>` : ""}<span class="field-err" id="err-${name}" aria-live="polite"></span></label>`;
const area = (name, label, attrs = "", help = "") =>
  `<label class="pf">${label}<textarea name="${name}" rows="3" ${attrs}></textarea>${help ? `<small class="help">${help}</small>` : ""}<span class="field-err" id="err-${name}" aria-live="polite"></span></label>`;
const group = (title, body, note = "") => `<fieldset class="fgroup"><legend>${title}</legend>${note ? `<p class="muted small">${note}</p>` : ""}${body}</fieldset>`;
const tick = (name, text) => `<label class="tick"><input type="checkbox" name="${name}" required><span>${text}</span></label><span class="field-err" id="err-${name}" aria-live="polite"></span>`;
const honey = `<div class="hp" aria-hidden="true"><label>Leave this empty<input name="website" tabindex="-1" autocomplete="off"></label></div>`;
const minNow = () => { const d = new Date(Date.now() + 5.5 * 3600000 + 600000); return d.toISOString().slice(0, 16); };

const notice = `<div class="notice-card" role="note">${icon("info")}<div><strong>WarmLink is not an emergency service.</strong>
  <p class="small">For a medical emergency, danger or crime call <b>112</b>. WarmLink coordinates blanket distribution only. It does not provide medical, police or rescue services.</p></div></div>`;

function shell(title, lead, body, aside = "") {
  return `<main id="siteMain" tabindex="-1" class="pub"><div class="wrap pub-grid">
    <div class="pub-main"><p class="small"><a href="#home">${icon("arrow", "back")} Back to home</a></p>
      <h1>${title}</h1><p class="lead-sm">${lead}</p>${body}</div>
    <aside class="pub-aside" aria-label="About this form">${aside}</aside></div></main>`;
}

const privacyAside = (items) => `<div class="card aside-card"><h2>How your information is used</h2><ul class="plain-list tick-list">${items.map((x) => `<li>${icon("check")}<span>${x}</span></li>`).join("")}</ul></div>`;

// ------------------------------------------------------------------ shelter picker (DUSIB directory, never hard-coded)
function shelterRows() { return S.pub?.shelters?.rows || []; }

function pickerHtml() {
  const have = shelterRows().length;
  return `<div class="pf" id="pickerBox"><span class="lbl" id="pickLbl">Find your shelter in the DUSIB list</span>
    <input id="shelterQ" type="search" autocomplete="off" role="combobox" aria-expanded="false" aria-controls="shelterList" aria-labelledby="pickLbl" placeholder="${have ? "Search by name or code, for example 128" : "The shelter list is unavailable"}" ${have ? "" : "disabled"}>
    <ul id="shelterList" class="pick-list" role="listbox" hidden></ul>
    <p class="picked" id="picked" aria-live="polite" hidden></p>
    <small class="help">${have ? `${num(have)} shelters from the latest DUSIB report. Choosing one fills the official name and code.` : "The public shelter list could not be loaded. Choose another organisation type, or try again later."}</small>
    <span class="field-err" id="err-code" aria-live="polite"></span></div>`;
}

function showMatches(q) {
  const ul = $("shelterList"), input = $("shelterQ");
  const s = q.trim().toLowerCase();
  if (!s) { ul.hidden = true; input.setAttribute("aria-expanded", "false"); return; }
  const hits = shelterRows().filter((r) => String(r.code) === s.replace(/^ns\s*/, "") || r.name.toLowerCase().includes(s) || String(r.code).startsWith(s.replace(/^ns\s*/, ""))).slice(0, 8);
  ul.innerHTML = hits.length
    ? hits.map((r) => `<li role="option"><button type="button" data-pick="${safe(r.code)}"><b>${safe(r.name)}</b><span class="muted small">NS ${safe(r.code)} · ${safe(r.type || "")}</span></button></li>`).join("")
    : `<li class="muted small pick-none">No DUSIB shelter matches. If your organisation is not in the DUSIB list, choose another organisation type.</li>`;
  ul.hidden = false;
  input.setAttribute("aria-expanded", "true");
}

function pick(code) {
  const r = shelterRows().find((x) => String(x.code) === String(code));
  if (!r) return;
  form.code = String(r.code);
  $("picked").hidden = false;
  $("picked").innerHTML = `${icon("check")} <b>${safe(r.name)}</b> <span class="muted">· official code NS ${safe(r.code)}</span> <button type="button" class="btn small" data-unpick>Change</button>`;
  $("shelterList").hidden = true;
  $("shelterQ").hidden = true;
  $("shelterQ").setAttribute("aria-expanded", "false");
  const f = $("pubForm");
  if (f && !f.elements.area.value && r.type) f.elements.area.focus();
  const e = $("err-code"); if (e) e.textContent = "";
}

function unpick() { form.code = ""; $("picked").hidden = true; $("shelterQ").hidden = false; $("shelterQ").value = ""; $("shelterQ").focus(); }

function syncOrg() {
  const f = $("pubForm"); if (!f || !f.elements.org_type) return;
  const gov = f.elements.org_type.value === "government_shelter";
  $("govBlock").hidden = !gov;
  $("manualBlock").hidden = gov || !f.elements.org_type.value;
  f.elements.name.required = !gov;
  $("unverifiedNote").hidden = gov || !f.elements.org_type.value;
  if (!gov) { form.code = ""; }
}

function syncContact() {
  const f = $("pubForm"); if (!f) return;
  const m = f.elements.contact_method?.value;
  const row = $("contactRow");
  if (row) { row.hidden = !m || m === "official_channel"; f.elements.contact.required = !row.hidden; f.elements.contact.type = m === "email" ? "email" : "tel"; }
}

// ------------------------------------------------------------------ pages
function requestForm(invited) {
  const gov = invited ? `<p class="picked"><b>${safe(invited.name)}</b> <span class="muted">· official code NS ${safe(invited.code)}</span></p>` : "";
  const org = invited ? "" : group("A. Organisation information", `
      ${select("org_type", "Organisation type", ORG)}
      <div id="govBlock" hidden>${pickerHtml()}</div>
      <div id="manualBlock" hidden>${field("name", "Shelter or organisation name", 'maxlength="120" autocomplete="organization"', "Use the name people know it by.")}
        <p class="note-unverified" id="unverifiedNote" hidden>${icon("info")} Organisations outside the DUSIB list are <b>unverified</b> until a Duty Officer reviews them.</p></div>
      ${field("area", "Area or locality", 'maxlength="80" required autocomplete="off"')}
      <label class="pf">City<input name="city" value="Delhi" readonly aria-readonly="true"><small class="help">Delhi is the only city covered at present.</small></label>`);
  const orgInv = invited ? group("A. Your shelter", gov + field("area", "Area or locality", 'maxlength="80" required', "")) : "";
  return `<form id="pubForm" class="pub-form" data-kind="${invited ? "invite" : "request"}" novalidate>${honey}
    ${org}${orgInv}
    ${group("B. Requirement information", `
      <div class="two">${field("people", "People needing blanket assistance", 'type="number" inputmode="numeric" min="1" max="100000" required')}
      ${field("usable", "Usable blankets you already have for them", 'type="number" inputmode="numeric" min="0" max="100000" required')}</div>
      <div class="two">${field("requested", "Additional blankets requested", 'type="number" inputmode="numeric" min="1" max="100000" required', "Ask for what is actually missing. One extra person does not automatically mean one blanket.")}
      ${field("incoming", "Donations already confirmed (if known)", 'type="number" inputmode="numeric" min="0" max="100000"', "Leave empty if you do not know.")}</div>
      ${area("reason", "Reason for the requirement", 'maxlength="300" minlength="5" required', "For example: a cold spell, new arrivals, damaged blankets. No names or phone numbers.")}
      <div class="two">${field("needed_by", "Required delivery date and time (IST)", `type="datetime-local" min="${minNow()}" required`)}
      ${select("urgency", "Urgency", URG)}</div>`)}
    ${group("C. Verification information", `
      ${field("designation", "Your designation", 'maxlength="60" required autocomplete="organization-title"', "For example: caretaker, coordinator, trustee.")}
      ${select("contact_method", "Preferred contact method", CONTACT, "Contact details are visible only to Duty Officers and are removed after the request is closed.")}
      <div id="contactRow" hidden>${field("contact", "Contact detail", 'maxlength="160" autocomplete="off"', "Used only so a Duty Officer can verify this request.")}</div>
      ${tick("accurate", "I confirm that this information is accurate to the best of my knowledge.")}
      ${tick("consent", "I agree that an authorised Duty Officer may contact me to verify this request.")}
      <small class="help">Do not enter the names or identity details of the people being sheltered.</small>`)}
    <div class="form-actions"><button class="btn primary big" type="submit" id="pubSubmit">${invited ? "Send to the verification queue" : "Submit request"}</button></div>
    <p class="muted small">Every request starts as <b>pending</b>. Verification is done by a person, and submitting does not guarantee delivery.</p>
    <p class="err" id="pubError" role="alert" tabindex="-1"></p></form>`;
}

export function requestPage() {
  fresh();
  return shell("Request blankets", "Request blankets for a shelter, relief centre or organisation supporting people in need. A Duty Officer verifies every request before anything is planned.",
    notice + requestForm(null),
    privacyAside(["Your request is held as <b>pending</b> until a Duty Officer verifies it.", "Contact details are stored apart from the request and are visible to Duty Officers only.", "You receive a private tracking link. Keep it: it is the only way to see your status.", "Public shelter attendance never becomes a request on its own."]));
}

export function reportPage() {
  fresh();
  const body = `${notice}<form id="pubForm" class="pub-form" data-kind="report" novalidate>${honey}
    ${group("Where", `${select("location_type", "Type of location", LOC)}
      ${field("area", "Area or locality", 'maxlength="80" required')}
      ${field("landmark", "Nearby public landmark", 'maxlength="100" required', "A public place such as a metro station, market or temple. Not a private home.")}
      <div class="geo-box"><p class="small"><b>Optional: share your current location.</b> Your browser will ask for permission only after you press the button. The location is rounded to about 1 km, shown to Duty Officers only and is never put on a public map. You can type the area instead.</p>
        <button type="button" class="btn" id="geoBtn">${icon("pin")} Use my current location</button><p class="small" id="geoMsg" aria-live="polite"></p>
        <span class="field-err" id="err-geo" aria-live="polite"></span></div>`)}
    ${group("What you saw", `<div class="two">${field("people", "Approximate number of people", 'type="number" inputmode="numeric" min="1" max="500" required')}
      ${field("observed_at", "When you saw this (IST)", 'type="datetime-local" required')}</div>
      ${select("assistance", "Assistance that seems needed", ASSIST, "WarmLink distributes blankets only. Other needs are passed to a Duty Officer for review.")}
      ${area("notes", "Additional observations (optional)", 'maxlength="300"', "Describe the situation, not the people. Do not enter names, photos or identity details.")}`)}
    ${group("Follow-up (optional)", `<label class="tick"><input type="checkbox" name="follow_up" id="followUp"><span>A Duty Officer may contact me about this report.</span></label>
      <div id="followBlock" hidden>${select("contact_method", "How to reach you", { phone: "Telephone", email: "Email" })}
      ${field("contact", "Contact detail", 'maxlength="160" autocomplete="off"')}
      <label class="tick"><input type="checkbox" name="consent"><span>I consent to follow-up contact about this report.</span></label><span class="field-err" id="err-consent"></span></div>`)}
    <div class="form-actions"><button class="btn primary big" type="submit" id="pubSubmit">Send report</button></div>
    <p class="muted small">A report is an <b>unverified lead</b>. It never creates blanket demand and never dispatches a volunteer.</p>
    <p class="err" id="pubError" role="alert" tabindex="-1"></p></form>`;
  return shell("Report someone in need", "Help a relief coordinator identify people who may need blankets or shelter assistance outside registered shelters. No account is needed.", body,
    privacyAside(["No names, photographs or identity documents are collected.", "Exact positions of vulnerable people are never shown publicly.", "Reports are unverified leads that an officer reviews.", "Sensitive details are removed automatically after a retention period (30 days once closed, 60 days at most)."]));
}

export function trackPage() {
  return shell("Track a request", "Enter the reference and private tracking code you received when you submitted your request.",
    `<form id="trackForm" class="pub-form" novalidate>
      ${field("reference", "Request reference", 'placeholder="BR-XXXXXXXX" maxlength="12" required autocomplete="off" autocapitalize="characters"')}
      ${field("token", "Private tracking code", 'maxlength="64" required autocomplete="off" spellcheck="false"', "A reference alone never shows a request. Anyone holding the code can see its status, so keep it private.")}
      <div class="form-actions"><button class="btn primary" type="submit" id="trackBtn">Check status</button></div>
      <p class="err" id="pubError" role="alert" tabindex="-1"></p></form><div id="trackResult" aria-live="polite"></div>`,
    privacyAside(["You see only your own request.", "Officer notes and volunteer identities are never shown.", "Delivery progress comes from the physical delivery records, not from this page."]));
}

export function confirmPage(token) {
  fresh();
  return shell("Confirm blanket requirements", "A Duty Officer has sent you this private link to confirm your shelter's current blanket need.",
    `<div id="inviteBody"><div class="skeleton-block" aria-busy="true">Checking your link…</div></div>`,
    privacyAside(["This link works for one shelter and one submission.", "It does not give access to any other information.", "Your answer goes to a Duty Officer for verification. It does not create a delivery by itself."]));
}

// ------------------------------------------------------------------ browser validation (mirrors the server)
const CONTACTISH = /@|\d{7,}|https?:|www\./i;
function errs(f, kind) {
  const e = {}, v = (n) => (f.elements[n]?.value ?? "").trim();
  const need = (n, msg) => { if (!v(n)) e[n] = msg; };
  const int = (n, lo, hi, label, req = true) => {
    const t = v(n); if (!t) { if (req) e[n] = `Enter ${label}.`; return; }
    if (!/^\d+$/.test(t) || +t < lo || +t > hi) e[n] = `${label[0].toUpperCase() + label.slice(1)} must be a whole number from ${lo} to ${hi}.`;
  };
  const text = (n, lo, hi, label, req = true) => {
    const t = v(n); if (!t) { if (req) e[n] = `Enter ${label}.`; return; }
    if (t.length < lo || t.length > hi) e[n] = `${label[0].toUpperCase() + label.slice(1)} must be ${lo} to ${hi} characters.`;
    else if (CONTACTISH.test(t.replace(/\s/g, ""))) e[n] = `Remove phone numbers, emails and web links from ${label}.`;
  };
  const contact = () => {
    const m = v("contact_method");
    if (!m) { e.contact_method = "Choose how an officer may reach you."; return; }
    if (m === "official_channel") return;
    const c = v("contact");
    if (m === "phone" && !(/^[0-9+\-() ]{8,20}$/.test(c) && c.replace(/\D/g, "").length >= 8 && c.replace(/\D/g, "").length <= 15)) e.contact = "Enter a telephone number with 8 to 15 digits.";
    if (m === "email" && !/^[^@\s]{1,64}@[^@\s]{1,120}\.[A-Za-z]{2,}$/.test(c)) e.contact = "Enter a valid email address.";
  };
  const nowLocal = new Date(Date.now() + 5.5 * 3600000).toISOString().slice(0, 16);
  if (kind === "report") {
    need("location_type", "Choose the type of location.");
    text("area", 2, 80, "the area or locality"); text("landmark", 2, 100, "a nearby public landmark");
    int("people", 1, 500, "the approximate number of people"); need("assistance", "Choose the kind of help that seems needed.");
    if (!v("observed_at")) e.observed_at = "Enter when you saw this."; else if (v("observed_at") > nowLocal) e.observed_at = "That time is in the future.";
    text("notes", 0, 300, "your observations", false);
    if (f.elements.follow_up.checked) { contact(); if (f.elements.contact_method.value === "official_channel") e.contact_method = "Choose telephone or email."; if (!f.elements.consent.checked) e.consent = "Agree to follow-up contact, or untick the option."; }
    return e;
  }
  if (kind === "request") {
    need("org_type", "Choose the type of organisation.");
    if (v("org_type") === "government_shelter") { if (!form.code) e.code = "Choose your shelter from the DUSIB list."; } else if (v("org_type")) text("name", 2, 120, "the shelter or organisation name");
  }
  text("area", 2, 80, "the area or locality");
  int("people", 1, 100000, "the number of people needing blanket assistance"); int("usable", 0, 100000, "the number of usable blankets you have");
  int("requested", 1, 100000, "the number of additional blankets requested"); int("incoming", 0, 100000, "confirmed incoming donations", false);
  if (!e.people && !e.requested && +v("requested") > +v("people") * 10) e.requested = "That is more than ten blankets per person. Check the figures.";
  text("reason", 5, 300, "the reason for the requirement");
  if (!v("needed_by")) e.needed_by = "Enter the required delivery date and time."; else if (v("needed_by") <= nowLocal) e.needed_by = "The delivery time must be in the future.";
  need("urgency", "Choose an urgency level."); text("designation", 2, 60, "your designation"); contact();
  if (!f.elements.accurate.checked) e.accurate = "Confirm that the information is accurate.";
  if (!f.elements.consent.checked) e.consent = "Agree to authorised follow-up so a Duty Officer can verify the request.";
  return e;
}

function showErrors(f, e) {
  f.querySelectorAll(".field-err").forEach((s) => (s.textContent = ""));
  f.querySelectorAll("[aria-invalid]").forEach((x) => x.removeAttribute("aria-invalid"));
  let first = null;
  for (const [n, m] of Object.entries(e)) {
    const s = $(`err-${n}`); if (s) s.textContent = m;
    const el = f.elements[n]; if (el) { el.setAttribute("aria-invalid", "true"); el.setAttribute("aria-describedby", `err-${n}`); }
    if (!first) first = el || $("shelterQ");
  }
  if (first && !first.hidden) first.focus();
}

// ------------------------------------------------------------------ submission
async function post(path, body) {
  let res;
  try {
    res = await fetch(apiUrl(path), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch { return { status: 0, data: { error: "Cannot reach the WarmLink server. Your entries are kept: try again." } }; }
  let data = {};
  try { data = await res.json(); } catch { /* generic below */ }
  return { status: res.status, data, retry: res.headers.get("Retry-After") };
}

function payload(f, kind) {
  const v = Object.fromEntries(new FormData(f));
  const n = (x) => (v[x] === undefined || v[x] === "" ? null : Number(v[x]));
  const base = { submission_id: form.submission, opened: form.opened, website: v.website || "" };
  if (kind === "report") {
    return { ...base, location_type: v.location_type, area: v.area, landmark: v.landmark, people: n("people"), assistance: v.assistance,
      observed_at: v.observed_at, notes: v.notes || "", follow_up: !!f.elements.follow_up.checked, contact_method: v.contact_method, contact: v.contact,
      consent: !!f.elements.consent?.checked, geo: form.geo };
  }
  const out = { ...base, org_type: kind === "invite" ? "government_shelter" : v.org_type, code: form.code, name: v.name || "", area: v.area, city: "delhi", people: n("people"), usable: n("usable"),
    requested: n("requested"), incoming: n("incoming"), reason: v.reason, needed_by: v.needed_by, urgency: v.urgency, designation: v.designation,
    contact_method: v.contact_method, contact: v.contact || "", accurate: !!f.elements.accurate.checked, consent: !!f.elements.consent.checked };
  if (kind === "invite") out.token = invite.token;
  return out;
}

const invite = { token: "", shelter: null };

async function submitForm(f) {
  const kind = f.dataset.kind;
  $("pubError").textContent = "";
  const e = errs(f, kind);
  showErrors(f, e);
  if (Object.keys(e).length) { $("pubError").textContent = "Please correct the highlighted fields."; return; }
  const btn = $("pubSubmit");
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = "Sending…";
  const path = kind === "report" ? "/api/public/report" : kind === "invite" ? "/api/public/invite/submit" : "/api/public/request";
  const r = await post(path, payload(f, kind));
  btn.disabled = false; btn.textContent = label;
  if (r.status === 201) { $("site").innerHTML = success(kind, r.data); window.scrollTo(0, 0); $("siteMain")?.focus(); fresh(); return; }
  if (r.status === 422 && r.data.fields) { showErrors(f, r.data.fields); $("pubError").textContent = "Please correct the highlighted fields."; return; }
  const wait = r.status === 429 && r.retry ? ` Try again in about ${Math.max(1, Math.ceil(Number(r.retry) / 60))} minute(s).` : "";
  $("pubError").textContent = (r.data.error || "The submission could not be sent. Please try again.") + wait;
  $("pubError").focus();
}

function success(kind, d) {
  if (kind === "report") {
    return `<main id="siteMain" tabindex="-1" class="pub"><div class="wrap narrow"><div class="card success-card"><span class="ok-mark">${icon("check")}</span><h1>Report received</h1>
      <p>${safe(d.message)}</p><p>Reference <b class="ref">${safe(d.reference)}</b></p>
      ${d.tracking_token ? `<dl class="ref-list"><div><dt>Tracking code</dt><dd class="ref" id="trk">${safe(d.tracking_token)}</dd></div></dl>
        <p class="muted small">Keep the reference and this code to see the status of your report. It is shown only here. ${safe(d.track_note || "")}</p>
        <div class="controls"><a class="btn primary" href="#track/${safe(d.reference)}.${safe(d.tracking_token)}">Check status now</a></div>`
        : `<p class="muted small">There is no tracking page for this report. If someone is in immediate danger, call 112.</p>`}
      <p class="muted small">If someone is in immediate danger, call 112.</p><p><a class="btn" href="#home">Back to home</a></p></div></div></main>`;
  }
  const link = d.token ? `${location.origin}/#track/${d.reference}.${d.token}` : "";
  return `<main id="siteMain" tabindex="-1" class="pub"><div class="wrap narrow"><div class="card success-card"><span class="ok-mark">${icon("check")}</span><h1>Request received</h1>
    <p>${safe(d.message)}</p>
    <dl class="ref-list"><div><dt>Reference</dt><dd class="ref">${safe(d.reference)}</dd></div>
    ${d.token ? `<div><dt>Private tracking code</dt><dd class="ref" id="trk">${safe(d.token)}</dd></div>` : ""}</dl>
    ${d.token ? `<div class="notice-card" role="note">${icon("alert")}<div><strong>Keep this code private and save it now.</strong>
      <p class="small">It is shown only here and is the only way to see your request's status. WarmLink does not store it in your browser and cannot show it again.</p></div></div>
      <div class="controls"><button type="button" class="btn" data-copy="${safe(link)}">Copy tracking link</button><a class="btn primary" href="#track/${safe(d.reference)}.${safe(d.token)}">Check status now</a></div>` : ""}
    <p class="muted small">Status: <b>Submitted</b>. A Duty Officer will review and, where needed, contact you. Submitting does not guarantee delivery.</p>
    <p><a class="btn" href="#home">Back to home</a></p></div></div></main>`;
}

// ------------------------------------------------------------------ tracking
const money = (n) => (n === null || n === undefined ? "—" : num(n));
let lastTrack = { reference: "", token: "" };
// Receipt codes for loads on their way to this shelter. The shelter gives a code to the volunteer only after counting what was handed over.
function deliveriesView(d) {
  if (!d.deliveries || !d.deliveries.length) return "";
  const rows = d.deliveries.map((x) => `<li class="dl-code"><div><b>Delivery ${safe(x.delivery)}</b> <span class="muted small">${num(x.in_transit)} blankets on the way${x.received_so_far ? ` · ${num(x.received_so_far)} already received` : ""}</span></div>
    ${x.dispute ? `<p class="small"><b>A problem was reported.</b> A Duty Officer is reviewing it, so receipt is paused.</p>`
      : x.locked ? `<p class="small"><b>This code is locked</b> after too many wrong attempts. Ask the Duty Officer to issue a new one.</p>`
      : `<p>Receipt code: <b class="ref code-big" data-receipt-code="${safe(x.delivery)}">${safe(x.code)}</b> <span class="muted small">expires ${when(x.expires)}</span></p>`}
    <details class="small"><summary>Report a problem with this delivery</summary><form class="dispute-form" data-delivery="${safe(x.delivery)}" novalidate>
      <label>What is wrong?<textarea name="reason" rows="2" maxlength="300" required></textarea></label><button type="submit" class="btn">Report a problem</button><p class="small" role="status"></p></form></details></li>`).join("");
  return `<h3>Deliveries on their way</h3><div class="notice-card" role="note">${icon("info")}<div><strong>Count first, then give the code.</strong><p class="small">${safe(d.delivery_note || "")}</p></div></div><ul class="plain-list">${rows}</ul>`;
}
function trackView(d) {
  if (d.kind === "citizen_report") {
    return `<div class="card track-card"><div class="track-head"><div><p class="eyebrow">Report ${safe(d.reference)}</p><h2>Report of people who may need help</h2></div><span class="status-pill tone-blue">${safe(d.status_label)}</span></div>
      <p class="small">Submitted ${when(d.submitted)}</p><h3>Timeline</h3><ol class="timeline">${d.timeline.map((t) => `<li><span class="dot" aria-hidden="true"></span><div><b>${safe(t.label)}</b><br><span class="muted small">${when(t.time)}</span></div></li>`).join("")}</ol>
      <p class="muted small">${safe(d.note)}</p></div>`;
  }
  const tone = STATUS_TONE[d.status] || "grey";
  const p = d.progress;
  const progress = p ? `<div class="prog-grid" role="list">${[["Confirmed", p.confirmed], ["Outstanding", p.outstanding], ["Reserved", p.reserved], ["In transit", p.in_transit], ["Delivered and verified", p.delivered]]
    .map(([l, v]) => `<div class="prog-cell" role="listitem"><span class="muted small">${l}</span><b>${money(v)}</b></div>`).join("")}</div>
    <p class="muted small">Reserved, in-transit and delivered figures come from the delivery records. A request is fulfilled only after a Duty Officer records the shelter's confirmed receipt.</p>` : "";
  return `<div class="card track-card"><div class="track-head"><div><p class="eyebrow">Reference ${safe(d.reference)}</p><h2>${safe(d.organisation)}</h2>
    <p class="muted">${safe(d.area)}${d.official_code ? ` · official code NS ${safe(d.official_code)}` : ""}</p></div>
    <span class="status-pill tone-${tone}">${safe(d.status_label)}</span></div>
    <p class="small">Requested ${money(d.requested)} blankets · needed by ${when(d.needed_by)} · submitted ${when(d.submitted)}</p>${progress}
    ${d.valid_until ? `<p class="small muted">Verified requirement valid until ${when(d.valid_until)}.</p>` : ""}
    <h3>Timeline</h3><ol class="timeline">${d.timeline.map((t) => `<li><span class="dot" aria-hidden="true"></span><div><b>${safe(t.label)}</b>${t.note ? `<p class="small">${safe(t.note)}</p>` : ""}<span class="muted small">${when(t.time)}</span></div></li>`).join("")}</ol>
    ${deliveriesView(d)}
    <p class="muted small">${safe(d.note)}</p></div>`;
}

async function lookup(reference, token) {
  $("trackResult").innerHTML = `<div class="skeleton-block" aria-busy="true">Checking…</div>`;
  const r = await post("/api/public/track", { reference: reference.trim().toUpperCase(), token: token.trim() });
  lastTrack = { reference: reference.trim().toUpperCase(), token: token.trim() };
  if (r.status === 200) { $("trackResult").innerHTML = trackView(r.data); return; }
  const wait = r.status === 429 && r.retry ? ` Try again in about ${Math.max(1, Math.ceil(Number(r.retry) / 60))} minute(s).` : "";
  $("trackResult").innerHTML = "";
  $("pubError").textContent = (r.data.error || "We could not look that up.") + wait;
}

// ------------------------------------------------------------------ mounting
export async function mountPublic(name, arg) {
  if (name === "track" && arg) {
    const [ref, token] = arg.split(".");
    history.replaceState(null, "", "#track");  // remove the token from the address bar
    if (ref && token) { $("trackForm").elements.reference.value = ref; $("trackForm").elements.token.value = token; await lookup(ref, token); }
  }
  if (name === "confirm") await mountInvite(arg);
}

async function mountInvite(token) {
  invite.token = token || "";
  const r = await post("/api/public/invite", { token: invite.token });
  history.replaceState(null, "", "#confirm");  // keep the token out of history and screenshots
  const host = $("inviteBody");
  if (!host) return;
  if (r.status !== 200) {
    host.innerHTML = `<div class="state-card state-error">${icon("alert")}<div><h2>This link cannot be used</h2><p class="muted">${safe(r.data.error || "It may have expired, been replaced or already been used. Ask the Duty Officer for a new link.")}</p></div></div>`;
    return;
  }
  invite.shelter = r.data;
  form.code = r.data.code;
  host.innerHTML = `<p class="small muted">This link is for one shelter and expires ${when(r.data.expires)}.</p>${requestForm(r.data)}`;
}

export function initPublicForms() {
  const site = $("site");
  site.addEventListener("submit", (e) => {
    if (e.target.id === "pubForm") { e.preventDefault(); submitForm(e.target); }
    if (e.target.classList?.contains("dispute-form")) {
      e.preventDefault();
      const f = e.target, note = f.querySelector("p[role=status]");
      post("/api/public/dispute", { ...lastTrack, delivery: f.dataset.delivery, reason: f.elements.reason.value }).then((r) => {
        note.textContent = r.status === 201 ? r.data.message : (r.data.error || "It could not be sent.");
        if (r.status === 201) lookup(lastTrack.reference, lastTrack.token);
      });
    }
    if (e.target.id === "trackForm") {
      e.preventDefault();
      const f = e.target; $("pubError").textContent = "";
      if (!f.elements.reference.value.trim() || !f.elements.token.value.trim()) { $("pubError").textContent = "Enter both the reference and the tracking code."; return; }
      lookup(f.elements.reference.value, f.elements.token.value);
    }
  });
  site.addEventListener("input", (e) => {
    if (e.target.id === "shelterQ") showMatches(e.target.value);
    if (e.target.getAttribute?.("aria-invalid") && e.target.form?.id === "pubForm") { e.target.removeAttribute("aria-invalid"); $(`err-${e.target.name}`)?.replaceChildren(); }
  });
  site.addEventListener("change", (e) => {
    if (e.target.name === "org_type") syncOrg();
    if (e.target.name === "contact_method") syncContact();
    if (e.target.id === "followUp") { $("followBlock").hidden = !e.target.checked; }
  });
  site.addEventListener("click", async (e) => {
    const p = e.target.closest("[data-pick]"); if (p) { pick(p.dataset.pick); return; }
    if (e.target.closest("[data-unpick]")) { unpick(); return; }
    const c = e.target.closest("[data-copy]");
    if (c) { try { await navigator.clipboard.writeText(c.dataset.copy); c.textContent = "Copied"; } catch { c.textContent = "Select the code above and copy it"; } return; }
    if (e.target.closest("#geoBtn")) geo();
  });
}

function geo() {
  const msg = $("geoMsg");
  if (!navigator.geolocation) { msg.textContent = "This browser cannot share a location. Please type the area instead."; return; }
  msg.textContent = "Waiting for your permission…";
  navigator.geolocation.getCurrentPosition(
    (pos) => { form.geo = { lat: pos.coords.latitude, lon: pos.coords.longitude }; msg.textContent = "Location added, rounded to about 1 km. Only Duty Officers can see it. You can still correct the area above."; },
    (err) => { form.geo = null; msg.textContent = err.code === 1 ? "Permission was not given. That is fine: type the area and landmark instead." : "Your location could not be found. Please type the area and landmark instead."; },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
  );
}
