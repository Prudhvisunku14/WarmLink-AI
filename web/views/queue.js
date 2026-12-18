// Verification Queue (Duty Officer). Without an argument: requests waiting for a person, plus the secure
// shelter verification links. With a reference (#queue/BR-XXXXXXXX): the full verification workspace for one
// request. Only a Duty Officer can verify, and verification writes the confirmed shortage to the board through
// the ordinary request command, so the board stays the single ledger of confirmed demand.
import { safe, num, icon, when } from "../util.js";
import { S } from "../store.js";
import { officerPost } from "../api.js";
import { need, slot, DM, loading, failed, empty, pill, urgencyPill, common, refresh, dt, fmt, openAction, post, opts, ORG, URG, METHODS, SOURCE, STATUS, OPS } from "./demand-core.js";
import { requestRows } from "./incoming.js";
import { sectionHead } from "../components.js";
import { toast, confirmDialog } from "../portal/ui.js";

export const meta = { title: "Verification Queue", sub: "Confirm requirements with the shelter before anything is planned. Verification is recorded, repeatable and never automatic." };

let created = null;  // the link just created, kept in memory only until dismissed
const hoursFrom = (h) => new Date(Date.now() + 5.5 * 3600000 + h * 3600000).toISOString().slice(0, 16);

// ------------------------------------------------------------------ invitation links
export function inviteDialog(code = "", name = "") {
  const rows = S.pub?.shelters?.rows || [];
  openAction({
    title: "Create a shelter verification link",
    hint: "The link is for one shelter, expires, and works for one submission. WarmLink does not send it: copy it and share it yourself.",
    fields: `<label>Shelter (DUSIB)<input name="shelter" list="dusibList" required value="${code ? safe(`${code} — ${name}`) : ""}" placeholder="Type a name or code" autocomplete="off"></label>
      <datalist id="dusibList">${rows.map((r) => `<option value="${safe(r.code)} — ${safe(r.name)}"></option>`).join("")}</datalist>
      <label>Valid for<select name="hours"><option value="24">24 hours</option><option value="72" selected>3 days</option><option value="168">7 days</option><option value="336">14 days</option></select></label>
      <label>Note for the team (optional)<input name="note" maxlength="120"></label>`,
    attest: "I will share this link only with a representative of this shelter.", submit: "Create link",
    run: async (v) => {
      const c = (v.shelter.match(/^\s*(\d{1,6})/) || [])[1];
      if (!c) throw new Error("Choose a shelter from the list.");
      created = await post("/api/demand/invite", { code: c, hours: Number(v.hours), note: v.note }, "Link created. Copy it now: it is shown once.");
      location.hash = "#queue";
      refresh();
    },
  });
}

function invitesCard(s) {
  const box = created ? `<div class="invite-box" role="status"><p><b>Link for ${safe(created.shelter)} (NS ${safe(created.code)}).</b> Copy it now: it is shown once and only its fingerprint is stored.</p>
      <label>Private link<input readonly id="inviteLink" value="${safe(location.origin + "/" + created.path)}"></label>
      <div class="controls"><button type="button" class="btn" data-copy-invite>Copy link</button><button type="button" class="btn" data-dismiss-invite>Done</button></div>
      <p class="muted small">Expires in ${created.hours} hours. A link on this computer (localhost) cannot be opened by anyone else. It becomes shareable only after WarmLink is deployed securely.</p></div>` : "";
  const names = Object.fromEntries((S.pub?.shelters?.rows || []).map((r) => [String(r.code), r.name]));
  const rows = (s?.invites || []).map((i) => `<tr><td>${safe(names[i.code] || "NS " + i.code)}<br><span class="muted small">NS ${safe(i.code)}</span></td><td>${dt(i.created)}</td><td>${dt(i.expires)}</td>
    <td>${pill(i.status === "active" ? "verified" : i.status === "used" ? "under_verification" : "expired", i.status === "active" ? "Active" : i.status === "used" ? "Used" : i.status === "revoked" ? "Revoked" : "Expired")}${i.used_ref ? `<br><span class="muted small">${safe(i.used_ref)}</span>` : ""}</td>
    <td>${i.status === "active" ? `<button type="button" class="btn" data-revoke="${safe(i.id)}">Revoke</button>` : ""}</td></tr>`);
  return `<section class="card">${sectionHead("Shelter verification links", "Ask a shelter caretaker to confirm its current need through a private, single-use link.", `<button type="button" class="btn primary" data-new-invite>${icon("plus")} Create link</button>`)}${box}
    ${rows.length ? `<div class="table-scroll"><table class="dm-table"><thead><tr><th>Shelter</th><th>Created</th><th>Expires</th><th>Status</th><th></th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`
      : empty("No links yet", "Create one for a shelter whose need you want confirmed. Submissions enter this queue as pending.")}</section>`;
}

// ------------------------------------------------------------------ queue list
function list() {
  const d = need("queue", "/api/demand/requests?status=pending&sort=urgency");
  const u = need("queue2", "/api/demand/requests?status=under_verification&sort=urgency");
  const s = summary_();
  const bar = `${invitesCard(s)}`;
  if (!d || !u) return bar + (slot("queue").status === "error" ? failed(slot("queue"), "queue") : loading("Loading the queue…"));
  const section = (title, sub, data, none) => `<section class="card">${sectionHead(title, sub)}${data.total ? requestRows(data.items) : empty(none[0], none[1])}</section>`;
  return bar + section("Under verification", "Verification has started. Record the outcome when you have confirmed with the shelter.", u, ["Nothing in progress", "Open a pending request and start verification."])
    + section("Pending", "New submissions waiting for an officer. Most urgent first.", d, ["No pending requests", "New requests from the public form or shelter links appear here."]);
}
const summary_ = () => slot("summary").data;

// ------------------------------------------------------------------ detail
const dl = (rows) => `<dl class="kv">${rows.filter(Boolean).map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
const EVENT = { submitted: "Request submitted", started: "Verification started", attempt: "Contact attempt recorded", verify_started: "Verification written to the board", verify_failed: "Board did not accept the verification",
  verified: "Verified", rejected: "Rejected", expired: "Expired", duplicate: "Closed as duplicate", duplicate_linked: "Another request closed as its duplicate", kept_separate: "Kept separate from a related request",
  reconfirm: "Reconfirmation requested", contact_viewed: "Private contact viewed" };

function related(d) {
  if (!d.related.length) return `<p class="muted small">No related requests found.</p>`;
  const r0 = d.request;
  return d.related.map((o) => `<article class="dm-card"><div class="row"><b>${safe(o.name)}</b>${pill(o.status)}</div>
    <p class="small"><span class="stat-pill ${o.kind === "likely duplicate" ? "high" : ""}">${o.kind === "likely duplicate" ? "▲ " : ""}${safe(o.kind)}</span> ${o.reasons.map(safe).join(" · ")}${o.overlap ? " · delivery times overlap" : ""}</p>
    <table class="dm-table compare"><thead><tr><th></th><th>This request</th><th>${safe(o.ref)}</th></tr></thead><tbody>
      <tr><th>Requested</th><td>${num(r0.requested)}</td><td>${num(o.requested)}</td></tr><tr><th>Needed by</th><td>${dt(r0.needed_by)}</td><td>${dt(o.needed_by)}</td></tr>
      <tr><th>Area</th><td>${safe(r0.area)}</td><td>${safe(o.area)}</td></tr><tr><th>Submitted</th><td>${dt(r0.created)}</td><td>${dt(o.created)}</td></tr></tbody></table>
    ${o.marked ? `<p class="small muted">Already marked: ${safe(o.marked)}.</p>` : ""}
    <div class="controls"><a class="btn" href="#queue/${safe(o.ref)}">Open ${safe(o.ref)}</a>
      ${["pending", "under_verification"].includes(r0.status) && !o.marked ? `<button class="btn" data-act="duplicate" data-other="${safe(o.ref)}">Mark this as a duplicate of ${safe(o.ref)}</button><button class="btn" data-act="separate" data-other="${safe(o.ref)}">Keep separate</button>` : ""}</div></article>`).join("");
}

function actions(d) {
  const r = d.request, a = d.allowed;
  const b = (op, label, cls = "") => `<button type="button" class="btn ${cls}" data-act="${op}">${label}</button>`;
  const out = [];
  if (r.status === "pending") out.push(b("start", "Start verification", "primary"));
  if (r.status === "under_verification") out.push(b("verify", "Verify requirement", "primary"), b("attempt", "Record a contact attempt"));
  if (r.status === "verified") out.push(b("verify", "Re-verify with a new figure", "primary"), b("reconfirm", "Request reconfirmation"));
  if (a.includes("rejected")) out.push(b("reject", "Reject"));
  if (a.includes("expired") && r.status !== "expired") out.push(b("expire", "Close as expired"));
  const note = r.status === "pending" ? "Start verification first. Then contact the representative yourself: WarmLink never contacts anyone and never records a contact you did not make."
    : r.status === "under_verification" ? "Verify only after you have actually confirmed the requirement. You will be asked how and to attest it."
    : r.status === "verified" ? "Re-verifying sets the confirmed shortage again (it replaces, never adds). Reservations and deliveries already made are kept." : "This request is closed.";
  return `<section class="card">${sectionHead("Verification actions")}<p class="muted small">${note}</p><div class="controls wrap">${out.join("") || '<span class="muted small">No further actions.</span>'}</div></section>`;
}

function detail(ref) {
  const d = need("detail", `/api/demand/request?ref=${encodeURIComponent(ref)}`);
  const s = slot("detail");
  const back = `<p class="small"><a href="#queue">${icon("arrow", "back")} Back to Verification Queue</a></p>`;
  if (!d || d.request.ref !== ref) return back + (s.status === "error" ? failed(s, "detail") : loading("Loading request…"));
  const r = d.request, b = r.body, v = r.verification, f = d.fulfilment;
  const unver = !r.code ? `<p class="note-unverified">${icon("info")} <b>Unverified organisation.</b> It is not in the DUSIB list. Check it independently before verifying.</p>` : (r.code_checked === false ? `<p class="note-unverified">${icon("info")} The DUSIB list was unavailable when this was submitted, so its code was not checked.</p>` : "");
  const dusib = d.dusib ? dl([["DUSIB name", safe(d.dusib.name)], ["Official code", `NS ${safe(d.dusib.code)}`], ["Type", safe(d.dusib.type || "—")],
      ["Listed capacity", d.dusib.capacity > 0 ? num(d.dusib.capacity) : `<span class="unknown">Capacity requires verification</span>`], ["Latest attendance", fmt(d.dusib.latest)], ["7-night median", fmt(d.dusib.median)]])
      + `<p class="muted small">Public attendance is context. It is not the requirement: confirm the actual shortage with the shelter.</p>` : `<p class="muted small">Not matched to a DUSIB shelter.</p>`;
  const board = d.board ? `<p class="small">${icon("info")} The board already records an outstanding requirement of <b>${num(d.board.outstanding)}</b> blankets for this shelter (valid until ${dt(d.board.until)}). Verification <b>replaces</b> that figure; it does not add to it. <a href="#requests">Open Shelter Requirements</a></p>` : `<p class="muted small">No requirement for this shelter is on the board yet.</p>`;
  const ver = v ? `<section class="card">${sectionHead("Verification record", "", pill("verified"))}${dl([["Method", safe(METHODS[v.method] || v.method)], ["Verified by", safe(v.officer)], ["Verified at", dt(v.verified_at)],
      ["Confirmed quantity", num(v.confirmed_qty)], ["Valid until", dt(v.valid_until)], ["Urgency", urgencyPill(v.urgency)], v.adjust_reason ? ["Adjustment reason", safe(v.adjust_reason)] : null, ["Board record", `<code>${safe(v.site_key)}</code>`]])}</section>` : "";
  const ful = v && f ? `<section class="card">${sectionHead("Fulfilment", "From the delivery ledger. Not editable here.", pill(f.state))}${dl([["Confirmed", fmt(f.confirmed)], ["Outstanding", fmt(f.outstanding)], ["Reserved", fmt(f.reserved)], ["In transit", fmt(f.in_transit)], ["Delivered and verified", fmt(f.delivered)]])}</section>` : "";
  const submission = `<section class="card">${sectionHead("Original submission", "As entered by the requester. Never edited.", pill(r.status))}
    ${unver}${dl([["Organisation", `${safe(r.name)} <span class="muted small">(${safe(ORG[r.org_type] || r.org_type)})</span>`], ["Area", safe(r.area)], ["Official code", r.code ? `NS ${safe(r.code)}` : "—"], ["People needing assistance", num(b.people)],
      ["Usable blankets held", num(b.usable)], ["Additional blankets requested", `<b>${num(b.requested)}</b>`], ["Confirmed incoming donations", b.incoming === null || b.incoming === undefined ? "Not known" : num(b.incoming)],
      ["Reason", safe(b.reason)], ["Needed by", dt(r.needed_by)], ["Urgency (requested)", urgencyPill(b.urgency)], ["Designation", safe(b.designation)], ["Source", safe(SOURCE[r.source] || r.source)], ["Submitted", dt(r.created)]])}
    ${d.has_contact ? `<p><button type="button" class="btn" data-show-contact>${icon("phone")} Show private contact (recorded)</button> <span id="contactOut"></span></p>` : `<p class="muted small">No private contact stored (the requester chose the shelter's official channel, or it was removed).</p>`}</section>`;
  const hist = d.history.length ? `<ul class="plain-list">${d.history.map((h) => `<li><a href="#queue/${safe(h.ref)}">${safe(h.ref)}</a> · ${dt(h.created)} · ${num(h.requested)} blankets · ${pill(h.status)}</li>`).join("")}</ul>` : `<p class="muted small">No earlier requests from this shelter or organisation.</p>`;
  const tl = `<ol class="timeline-officer">${d.events.map((e) => `<li><b>${safe(EVENT[e.kind] || e.kind)}</b>${e.method ? ` · ${safe(METHODS[e.method] || e.method)}` : ""}${e.outcome ? ` · ${safe(e.outcome.replace(/_/g, " "))}` : ""}${e.qty ? ` · ${num(e.qty)} blankets` : ""}
      ${e.reason || e.note ? `<br><span class="small">${safe(e.reason || e.note)}</span>` : ""}<br><span class="muted small">${dt(e.time)} · ${safe(e.actor)}</span></li>`).join("")}</ol>`;
  return `${back}<h2 class="detail-title">${safe(r.name)} <span class="muted">· ${safe(r.ref)}</span></h2>
    <div class="vp"><div class="stack">${submission}
      <section class="card">${sectionHead("Related DUSIB information")}${dusib}${board}</section>
      <section class="card">${sectionHead("Possible duplicates and related requests", "Flags for review. Nothing is discarded automatically.", d.related.length ? `<span class="stat-pill high">▲ ${d.related.length}</span>` : "")}${related(d)}</section>
      <section class="card">${sectionHead("History for this shelter or organisation")}${hist}</section></div>
      <div class="stack">${actions(d)}${ver}${ful}<section class="card">${sectionHead("Verification history", "Every attempt and decision, with the officer and time.")}${tl}</section></div></div>`;
}

export function render(arg) {
  return arg ? detail(arg) : list();
}

// ------------------------------------------------------------------ forms
let currentRef = "";
function openVerify(d) {
  const r = d.request;
  const method = (cur) => `<label>Verification method<select name="method" required><option value="">Choose…</option>${opts(METHODS, cur)}</select></label>`;
  openAction({
    title: `${r.status === "verified" ? "Re-verify" : "Verify"} requirement for ${r.name}`,
    hint: "Enter what the shelter confirmed. The confirmed shortage is the blankets still needed (not an addition to what the board holds).",
    fields: `${method("")}
      <label>Confirmed blankets still needed<input type="number" name="confirmed_qty" min="1" max="100000" required value="${r.confirmed || r.requested}"></label>
      <label>Reason if different from the ${num(r.requested)} requested<input name="note" maxlength="300" placeholder="Required when the figure is adjusted"></label>
      <label>Urgency<select name="urgency">${opts(URG, r.urgency)}</select></label>
      <label>Valid until (IST)<input type="datetime-local" name="valid_until" required min="${hoursFrom(1)}" value="${hoursFrom(72)}"></label>
      ${d.board ? `<label class="tick"><input type="checkbox" name="replace_existing"><span>The board already holds ${num(d.board.outstanding)} for this shelter. Replace it with this confirmed figure.</span></label>` : ""}`,
    attest: "I carried out this verification myself, using the method selected.", submit: "Record verification",
    run: async (v) => {
      if (Number(v.confirmed_qty) !== r.requested && !v.note) throw new Error("Give a reason for adjusting the quantity.");
      await post("/api/demand/act", { op: "verify", ref: r.ref, method: v.method, confirmed_qty: Number(v.confirmed_qty), note: v.note, urgency: v.urgency, valid_until: v.valid_until,
        attested: v.attested, replace_existing: v.replace_existing === "on" }, "Requirement verified and recorded on the board.");
      refresh();
    },
  });
}

function openSimple(op, d, extra = {}) {
  const r = d.request;
  const T = { start: ["Start verification", "This marks the request as under verification. It does not contact anyone.", false],
    attempt: ["Record a contact attempt", "Record what you actually did. WarmLink never records a contact on your behalf.", false],
    reject: ["Reject this request", "Give the reason. The requester sees the optional public note.", true],
    reconfirm: ["Request reconfirmation", "Moves the request back to under verification. Reservations and deliveries stay in place.", true],
    expire: ["Close as expired", "Use when the need has passed. Closed requests are never offered to the optimiser.", true],
    duplicate: ["Mark as duplicate", `This request will be closed as a duplicate of ${extra.other}. Both histories are kept.`, true],
    separate: ["Keep separate", `Record that this request and ${extra.other} are genuinely different. The flag will not return.`, true] }[op];
  const fields = op === "attempt"
    ? `<label>Method<select name="method" required><option value="">Choose…</option>${opts(METHODS)}</select></label><label>Outcome<select name="outcome" required><option value="reached">Reached the representative</option><option value="not_reached">Not reached</option><option value="called_back_later">Asked to call back later</option></select></label><label>Note<textarea name="note" rows="2" maxlength="300"></textarea></label>`
    : op === "start" ? "" : `<label>Reason<textarea name="note" rows="3" maxlength="300" ${T[2] ? "required" : ""}></textarea></label>${["reject", "reconfirm"].includes(op) ? '<label>Message the requester can see (optional)<input name="public_note" maxlength="200"></label>' : ""}`;
  openAction({ title: T[0], hint: T[1], fields, attest: op === "attempt" ? "I made this attempt myself." : "", submit: "Save",
    run: async (v) => { await post("/api/demand/act", { op, ref: r.ref, ...extra, note: v.note, public_note: v.public_note, method: v.method, outcome: v.outcome, attested: v.attested }, "Saved."); refresh(); } });
}

export function click(e) {
  if (common(e, refresh)) return false;
  const t = e.target;
  if (t.closest("[data-new-invite]")) { inviteDialog(); return false; }
  if (t.closest("[data-dismiss-invite]")) { created = null; refresh(); return false; }
  if (t.closest("[data-copy-invite]")) { navigator.clipboard?.writeText(document.getElementById("inviteLink").value).then(() => toast("Link copied."), () => document.getElementById("inviteLink").select()); return false; }
  if (t.id === "inviteLink") { t.select(); return false; }
  const rv = t.closest("[data-revoke]");
  if (rv) {
    confirmDialog("Revoke this link? Anyone holding it will no longer be able to submit.", "Revoke link").then(async (ok) => { if (ok) { await post("/api/demand/invite/revoke", { id: rv.dataset.revoke }, "Link revoked.").catch(() => {}); refresh(); } });
    return false;
  }
  const act = t.closest("[data-act]");
  if (act) {
    const d = slot("detail").data;
    if (!d) return false;
    const op = act.dataset.act;
    if (op === "verify") openVerify(d); else openSimple(op, d, act.dataset.other ? { other: act.dataset.other } : {});
    return false;
  }
  if (t.closest("[data-show-contact]")) {
    const d = slot("detail").data;
    openAction({ title: "Show private contact", hint: "Viewing contact details is recorded in this request's history.", fields: "", attest: "I need this contact to verify this request.", submit: "Show contact",
      run: async () => {
        const r = await officerPost("/api/demand/contact", { ref: d.request.ref });
        document.getElementById("contactOut").innerHTML = r.contact ? `<b>${safe(r.contact.method)}:</b> ${safe(r.contact.value)}` : "No contact was stored.";
      } });
    return false;
  }
  return false;
}
