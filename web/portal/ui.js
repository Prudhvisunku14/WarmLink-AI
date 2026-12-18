// Shared pieces for the Supplier and Volunteer dashboards and the Duty Officer
// account screens: toast, confirmation dialog, status badges and one command form
// dialog. Every command goes to POST /api; the server decides what the signed-in
// account may do, so nothing here is a permission check.
import { $, safe, icon, num, when } from "../util.js";
import { S, acceptBoard, announce } from "../store.js";
import { sendCommand, newCommandId, officerPost } from "../api.js";

export const toast = (text, error = false) => window.dispatchEvent(new CustomEvent("warmlink-toast", { detail: { text, error } }));
export const redraw = () => window.dispatchEvent(new Event("warmlink-rerender"));

// ------------------------------------------------------------------ confirmation
export function confirmDialog(text, yes = "Confirm", title = "Please confirm") {
  return new Promise((resolve) => {
    $("confirmTitle").textContent = title;
    $("confirmText").textContent = text;
    $("confirmYes").textContent = yes;
    const dlg = $("confirm");
    const done = (v) => { dlg.close(); $("confirmYes").onclick = $("confirmNo").onclick = null; resolve(v); };
    $("confirmYes").onclick = () => done(true);
    $("confirmNo").onclick = () => done(false);
    dlg.addEventListener("cancel", () => resolve(false), { once: true });
    dlg.showModal();
    $("confirmNo").focus();
  });
}

// ------------------------------------------------------------------ badges
const ACCOUNT = {
  pending: ["◐", "sev-warning", "Awaiting approval"],
  active: ["✓", "sev-ok", "Active"],
  rejected: ["✕", "sev-critical", "Rejected"],
  suspended: ["▲", "sev-critical", "Suspended"],
};
export const accountBadge = (s) => {
  const [m, c, l] = ACCOUNT[s] || ["○", "sev-none", s];
  return `<span class="badge ${c}"><span aria-hidden="true">${m}</span> ${l}</span>`;
};
const CUSTODY = {
  reserved: ["◆", "st-reserved", "Reserved, awaiting collection"],
  moving: ["▶", "st-transit", "In transit"],
  returning: ["↩", "st-reserved", "Returning"],
  open: ["○", "st-open", "Open"],
  collected: ["▶", "st-transit", "Collected"],
  closed: ["✓", "st-delivered", "Closed"],
  cancelled: ["✕", "st-closed", "Cancelled"],
  expired: ["▲", "rs-warn", "Expired"],
  lapsed: ["▲", "rs-warn", "Not claimed in time"],
  DELIVERED: ["✓", "st-delivered", "Delivered"],
  PARTIALLY_DELIVERED: ["◐", "st-transit", "Partly delivered"],
  CANCELLED: ["✕", "st-closed", "Cancelled"],
  RETURNED: ["↩", "st-closed", "Returned"],
  RECONCILIATION_REQUIRED: ["▲", "st-reconcile", "Needs review"],
};
export const stateTag = (k) => {
  const [m, c, l] = CUSTODY[k] || ["○", "st-closed", String(k || "")];
  return `<span class="badge ${c}"><span aria-hidden="true">${m}</span> ${safe(l)}</span>`;
};

export const stampShort = (iso) => (iso ? when(iso) : "—");
export const tableOf = (heads, rows, empty) =>
  rows.length
    ? `<div class="table-scroll"><table class="data"><thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`
    : empty;

// ------------------------------------------------------------------ command form
let F = null;

export function openCommandForm({ title, hint = "", fields = "", attest, build, saved }) {
  if (!S.board) return false;
  F = { build, saved, id: newCommandId(), version: S.board.version, sending: false };
  $("pformTitle").textContent = title;
  $("pformHint").textContent = hint;
  $("pformInputs").innerHTML = fields;
  $("pformAttest").textContent = attest;
  $("pformError").innerHTML = "";
  $("pentry").reset();
  const dlg = $("pform");
  dlg.showModal();
  dlg.querySelector("input:not([type=hidden]):not([type=checkbox]), select")?.focus();
  return true;
}

// A confirmation that needs a one-time code (handover, collection, receipt, return). It posts to a /api/verify/... endpoint instead of the board
// command endpoint; the server checks the code, the account and the quantity, and changes the ledger only when everything agrees.
export function openCodeForm({ title, hint = "", fields = "", attest, path, build, saved }) {
  F = { post: { path, build }, saved, sending: false };
  $("pformTitle").textContent = title;
  $("pformHint").textContent = hint;
  $("pformInputs").innerHTML = fields;
  $("pformAttest").textContent = attest;
  $("pformError").innerHTML = "";
  $("pentry").reset();
  const dlg = $("pform");
  dlg.showModal();
  dlg.querySelector("input:not([type=hidden]):not([type=checkbox]), select, textarea")?.focus();
  return true;
}

export function initCommandForm() {
  $("pformClose").innerHTML = icon("close");
  const close = () => { F = null; $("pform").close(); };
  $("pformClose").onclick = close;
  $("pformCancel").onclick = close;
  $("pentry").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!F || F.sending) return;
    const form = $("pentry");
    if (!form.checkValidity()) { form.reportValidity(); return; }
    if (!form.elements.confirmed.checked) {
      $("pformError").innerHTML = "<p><b>Tick the confirmation to continue.</b></p>";
      return;
    }
    const values = Object.fromEntries(new FormData(form));
    if (F.post) {
      const body = F.post.build(values);
      if (body.error) { $("pformError").innerHTML = `<p><b>${safe(body.error)}</b></p>`; return; }
      F.sending = true;
      $("pformSave").disabled = true;
      $("pformSave").textContent = "Checking…";
      try {
        const data = await officerPost(F.post.path, body);
        const done = F.saved;
        close();
        toast(data.message || (data.complete === false ? `Recorded. ${num(data.remaining ?? 0)} still to deliver.` : "Confirmed."));
        window.dispatchEvent(new Event("warmlink-refresh"));
        done?.(data);
        redraw();
      } catch (err) {
        $("pformError").innerHTML = `<p><b>${safe(err.message)}</b></p>`;
        form.elements.confirmed.checked = false;
      } finally {
        if (F) F.sending = false;
        $("pformSave").disabled = false;
        $("pformSave").textContent = "Confirm";
      }
      return;
    }
    const built = F.build(values);
    if (built.error) { $("pformError").innerHTML = `<p><b>${safe(built.error)}</b></p>`; return; }
    const cmd = { version: F.version, id: F.id, confirmed: true, item: "blankets", city: "delhi", ...built };
    F.sending = true;
    $("pformSave").disabled = true;
    $("pformSave").textContent = "Saving…";
    try {
      const { status, data } = await sendCommand(cmd);
      if (status === 200) {
        acceptBoard(data);
        announce(data.state.version);
        const done = F.saved;
        close();
        toast(data.message || "Saved.");
        done?.(data);
        redraw();
        return;
      }
      if (data.state) { acceptBoard(data); F.version = data.state.version; }
      $("pformError").innerHTML = `<p><b>${safe(data.message || "The server did not accept this.")}</b></p>${
        ["stale_revision", "pickup_changed", "delivery_changed"].includes(data.reason) ? "<p>The board changed while this form was open. Review the figures and confirm again.</p>" : ""}`;
      form.elements.confirmed.checked = false;
    } catch (err) {
      // Reply lost: the same request ID is reused on retry, so the server applies it at most once.
      $("pformError").innerHTML = `<p><b>${safe(err.message)}</b></p><p>Select Confirm again to retry safely.</p>`;
    } finally {
      if (F) F.sending = false;
      $("pformSave").disabled = false;
      $("pformSave").textContent = "Confirm";
    }
  });
}

export const field = (name, label, attrs = "", help = "") =>
  `<label>${label}<input name="${name}" ${attrs}></label>${help ? `<small class="help">${help}</small>` : ""}`;

// Local wall-clock IST for datetime-local inputs.
export const istNowValue = () => new Date(Date.now() + 5.5 * 3600000).toISOString().slice(0, 16);
export const istIn = (hours) => new Date(Date.now() + 5.5 * 3600000 + hours * 3600000).toISOString().slice(0, 16);
export const dateTimeField = (name, label, help = "", hours = 0) =>
  `<label>${label} <span class="muted small">(IST)</span><input type="datetime-local" name="${name}" required min="${istNowValue()}" ${hours ? `value="${istIn(hours)}"` : ""}></label>${help ? `<small class="help">${help}</small>` : ""}`;
