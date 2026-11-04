// Where the mic goes: one drawing per kind of placement. The scene stays
// put between placements of the same kind and the mic glides to its spot.
const SIZE = { tweeter: 15, mid: 34, woofer: 52, full: 44, sub: 70 };

function mic(id = "mic") {
  return `<g class="mic" id="${id}"><circle class="halo" r="12"/><circle class="body" r="6.5"/><circle r="2.4" fill="var(--bg)"/></g>`;
}

/** Driver centres for a speaker drawn front-on in a box (x, top, w, h). */
function drivers(roles, x, top, w, h) {
  const list = [...roles].reverse();               // top of the box first
  const total = list.reduce((a, r) => a + SIZE[r] * 2, 0);
  const gap = (h - total) / (list.length + 1);
  let y = top + gap;
  return list.map((r) => { const d = { role: r, x: x + w / 2, y: y + SIZE[r], r: SIZE[r] }; y += SIZE[r] * 2 + gap; return d; });
}

function cone(d, hot) {
  const inner = Math.max(5, d.r * 0.32);
  return `<g data-role="${d.role}"><circle class="${hot ? "target" : "soft"}" cx="${d.x}" cy="${d.y}" r="${d.r}"/>
    <circle class="ink" cx="${d.x}" cy="${d.y}" r="${d.r}"/><circle class="ink" cx="${d.x}" cy="${d.y}" r="${inner}" stroke-opacity=".6"/></g>`;
}

export function near(ev, layout) {
  const roles = (layout?.speakers?.[ev.speaker]) || (ev.role === "sub" ? ["sub"] : [ev.role === "full" ? "full" : "woofer", "tweeter"]);
  const sub = ev.role === "sub" || ev.speaker === "sub";
  const bw = sub ? 210 : 170, bh = sub ? 210 : 290;
  const bx = 200 - bw / 2, by = 165 - bh / 2;
  const ds = drivers(sub ? ["sub"] : roles, bx, by, bw, bh);
  const t = ds.find((d) => d.role === (sub ? "sub" : ev.role)) || ds[ds.length - 1];
  // side view: the mic (a long stick) almost touching the same driver
  const sx = 468, sw = 64;
  const ty = t.y;
  return `<svg class="ill" viewBox="0 0 560 330" aria-hidden="true">
    <text class="label" x="${bx + bw / 2}" y="${by - 0}" dy="-10" text-anchor="middle">Front</text>
    <rect class="soft" x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="16"/>
    <rect class="ink" x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="16"/>
    ${ds.map((d) => cone(d, d === t)).join("")}
    <g transform="translate(${t.x} ${t.y})">${mic("mic-front")}</g>
    <text class="label" x="${sx + sw / 2}" y="${by}" dy="-10" text-anchor="middle">Side</text>
    <rect class="soft" x="${sx}" y="${by}" width="${sw}" height="${bh}" rx="10"/>
    <rect class="ink" x="${sx}" y="${by}" width="${sw}" height="${bh}" rx="10"/>
    <path class="ink" d="M${sx} ${ty - t.r} q -10 ${t.r} 0 ${t.r * 2}" stroke="var(--accent)" stroke-width="2.2"/>
    <g class="stick"><rect x="${sx - 118}" y="${ty - 5}" width="102" height="10" rx="5" fill="var(--strong)"/>
      <rect x="${sx - 22}" y="${ty - 6}" width="12" height="12" rx="3" fill="var(--strong)"/></g>
    <path class="ink" d="M${sx - 10} ${ty + 16} v8 M${sx} ${ty + 16} v8 M${sx - 10} ${ty + 20} h10" stroke-width="1.2"/>
    <text class="label strong" x="${sx - 5}" y="${ty + 40}" text-anchor="middle">1 cm</text>
  </svg>`;
}

// 1 m lab: from above (left/right) and from the side (up/down)
const DIR = { "0": [0, 0], V10: [0, 1], "V-10": [0, -1], H15: [15, 0], "H-15": [-15, 0], H30: [30, 0], "H-30": [-30, 0] };
const TOP = { cx: 170, cy: 62, R: 190 };
const SIDE = { x: 424, y: 170, R: 84 };
// angles drawn 1.8x wider than real so the spots read apart; + is the speaker's left (your right as you face it)
function topPos(h) { const a = (1.8 * h * Math.PI) / 180; return [TOP.cx + TOP.R * Math.sin(a), TOP.cy + TOP.R * Math.cos(a)]; }
function sidePos(v) { return [SIDE.x + SIDE.R, SIDE.y - v * 38]; }

export function lab(ev, layout) {
  const spots = Object.entries(DIR).filter(([, [h, v]]) => v === 0);
  const arc = [-34, 34].map((h) => topPos(h));
  return `<svg class="ill" viewBox="0 0 560 330" aria-hidden="true">
    <text class="label" x="${TOP.cx}" y="18" text-anchor="middle">From above</text>
    <path class="faint" d="M${arc[0][0]} ${arc[0][1]} A ${TOP.R} ${TOP.R} 0 0 0 ${arc[1][0]} ${arc[1][1]}"/>
    <line class="faint" x1="${TOP.cx}" y1="${TOP.cy}" x2="${TOP.cx}" y2="${TOP.cy + TOP.R}"/>
    <rect class="soft" x="${TOP.cx - 52}" y="${TOP.cy - 26}" width="104" height="26" rx="6"/>
    <rect class="ink" x="${TOP.cx - 52}" y="${TOP.cy - 26}" width="104" height="26" rx="6"/>
    <path class="ink" d="M${TOP.cx - 30} ${TOP.cy} h60" stroke="var(--accent)" stroke-width="2.4"/>
    <g class="waves" style="--wy:16px">${[0, 1, 2].map((i) => `<path d="M${TOP.cx - 26 + i * 0} ${TOP.cy + 12 + i * 12} q 26 ${10 + i * 3} 52 0"/>`).join("")}</g>
    ${spots.map(([k, [h]]) => { const [x, y] = topPos(h); return `<circle class="spot" cx="${x}" cy="${y}" r="5" data-k="${k}"/>`; }).join("")}
    <text class="label" x="${TOP.cx + 8}" y="${TOP.cy + TOP.R * 0.5}">1 m</text>
    <text class="label" x="${topPos(-30)[0]}" y="${topPos(-30)[1] + 32}" text-anchor="middle">speaker's right</text>
    <text class="label" x="${topPos(30)[0]}" y="${topPos(30)[1] + 32}" text-anchor="middle">speaker's left</text>
    <g id="mic-top" class="mic" style="transform: translate(${topPos(0)[0]}px, ${topPos(0)[1]}px)">${mic().replace('class="mic" id="mic"', "")}</g>

    <text class="label" x="${SIDE.x + 30}" y="18" text-anchor="middle">From the side</text>
    <rect class="soft" x="${SIDE.x - 40}" y="${SIDE.y - 100}" width="40" height="200" rx="7"/>
    <rect class="ink" x="${SIDE.x - 40}" y="${SIDE.y - 100}" width="40" height="200" rx="7"/>
    <line class="faint" x1="${SIDE.x}" y1="${SIDE.y}" x2="${SIDE.x + SIDE.R}" y2="${SIDE.y}"/>
    ${[1, 0, -1].map((v) => { const [x, y] = sidePos(v); return `<circle class="spot" cx="${x}" cy="${y}" r="5"/>`; }).join("")}
    <text class="label" x="${SIDE.x + SIDE.R + 13}" y="${sidePos(1)[1] + 4}">+18 cm</text>
    <text class="label" x="${SIDE.x + SIDE.R + 13}" y="${sidePos(-1)[1] + 4}">−18 cm</text>
    <text class="label" x="${SIDE.x + SIDE.R / 2}" y="${SIDE.y + 18}" text-anchor="middle">1 m</text>
    <g id="mic-side" class="mic" style="transform: translate(${sidePos(0)[0]}px, ${sidePos(0)[1]}px)">${mic().replace('class="mic" id="mic"', "")}</g>
  </svg>`;
}

export function poseLab(root, key) {
  const [h, v] = DIR[key.split(":")[1]] || [0, 0];
  const [tx, ty] = topPos(h), [sx, sy] = sidePos(v);
  const top = root.querySelector("#mic-top"), side = root.querySelector("#mic-side");
  if (top) top.style.transform = `translate(${tx}px, ${ty}px)`;
  if (side) side.style.transform = `translate(${sx}px, ${sy}px)`;
}

// seat: from above, your head, 5 spots 15 cm apart
const SEAT = { x: 280, y: 200, d: 62 };
const SPOTS = [[0, 0], [-1, 0], [1, 0], [0, -1], [0, 1]];      // centre, left, right, forward, back
const seatPos = (k) => [SEAT.x + SPOTS[k][0] * SEAT.d, SEAT.y + SPOTS[k][1] * SEAT.d];

export function seat(ev, layout) {
  const spk = Object.keys(layout?.speakers || { L: 1, R: 1 }).filter((k) => k !== "sub");
  const xs = spk.length > 1 ? [160, 400] : [280];
  const hasSub = layout?.speakers?.sub;
  return `<svg class="ill" viewBox="0 0 560 330" aria-hidden="true">
    ${xs.map((x) => `<rect class="soft" x="${x - 34}" y="22" width="68" height="34" rx="7"/><rect class="ink" x="${x - 34}" y="22" width="68" height="34" rx="7"/>
      <path class="ink" d="M${x - 20} 56 h40" stroke="var(--accent)" stroke-width="2.4"/>
      <g class="waves" style="--wx:${(SEAT.x - x) * 0.08}px;--wy:14px">${[0, 1, 2].map((i) => `<path d="M${x - 18} ${70 + i * 12} q 18 ${8 + i * 2} 36 0"/>`).join("")}</g>`).join("")}
    ${hasSub ? `<rect class="soft" x="470" y="70" width="52" height="52" rx="8"/><rect class="ink" x="470" y="70" width="52" height="52" rx="8"/><text class="label" x="496" y="140" text-anchor="middle">sub</text>` : ""}
    <path class="ink" d="M${SEAT.x - 118} ${SEAT.y - 26} v84 q0 14 14 14 h208 q14 0 14 -14 v-84" stroke-opacity=".3"/>
    <path class="ink" d="M${SEAT.x - 96} ${SEAT.y + 52} h192" stroke-opacity=".3"/>
    <ellipse class="soft" cx="${SEAT.x}" cy="${SEAT.y + 4}" rx="26" ry="30"/>
    <ellipse class="ink" cx="${SEAT.x}" cy="${SEAT.y + 4}" rx="26" ry="30" stroke-opacity=".5"/>
    <path class="ink" d="M${SEAT.x - 6} ${SEAT.y - 25} l6 -8 l6 8" stroke-opacity=".5"/>
    ${SPOTS.map((_, k) => { const [x, y] = seatPos(k); return `<circle class="spot" cx="${x}" cy="${y}" r="5"/>`; }).join("")}
    <text class="label" x="${(seatPos(1)[0] + SEAT.x) / 2 - 8}" y="${SEAT.y - 8}" text-anchor="middle">15 cm</text>
    <text class="label" x="${SEAT.x}" y="${SEAT.y + 104}" text-anchor="middle">Your seat from above. Mic at ear height, pointing up.</text>
    <g id="mic-seat" class="mic" style="transform: translate(${SEAT.x}px, ${SEAT.y}px)">${mic().replace('class="mic" id="mic"', "")}</g>
  </svg>`;
}

export function poseSeat(root, key) {
  const k = +key.split(":")[1] || 0;
  const m = root.querySelector("#mic-seat");
  const [x, y] = seatPos(k);
  if (m) m.style.transform = `translate(${x}px, ${y}px)`;
}

// welcome: a speaker, and its response settling from bumpy to flat
export function hero() {
  const bumpy = "M40 150 C 90 92, 120 212, 170 140 S 250 70, 300 160 S 380 214, 420 132 S 490 120, 520 150";
  const flat = "M40 150 C 90 150, 120 150, 170 150 S 250 150, 300 150 S 380 150, 420 150 S 490 150, 520 150";
  return `<svg class="ill" viewBox="0 0 560 330" aria-hidden="true">
    <g transform="translate(0 6)">
      <line class="faint" x1="40" y1="150" x2="520" y2="150" style="stroke-dasharray:2 6"/>
      <path d="${bumpy}" fill="none" stroke="var(--before)" stroke-width="1.6" stroke-linecap="round" opacity=".7"/>
      <path fill="none" stroke="var(--accent)" stroke-width="2.6" stroke-linecap="round" d="${bumpy}">
        <animate attributeName="d" dur="6s" repeatCount="indefinite" calcMode="spline" keyTimes="0;.42;.75;1" keySplines=".23 1 .32 1;0 0 1 1;.6 0 .4 1" values="${bumpy};${flat};${flat};${bumpy}"/>
      </path>
      <text class="label" x="40" y="250">20 Hz</text><text class="label" x="520" y="250" text-anchor="end">20 kHz</text>
      <text class="label" x="280" y="250" text-anchor="middle">Your speaker, before and after</text>
    </g>
  </svg>`;
}

export function listen(layout) {
  const spk = Object.keys(layout?.speakers || { main: 1 }).filter((k) => k !== "sub");
  const xs = spk.length > 1 ? [190, 370] : [280];
  return `<svg class="ill" viewBox="0 0 560 330" aria-hidden="true">
    ${xs.map((x, i) => `<rect class="soft" x="${x - 50}" y="70" width="100" height="170" rx="14"/><rect class="ink" x="${x - 50}" y="70" width="100" height="170" rx="14"/>
      <circle class="ink" cx="${x}" cy="110" r="12"/><circle class="target" cx="${x}" cy="180" r="34"/><circle class="ink" cx="${x}" cy="180" r="34"/>
      <g class="waves" style="--wx:${i ? 16 : -16}px;--wy:0px">${[0, 1, 2].map((k) => `<path d="M${i ? x + 66 + k * 14 : x - 66 - k * 14} 140 q ${i ? 12 : -12} 40 0 80"/>`).join("")}</g>`).join("")}
  </svg>`;
}

// finding the wiring: the mic 1 m in front of one speaker, or between two
export function setup() {
  const box = (x, y) => `<rect class="soft" x="${x - 34}" y="${y}" width="68" height="34" rx="7"/><rect class="ink" x="${x - 34}" y="${y}" width="68" height="34" rx="7"/><path class="ink" d="M${x - 20} ${y + 34} h40" stroke="var(--accent)" stroke-width="2.4"/>`;
  const waves = (x, y, dx) => `<g class="waves">${[0, 1, 2].map((i) => `<path d="M${x - 16 + dx * i * 3} ${y + 46 + i * 12} q 16 ${7 + i * 2} 32 0"/>`).join("")}</g>`;
  const m = (id, x, y) => `<g class="mic" style="transform: translate(${x}px, ${y}px)">${mic(id).replace(`class="mic" id="${id}"`, "")}</g>`;
  return `<svg class="ill" viewBox="0 0 560 330" aria-hidden="true">
    <g>${box(140, 50)}${waves(140, 50, 0)}
      <line class="faint" x1="140" y1="84" x2="140" y2="206"/>
      <text class="label" x="152" y="150">1 m</text>
      ${m("mic-a", 140, 214)}
      <text class="label strong" x="140" y="262" text-anchor="middle">One speaker</text>
      <text class="label" x="140" y="280" text-anchor="middle">Mic in front, pointing at it</text></g>
    <line class="faint" x1="280" y1="40" x2="280" y2="290" style="stroke-dasharray:1 6"/>
    <g>${box(360, 50)}${box(480, 50)}${waves(360, 50, 1)}${waves(480, 50, -1)}
      <path class="faint" d="M360 84 L420 206 M480 84 L420 206"/>
      <text class="label" x="432" y="150">1 m</text>
      ${m("mic-b", 420, 214)}
      <text class="label strong" x="420" y="262" text-anchor="middle">Two speakers</text>
      <text class="label" x="420" y="280" text-anchor="middle">Mic in the middle, 1 m out</text></g>
  </svg>`;
}

// what Dialed found: each board output, numbered on the driver it drives
const SPK_LABEL = { main: "Speaker", L: "Left", R: "Right", C: "Centre", sub: "Subwoofer" };
export function wiring(outputs) {
  const k = 0.55, mid = 118;
  let H = 0;
  const groups = [...new Set(outputs.map((o) => o.speaker))].map((s) => ({ s, outs: outputs.filter((o) => o.speaker === s) }));
  const span = 290, x0 = 250;
  const pins = outputs.map((o, i) => ({ ...o, y: mid + (i - (outputs.length - 1) / 2) * 40 }));
  const boxes = groups.map((g, j) => {
    const cx = x0 + (j + 0.5) * (span / groups.length);
    const rs = g.outs.map((o) => SIZE[o.role] * k);
    const w = 2 * Math.max(...rs) + 22, h = rs.reduce((a, r) => a + 2 * r, 0) + (rs.length + 1) * 12;
    const top = mid - h / 2;
    H = Math.max(H, top + h + 34);
    let y = top + 12;
    const cones = [...g.outs].reverse().map((o) => {     // tweeter on top
      const r = SIZE[o.role] * k, cy = y + r;
      y += 2 * r + 12;
      const bx = cx + r * 0.72 + 4, by = cy - r * 0.72 - 2;
      return `<circle class="soft" cx="${cx}" cy="${cy}" r="${r}"/><circle class="ink" cx="${cx}" cy="${cy}" r="${r}"/>
        <circle class="badge" cx="${bx}" cy="${by}" r="8"/><text class="badge-n" x="${bx}" y="${by + 3.5}" text-anchor="middle">${o.n}</text>`;
    }).join("");
    return `<rect class="soft" x="${cx - w / 2}" y="${top}" width="${w}" height="${h}" rx="9"/><rect class="ink" x="${cx - w / 2}" y="${top}" width="${w}" height="${h}" rx="9"/>${cones}
      <text class="label strong" x="${cx}" y="${top + h + 20}" text-anchor="middle">${SPK_LABEL[g.s] || g.s}</text>`;
  }).join("");
  const side = { L: "Left", R: "Right", C: "Centre" };
  const pinName = (p) => { const r = { full: "driver", sub: "Sub" }[p.role] || p.role; const w = side[p.speaker] ? `${side[p.speaker]} ${r}` : r; return w[0].toUpperCase() + w.slice(1); };
  const top = pins[0].y - 24, bot = pins[pins.length - 1].y + 24;
  H = Math.max(H, bot + 12);
  const y0 = top - 26;   // room for the board label
  return `<svg class="ill wiring" viewBox="0 ${y0} 560 ${H - y0}" aria-hidden="true">
    <rect class="soft" x="30" y="${top}" width="136" height="${bot - top}" rx="9"/><rect class="ink" x="30" y="${top}" width="136" height="${bot - top}" rx="9"/>
    <text class="label" x="98" y="${top - 10}" text-anchor="middle">Speaker board</text>
    ${boxes}
    ${pins.map((p) => `<circle class="badge" cx="52" cy="${p.y}" r="8"/><text class="badge-n" x="52" y="${p.y + 3.5}" text-anchor="middle">${p.n}</text>
      <text class="label strong" x="68" y="${p.y + 4}">${pinName(p)}</text>`).join("")}
  </svg>`;
}
