// Frequency-response chart: log frequency, dB, thin lines that draw in,
// direct labels at the line ends, crosshair + tooltip on hover.
const NS = "http://www.w3.org/2000/svg";
const W = 640, M = { l: 34, r: 74, t: 10, b: 24 };
const TICKS = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000];
const fmtF = (f) => (f >= 1000 ? `${+(f / 1000).toFixed(f >= 10000 ? 0 : 1)} kHz` : `${Math.round(f)} Hz`);
const el = (tag, attrs = {}, parent) => {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
};

export function makeChart(host, { f, fmin = 20, fmax = 20000, ymin = -40, ymax = 10, step = 10, height = 250, title = "", unit = "dB" }) {
  const H = height;
  const iw = W - M.l - M.r, ih = H - M.t - M.b;
  const lo = Math.log(fmin), span = Math.log(fmax) - lo;
  const X = (v) => M.l + ((Math.log(v) - lo) / span) * iw;
  const Y = (v) => M.t + (1 - (Math.min(Math.max(v, ymin), ymax) - ymin) / (ymax - ymin)) * ih;
  const idx = f.map((v, i) => [v, i]).filter(([v]) => v >= fmin * 0.999 && v <= fmax * 1.001).map(([, i]) => i);

  host.classList.add("chart");
  host.innerHTML = `<div class="chart-head"><span class="chart-title"></span><span class="legend"></span></div><div class="tip"></div>`;
  host.querySelector(".chart-title").textContent = title;
  const legend = host.querySelector(".legend");
  const tip = host.querySelector(".tip");
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title }, host);
  const grid = el("g", {}, svg);
  for (let v = ymin; v <= ymax; v += step) {
    el("line", { x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v), class: v === 0 ? "gl zero" : "gl" }, grid);
    el("text", { x: M.l - 8, y: Y(v) + 3.5, "text-anchor": "end", class: "tick" }, grid).textContent = v > 0 ? `+${v}` : `${v}`;
  }
  for (const t of TICKS.filter((t) => t >= fmin && t <= fmax)) {
    el("line", { x1: X(t), x2: X(t), y1: M.t, y2: M.t + ih, class: "gl" }, grid);
    el("text", { x: X(t), y: H - 6, "text-anchor": "middle", class: "tick" }, grid).textContent = t >= 1000 ? `${t / 1000}k` : t;
  }
  const marksG = el("g", {}, svg);
  const lines = el("g", {}, svg);
  const labels = el("g", {}, svg);
  const cross = el("line", { y1: M.t, y2: M.t + ih, class: "cross" }, svg);
  const pts = el("g", {}, svg);
  const hit = el("rect", { x: M.l, y: M.t, width: iw, height: ih, class: "hit" }, svg);
  const empty = document.createElement("div");
  empty.className = "empty";
  host.appendChild(empty);

  let current = [];
  const path = (db) => idx.map((i, k) => `${k ? "L" : "M"}${X(f[i]).toFixed(1)},${Y(db[i]).toFixed(1)}`).join("");

  function set(series, { draw = true, emptyText = "" } = {}) {
    current = series;
    lines.textContent = labels.textContent = pts.textContent = "";
    empty.textContent = series.length ? "" : emptyText;
    legend.innerHTML = "";
    const named = series.filter((s) => !s.ghost);
    if (named.length > 1) {
      for (const s of named) {
        const sp = document.createElement("span");
        sp.innerHTML = `<i class="${s.dash ? "dash" : ""}" style="--c:${s.color}"></i>`;
        sp.append(s.name);
        legend.appendChild(sp);
      }
    }
    const ends = [];
    for (const s of series) {
      const p = el("path", { d: path(s.db), class: `line${s.ghost ? " ghost" : ""}${s.dash ? " dash" : ""}`, stroke: s.color }, lines);
      s.el = p;
      if (draw && !s.ghost && !s.dash) {
        const len = p.getTotalLength();
        p.style.strokeDasharray = `${len} ${len}`;
        p.style.strokeDashoffset = len;
        p.getBoundingClientRect();
        p.style.transition = "stroke-dashoffset 1.1s cubic-bezier(.23,1,.32,1)";
        p.style.strokeDashoffset = 0;
        p.addEventListener("transitionend", () => { p.style.strokeDasharray = ""; p.style.transition = ""; }, { once: true });
      }
      if (!s.ghost && named.length <= 4) {
        const last = idx[idx.length - 1];
        ends.push({ s, y: Y(s.db[last]) });
      }
      if (!s.ghost) el("circle", { r: 4, fill: s.color, class: "pt" }, pts);
    }
    // direct labels, nudged apart
    ends.sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 13);
    for (let i = ends.length - 1; i >= 0; i--) ends[i].y = Math.min(ends[i].y, M.t + ih - 4 - (ends.length - 1 - i) * 13);
    for (const e of ends) el("text", { x: W - M.r + 8, y: e.y + 3.5, class: "dl" }, labels).textContent = e.s.name;
  }

  // marks: [{f, label, kind: "fixed" | "left"}], a hairline and a small label at the top
  function marks(list) {
    marksG.textContent = "";
    let lastX = -1e9, lastW = 0, row = 0;
    for (const m of [...list].sort((a, b) => a.f - b.f)) {
      if (m.f < fmin || m.f > fmax) continue;
      const x = X(m.f), w = m.label.length * 5.8;   // 10.5px labels, centred on the line
      row = x - lastX < (w + lastW) / 2 + 8 ? 1 - row : 0;
      lastX = x; lastW = w;
      const y = M.t + 11 + row * 13;
      el("line", { x1: x, x2: x, y1: y + 4, y2: M.t + ih, class: `mark ${m.kind}` }, marksG);
      el("text", { x, y, "text-anchor": "middle", class: `mlabel ${m.kind}` }, marksG).textContent = m.label;
    }
  }

  function morph(s, from, to, ms = 1400, ease = (t) => 1 - Math.pow(1 - t, 4)) {
    const t0 = performance.now();
    return new Promise((done) => {
      const frame = (now) => {
        const t = Math.min(1, (now - t0) / ms), k = ease(t);
        const db = to.map((v, i) => from[i] + (v - from[i]) * k);
        s.db = db;
        s.el.setAttribute("d", path(db));
        if (t < 1) requestAnimationFrame(frame); else done();
      };
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) { s.db = to; s.el.setAttribute("d", path(to)); done(); }
      else requestAnimationFrame(frame);
    });
  }

  function hover(ev) {
    const shown = current.filter((s) => !s.ghost);
    if (!shown.length) return;
    const r = svg.getBoundingClientRect();
    const x = ((ev.clientX - r.left) / r.width) * W;
    const fx = Math.exp(lo + ((x - M.l) / iw) * span);
    let best = idx[0];
    for (const i of idx) if (Math.abs(Math.log(f[i] / fx)) < Math.abs(Math.log(f[best] / fx))) best = i;
    const cx = X(f[best]);
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx);
    [...pts.children].forEach((c, k) => { c.setAttribute("cx", cx); c.setAttribute("cy", Y(shown[k].db[best])); });
    tip.innerHTML = `<b>${fmtF(f[best])}</b>` + shown.map((s) => `<div><span>${s.name}</span><span>${s.db[best] > 0 ? "+" : ""}${s.db[best].toFixed(1)} ${unit}</span></div>`).join("");
    const px = (cx / W) * r.width, hr = host.getBoundingClientRect();
    const left = px + 14 + tip.offsetWidth > r.width ? px - tip.offsetWidth - 14 : px + 14;
    tip.style.transform = `translate(${left + (r.left - hr.left)}px, ${r.top - hr.top + 8}px)`;
    host.classList.add("hover");
  }
  hit.addEventListener("pointermove", hover);
  hit.addEventListener("pointerleave", () => host.classList.remove("hover"));
  return { set, morph, marks, get series() { return current; } };
}
