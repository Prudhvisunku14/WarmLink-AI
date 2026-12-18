// Demonstration Control (Duty Officer, Demo Mode only). Scenarios change the SIMULATED operations through the same commands the
// real application uses; the plan is then recomputed by the real optimiser. Nothing here can reach live storage.
import { safe, num, when, icon } from "../util.js";
import { officerGet, officerPost } from "../api.js";
import { toast, confirmDialog } from "../portal/ui.js";
import { S } from "../store.js";
import { refreshAllocStrips } from "../alloc-strip.js";
import { refreshReallocPanels } from "../realloc-panel.js";

export const meta = { title: "Demonstration Control", sub: "Load a scenario, recalculate the plan with the real optimiser, reset the simulated operations." };

const st = { status: null, changes: [], traffic: null, busy: "", error: "", result: null, at: 0, fetching: false };
const redraw = () => window.dispatchEvent(new Event("warmlink-redraw"));
const words = (k) => safe(String(k).replace(/_/g, " "));

async function load() {
  if (st.fetching) return;
  st.fetching = true;
  try {
    const [s, c, t] = await Promise.all([officerGet("/api/demo/status"), officerGet("/api/demo/changes"), officerGet("/api/routes/traffic").catch(() => null)]);
    st.status = s;
    st.changes = c.changes || [];
    st.traffic = t;
    st.error = "";
  } catch (e) { st.error = e.message; }
  st.fetching = false;
  st.at = Date.now();
  redraw();
}

const diffRows = (c) => Object.entries(c.diff || {}).map(([k, v]) => `<tr><td>${words(k)}</td><td class="num">${num(c.before[k])}</td><td class="num">${num(c.after[k])}</td><td class="num ${v < 0 ? "bad" : ""}">${v > 0 ? "+" : ""}${num(v)}</td></tr>`).join("");


function trafficCard(busy) {
  const t = st.traffic;
  if (!t) return "";
  const live = t.modes.find((m) => m.key === "live_traffic");
  const cur = t.current.key;
  const row = (key, label, note, available, why, active) => `<li class="scn${active ? " scn-on" : ""}"><div><b>${safe(label)}</b>${active ? ` <span class="badge sev-info">In force</span>` : ""}<p class="muted small">${safe(available ? note : why || note)}</p></div>
    <button type="button" class="btn${active ? " primary" : ""}" data-demo-traffic="${safe(key)}" ${busy || !available || active ? "disabled" : ""}>${active ? "Applied" : "Apply"}</button></li>`;
  const rows = [row("normal", "Normal conditions", "Travel times from the road network (or the estimate) with no traffic applied.", true, "", cur === "normal"),
    ...t.scenarios.map((x) => row(x.key, x.label, x.note, x.available, x.why, cur === x.key || cur.startsWith(`${x.key}:`)))].join("");   // a closure's key carries a short hash of the closed roads
  return `<section class="card" id="demoTraffic"><h3>Traffic conditions <span class="badge sev-warning">Simulated</span></h3>
    <p class="small"><b>${safe(live.mode_label)}.</b> ${safe(live.reason)} The scenarios below are simulated and are not live traffic: each applies documented multipliers to estimated travel times.</p>
    <ul class="scn-list">${rows}</ul>
    ${t.closure ? `<p class="small" role="status"><b>Closure in force.</b> ${safe(t.closure)} Routes shown on the map are the genuinely different roads the planner found on the road network.</p>` : ""}
    <p class="muted small">Choosing a scenario recalculates every ETA, feasibility check, ranking, alternative and backup from the new times and notes the change in the reallocation panel. It writes nothing to the board and never moves a reservation. Walking and cycling are not slowed.</p></section>`;
}

export function render() {
  if (!S.pub) return `<div class="card"><div class="skeleton-block" aria-busy="true">Checking which mode this server is running in…</div></div>`;
  if (!S.pub.mode?.demo) return `<div class="state-card">${icon("info")}<div><h3>This is the live application</h3><p class="muted">Demonstration controls exist only when the server is started with <code>--demo</code>, on separate demonstration storage. Nothing here can change live records.</p></div></div>`;
  if (!st.at || Date.now() - st.at > 20000) load();
  if (!st.status && !st.error) return `<div class="card"><div class="skeleton-block" aria-busy="true">Loading the demonstration controls…</div></div>`;
  if (!st.status) return `<div class="state-card state-error">${icon("alert")}<div><h3>Demonstration controls are not available</h3><p class="muted">${safe(st.error)}</p><div class="controls"><button type="button" class="btn" data-demo-reload>Try again</button></div></div></div>`;
  const s = st.status, a = s.analysis, busy = !!st.busy;
  const counts = Object.entries(s.counts || {}).map(([k, v]) => `<tr><th scope="row">${words(k)}</th><td class="num">${num(v)}</td></tr>`).join("");
  const metrics = Object.entries(s.metrics || {}).map(([k, v]) => `<tr><th scope="row">${words(k)}</th><td class="num">${num(v)}</td></tr>`).join("");
  const scen = s.scenarios.map((x) => `<li class="scn"><div><b>${safe(x.key)}. ${safe(x.title)}</b><p class="muted small">${safe(x.summary)}</p></div>
    <button type="button" class="btn" data-demo-scn="${safe(x.key)}" ${busy ? "disabled" : ""}>Load</button></li>`).join("");
  const r = st.result;
  const result = r ? `<div class="notice-card" role="status">${icon("check")}<div><strong>Scenario ${safe(r.key)}: ${safe(r.title)}</strong><p>${safe(r.result)}</p>
    ${r.traffic ? `<p class="small" role="status"><b>Simulated traffic in force:</b> ${safe(String(r.traffic.scenario).replace(/_/g, " "))}${r.traffic_note ? ` (${safe(r.traffic_note)})` : ""}. This is not live traffic. Clear it in the Traffic conditions card.</p>` : ""}
    ${r.extra?.planned_before != null ? `<p class="small">Planned blankets: ${num(r.extra.planned_before)} before, ${num(r.extra.planned_after)} after${r.extra.proven ? " (both proven)" : " (at least one is bounded, not proven)"}.</p>` : ""}
    <details class="small"><summary>Commands that ran (simulated data only)</summary><ul>${(r.actions || []).map((x) => `<li>${safe(x)}</li>`).join("")}</ul></details></div></div>` : "";
  const hist = st.changes.slice(0, 6).map((x) => `<details class="small"><summary><b>${safe(x.key)}. ${safe(x.title)}</b> <span class="muted">· ${when(x.time)}</span></summary>
    <p>${safe(x.result)}</p>${diffRows(x) ? `<table class="dm-table"><thead><tr><th>Figure</th><th>Before</th><th>After</th><th>Change</th></tr></thead><tbody>${diffRows(x)}</tbody></table>` : `<p class="muted">No headline figure changed; see the commands above.</p>`}</details>`).join("");
  const analysis = a ? `<p><b>${num(a.pickups)}</b> pickups analysed in <b>${a.seconds} s</b>. ${a.exact ? "Every result proven." : "<b>Bounded, not proven</b>: the solver stopped at its limit."} Planned blankets ${num(a.F)}${a.F_upper !== a.F ? `–${num(a.F_upper)}` : ""}; ${num(a.assigned)} pickups assigned; ${num(a.solves)} solves; backup need: ${a.severity.critical} critical, ${a.severity.high} high, ${a.severity.watch} watch, ${a.severity.ok} covered.
    <br><span class="muted small">${when(a.time)} · ${safe(a.limiting || "")} ${safe(a.message || "")}</span></p>` : `<p class="muted">Not run yet in this session. It takes up to about 8 seconds at this size, runs only when asked, and never blocks the other screens.</p>`;
  const show = (s.showcase || []).map((x) => `<tr data-showcase="${safe(x.state)}"><th scope="row">${safe(x.label)}</th><td>${safe(String(x.code || "—").toUpperCase())}</td><td>${x.account ? "Sign-in account ready" : '<span class="muted">No sign-in account</span>'}</td></tr>`).join("");
  const showcase = show ? `<section class="card" id="demoShowcase"><h3>Volunteer accounts to sign in with</h3>
    <div class="table-wrap"><table class="dm-table"><thead><tr><th>State when built</th><th>Volunteer</th><th>Demonstration account</th></tr></thead><tbody>${show}</tbody></table></div>
    <p class="muted small">Chosen from the computed state of the simulated records when the demonstration was built or reset. Loading a scenario can change them. Passwords are printed once in the terminal and stored in the demonstration folder's credentials file, never shown here.</p></section>` : "";
  return `<div class="notice-card" role="note">${icon("info")}<div><strong>${safe(s.banner)}</strong><p class="small">Real: DUSIB shelter names, codes and occupancy history, Open-Meteo weather. Simulated: suppliers, stock, volunteers, shelter requirements, citizen reports, deliveries and the 14-day history. Built for ${when(s.built_for)} with seed ${safe(s.seed)}. Every count and total below is computed from the stored simulated records, never typed in. Simulated deliveries are not social impact.</p></div></div>
    ${result}
    <div class="grid-2"><section class="card"><h3>Scenarios</h3><ul class="scn-list">${scen}</ul>${busy ? `<p class="muted" role="status">Working: ${safe(st.busy)}…</p>` : ""}</section>
      <section class="card"><h3>Plan</h3>${analysis}<div class="controls"><button type="button" class="btn primary" data-demo-recalc ${busy ? "disabled" : ""}>Recalculate with the real optimiser</button></div>
        <h3>Simulated records</h3><table class="dm-table"><tbody>${counts}</tbody></table>
        <details class="small"><summary>Operational figures right now</summary><table class="dm-table"><tbody>${metrics}</tbody></table></details>
        <div class="controls"><button type="button" class="btn" data-demo-reset ${busy ? "disabled" : ""}>Reset the simulated operations</button></div>
        <p class="muted small">Reset rebuilds only the demonstration storage, deterministically, relative to now. Accounts are kept. Live data is never touched.</p></section></div>
    ${trafficCard(busy)}
    ${showcase}
    <section class="card"><h3>Changes</h3>${hist || `<p class="muted">No scenario has been loaded yet.</p>`}</section>`;
}

async function run(label, fn) {
  st.busy = label;
  redraw();
  try { await fn(); } catch (e) { toast(e.message, true); }
  st.busy = "";
  st.at = 0;
  st.fetching = false;
  await load();
}

export function click(e) {
  const t = e.target;
  if (t.closest("[data-demo-reload]")) { st.at = 0; load(); return false; }
  const sc = t.closest("[data-demo-scn]");
  if (sc) { const key = sc.dataset.demoScn; run("loading the scenario", async () => { st.result = await officerPost("/api/demo/scenario", { scenario: key }); toast(st.result.traffic ? "Scenario loaded. Its simulated traffic is now in force." : "Scenario loaded."); window.dispatchEvent(new Event("warmlink-refresh")); refreshAllocStrips(); refreshReallocPanels(); }); return false; }
  const tr = t.closest("[data-demo-traffic]");
  if (tr) {
    const key = tr.dataset.demoTraffic;
    run("recalculating every route from the new travel times", async () => {
      st.traffic = await officerPost("/api/routes/traffic", { scenario: key });
      refreshAllocStrips();
      refreshReallocPanels();
      toast(key === "normal" ? "Traffic scenario cleared." : "Simulated traffic scenario applied.");
    });
    return false;
  }
  if (t.closest("[data-demo-recalc]")) { run("running the optimiser, which can take several seconds", async () => { await officerPost("/api/demo/recalculate", {}); toast("Plan recalculated."); }); return false; }
  if (t.closest("[data-demo-reset]")) {
    confirmDialog("Reset the SIMULATED operations? Scenario changes are discarded and the simulated data is rebuilt. Real public data and accounts are kept.", "Reset").then((ok) => {
      if (ok) run("rebuilding the demonstration", async () => { const r = await officerPost("/api/demo/reset", { confirm: true }); st.result = null; toast(`Rebuilt in ${r.seconds} s.`); window.dispatchEvent(new Event("warmlink-refresh")); refreshAllocStrips(); refreshReallocPanels(); });
    });
    return false;
  }
  return false;
}
