"""Simulated speakers, rooms and DSP boards for rehearsing whole runs.

Every system is built from piston drivers with real directivity and
positions on the baffle (as in speaker_model.py), sits in a room with
fixed-frequency modes, and is driven by a fake board whose DSP filters are
applied to the audio exactly as written. Truth is judged on the model.
"""
import hashlib
import json
import os
from dataclasses import dataclass, field

import numpy as np

import speaker_model as sp
from dialed import biquad as bq, dynamics, eeprom, layout, measure
from dialed.board import Board, SILENT, UNITY

FS = bq.FS
C = sp.C
BT_LATENCY, REC_LEAD = 0.21, 0.3


@dataclass
class Driver:
    chain: list
    gain: float
    radius: float
    y: float
    depth: float = 0.0
    nf_extra: list = field(default_factory=list)   # what only the cone shows up close (port notch)
    baffle_hz: float = 0.0   # baffle step: far away the box radiates into full space below this
    port_hz: float = 0.0     # vented box: the cone alone (near-field) lacks the port's output
    xmax_db: float = None    # DAC level (dBFS) that drives the cone to Xmax at its worst frequency

    def at(self, f, h_deg=0, v_deg=0, dist=1.0):
        angle = np.degrees(np.arccos(np.cos(np.radians(h_deg)) * np.cos(np.radians(v_deg))))
        r = sp.path(dist, self.y, self.depth, h_deg, v_deg)
        h = bq.response(self.chain, f) * self.gain * sp.piston(f, self.radius, angle) * (dist / r)
        if self.baffle_hz:  # -6 dB shelf (2 pi -> 4 pi); the near-field doesn't see it
            h = h * (0.5 + 1j * f / self.baffle_hz) / (1 + 1j * f / self.baffle_hz)
        return h * np.exp(-2j * np.pi * f * r / C)

    def near(self, f):
        h = bq.response(self.chain + self.nf_extra, f) * self.gain * 30
        return h / measure.port_factor(f, self.port_hz) if self.port_hz else h

    def excursion(self, f):
        """Cone excursion per DAC unit, in Xmax units (near-field pressure is
        cone acceleration: x = p / w^2)."""
        w2 = (2j * np.pi * f) ** 2
        g = np.linspace(15, 500, 400)
        norm = np.max(np.abs(self.near(g) / (2j * np.pi * g) ** 2))
        return self.near(f) / w2 / norm * 10 ** (-self.xmax_db / 20)


def suspension(e):
    """Excursion with the suspension and motor running out: ~10 % pressure
    THD at Xmax (e = 1), hard stiffening beyond."""
    return 2.7 * np.tanh(e / 2.7)


TWO_WAY = lambda: [Driver(sp.WOOFER, 1.0, sp.W_RADIUS, sp.W_Y, sp.W_DEPTH, baffle_hz=480, xmax_db=-8),  # noqa: E731
                   Driver(sp.TWEETER, sp.TWEETER_GAIN, sp.T_RADIUS, sp.T_Y, baffle_hz=480)]


def three_way_ported():
    box = [bq.highpass(42, 0.5412), bq.highpass(42, 1.3066)]   # BW4 alignment, port at 42 Hz
    return [Driver(box + [bq.lowpass(1800, 0.7), bq.peaking(700, 3, 2), bq.lowpass(2500), bq.lowpass(2500)],
                   1.2, 0.085, -0.17, 0.015, baffle_hz=330, port_hz=42, xmax_db=-6),
            Driver([bq.highpass(180, 1.1), bq.peaking(3000, -3, 3), bq.lowpass(9000, 0.7)],
                   0.9, 0.045, 0.0, 0.006, baffle_hz=330),
            Driver(sp.TWEETER, sp.TWEETER_GAIN, sp.T_RADIUS, 0.12, baffle_hz=330)]


def tight_two_way():
    """6.5-inch woofer with a strong cone break-up at 2.4 kHz and a small
    tweeter that is only safe from ~2.5 kHz: less than an octave to cross in."""
    w = [bq.highpass(50, 0.8), bq.peaking(2400, 9, 5), bq.lowpass(3200, 0.7), bq.lowpass(6000)]
    t = [bq.highpass(1500, 0.9), bq.highpass(1100, 0.6), bq.peaking(12000, 2, 2)]
    return [Driver(w, 1.0, 0.075, -0.07, 0.014, baffle_hz=420, xmax_db=-8),
            Driver(t, sp.TWEETER_GAIN, 0.010, 0.06, baffle_hz=420)]


def full_range():
    return [Driver([bq.highpass(85, 0.8), bq.peaking(2500, 4, 2), bq.peaking(7000, -4, 3),
                    bq.lowpass(16000, 0.7)], 1.0, 0.035, 0.0, baffle_hz=700, xmax_db=-14)]


def sub_sealed():
    return [Driver([bq.highpass(30, 0.7), bq.lowpass(1200, 0.7)], 2.0, 0.11, 0.0, xmax_db=-4)]


@dataclass
class System:
    name: str
    boxes: dict          # speaker -> [Driver] low to high
    outputs: dict        # output name -> (speaker, driver index, role)
    seat: dict           # speaker -> (h_deg toward seat, distance m)
    slots: int = 15
    delay_max: int = 240
    sub_delay_max: int = 480
    dyn: bool = True         # engine has the bass limiter / loudness cells
    in_gain_db: float = -6.0  # Mac output -> DSP input (unknown to the tuner)
    sens_db: float = -12.0   # sim mic: dBFS at 94 dB SPL
    room_boom: float = 1.0   # room mode strength (1.6: boomy demo room)


SYSTEMS = {
    "full-range stereo": System(
        "full-range stereo", {"L": full_range(), "R": full_range()},
        {"L.full": ("L", 0, "full"), "R.full": ("R", 0, "full")}, {"L": (8, 2.5), "R": (8, 2.62)}),
    "3-way ported": System(
        "3-way ported", {"main": three_way_ported()},
        {"woofer": ("main", 0, "woofer"), "mid": ("main", 1, "mid"), "tweeter": ("main", 2, "tweeter")},
        {"main": (0, 2.8)}),
    "2-way stereo": System(
        "2-way stereo", {"L": TWO_WAY(), "R": TWO_WAY()},
        {"L.woofer": ("L", 0, "woofer"), "L.tweeter": ("L", 1, "tweeter"),
         "R.woofer": ("R", 0, "woofer"), "R.tweeter": ("R", 1, "tweeter")},
        {"L": (10, 2.5), "R": (10, 2.7)}),
    "pria 5 (real template)": System(
        "pria 5 (real template)", {"main": TWO_WAY()},
        {"woofer": ("main", 0, "woofer"), "tweeter": ("main", 1, "tweeter")}, {"main": (0, 2.8)}),
    "2-way tight": System(
        "2-way tight", {"main": tight_two_way()},
        {"woofer": ("main", 0, "woofer"), "tweeter": ("main", 1, "tweeter")}, {"main": (0, 2.8)}),
    "2.1": System(
        "2.1", {"L": full_range(), "R": full_range(), "sub": sub_sealed()},
        {"L.full": ("L", 0, "full"), "R.full": ("R", 0, "full"), "sub": ("sub", 0, "sub")},
        {"L": (8, 2.5), "R": (8, 2.55), "sub": (0, 3.3)}),
    "full + sub": System(
        "full + sub", {"main": full_range(), "sub": sub_sealed()},
        {"full": ("main", 0, "full"), "sub": ("sub", 0, "sub")}, {"main": (0, 2.6), "sub": (20, 3.0)}),
    "2-way + sub": System(
        "2-way + sub", {"main": TWO_WAY(), "sub": sub_sealed()},
        {"woofer": ("main", 0, "woofer"), "tweeter": ("main", 1, "tweeter"), "sub": ("sub", 0, "sub")},
        {"main": (0, 2.8), "sub": (20, 3.2)}),
}


def build_board(system, tmp):
    """Synthetic engine: a made-up program, slots and delays per output,
    every filter flat. Returns (template path, image)."""
    return _engine(system.name, [(n, spk, role) for n, (spk, _, role) in system.outputs.items()], tmp,
                   len(system.name), system.slots, system.delay_max, system.sub_delay_max, system.dyn)


def build_library(tmp):
    """The engine library (ENGINES.md) as synthetic engines in tmp/library,
    file names as dialed.layout expects. Returns the folder."""
    folder = os.path.join(tmp, "library")
    os.makedirs(folder, exist_ok=True)
    for k, (stem, names) in enumerate(layout.LIBRARY.items()):
        outs = [(n, n.split(".")[0] if "." in n else ("sub" if n == "sub" else "main"), layout.role(n))
                for n in names]
        path, img = _engine(stem, outs, folder, 100 + k, stem=stem)
        t = json.load(open(path))
        t["image"] = stem + ".bin"
        json.dump(t, open(path, "w"))
        open(os.path.join(folder, stem + ".bin"), "wb").write(img)
    return folder


def _engine(name, outputs, tmp, seed, slots_n=15, delay_max=240, sub_delay_max=480, dyn=True, stem="engine"):
    rng = np.random.default_rng(seed)
    params = [bytes(4)] * 1024
    unity = (1 << 23).to_bytes(4, "big")
    outs, p = {}, 0
    for oname, spk, role in outputs:
        slots = list(range(p, p + 5 * slots_n, 5))
        for q in slots:
            params[q] = unity
        p += 5 * slots_n
        outs[oname] = dict(role=role, speaker=spk, biquad_params=slots, fixed=0,
                           delay=dict(param=None, max=sub_delay_max if role == "sub" else delay_max))
    for o in outs.values():
        o["delay"]["param"] = p
        p += 1
    sizes = dict(lo=2, hi=2, detect=4, loud=1, loud_detect=1)
    for o in outs.values():
        if dyn and o["role"] in ("sub", "woofer", "full"):
            o["dyn"] = {}
            for kind, n in sizes.items():
                o["dyn"][kind] = list(range(p, p + 5 * n, 5))
                for q in o["dyn"][kind]:
                    params[q] = unity
                if kind != "lo":   # boot state: pass-through, limiter and lift idle
                    params[o["dyn"][kind][0]] = bytes(4)
                p += 5 * n
    prog = rng.integers(0, 256, 2470, dtype=np.uint8).tobytes()
    msgs = [eeprom.Message(eeprom.WRITE, eeprom.PROGRAM_RAM, prog),
            eeprom.Message(eeprom.WRITE, eeprom.PARAM_RAM, b"".join(params)),
            eeprom.Message(eeprom.END)]
    img = eeprom.build(msgs)
    t = dict(schema=2, name=f"sim {name}", program_sha256=hashlib.sha256(prog).hexdigest()[:16],
             outputs=outs)
    if dyn:
        t["dynamics"] = dict(limit_db=dynamics.LIMIT_DB, hold_ms=dynamics.HOLD_MS,
                             decay_db_s=dynamics.DECAY_DB_S, loud_db=dynamics.LOUD_DB,
                             loud_tc_ms=dynamics.LOUD_TC_MS)
    path = os.path.join(tmp, stem + ".json")
    with open(path, "w") as fh:
        json.dump(t, fh)
    return path, img


class FakeUSBi:
    def __init__(self, img):
        self.eeprom = bytearray(img)
        words = eeprom.params(eeprom.parse(img)[0])
        self.params = words + [bytes(4)] * (1024 - len(words))
        self.other = {}
        msgs = eeprom.parse(img)[0]
        self.program = next(m.data for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PROGRAM_RAM)

    def write(self, addr, data, request=None):
        sub, payload = int.from_bytes(data[:2], "big"), data[2:]
        if addr == 0x34 and sub < 1024:
            for i in range(0, len(payload), 4):
                self.params[sub + i // 4] = bytes(payload[i:i + 4])
        elif addr == 0x34:
            self.other[sub] = bytes(payload)       # program RAM and registers
            if sub == eeprom.PROGRAM_RAM:
                self.program = bytes(payload)
        elif addr == 0x50:
            assert len(payload) <= 32 and sub // 32 == (sub + len(payload) - 1) // 32, "page overrun"
            self.eeprom[sub:sub + len(payload)] = payload

    def write_read(self, addr, data, n):
        sub = int.from_bytes(data[:2], "big")
        if addr == 0x34:
            return b"".join(self.params[sub:sub + n // 4])
        return bytes(self.eeprom[sub:sub + n])


class World:
    """Acoustics: whatever the fake DSP holds, through the system's drivers,
    to wherever the run last asked the mic to go."""

    def __init__(self, board, system, seed=3):
        self.sys, self.u = system, board.u
        self.boards = {}
        self.add(board)
        self.where = ("dir", next(iter(system.boxes)), "0")
        self.rng = np.random.default_rng(seed)

    def add(self, *boards):
        """Engines this world can run (the running program picks one)."""
        for b in boards:
            self.boards[b.t["program_sha256"]] = b

    @property
    def b(self):
        """The board for the program the DSP runs now (None: a program the
        sim can't play, e.g. a factory one: silence)."""
        return self.boards.get(hashlib.sha256(self.u.program).hexdigest()[:16])

    def phys(self, out):
        """The system output wired to the DAC that the running engine calls out."""
        i = list(self.b.outputs).index(out)
        names = list(self.sys.outputs)
        return names[i] if i < len(names) else None

    def move(self, kind, *args):
        self.where = (kind, *args)

    def ask(self, prompt, answer):
        return answer if "[y/N]" in prompt else ""

    def transfer(self, f, out, where=None):
        out = self.phys(out)
        if out is None:
            return np.zeros(len(f), complex)
        spk, i, _ = self.sys.outputs[out]
        d = self.sys.boxes[spk][i]
        kind, *a = where or self.where
        if kind == "setup":    # 1 m in front, between the speakers
            return d.at(f, 15, 0, 1.2) / 1.2 * sp.reflections(f)
        if kind == "near":
            if a[0] == spk:
                y0 = self.sys.boxes[a[0]][self.sys.outputs[self.phys(a[1])][1]].y
                if out == a[1]:
                    return d.near(f)
                r = abs(d.y - y0) + 0.01
                return d.at(f, 0, 60, r) / r
            return d.at(f, 30, 0, 2.5) * 0.4
        if kind == "dir":
            if a[0] == spk:
                return d.at(f, *sp.DIRECTIONS[a[1]]) * sp.reflections(f)
            return d.at(f, 40, 0, 2.3) / 2.3 * sp.reflections(f)
        k = a[0]
        h_deg, dist = self.sys.seat[spk]
        src = list(self.sys.boxes).index(spk)
        return d.at(f, h_deg, 0, dist) / dist * sp.room(f, k + src, self.sys.room_boom)

    def out_resp(self, f, out, st):
        """An output's linear DSP response at normal level (limiter idle,
        loudness lift faded): EQ chain, the limiter split's Lo + Hi, delay."""
        h = bq.response(st["chains"][out], f) * np.exp(-2j * np.pi * f * st["delays"][out] / FS)
        d = st["dyn"].get(out)
        if d:
            h = h * (bq.response(d["lo"], f) + bq.response(d["hi"], f))
        return h

    def response(self, f, where=None, outs=None):
        st = self.b.decode(self.b.snapshot())
        h = 0
        for out in outs or self.b.outputs:
            h = h + self.out_resp(f, out, st) * self.transfer(f, out, where)
        return h

    def driver_of(self, out):
        spk, i, _ = self.sys.outputs[self.phys(out)]
        return self.sys.boxes[spk][i]

    def dacs(self, x):
        """Each output's DAC signal (time domain, the engine's dynamics included)."""
        if self.b is None:
            return {}
        st = self.b.decode(self.b.snapshot())
        x = x * 10 ** (self.sys.in_gain_db / 20)
        out = {}
        for o in self.b.outputs:
            if self.phys(o) is None:
                continue
            y = dynamics.process(x, st["chains"][o], st["dyn"].get(o))
            d = st["delays"][o]
            y = np.concatenate([np.zeros(d), y[:len(y) - d]]) if d else y
            out[o] = np.clip(y, -1.0, 1.0)
        return out

    def acoustic(self, x):
        n = 1 << int(np.ceil(np.log2(len(x) + FS)))
        f = np.fft.rfftfreq(n, 1 / FS)
        f[0] = 1e-3
        p = np.zeros(len(x))
        self.last_excursion = {}
        for o, y in self.dacs(x).items():
            Y = np.fft.rfft(y, n)
            T = self.transfer(f, o)
            p = p + np.fft.irfft(Y * T, n)[:len(x)]
            d = self.driver_of(o)
            if d.xmax_db is None or not np.any(y):
                continue
            E = d.excursion(f)
            e = np.fft.irfft(Y * E, n)
            self.last_excursion[o] = float(np.max(np.abs(e)))
            if self.last_excursion[o] > 0.05:   # what the cone's strain adds, radiated like the cone
                ok = np.abs(E) > 1e-12
                per_x = np.where(ok, T / np.where(ok, E, 1), 0)     # pressure per unit excursion
                p = p + np.fft.irfft(np.fft.rfft(suspension(e) - e) * per_x, n)[:len(x)]
        return p

    def record(self, sig, out_dev, in_dev, tail_s=1.5, events=()):
        x = np.concatenate([sig, np.zeros(int(tail_s * FS))])
        out = self.acoustic(x)
        for t, fn in sorted(events):
            fn()
            cut = int((t - BT_LATENCY) * FS)
            out[cut:] = self.acoustic(x)[cut:]
        rec = np.concatenate([np.zeros(int((REC_LEAD + BT_LATENCY) * FS)), out])
        return rec + self.rng.normal(0, 2e-5, len(rec))

    def spl(self, rec_rms):
        """Truth: sim mic level -> dB SPL."""
        return 20 * np.log10(rec_rms) - self.sys.sens_db + 94


ROOT = os.path.join(os.path.dirname(__file__), "..")
PRIA = os.path.join(ROOT, "templates/pria5_t31_bass.json")


def make(system, tmp):
    if system.name.startswith("pria 5"):  # the real Tuning 31 boot image and template
        path, img = PRIA, open(os.path.join(ROOT, "templates/pria5_t31_bass.bin"), "rb").read()
    else:
        path, img = build_board(system, tmp)
    usbi = FakeUSBi(img)
    board = Board(path, usbi)
    return img, usbi, board, World(board, system)
