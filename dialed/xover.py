"""Acoustic N-way speaker optimiser over several measurement directions.

Works on what the listener hears, not on electrical filters:
  - each driver's acoustic output (driver x filters) is fitted to a
    Linkwitz-Riley acoustic target (low-pass, band-pass or high-pass; flat
    for a single full-range driver), natural roll-offs included. 4th order
    by default; 8th order where the two drivers share less than an octave
    of clean overlap (steeper slopes keep each out of the other's trouble);
  - then crossover sections, EQ, levels, polarity and delays are
    refined together so the summed response is flat on average over the
    listening window (CTA-2034 style) and free of off-axis notches.

Inputs are complex responses per direction, shape (P, F), all directions
measured the same way (all drivers in one stream). Row 0 is on-axis.
"""
from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from . import biquad as bq
from .design import Way, auto_eq


def smoothing_matrix(freqs, fraction):
    lf = np.log2(freqs)
    m = (np.abs(lf[:, None] - lf[None, :]) <= fraction / 2).astype(float)
    return m / m.sum(axis=1, keepdims=True)


def sm_db(S, h):
    """Power-smoothed level in dB of complex responses (..., F)."""
    return 10 * np.log10(np.maximum((np.abs(h) ** 2) @ S.T, 1e-24))


def lw_db(S, h, weights):
    """Listening-window level: weighted power average over directions."""
    p = np.tensordot(weights / weights.sum(), np.abs(h) ** 2, axes=1)
    return 10 * np.log10(np.maximum(S @ p, 1e-24))


@dataclass
class Layout:
    fixed: list          # biquads that must stay (template protection, box protection)
    n_eq: int
    role: str
    hp: float = None     # crossover to the way below (Hz), if any
    lp: float = None     # crossover to the way above (Hz), if any
    band: tuple = (200.0, 18000.0)   # where the EQ may act
    delay_max: int = 0
    hp_order: int = 4    # acoustic Linkwitz-Riley order of each crossover side
    lp_order: int = 4

    def sides(self):
        return [(k, fc, o) for k, fc, o in (("hp", self.hp, self.hp_order), ("lp", self.lp, self.lp_order))
                if fc is not None]

    @property
    def n_xo(self):
        return sum(o // 2 for _, _, o in self.sides())


# reference band per role: where the driver is at its best
REF_BAND = {"woofer": (300, 1000), "full": (300, 3000), "mid": (800, 3000), "tweeter": (4000, 10000)}


def _unpack(x, lay, fs):
    i, xo = 0, []
    for kind, fc, order in lay.sides():
        for _ in range(order // 2):
            f, q = np.exp(x[i]), np.exp(x[i + 1])
            xo.append(bq.highpass(f, q, fs) if kind == "hp" else bq.lowpass(f, q, fs))
            i += 2
    eq = []
    for _ in range(lay.n_eq):
        eq.append(bq.peaking(np.exp(x[i]), x[i + 1], np.exp(x[i + 2]), fs))
        i += 3
    return list(lay.fixed) + eq + xo, x[i]


def _bounds(lay, eq0, gain0):
    x0, lo, hi = [], [], []
    for kind, fc, order in lay.sides():
        floor = 0.9 if kind == "hp" and lay.role == "tweeter" else (0.6 if kind == "hp" else 0.5)
        # start as LR4 = 2 Butterworth sections, LR8 = 2 x 4th-order Butterworth
        for q in ((0.7071, 0.7071) if order == 4 else (0.5412, 1.3066, 0.5412, 1.3066)):
            x0 += [np.log(fc), np.log(q)]
            lo += [np.log(fc * floor), np.log(0.35)]
            hi += [np.log(fc * 2), np.log(2.0)]
    f1, f2 = lay.band
    for k in range(lay.n_eq):
        f, g, q = eq0[k] if k < len(eq0) else (np.sqrt(f1 * f2), 0.0, 1.0)
        x0 += [np.log(np.clip(f, f1 * 1.001, f2 * 0.999)), np.clip(g, -11.9, 2.9), np.log(np.clip(q, 0.41, 7.9))]
        lo += [np.log(f1), -12.0, np.log(0.4)]
        hi += [np.log(f2), 3.0, np.log(8.0)]
    x0.append(gain0)
    lo.append(-40.0)
    hi.append(6.0)
    return np.array(x0), np.array(lo), np.array(hi)


def eq_gains(x, lay):
    return np.array([x[2 * lay.n_xo + 3 * k + 1] for k in range(lay.n_eq)])


def choose_crossover(freqs, lower, upper, lower_role, upper_role, labels, f_valid):
    """Crossover between two adjacent ways from driver limits plus
    directivity. The upper driver is kept well above its low-frequency
    roll-off (2.5x, about twice its resonance; a tweeter never below
    1.2 kHz), the lower one below break-up and below where it beams (its
    30 degree response falls 3 dB under on-axis). Returns
    (fc, lower_ref_db, upper_ref_db, beaming_hz, warning)."""
    S = smoothing_matrix(freqs, 1 / 3)
    lo0, up0 = sm_db(S, lower[0]), sm_db(S, upper[0])
    lb, ub = REF_BAND[lower_role], REF_BAND[upper_role]
    l_ref = float(np.median(lo0[(freqs >= lb[0]) & (freqs <= lb[1])]))
    u_ref = float(np.median(up0[(freqs >= ub[0]) & (freqs <= ub[1])]))
    weak = (freqs < ub[0]) & (up0 < u_ref - 6)
    u_lo = float(freqs[weak][-1]) if weak.any() else ub[0] / 5
    floor = 1200.0 if upper_role == "tweeter" else max(250.0, 1.2 * f_valid)
    fc_min = max(2.5 * u_lo, floor)
    above = freqs > lb[1] * 0.8
    bad = above & (np.abs(lo0 - l_ref) > 6)
    cap = (float(freqs[bad][0]) if bad.any() else 5000.0) / 1.2
    beam = None
    for name in ("H30", "H-30"):
        if name in labels:
            d = sm_db(S, lower[labels.index(name)]) - lo0
            hit = above & (d < -3)
            if hit.any():
                beam = float(freqs[hit][0]) if beam is None else min(beam, float(freqs[hit][0]))
    cap = min(cap, beam) if beam else cap
    warn = None if fc_min <= cap else (
        f"The {lower_role} beams or breaks up below the {upper_role}'s safe limit; crossing at "
        f"{fc_min:.0f} Hz to protect the {upper_role} (expect some off-axis dip).")
    return fc_min, l_ref, u_ref, beam, warn, cap


def _targets(freqs, lays, fs):
    """Acoustic target shape (dB) per way."""
    out = []
    for lay in lays:
        t = np.zeros_like(freqs)
        for kind, fc, order in lay.sides():
            f = {("hp", 4): bq.lr4_highpass, ("hp", 8): bq.lr8_highpass,
                 ("lp", 4): bq.lr4_lowpass, ("lp", 8): bq.lr8_lowpass}[kind, order]
            t += bq.db(bq.response(f(fc, fs), freqs, fs))
        out.append(t)
    return out


def _fit_band(lay):
    """Where a way's stage-1 fit matters: down to about -30 dB of its slopes."""
    lo = max(lay.hp / 3, 900.0 if lay.role == "tweeter" else 150.0) if lay.hp else 150.0
    hi = min(lay.lp * 4, 18000.0) if lay.lp else 18000.0
    return lo, hi


STEEP_SLOTS = 2   # an 8th-order side needs 2 biquads more than a 4th-order one


def optimise(freqs, D, roles, fixed, n_eq, delay_max, labels, weights, f_valid=250.0, fs=bq.FS, force_order=None):
    """Design one speaker. D: per way (low to high) complex responses (P, F)
    with the measurement filters divided out. Returns ([Way], info)."""
    S6, S1 = smoothing_matrix(freqs, 1 / 6), smoothing_matrix(freqs, 1.0)
    weights = np.asarray(weights, float)
    n = len(D)
    fcs, refs, notes, beams, orders = [], [], [], [], []
    n_eq = list(n_eq)
    for k in range(n - 1):
        fc, l_ref, u_ref, beam, warn, cap = choose_crossover(freqs, D[k], D[k + 1], roles[k], roles[k + 1],
                                                             labels, f_valid)
        # 8th order when the drivers share under an octave of clean overlap
        # (cap: lower driver's break-up/beaming), and always into a tweeter:
        # in simulation it is as flat or flatter and drives the tweeter 30+ dB
        # less in the bass. Only if both sides keep 2+ EQ filters.
        steep = cap < 2 * fc or roles[k + 1] == "tweeter"
        order = force_order or (8 if steep and min(n_eq[k], n_eq[k + 1]) >= 2 + STEEP_SLOTS else 4)
        if order == 8:
            n_eq[k] -= STEEP_SLOTS
            n_eq[k + 1] -= STEEP_SLOTS
        orders.append(order)
        fcs.append(fc)
        beams.append(beam)
        refs += [l_ref] if k == 0 else []
        refs.append(u_ref)
        notes += [warn] if warn else []
    if n == 1:
        S3 = smoothing_matrix(freqs, 1 / 3)
        b = REF_BAND[roles[0]]
        refs = [float(np.median(sm_db(S3, D[0][0])[(freqs >= b[0]) & (freqs <= b[1])]))]
    level = min(refs)
    lays = []
    for k in range(n):
        hp = fcs[k - 1] if k > 0 else None
        lp = fcs[k] if k < n - 1 else None
        lo = max(hp * 0.8, 1000.0 if roles[k] == "tweeter" else 200.0) if hp else 200.0
        hi = min(lp * 1.5, 8000.0) if lp else 18000.0
        lays.append(Layout(list(fixed[k]), n_eq[k], roles[k], hp, lp, (lo, hi), delay_max[k],
                           orders[k - 1] if k > 0 else 4, orders[k] if k < n - 1 else 4))
    shapes = _targets(freqs, lays, fs)

    # Stage 1: each driver alone against its acoustic target.
    xs = []
    for k, lay in enumerate(lays):
        Dk = D[k] * bq.response(lay.fixed, freqs, fs)
        eq0 = auto_eq(freqs, lw_db(S6, Dk, weights), np.full_like(freqs, refs[k]), lay.n_eq, *lay.band, fs=fs)
        x0, lo, hi = _bounds(lay, eq0, level - refs[k])
        f_lo, f_hi = _fit_band(lay)
        band = (freqs >= f_lo) & (freqs <= f_hi)
        tgt = level + shapes[k]

        def resid(x, D=D[k], lay=lay, tgt=tgt, shape=shapes[k], band=band):
            chain, g = _unpack(x, lay, fs)
            h = D * bq.response(chain, freqs, fs) * 10 ** (g / 20)
            e = _slope_err(lw_db(S6, h, weights) - tgt, shape)[band]
            nf = len(lay.fixed)
            boost = bq.db(bq.response(chain[nf:nf + lay.n_eq], freqs, fs))
            return np.concatenate([e, 3 * np.maximum(boost - 3, 0), 0.03 * eq_gains(x, lay)])

        xs.append(least_squares(resid, x0, bounds=(lo, hi)).x)

    # Stage 2 + 3: delay / polarity search, joint refinement, search again.
    sizes = np.cumsum([0] + [len(x) for x in xs])
    split = lambda x: [x[sizes[k]:sizes[k + 1]] for k in range(n)]  # noqa: E731
    band = (freqs >= (150 if f_valid <= 200 else 200)) & (freqs <= 18000)  # lower when near-field data backs it
    off = [i for i in range(len(labels)) if i != 0]
    keep_bands = []  # where each way must keep its own acoustic slope
    for lay in lays:
        lo = (lay.hp / 2 if lay.lp else max(lay.hp / 2, 900.0 if lay.role == "tweeter" else 0)) if lay.hp \
            else (lay.lp / 4 if lay.lp else 0)
        hi = lay.lp * 2 if lay.lp else (lay.hp * 4 if lay.hp else 0)
        keep_bands.append((freqs > lo) & (freqs < hi))

    def filt(x):
        out = []
        for xk, lay in zip(split(x), lays):
            chain, g = _unpack(xk, lay, fs)
            out.append(bq.response(chain, freqs, fs) * 10 ** (g / 20))
        return out

    def objective(x, delays, invs, base=None):
        hs = [h * np.exp(-2j * np.pi * freqs * d / fs) * (-1 if inv else 1)
              for h, d, inv in zip(base or filt(x), delays, invs)]
        s = sum(Dk * h for Dk, h in zip(D, hs))
        parts = [(lw_db(S6, s, weights) - level)[band], 0.7 * (sm_db(S6, s[0]) - level)[band]]
        parts += [0.4 * (sm_db(S6, s[i]) - sm_db(S1, s[i]))[band] for i in off]
        if n > 1:
            parts += [0.3 * _slope_err(lw_db(S6, Dk * h, weights) - (level + sh), sh)[kb]
                      for Dk, h, sh, kb in zip(D, hs, shapes, keep_bands)]
        for xk, lay in zip(split(x), lays):  # EQ: never more than 3 dB of total boost
            chain, _ = _unpack(xk, lay, fs)
            nf = len(lay.fixed)
            parts.append(3 * np.maximum(bq.db(bq.response(chain[nf:nf + lay.n_eq], freqs, fs)) - 3, 0))
            parts.append(0.03 * eq_gains(xk, lay))
        return np.concatenate(parts)

    def search(x, delays, invs):
        base = filt(x)
        cost = lambda d, i: float(np.sum(objective(x, d, i, base) ** 2))  # noqa: E731
        for _ in range(2):  # coordinate descent over ways
            for k in range(n):
                # drivers in one box sit within ~30 cm of each other: 48 samples is plenty
                cands = [(d, inv) for d in range(min(lays[k].delay_max, 48) + 1)
                         for inv in ((False, True) if k else (False,))]
                best = min(cands, key=lambda c: cost(delays[:k] + [c[0]] + delays[k + 1:],
                                                     invs[:k] + [c[1]] + invs[k + 1:]))
                delays[k], invs[k] = best
        return delays, invs

    x = np.concatenate(xs)
    delays, invs = search(x, [0] * n, [False] * n)
    if n > 1 or lays[0].n_eq:
        lo = np.concatenate([_bounds(lay, [], 0)[1] for lay in lays])
        hi = np.concatenate([_bounds(lay, [], 0)[2] for lay in lays])
        x = least_squares(lambda v: objective(v, delays, invs), np.clip(x, lo + 1e-9, hi - 1e-9),
                          bounds=(lo, hi), max_nfev=200).x
        delays, invs = search(x, delays, invs)
    m = min(delays)  # never delay every way: shift the common part out
    delays = [d - m for d in delays]

    ways = []
    for xk, lay, d, inv in zip(split(x), lays, delays, invs):
        chain, g = _unpack(xk, lay, fs)
        ways.append(Way(chain, float(g), delay_samples=int(d), invert=bool(inv)))
    info = dict(crossovers_hz=fcs, slopes=[6 * o for o in orders], beaming_hz=beams, delays=delays, inverted=invs,
                level_db=level, warnings=notes)
    return ways, info


def _slope_err(e, shape):
    """Deep in the stop-band (target 20 dB+ down) only being too loud counts."""
    return np.where(shape < -20, np.maximum(e, 0), e)


def predict(freqs, D, ways, fs=bq.FS):
    """Summed complex response per direction for given way settings."""
    return sum(Dk * w.response(freqs, fs) for Dk, w in zip(D, ways))
