// Client-side validation. Mirrors the server rules in app/plan.py so most
// mistakes are caught before a request is sent; the server remains authoritative.

const CODE = /^[\p{L}\p{N} ._()\-/]+$/u;
const PLACE = /^[\p{L}\p{N} ._()\-/,&'#:]+$/u;
const hasAlnum = (v) => /[\p{L}\p{N}]/u.test(v);
const looksLikeContact = (v) => /@/.test(v) || /\d{7,}/.test(v.replace(/\s/g, ""));

// datetime-local values carry no zone; the server reads them as IST.
export const istDate = (v) => new Date(`${v}:00+05:30`);

export const rules = {
  required: (v) => (String(v ?? "").trim() ? "" : "This field is required."),
  code: (v) => {
    const s = String(v ?? "").trim();
    if (!s) return "This field is required.";
    if (s.length > 50) return "Use 50 characters or fewer.";
    if (looksLikeContact(s)) return "Use your assigned code, not a phone number or email.";
    if (!CODE.test(s) || !hasAlnum(s)) return "Use letters, numbers, spaces and . _ ( ) - / only.";
    return "";
  },
  place: (v) => {
    const s = String(v ?? "").trim();
    if (!s) return "This field is required.";
    if (s.length > 120) return "Use 120 characters or fewer.";
    if (looksLikeContact(s)) return "Do not include phone numbers, emails or other contact details.";
    if (!PLACE.test(s) || !hasAlnum(s)) return "Use letters, numbers, spaces and . _ ( ) - / , & ' # : only.";
    return "";
  },
  optionalPlace: (v) => (String(v ?? "").trim() ? rules.place(v) : ""),
  // A short reason for a change to committed inventory (server: 160 characters).
  reason: (v) => {
    const s = String(v ?? "").trim();
    if (!s) return "Give a short reason. It is kept in the delivery history.";
    if (s.length > 160) return "Use 160 characters or fewer.";
    if (looksLikeContact(s)) return "Do not include phone numbers, emails or other contact details.";
    if (!PLACE.test(s) || !hasAlnum(s)) return "Use letters, numbers, spaces and . _ ( ) - / , & ' # : only.";
    return "";
  },
  optionalReason: (v) => (String(v ?? "").trim() ? rules.reason(v) : ""),
  choice: (v) => (v ? "" : "Choose one option."),
  wholeNumber: (v) =>
    /^\d+$/.test(String(v ?? "").trim()) && Number(v) <= 2147483647 ? "" : "Enter a whole number of 0 or more.",
  positive: (v) =>
    /^\d+$/.test(String(v ?? "").trim()) && Number(v) > 0 && Number(v) <= 2147483647 ? "" : "Enter a whole number above 0.",
  future: (v) => {
    if (!v) return "Choose a date and time.";
    const t = istDate(v);
    if (Number.isNaN(t.getTime())) return "Enter a valid date and time.";
    return t > new Date() ? "" : "Choose a time in the future (IST).";
  },
  ticked: (v) => (v ? "" : "Confirm this statement to continue."),
};

// spec: { fieldName: [ruleName, ...] }, plus optional cross-field checks.
export function validate(form, spec, extra = () => ({})) {
  const errors = {};
  for (const [name, list] of Object.entries(spec)) {
    const el = form.elements[name];
    if (!el) continue;
    const value = el.type === "checkbox" ? el.checked : el.value;
    for (const r of list) {
      const msg = rules[r](value);
      if (msg) {
        errors[name] = msg;
        break;
      }
    }
  }
  Object.assign(errors, extra(form, errors));
  return errors;
}

// Show messages next to fields with aria-invalid / aria-describedby.
export function showErrors(form, errors) {
  form.querySelectorAll(".field-error").forEach((e) => e.remove());
  form.querySelectorAll("[aria-invalid]").forEach((e) => {
    e.removeAttribute("aria-invalid");
    e.removeAttribute("aria-describedby");
  });
  let first = null;
  for (const [name, msg] of Object.entries(errors)) {
    let el = form.elements[name];
    if (!el) continue;
    const group = el instanceof RadioNodeList ? el[0]?.closest("fieldset") : null;
    if (el instanceof RadioNodeList) el = el[0];
    if (!el) continue;
    const id = `err-${name}`;
    const p = document.createElement("p");
    p.className = "field-error";
    p.id = id;
    p.textContent = msg;
    (group || el.closest("label") || el).after(p);
    (group || el).setAttribute("aria-invalid", "true");
    (group || el).setAttribute("aria-describedby", id);
    first = first || el;
  }
  first?.focus();
  return !first;
}
