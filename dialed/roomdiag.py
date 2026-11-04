"""What room correction fixed, what it left alone and why, and one tip.

Peaks (boom) are room resonances: the same at every seat, so a cut fixes
them. Dips are mostly cancellations, which EQ cannot fill: boosting feeds
both waves and they still cancel. Two kinds are told apart from the seat
positions:

  seat null   the dip changes a lot between the 5 mic positions: it sits
              at your seat, so moving the seat a little moves it.
  wall bounce the dip is the same at every position: sound off the wall
              behind the speaker comes back out of phase. Its first null
              is at c / (4 d), which gives the wall distance d.

These are educated guesses from 5 positions; the wording says "likely".
"""
import numpy as np

from . import seat
from .measure import smooth_db

C = 343.0
DIP_DB = -3.0        # report dips deeper than this below the target
SEAT_SPREAD_DB = 6.0  # extra position-to-position spread that marks a seat null
WALL_M = (0.2, 2.5)   # plausible speaker-to-front-wall distances


def _db(h):
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))


def dips(freqs, positions, f_low, f_max=300.0):
    """Cancellation dips in the seat responses [position, freq], deepest
    first (at most 3)."""
    band = (freqs >= max(1.2 * f_low, 30.0)) & (freqs <= f_max)
    avg = 10 * np.log10(np.maximum(np.mean(np.abs(positions) ** 2, axis=0), 1e-24))
    dev = smooth_db(freqs, avg, 1 / 6) - seat.target(freqs, avg)
    each = np.array([smooth_db(freqs, _db(h), 1 / 6) for h in positions])
    each -= each[:, band].mean(axis=1, keepdims=True)
    spread = np.ptp(each, axis=0)
    base = float(np.median(spread[band]))

    # dips: local minima of the deviation, deepest first, one per 1/3 octave
    idx = [i for i in np.flatnonzero(band)[1:-1]
           if dev[i] < DIP_DB and dev[i] <= dev[i - 1] and dev[i] <= dev[i + 1]]
    left = []
    for i in sorted(idx, key=lambda i: dev[i]):
        f = float(freqs[i])
        if any(abs(np.log2(f / d["hz"])) < 1 / 3 for d in left):
            continue
        extra = float(spread[i]) - base
        d_wall = C / (4 * f)
        if extra > SEAT_SPREAD_DB:
            kind, why = "seat", "likely a null at your seat (it changes a lot as the mic moves)"
        elif WALL_M[0] <= d_wall <= WALL_M[1]:
            kind, why = "wall", f"likely sound bouncing off a wall about {d_wall:.1f} m behind the speaker"
        else:
            kind, why = "room", "likely a cancellation in the room"
        left.append(dict(kind=kind, hz=round(f), depth_db=round(float(dev[i]), 1),
                         wall_m=round(d_wall, 1) if kind == "wall" else None,
                         text=f"Dip at {f:.0f} Hz ({dev[i]:.0f} dB) left alone: {why}. EQ can't fill a cancellation."))
        if len(left) == 3:
            break
    return left


def diagnose(freqs, positions, room_eq, f_low, f_max=300.0):
    """positions: complex seat responses after correction [position, freq].
    room_eq: the room EQ actually used, [(f, gain_db, q)]; filters on one
    feature (within 1/6 octave, same sign) are listed once, the biggest.
    Returns dict(fixed=[...], left=[...], tip=str | None)."""
    fixed, merged = [], []
    for f, g, q in sorted(room_eq, key=lambda p: (p[1] >= 0, p[1])):   # biggest cuts first
        # one line per feature: a stereo pair's twins, or sub and mains both cutting one boom
        if any(abs(np.log2(f / f0)) < 1 / 6 and (g < 0) == (g0 < 0) for f0, g0 in merged):
            continue
        merged.append((f, g))
    for f, g in sorted(merged):
        if g < 0:
            fixed.append(dict(kind="boom", hz=round(f), cut_db=round(-g, 1), room_m=round(C / (2 * f), 1),
                              text=f"Boom at {f:.0f} Hz cut by {-g:.1f} dB (a room resonance)."))
        else:
            fixed.append(dict(kind="lift", hz=round(f), lift_db=round(g, 1),
                              text=f"Gentle {g:.1f} dB lift at {f:.0f} Hz."))
    left = dips(freqs, positions, f_low, f_max)
    tip = None
    if left:
        d = left[0]
        if d["kind"] == "seat":
            tip = f"Try your seat about 30 cm forward or back: the {d['hz']} Hz dip should get shallower."
        elif d["kind"] == "wall":
            tip = (f"Try the speaker about 30 cm closer to the wall behind it: the {d['hz']} Hz dip "
                   f"should move up and get shallower.")
        else:
            tip = f"Moving the speaker or your seat by 30-50 cm may ease the {d['hz']} Hz dip."
    return dict(fixed=fixed, left=left, tip=tip)
