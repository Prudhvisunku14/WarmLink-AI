// Approval Requests (Duty Officer): approve or reject supplier registrations,
// invite other Duty Officers, link existing records to accounts (explicitly, never
// automatically), verify shelter requirements and delivery receipts, and read the
// account audit trail. Every action is authorised again by the server.
import { $, safe, num, when } from "../util.js";
import { emptyState, skeleton, sectionHead, stateCard } from "../components.js";
import { S } from "../store.js";
import { officerGet, officerPost } from "../api.js";
import { accountBadge, confirmDialog, toast, redraw, tableOf, openCommandForm } from "../portal/ui.js";

export const meta = {
  title: "Approval Requests",
  sub: "Supplier approvals, Duty Officer invitations, record links, verification and account history.",
};

// ------------------------------------------------------------------ directory
export const DIR = { data: null, status: "idle", error: "", at: 0, audit: null, invite: null };

export async function loadDirectory(force = false) {
  if (DIR.status === "loading" || (!force && DIR.data && Date.now() - DIR.at < 15000)) return;
  DIR.status = "loading";
  try {
    DIR.data = await officerGet("/api/officer/directory");
    DIR.status = "ok";
    DIR.error = "";
    DIR.at = Date.now();
  } catch (e) {
    DIR.status = "error";
    DIR.error = e.message;
  }
  redraw();
}

async function loadAudit() {
  try { DIR.audit = (await officerGet("/api/officer/audit")).audit; } catch { DIR.audit = []; }
  redraw();
}

const ROLE = { supplier: "Supplier", volunteer: "Volunteer", duty_officer: "Duty Officer" };
const ORG = { ngo: "NGO", company: "Company", community_group: "Community group", religious_body: "Religious body", school_or_college: "School or college", individual: "Individual", other: "Other" };
export const orgLabel = (k) => ORG[k] || k || "—";

const decisionButtons = (a) => {
  const id = safe(a.id);
  if (a.status === "pending") return `<button type="button" class="btn primary" data-decide="approve" data-id="${id}" data-name="${safe(a.display_name)}">Approve</button> <button type="button" class="btn" data-decide="reject" data-id="${id}" data-name="${safe(a.display_name)}">Reject</button>`;
  if (a.status === "active") return `<button type="button" class="btn" data-decide="suspend" data-id="${id}" data-name="${safe(a.display_name)}">Suspend</button>`;
  return `<button type="button" class="btn" data-decide="reactivate" data-id="${id}" data-name="${safe(a.display_name)}">Reactivate</button>`;
};

// ------------------------------------------------------------------ panels
function pending(d) {
  const rows = d.pending.map((a) => `<tr><th scope="row"><span class="cell-name">${safe(a.display_name)}</span><span class="muted small">${safe(a.code)} · ${safe(ROLE[a.role])}</span></th>
    <td>${safe(orgLabel(a.profile.org_type))}</td><td class="hide-sm">${safe(a.profile.collection_area || "—")}</td><td class="hide-md">${safe(a.email)}</td><td class="hide-md">${when(a.created)}</td><td>${decisionButtons(a)}</td></tr>`);
  return `<section class="card" id="pendingCard">${sectionHead("Awaiting your approval", "Suppliers and volunteers cannot sign in until a Duty Officer approves them (or, for a supplier, until an enrolment code you issued after checking the organisation is entered). Check the organisation or volunteer before approving.")}
    ${tableOf(["Organisation", "Type", "<span class=\"hide-sm\">Collection area</span>", "<span class=\"hide-md\">Login email</span>", "<span class=\"hide-md\">Applied</span>", "<span class=\"sr\">Decision</span>"], rows,
      emptyState("No pending approvals", "New supplier and volunteer registrations appear here unless the rules in Approval Automation have already approved them. Duty Officers join only by invitation."))}</section>`;
}

function invitations(d) {
  const shown = DIR.invite
    ? `<div class="invite-box" role="status"><p><b>Invitation created.</b> Copy it now: it is shown once and works for one registration.</p>
        <label>Registration link<input readonly id="inviteLink" value="${safe(location.origin + "/#register/duty_officer?token=" + DIR.invite.token)}"></label>
        <p class="muted small">Expires ${when(DIR.invite.expires)}.</p></div>` : "";
  const rows = d.invitations.map((i) => `<tr><td>${when(i.created)}</td><td>${when(i.expires)}</td><td>${safe(i.note || "—")}</td><td>${i.state === "open" ? '<span class="badge sev-info">● Open</span>' : i.state === "used" ? '<span class="badge sev-ok">✓ Used</span>' : '<span class="badge rs-warn">▲ Expired</span>'}</td></tr>`);
  return `<section class="card">${sectionHead("Invite a Duty Officer", "Duty Officer accounts cannot be self-registered. An invitation link is single-use and expires in 72 hours.",
      `<button type="button" class="btn primary" id="newInvite">Create invitation</button>`)}${shown}
    ${tableOf(["Created", "Expires", "Note", "State"], rows, `<p class="muted small">No invitations yet.</p>`)}</section>`;
}

function unlinked(d) {
  const sup = d.accounts.filter((a) => a.role === "supplier" && a.status === "active");
  const hubs = d.unlinked_hubs.map((h) => `<tr><th scope="row"><span class="cell-name">${safe(h.name)}</span><span class="muted small">${safe(h.organisation || "no organisation")}</span></th>
    <td class="num">${num(h.quantity)}</td>
    <td>${sup.length ? `<label class="inline"><span class="sr">Supplier account for ${safe(h.name)}</span><select data-link-pick="${safe(h.key)}">${sup.map((a) => `<option value="${safe(a.id)}">${safe(a.display_name)} (${safe(a.code)})</option>`).join("")}</select></label>` : '<span class="muted small">No active supplier account</span>'}</td>
    <td>${sup.length ? `<button type="button" class="btn" data-link="hub" data-key="${safe(h.key)}" data-name="${safe(h.name)}">Link</button>` : ""}</td></tr>`);
  const vols = d.accounts.filter((a) => a.role === "volunteer" && a.status === "active");
  const volRows = d.unlinked_volunteers.map((v) => {
    const match = vols.find((a) => a.code.trim().toLocaleLowerCase() === v.key);
    return `<tr><th scope="row">${safe(v.key)}</th><td>${match ? `Account <b>${safe(match.code)}</b> has the same code` : '<span class="muted small">No account with this code</span>'}</td>
      <td>${match ? `<button type="button" class="btn" data-link="volunteer" data-key="${safe(v.key)}" data-account="${safe(match.id)}" data-name="${safe(v.key)}">Link</button>` : ""}</td></tr>`;
  });
  return `<section class="card">${sectionHead("Existing records without an owner", "WarmLink never assigns existing records to a new account on its own. Until you link one, only Duty Officers can see or change it.")}
    <h3>Collection points</h3>
    ${tableOf(["Collection point", "<span class=\"num\">On hand</span>", "Supplier account", "<span class=\"sr\">Action</span>"], hubs, `<p class="muted small">Every recorded collection point has an owner, or none has been recorded yet.</p>`)}
    <h3>Volunteer records</h3>
    ${tableOf(["Volunteer code", "Matching account", "<span class=\"sr\">Action</span>"], volRows, `<p class="muted small">No unlinked volunteer records.</p>`)}</section>`;
}

function verification(d) {
  if (!S.board) return "";
  const done = Object.fromEntries(d.verifications.map((v) => [`${v.kind}:${v.ref}`, v]));
  const hubs = S.board.hubs || {}, sites = S.board.sites || {};
  const reqs = Object.entries(sites).map(([k, s]) => ({ ref: k, name: s.name || k, qty: s.quantity, v: done[`request:${k}`] }));
  const recs = [];
  Object.values(S.board.trips || {}).forEach((t) => {
    const got = (t.receipts || []).reduce((a, r) => a + (r.qty || 0), 0);
    if (got && t.id) recs.push({ ref: t.id, name: `${hubs[t.hub]?.name || t.hub} → ${sites[t.site]?.name || t.site}`, qty: got, v: done[`receipt:${t.id}`] });
  });
  (S.board.history || []).filter((h) => h.id && h.delivered).forEach((h) => recs.push({ ref: h.id, name: `${h.hub_name} → ${h.site_name}`, qty: h.delivered, v: done[`receipt:${h.id}`] }));
  const row = (kind) => (r) => `<tr><th scope="row"><span class="cell-name">${safe(r.name)}</span><span class="muted small">${safe(r.ref)}</span></th><td class="num">${r.qty === undefined || r.qty === null ? "—" : num(r.qty)}</td>
    <td>${r.v ? `<span class="badge sev-ok">✓ Verified</span><span class="muted small"> ${when(r.v.time)}</span>` : `<button type="button" class="btn" data-verify="${kind}" data-ref="${safe(r.ref)}">Mark verified</button>`}</td></tr>`;
  return `<section class="card">${sectionHead("Verification", "Record that a Duty Officer has checked a shelter requirement or a final shelter receipt. This is a record of your check; it does not change stock.")}
    <h3>Shelter requirements</h3>${tableOf(["Shelter", "<span class=\"num\">Requested</span>", "Verification"], reqs.map(row("request")), `<p class="muted small">No shelter requirements are recorded yet.</p>`)}
    <h3>Final shelter receipts</h3>${tableOf(["Delivery", "<span class=\"num\">Received</span>", "Verification"], recs.map(row("receipt")), `<p class="muted small">No shelter receipts are recorded yet.</p>`)}</section>`;
}

function audit() {
  if (!DIR.audit) return `<section class="card">${sectionHead("Account audit trail", "Sign-ins and decisions about accounts. Passwords and tokens are never recorded.", `<button type="button" class="btn" id="loadAudit">Show recent entries</button>`)}</section>`;
  const rows = DIR.audit.map((a) => `<tr><td>${when(a.time)}</td><td>${safe(a.action)}</td><td class="hide-sm">${safe(a.target || "")}</td><td class="hide-md">${safe(a.detail || "")}</td></tr>`);
  return `<section class="card">${sectionHead("Account audit trail", "Latest 100 entries. Passwords and tokens are never recorded.", `<button type="button" class="btn" id="loadAudit">Refresh</button>`)}
    ${tableOf(["Time", "Event", "<span class=\"hide-sm\">Record</span>", "<span class=\"hide-md\">Detail</span>"], rows, `<p class="muted small">No entries.</p>`)}</section>`;
}

export function accountsTable(accounts, heading, sub, withRecords) {
  const rows = accounts.map((a) => `<tr><th scope="row"><span class="cell-name">${safe(a.display_name)}</span><span class="muted small">${safe(a.code)}</span></th>
    <td>${accountBadge(a.status)}</td><td class="hide-sm">${safe(a.email)}</td>
    <td class="hide-md">${withRecords === "hub" ? `${num((a.hubs || []).length)} collection point${(a.hubs || []).length === 1 ? "" : "s"}` : withRecords === "volunteer" ? safe(`${a.profile.vehicle_type || "—"} · capacity ${a.profile.capacity ?? "—"} · ${a.linked ? "linked to board record" : "no board record"}`) : ""}</td>
    <td class="hide-md">${a.last_login ? when(a.last_login) : "Never"}</td><td>${decisionButtons(a)}</td></tr>`);
  return `<section class="card">${sectionHead(heading, sub)}${tableOf(["Account", "Status", "<span class=\"hide-sm\">Login email</span>", "<span class=\"hide-md\">Records</span>", "<span class=\"hide-md\">Last sign-in</span>", "<span class=\"sr\">Action</span>"], rows,
    emptyState("No accounts yet", "Accounts appear here after people register."))}</section>`;
}

// Used by Supplier Management and Volunteer Management.
export function accountsPanel(role) {
  const d = DIR.data;
  if (!d) {
    if (DIR.status === "error") return `<section class="card">${stateCard("error", "Accounts unavailable", safe(DIR.error), `<button type="button" class="btn" data-dir="reload">Try again</button>`)}</section>`;
    loadDirectory();
    return `<section class="card">${skeleton(3, 0)}</section>`;
  }
  const list = d.accounts.filter((a) => a.role === role);
  return role === "supplier"
    ? accountsTable(list, "Supplier accounts", "Registered suppliers and their collection points. Approval and suspension take effect immediately.", "hub")
    : accountsTable(list, "Volunteer accounts", "Registered volunteers. Suspending an account signs it out at once.", "volunteer");
}

export function render() {
  if (!DIR.data) {
    if (DIR.status === "error") return stateCard("error", "Approvals unavailable", safe(DIR.error), `<button type="button" class="btn" data-dir="reload">Try again</button>`);
    loadDirectory();
    return skeleton(4, 0);
  }
  loadDirectory();
  const d = DIR.data;
  const officers = accountsTable(d.accounts.filter((a) => a.role === "duty_officer"), "Duty Officer accounts", "The last active Duty Officer cannot be suspended, and nobody can change their own status.");
  return `${pending(d)}${unlinked(d)}${verification(d)}${invitations(d)}${officers}${audit()}`;
}

// ------------------------------------------------------------------ actions
const VERB = { approve: "Approve", reject: "Reject", suspend: "Suspend", reactivate: "Reactivate" };
const SENT = { approve: "approved", reject: "rejected", suspend: "suspended", reactivate: "reactivated" };

async function act(path, body, done) {
  try {
    await officerPost(path, body);
    toast(done);
    await loadDirectory(true);
    if (DIR.audit) await loadAudit();
  } catch (e) {
    toast(e.message, true);
  }
}

export function click(e) {
  const t = e.target;
  const dec = t.closest("[data-decide]");
  if (dec) {
    const d = dec.dataset.decide;
    confirmDialog(`${VERB[d]} ${dec.dataset.name}?${d === "suspend" || d === "reject" ? " They are signed out immediately." : ""}`, VERB[d]).then((ok) => ok && act("/api/officer/decision", { account_id: dec.dataset.id, decision: d }, `${dec.dataset.name} ${SENT[d]}.`));
    return false;
  }
  const link = t.closest("[data-link]");
  if (link) {
    const kind = link.dataset.link;
    const account = kind === "hub" ? document.querySelector(`[data-link-pick="${CSS.escape(link.dataset.key)}"]`)?.value : link.dataset.account;
    confirmDialog(`Link ${kind === "hub" ? "collection point" : "volunteer record"} “${link.dataset.name}” to this account? The account owner will then see and manage it.`, "Link record")
      .then((ok) => ok && act("/api/officer/link", { kind, key: link.dataset.key, account_id: account }, "Record linked."));
    return false;
  }
  const ver = t.closest("[data-verify]");
  if (ver) {
    confirmDialog("Record that you have checked this item?", "Mark verified").then((ok) => ok && act("/api/officer/verify", { kind: ver.dataset.verify, ref: ver.dataset.ref }, "Verification recorded."));
    return false;
  }
  if (t.closest("#newInvite")) {
    officerPost("/api/officer/invitation", {}).then((r) => { DIR.invite = r; return loadDirectory(true); }).catch((x) => toast(x.message, true));
    return false;
  }
  if (t.closest("#loadAudit")) { loadAudit(); return false; }
  if (t.closest("[data-dir]")) { DIR.status = "idle"; loadDirectory(true); return false; }
  if (t.id === "inviteLink") t.select();
  return false;
}
