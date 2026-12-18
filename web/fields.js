// Form field builders shared by forms.js and workflows.js.
import { safe } from "./util.js";
import { S, settings } from "./store.js";
import { A } from "./auth.js";

// "YYYY-MM-DDTHH:MM" for now in IST, used as the min of datetime inputs.
export function istNow() {
  return new Date(Date.now() + 5.5 * 3600000).toISOString().slice(0, 16);
}
// An ISO time with offset shown as an IST datetime-local value.
export const istValue = (iso) => (iso ? new Date(new Date(iso).getTime() + 5.5 * 3600000).toISOString().slice(0, 16) : "");

export const dateField = (name, text, help = "", value = "") =>
  `<label>${text} <span class="muted small">(IST)</span><input type="datetime-local" name="${name}" required min="${istNow()}" value="${safe(value)}"></label>${help ? `<small class="help">${help}</small>` : ""}`;

export const cityField = (value = settings.city) => {
  const cities = S.board?.ops?.cities || [];
  return `<label>City<select name="city" required>${cities.map((c) => `<option value="${safe(c.id)}" ${c.id === value ? "selected" : ""}>${safe(c.name)}</option>`).join("")}</select></label>`;
};

export const itemField = () =>
  `<div class="fixed-field"><span>Item</span><b>Blankets</b><small class="muted">Each item type is counted separately. Only blankets are recorded in this phase.</small></div>`;

export const reasonField = (required, value = "", label = "Reason") =>
  `<label>${label}${required ? "" : ' <span class="muted small">(optional)</span>'}<input name="reason" maxlength="160" autocomplete="off" value="${safe(value)}"></label><small class="help">Kept in the delivery history. No names, phone numbers or other contact details.</small>`;

// The acting code is the signed-in account's own code; the server stamps it again.
export const by = () => (A.account?.code || "").trim();
