// API communication. One module owns every request to the local server so the
// response contract lives in one place (docs/api-contracts.md).

import { A, endSession } from "./auth.js";
import { apiUrl } from "./runtime-config.js";

export class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.status = status;
  }
}

// 401 on any protected call means the session is gone: return to the public site.
function guard(res) {
  if (res.status === 401) endSession();
  return res;
}

// The server answers 503 with { error, reason } when its AWS storage cannot be reached or refuses a request. The message is already plain language.
async function storageMessage(res, fallback) {
  if (res.status !== 503) return fallback;
  try {
    const data = await res.json();
    return data.error || fallback;
  } catch {
    return fallback;
  }
}

async function json(res) {
  try {
    return await res.json();
  } catch {
    throw new ApiError("The server returned an unreadable response.", res.status);
  }
}

// GET /api -> { code, state, backend, message }
export async function getBoard() {
  let res;
  try {
    res = guard(await fetch(apiUrl("/api"), { cache: "no-store" }));
  } catch {
    throw new ApiError("Cannot reach the WarmLink server.");
  }
  if (!res.ok) throw new ApiError(await storageMessage(res, `Board request failed (${res.status}).`), res.status);
  return json(res);
}

// GET /api/public?city=delhi -> public monitoring payload
export async function getPublic(city) {
  let res;
  try {
    res = await fetch(apiUrl(`/api/public?city=${encodeURIComponent(city)}`), { cache: "no-store" });
  } catch {
    throw new ApiError("Cannot reach the WarmLink server.");
  }
  if (!res.ok) throw new ApiError(`Public data request failed (${res.status}).`, res.status);
  return json(res);
}

// GET /api/analysis -> { code, backend, analysis }. Derived and read-only.
export async function getAnalysis() {
  let res;
  try {
    res = guard(await fetch(apiUrl("/api/analysis"), { cache: "no-store" }));
  } catch {
    throw new ApiError("Cannot reach the WarmLink server.");
  }
  if (!res.ok) throw new ApiError(`Analysis request failed (${res.status}).`, res.status);
  return json(res);
}

// POST /api with one command. Returns { status, data } for 200, 400 and 409,
// because those carry the latest board state. Throws on network failure.
export async function sendCommand(command) {
  let res;
  try {
    res = guard(await fetch(apiUrl("/api"), {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": A.csrf },
      body: JSON.stringify(command),
    }));
  } catch {
    throw new ApiError("Save status unknown: the server did not answer. Check Activity History before retrying.");
  }
  if (res.status === 503) {
    // AWS storage failed. DynamoDB confirmed nothing, so nothing is shown as saved.
    throw new ApiError(await storageMessage(res, "The storage service is unavailable. Nothing was saved."), 503);
  }
  if (![200, 400, 403, 409].includes(res.status)) {
    throw new ApiError(`The server rejected the request (${res.status}).`, res.status);
  }
  return { status: res.status, data: await json(res) };
}

export const newCommandId = () => crypto.randomUUID();

// POST /api/import/preview and /api/import/commit. Local coordinator only.
// Preview never writes. Commit applies rows through the normal command path.
async function importCall(path, body) {
  let res;
  try {
    res = guard(await fetch(apiUrl(path), { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": A.csrf }, body: JSON.stringify(body) }));
  } catch {
    throw new ApiError("Cannot reach the WarmLink server.");
  }
  if (!res.ok && ![409].includes(res.status)) throw new ApiError(`The import was rejected (${res.status}).`, res.status);
  return json(res);
}
export const importPreview = (body) => importCall("/api/import/preview", body);
export const importCommit = (body) => importCall("/api/import/commit", body);

// Duty Officer account tools. Every call is authorised again on the server.
export async function officerGet(path) {
  let res;
  try { res = guard(await fetch(apiUrl(path), { cache: "no-store" })); } catch { throw new ApiError("Cannot reach the WarmLink server."); }
  if (!res.ok) throw new ApiError(`Request failed (${res.status}).`, res.status);
  return json(res);
}
export async function officerPost(path, body) {
  let res;
  try {
    res = guard(await fetch(apiUrl(path), { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": A.csrf }, body: JSON.stringify(body) }));
  } catch { throw new ApiError("Cannot reach the WarmLink server."); }
  const data = await json(res);
  if (!res.ok) throw new ApiError(data.error || `Request failed (${res.status}).`, res.status);
  return data;
}
