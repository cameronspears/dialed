"""End-to-end check on a simulated speaker and room.

A fake 2-way speaker (woofer breakup, tweeter resonance, driver offset, a
stray reflection) is "measured" through the same sweep stream the app will
use, including unknown playback latency and noise. The design is then
judged against the TRUE simulated drivers, not the measurement, so a
measurement bug cannot hide a design bug.

Run: python3 tests/test_sim.py
"""
import os
import sys

import numpy as np
from scipy import signal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dialed import adau1701, biquad as bq, design, measure  # noqa: E402

FS = bq.FS
rng = np.random.default_rng(1)
F = measure.log_freqs(20, 20000, 48)

WOOFER = [bq.highpass(55, 0.9), bq.lowpass(3000, 0.6), bq.peaking(1200, 3, 1.5),
          bq.peaking(4500, 7, 4), bq.lowpass(6000), bq.lowpass(6000)]
TWEETER = [bq.highpass(900, 1.3), bq.highpass(600, 0.6), bq.peaking(11000, 3, 2)]
TWEETER_GAIN = 10 ** (4 / 20)   # tweeter is 4 dB more sensitive
WOOFER_OFFSET = 6               # woofer acoustic centre 6 samples behind
PROTECT = [bq.highpass(1000)]   # safety high-pass on the tweeter while measuring


def run(chain, x):
    for b0, b1, b2, a1, a2 in chain:
        x = signal.lfilter([b0, b1, b2], [1, a1, a2], x)
    return x


def delayed(x, n):
    return np.concatenate([np.zeros(n), x])[:len(x)]


def true_woofer(f):
    return bq.response(WOOFER, f) * np.exp(-2j * np.pi * f * WOOFER_OFFSET / FS)


def true_tweeter(f):
    return bq.response(TWEETER, f) * TWEETER_GAIN


def flatness(f, h, f1, f2):
    s = measure.smooth_db(f, bq.db(h), 1 / 6)
    m = (f >= f1) & (f <= f2)
    return float(np.max(np.abs(s[m] - np.median(s[m]))))


def test_biquad_matches_scipy():
    b = bq.peaking(1000, 6, 2)
    _, h = signal.freqz([b[0], b[1], b[2]], [1, b[3], b[4]], worN=F, fs=FS)
    assert np.allclose(bq.response([b], F), h)


def test_fixed_point():
    for x in (0.0, 1.0, -1.0, 1.999, -1.5, 0.123456):
        assert abs(adau1701.from_523(adau1701.to_523(x)) - x) < 2 ** -23
    assert adau1701.to_523(-1.0) == bytes([0x0F, 0x80, 0x00, 0x00])


def measure_nearfield():
    sweep = measure.log_sweep(20, 20000, 3.0)
    stream, starts = measure.build_stream(sweep, 2, level_db=-12)
    w_out = delayed(run(WOOFER, stream[:, 0]), WOOFER_OFFSET)
    t_out = run(TWEETER, run(PROTECT, stream[:, 1])) * TWEETER_GAIN
    mic = w_out + t_out
    mic = mic + 0.3 * delayed(mic, int(0.005 * FS))       # reflection at 5 ms
    mic = delayed(np.concatenate([mic, np.zeros(FS)]), 2345)  # unknown latency
    mic += rng.normal(0, 1e-4, len(mic))

    ir = measure.deconvolve(mic, sweep) / 10 ** (-12 / 20)
    first = measure.find_latency(ir[:starts[1] - starts[0]])
    pos = measure.split_impulses(ir, starts, first)
    w = measure.gated_response(ir, pos[0], F, gate_ms=4.0)
    t = measure.remove_protection(F, measure.gated_response(ir, pos[1], F, gate_ms=4.0), PROTECT, 1000)
    return w, t, first - starts[0] - 2345


def test_measurement_recovers_drivers():
    w, t, _ = measure_nearfield()
    # gate is valid above ~250 Hz; the tweeter's protection filter limits it
    # lower down, and the woofer is below the noise floor at high frequencies
    for meas, truth, f1, f2 in ((w, true_woofer(F), 500, 8000), (t, true_tweeter(F), 900, 18000)):
        band = (F > f1) & (F < f2)
        err = measure.smooth_db(F, bq.db(meas), 1 / 6) - measure.smooth_db(F, bq.db(truth), 1 / 6)
        assert np.max(np.abs(err[band])) < 0.5, np.max(np.abs(err[band]))


def test_two_way_design_is_flat():
    w, t, _ = measure_nearfield()
    common, ww, tw, info = design.design_two_way(F, w, t)
    for quant in (False, True):
        q = adau1701.quantize if quant else (lambda b: b)
        ww_q = design.Way([q(b) for b in ww.biquads], ww.gain_db, ww.delay_samples, ww.invert)
        tw_q = design.Way([q(b) for b in tw.biquads], tw.gain_db, tw.delay_samples, tw.invert)
        c = bq.response([q(b) for b in common], F)
        total = c * (true_woofer(F) * ww_q.response(F) + true_tweeter(F) * tw_q.response(F))
        dev = flatness(F, total, 250, 18000)
        assert dev < 1.5, (quant, dev)
    print(f"  crossover {info['crossover_hz']:.0f} Hz, align {info['delay_samples']} samples, "
          f"tweeter inverted {info['tweeter_inverted']}")
    print(f"  flatness 250 Hz-18 kHz after tuning: +-{dev:.2f} dB")
    print(f"  biquads used: common {len(common)}, woofer {len(ww.biquads)}, tweeter {len(tw.biquads)}")
    return common, ww, tw


def room(f, k):
    s = 1 + 0.05 * (k - 1)  # each mic position sees slightly shifted modes
    return bq.response([bq.peaking(45 * s, 9, 5), bq.peaking(70 * s, -10, 6),
                        bq.peaking(110 * s, 6, 4), bq.peaking(180 * s, -4, 3)], f)


def test_room_correction():
    common, ww, tw = test_two_way_design_is_flat()
    speaker = bq.response(common, F) * (true_woofer(F) * ww.response(F) + true_tweeter(F) * tw.response(F))
    positions = [bq.db(speaker * room(F, k)) for k in range(3)]
    avg = measure.average_positions(positions)
    chain, info = design.design_room(F, avg)
    corrected = avg + bq.db(bq.response(chain, F))
    sm = measure.smooth_db(F, corrected, 1 / 3)
    level = np.median(measure.smooth_db(F, avg, 1 / 3)[(F > 200) & (F < 2000)])
    target = design.in_room_target(F, level)
    m = (F >= info["f_low"] * 1.2) & (F <= 300)
    before = measure.smooth_db(F, avg, 1 / 3) - target
    after = sm - target
    # peaks (the audible problem) must be gone; dips may remain by design
    assert np.max(after[m]) < 2.0, np.max(after[m])
    head = design.headroom_gain_db([chain + common + ww.biquads, chain + common + tw.biquads], F)
    assert head > -3.6, head  # total boost stays within the 3 dB limit
    print(f"  room: worst peak {np.max(before[m]):+.1f} dB -> {np.max(after[m]):+.1f} dB, "
          f"worst dip {np.min(before[m]):+.1f} -> {np.min(after[m]):+.1f} dB, "
          f"bass extends to {info['f_low']:.0f} Hz, headroom trim {head:.1f} dB")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and name != "test_two_way_design_is_flat":
            print(name)
            fn()
    print("all passed")
