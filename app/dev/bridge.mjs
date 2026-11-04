// Browser preview of the wizard without Tauri: serves ui/ and stands in for
// the Rust shell (start / send / stop / core events) over HTTP + SSE.
// Run from app/:  node dev/bridge.mjs   ->  http://localhost:5178
import { spawn } from "node:child_process";
import { createReadStream, existsSync, statSync } from "node:fs";
import { createServer } from "node:http";
import { dirname, extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const APP = join(dirname(fileURLToPath(import.meta.url)), "..");
const ROOT = join(APP, "..");
const UI = join(APP, "ui");
const PORT = Number(process.env.PORT || 5178);
const PY = process.env.DIALED_PYTHON || join(ROOT, process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json" };

let core = null, run = 0;
const clients = new Set();
const push = (event, payload) => { for (const c of clients) c.write(`event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`); };

function stop() {
  if (!core) return;
  const c = core; core = null;
  try { c.stdin.write('{"type":"cancel"}\n'); } catch {}
  setTimeout(() => c.exitCode === null && c.kill(), 8000);
}

function start(demo) {
  stop();
  const id = ++run;
  const args = ["-m", "dialed.run", "--json", ...(demo ? ["--demo", demo] : [])];
  const c = spawn(PY, args, { cwd: ROOT, env: { ...process.env, PYTHONUNBUFFERED: "1" } });
  core = c;
  let buf = "";
  c.stdout.on("data", (d) => {
    buf += d;
    let i;
    while ((i = buf.indexOf("\n")) >= 0) { push("core", buf.slice(0, i)); buf = buf.slice(i + 1); }
  });
  c.stderr.on("data", (d) => process.stderr.write(`[core] ${d}`));
  c.on("exit", (code) => push("core-exit", { run: id, code }));
  return id;
}

const body = (req) => new Promise((ok) => { let s = ""; req.on("data", (d) => (s += d)); req.on("end", () => ok(s ? JSON.parse(s) : {})); });

createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  if (url.pathname === "/events") {
    res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
    res.write(": hi\n\n");
    clients.add(res);
    req.on("close", () => clients.delete(res));
    return;
  }
  if (req.method === "POST") {
    const b = await body(req);
    let out = null;
    if (url.pathname === "/start") out = start(b.demo);
    else if (url.pathname === "/send") { if (!core) { res.writeHead(409).end("not running"); return; } core.stdin.write(JSON.stringify(b.message) + "\n"); }
    else if (url.pathname === "/stop") stop();
    else if (url.pathname === "/open_report") out = "preview: open " + b.path;
    res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(out));
    return;
  }
  const file = normalize(join(UI, url.pathname === "/" ? "index.html" : url.pathname));
  if (!file.startsWith(UI) || !existsSync(file) || !statSync(file).isFile()) { res.writeHead(404).end(); return; }
  res.writeHead(200, { "content-type": TYPES[extname(file)] || "application/octet-stream", "cache-control": "no-store" });
  createReadStream(file).pipe(res);
}).listen(PORT, () => console.log(`Dialed preview: http://localhost:${PORT}`));

process.on("SIGINT", () => { stop(); setTimeout(() => process.exit(0), 300); });
