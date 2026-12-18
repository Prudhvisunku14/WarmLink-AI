// The compact map on the Command Centre. Same controller and data as the full Live Operations Map; it loads the map payload
// once per half minute, never scrolls on mouse-wheel, and a marker opens the full screen. Citizen-report locations are not in the data.
import { safe, num, hour, icon } from "../util.js";
import { officerGet } from "../api.js";
import { S } from "../store.js";
import { sectionHead } from "../components.js";
import { createMap } from "./opsmap.js";

let ctl = null, seq = 0;
const cache = { data: null, at: 0 };

export function previewCard() {
  const demo = !!S.pub?.mode?.demo;
  const title = `<span id="mpHead">Operations map</span>${demo ? ` <span class="sim-chip" title="Operational markers are simulated in Demo Mode">Simulated operations</span>` : ""}`;
  return `<section class="card map-preview" aria-labelledby="mpHead">
    ${sectionHead(title, "Shelters, stock, volunteers and deliveries that have a recorded position.", `<a class="btn primary" href="#opsmap">${icon("layers")} Open Live Operations Map</a>`)}
    <div id="mpMap" class="om-map om-mini" role="application" aria-label="Map preview of Delhi. The full map has keyboard access to every marker and a list of the same locations."></div>
    <p class="small muted" id="mpStatus" role="status"></p></section>`;
}

export async function mountPreview() {
  const mine = ++seq;
  try { ctl?.destroy(); } catch { /* the element is already gone */ }
  ctl = null;
  const host = document.getElementById("mpMap");
  if (!host) return;
  const status = (t) => { const s = document.getElementById("mpStatus"); if (s) s.textContent = t; };
  let d = cache.data;
  if (!d || Date.now() - cache.at > 30000) {
    try { d = await officerGet("/api/geo/map"); cache.data = d; cache.at = Date.now(); } catch (e) { status(`The map data could not be loaded: ${e.message}`); return; }
  }
  if (mine !== seq || !document.getElementById("mpMap")) return;
  try {
    ctl = await createMap(host, { config: S.pub?.map, preview: true, onSelect: (m) => { if (m) location.hash = "#opsmap"; } });
    if (mine !== seq) { ctl.destroy(); ctl = null; return; }
    ctl.update(d);
    status(`${num(d.counts.markers)} located marker${d.counts.markers === 1 ? "" : "s"}${d.unlocated.length ? `, ${num(d.unlocated.length)} records without a recorded location` : ""} · updated ${hour(d.now)} IST`);
  } catch (e) {
    host.innerHTML = `<p class="muted small">${safe(`The map could not be drawn: ${e.message}`)}</p>`;
  }
}
