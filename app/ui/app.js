// Dialed wizard. The core (dialed/ui.py) drives; this file shows each
// step, sends the user's single action back, and never answers a
// save/install question on its own.
import { makeChart } from "./chart.js";
import * as ill from "./ill.js";

/* ---------- transport: Tauri shell, or the dev bridge in a browser ---------- */
const transport = (() => {
  const T = window.__TAURI__;
  if (T) {
    return {
      start: (demo) => T.core.invoke("start", { demo }),
      send: (message) => T.core.invoke("send", { message }),
      stop: () => T.core.invoke("stop"),
      openReport: (path) => T.core.invoke("open_report", { path }),
      on: (name, cb) => T.event.listen(name, (e) => cb(e.payload)),
    };
  }
  const post = (p, b) => fetch(p, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(b || {}) }).then((r) => r.json());
  const es = new EventSource("/events");
  return {
    start: (demo) => post("/start", { demo }),
    send: (message) => post("/send", { message }),
    stop: () => post("/stop"),
    openReport: (path) => post("/open_report", { path }),
    on: (name, cb) => es.addEventListener(name, (e) => cb(JSON.parse(e.data))),
  };
})();

/* ---------- state ---------- */
const DEMOS = [["Single", "pria 5 (real template)"], ["Single + sub", "2-way + sub"], ["Pair", "2-way stereo"], ["Pair + sub", "2.1"]];
let demoLayout = new URLSearchParams(location.search).get("demo") || DEMOS[0][1]; // ?demo= picks any sim layout
const S = { mode: null, run: 0, f: [], layout: null, place: null, phase: null, notes: [], log: [], finished: false, confirm: null, history: [], result: null, measuring: 0 };
const stage = document.getElementById("stage");
const $ = (sel, root = document) => root.querySelector(sel);
const h = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];
const ROLE_COLOR = { woofer: 0, full: 0, sub: 0, tweeter: 1, mid: 2 };

/* ---------- screens: one at a time, never cut too fast ---------- */
let current = null, minUntil = 0, queue = Promise.resolve();
function show(build, { dwell = 0 } = {}) {
  queue = queue.then(async () => {
    const wait = minUntil - performance.now();
    if (wait > 0) await sleep(wait);
    const next = build();
    if (current) {
      current.classList.add("leaving");
      await sleep(220);
      current.remove();
    }
    stage.appendChild(next);
    current = next;
    minUntil = performance.now() + dwell;
    const focus = next.querySelector("[data-autofocus]");
    if (focus) focus.focus({ preventScroll: true });
  });
  return queue;
}
const later = (fn) => { queue = queue.then(fn); return queue; };

function rail(phase, frac = 1) {
  const order = ["connect", "speaker", "room", "listen"];
  const at = order.indexOf(phase);
  document.querySelectorAll("#rail li").forEach((li, i) => {
    li.classList.toggle("on", i === at);
    li.classList.toggle("done", i < at);
    li.style.setProperty("--p", i < at ? 1 : i === at ? frac : 0);
    if (i === at) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
  });
}

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.hidden = true), 3200);
}

function sheen(root) {
  root.querySelectorAll(".glass.lit").forEach((g) => g.addEventListener("pointermove", (e) => {
    const r = g.getBoundingClientRect();
    g.style.setProperty("--mx", `${e.clientX - r.left}px`);
    g.style.setProperty("--my", `${e.clientY - r.top}px`);
  }));
  return root;
}

const CHECK = `<svg viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

/* ---------- welcome ---------- */
function welcome() {
  rail(null);
  $("#stop").hidden = true;
  $("#demo-badge").hidden = true;
  return show(() => {
    const el = sheen(h(`<section class="screen" data-screen="welcome">
      <div class="copy">
        <h1 class="hero">Tune your speaker.</h1>
        <p class="lead">Plug in, put the mic where it shows you, listen. Two stages, about 15 minutes:</p>
        <ol class="stages">
          <li><b>${STAGE.speaker.name}</b><span>${STAGE.speaker.where}. ${STAGE.speaker.what()}</span></li>
          <li><b>${STAGE.room.name}</b><span>${STAGE.room.where}. Gentle fixes for the room's bass, nothing more.</span></li>
        </ol>
        <div class="actions">
          <button class="btn primary" data-autofocus id="go"><span>Start</span></button>
          <button class="link" id="demo">Try the demo, no hardware needed</button>
        </div>
        <div class="demo-pick"><span>Demo speaker</span><div class="seg" role="group" aria-label="Demo speaker">${DEMOS.map(([label, key]) => `<button aria-pressed="${key === demoLayout}" data-k="${key}">${label}</button>`).join("")}</div></div>
        <p class="quiet">Nothing is saved until you say so.</p>
      </div>
      <div class="visual glass lit">${ill.hero()}</div>
    </section>`));
    $("#go", el).onclick = () => begin(null);
    $("#demo", el).onclick = () => begin(demoLayout);
    el.querySelectorAll(".demo-pick button").forEach((b) => (b.onclick = () => {
      demoLayout = b.dataset.k;
      el.querySelectorAll(".demo-pick button").forEach((x) => x.setAttribute("aria-pressed", x === b));
    }));
    return el;
  });
}

async function begin(demo) {
  Object.assign(S, { mode: demo ? "demo" : "hardware", notes: [], log: [], finished: false, confirm: null, history: [], place: null, result: null, layout: null, demo });
  $("#demo-badge").hidden = !demo;
  connectScreen([]);
  try {
    S.run = await transport.start(demo);
  } catch (e) {
    fail(String(e), null);
  }
  $("#stop").hidden = S.finished;
}

/* ---------- connect ---------- */
const PENDING = [
  { id: "kpx", label: "Speaker board" }, { id: "engine", label: "Speaker program" }, { id: "out", label: "Sound to the speaker" },
  { id: "mic", label: "Measurement mic" }, { id: "cal", label: "Mic calibration" },
];
let rescan = null;
function connectScreen(items, ready) {
  rail("connect", ready ? 1 : 0.4);
  const list = (items.length ? items : PENDING.map((p) => ({ ...p, wait: true })));
  const lis = list.map((it, i) => `<li class="${it.wait ? "wait" : it.ok ? "ok" : it.id === "engine" ? "wait" : "bad"}" style="--i:${i}">
      <span class="st">${it.wait || (!it.ok && it.id === "engine") ? "<i></i>" : it.ok ? CHECK : "<i></i>"}</span>
      <span class="name">${esc(it.label)}</span>
      <span class="detail">${esc(it.wait ? "Looking…" : it.detail)}</span>
      ${!it.ok && it.fix ? `<span class="fix">${esc(it.fix)}</span>` : ""}
    </li>`).join("");
  const missing = list.filter((i) => !i.wait && !i.ok && i.id !== "engine");
  const calOnly = missing.length === 1 && missing[0].id === "cal";
  const title = !items.length ? "Finding your gear." : ready ? "All connected." : "Plug everything in.";
  const lead = !items.length ? "Dialed looks for the speaker board, the mic and its calibration file by itself."
    : ready ? "Everything answers. Next, a few quiet test sounds."
    : "Dialed keeps looking while you do this. Nothing to click.";
  if (items.length) {
    later(() => {
      if (current?.dataset.screen !== "connect") return;
      $("h1", current).textContent = title;      // update in place: no screen change while scanning
      $(".lead", current).textContent = lead;
      $(".checks", current).innerHTML = lis;
      $(".actions", current).hidden = !calOnly;
    });
    return;
  }
  show(() => {
    const el = sheen(h(`<section class="screen" data-screen="connect">
      <div class="copy">
        <div class="eyebrow">Getting ready</div>
        <h1>${title}</h1>
        <p class="lead">${lead}</p>
        <div class="actions" ${calOnly ? "" : "hidden"}><button class="btn secondary" id="skipcal"><span>Continue without it</span></button></div>
      </div>
      <div class="visual glass lit"><ul class="checks">${lis}</ul></div>
    </section>`));
    $("#skipcal", el).onclick = () => transport.send({ type: "skip_cal" });
    return el;
  });
}

function onDetect(e) {
  clearTimeout(rescan);
  connectScreen(e.items, e.ready);
  if (e.ready) { later(() => sleep(1600)); return; }
  rescan = setTimeout(() => transport.send({ type: "retry" }).catch(() => {}), 2500);
}

function stopped() {
  if (S.finished) return;
  S.finished = true;
  S.confirm = null;
  clearTimeout(rescan);
  welcome().then(() => toast("Stopped. Start again to check the saved program."));
}

function restoreScreen(e) {
  clearTimeout(rescan);
  show(() => {
    const el = h(`<section class="screen single" data-screen="restore">
      <div class="copy">
        <h1>The update stopped partway.</h1>
        <p class="lead">The board holds part of the new program. Restore the backup only if this is the board you were updating.</p>
        <p class="quiet">${esc(e.text)}</p>
        <div class="actions">
          <button class="btn secondary" id="no" data-autofocus><span>Not now</span></button>
          <button class="btn primary" id="yes"><span>Restore backup</span></button>
        </div>
      </div>
    </section>`);
    $("#yes", el).onclick = () => answer("restore", true, $("#yes", el), "Restoring…");
    $("#no", el).onclick = () => answer("restore", false);
    return el;
  });
}

/* ---------- engine install ---------- */
function engineScreen(e) {
  rail("connect", 0.8);
  show(() => {
    const el = sheen(h(`<section class="screen" data-screen="engine">
      <div class="copy">
        <div class="eyebrow">One-time setup</div>
        <h1>${e.found ? `Found ${esc(e.found).replace(/(\d)-way/g, "$1\u2011way")}.` : "Give your speaker Dialed's engine."}</h1>
        <p class="lead">${esc(e.found ? e.text.replace(/^Dialed found [^.]*\.\s*/, "") : e.text)}</p>
        <div class="actions">
          <button class="btn secondary" id="no" data-autofocus><span>Not now</span></button>
          <button class="btn primary" id="yes" disabled><span>${e.found ? "Set it up" : "Install engine"}</span></button>
        </div>
        <p class="quiet" id="eq">Takes about a minute. Don't unplug anything.</p>
      </div>
      <div class="visual glass lit">
        ${e.outputs?.length ? `<div class="art">${ill.wiring(e.outputs)}</div>` : ""}
        <ul class="checks" id="esteps">
          <li class="wait" style="--i:0"><span class="st"><i></i></span><span class="name">Back up the current program</span><span class="detail">To this computer</span></li>
          <li class="wait" style="--i:1"><span class="st"><i></i></span><span class="name">Write the engine</span><span class="detail">Only the parts that differ</span></li>
          <li class="wait" style="--i:2"><span class="st"><i></i></span><span class="name">Check every byte</span><span class="detail">Read back and compared</span></li>
        </ul>
      </div>
    </section>`));
    $("#yes", el).onclick = () => answer("install", true, $("#yes", el), "Installing…");
    $("#no", el).onclick = () => answer("install", false);
    return el;
  }, { dwell: 600 });
}
function engineStep(i, detail) {
  const li = current?.querySelectorAll("#esteps li")[i];
  if (!li) return;
  li.className = "ok";
  li.querySelector(".st").innerHTML = CHECK;
  if (detail) li.querySelector(".detail").textContent = detail;
}

function answer(id, yes, btn, busyText) {
  if (!S.confirm || S.confirm.id !== id) return;
  S.confirm = null;
  if (btn) { btn.disabled = true; btn.classList.add("busy"); btn.querySelector("span").textContent = busyText; }
  current?.querySelectorAll(".actions .btn").forEach((b) => (b.disabled = true));
  transport.send({ type: "answer", id, yes });
}

/* ---------- the two stages ---------- */
const isPair = () => Object.keys(S.layout?.speakers || {}).filter((k) => k !== "sub").length > 1;
const spkWord = () => (isPair() ? "speakers" : "speaker");
const STAGE = {
  speaker: { n: 1, name: "Tune the speaker", where: "Mic close to and around the speaker",
    what: () => "Fixes the speaker itself: drivers, crossover, timing. Same result in any room." },
  room: { n: 2, name: "Fit it to your room", where: "Mic at your seat",
    what: () => {
      const sp = S.layout?.speakers || {};
      const pair = Object.keys(sp).filter((k) => k !== "sub").length > 1;
      const extra = [pair && "matches left and right", sp.sub && "blends in the sub"].filter(Boolean);
      return `Only gentle fixes: up to 3 filters for the room's bass boom, below 300 Hz${extra.length ? `, and ${extra.join(" and ")}` : ""}. The speaker itself isn't re-shaped.`;
    } },
};
const stageOf = (phase) => (phase === "seat" || phase === "seatcheck" ? "room" : "speaker");

/* ---------- placements ---------- */

function title(ev) {
  const [kind, t] = ev.key.split(":");
  const who = ev.speaker_name && S.layout && Object.keys(S.layout.speakers).filter((k) => k !== "sub").length > 1 ? ` of the ${ev.speaker_name}` : "";
  if (kind === "near") return { woofer: `Mic to the woofer${who}`, mid: `Mic to the midrange${who}`, full: who ? `Mic up close to the ${ev.speaker_name}` : "Mic up close to the driver", sub: "Mic to the subwoofer" }[t] || "Mic up close";
  if (ev.phase === "check") return "Back to the start";
  if (ev.phase === "seatcheck") return "Back to the centre";
  if (kind === "dir") return { "0": `Mic 1 m in front${who}`, V10: "Raise it 18 cm", "V-10": "Now 18 cm below the start", H15: "26 cm to the side", "H-15": "26 cm to the other side", H30: "50 cm to the side", "H-30": "50 cm to the other side" }[t];
  return ["Mic at your seat", "15 cm to the left", "15 cm to the right", "15 cm forward", "15 cm back"][+t] || "Your seat";
}
function phaseCounts() {
  const tot = S.layout?.total || 16;
  const sp = S.layout?.speakers || {};
  const mains = Object.keys(sp).filter((k) => k !== "sub");
  const near = mains.length ? 1 + (sp[mains[0]] || []).slice(1).filter((r) => r !== "tweeter").length + (sp.sub ? 1 : 0) : 1;
  return { near, seat: 6, lab: tot - near - 6 };
}
function railFor(ev) {
  const c = phaseCounts();
  const r = stageOf(ev.phase);
  const [before, n] = r === "speaker" ? [0, c.near + c.lab] : [c.near + c.lab, c.seat];
  rail(r, Math.max(0.08, (ev.index - 1 - before) / n));
}

function chartSeries(ev) {
  const ghosts = S.history.slice(-6).flatMap((set) => set.map((s) => ({ ...s, ghost: true })));
  const byRole = ev.series.every((s) => s.role in ROLE_COLOR) && new Set(ev.series.map((s) => ROLE_COLOR[s.role])).size === ev.series.length;
  return ghosts.concat(ev.series.map((s, i) => ({ name: s.name, db: s.db, color: COLORS[byRole ? ROLE_COLOR[s.role] : i % 4] })));
}

function setupScreen(ev) {
  show(() => {
    rail("connect", 0.7);
    const el = sheen(h(`<section class="screen" data-scene="setup">
      <div class="copy">
        <div class="eyebrow">Getting ready<span class="sep"></span><span class="count">Your wiring</span></div>
        <h1>Mic 1 m in front</h1>
        <p class="lead">Point it at the speaker. With two speakers, put it in the middle between them.</p>
        <p class="stage-note">A quiet sound on each output, deep bass filtered out, tells Dialed how your speaker is wired.</p>
        <div class="actions"><button class="btn primary" id="go" data-autofocus><span class="fill"></span><span class="lbl">Listen</span><kbd>↵</kbd></button></div>
        <div class="status" aria-live="polite"></div>
      </div>
      <div class="visual glass lit"><div class="art">${ill.setup()}</div></div>
    </section>`));
    return el;
  });
}

function placeScreen(ev) {
  S.place = ev;
  if (ev.phase === "setup") return setupScreen(ev);
  const kind = ev.kind;
  const sameScene = current?.dataset.scene === kind && kind !== "near";
  const st = STAGE[stageOf(ev.phase)];
  const eyebrow = `Stage ${st.n} · ${st.name}<span class="sep"></span><span class="count">${ev.index} of ${ev.total}</span>`;
  if (sameScene) {        // keep the drawing, let the mic glide
    later(() => {
      const el = current;
      railFor(ev);
      el.classList.remove("measuring");
      $(".eyebrow", el).innerHTML = eyebrow;
      const t = $("h1", el), l = $(".lead", el);
      t.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 420, easing: "cubic-bezier(.23,1,.32,1)" });
      t.textContent = title(ev);
      l.textContent = ev.text + ".";
      $(".stage-note", el).textContent = st.what();
      resetButton(el);
      status(el, "");
      if (kind === "dir") ill.poseLab(el, ev.key); else ill.poseSeat(el, ev.key);
      if (ev.phase === "seatcheck" || ev.phase === "check" || ev.speaker !== S.lastSpeaker) S.history = [];
      S.lastSpeaker = ev.speaker;
      $("#go", el).focus({ preventScroll: true });
    });
    return;
  }
  S.history = [];
  S.lastSpeaker = ev.speaker;
  show(() => {
    railFor(ev);
    const art = kind === "near" ? ill.near(ev, S.layout) : kind === "dir" ? ill.lab(ev, S.layout) : ill.seat(ev, S.layout);
    const el = sheen(h(`<section class="screen" data-scene="${kind}">
      <div class="copy">
        <div class="eyebrow">${eyebrow}</div>
        <h1>${esc(title(ev))}</h1>
        <p class="lead">${esc(ev.text)}.</p>
        <p class="stage-note">${esc(st.what())}</p>
        <div class="actions"><button class="btn primary" id="go" data-autofocus><span class="fill"></span><span class="lbl">Measure</span><kbd>↵</kbd></button></div>
        <div class="status" aria-live="polite"></div>
      </div>
      <div class="visual glass lit">
        <div class="art">${art}</div>
        <div class="live"></div>
      </div>
    </section>`));
    const fmin = kind === "seat" ? 20 : 20, ymin = -40;
    el.chart = makeChart($(".live", el), { f: S.f, fmin, fmax: 20000, ymin, ymax: 10, height: 190, title: kind === "seat" ? "What the mic hears at your seat" : "What the mic hears" });
    el.chart.set([], { emptyText: "The response appears here as each measurement lands." });
    if (kind === "dir") ill.poseLab(el, ev.key);
    if (kind === "seat") ill.poseSeat(el, ev.key);
    return el;
  });
}

function resetButton(el) {
  const b = $("#go", el);
  if (!b) return;
  b.disabled = false;
  b.classList.remove("busy");
  b.style.setProperty("--f", 0);
  $(".lbl", b).textContent = "Measure";
  b.querySelector("kbd")?.removeAttribute("hidden");
}

function status(el, text, okay = false) {
  const s = $(".status", el);
  if (!s) return;
  s.className = `status${okay ? " okay" : ""}`;
  s.innerHTML = text ? `<span class="dot"></span><span>${esc(text)}</span>` : "";
}

function measure() {
  const el = current;
  if (!S.place || !el || $("#go", el)?.disabled) return;
  const b = $("#go", el);
  b.disabled = true;
  b.classList.add("busy");
  b.querySelector("kbd")?.setAttribute("hidden", "");
  $(".lbl", b).textContent = "Measuring…";
  el.classList.add("measuring");
  const first = S.place.index === 1;
  status(el, S.place.phase === "setup" ? "Quiet test sounds, one output at a time."
    : first ? "Safety check first: quiet test tones with the deep bass filtered out." : "Playing test sweeps. Keep the room quiet.");
  S.place = null;
  S.measuring = 0;
  transport.send({ type: "ready" });
}

let fillTimer = null;
function onMeasuring(e) {
  const el = current;
  const b = el && $("#go", el);
  if (!b || !b.disabled) return;
  S.measuring += 1;
  if (S.measuring > 3) $(".lbl", b).textContent = "Short bursts…";
  b.style.transition = "none";
  b.style.setProperty("--f", 0);
  b.getBoundingClientRect();
  b.querySelector(".fill").style.transition = `transform ${Math.max(0.5, e.seconds)}s linear`;
  b.style.setProperty("--f", 1);
  clearTimeout(fillTimer);
}

function onCurves(e) {
  later(() => {
    const el = current;
    if (!el?.chart) return;
    const series = chartSeries(e);
    el.chart.set(series);
    if (e.phase !== "safety") S.history.push(e.series.map((s, i) => ({ ...s, color: series[series.length - e.series.length + i].color })));
    if (e.phase === "safety") status(el, "Checking every driver is on the right output…");
    else if (e.phase === "check" || e.phase === "seatcheck") status(el, "Checking the result…");
    else status(el, "Got it.", true);
    const b = $("#go", el);
    if (e.phase !== "safety" && b?.disabled) $(".lbl", b).textContent = "Working…";   // measured; the core may think a while
  });
  if (e.phase !== "safety") later(() => sleep(900));   // let the line draw before moving on
}

/* ---------- log lines, in plain words ---------- */
const PLAIN = [
  [/^Listening for what's connected/, () => "Listening: a quiet sound on each output…"],
  [/^Found (.+)\.$/, (m) => `Found ${m[1]}.`],
  [/^The board is already set up/, () => "Already set up for this wiring."],
  [/^Wiring checked/, () => "Wiring checked. Every driver is on the right output."],
  [/^(.+?): (sealed|ported) box/, (m, t) => `${m[1]}: ${m[2]} box. ${t.split(", ")[1] || ""}`],
  [/^Finding how loud the (\w+)/, (m) => `Finding how loud the ${m[1]} can play cleanly. Short bursts, about a minute.`],
  [/^Clean limit/, () => "Clean limit found."],
  [/^Test level/, () => "Sound level set."],
  [/^Reflection-free window/, () => "Measured. Designing the crossover and EQ…"],
  [/crossover none/, () => "Speaker designed."],
  [/crossover ([\d, ]+) Hz/, (m) => `Crossover set at ${m[1].split(", ").map((x) => Number(x).toLocaleString()).join(" and ")} Hz.`],
  [/^Check: measured vs predicted within ([\d.]+)/, (m) => (+m[1] > 1 ? `Within ${m[1]} dB of the plan. Fine-tuning the design, this can take a few minutes…` : `Checked: matches the plan within ${m[1]} dB.`)],
  [/^Refined/, () => "Refined with the new measurement."],
  [/^Left\/right/, () => "Left and right matched in level and timing."],
  [/^Subwoofer:/, () => "Subwoofer blended in."],
  [/deep-bass limiter|no limiter needed/, () => "Bass protection set."],
  [/^Low-volume bass lift/, () => "Low-volume bass lift set. Working out the room correction…"],
  [/^Check at seat centre/, () => "Checked at your seat."],
  [/^Room bass/, () => "Room correction done."],
  [/^Listening window flatness/, () => "All done. Getting the results ready…"],
];
function plain(text) {
  for (const [re, fn] of PLAIN) { const m = text.match(re); if (m) return fn(m, text); }
  return text;
}

function onLog(e) {
  S.log.push(e.text);
  if (/backed up to|^Installed|already installed|^Nothing changed/.test(e.text)) {
    later(() => {
      if (/backed up/.test(e.text)) engineStep(0, "Saved on this computer");
      if (/^Installed/.test(e.text)) { engineStep(1); engineStep(2, "Verified. Running now."); }
    });
    return;
  }
  if (/^Saved|^Not saved|^Stopped/.test(e.text)) return;
  later(() => { if (current?.dataset.scene) status(current, plain(e.text), /^Wiring checked|^Check|Clean limit|matched|^Found|already set up/.test(e.text)); });
}

/* ---------- results ---------- */
const pm = (v) => `±${v.toFixed(1)}`;
const pmWas = (v) => (v > 20 ? "over ±20" : pm(v));   // a wildly-off start reads as noise
const sg = (v) => `${v >= -0.05 ? "+" : "−"}${Math.abs(v).toFixed(1)}`;
function roll(node, from, to, fmt, ms = 1400) {
  const t0 = performance.now();
  const tick = (now) => {
    const t = Math.min(1, (now - t0) / ms), k = 1 - Math.pow(1 - t, 4);
    node.textContent = fmt(from + (to - from) * k);
    if (t < 1) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

function resultScreen(e) {
  S.result = e;
  $("#stop").hidden = false;
  const s = e.summary;
  const lw = s.listening_window_flatness_db, rb = s.room_bass_worst_peak_db;
  const pair = isPair();
  const boom = rb.before >= 1.5; // below this the room had no real boom to fix
  const facts = [];
  const xos = [...new Set(Object.values(s.crossovers_hz || {}).filter((x) => x.length).map((x) => x.map((v) => v.toLocaleString()).join(" / ")))];
  for (const xo of xos) facts.push(`<li>Crossover <b>${xo} Hz</b></li>`);
  const box = Object.entries(s.boxes || {})[0];
  if (box) facts.push(`<li>${box[1].kind === "ported" ? "Ported" : "Sealed"} box, <b>${box[1].f_limit_hz} Hz</b></li>`);
  if (s.stereo_trim_db) facts.push("<li>Left and right <b>matched</b></li>");
  if (!xos.length) facts.push(`<li>Full-range ${pair ? "drivers" : "driver"}, <b>no crossover</b></li>`);
  if (s.sub) facts.push(`<li>Sub at <b>${s.sub.crossover_hz} Hz</b></li>`);
  if (s.bass_dynamics) facts.push("<li>Bass protection <b>on</b></li>");
  const room = s.room || { fixed: [], left: [], tip: null };
  const WHY = { seat: () => "likely a null right at your seat", wall: (d) => `likely a bounce off the wall behind the speaker (about ${d.wall_m} m away)`, room: () => "likely a cancellation in the room" };
  const fixedTxt = room.fixed.map((x) => (x.kind === "boom" ? `${x.hz} Hz boom, cut ${x.cut_db} dB` : `${x.hz} Hz, gentle ${x.lift_db} dB lift`));
  const roomCard = `<dl class="room"><p class="room-h">At your seat</p>
      <div><dt>Fixed</dt><dd>${fixedTxt.length ? fixedTxt.map(esc).join("<br>") : "Nothing needed fixing."}</dd></div>
      ${room.left.length ? `<div><dt>Left alone</dt><dd>${room.left.map((d) => `<span>${d.hz} Hz dip, ${esc(WHY[d.kind]?.(d) || "likely a cancellation")}</span>`).join("")}<small>EQ can't fill a cancellation.</small></dd></div>` : ""}
      ${room.tip ? `<div><dt>One tip</dt><dd>${esc(room.tip)}</dd></div>` : ""}
    </dl>`;
  const seatMarks = [...room.fixed.filter((x) => x.kind === "boom").map((x) => ({ f: x.hz, label: `${x.hz} Hz cut`, kind: "fixed" })),
    ...room.left.map((d) => ({ f: d.hz, label: `${d.hz} Hz dip left`, kind: "left" }))];
  const notes = S.notes.length ? `<ul class="notes">${S.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : "";
  show(() => {
    rail("listen", 0.4);
    const el = sheen(h(`<section class="screen" data-screen="result">
      <div class="copy">
        <div class="eyebrow">Results</div>
        <h1>${pair ? "Your speakers are" : "Your speaker is"} tuned.</h1>
        <p class="lead">${pair ? "The speakers now stay" : "The speaker now stays"} within ${pm(lw.after)} dB, down from ${pmWas(lw.before)} dB. ${boom ? `At your seat, the worst bass boom went from ${sg(rb.before)} to ${sg(rb.after)} dB.` : "At your seat the bass was already even, so stage 2 changed very little."}</p>
        <div class="stats">
          <div class="stat"><div class="k">${pair ? "The speakers" : "The speaker"}: flatness</div><div class="v"><span id="v1">${pm(Math.min(lw.before, 20))}</span><small>dB</small></div><div class="was">was ${pmWas(lw.before)} dB</div></div>
          <div class="stat"><div class="k">At your seat: bass boom</div><div class="v"><span id="v2">${sg(rb.before)}</span><small>dB</small></div><div class="was">${boom ? `was ${sg(rb.before)} dB` : "no boom to fix"}</div></div>
        </div>
        <ul class="facts">${facts.join("")}</ul>
        ${notes}
        <div class="actions"><button class="btn primary" id="go" data-autofocus><span>Listen to it</span><kbd>↵</kbd></button></div>
      </div>
      <div class="visual glass lit">
        <div class="chart-switch"><div class="seg" role="group" aria-label="Chart">
          <button aria-pressed="true" data-c="window">${pair ? "The speakers" : "The speaker"}</button><button aria-pressed="false" data-c="seat">At your seat</button></div></div>
        <div class="live"></div>
        <p class="caption"></p>
        ${roomCard}
      </div>
    </section>`));
    const host = $(".live", el);
    const spk = pair ? "speakers" : "speaker";
    const captions = {
      window: `Stage 1. ${pair ? "The speakers on their own" : "The speaker on its own"}, averaged over 7 directions at 1 m. Same in any room.`,
      seat: `Stage 2. Bass at your seat, averaged over 5 spots. ${s.sub ? "The sub blended in, plus gentle" : "Only gentle"} room fixes below 300 Hz.`,
    };
    const draw = async (which) => {
      $(".caption", el).textContent = captions[which];
      if (which === "window") {
        const c = makeChart(host, { f: S.f, fmin: 100, fmax: 20000, ymin: -15, ymax: 10, step: 5, height: 250, title: `The ${spk}, 100 Hz to 20 kHz` });
        const before = { name: "Before", db: e.window.before, color: "var(--before)" };
        const after = { name: "After", db: e.window.before.slice(), color: "var(--accent)" };
        c.set([before, after], { draw: false });
        await sleep(350);
        await c.morph(c.series[1], e.window.before, e.window.after, 1600);
      } else {
        const c = makeChart(host, { f: S.f, fmin: 20, fmax: 300, ymin: -15, ymax: 10, step: 5, height: 250, title: "At your seat, 20 to 300 Hz" });
        const before = { name: "Before", db: e.seat.before, color: "var(--before)" };
        const target = { name: "Target", db: e.seat.target, color: "var(--muted)", dash: true };
        const after = { name: "After", db: e.seat.before.slice(), color: "var(--accent)" };
        c.set([before, target, after], { draw: false });
        c.marks(seatMarks);
        await sleep(200);
        await c.morph(c.series[2], e.seat.before, e.seat.after, 1300);
      }
    };
    el.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => {
      el.querySelectorAll(".seg button").forEach((x) => x.setAttribute("aria-pressed", x === b));
      draw(b.dataset.c);
    }));
    draw("window");
    setTimeout(() => { roll($("#v1", el), Math.min(lw.before, 20), lw.after, pm, 1600); if (boom) roll($("#v2", el), rb.before, rb.after, sg, 1600); else $("#v2", el).textContent = sg(rb.after); }, 350);
    $("#go", el).onclick = listenScreen;
    return el;
  }, { dwell: 400 });
}

function listenScreen() {
  rail("listen", 0.8);
  show(() => {
    const el = sheen(h(`<section class="screen measuring" data-screen="listen">
      <div class="copy">
        <div class="eyebrow">Last step</div>
        <h1>Have a listen.</h1>
        <p class="lead">The new tuning is playing now. Put on music you know well.</p>
        <p class="lead">Save it and the ${spkWord()} ${isPair() ? "keep" : "keeps"} it after power-off. The old tuning is backed up first.</p>
        <div class="actions">
          <button class="btn secondary" id="no" data-autofocus><span>Keep old tuning</span></button>
          <button class="btn primary" id="yes"><span>Save to speaker</span></button>
        </div>
        <p class="quiet">Not sure? Keep the old one. Nothing changes until you save.</p>
      </div>
      <div class="visual glass lit" style="justify-content:center">${ill.listen(S.layout)}</div>
    </section>`));
    $("#yes", el).onclick = () => answer("save", true, $("#yes", el), "Saving…");
    $("#no", el).onclick = () => answer("save", false, $("#no", el), "Putting it back…");
    return el;
  });
}

/* ---------- the end ---------- */
function doneScreen(e) {
  S.finished = true;
  $("#stop").hidden = true;
  if (!e.early) rail("listen", 1);
  const saved = e.result === "saved";
  show(() => {
    const el = h(`<section class="screen single" data-screen="done">
      <div class="copy">
        <div class="seal ${saved ? "" : "neutral"}">${saved ? CHECK.replace('stroke-width="2"', 'stroke-width="1.8"') : `<svg viewBox="0 0 16 16"><path d="M4 8h8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`}</div>
        <h1>${saved ? `Saved to your ${spkWord()}.` : esc(e.title || (e.early ? "Installation skipped." : "Tuning discarded."))}</h1>
        <p class="lead">${saved ? `${isPair() ? "They keep" : "It keeps"} this tuning after power-off. The old one is backed up on this computer.` : esc(e.text || "Dialed checked the previous tuning on the board.")}</p>
        <div class="actions">
          ${e.report ? `<button class="btn secondary" id="rep"><span>Open report</span></button>` : ""}
          <button class="btn primary" id="fin" data-autofocus><span>Done</span></button>
        </div>
      </div>
    </section>`);
    $("#rep", el) && ($("#rep", el).onclick = () => transport.openReport(e.report).then((r) => typeof r === "string" && toast("Report saved: " + e.report.split("/").pop())).catch((x) => toast(String(x))));
    $("#fin", el).onclick = () => welcome();
    return el;
  });
}

function fail(text, detail, kind) {
  if (kind === "install_declined") return doneScreen({ result: "discarded", text, early: true });
  S.finished = true;
  $("#stop").hidden = true;
  show(() => {
    const el = h(`<section class="screen single" data-screen="error">
      <div class="copy">
        <div class="seal neutral"><svg viewBox="0 0 16 16"><path d="M8 4.5v4.5M8 11.6v.1" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></div>
        <h1>Let's fix one thing.</h1>
        <p class="lead">${esc(text)}</p>
        <div class="actions"><button class="btn secondary" id="home"><span>Back</span></button><button class="btn primary" id="again" data-autofocus><span>Try again</span></button></div>
        ${detail ? `<details class="more"><summary>Details for support</summary><pre>${esc(detail)}</pre></details>` : ""}
      </div>
    </section>`);
    $("#again", el).onclick = () => begin(S.demo);
    $("#home", el).onclick = () => welcome();
    return el;
  });
}

/* ---------- core events ---------- */
transport.on("core", (line) => {
  let e;
  try { e = typeof line === "string" ? JSON.parse(line) : line; } catch { return; }
  switch (e.type) {
    case "hello": S.f = e.f; break;
    case "detect": onDetect(e); break;
    case "engine": engineScreen(e); break;
    case "installed": later(() => sleep(900)); break;
    case "layout": S.layout = e; break;
    case "place": placeScreen(e); break;
    case "measuring": onMeasuring(e); break;
    case "curves": onCurves(e); break;
    case "log": onLog(e); break;
    case "note": S.notes.push(e.text); break;
    case "result": resultScreen(e); break;
    case "confirm":
      S.confirm = e;
      if (e.id === "restore") restoreScreen(e);
      if (e.id === "install") later(() => { const y = current && $("#yes", current); if (y) y.disabled = false; });
      break;
    case "done": doneScreen(e); break;
    case "error": fail(e.text, e.detail, e.kind); break;
    case "cancelled": stopped(); break;
  }
});
transport.on("core-exit", (e) => {
  if (e.run !== S.run || S.finished) return;
  fail("Dialed stopped unexpectedly. Reconnect the same board and start again to check the saved program.", `exit code ${e.code}`);
});

/* ---------- keys and the stop button ---------- */
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Enter" || ev.repeat || ev.target.closest?.("button.secondary, .link, .seg")) return;
  const scr = current?.dataset;
  if (scr?.scene && S.place) { ev.preventDefault(); measure(); }       // never the save or install
  else if (scr?.screen === "result") { ev.preventDefault(); listenScreen(); }
});
stage.addEventListener("click", (ev) => { if (ev.target.closest("#go") && current?.dataset.scene) measure(); });
const stopBtn = $("#stop");
stopBtn.onclick = () => {
  if (stopBtn.dataset.arm) {
    delete stopBtn.dataset.arm;
    stopBtn.textContent = "Stop";
    stopBtn.hidden = true;
    S.confirm = null;
    if (S.place === null && current?.dataset.scene) status(current, "Stopping…");
    const run = S.run;
    transport.stop().then(() => {
      if (run === S.run) stopped();
    }).catch((err) => {
      if (run === S.run && !S.finished) fail("Dialed couldn't confirm that tuning stopped.", String(err));
    });
    return;
  }
  stopBtn.dataset.arm = "1";
  stopBtn.textContent = "Stop now?";
  setTimeout(() => { delete stopBtn.dataset.arm; stopBtn.textContent = "Stop"; }, 3000);
};

welcome();
