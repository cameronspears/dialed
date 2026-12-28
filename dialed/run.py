"""Guided measure-and-tune run for any speaker layout. Plug and play: no
choices, just mic moves.

  1. Safety: every output is probed at low level with the bass filtered
     out, so a miswired tweeter is caught before it gets a full sweep.
  2. Box: mic at the woofer cone; the box type (sealed / ported) sets the
     bass protection and how deep room EQ may go. Then the bass driver's
     real clean limit is measured with short rising tone bursts (engines
     with the bass-dynamics cells), for the limiter and loudness.
  3. Speaker lab at 1 m: 7 directions (on-axis, above/below, both sides).
     Each driver is swept on its own in one stream (tweeter protected).
     One optimiser designs crossovers, EQ, levels, polarity and delays for
     a flat listening window. A second speaker of a stereo pair is
     measured on-axis and gets its own design.
  4. Closed loop: re-measure with the new tuning, refine if needed.
  5. Seat: 5 positions. Left/right level and timing, subwoofer crossover,
     delay, polarity and level, room bass correction; then verified.
     Bass dynamics: excursion limiter on the deep bass only, loudness
     lift at low volume (see dynamics.py).
  6. You listen; it saves to the speaker only if you say yes. A report
     compares the result with the speaker's previous tuning.

Before step 1, without --template: the wiring is detected and the matching
engine installed after a yes (layout.py); a custom engine is kept as is.

Run:  python -m dialed.run --cal <umik 0-degree file> [--cal90 <90-degree file>] [--template <engine.json>]
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np

from . import audio, biquad as bq, design, dynamics as dy, measure, recovery, roomdiag, seat, topology, xover
from .board import Board
from .design import Way

F = measure.log_freqs(20, 20000, 48)
FS = measure.FS
SWEEP_S, GAP_S = 3.0, 1.5
# measurement guard per role: high-pass (Hz) and level (dB) while drivers play raw
GUARD = {"tweeter": (1200.0, -10.0), "mid": (150.0, -6.0), "full": (60.0, 0.0), "woofer": (20.0, 0.0),
         "sub": (15.0, 0.0)}
PROBE_HZ, PROBE_DB = 300.0, -20.0          # wiring probe: no deep bass, low level
SEAT_POSITIONS = 5
SPLICE = True                               # near-field bass joined to the 1 m data
DISTORTION_LIMIT_DB = -30.0                # 3 %
NAMES = {"main": "speaker", "L": "left speaker", "R": "right speaker", "C": "centre speaker",
         "sub": "subwoofer"}

DIRECTION_PROMPTS = {
    "0": "Mic 1 m straight in front of the {spk}, at the height between its drivers, "
         "pointing at it",
    "V10": "Raise the mic 18 cm (still 1 m away, still pointing at the speaker)",
    "V-10": "Lower the mic to 18 cm BELOW the starting height",
    "H15": "Back to the starting height. Move the mic 26 cm to the speaker's left, "
           "keeping it 1 m from the speaker",
    "H-15": "Move the mic to 26 cm on the speaker's right, still 1 m away",
    "H30": "Move the mic to 50 cm on the speaker's left, still 1 m away",
    "H-30": "Move the mic to 50 cm on the speaker's right, still 1 m away",
}
NEAR_PROMPT = ("Put the mic about 1 cm from the centre of the {spk}'s {role} (almost touching), "
               "pointing at it")
SEAT_PROMPT = ("Mic at your listening seat, ear height, pointing at the ceiling. Position {k} of "
               "{n}: {where}")
SEAT_WHERE = ["centre of your head position", "15 cm left", "15 cm right", "15 cm forward",
              "15 cm back"]


def spk_name(s):
    return NAMES.get(s, f"speaker '{s}'")


class Session:
    def __init__(self, board, record, out_dev, in_dev, cal, cal90, log, event=None):
        self.b, self.record, self.out, self.inp = board, record, out_dev, in_dev
        self.cal, self.cal90 = cal, (cal90 if cal90 is not None else cal)
        self.log = log
        self.event = event
        self.level = None

    def apply(self, out, way):
        self.b.write_way(out, way.biquads, way.gain_db, way.invert)
        self.b.set_delay(out, way.delay_samples)

    def stream(self, groups, settings, extra_db=0.0):
        """One sweep per group of outputs, the rest silent, all in one
        recording so their relative timing survives the audio link.
        Returns the impulse response and each group's impulse position."""
        sweep = measure.log_sweep(20, 20000, SWEEP_S)
        lvl = self.level + extra_db
        stream, starts = measure.build_stream(sweep, len(groups), level_db=lvl, gap_seconds=GAP_S)

        def play(g):
            for o in self.b.outputs:
                if o not in groups[g]:
                    self.b.mute(o)
            for o in groups[g]:
                self.apply(o, settings[o])

        play(0)
        events = [(starts[g] / FS - GAP_S / 2, (lambda g=g: play(g))) for g in range(1, len(groups))]
        rec = self.record(stream.sum(axis=1), self.out, self.inp, events=events)
        ir = measure.deconvolve(rec, sweep) / 10 ** (lvl / 20)
        first = measure.find_latency(ir[:starts[1]] if len(groups) > 1 else ir)
        pos = measure.split_impulses(ir, starts, first)
        if self.event:      # the app draws each measurement as it lands
            self.event("stream", ir=ir, pos=pos, groups=groups)
        return ir, pos

    def driver(self, ir, p, gate, way, guard_hz=None, cal=None):
        """One driver's response with the applied filters divided out."""
        h = measure.gated_response(ir, p, F, gate) / way.response(F)
        if guard_hz:
            h = measure.remove_protection(F, h, [], guard_hz)  # extend below the guard
        return audio.apply_calibration(F, h, self.cal if cal is None else cal)

    def mute_others(self, out):
        for o in self.b.outputs:
            if o != out:
                self.b.mute(o)

    def calibrate(self, out, f):
        """Source level -> DSP level (dB). The engine's limiter has a fixed
        threshold inside the DSP: with a big detector gain it caps a quiet
        tone staircase, and where the cap starts pins the offset. The cone
        stays quiet (at most LIMIT_DB - CAL_DETECT_DB at the DAC)."""
        self.mute_others(out)
        self.apply(out, Way([], 0.0))
        self.b.write_dyn(out, dict(detect=[bq.gain(dy.CAL_DETECT_DB)]))
        levels = np.arange(-60.0, 0.1, 2.0)
        sig, n = dy.staircase(f, levels)
        rec = self.record(sig, self.out, self.inp, tail_s=0.3)
        self.b.write_dyn(out, {})
        k = dy.knee(levels, rec, n, f)
        if k > levels[-4]:
            raise RuntimeError("The test signal reaches the speaker's DSP too quietly. Turn the volume of "
                               "this computer's output up to full and run again.")
        return dy.LIMIT_DB - dy.CAL_DETECT_DB - k

    def max_output(self, out, freqs, off, corr):
        """Clean limit per frequency (DAC dBFS at 10 % distortion or 2 dB
        compression). The mic stays well away (1 m or the seat: at the cone
        a measurement mic would clip first); corr refers its readings back
        to the cone. Rising 3 dB steps of 6.5-cycle bursts,
        stopping at the first strain; each frequency starts 9 dB under the
        last one's limit. Returns ({f: dB}, [f never strained])"""
        self.mute_others(out)
        pts, free = {}, []
        start = -30.0
        for f in sorted(freqs, reverse=True):
            L, prev, c0, tries = start, None, None, 0
            while True:
                mac, g = -6.0, L + 6.0 - off
                if g > 23.0:
                    mac, g = L - off - 23.0, 23.0
                if mac > 0:                       # the source can't drive it this hard
                    pts[f] = prev[0] if prev else L
                    break
                self.apply(out, Way([], g))
                sig = dy.burst(f, mac)
                h1, thd, pk = dy.analyse_burst(self.record(sig, self.out, self.inp, tail_s=0.3), sig, f,
                                               corr=corr)
                c0 = h1 - L if c0 is None else c0
                comp = c0 - (h1 - L)
                if pk > 0.9:                      # mic at its own limit: stop here, cautious
                    pts[f] = L
                    break
                if thd > dy.THD_LIMIT_DB or comp > dy.COMPRESSION_LIMIT_DB:
                    if prev is None and tries < 3:
                        L, c0, tries = L - 9, None, tries + 1
                        continue
                    if prev is None:
                        pts[f] = L - 3
                    elif thd > dy.THD_LIMIT_DB:
                        pts[f] = prev[0] + 3 * float(np.clip((dy.THD_LIMIT_DB - prev[1]) / (thd - prev[1]), 0, 1))
                    else:
                        pts[f] = L - 1.5
                    break
                if L >= 0:
                    pts[f] = dy.UNBOUNDED_DB
                    free.append(f)
                    break
                prev, L = (L, thd), L + 3
            start = min(pts[f], 0.0) - 9
        self.b.mute(out)
        return pts, free

    def check_distortion(self, ir, pos, gate, outs, roles, fcs):
        notes = []
        edges = [100.0] + [fc for fc in fcs] + [10000.0]
        for k, (o, r) in enumerate(zip(outs, roles)):
            hd = measure.harmonic_distortion(ir, pos[k], F, SWEEP_S, gate_ms=gate)
            lo = edges[k] * (1.5 if k else 1.0)
            m = (F >= max(lo, 1000 / gate * 1.2)) & (F <= edges[k + 1])
            if not m.any():
                continue
            worst = max(float(np.max(hd[n][m])) for n in hd)
            if worst > DISTORTION_LIMIT_DB:
                notes.append(f"{o} ({r}) distortion {100 * 10 ** (worst / 20):.1f}% - check for rub/buzz "
                             "or loose parts; results there may be less exact")
        return notes


def probe(s, outputs, first_speaker, ask):
    """Low-level sweep per output with the deep bass filtered out (safe for
    any driver). Stops on silent outputs, a tweeter where a bigger driver is
    expected (it would get a full-range sweep) and swapped speakers."""
    names = list(outputs)
    hp = [bq.highpass(PROBE_HZ, 0.5412), bq.highpass(PROBE_HZ, 1.3066)]
    settings = {o: Way(hp, PROBE_DB) for o in names}
    ir, pos = s.stream([[o] for o in names], settings)
    gate = 10.0
    res, notes = {}, []
    for o, p in zip(names, pos):
        h = bq.db(measure.gated_response(ir, p, F, gate) / settings[o].response(F))
        noise = bq.db(measure.gated_response(ir, p - int(0.2 * FS), F, gate) / settings[o].response(F))
        lf = float(np.median(h[(F >= 250) & (F <= 500)]))
        hf = float(np.median(h[(F >= 3000) & (F <= 8000)]))
        nz = float(np.median(noise[(F >= 250) & (F <= 8000)]))
        res[o] = dict(treble=hf - lf, alive=max(lf, hf) > nz + 15, t=seat.arrival(ir, p))
    for o, r in res.items():
        role = outputs[o]["role"]
        if not r["alive"]:
            if role == "sub":
                notes.append(f"{o}: no sound above {PROBE_HZ:.0f} Hz from the subwoofer (fine if its "
                             "amp has its own low-pass).")
                continue
            raise RuntimeError(f"No sound from output {o} ({role}). Check its wiring and try again.")
    # A tweeter is far stronger in the treble than in the 250-500 Hz band; any
    # bigger driver is not. Within one speaker the tweeter must be the most
    # treble-heavy output by a clear margin; a lone driver must not be one.
    for spk, outs in topology.speakers(outputs).items():
        live = [o for o in outs if res[o]["alive"]]
        tw = [o for o in live if outputs[o]["role"] == "tweeter"]
        for o in live:
            if o in tw:
                bad = [x for x in live if x not in tw and res[x]["treble"] > res[o]["treble"] - 6]
            else:
                bad = [o] if not tw and res[o]["treble"] > 15 else []
            if bad:
                raise RuntimeError(f"Output {bad[0]} should drive a {outputs[bad[0]]['role']} but sounds "
                                   "like a tweeter (or the tweeter is on another output). Check the "
                                   "speaker wiring before going on.")
    near = [res[o]["t"] for o in names if outputs[o]["speaker"] == first_speaker and res[o]["alive"]]
    for o in names:
        spk = outputs[o]["speaker"]
        if spk not in (first_speaker, "sub") and outputs[o]["role"] != "sub" and res[o]["alive"] \
                and res[o]["t"] < min(near) + 0.0005 * FS:
            raise RuntimeError(f"The {spk_name(spk)} answers first although the mic is at the "
                               f"{spk_name(first_speaker)}: the speakers seem swapped. Check the wiring.")
    return notes


def _flatness(db_curve, f1=300, f2=16000):
    s = measure.smooth_db(F, db_curve, 1 / 6)
    m = (F >= f1) & (F <= f2)
    return float(np.ptp(s[m]) / 2)


def _sm_avg(H):
    """Power average over seat positions, in dB."""
    return 10 * np.log10(np.maximum(np.mean(np.abs(H) ** 2, axis=0), 1e-24))


def run(board, record=audio.play_record, out_dev=None, in_dev=None, cal=None, cal90=None,
        ask=input, log=print, backup_dir="backups", report_dir="reports", level_fn=None, move=None,
        sens=None, event=None):
    """event(kind, **data), if given, gets the raw measurements ("stream")
    and the before/after curves ("result") for a front end (ui.py)."""
    recovery.check_pending(backup_dir)
    board.check_program()
    outputs = board.outputs
    plans = topology.plan(outputs)
    spks = topology.speakers(outputs)
    mains = [k for k in spks if k != "sub"]
    has_sub = "sub" in spks
    s = Session(board, record, out_dev, in_dev, cal, cal90, log, event)
    move = move or (lambda *a: None)
    level_fn = level_fn or (lambda: audio.auto_level(out_dev, in_dev, record=record, log=log))
    original = board.snapshot()
    before = board.decode(original)
    fixed = {o: before["chains"][o][:plans[o].n_fixed] for o in outputs}
    protect = {o: [] for o in outputs}

    def meas_way(o):
        role = outputs[o]["role"]
        hz, db = GUARD[role]
        guarded = role in ("tweeter", "mid") or not (fixed[o] or protect[o])
        return Way(fixed[o] + protect[o] + ([bq.highpass(hz)] if guarded else []), db), (hz if guarded else None)

    def say(text, *where):
        move(*where)
        ask(text + ". Press Enter.")

    notes = []
    dyn_outs = [o for o in outputs if board.dyn(o)]
    try:
        for o in dyn_outs:                 # limiter and lift idle while measuring
            board.write_dyn(o, {})
        # 1-2. wiring probe, box type, clean limits ------------------------------
        boxes, near_db, limits, off, near_cone = {}, {}, {}, None, {}

        def probe_limits(spk, there):
            """Clean limits of a speaker's bass driver, mic where `there`
            (its calibrated response at the mic, filters divided out) was taken."""
            low, b = spks[spk][0], boxes[spk]
            lo_f = 0.8 * b["f_limit"] if b["kind"] == "ported" else max(20.0, 0.5 * b["f_limit"])
            fr = [f for f in dy.THIRD_OCTAVES if lo_f <= f <= (125 if spk == "sub" else 200)]
            c_db = measure.smooth_db(F, bq.db(near_cone[spk]), 1 / 3) - measure.smooth_db(F, bq.db(there), 1 / 3)
            log(f"Finding how loud the {outputs[low]['role']} can play cleanly: short bursts, getting loud "
                "for about a minute. It stops at the first sign of strain.")
            pts, free = s.max_output(low, fr, off, lambda f: float(np.interp(np.log(f), np.log(F), c_db)))
            limits[spk] = dict(points=pts, free=free, curve=dy.limit_curve(F, pts, b["kind"] == "ported"))
            strained = {f: v for f, v in pts.items() if f not in free}
            log("Clean limit: " + (", ".join(f"{f:g} Hz {v:+.0f} dBFS" for f, v in sorted(strained.items()))
                                   or "never reached - the amplifier runs out first") + ".")
        for k, spk in enumerate([mains[0]] + (["sub"] if has_sub else [])):
            low = spks[spk][0]
            say(f"Step {1 + k}: " + NEAR_PROMPT.format(spk=spk_name(spk), role=outputs[low]["role"]),
                "near", spk, low)
            for o in outputs:
                s.apply(o, Way([bq.highpass(PROBE_HZ, 0.5412), bq.highpass(PROBE_HZ, 1.3066)], PROBE_DB))
            s.level, _ = level_fn()
            if k == 0:
                notes += probe(s, outputs, mains[0], ask)
                log("Wiring checked: every driver answers on the right output.")
            way, guard = meas_way(low)
            ir, pos = s.stream([[low]], {low: way})
            nf = s.driver(ir, pos[0], 300.0, way)
            boxes[spk] = seat.box_type(F, bq.db(nf))
            b = boxes[spk]
            log(f"{spk_name(spk).capitalize()}: {b['kind']} box, "
                f"{'tuned to' if b['kind'] == 'ported' else 'rolls off below'} {b['f_limit']:.0f} Hz.")
            near_cone[spk] = nf
            if board.dyn(low) and off is None:
                off = s.calibrate(low, float(np.clip(2 * b["f_limit"], 80, 150)))
            if spk == "sub":
                continue
            # near-field of every bass/mid driver: room-free bass for the 1 m design
            near_db[outputs[low]["role"]] = nf
            for o in spks[spk][1:]:
                if outputs[o]["role"] == "tweeter":
                    continue
                say(f"Step {1 + k}: now about 1 cm from the centre of the {outputs[o]['role']}, "
                    "pointing at it", "near", spk, o)
                s.level, _ = level_fn()
                way, _ = meas_way(o)
                ir, pos = s.stream([[o]], {o: way})
                near_db[outputs[o]["role"]] = s.driver(ir, pos[0], 300.0, way)
        for spk in mains + (["sub"] if has_sub else []):
            box = boxes.get(spk, boxes[mains[0]])   # a stereo pair shares one design
            low = spks[spk][0]
            if plans[low].protect:
                protect[low] = box["protect"]
            boxes[spk] = box

        # 3. speaker lab ----------------------------------------------------
        labels = list(DIRECTION_PROMPTS)
        weights = np.ones(len(labels))
        lab, designs = {}, {}
        for m_i, spk in enumerate(mains):
            outs = spks[spk]
            roles = [outputs[o]["role"] for o in outs]
            ways_meas = [meas_way(o) for o in outs]
            settings = {o: w for o, (w, _) in zip(outs, ways_meas)}
            same = m_i > 0 and roles == [outputs[o]["role"] for o in spks[mains[0]]]
            todo = labels[:1] if same else labels
            streams = []
            for k, lab_ in enumerate(todo):
                txt = DIRECTION_PROMPTS[lab_].format(spk=spk_name(spk))
                say(f"Step {3 + m_i}, direction {k + 1} of {len(todo)}: {txt}", "dir", spk, lab_)
                if k == 0:
                    s.level, snr = level_fn()
                    log(f"Test level {s.level:+.0f} dBFS ({snr:.0f} dB above room noise).")
                streams.append(s.stream([[o] for o in outs], settings))
                if k == 0 and m_i == 0 and board.dyn(outs[0]) and off is not None:
                    ir0, pos0 = streams[0]
                    probe_limits(spk, audio.apply_calibration(
                        F, measure.full_response(ir0, pos0[0], F) / settings[outs[0]].response(F), s.cal))
            gate = min(measure.auto_gate_ms(ir, pos[-1]) for ir, pos in streams)
            f_valid = 1000 / gate * 1.2
            log(f"Reflection-free window {gate:.1f} ms (valid above ~{f_valid:.0f} Hz).")
            D = [np.array([s.driver(ir, pos[k], gate, w, g) for ir, pos in streams])
                 for k, (w, g) in enumerate(ways_meas)]
            if same:  # other speaker of the pair: its own on-axis, the pair's directivity
                ref = lab[mains[0]]["D"]
                S3 = xover.smoothing_matrix(F, 1 / 3)
                D = [np.vstack([d[0][None], r[1:] * 10 ** ((xover.sm_db(S3, d[0]) - xover.sm_db(S3, r[0])) / 20)])
                     for d, r in zip(D, ref)]
                gate, f_valid = lab[mains[0]]["gate"], lab[mains[0]]["f_valid"]

            def spliced(Dk, k, f_valid=f_valid, roles=roles, spk=spk):
                """Gated 1 m data below f_valid replaced by the near-field
                (baffle step fitted, port added for a vented box)."""
                nf = near_db.get(roles[k])
                if nf is None or not SPLICE:
                    return Dk
                port = boxes[spk]["f_limit"] if k == 0 and boxes[spk]["kind"] == "ported" else None
                return measure.splice(F, Dk, nf, f_valid, min(2 * f_valid, 700.0), port)[0]
            D = [spliced(d, k) for k, d in enumerate(D)]
            lab[spk] = dict(D=D, gate=gate, f_valid=f_valid, outs=outs, roles=roles, stream0=streams[0])

            f_design = 200.0 if near_db and SPLICE else f_valid   # where the data is valid now

            def design_it(D, outs=outs, roles=roles, f_design=f_design):
                return xover.optimise(F, D, roles, [fixed[o] + protect[o] for o in outs],
                                      [plans[o].n_eq for o in outs], [board.delay_max(o) for o in outs],
                                      labels, weights, f_design)
            ways, info = design_it(D)
            notes += info["warnings"]
            notes += s.check_distortion(*streams[0], gate, outs, roles, info["crossovers_hz"])
            log(f"{spk_name(spk).capitalize()}: crossover {', '.join(f'{f:.0f}' for f in info['crossovers_hz']) or 'none (one driver)'} Hz, "
                f"delays {info['delays']} samples, inverted {[o for o, i in zip(outs, info['inverted']) if i] or 'none'}.")

            # 4. closed loop: re-measure on-axis with the tuning, refine once
            if m_i == 0:
                say(f"Step 3 (check): mic back to the start - {DIRECTION_PROMPTS['0'].format(spk=spk_name(spk))}",
                    "dir", spk, "0")
            for attempt in range(2):
                tuned = dict(zip(outs, ways))
                ir, pos = s.stream([[o] for o in outs], tuned)
                d0 = [s.driver(ir, pos[k], gate, ways[k]) for k in range(len(outs))]
                predicted = bq.db(xover.predict(F, [d[:1] for d in D], ways)[0])
                measured = bq.db(xover.predict(F, [x[None] for x in d0], ways)[0])
                band = (F >= f_valid) & (F <= 16000)
                err = float(np.max(np.abs(measure.smooth_db(F, measured - predicted, 1 / 6)[band])))
                log(f"Check: measured vs predicted within {err:.1f} dB.")
                if err <= 1.0 or attempt:
                    break
                for k in range(len(outs)):
                    D[k][0] = d0[k]       # the drivers as they really behave now
                    D[k] = spliced(D[k], k)
                ways, info = design_it(D)
                log("Refined with the new measurement.")
            designs[spk] = (ways, info)

        for spk in mains[1:]:     # a stereo pair: same box, same limits
            if spk not in limits and mains[0] in limits:
                limits[spk] = limits[mains[0]]

        # bass dynamics plan: the sub crossover (as low as keeps the mains
        # within their clean limit, if any can), then where each bass
        # output's limiter must act. Worst case: full-scale input, the tuned
        # chain, 3 dB for room EQ, the full low-volume lift.
        sources = mains + (["sub"] if has_sub else [])
        lift_max = bq.db(bq.response([bq.lowshelf(dy.LOUD_SHELF_HZ, dy.LOUD_BOOST_DB, 0.5)], F))

        def worst_case(k, extra=()):
            w = meas_way(spks["sub"][0])[0] if k == "sub" else designs[k][0][0]
            return bq.db(bq.response(list(w.biquads) + list(extra), F)) + w.gain_db + 3.0 + lift_max

        fc_sub = seat.sub_crossover(max(boxes[k]["f_limit"] for k in mains)) if has_sub else None
        if has_sub and all(k in limits for k in mains):
            for fc in np.arange(fc_sub, 120.1, 10.0):
                if all(dy.plan_split(F, worst_case(k, bq.lr4_highpass(fc)), limits[k]["curve"]) is None
                       for k in mains):
                    fc_sub = float(fc)
                    break
        split = {}
        for k in sources:
            if board.dyn(spks[k][0]) and k in limits:
                extra = (bq.lr4_lowpass(fc_sub) if k == "sub" else bq.lr4_highpass(fc_sub)) if has_sub else []
                split[k] = dy.plan_split(F, worst_case(k, extra), limits[k]["curve"])
        if len(mains) > 1 and all(k in split for k in mains):   # a pair stays identical
            fs_ = [split[k] for k in mains if split[k]]
            for k in mains:
                split[k] = max(fs_) if fs_ else None

        # 5. seat -------------------------------------------------------------
        seat_set = {}
        for spk in mains:
            seat_set.update(zip(spks[spk], designs[spk][0]))
        for o in spks.get("sub", []):
            seat_set[o] = meas_way(o)[0]
        groups = [spks[k] for k in sources]
        H = {k: [] for k in sources}
        t_arrive = {}
        for k in range(SEAT_POSITIONS):
            say(f"Step {3 + len(mains)}: " + SEAT_PROMPT.format(k=k + 1, n=SEAT_POSITIONS, where=SEAT_WHERE[k]),
                "seat", k)
            if k == 0:
                s.level, _ = level_fn()
            ir, pos = s.stream(groups, seat_set)
            for src, p in zip(sources, pos):
                H[src].append(audio.apply_calibration(F, measure.full_response(ir, p, F), s.cal90))
                if k == 0:
                    t_arrive[src] = seat.arrival(ir, p) - p
            sub_low = spks["sub"][0] if has_sub else None
            if k == 0 and sub_low and board.dyn(sub_low) and off is not None:
                probe_limits("sub", H["sub"][0] / seat_set[sub_low].response(F))
                split["sub"] = dy.plan_split(F, worst_case("sub", bq.lr4_lowpass(fc_sub)), limits["sub"]["curve"])
        H = {k: np.array(v) for k, v in H.items()}
        for k, f_s in split.items():      # the limiter split's phase (whole speaker: woofer + all-pass)
            if f_s:
                H[k] = H[k] * bq.response([bq.allpass(f_s)], F)
        seat_level = s.level

        def headroom(spk, add=0):
            return min(board.delay_max(o) - seat_set[o].delay_samples - add for o in spks[spk]) \
                if all(outputs[o].get("delay") for o in spks[spk]) else 0

        trim = {k: 0.0 for k in sources}
        add = {k: 0 for k in sources}
        if len(mains) > 1:
            t, a, n2 = seat.match_mains(F, {k: H[k] for k in mains}, {k: t_arrive[k] for k in mains},
                                        {k: headroom(k) for k in mains})
            trim.update(t)
            add.update(a)
            notes += n2
            log("Left/right: " + ", ".join(f"{k} {trim[k]:+.1f} dB, +{add[k]} samples" for k in mains) + ".")

        def adjusted(k):
            return H[k] * 10 ** (trim[k] / 20) * np.exp(-2j * np.pi * F * add[k] / FS)

        extra = {k: [] for k in sources}        # filters added at the seat, per source
        sub_info = None
        if has_sub:
            fc = fc_sub
            hp, lp = bq.lr4_highpass(fc), bq.lr4_lowpass(fc)
            M = sum(adjusted(k) for k in mains) * bq.response(hp, F)
            S = H["sub"] * bq.response(lp, F)
            tgt = seat.target(F, _sm_avg(M))
            mh = min(headroom(k, add[k]) for k in mains)
            sub_info = seat.integrate_sub(F, M, S, fc, tgt, board.delay_max(spks["sub"][0]), mh)
            r = sub_info["delay"]
            if r < 0:
                for k in mains:
                    add[k] += -r
            else:
                add["sub"] = r
            trim["sub"] = sub_info["gain_db"]
            sub_info["fc"] = fc
            for k in mains:
                extra[k].append(("sub_hp", hp))
            extra["sub"].append(("lp", lp))
            log(f"Subwoofer: crossover {fc:.0f} Hz, level {trim['sub']:+.1f} dB, delay {abs(r)} samples on "
                f"{'the sub' if r >= 0 else 'the mains'}, polarity {'inverted' if sub_info['invert'] else 'normal'}.")

        def src_resp(k, with_room=True):
            h = adjusted(k)
            if k == "sub" and sub_info and sub_info["invert"]:
                h = -h
            for name, b in extra[k]:
                if with_room or name != "room":
                    h = h * bq.response(b, F)
            return h

        # room EQ. Without a sub: each main on its own response. With one: the
        # sub's EQ on the combined bass, then one mains EQ on what is left,
        # since the seat hears sub and mains summed around the crossover.
        def f_top(k):
            xo = designs[k][1]["crossovers_hz"]
            # the room only dominates below ~300 Hz (Schroeder); above it the
            # speaker's own (anechoic) correction is the right one
            return min(300.0, xo[0] / 1.5) if xo else 300.0

        # cancellation dips (seat nulls, wall bounces): room EQ never boosts into them
        def keep(ks, f_lo):
            return [d["hz"] for d in roomdiag.dips(F, sum(src_resp(j) for j in ks), f_lo)]

        rinfo = {}
        if has_sub:
            fc = sub_info["fc"]
            room, rinfo["sub"] = design.design_room(
                F, _sm_avg(sum(src_resp(j) for j in sources)), n_filters=plans[spks["sub"][0]].room,
                f_max=1.25 * fc, subsonic=False, f_floor=boxes["sub"]["f_limit"],
                keep_dips=keep(sources, boxes["sub"]["f_limit"]))
            extra["sub"].append(("room", room))
            room, ri = design.design_room(
                F, _sm_avg(sum(src_resp(j) for j in sources)), n_filters=min(plans[spks[k][0]].room for k in mains),
                f_max=min(f_top(k) for k in mains), subsonic=False, f_min=0.8 * fc,
                keep_dips=keep(sources, boxes["sub"]["f_limit"]))
            for k in mains:
                extra[k].append(("room", room))
                rinfo[k] = ri
        else:
            for k in mains:
                room, rinfo[k] = design.design_room(F, _sm_avg(src_resp(k)), n_filters=plans[spks[k][0]].room,
                                                    f_max=f_top(k), subsonic=False, f_floor=boxes[k]["f_limit"],
                                                    keep_dips=keep([k], boxes[k]["f_limit"]))
                extra[k].append(("room", room))

        # final settings per output
        final = {}
        for k in sources:
            for i, o in enumerate(spks[k]):
                w = seat_set[o]
                chain = list(w.biquads)
                if i == 0:
                    for _, b in extra[k]:
                        chain += list(b)
                elif plans[o].ap and split.get(k):
                    chain.append(bq.allpass(split[k]))
                inv = w.invert != bool(k == "sub" and sub_info and sub_info["invert"])
                final[o] = Way(chain, w.gain_db + trim[k], w.delay_samples + add[k], inv)
        peak = max(float(np.max(bq.db(bq.response(w.biquads, F)))) + w.gain_db for w in final.values())
        head = -max(peak, 0.0)
        for w in final.values():
            w.gain_db += head
        for o, w in final.items():
            s.apply(o, w)

        pred = {k: src_resp(k) * 10 ** (head / 20) for k in sources}

        # bass dynamics: limiter detector fitted to the measured limit, lift
        dyn_cells, dyn_info = {}, {}
        if dyn_outs and off is not None:
            g_seat = float(np.median(bq.db(sum(pred[k][0] for k in sources))[(F > 300) & (F < 3000)])) - off
            lift, loud_det = dy.loudness(g_seat, sens)
            # three different tracks (other notes, kicks, tempos): one alone over-fits
            track = np.concatenate([dy.test_track(seed=s_) for s_ in (1, 2, 3)])
            for k in sources:
                low = spks[k][0]
                if not board.dyn(low):
                    continue
                f_s, info = split.get(k), {}
                cells = dict(loud=lift, loud_detect=loud_det)
                chain = list(final[low].biquads) + [bq.gain(final[low].gain_db)]
                if f_s:
                    lm = limits[k]["curve"]
                    w_det, e_lo, e_hi = dy.design_detector(F, lm, f_s, len(board.dyn(low)["detect"]))
                    cells.update(lo=bq.lr4_lowpass(f_s), hi=bq.lr4_highpass(f_s), detect=w_det)
                    cells["detect"], cone_peak = dy.tighten(F, lm, chain, cells, track=track)
                    probe_f = sorted(limits[k]["points"])
                    worst = dy.steady_check(F, chain, dict(cells, loud=[]), lm, probe_f)
                    g = dy.limiter_gain(dy.filt(cells["detect"], dy.filt(cells["lo"], dy.filt(chain, track))))
                    info = dict(split_hz=round(f_s), steady_worst_vs_limit_db=round(worst, 1),
                                music_peak_vs_limit_db=round(20 * np.log10(cone_peak), 1),
                                full_volume_bass_cut_max_db=round(float(-20 * np.log10(g.min())), 1),
                                full_volume_limiting_pct=round(float(np.mean(g < 0.99) * 100), 1))
                    if worst > 0.5:
                        notes.append(f"{low}: the limiter fit leaves {worst:.1f} dB over the clean limit at "
                                     "some frequency; turn down if the bass sounds strained.")
                    cut = info["full_volume_bass_cut_max_db"]
                    log(f"{low}: deep-bass limiter below {f_s:.0f} Hz. Full volume on bass-heavy music: "
                        + (f"up to {cut:.0f} dB off the deepest bass on peaks" if cut >= 0.5 else
                           "it barely acts (it is there for extreme material)")
                        + f"; nothing above {f_s:.0f} Hz is touched.")
                else:
                    info = dict(split_hz=None)
                    log(f"{low}: the amplifier can't push it past its clean limit; no limiter needed.")
                if k in limits:
                    info["clean_limit_dbfs"] = {f"{f:g}": round(v, 1) for f, v in sorted(limits[k]["points"].items())}
                dyn_cells.update({o: cells for o in spks[k] if board.dyn(o)})
                dyn_info[k] = info
            for o, c in dyn_cells.items():          # the check below runs with the lift off
                board.write_dyn(o, dict(c, loud=[]))
            lifts = {spl: round(dy.lift_db(spl), 1) for spl in (50, 60, 70, 80)}
            dyn_info["loudness_lift_at_40hz_db"] = {f"{k} dB SPL": v for k, v in lifts.items()}
            if sens is None:
                notes.append("No mic sensitivity in the calibration file: the low-volume bass lift is set "
                             "to fade by about full volume, not by a measured 80 dB SPL.")
            log("Low-volume bass lift at 40 Hz: " + ", ".join(f"+{v:.0f} dB at {k} dB" for k, v in lifts.items())
                + " (SPL at your seat).")
        elif not dyn_outs:
            notes.append("This engine has no bass-dynamics cells, so no measured limiter or low-volume lift. "
                         "Any limiters it has stay exactly as they are.")
        say(f"Step {3 + len(mains)} (check): mic back to the centre of your seat", "seat", 0)
        s.level = seat_level
        ir, pos = s.stream([list(final)], final)
        centre_after = bq.db(audio.apply_calibration(F, measure.full_response(ir, pos[0], F), s.cal90))
        # the check stream has its own clock: compare levels, not phase
        predicted_centre = bq.db(sum(pred[k][0] for k in sources))
        m = (F > 30) & (F < 300)
        check = float(np.max(np.abs(measure.smooth_db(F, centre_after - predicted_centre, 1 / 3)[m])))
        log(f"Check at seat centre: measured vs predicted within {check:.1f} dB.")
        for o, c in dyn_cells.items():
            board.write_dyn(o, c)
        seat_before = _sm_avg(sum(H[k] for k in sources))
        seat_after = _sm_avg(sum(pred[k] for k in sources)) - head
        target = seat.target(F, seat_before)
        f_low = rinfo["sub" if has_sub else mains[0]]["f_low"]
        bass = (F >= max(f_low * 1.2, 30)) & (F <= 300)
        dev_before = measure.smooth_db(F, seat_before, 1 / 3)[bass] - target[bass]
        dev_after = measure.smooth_db(F, seat_after, 1 / 3)[bass] - seat.target(F, seat_after)[bass]
        log(f"Room bass: worst peak {dev_before.max():+.1f} -> {dev_after.max():+.1f} dB "
            f"(gain trim {head:.1f} dB).")
        used = {tuple(p) for k in rinfo for p in rinfo[k]["room_eq"]}
        room_story = roomdiag.diagnose(F, sum(pred[k] for k in sources), sorted(used), f_low,
                                       min(f_top(k) for k in mains))
        for line in [x["text"] for x in room_story["fixed"] + room_story["left"]] + [room_story["tip"]]:
            if line:
                log("    " + line)

        # 6. report + save ----------------------------------------------------
        S6 = xover.smoothing_matrix(F, 1 / 6)
        L0 = lab[mains[0]]
        ways0 = designs[mains[0]][0]
        new_sum = xover.predict(F, L0["D"], ways0)
        old_ways = [Way(before["chains"][o], 0.0, delay_samples=before["delays"][o]) for o in L0["outs"]]
        old_sum = xover.predict(F, L0["D"], old_ways)
        summary = dict(
            layout={k: [f"{o} ({outputs[o]['role']})" for o in v] for k, v in spks.items()},
            boxes={k: dict(kind=b["kind"], f_limit_hz=round(b["f_limit"])) for k, b in boxes.items()},
            crossovers_hz={k: [round(f) for f in designs[k][1]["crossovers_hz"]] for k in mains},
            delays={o: w.delay_samples for o, w in final.items()},
            inverted=[o for o, w in final.items() if w.invert],
            stereo_trim_db={k: round(trim[k], 2) for k in mains} if len(mains) > 1 else None,
            sub=dict(crossover_hz=round(sub_info["fc"]), gain_db=round(sub_info["gain_db"], 1),
                     delay=sub_info["delay"], inverted=sub_info["invert"]) if sub_info else None,
            gate_ms=round(L0["gate"], 1), test_level_dbfs=seat_level, valid_above_hz=40 if near_db else round(L0["f_valid"]),
            near_field_splice=sorted(near_db),
            crossover_slopes_db_oct={k: designs[k][1]["slopes"] for k in mains},
            bass_dynamics=dyn_info or None, source_to_dsp_db=None if off is None else round(off, 1),
            seat_positions=SEAT_POSITIONS, seat_check_db=round(check, 2),
            speaker_shown=spk_name(mains[0]),
            listening_window_flatness_db=dict(before=_flatness(xover.lw_db(S6, old_sum, weights)),
                                              after=_flatness(xover.lw_db(S6, new_sum, weights))),
            on_axis_flatness_db=dict(before=_flatness(bq.db(old_sum[0])), after=_flatness(bq.db(new_sum[0]))),
            room_bass_worst_peak_db=dict(before=float(dev_before.max()), after=float(dev_after.max())),
            room=room_story,
            notes=notes)
        lw = summary["listening_window_flatness_db"]
        log(f"Listening window flatness 300 Hz-16 kHz: previous tuning +-{lw['before']:.1f} dB, "
            f"new +-{lw['after']:.1f} dB.")
        for n in notes:
            log("Note: " + n)
        _write_report(report_dir, summary, labels, old_sum, new_sum, seat_before, seat_after, target)
        if event:
            event("result", summary=summary, F=F, lw_before=xover.lw_db(S6, old_sum, weights),
                  lw_after=xover.lw_db(S6, new_sum, weights), seat_before=seat_before,
                  seat_after=seat_after, target=target)

        answer = ask("Last step: the new tuning is playing. Listen. Save it to the speaker? [y/N] ")
        if answer.strip().lower() == "y":
            pages = board.save(backup_dir)
            log(f"Saved ({pages} memory pages changed, verified). It stays after power-off.")
            return "saved", summary
        board.restore(original)
        log("Not saved. Dialed checked the previous live tuning.")
        return "discarded", summary
    except BaseException:
        board.restore(original)
        log("Stopped. Dialed checked the live tuning. Start again to check the saved program.")
        raise


def _write_report(report_dir, summary, labels, old_sum, new_sum, seat_before, seat_after, target):
    out = Path(report_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (out / f"tuning-{stamp}.json").write_text(json.dumps(summary, indent=2, default=float))
    try:
        from .report import plot
        plot(out / f"tuning-{stamp}.png", F, labels, old_sum, new_sum, seat_before, seat_after, target, summary)
    except ImportError:
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    root = Path(__file__).resolve().parent.parent
    ap.add_argument("--template", help="engine template (default: found from the board's program)")
    ap.add_argument("--cal", help="UMIK calibration file, 0 degree (strongly recommended)")
    ap.add_argument("--cal90", help="UMIK 90-degree calibration file, for the seat measurements")
    ap.add_argument("--out", help="speaker output device (name part)")
    ap.add_argument("--mic", help="mic input device (name part)")
    ap.add_argument("--json", action="store_true", help="talk JSON lines on stdin/stdout (the desktop app)")
    ap.add_argument("--demo", metavar="LAYOUT", help="with --json: run against a simulated speaker")
    a = ap.parse_args()
    if a.json:
        from . import ui
        raise SystemExit(ui.main(demo=a.demo, cal=a.cal, cal90=a.cal90, out=a.out, mic=a.mic,
                                 template=a.template))

    from .usbi import USBi
    usbi = USBi()
    result = recovery.recover(usbi, root / "backups")
    if result:
        print(result.title, result.text)
        return
    out_dev, out_name = audio.find_device("output", [a.out] if a.out else ["KABD", "Dayton"])
    in_dev, in_name = audio.find_device("input", [a.mic] if a.mic else ["UMIK"])
    if out_dev is None or in_dev is None:
        import sounddevice as sd
        print(sd.query_devices())
        raise SystemExit("Couldn't find the speaker output or the UMIK mic. Connect them "
                         "(or pass --out / --mic with part of the device name).")
    print(f"Speaker: {out_name}   Mic: {in_name}")
    cal = audio.load_calibration(a.cal) if a.cal else None
    cal90 = audio.load_calibration(a.cal90) if a.cal90 else None
    sens = audio.read_sensitivity(a.cal) if a.cal else None
    if cal is None:
        print("No mic calibration file: results above ~10 kHz will be less accurate.")
    template = a.template
    if not template:
        # find the wiring and the engine for it (a custom engine is kept as is)
        from .board import read_eeprom
        from .layout import auto_setup
        try:
            template = auto_setup(usbi, root / "templates", read_eeprom(usbi), audio.play_record, out_dev,
                                  in_dev, cal=cal, backup_dir=str(root / "backups"))
        except RuntimeError as e:
            raise SystemExit(str(e))
        print(f"Engine: {template.stem}")
    run(Board(template, usbi), out_dev=out_dev, in_dev=in_dev, cal=cal, cal90=cal90,
        backup_dir=str(root / "backups"), report_dir=str(root / "reports"), sens=sens)


if __name__ == "__main__":
    main()
