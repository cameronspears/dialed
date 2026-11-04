"""Rehearse full runs on every speaker layout and judge them on the truth.

Run: .venv/bin/python tests/test_layouts.py [layout name]
"""
import os
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import sim_world as sw  # noqa: E402
import speaker_model as sp  # noqa: E402
from dialed import biquad as bq, eeprom, measure, run, topology, xover  # noqa: E402

FS = bq.FS


def true_lw(world, spk, f2=16000, f1=300):
    F = run.F
    S6 = xover.smoothing_matrix(F, 1 / 6)
    outs = [o for o, v in world.sys.outputs.items() if v[0] == spk]
    sums = np.array([world.response(F, ("dir", spk, lab), outs) / sp.reflections(F) for lab in sp.DIRECTIONS])
    lw = xover.lw_db(S6, sums, np.ones(len(sums)))
    m = (F >= f1) & (F <= f2)
    return float(np.ptp(lw[m]) / 2)


def true_seat(world, system):
    """Power-averaged truth at the seat, and per-source responses at the centre."""
    F = run.F
    st = world.b.decode(world.b.snapshot())
    per = {}
    for spk in system.boxes:
        outs = [o for o, v in system.outputs.items() if v[0] == spk]
        per[spk] = [sum(world.out_resp(F, o, st) * world.transfer(F, o, ("seat", k)) for o in outs)
                    for k in range(run.SEAT_POSITIONS)]
    return per


def a_weighted_rms(p):
    """RMS after IEC 61672 A-weighting."""
    P = np.fft.rfft(p)
    f = np.maximum(np.fft.rfftfreq(len(p), 1 / run.FS), 1e-3)
    f2 = f * f
    a = (12194 ** 2 * f2 ** 2) / ((f2 + 20.6 ** 2) * np.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2)) * (f2 + 12194 ** 2))
    return float(np.sqrt(np.mean(np.fft.irfft(P * a * 10 ** (2.0 / 20), len(p)) ** 2)))


def check_dynamics(world, system, summary):
    """Truth for the bass dynamics: the cone at full volume on bass-heavy
    music, with and without the limiter, and the low-volume lift."""
    from dialed import dynamics as dy
    b = world.b
    dyn = [o for o in b.outputs if b.dyn(o)]
    if not dyn:
        return
    # full volume (0 dBFS into the DSP) on music Dialed did not tune with
    track = np.concatenate([dy.test_track(5, seed=s_) for s_ in (7, 8, 9)]) * 10 ** (-system.in_gain_db / 20)
    world.move("seat", 0)
    world.acoustic(track)
    on = dict(world.last_excursion)
    saved = {o: b.decode(b.snapshot())["dyn"][o] for o in dyn}
    for o in dyn:
        b.write_dyn(o, dict(saved[o], detect=[]))
    world.acoustic(track)
    off = dict(world.last_excursion)
    for o in dyn:
        b.write_dyn(o, saved[o])
    for o in dyn:
        print(f"  TRUE {o} cone at full volume: {on[o]:.2f} x Xmax with the limiter, {off[o]:.2f} without")
        assert on[o] <= 1.0, f"{o} limiter lets the cone past Xmax"
    # lift: programs at known seat levels (full lift, fading, gone), the
    # engine's steady lift at 40 Hz vs the intended one
    st = b.decode(b.snapshot())["dyn"][dyn[0]]
    s40 = bq.response(st["loud"], np.array([40.0]))[0]
    for lvl in (-40, -20, 0):
        x = dy.test_track(6) * 10 ** (lvl / 20)
        spl = world.spl(a_weighted_rms(world.acoustic(x)))   # listening level as a sound meter reads it
        g = float(np.median(dy.loud_gain(dy.filt(st["loud_detect"], x * 10 ** (system.in_gain_db / 20)))[len(x) // 2:]))
        got, want = float(bq.db(1 + g * s40)), dy.lift_db(spl)
        print(f"  TRUE low-volume lift at {spl:.0f} dBA: +{got:.1f} dB at 40 Hz (law says +{want:.1f})")
        assert abs(got - want) < 2.0


def run_layout(name):
    system = sw.SYSTEMS[name]
    with tempfile.TemporaryDirectory() as tmp:
        img, usbi, board, world = sw.make(system, tmp)
        t0 = time.time()
        result, summary = run.run(board, record=world.record, ask=lambda p: world.ask(p, "y"),
                                  log=lambda s: print("   ", s), backup_dir=tmp, report_dir=tmp,
                                  level_fn=lambda: (-20.0, 60.0), move=world.move, sens=system.sens_db)
        assert result == "saved"
        F = run.F
        mains = [k for k in system.boxes if k != "sub"]
        for spk in mains:
            # a lone full-range cone beams above ~10 kHz: no EQ can fix its +-30 degree output
            f2 = 10000 if any(r == "full" for s_, _, r in system.outputs.values() if s_ == spk) else 16000
            dev = true_lw(world, spk, f2)
            print(f"  TRUE {spk} listening window 300 Hz-{f2 // 1000} kHz: +-{dev:.2f} dB "
                  f"(to 16 kHz +-{true_lw(world, spk):.2f}; from 150 Hz +-{true_lw(world, spk, f2, 150):.2f})")
            assert dev < 1.5, (spk, dev)
        per = true_seat(world, system)
        tot = [sum(per[k][i] for k in per) for i in range(run.SEAT_POSITIONS)]
        avg = measure.average_positions([bq.db(t) for t in tot])
        tgt = run.seat.target(F, avg)
        f_lo = 1.2 * max(summary["boxes"][k]["f_limit_hz"] for k in summary["boxes"]
                         if k == "sub" or "sub" not in summary["boxes"])
        bass = (F >= max(f_lo, 30)) & (F <= 300)
        peak = float(np.max((measure.smooth_db(F, avg, 1 / 3) - tgt)[bass]))
        print(f"  TRUE seat bass worst peak: {peak:+.1f} dB (run said {summary['room_bass_worst_peak_db']['after']:+.1f})")
        assert peak < 3.0, peak
        if len(mains) > 1:  # left/right arrive together and equally loud at the centre
            ta = {k: sw_arrival(world, system, k) for k in mains}
            lv = {k: float(np.mean(bq.db(per[k][0])[(F > 500) & (F < 4000)])) for k in mains}
            print(f"  TRUE L/R at centre: time diff {abs(ta[mains[0]] - ta[mains[1]]) * 1000 / FS:.2f} ms, "
                  f"level diff {abs(lv[mains[0]] - lv[mains[1]]):.2f} dB")
            assert abs(ta[mains[0]] - ta[mains[1]]) < 3, ta
            assert abs(lv[mains[0]] - lv[mains[1]]) < 1.0, lv
        if "sub" in system.boxes:
            fc = summary["sub"]["crossover_hz"]
            band = (F >= fc / 2) & (F <= fc * 2)
            M = np.array([sum(per[k][i] for k in mains) for i in range(run.SEAT_POSITIONS)])
            S = np.array(per["sub"])
            apart = np.mean(np.abs(M) ** 2 + np.abs(S) ** 2, axis=0)[band]
            both = np.mean(np.abs(M + S) ** 2, axis=0)[band]
            loss = float(np.mean(10 * np.log10(apart / both)))
            print(f"  TRUE sub/mains summing around {fc} Hz: {-loss:+.1f} dB vs power sum (>0 = adding up)")
            assert loss < 1.0, loss
        check_dynamics(world, system, summary)
        saved = eeprom.params(eeprom.parse(bytes(usbi.eeprom))[0])
        assert saved == usbi.params[:len(saved)], "boot image != live tuning"
        assert any(f.endswith(".png") for f in os.listdir(tmp)), "no report image"
        print(f"  ok in {time.time() - t0:.0f} s; boot image == live; report written")


def sw_arrival(world, system, spk):
    """True arrival (samples) of a speaker at the seat centre, from a dense
    linear-frequency model of everything between DSP and ear."""
    n = 1 << 15
    f = np.fft.rfftfreq(n, 1 / FS)
    f[0] = 1e-3
    st = world.b.decode(world.b.snapshot())
    h = sum(bq.response(st["chains"][o], f) * np.exp(-2j * np.pi * f * st["delays"][o] / FS)
            * world.transfer(f, o, ("seat", 0)) for o, v in system.outputs.items() if v[0] == spk)
    return int(np.argmax(np.abs(np.fft.irfft(h, n))))


def test_plans():
    outs = {"w": dict(role="woofer", speaker="m", biquad_params=list(range(0, 50, 5)), fixed=2),
            "t": dict(role="tweeter", speaker="m", biquad_params=[50, 55, 60, 65])}
    p = topology.plan(outs)
    assert (p["w"].n_eq, p["w"].room, p["w"].protect, p["t"].n_eq) == (3, 3, 0, 2), p
    try:
        topology.plan({"t": dict(role="tweeter", speaker="m", biquad_params=[0])})
        raise AssertionError("too few slots accepted")
    except ValueError:
        pass
    print("  slot plans ok")


def test_splice_and_boxes():
    """Near-field + gated 1 m join, and sealed/ported detection, on boxes
    whose port losses differ from the model's."""
    F = run.F
    rng = np.random.default_rng(1)
    d = sw.three_way_ported()[0]
    true = np.array([d.at(F, *sp.DIRECTIONS[lab]) for lab in sp.DIRECTIONS])
    far = true.copy()
    far[:, F < 250] *= 0.2                     # gated data is useless down there
    for q in (5, 15):
        near = bq.response(d.chain, F) * 30 / measure.port_factor(F, 42, q) * np.exp(-2j * np.pi * F * 0.003)
        box = run.seat.box_type(F, bq.db(near))
        assert box["kind"] == "ported" and abs(box["f_limit"] / 42 - 1) < 0.1, box
        out, _ = measure.splice(F, far, near, 300, 600, box["f_limit"])
        m = (F >= 60) & (F <= 300)
        err = float(np.max(np.abs(bq.db(out[:, m]) - bq.db(true[:, m]))))
        assert err < 0.5, (q, err)
    wrong = 0
    for fb in (30, 42, 60):
        for q in (2, 3, 5, 15):
            ch = [bq.highpass(fb, 0.5412), bq.highpass(fb, 1.3066), bq.lowpass(1800, 0.7)]
            nf = bq.response(ch, F) / measure.port_factor(F, fb, q) * (1 + 0.03 * rng.normal(size=len(F)))
            wrong += run.seat.box_type(F, bq.db(nf))["kind"] != "ported"
    for f3 in (40, 70):
        for qtc in (0.5, 0.7, 1.0, 1.4):
            nf = bq.response([bq.highpass(f3, qtc), bq.lowpass(2000, 0.7)], F) * (1 + 0.03 * rng.normal(size=len(F)))
            assert run.seat.box_type(F, bq.db(nf))["kind"] == "sealed", (f3, qtc)
    assert wrong <= 1, wrong
    print(f"  splice within 0.5 dB 60-300 Hz; boxes: sealed 8/8, ported {12 - wrong}/12")


if __name__ == "__main__":
    test_plans()
    test_splice_and_boxes()
    for n in (sys.argv[1:] or sw.SYSTEMS):
        print(n)
        run_layout(n)
    print("all passed")
