import { apiUrl } from "./runtime-config.js";

// Session state for the browser. The session itself is an HttpOnly cookie that
// this code can neither read nor store; what lives here is only the account the
// server returned and the CSRF token the server issued for this session (kept in
// memory, never in browser storage). The role shown comes from the server.

export const A = { account: null, csrf: "", status: "loading", reason: "" };

const listeners = new Set();
export const onSession = (fn) => listeners.add(fn);
const emit = () => listeners.forEach((fn) => fn(A.account));

async function call(path, body) {
  const opts = { cache: "no-store", headers: {} };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers = { "Content-Type": "application/json", ...(A.csrf ? { "X-CSRF-Token": A.csrf } : {}) };
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(apiUrl(path), opts);
  } catch {
    return { status: 0, data: { error: "Cannot reach the WarmLink server." } };
  }
  let data = {};
  try { data = await res.json(); } catch { /* empty or unreadable */ }
  return { status: res.status, data, retry: res.headers.get("Retry-After") };
}

export async function loadSession() {
  const { status, data } = await call("/api/auth/me");
  if (status === 200) {
    A.account = data.account;
    A.csrf = data.csrf;
    A.status = "in";
  } else {
    A.account = null;
    A.csrf = "";
    A.status = status === 401 ? "out" : "error";
  }
  emit();
  return A.account;
}

export async function login(email, password) {
  const r = await call("/api/auth/login", { email, password });
  if (r.status === 200) {
    A.account = r.data.account;
    A.csrf = r.data.csrf;
    A.status = "in";
    emit();
  }
  return r;
}

export const register = (payload) => call("/api/auth/register", payload);
export const verifyContact = (payload) => call("/api/auth/verify-contact", payload);
export const changePassword = (current, next) => call("/api/auth/password", { current, new: next });
export const updateProfile = (patch) => call("/api/account/profile", patch).then((r) => {
  if (r.status === 200) { A.account = r.data.account; emit(); }
  return r;
});

export async function logout() {
  await call("/api/auth/logout", {});
  endSession("You have been signed out.");
}

// The server said 401 (expired, signed out elsewhere, or suspended).
export function endSession(reason = "Your session ended. Sign in again.") {
  if (A.status === "out" && !A.account) return;
  A.account = null;
  A.csrf = "";
  A.status = "out";
  A.reason = reason;
  emit();
}

export const isOfficer = () => A.account?.role === "duty_officer";
