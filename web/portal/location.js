// "Where is this?" for suppliers (a collection point) and volunteers (this shift). One dialog serves both.
// Privacy rules enforced here and again by the server:
//  - the browser is asked for a position only when the person presses "Use my current location", once, never watched;
//  - nothing is sent until the person ticks the confirmation and presses Save;
//  - typing coordinates or clicking the map is always possible, so a refusal of browser location costs nothing;
//  - a volunteer's position is rounded by the server, expires with the shift, and can be removed at any time.
import { $, safe, when, icon } from "../util.js";
import { officerGet, officerPost } from "../api.js";
import { S } from "../store.js";
import { toast } from "./ui.js";
import { createPicker } from "../map/opsmap.js";

let ctx = null;   // { role, hub, name, picker, how }

const STATE_NOTE = {
  verified: "Verified by a Duty Officer.",
  candidate: "Sent by you. A Duty Officer has not checked it yet, so it is shown as a candidate position.",
  approximate: "Approximate (locality level).",
  reported: "Confirmed by you for this shift.",
};

// ------------------------------------------------------------------ the panel shown on My Organisation / My Availability
export function locationPanel(role) {
  const intro = role === "supplier"
    ? "Tell Duty Officers where each collection point is. It appears on their operations map as a candidate position until an officer checks it. Volunteers never see an exact address before they claim a pickup."
    : "Optional. Share where you are starting from for this shift so Duty Officers can see where help is available. Your browser asks permission first and is asked only when you press the button; WarmLink never tracks you.";
  return `<section class="card" id="locPanel" data-role="${role}" aria-labelledby="locHead"><div class="card-head"><div><h2 id="locHead">${role === "supplier" ? "Collection point location" : "My shift location"}</h2><p class="muted small">${intro}</p></div></div>
    <div id="locBody"><div class="skeleton-block" aria-busy="true">Loading…</div></div></section>`;
}

export async function mountLocationPanel() {
  const panel = document.getElementById("locPanel");
  if (!panel) return;
  const body = panel.querySelector("#locBody");
  const role = panel.dataset.role;
  try {
    const d = await officerGet("/api/geo/mylocation");
    if (!document.getElementById("locPanel")) return;
    if (role === "supplier") {
      body.innerHTML = d.hubs.length ? `<ul class="plain-list loc-list">${d.hubs.map((h) => {
        const l = h.location;
        return `<li><div><b>${safe(h.name)}</b><br>${l ? `<span class="small">${safe(l.label)} · ${l.lat.toFixed(5)}, ${l.lon.toFixed(5)}${l.area ? ` · ${safe(l.area)}` : ""}${l.pin ? ` · PIN ${safe(l.pin)}` : ""}</span><br><span class="muted small">${safe(STATE_NOTE[l.state] || "")}</span>` : `<span class="unknown">No location recorded</span>`}</div>
          <button type="button" class="btn" data-loc="supplier" data-hub="${safe(h.hub)}" data-name="${safe(h.name)}">${l ? "Change location" : "Set location"}</button></li>`;
      }).join("")}</ul>` : `<p class="muted small">Add blanket stock first. The collection point is created by its first count, and then you can place it on the map.</p>`;
    } else {
      const l = d.location;
      body.innerHTML = l && !l.expired
        ? `<p><b>Shared for this shift.</b> ${l.lat.toFixed(3)}, ${l.lon.toFixed(3)} <span class="muted small">(rounded to about 100 m)</span>${l.area ? ` · ${safe(l.area)}` : ""}<br><span class="muted small">Up to ${l.max_km} km from here · removed automatically ${when(l.until)}</span></p>
          <div class="controls"><button type="button" class="btn" data-loc="volunteer">Change location</button><button type="button" class="btn" data-loc-clear>Remove my location</button></div>`
        : `<p class="muted">${l?.expired ? "Your last shift location has expired and was removed. " : ""}No location is shared. You can still see and claim pickups.</p><div class="controls"><button type="button" class="btn primary" data-loc="volunteer">Share my shift location</button></div>`;
    }
  } catch (e) {
    body.innerHTML = `<p class="muted small">Location settings could not be loaded: ${safe(e.message)}</p>`;
  }
}

// ------------------------------------------------------------------ the dialog
const num = (v) => { const n = Number(String(v).trim()); return String(v).trim() !== "" && Number.isFinite(n) ? n : null; };

function extraFields(role) {
  return role === "supplier"
    ? `<label>Collection area<input name="area" maxlength="80" autocomplete="off" required placeholder="For example Karol Bagh"></label>
       <label>PIN code <span class="muted small">(optional, six digits starting 110)</span><input name="pin" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="110005"></label>`
    : `<label>Starting area <span class="muted small">(optional)</span><input name="area" maxlength="80" autocomplete="off" placeholder="For example Rohini"></label>
       <label>Furthest you will travel (km)<input name="max_km" type="number" min="1" max="60" step="1" value="10" required></label>
       <label>Keep this location for<select name="shift_hours"><option value="2">2 hours</option><option value="4">4 hours</option><option value="6" selected>6 hours</option><option value="8">8 hours</option><option value="12">12 hours</option></select></label>`;
}

async function open(role, hub = "", name = "") {
  const d = $("locForm");
  ctx = { role, hub, name, picker: null, how: "manual" };
  $("locTitle").textContent = role === "supplier" ? `Location of ${name || "your collection point"}` : "Share my location for this shift";
  $("locHint").textContent = role === "supplier"
    ? "Press the map where the collection point is, drag the pin to adjust, or type the coordinates. A Duty Officer checks it before it counts as verified."
    : "This is optional and lasts only for the shift you choose. It is stored rounded to about 100 metres and shown only to Duty Officers. You can remove it at any time.";
  $("locExtra").innerHTML = extraFields(role);
  $("locAttest").textContent = role === "supplier" ? "This is where my collection point is." : "I am happy for Duty Officers to see this approximate position until the time chosen.";
  $("locClear").hidden = true;
  $("locError").textContent = "";
  $("locGeoNote").textContent = "";
  $("locEntry").reset();
  $("locEntry").elements.lat.value = "";
  $("locEntry").elements.lon.value = "";
  d.showModal();
  try {
    const cur = await officerGet("/api/geo/mylocation");
    const l = role === "supplier" ? cur.hubs.find((h) => h.hub === hub)?.location : cur.location;
    ctx.picker = await createPicker($("locMap"), { config: S.pub?.map, lat: l?.lat, lon: l?.lon, onPick: pick });
    setTimeout(() => ctx?.picker?.invalidate(), 50);
    if (l) {
      $("locEntry").elements.lat.value = l.lat;
      $("locEntry").elements.lon.value = l.lon;
      if (l.area) $("locEntry").elements.area.value = l.area;
      if (l.pin && $("locEntry").elements.pin) $("locEntry").elements.pin.value = l.pin;
      if (role === "volunteer" && !l.expired) $("locClear").hidden = false;
      ctx.how = "map";
    }
  } catch (e) {
    $("locError").textContent = `The map could not be started (${e.message}). You can still type the coordinates.`;
  }
}

function pick(la, lo) {
  const f = $("locEntry").elements;
  f.lat.value = la.toFixed(5);
  f.lon.value = lo.toFixed(5);
  if (ctx && !ctx.fromBrowser) ctx.how = "map";
}

function useBrowser() {
  const note = $("locGeoNote");
  if (!navigator.geolocation) { note.textContent = "This browser cannot give a location. Click the map or type the coordinates instead."; return; }
  note.textContent = "Waiting for your browser to ask you…";
  navigator.geolocation.getCurrentPosition(
    (p) => {
      if (!ctx) return;
      ctx.fromBrowser = true;                      // the picker reports the position back through pick(); that is not a map click
      if (ctx.picker) ctx.picker.set(p.coords.latitude, p.coords.longitude); else pick(p.coords.latitude, p.coords.longitude);
      ctx.fromBrowser = false;
      ctx.how = "browser";
      note.textContent = "Position received. Check it on the map, then confirm and save.";
    },
    () => { note.textContent = "Your browser did not share a location. Nothing was recorded. Click the map or type the coordinates instead."; },
    { enableHighAccuracy: false, timeout: 15000, maximumAge: 0 },
  );
}

function close() {
  try { ctx?.picker?.destroy(); } catch { /* already removed */ }
  ctx = null;
  if ($("locForm").open) $("locForm").close();
}

async function save(e) {
  e.preventDefault();
  if (!ctx) return;
  const f = $("locEntry").elements;
  const lat = num(f.lat.value), lon = num(f.lon.value);
  const err = (t) => { $("locError").textContent = t; };
  if (lat === null || lon === null) return err("Choose a position on the map, use your current location, or type the latitude and longitude.");
  if (!f.confirm.checked) return err("Tick the confirmation to continue.");
  const body = { lat, lon, how: ctx.how, confirm: true, area: f.area.value.trim() };
  if (ctx.role === "supplier") {
    if (body.area.length < 2) return err("Enter the collection area.");
    body.hub = ctx.hub;
    if (f.pin.value.trim()) body.pin = f.pin.value.trim();
  } else {
    body.max_km = Number(f.max_km.value);
    body.shift_hours = Number(f.shift_hours.value);
  }
  $("locSave").disabled = true;
  const role = ctx.role;
  try {
    await officerPost("/api/geo/mylocation", body);
    close();
    toast(role === "supplier" ? "Location sent. A Duty Officer will check it." : "Location saved for this shift.");
    mountLocationPanel();
  } catch (x) {
    err(x.message);
  } finally {
    $("locSave").disabled = false;
  }
}

export function initLocation() {
  $("locClose").innerHTML = icon("close");
  $("locClose").onclick = close;
  $("locCancel").onclick = close;
  $("locGeo").onclick = useBrowser;
  $("locForm").addEventListener("cancel", () => close());
  $("locEntry").addEventListener("submit", save);
  $("locEntry").addEventListener("change", (e) => { if (ctx && (e.target.name === "lat" || e.target.name === "lon")) {
    const f = $("locEntry").elements;
    const la = num(f.lat.value), lo = num(f.lon.value);
    if (la !== null && lo !== null && ctx.picker) { try { ctx.picker.set(la, lo); } catch { /* outside the map area: the server will explain */ } }
    ctx.how = "manual";
  } });
  $("locClear").onclick = async () => {
    try { await officerPost("/api/geo/mylocation", { clear: true }); close(); toast("Your shift location was removed."); mountLocationPanel(); } catch (x) { $("locError").textContent = x.message; }
  };
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-loc]");
    if (b) { open(b.dataset.loc, b.dataset.hub || "", b.dataset.name || ""); return; }
    if (e.target.closest("[data-loc-clear]")) {
      try { await officerPost("/api/geo/mylocation", { clear: true }); toast("Your shift location was removed."); mountLocationPanel(); } catch (x) { toast(x.message, true); }
    }
  });
}
