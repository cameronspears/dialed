"""JSON-lines front end for the desktop app: the same guided run as
`python -m dialed.run`, but every prompt, measurement and result is an
event on stdout, and the app's replies come back on stdin.

  python -m dialed.run --json                    real KPX + UMIK
  python -m dialed.run --json --demo "2-way stereo"   simulated speaker, no hardware

Events out (one JSON object per line, field "type"):
  hello      mode, f (the frequency grid every curve uses)
  layout     speakers {speaker: [roles, low to high]}, total placements
  detect     items [{id, label, ok, detail, fix}], ready
  engine     the board needs Dialed's engine: name, text (a confirm follows)
  place      a mic placement: phase, kind, key, speaker, target, role, index, total, text
  measuring  seconds (a sound is playing / being recorded)
  curves     phase, series [{name, role, db}]   (what the mic just heard)
  log / note text   (note = a warning worth showing)
  result     summary + before/after curves
  confirm    id ("save" | "install" | "restore"), text. Answer No unless the app says yes.
  done       result ("saved" | "discarded"), report (PNG path), summary
             or result "recovery", title and text describing the check
  error      text, detail      cancelled
Replies in: {"type": "ready"} | {"type": "answer", "id", "yes"} | {"type": "retry"} |
            {"type": "skip_cal"} | {"type": "cancel"}

The core asks before saving, installing or restoring. Only an explicit
{"type": "answer", "yes": true} with a matching id becomes "y".
Closing the app or cancelling declines a pending prompt.
"""
import _thread
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from . import audio, biquad as bq, engine, layout, measure, recovery, run as R, topology

ROOT = Path(__file__).resolve().parent.parent
F = R.F
STEP = 4                                   # 12 points per octave on screen
FI = slice(0, len(F), STEP)
CAL_RE = re.compile(r"^(\d{7})(_90deg)?\.txt$", re.I)

_out = None
_inbox = queue.Queue()
_cancelled = threading.Event()


class Cancelled(KeyboardInterrupt):
    pass


def _num(x):
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    if isinstance(x, np.bool_):
        return bool(x)
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, Path):
        return str(x)
    raise TypeError(type(x))


def emit(_type, **data):
    _out.write(json.dumps(dict(type=_type, **data), default=_num) + "\n")
    _out.flush()


def _reader():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("type") == "cancel":
            break
        _inbox.put(msg)
    _cancelled.set()                       # cancel or the app went away
    _thread.interrupt_main()


def wait(*kinds):
    while True:
        if _cancelled.is_set():
            raise Cancelled()
        try:
            msg = _inbox.get(timeout=0.2)
        except queue.Empty:
            continue
        if msg.get("type") in kinds:
            return msg


def confirm(cid, text):
    emit("confirm", id=cid, text=text)
    msg = wait("answer")
    return "y" if msg.get("id") == cid and msg.get("yes") is True else "n"


def _round(a, nd=2):
    return [round(float(v), nd) for v in np.asarray(a)[FI]]


# --- calibration file -------------------------------------------------------
def _usb_serials():
    """Digits of the UMIK's USB serial (macOS), to pick its calibration file."""
    if sys.platform != "darwin":
        return set()
    import subprocess
    try:
        txt = subprocess.run(["ioreg", "-p", "IOUSB", "-l", "-w0"], capture_output=True, text=True,
                             timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    out = set()
    for block in txt.split("+-o ")[1:]:
        if "umik" in block.lower():
            m = re.search(r'"USB Serial Number" = "([^"]+)"', block)
            if m:
                out.add(re.sub(r"\D", "", m.group(1)))
    return out


def find_calibration(folders=None):
    """The UMIK calibration files (0 and 90 degree) in Downloads, Desktop or
    Documents: the one matching the plugged-in mic's serial, else the newest."""
    home = Path.home()
    folders = folders or [home / "Downloads", home / "Desktop", home / "Documents"]
    found = {}
    for d in folders:
        if not d.is_dir():
            continue
        for p in list(d.glob("*.txt")) + list(d.glob("*/*.txt")):
            m = CAL_RE.match(p.name)
            if not m:
                continue
            try:
                head = p.read_text(encoding="latin-1")[:300]
            except OSError:
                continue
            if "Sens" not in head and "SERNO" not in head:
                continue
            e = found.setdefault(m.group(1), {})
            e["cal90" if m.group(2) else "cal"] = p
            e["t"] = max(e.get("t", 0), p.stat().st_mtime)
    found = {k: v for k, v in found.items() if "cal" in v}
    if not found:
        return None
    usb = _usb_serials()
    serial = next((k for k in found if k in usb), None) or max(found, key=lambda k: found[k]["t"])
    return dict(serial=serial, **found[serial])


# --- the run ------------------------------------------------------------------
def placements(outputs):
    """How many mic placements a run asks for, in order of phases."""
    spks = topology.speakers(outputs)
    mains = [k for k in spks if k != "sub"]
    near = 1 + sum(outputs[o]["role"] != "tweeter" for o in spks[mains[0]][1:]) + ("sub" in spks)
    roles = lambda k: [outputs[o]["role"] for o in spks[k]]  # noqa: E731
    lab = sum(len(R.DIRECTION_PROMPTS) if i == 0 or roles(k) != roles(mains[0]) else 1
              for i, k in enumerate(mains)) + 1
    return near + lab + R.SEAT_POSITIONS + 1


def _metered(record):
    def rec(sig, out_dev, in_dev, tail_s=1.5, events=()):
        emit("measuring", seconds=round(len(sig) / R.FS + tail_s, 1))
        return record(sig, out_dev, in_dev, tail_s=tail_s, events=events)
    return rec


class Setup:
    """ask / install for layout.auto_setup: one mic placement, then the
    found layout on the guarded install screen."""

    def __init__(self, backup_dir):
        self.backup_dir, self.declined = backup_dir, False

    def ask(self, prompt):
        emit("place", phase="setup", kind="setup", key="setup", index=1, total=1,
             text=_sentence(prompt.removesuffix(". Press Enter.")))
        wait("ready")
        return ""

    def install(self, board, image, text):
        ok = _install(board, image, self.backup_dir, text)
        self.declined = not ok
        return ok

    def run(self, usbi, folder, image, record, out_dev, in_dev, cal=None, **kw):
        """The template to tune with, or None after a declined install."""
        try:
            return layout.auto_setup(usbi, folder, image, _metered(record), out_dev, in_dev, cal=cal,
                                     ask=self.ask, log=lambda s: emit("log", text=s), install=self.install,
                                     backup_dir=self.backup_dir, **kw)
        except RuntimeError:
            if self.declined:
                return None                     # _install already said "nothing changed"
            raise


class Front:
    """ask / log / move / record / event for run.run(), as JSON events."""

    def __init__(self, board, cal, cal90):
        self.b, self.outputs = board, board.outputs
        self.cal, self.cal90 = cal, (cal90 if cal90 is not None else cal)
        self.where, self.phase, self.index = None, None, 0
        self.total = placements(self.outputs)
        self.safety = True                 # the first measurement is the wiring probe
        emit("layout", total=self.total, speakers={k: [self.outputs[o]["role"] for o in v]
                                                   for k, v in topology.speakers(self.outputs).items()})

    def move(self, *where):
        self.where = where

    def ask(self, prompt):
        if "[y/N]" in prompt:
            return confirm("save" if "Save" in prompt else "install", prompt.split("[y/N]")[0].strip())
        text = prompt.removesuffix(". Press Enter.")
        kind, *a = self.where
        check = "(check)" in text
        self.phase = {"near": "near", "dir": "check" if check else "lab",
                      "seat": "seatcheck" if check else "seat"}[kind]
        spk = a[0] if kind != "seat" else None
        target = a[1] if kind != "seat" else a[0]
        role = self.outputs[target]["role"] if kind == "near" else None
        key = {"near": f"near:{'sub' if spk == 'sub' else role}", "dir": f"dir:{target}",
               "seat": f"seat:{target}"}[kind]
        self.index += 1
        emit("place", phase=self.phase, kind=kind, key=key, speaker=spk,
             speaker_name=R.spk_name(spk) if spk else None, target=target, role=role,
             index=min(self.index, self.total), total=self.total,
             text=_sentence(text))
        wait("ready")
        return ""

    def log(self, text):
        if text.startswith("Note: "):
            emit("note", text=text[6:])
        else:
            emit("log", text=text)
        if text.startswith("Wiring checked"):
            self.safety = False

    def wrap(self, record):
        return _metered(record)

    def event(self, kind, **d):
        if kind == "stream":
            self.curves(d["ir"], d["pos"], d["groups"])
        elif kind == "result":
            self.result(d)

    def _name(self, group, several):
        o = self.outputs[group[0]]
        spk = R.spk_name(o["speaker"]).capitalize()
        if len({self.outputs[x]["speaker"] for x in group}) > 1:
            return "All speakers", "speaker"
        if len(group) > 1 or o["role"] in ("full", "sub"):
            return spk, o["role"] if len(group) == 1 else "speaker"
        return (f"{spk.removesuffix(' speaker')} {o['role']}" if several else o["role"].capitalize()), o["role"]

    def curves(self, ir, pos, groups):
        kind = self.where[0] if self.where else "dir"
        series = []
        several = len({self.outputs[o]["speaker"] for g in groups for o in g}) > 1
        for g, p in zip(groups, pos):
            if kind == "seat":
                h, frac = audio.apply_calibration(F, measure.full_response(ir, p, F), self.cal90), 1 / 3
            else:
                gate = 300.0 if kind == "near" else measure.auto_gate_ms(ir, p)
                h, frac = audio.apply_calibration(F, measure.gated_response(ir, p, F, gate), self.cal), 1 / 6
            name, role = self._name(g, several)
            series.append(dict(name=name, role=role, db=measure.smooth_db(F, bq.db(h), frac)))
        band = (F >= 100) & (F <= 10000)
        ref = max(float(np.percentile(s["db"][band], 90)) for s in series)
        for s in series:
            s["db"] = _round(np.maximum(s["db"] - ref, -60), 1)
        emit("curves", phase="safety" if self.safety else self.phase, series=series)

    def result(self, d):
        def centred(x, lo=300, hi=3000):
            x = np.asarray(x)
            return x - float(np.median(x[(F >= lo) & (F <= hi)]))
        sm = lambda x: measure.smooth_db(F, np.asarray(x), 1 / 3)  # noqa: E731
        sb, sa, tg = sm(d["seat_before"]), sm(d["seat_after"]), np.asarray(d["target"])
        top = (F >= 150) & (F <= 300)          # all three meet the target here, target 0 dB
        t0 = float(np.median(tg[top]))
        emit("result", summary=d["summary"],
             window=dict(before=_round(centred(d["lw_before"])), after=_round(centred(d["lw_after"]))),
             seat=dict(before=_round(sb - float(np.median((sb - tg)[top])) - t0),
                       after=_round(sa - float(np.median((sa - tg)[top])) - t0), target=_round(tg - t0)))


def _sentence(prompt):
    """The run's prompt without its step number: 'Step 3 (check): mic back
    to the start - Mic 1 m ...' -> 'Mic 1 m ...'."""
    t = re.sub(r"^Step [^:]*: ", "", prompt).split(" - ")[-1]
    return t[:1].upper() + t[1:]


def _latest_report(folder):
    pngs = sorted(Path(folder).glob("tuning-*.png"), key=lambda p: p.stat().st_mtime)
    return str(pngs[-1]) if pngs else None


def _tune(board, front, record, out_dev, in_dev, cal, cal90, backup_dir, report_dir, **kw):
    result, summary = R.run(board, record=front.wrap(record), out_dev=out_dev, in_dev=in_dev, cal=cal,
                            cal90=cal90, ask=front.ask, log=front.log, backup_dir=backup_dir,
                            report_dir=report_dir, event=front.event, **kw)
    emit("done", result=result, report=_latest_report(report_dir), summary=summary)


def _install(board, image, backup_dir, text):
    names = list(board.outputs)
    stem = next((k for k, v in layout.LIBRARY.items() if v == names), None)
    emit("engine", name=board.t["name"], text=text, found=layout.DESCRIBE.get(stem),
         outputs=[dict(n=i + 1, speaker=board.outputs[o]["speaker"], role=board.outputs[o]["role"])
                  for i, o in enumerate(names)])
    pages = engine.install(board, image, ask=lambda p: confirm("install", p.split("[y/N]")[0].strip()),
                           log=lambda s: emit("log", text=s), backup_dir=backup_dir)
    if pages is None:
        emit("error", text="Dialed skipped this installation. It can only tune a speaker that runs its engine.",
             detail=None, kind="install_declined")
        return False
    emit("installed", name=board.t["name"])
    return True


def run_demo(name):
    """The real first run against a simulated speaker, room and fresh board (tests/)."""
    sys.path.insert(0, str(ROOT / "tests"))
    import dataclasses
    import sim_world as sw
    from .board import Board
    if name == "swapped wires":     # one 2-way speaker, tweeter on output 1
        system = sw.System("swapped wires", {"main": sw.TWO_WAY()},
                           {"tweeter": ("main", 1, "tweeter"), "woofer": ("main", 0, "woofer")},
                           {"main": (0, 2.8)})
    else:
        system = sw.SYSTEMS[name]
    system = dataclasses.replace(system, room_boom=1.6)     # a typically boomy room
    tmp = Path(tempfile.mkdtemp(prefix="dialed-demo-"))
    lib = sw.build_library(str(tmp))
    factory = (ROOT / "templates/pria5_t31_bass.bin").read_bytes()   # a program Dialed doesn't know
    usbi = sw.FakeUSBi(factory)
    boards = [Board(p, usbi) for p in sorted(Path(lib).glob("*.json"))]
    world = sw.World(boards[0], system)
    world.add(*boards)
    items = [dict(id="kpx", label="Speaker board", ok=True, detail="KABD-250 via KPX (simulated)"),
             dict(id="engine", label="Speaker program", ok=True, detail="Dialed sets it up for your wiring"),
             dict(id="out", label="Sound to the speaker", ok=True, detail="Simulated speaker"),
             dict(id="mic", label="Measurement mic", ok=True, detail="UMIK-1 (simulated)"),
             dict(id="cal", label="Mic calibration", ok=True, detail="Simulated mic, flat")]
    emit("detect", items=items, ready=True)
    level = lambda: (-20.0, 60.0)  # noqa: E731
    path = Setup(str(tmp / "backups")).run(usbi, lib, factory, world.record, None, None,
                                          move=world.move, level_fn=level)
    if path is None:
        return 1
    board = Board(path, usbi)
    front = Front(board, None, None)

    def move(*where):
        world.move(*where)
        front.move(*where)
    _tune(board, front, world.record, None, None, None, None, str(tmp / "backups"), str(tmp / "reports"),
          level_fn=level, move=move, sens=system.sens_db)
    return 0


def hardware(cal=None, cal90=None, out=None, mic=None, template=None):
    from .board import Board, read_eeprom
    from .usbi import USBi
    data = Path(os.environ.get("DIALED_DATA") or ROOT)
    backup_dir, report_dir = str(data / "backups"), str(data / "reports")
    skip_cal = False
    while True:
        items, usbi, tpl, image = [], None, None, None
        try:
            usbi = USBi()
            items.append(dict(id="kpx", label="Speaker board", ok=True, detail="Dayton KPX"))
        except Exception:
            items.append(dict(id="kpx", label="Speaker board", ok=False, detail="Not found",
                              fix="Plug the KPX into this computer and the speaker board. Set its two "
                                  "switches to USBi and IIC, and switch the speaker on."))
        if usbi:
            result = recovery.recover(usbi, backup_dir, ask=lambda p: confirm("restore", p.split("[y/N]")[0].strip()))
            if result:
                emit("done", result="recovery", title=result.title, text=result.text, early=True)
                return 0
            try:
                image = read_eeprom(usbi)
                tpl = Path(template) if template else engine.find_template(image, ROOT / "templates")
                custom = tpl is not None and tpl.stem not in layout.LIBRARY
                items.append(dict(id="engine", label="Speaker program", ok=True,
                                  detail=json.loads(tpl.read_text())["name"] if custom
                                  else "Dialed sets it up for your wiring"))
            except Exception:
                items.append(dict(id="engine", label="Speaker program", ok=False, detail="Can't read the board",
                                  fix="The KPX answers but the board doesn't. Check the small cable between "
                                      "them and that the speaker is switched on."))
                usbi = None
        out_dev, out_name = audio.find_device("output", [out] if out else ["KABD", "Dayton"])
        items.append(dict(id="out", label="Sound to the speaker", ok=out_dev is not None,
                          detail=out_name or "Not connected",
                          fix=None if out_dev is not None else
                          "Connect this computer to the speaker over Bluetooth. It shows up as Dayton Audio."))
        in_dev, in_name = audio.find_device("input", [mic] if mic else ["UMIK"])
        items.append(dict(id="mic", label="Measurement mic", ok=in_dev is not None,
                          detail=in_name or "Not found",
                          fix=None if in_dev is not None else "Plug the UMIK-1 into a USB port."))
        found = dict(cal=Path(cal), cal90=Path(cal90) if cal90 else None, serial=None) if cal else find_calibration()
        if found:
            items.append(dict(id="cal", label="Mic calibration", ok=True,
                              detail=f"{found['cal'].name}" + (" + 90°" if found.get("cal90") else "")))
        else:
            items.append(dict(id="cal", label="Mic calibration", ok=skip_cal, optional=True,
                              detail="Skipped: treble less exact" if skip_cal else "Not found",
                              fix=None if skip_cal else
                              "Download your mic's calibration file from minidsp.com (type the serial "
                              "number printed on the mic). Dialed finds it in Downloads by itself."))
        ready = all(i["ok"] for i in items if i["id"] != "engine") and usbi is not None
        emit("detect", items=items, ready=ready)
        if ready:
            break
        msg = wait("retry", "skip_cal")
        skip_cal = skip_cal or msg["type"] == "skip_cal"
    c = audio.load_calibration(found["cal"]) if found else None
    c90 = audio.load_calibration(found["cal90"]) if found and found.get("cal90") else None
    sens = audio.read_sensitivity(found["cal"]) if found else None
    if not template:    # a custom engine comes straight back; else find the wiring, install its engine
        tpl = Setup(backup_dir).run(usbi, ROOT / "templates", image, audio.play_record, out_dev, in_dev, cal=c)
        if tpl is None:
            return 1
    board = Board(tpl, usbi)
    front = Front(board, c, c90)
    _tune(board, front, audio.play_record, out_dev, in_dev, c, c90, backup_dir, report_dir, sens=sens,
          move=front.move)
    return 0


def _plain(e):
    from .usbi import I2CError
    if isinstance(e, (I2CError, IOError)) and not isinstance(e, FileNotFoundError):
        return ("Dialed couldn't verify the speaker. Check the KPX cable and the power, then "
                "start again with the same board to check the saved program.")
    if isinstance(e, RuntimeError):
        return str(e)
    return "Dialed stopped. Reconnect the same board and start again to check the saved program."


def main(demo=None, **kw):
    global _out
    _out = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1)
    sys.stdout = sys.stderr                     # stray prints must not break the event stream
    threading.Thread(target=_reader, daemon=True).start()
    emit("hello", mode="demo" if demo else "hardware", f=[round(float(x), 2) for x in F[FI]],
         version=1)
    try:
        return run_demo(demo) if demo else hardware(**kw)
    except KeyboardInterrupt:
        emit("cancelled")
        return 130
    except Exception as e:  # noqa: BLE001 - the app shows it in plain words
        import traceback
        traceback.print_exc()
        emit("error", text=_plain(e), detail=f"{type(e).__name__}: {e}", kind="run")
        return 1
