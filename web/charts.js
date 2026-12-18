// Small SVG chart kit. Thin 2px lines, solid hairline grid, dashed reference lines
// labelled with name and value, gaps where a value was not reported, a hover and
// keyboard crosshair, and a table view for every chart. No external libraries.
import { safe } from "./util.js";

const NS = "http://www.w3.org/2000/svg";
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function niceStep(span, count) {
  const raw = span / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const n = raw / mag;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * mag;
}

function domain(spec) {
  const all = spec.series.flatMap((s) => s.values).concat(spec.refs.map((r) => r.value)).filter((v) => v !== null && v !== undefined);
  let lo = Math.min(...all), hi = Math.max(...all);
  if (!all.length) { lo = 0; hi = 1; }
  if (spec.zero) lo = Math.min(0, lo);
  else { lo = Math.floor(lo - 1); }
  if (hi === lo) hi = lo + 1;
  const step = niceStep(hi - lo, 4);
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil(hi / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(6));
  return { lo, hi, ticks };
}

function el(tag, attrs, parent) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

function draw(host, spec) {
  host.querySelector("svg")?.remove();
  const W = Math.max(280, host.clientWidth);
  const H = spec.height || 220;
  const endText = spec.refs.map((r) => r.label).concat(spec.series.length > 1 ? spec.series.map((s) => s.short || s.name) : []);
  const longest = Math.max(0, ...endText.map((t) => t.length));
  const m = { l: 40, r: longest ? Math.min(150, 14 + longest * 6.8) : 16, t: 14, b: 30 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const n = spec.labels.length;
  const { lo, hi, ticks } = domain(spec);
  const x = (i) => m.l + (n === 1 ? pw / 2 : (i * pw) / (n - 1));
  const y = (v) => m.t + ph - ((v - lo) / (hi - lo)) * ph;
  const fmtTick = spec.tick || ((v) => (Number.isInteger(v) ? v.toLocaleString("en-IN") : v.toFixed(1)));

  const svg = el("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": spec.aria, tabindex: "0", class: "chart-svg" });
  const grid = css("--chart-grid"), axis = css("--ink-3"), surface = css("--surface"), refc = css("--ink-2");

  for (const t of ticks) {
    el("line", { x1: m.l, x2: m.l + pw, y1: y(t), y2: y(t), stroke: grid, "stroke-width": 1 }, svg);
    const tx = el("text", { x: m.l - 8, y: y(t) + 4, "text-anchor": "end", class: "tick" }, svg);
    tx.textContent = fmtTick(t);
  }
  const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(pw / 52))));
  spec.labels.forEach((lab, i) => {
    if (i % every && i !== n - 1) return;
    if (i !== n - 1 && n - 1 - i < every) return; // keep the last label clear
    const tx = el("text", { x: x(i), y: H - 9, "text-anchor": "middle", class: "tick" }, svg);
    tx.textContent = lab;
  });

  // Reference lines: under data lines, labelled with name and number at the right end.
  // Identical values share one line and one label; close labels are spaced at least 13 px apart.
  const refs = [];
  for (const r of spec.refs) {
    const same = refs.find((x) => x.value === r.value);
    if (same) same.label += " · " + r.label;
    else refs.push({ ...r });
  }
  refs.sort((a, b) => y(a.value) - y(b.value));
  let lastY = -Infinity;
  for (const r of refs) {
    el("line", { x1: m.l, x2: m.l + pw, y1: y(r.value), y2: y(r.value), stroke: refc, "stroke-width": 1.5, "stroke-dasharray": "6 4" }, svg);
    const ly = Math.max(y(r.value) + 4, lastY + 13);
    lastY = ly;
    const tx = el("text", { x: m.l + pw + 6, y: ly, class: "ref-label" }, svg);
    tx.textContent = r.label;
  }

  // Missing observations of the first series sit as hollow ticks on the baseline.
  if (spec.markMissing) {
    spec.series[0].values.forEach((v, i) => {
      if (v === null) el("circle", { cx: x(i), cy: m.t + ph, r: 3.5, fill: surface, stroke: axis, "stroke-width": 1.5 }, svg);
    });
  }

  for (const s of spec.series) {
    let d = "";
    s.values.forEach((v, i) => {
      if (v === null || v === undefined) return;
      const prev = i > 0 ? s.values[i - 1] : null;
      d += `${prev === null || prev === undefined || i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    });
    el("path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    // Isolated points (no neighbour on either side) would vanish as a path; draw them.
    s.values.forEach((v, i) => {
      const a = s.values[i - 1], b = s.values[i + 1];
      if (v !== null && v !== undefined && (a === null || a === undefined) && (b === null || b === undefined)) {
        el("circle", { cx: x(i), cy: y(v), r: 3, fill: s.color }, svg);
      }
    });
    const last = s.values.map((v, i) => [v, i]).filter(([v]) => v !== null && v !== undefined).pop();
    if (last) {
      el("circle", { cx: x(last[1]), cy: y(last[0]), r: 4.5, fill: s.color, stroke: surface, "stroke-width": 2 }, svg);
      if (spec.series.length > 1) {
        const tx = el("text", { x: m.l + pw + 6, y: y(last[0]) + 4, class: "end-label" }, svg);
        tx.textContent = s.short || s.name;
      }
    }
  }

  // Hover / keyboard crosshair.
  const cross = el("line", { y1: m.t, y2: m.t + ph, stroke: axis, "stroke-width": 1, visibility: "hidden" }, svg);
  const dots = spec.series.map((s) => el("circle", { r: 5, fill: s.color, stroke: surface, "stroke-width": 2, visibility: "hidden" }, svg));
  const hit = el("rect", { x: m.l - 10, y: 0, width: pw + 20, height: H, fill: "transparent" }, svg);
  const tip = host.querySelector(".chart-tip") || Object.assign(document.createElement("div"), { className: "chart-tip", role: "presentation" });
  host.appendChild(tip);
  host.prepend(svg);
  let active = -1;
  const show = (i) => {
    active = Math.max(0, Math.min(n - 1, i));
    cross.setAttribute("x1", x(active)); cross.setAttribute("x2", x(active));
    cross.setAttribute("visibility", "visible");
    const lines = spec.series.map((s, k) => {
      const v = s.values[active];
      if (v === null || v === undefined) { dots[k].setAttribute("visibility", "hidden"); }
      else { dots[k].setAttribute("cx", x(active)); dots[k].setAttribute("cy", y(v)); dots[k].setAttribute("visibility", "visible"); }
      return `<div><i style="background:${s.color}"></i>${safe(s.name)} <b>${v === null || v === undefined ? safe(spec.missingText || "No value") : safe(spec.fmt ? spec.fmt(v) : v)}</b></div>`;
    });
    const extra = spec.refs.map((r) => `<div class="muted">${safe(r.label)}</div>`).join("");
    tip.innerHTML = `<strong>${safe((spec.tipLabels || spec.labels)[active])}</strong>${lines.join("")}${extra}`;
    tip.style.display = "block";
    const left = x(active) + 12, maxLeft = W - tip.offsetWidth - 4;
    tip.style.left = `${left > maxLeft ? x(active) - tip.offsetWidth - 12 : left}px`;
    tip.style.top = `${m.t}px`;
  };
  const hide = () => {
    cross.setAttribute("visibility", "hidden");
    dots.forEach((d) => d.setAttribute("visibility", "hidden"));
    tip.style.display = "none";
  };
  hit.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    show(Math.round(((px - m.l) / pw) * (n - 1)));
  });
  hit.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => show(active < 0 ? n - 1 : active));
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { show(active - 1); e.preventDefault(); }
    if (e.key === "ArrowRight") { show(active + 1); e.preventDefault(); }
    if (e.key === "Escape") hide();
  });
}

const observers = new WeakMap();

// Mount a line chart into a host element and redraw on resize.
export function mountLine(host, spec) {
  spec.refs = spec.refs || [];
  draw(host, spec);
  if (!observers.has(host)) {
    let w = host.clientWidth;
    const ro = new ResizeObserver(() => {
      if (Math.abs(host.clientWidth - w) > 4) { w = host.clientWidth; draw(host, host._spec); }
    });
    ro.observe(host);
    observers.set(host, ro);
  }
  host._spec = spec;
}

export function legend(series) {
  if (series.length < 2) return "";
  return `<div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${safe(s.name)}</span>`).join("")}</div>`;
}

// Table twin for a chart: every plotted value stays readable without hover.
export function tableView(caption, labels, series, fmt = (v) => v) {
  const head = `<tr><th scope="col">${safe(caption)}</th>${series.map((s) => `<th scope="col">${safe(s.name)}</th>`).join("")}</tr>`;
  const body = labels
    .map((lab, i) => `<tr><th scope="row">${safe(lab)}</th>${series.map((s) => `<td>${s.values[i] === null || s.values[i] === undefined ? "—" : safe(fmt(s.values[i]))}</td>`).join("")}</tr>`)
    .join("");
  return `<details class="table-view"><summary>Table view</summary><div class="table-scroll"><table class="data">${head}${body}</table></div></details>`;
}

// Tiny trend for list rows. Decorative twin of numbers shown beside it, so aria-hidden.
export function sparkline(values, color) {
  const W = 92, H = 26, p = 3;
  const pts = values.map((v, i) => [v, i]).filter(([v]) => v !== null);
  if (pts.length < 2) return `<span class="spark-empty">—</span>`;
  const vals = pts.map(([v]) => v);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const x = (i) => p + (i * (W - 2 * p)) / Math.max(1, values.length - 1);
  const y = (v) => (hi === lo ? H / 2 : H - p - ((v - lo) / (hi - lo)) * (H - 2 * p));
  let d = "";
  values.forEach((v, i) => {
    if (v === null) return;
    d += `${i === 0 || values[i - 1] === null ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
  });
  const [lv, li] = pts[pts.length - 1];
  return `<svg class="spark" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-hidden="true"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${x(li)}" cy="${y(lv)}" r="2.6" fill="${color}"/></svg>`;
}
