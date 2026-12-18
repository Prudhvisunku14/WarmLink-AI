// Citizen Reports (Duty Officer): unverified leads about people who may need blankets or shelter
// assistance outside registered shelters. A report never becomes demand and never dispatches anyone.
// Private contact details are hidden until an officer asks to see them, and that view is recorded.
import { safe, num, icon } from "../util.js";
import { officerPost } from "../api.js";
import { need, slot, qs, DM, loading, failed, empty, pill, pager, sel, common, filterInput, refresh, dt, openAction, post, ASSIST, LOC, REPORT } from "./demand-core.js";

export const meta = { title: "Citizen Reports", sub: "Unverified leads from the public. Review each one, follow up by phone where appropriate, and record the outcome." };
DM.filters.reports = { page: 1 };

function card(r) {
  const places = r.purged ? `<p class="muted small">Detailed notes, landmark and contact were removed after the retention period.</p>`
    : `<dl class="kv"><dt>Location type</dt><dd>${safe(LOC[r.location_type] || r.location_type)}</dd><dt>Landmark</dt><dd>${safe(r.landmark || "—")}</dd>
      <dt>People (approx.)</dt><dd>${num(r.people)}</dd><dt>Observed</dt><dd>${dt(r.observed_at)}</dd>
      ${r.notes ? `<dt>Observations</dt><dd>${safe(r.notes)}</dd>` : ""}${r.geo ? `<dt>Shared location</dt><dd>${r.geo.lat}, ${r.geo.lon} <span class="muted small">(${safe(r.geo.precision)}; not shown on any map)</span></dd>` : ""}</dl>`;
  const open = r.status === "new" || r.status === "follow_up";
  return `<article class="card report-card" id="rep-${safe(r.ref)}"><div class="row"><div><h3>${safe(r.area)}</h3><p class="muted small">${safe(r.ref)} · ${dt(r.created)} · ${safe(ASSIST[r.assistance] || r.assistance)}</p></div>
      <span class="stat-pill ${r.status === "new" ? "pending" : r.status === "follow_up" ? "high" : ""}">${safe(REPORT[r.status])}</span></div>${places}
    <p class="note-unverified">${icon("info")} Unverified lead. To record real demand, contact a shelter representative and verify through <a href="#queue">Verification Queue</a> or <a href="#requests">Shelter Requirements</a>.</p>
    <div class="controls">${open ? `<button type="button" class="btn primary" data-rep="review" data-ref="${safe(r.ref)}">Mark reviewed</button><button type="button" class="btn" data-rep="follow_up" data-ref="${safe(r.ref)}">Needs follow-up</button>` : ""}
      ${r.status !== "dismissed" ? `<button type="button" class="btn" data-rep="dismiss" data-ref="${safe(r.ref)}">Dismiss</button>` : ""}
      ${r.has_contact ? `<button type="button" class="btn" data-contact="${safe(r.ref)}">Show contact (recorded)</button>` : ""}</div></article>`;
}

export function render() {
  const f = DM.filters.reports;
  const d = need("reports", "/api/demand/reports" + qs(f));
  const s = slot("reports");
  const bar = `<section class="card"><form class="dm-filters" role="search">
    <label class="search">Search<input id="f-q" type="search" data-dm-filter="q" value="${safe(f.q || "")}" placeholder="Reference, area or landmark" autocomplete="off"></label>
    ${sel("status", "Status", REPORT, f.status, "Any status")}${sel("assistance", "Assistance", ASSIST, f.assistance, "Any assistance")}
    <button type="button" class="btn" id="clearRep">Clear filters</button></form></section>`;
  const note = `<div class="notice-card" role="note">${icon("info")}<div><strong>These reports are leads, not requirements.</strong><p class="small">Nothing here creates blanket demand or dispatches a volunteer. Locations shared by browsers are rounded to about 1 km and are never plotted on the Demand Map.</p></div></div>`;
  if (!d) return note + bar + (s.status === "error" ? failed(s, "reports") : loading("Loading reports…"));
  const none = d.total === 0 && !f.q && !f.status && !f.assistance;
  return note + bar + (none
    ? `<section class="card">${empty("No citizen reports yet", "Reports arrive when someone uses the public Report Someone in Need form. Share that page with volunteers who see people sleeping outside.")}</section>`
    : d.total === 0 ? `<section class="card">${empty("No reports match", "Try removing a filter.")}</section>`
    : `<div class="report-list">${d.items.map(card).join("")}</div><section class="card">${pager(d, "reports")}</section>`);
}

export function input(e) { filterInput(e, "reports", refresh); }

export function click(e) {
  if (e.target.closest("#clearRep")) { DM.filters.reports = { page: 1 }; refresh(); return false; }
  const b = e.target.closest("[data-rep]");
  if (b) {
    const op = b.dataset.rep, ref = b.dataset.ref;
    openAction({
      title: { review: "Mark report as reviewed", follow_up: "Mark for follow-up", dismiss: "Dismiss report" }[op],
      hint: op === "dismiss" ? "A reason is required and stays in the history." : "Add a short note for the team (optional).",
      fields: `<label>Note${op === "dismiss" ? "" : " (optional)"}<textarea name="note" rows="3" maxlength="300" ${op === "dismiss" ? "required" : ""}></textarea></label>`,
      attest: "", submit: "Save",
      run: async (v) => { await post("/api/demand/report", { op, ref, note: v.note }, "Report updated."); refresh(); },
    });
    return false;
  }
  const c = e.target.closest("[data-contact]");
  if (c) {
    openAction({
      title: "Show private contact", hint: "Viewing contact details is recorded in the report history. Use it only to follow up on this report.", fields: "", attest: "I need this contact to follow up on this report.", submit: "Show contact",
      run: async () => {
        const r = await officerPost("/api/demand/contact", { ref: c.dataset.contact });  // no redraw: the contact stays on screen only until the next render
        const box = document.createElement("p");
        box.className = "contact-shown"; box.innerHTML = r.contact ? `<b>${safe(r.contact.method)}:</b> ${safe(r.contact.value)}` : "No contact was stored.";
        c.replaceWith(box);
      },
    });
    return false;
  }
  common(e, refresh);
  return false;
}
