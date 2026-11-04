"""Bass and listening-seat design.

  - Box type from a near-field measurement of the lowest driver: a ported
    or passive-radiator box shows a deep notch in the cone's output at the
    box tuning; a sealed box rolls off smoothly. Protection follows: a
    steep subsonic filter just below the tuning (the cone unloads there),
    a gentle one for sealed. Room EQ never boosts below the box's limit.
  - Stereo: left and right matched in level and arrival time at the seat.
  - Subwoofer: LR4 crossover, then delay, polarity and level chosen so sub
    and mains add up (no cancellation) over all seat positions.
  - Room EQ on the bass, per speaker, from the power-averaged positions.
"""
import numpy as np

from . import biquad as bq
from .design import in_room_target
from .measure import bq_db, port_factor, smooth_db

UNITY = (1.0, 0.0, 0.0, 0.0, 0.0)


def _roughness(freqs, db, band):
    d2 = np.diff(db[band][::4], 2)        # curvature on a 1/12-octave grid
    return float(np.sum(d2 ** 2))


def box_type(freqs, nf_db, fs=bq.FS):
    """-> dict(kind 'sealed'|'ported', f_limit Hz, port_q, protect [2 biquads]).

    Below its corner a sealed box's cone rolls off ever steeper, towards
    12 dB/octave. A vented box's cone flattens or dips at the tuning, where
    the port takes over, then steepens again: a dip in the slope. The tuning
    is then fitted by adding the port back (measure.port_factor) until the
    total is the smoothest roll-off."""
    sm = smooth_db(freqs, nf_db, 1 / 6)
    lf = np.log2(freqs)
    slope = np.full_like(freqs, np.nan)   # dB/octave, local straight-line fit over 1/3 octave
    for i in np.nonzero((freqs >= 15) & (freqs <= 400))[0]:
        w = np.abs(lf - lf[i]) <= 1 / 6
        if w.sum() >= 4 and lf[w].min() < lf[i] < lf[w].max():
            slope[i] = np.polyfit(lf[w], nf_db[w], 1)[0]
    depth, f_dip = 0.0, None
    for i in np.nonzero((freqs >= 25) & (freqs <= 150) & ~np.isnan(slope))[0]:
        f = freqs[i]
        up = slope[(freqs > f) & (freqs <= 2 * f) & ~np.isnan(slope)]
        down = slope[(freqs >= f / 2) & (freqs < f) & ~np.isnan(slope)]
        if up.size and down.size and min(up.max(), down.max()) - slope[i] > depth:
            depth, f_dip = float(min(up.max(), down.max()) - slope[i]), float(f)
    if depth >= 5:
        band = (freqs >= 15) & (freqs <= 250)
        _, fb, q = min((_roughness(freqs, sm + bq_db(port_factor(freqs, fb, q)), band), float(fb), q)
                       for fb in np.geomspace(0.7 * f_dip, 1.5 * f_dip, 40) for q in (2, 3, 5, 7, 10, 20))
        # BW4 subsonic just below the tuning: the cone unloads there
        return dict(kind="ported", f_limit=fb, port_q=q,
                    protect=[bq.highpass(0.8 * fb, 0.5412, fs), bq.highpass(0.8 * fb, 1.3066, fs)])
    ref = float(np.median(sm[(freqs >= 100) & (freqs <= 300)]))  # sealed: -3 dB point
    weak = (freqs < 100) & (sm < ref - 3)
    f3 = float(freqs[weak][-1]) if weak.any() else 20.0
    return dict(kind="sealed", f_limit=f3, port_q=None,
                protect=[bq.highpass(max(0.5 * f3, 15.0), 0.7071, fs), UNITY])


def arrival(ir, start, fs=bq.FS, window_ms=30.0):
    """Arrival time (samples, fractional) of the first strong peak after `start`."""
    seg = np.abs(ir[start:start + int(window_ms * fs / 1000)])
    k = int(np.nonzero(seg > 0.5 * seg.max())[0][0])
    return start + k


def match_mains(freqs, H, t_arrive, headroom):
    """Level and time match of the main speakers at the seat.
    H: {speaker: (K, F) complex}; t_arrive: {speaker: samples at the centre};
    headroom: {speaker: extra delay its outputs can still take}.
    Returns ({speaker: trim dB}, {speaker: added delay}, notes)."""
    band = (freqs >= 500) & (freqs <= 4000)
    lvl = {s: float(np.mean(10 * np.log10(np.mean(np.abs(h) ** 2, axis=0))[band])) for s, h in H.items()}
    trim = {s: min(lvl.values()) - v for s, v in lvl.items()}
    last = max(t_arrive.values())
    add, notes = {}, []
    for s, t in t_arrive.items():
        want = int(round(last - t))
        add[s] = min(want, headroom[s])
        if add[s] < want:
            notes.append(f"{s}: needs {want} samples of delay to match the other speaker, "
                         f"the DSP has {headroom[s]}; time match is partial.")
    return trim, add, notes


def sub_crossover(mains_f_limit):
    """80 Hz, raised when small mains can't reach it comfortably."""
    return float(np.clip(1.25 * mains_f_limit, 80.0, 120.0))


def integrate_sub(freqs, M, S, fc, target, sub_delay_max, mains_headroom, fs=bq.FS):
    """M: summed mains at each seat position (K, F) already high-passed at fc;
    S: sub (K, F) already low-passed. Picks sub level, polarity and the
    relative delay (sub delayed > 0, mains delayed < 0) so they add up."""
    sm = lambda p: smooth_db(freqs, 10 * np.log10(np.maximum(p, 1e-24)), 1 / 6)  # noqa: E731
    lowb = (freqs >= 25) & (freqs <= fc / 1.5)
    s_avg = sm(np.mean(np.abs(S) ** 2, axis=0))
    gain = float(np.clip(np.median((target - s_avg)[lowb]), -30.0, 12.0))
    g = 10 ** (gain / 20)
    band = (freqs >= fc / 2) & (freqs <= fc * 2)
    Mb, Sb, f = M[:, band], S[:, band] * g, freqs[band]
    apart = np.mean(np.abs(Mb) ** 2 + np.abs(Sb) ** 2, axis=0)

    def loss(r, inv):
        ph = np.exp(-2j * np.pi * f * r / fs) * (-1 if inv else 1)
        together = np.mean(np.abs(Mb + Sb * ph) ** 2, axis=0)
        return float(np.mean(10 * np.log10(apart / np.maximum(together, 1e-24))))

    cands = [(r, inv) for r in range(-mains_headroom, sub_delay_max + 1) for inv in (False, True)]
    r, inv = min(cands, key=lambda c: loss(*c))
    return dict(gain_db=gain, delay=r, invert=inv, summing_loss_db=loss(r, inv))


def room_level(freqs, avg_db):
    return float(np.median(smooth_db(freqs, avg_db, 1 / 3)[(freqs > 200) & (freqs < 2000)]))


def target(freqs, avg_db):
    return in_room_target(freqs, room_level(freqs, avg_db))
