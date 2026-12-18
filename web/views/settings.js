// Settings: display preferences kept in this browser, plus password and profile for
// the signed-in account. Preferences never grant or restrict access: the role comes
// from the server-side account.
import { $, safe } from "../util.js";
import { sectionHead, options } from "../components.js";
import { S, settings, saveSettings, resetSettings } from "../store.js";
import { A, changePassword } from "../auth.js";

export const meta = {
  title: "Settings",
  sub: "Display preferences for this browser and the security of your account.",
};

export function render() {
  const cities = Object.fromEntries((S.board?.ops?.cities || S.pub?.coverage || [{ id: "delhi", name: "Delhi" }]).map((c) => [c.id, c.name]));
  const a = A.account;
  return `<form id="settingsForm" class="card settings" novalidate>
    ${sectionHead("Display", "These preferences are stored in this browser only. They never change what your account may do.")}
    <label>City<select name="city">${options(cities, settings.city)}</select></label>
    <p class="muted small">Delhi is the only city with a connected public shelter source. Other cities are added only with a validated source.</p>

    ${sectionHead("Refresh", "Automatic reads pause while a form or dialog is open, so an open form is never replaced.")}
    <label class="tick"><input type="checkbox" name="autoRefresh" ${settings.autoRefresh ? "checked" : ""}><span>Refresh board and public data automatically</span></label>
    <label>Board refresh interval<select name="interval">${options({ 15: "Every 15 seconds", 30: "Every 30 seconds", 60: "Every minute" }, String(settings.interval))}</select></label>

    <div id="settingsMsg" role="status" class="inline-ok"></div>
    <div class="controls"><button type="submit" class="btn primary">Save settings</button><button type="button" class="btn" id="resetSettings">Restore defaults</button></div>
  </form>
  <section class="card settings" id="profile">
    ${sectionHead("Signed in as", "Your role is set by the server from your account and cannot be changed here.")}
    <dl class="kv"><div><dt>Name</dt><dd>${safe(a?.display_name || "")}</dd></div><div><dt>Code</dt><dd>${safe(a?.code || "")}</dd></div>
      <div><dt>Role</dt><dd>${safe(a?.role_label || "")}</dd></div><div><dt>Login email</dt><dd>${safe(a?.email || "")}</dd></div></dl>
  </section>
  <section class="card settings">${sectionHead("Connection details", "Storage, revision and source diagnostics for troubleshooting.")}<a class="btn" href="#sources">Open connection details</a></section>
  ${passwordCard()}`;
}

export const passwordCard = () => `<form id="pwForm" class="card settings" novalidate>
    ${sectionHead("Change password", "Use at least 10 characters. Changing it signs out your other sessions.")}
    <label>Current password<input type="password" name="current" autocomplete="current-password" required></label>
    <label>New password<input type="password" name="next" autocomplete="new-password" minlength="10" required></label>
    <label>Repeat new password<input type="password" name="again" autocomplete="new-password" minlength="10" required></label>
    <div id="pwMsg" role="alert" class="inline-ok"></div>
    <div class="controls"><button type="submit" class="btn primary">Change password</button></div>
  </form>`;

export async function passwordSubmit(form) {
  const msg = $("pwMsg");
  const v = Object.fromEntries(new FormData(form));
  msg.className = "inline-err";
  if (v.next !== v.again) { msg.textContent = "The new passwords do not match."; return; }
  if (v.next.length < 10) { msg.textContent = "Use at least 10 characters."; return; }
  const r = await changePassword(v.current, v.next);
  if (r.status === 200) { msg.className = "inline-ok"; msg.textContent = "Password changed."; form.reset(); }
  else msg.textContent = r.data.error || "The password was not changed.";
}

export function submit(e) {
  if (e.target.id === "pwForm") { passwordSubmit(e.target); return false; }
  if (e.target.id !== "settingsForm") return false;
  const form = e.target;
  const v = Object.fromEntries(new FormData(form));
  const cityChanged = v.city !== settings.city;
  saveSettings({ city: v.city, autoRefresh: form.elements.autoRefresh.checked, interval: Number(v.interval) || 15 });
  $("settingsMsg").textContent = "Settings saved in this browser.";
  return cityChanged ? "city" : "polling";
}

export function click(e) {
  if (e.target.id !== "resetSettings") return false;
  resetSettings();
  return "reset";
}
