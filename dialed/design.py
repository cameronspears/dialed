"""Automatic tuning: driver EQ, crossover, time alignment and room correction.

Everything here works on measured complex responses sampled on a log
frequency grid and returns plain filter settings. No user choices needed.
"""
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares

from . import biquad as bq
from .measure import smooth_db


@dataclass
class Way:
    """Settings for one output channel of the DSP."""
    biquads: list = field(default_factory=list)
    gain_db: float = 0.0
    delay_samples: int = 0
    invert: bool = False

    def response(self, freqs, fs=bq.FS):
        h = bq.response(self.biquads, freqs, fs) * 10 ** (self.gain_db / 20)
        h = h * np.exp(-2j * np.pi * freqs * self.delay_samples / fs)
        return -h if self.invert else h


def _peq_db(params, freqs, fs):
    h = bq.response([bq.peaking(f, g, q, fs) for f, g, q in params], freqs, fs)
    return bq.db(h)


def auto_eq(freqs, meas_db, target_db, n_filters, fmin, fmax, max_boost=3.0,
            max_cut=-12.0, q_max=6.0, dip_weight=0.3, deadband=0.0, fs=bq.FS):
    """Fit up to n peaking filters so meas + EQ follows the target.

    Peaks are corrected fully; dips get a lower weight and limited boost,
    because deep dips are usually room cancellations that EQ cannot fix and
    boosting them only wastes amplifier power. Deviations within the
    deadband (dB) are left alone, and so are filters it would make weaker
    than 1 dB: correct only what matters.
    """
    band = (freqs >= fmin) & (freqs <= fmax)
    f, m = freqs[band], smooth_db(freqs, meas_db, 1 / 6)[band]
    t = target_db[band]

    def weighted_err(params):
        e = m + _peq_db(params, f, fs) - t
        e = np.sign(e) * np.maximum(np.abs(e) - deadband, 0.0)
        return np.where(e > 0, e, e * dip_weight)

    def refine(params):
        x0 = np.ravel([[np.log(p[0]), p[1], np.log(p[2])] for p in params])
        lo = np.tile([np.log(fmin), max_cut, np.log(0.4)], len(params))
        hi = np.tile([np.log(fmax), max_boost, np.log(q_max)], len(params))
        x0 = np.clip(x0, lo + 1e-9, hi - 1e-9)

        def resid(x):
            p = x.reshape(-1, 3)
            p = [(np.exp(a), g, np.exp(c)) for a, g, c in p]
            reg = 0.03 * np.array([g for _, g, _ in p])  # prefer gentle EQ
            # stacked filters must not add up to more boost than allowed
            over = 3.0 * np.maximum(_peq_db(p, f, fs) - max_boost, 0.0)
            return np.concatenate([weighted_err(p), reg, over])

        x = least_squares(resid, x0, bounds=(lo, hi)).x.reshape(-1, 3)
        return [(float(np.exp(a)), float(g), float(np.exp(c))) for a, g, c in x]

    params = []
    for _ in range(n_filters):
        e = weighted_err(params)
        i = int(np.argmax(np.abs(e)))
        if abs(e[i]) < 0.75:
            break
        params.append((f[i], float(np.clip(-e[i] / (1 if e[i] > 0 else dip_weight),
                                           max_cut, max_boost)), 2.0))
        params = refine(params)
    return [(fc, g, q) for fc, g, q in params if abs(g) > (1.0 if deadband else 0.2)]


def _ref_level(freqs, mag_db, f1, f2):
    m = (freqs >= f1) & (freqs <= f2)
    return float(np.median(mag_db[m]))


def choose_crossover(freqs, woofer_db, tweeter_db):
    """Pick a crossover frequency from where each driver stops behaving.

    The tweeter is kept well above its low-frequency roll-off (its resonance
    lives there and it can be damaged), the woofer below where it falls off
    or starts to break up.
    """
    w = smooth_db(freqs, woofer_db, 1 / 3)
    t = smooth_db(freqs, tweeter_db, 1 / 3)
    w_ref = _ref_level(freqs, w, 300, 1000)
    t_ref = _ref_level(freqs, t, 4000, 10000)

    above = freqs > 800
    bad_w = above & (np.abs(w - w_ref) > 6)
    w_hi = float(freqs[bad_w][0]) if bad_w.any() else 5000.0

    below = freqs < 4000
    low_t = below & (t < t_ref - 6)
    t_lo = float(freqs[low_t][-1]) if low_t.any() else 800.0

    fc_min = max(2.5 * t_lo, 1200.0)  # roughly 2x the tweeter's resonance
    fc_max = w_hi / 1.2
    warn = None if fc_min <= fc_max else (
        f"Drivers barely overlap (woofer good to {w_hi:.0f} Hz, tweeter safe "
        f"from {fc_min:.0f} Hz). Using {fc_min:.0f} Hz to protect the tweeter.")
    return fc_min, w_ref, t_ref, warn


def design_two_way(freqs, woofer, tweeter, fs=bq.FS, n_woofer_eq=5, n_tweeter_eq=5,
                   n_sum_eq=3, woofer_fixed=(), woofer_delay_max=96, tweeter_delay_max=96):
    """Full active 2-way design from near-field gated driver responses.

    `woofer` and `tweeter` are complex responses taken from the same stream,
    so their relative timing is real. `woofer_fixed` are filters that must
    stay (e.g. excursion protection); the delay limits are what the DSP
    program allows. Returns (common_biquads, woofer_way, tweeter_way, info).
    """
    w_db, t_db = bq.db(woofer), bq.db(tweeter)
    fc, w_ref, t_ref, warn = choose_crossover(freqs, w_db, t_db)
    level = min(w_ref, t_ref)

    flat = np.full_like(freqs, level)
    w_eq = auto_eq(freqs, w_db, np.full_like(freqs, w_ref), n_woofer_eq, 200, fc * 1.3, fs=fs)
    t_eq = auto_eq(freqs, t_db, np.full_like(freqs, t_ref), n_tweeter_eq, fc * 0.8, 20000, fs=fs)
    ww = Way(list(woofer_fixed) + [bq.peaking(*p, fs=fs) for p in w_eq] + bq.lr4_lowpass(fc, fs),
             level - w_ref)
    tw = Way([bq.peaking(*p, fs=fs) for p in t_eq] + bq.lr4_highpass(fc, fs), level - t_ref)

    # Time alignment: try delaying either driver and both polarities, keep
    # whatever gives the flattest sum through the crossover region.
    region = (freqs > fc / 2) & (freqs < fc * 2)
    best = None
    for d in range(-tweeter_delay_max, woofer_delay_max + 1):
        for inv in (False, True):
            ww.delay_samples, tw.delay_samples = max(d, 0), max(-d, 0)
            tw.invert = inv
            s = bq.db(woofer * ww.response(freqs, fs) + tweeter * tw.response(freqs, fs))
            score = np.sqrt(np.mean((s[region] - level) ** 2))
            if best is None or score < best[0]:
                best = (score, d, inv)
    _, d, inv = best
    ww.delay_samples, tw.delay_samples, tw.invert = max(d, 0), max(-d, 0), inv

    summed = woofer * ww.response(freqs, fs) + tweeter * tw.response(freqs, fs)
    s_eq = auto_eq(freqs, bq.db(summed), flat, n_sum_eq, 200, 20000,
                   max_boost=2.0, max_cut=-6.0, q_max=3.0, fs=fs) if n_sum_eq else []
    common = [bq.peaking(*p, fs=fs) for p in s_eq]
    info = dict(crossover_hz=fc, delay_samples=d, tweeter_inverted=inv,
                woofer_eq=w_eq, tweeter_eq=t_eq, sum_eq=s_eq, warning=warn)
    return common, ww, tw, info


def in_room_target(freqs, level):
    """Gentle house curve: a few dB of extra bass, slight treble roll-off."""
    bass = 3.0 / (1 + (freqs / 120.0) ** 2)
    tilt = -0.5 * np.log2(np.maximum(freqs / 1000.0, 1.0))
    return level + bass + tilt


def design_room(freqs, inroom_db, fs=bq.FS, n_filters=8, f_max=500.0, subsonic=True, f_min=None,
                f_floor=0.0, keep_dips=()):
    """Room correction from the power-averaged listening-position response.

    Corrects the bass region where the room dominates and EQ really works.
    Never boosts below the speaker's natural roll-off or into a
    cancellation dip (keep_dips), and adds a subsonic filter below the roll-off so the woofer is not pushed past its limits.
    """
    sm = smooth_db(freqs, inroom_db, 1 / 3)
    level = _ref_level(freqs, sm, 200, 2000)
    ok = sm > level - 6
    f_low = max(float(freqs[np.argmax(ok)]), f_floor)  # f_floor: the box's own limit, if known
    target = in_room_target(freqs, level)
    # Near the box's limit a boost buys little and costs excursion and
    # headroom: there only peaks are cut.
    near = freqs < 1.5 * max(f_floor, f_low)
    target = np.where(near, np.minimum(target, np.maximum(sm, target - 20)), target)
    # cancellations (keep_dips, Hz): boosting feeds both waves, so never boost
    # within 1/3 octave of one
    for fd in keep_dips:
        near = np.abs(np.log2(freqs / fd)) < 1 / 3
        target = np.where(near, np.minimum(target, sm), target)
    # minimal correction: only what is more than 1 dB off the target
    eq = auto_eq(freqs, inroom_db, target, n_filters, max(f_low, f_min or 20.0), f_max,
                 max_boost=3.0, max_cut=-12.0, q_max=10.0, deadband=1.0, fs=fs)
    peq = [bq.peaking(*p, fs=fs) for p in eq]
    if subsonic:  # skip when the program already protects the woofer
        peq.insert(0, bq.highpass(max(0.6 * f_low, 15.0), 0.7071, fs))
    return peq, dict(f_low=f_low, room_eq=eq)


def headroom_gain_db(chains, freqs, fs=bq.FS):
    """Gain cut needed so no EQ boost can clip the DSP."""
    peak = max(float(np.max(bq.db(bq.response(c, freqs, fs)))) for c in chains)
    return -max(peak, 0.0)
