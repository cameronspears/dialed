"""Find what is wired to the board and pick the engine for it: one speaker
or two, 2-way or 3-way, with or without a sub. No questions.

How: a probe engine (the library engine with the most outputs) is loaded
into the DSP's working memory only, every output silent at boot; nothing
is written to the boot memory, and the old program is put back after.
Each output then gets the wiring probe's low-level sweep with the deep
bass filtered out (safe for a tweeter). An output that answers mostly in
the treble is a tweeter; one that is silent there gets a second sweep
with the treble filtered out (it is not a tweeter, so bass is safe): a
subwoofer if it answers, nothing connected if not. The pattern of
outputs picks the engine (ENGINES.md, DAC order); a pattern no engine
fits is explained in plain words.
"""
import json
from pathlib import Path

import numpy as np

from . import adau1701, biquad as bq, eeprom, measure
from .design import Way

# engine file stem -> output names in DAC order (ENGINES.md)
LIBRARY = {
    "two_way_mono": ["woofer", "tweeter"],
    "full_stereo": ["L.full", "R.full"],
    "full_mono_sub": ["full", "sub"],
    "two_way_stereo": ["L.woofer", "L.tweeter", "R.woofer", "R.tweeter"],
    "three_way_mono": ["woofer", "mid", "tweeter"],
    "two_one": ["L.full", "R.full", "sub"],
    "two_way_mono_sub": ["woofer", "tweeter", "sub"],
}
DESCRIBE = {
    "two_way_mono": "one 2-way speaker (woofer and tweeter)",
    "full_stereo": "a stereo pair of single-driver speakers",
    "full_mono_sub": "one single-driver speaker and a subwoofer",
    "two_way_stereo": "a stereo pair of 2-way speakers",
    "three_way_mono": "one 3-way speaker (woofer, mid and tweeter)",
    "two_one": "a stereo pair of single-driver speakers and a subwoofer",
    "two_way_mono_sub": "one 2-way speaker and a subwoofer",
}
WHAT = {"tweeter": "a tweeter", "bass": "a woofer or full-range driver", "sub": "a subwoofer",
        "none": "nothing"}
TWEETER_DB = 15.0     # treble (3-8 kHz) over 250-500 Hz that marks a tweeter (as run.probe)
SUB_TREBLE_DB = -25.0  # a passive sub driver: treble this far under its 250-500 Hz output
ALIVE_DB = 15.0       # above the noise


def role(name):
    return name.split(".")[-1]


def expected(stem):
    return [{"tweeter": "tweeter", "sub": "sub"}.get(role(o), "bass") for o in LIBRARY[stem]]


def available(folder):
    """Library engines whose template and image are both present: {stem: path}."""
    out = {}
    for stem in LIBRARY:
        p = Path(folder) / f"{stem}.json"
        if p.is_file() and (p.parent / json.loads(p.read_text()).get("image", "-")).is_file():
            out[stem] = p
    return out


def probe_engine(engines):
    """The available engine that can play the most outputs on their own."""
    return max(engines, key=lambda s: len(LIBRARY[s]), default=None)


def muted_image(image, template):
    """The engine's boot image with every output silent (first EQ slot zero)."""
    msgs, end = eeprom.parse(image)
    pm = next(m for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PARAM_RAM)
    data = bytearray(pm.data)
    zero = b"".join(adau1701.to_523(0.0) for _ in range(5))
    for o in template["outputs"].values():
        p = o["biquad_params"][o.get("fixed", 0)]
        data[4 * p:4 * p + 20] = zero
    pm.data = bytes(data)
    return eeprom.build(msgs, tail=image[end:])


def classify(s, names, log=print):
    """Per output (DAC order): 'tweeter', 'bass', 'sub' or 'none', plus the
    measured treble balance. s: a run.Session on the probe engine."""
    from .run import F, FS, PROBE_DB, PROBE_HZ

    def sweep(names_, filters):
        settings = {o: Way(filters, PROBE_DB) for o in names_}
        ir, pos = s.stream([[o] for o in names_], settings)
        res = {}
        for o, p in zip(names_, pos):
            h = bq.db(measure.gated_response(ir, p, F, 10.0) / settings[o].response(F))
            nz = bq.db(measure.gated_response(ir, p - int(0.2 * FS), F, 10.0) / settings[o].response(F))
            res[o] = (h, nz)
        return res

    hp = [bq.highpass(PROBE_HZ, 0.5412), bq.highpass(PROBE_HZ, 1.3066)]
    out, treble = {}, {}
    for o, (h, nz) in sweep(names, hp).items():
        lf = float(np.median(h[(F >= 250) & (F <= 500)]))
        hf = float(np.median(h[(F >= 3000) & (F <= 8000)]))
        noise = float(np.median(nz[(F >= 250) & (F <= 8000)]))
        treble[o] = hf - lf
        out[o] = ("tweeter" if hf - lf > TWEETER_DB else "bass") if max(lf, hf) > noise + ALIVE_DB else None
    quiet = [o for o in names if out[o] is None]
    if quiet:   # no treble at all: not a tweeter, so a bass sweep is safe
        lp = [bq.highpass(25.0), bq.lowpass(150.0, 0.5412), bq.lowpass(150.0, 1.3066)]
        for o, (h, nz) in sweep(quiet, lp).items():
            lo = float(np.median(h[(F >= 40) & (F <= 120)]))
            noise = float(np.median(nz[(F >= 40) & (F <= 120)]))
            out[o] = "sub" if lo > noise + ALIVE_DB else "none"
    return [out[o] for o in names], [treble[o] for o in names]


def _fit(heard, treble):
    """The engine whose outputs match what was heard (4 DACs), or None.
    A passive sub driver also answers above 300 Hz: 'bass' counts as a sub
    only when it has almost no treble."""
    def ok(h, w, t):
        return h == w or (h == "bass" and w == "sub" and t < SUB_TREBLE_DB)

    def sub_like_as_bass(stem):     # prefer reading a dull driver as the sub
        return sum(h == w == "bass" and t < SUB_TREBLE_DB for h, w, t in zip(heard, expected(stem), treble))

    fits = [stem for stem in LIBRARY
            if all(ok(h, w, t) for h, w, t in zip(heard, expected(stem) + ["none"] * 4, treble))]
    return min(fits, key=sub_like_as_bass, default=None)


def match(heard, treble):
    """(engine stem, None) or (None, plain-words reason)."""
    heard = list(heard) + ["none"] * (4 - len(heard))
    treble = list(treble) + [0.0] * (4 - len(treble))
    stem = _fit(heard, treble)
    if stem:
        return stem, None
    found = "; ".join(f"output {i + 1}: {WHAT[h]}" for i, h in enumerate(heard) if h != "none")
    if not found:
        return None, ("No sound from any output. Check the speaker wires, that the speaker is on, and "
                      "that this computer's sound goes to it.")
    for i in range(4):                      # two wires swapped: say which
        for j in range(i + 1, 4):
            if heard[i] == heard[j]:
                continue
            sw, tr = list(heard), list(treble)
            sw[i], sw[j], tr[i], tr[j] = sw[j], sw[i], tr[j], tr[i]
            stem = _fit(sw, tr)
            if stem:
                return None, (f"Dialed heard {found}. This looks like {DESCRIBE[stem]} with two wires "
                              f"swapped: {WHAT[heard[i]]} is on output {i + 1} and {WHAT[heard[j]]} on "
                              f"output {j + 1}. Swap those two wires, then start again.")

    def cost(stem):
        want = expected(stem) + ["none"] * (4 - len(LIBRARY[stem]))
        return sum(h != w and not (h == "bass" and w == "sub") for h, w in zip(heard, want))

    best = min(LIBRARY, key=cost)
    need = "; ".join(f"output {i + 1}: {WHAT[w]}" for i, w in enumerate(expected(best)))
    return None, (f"Dialed heard {found}. That isn't a layout it knows. If this is {DESCRIBE[best]}, "
                  f"wire it as {need}. Then start again.")


def detect(board_cls, usbi, folder, current_image, session, log=print):
    """Find the layout. Returns (engine stem, template path, reason).
    board_cls(template, usbi) makes a Board; session(board) a run.Session
    with its level set. The board's own program is running again after."""
    engines = available(folder)
    stem = probe_engine(engines)
    if stem is None:
        return None, None, "No Dialed engines are installed with the app (see ENGINES.md)."
    probe = board_cls(engines[stem], usbi)
    image = (engines[stem].parent / probe.t["image"]).read_bytes()
    log("Listening for what's connected: a quiet test sound on each output, deep bass filtered out.")
    probe.load_live(muted_image(image, probe.t))
    try:
        heard, treble = classify(session(probe), LIBRARY[stem], log)
    finally:
        probe.load_live(current_image)          # the board's own program, as it was
    found, why = match(heard, treble)
    if found is None:
        return None, None, why
    if found not in engines:
        return found, None, (f"This looks like {DESCRIBE[found]}, but the '{found}' engine isn't installed "
                             "with the app yet (see ENGINES.md).")
    log(f"Found {DESCRIBE[found]}.")
    return found, engines[found], None


SETUP_PROMPT = ("Put the mic about 1 m in front of the speaker, pointing at it (with two speakers: "
                "in the middle between them)")


def auto_setup(usbi, folder, image, record, out_dev, in_dev, cal=None, ask=input, log=print,
               move=None, level_fn=None, install=None, backup_dir="backups"):
    """The engine to tune with: the board's own if it's a custom engine
    (left exactly as is), else the library engine that fits the wiring,
    installed after a yes. Returns a template path; raises RuntimeError
    with a plain-words reason. install(board, image, text) -> bool, by
    default engine.install with ask."""
    from . import audio, engine
    from .board import Board
    from .run import Session
    known = engine.find_template(image, folder)
    if known is not None and known.stem not in LIBRARY:
        return known                            # a custom engine (e.g. Pria's): never swapped
    (move or (lambda *a: None))("setup")
    ask(SETUP_PROMPT + ". Press Enter.")
    level_fn = level_fn or (lambda: audio.auto_level(out_dev, in_dev, record=record, log=log))

    def session(board):
        s = Session(board, record, out_dev, in_dev, cal, None, log)
        s.level, _ = level_fn()
        return s

    stem, path, why = detect(Board, usbi, folder, image, session, log)
    if path is None:
        raise RuntimeError(why)
    if known is not None and known.stem == stem:
        log("The board is already set up for it.")
        return known
    board = Board(path, usbi)
    new = (path.parent / board.t["image"]).read_bytes()
    text = (f"Dialed found {DESCRIBE[stem]}. It will back up the speaker's current program, then set "
            "the board up for this layout. You can put the old program back any time.")
    if install is None:
        log(text)
        ok = engine.install(board, new, ask=ask, log=log, backup_dir=backup_dir) is not None
    else:
        ok = install(board, new, text)
    if not ok:
        raise RuntimeError("Nothing changed: the speaker is exactly as it was. Dialed needs its engine "
                           "for this layout to tune it.")
    return path
