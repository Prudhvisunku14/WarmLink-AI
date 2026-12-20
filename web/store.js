// Shared client state, local settings and polling.
// The board is re-read every few seconds; reading pauses while any dialog is
// open so a refresh can never replace the revision an open form was built on.
import { getBoard, getPublic, getAnalysis, officerGet } from "./api.js";
import { A } from "./auth.js";

const KEY = "warmlink.settings.v1";
const DEFAULTS = {
  autoRefresh: true,
  interval: 15,        // seconds between board reads
  city: "delhi",
  collapsed: false,    // desktop sidebar
  lastSeen: 0,         // board revision of the last read notification
};

function load() {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || "{}") };
  } catch {
    return { ...DEFAULTS };
  }
}

export const settings = load();
export const settingDefaults = DEFAULTS;

export function saveSettings(patch) {
  Object.assign(settings, patch);
  try {
    localStorage.setItem(KEY, JSON.stringify(settings));
  } catch {
    /* private window: settings last for this tab only */
  }
  emit("settings");
}

export function resetSettings() {
  try {
    localStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
  Object.assign(settings, DEFAULTS);
  emit("settings");
}

export const S = {
  board: null,
  backend: "",
  boardStatus: "loading", // loading | ok | error
  boardError: "",
  boardAt: null,
  pub: null,
  pubStatus: "loading",
  pubError: "",
  pubAt: null,
  analysis: null,        // Phase 4 derived analysis (read-only)
  analysisStatus: "loading",
  analysisError: "",
  analysisFor: null,     // board revision it was computed for
  analysisAt: 0,
  aws: null,             // read-back of the board stored in Amazon DynamoDB (GET /api/aws/board); null while the board is in local storage
  awsError: "",
  watch: "",             // Duty Officer: a volunteer code to focus on; memory only, never stored
};

const subscribers = new Set();
export const subscribe = (fn) => subscribers.add(fn);
export function emit(what, detail) {
  subscribers.forEach((fn) => fn(what, detail));
}

// Other tabs of this browser hear about each saved revision at once. The
// message carries only the revision number; each tab re-reads the board.
const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("warmlink-board") : null;
export function announce(version) {
  try { channel?.postMessage({ version }); } catch { /* channel closed */ }
}
if (channel) {
  channel.onmessage = (e) => {
    const v = e.data?.version;
    if (!Number.isInteger(v) || (S.board && v <= S.board.version)) return;
    emit("remote", v);
    refreshBoard(); // skipped while a form is open; the form shows a notice instead
  };
}

export const editing = () => Boolean(document.querySelector("dialog[open]"));

let boardBusy = false;
export async function refreshBoard(force = false) {
  if (!A.account || boardBusy || (!force && editing())) return;
  boardBusy = true;
  try {
    const data = await getBoard();
    acceptBoard(data);
  } catch (e) {
    S.boardStatus = "error";
    S.boardError = e.message;
    emit("board");
  } finally {
    boardBusy = false;
  }
}

export function acceptBoard(data) {
  S.board = data.state;
  S.backend = data.backend;
  S.boardStatus = "ok";
  S.boardError = "";
  S.boardAt = new Date().toISOString();
  globalThis.WL_OPS_EMPTY = (data.state?.version || 0) === 0; // no confirmed record has ever been written
  emit("board");
  if (/dynamodb/i.test(data.backend || "")) refreshAws(data.state?.version);
  if (A.account?.role === "duty_officer") refreshAnalysis();
}

// The analysis is derived from the board, never written back. It is re-read when
// the board revision changes and at least once a minute, because deadlines pass.
// When the board lives in DynamoDB the server reads the stored record back (HEAD, chunks, SHA-256) so the screen can show what is really persisted.
// It is re-read only when the board revision changes.
let awsBusy = false;
export async function refreshAws(revision) {
  if (awsBusy || (S.aws && S.aws.revision === revision && !S.awsError)) return;
  awsBusy = true;
  try {
    S.aws = await officerGet("/api/aws/board");
    S.awsError = "";
  } catch (e) {
    S.awsError = e.message;
  } finally {
    awsBusy = false;
    emit("aws");
  }
}

let analysisBusy = false;
export async function refreshAnalysis(force = false) {
  const stale = Date.now() - S.analysisAt > 60000;
  if (analysisBusy || !S.board || (!force && S.analysisFor === S.board.version && !stale)) return;
  analysisBusy = true;
  try {
    const data = await getAnalysis();
    S.analysis = data.analysis;
    S.analysisStatus = "ok";
    S.analysisError = "";
    S.analysisFor = data.analysis.revision;
    S.analysisAt = Date.now();
  } catch (e) {
    S.analysisStatus = "error";
    S.analysisError = e.message;
  } finally {
    analysisBusy = false;
  }
  emit("analysis");
}

export async function refreshPublic() {
  try {
    S.pub = await getPublic(settings.city);
    S.pubStatus = "ok";
    S.pubError = "";
    S.pubAt = new Date().toISOString();
  } catch (e) {
    S.pubStatus = "error";
    S.pubError = e.message;
  }
  emit("public");
}

let timers = [];
export function startPolling() {
  timers.forEach(clearInterval);
  timers = [];
  if (!settings.autoRefresh) return;
  // The board needs a signed-in account; public data does not.
  timers.push(setInterval(() => { if (!document.hidden && A.account) refreshBoard(); }, settings.interval * 1000));
  timers.push(setInterval(() => { if (!document.hidden) refreshPublic(); }, 60000));
}

// Forget everything an account could see. Called when a session ends so the next
// person at this browser never sees the previous account's records.
export function clearPrivate() {
  S.board = null;
  S.backend = "";
  S.boardStatus = "loading";
  S.boardError = "";
  S.analysis = null;
  S.analysisStatus = "loading";
  S.analysisFor = null;
  S.analysisAt = 0;
  S.aws = null;
  S.awsError = "";
  S.watch = "";
}
