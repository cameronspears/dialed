"""A simulated 2-way speaker with real directivity, for testing.

Drivers are flat pistons in a baffle (directivity 2*J1(x)/x), tweeter
11 cm above the woofer, so vertical angles change the path difference
exactly as on a real speaker. All responses are frequency-domain.
"""
import numpy as np
from scipy.special import j1

from dialed import biquad as bq

C = 343.0
FS = bq.FS
WOOFER = [bq.highpass(55, 0.9), bq.lowpass(3000, 0.6), bq.peaking(1200, 3, 1.5),
          bq.peaking(4500, 7, 4), bq.lowpass(6000), bq.lowpass(6000)]
TWEETER = [bq.highpass(900, 1.3), bq.highpass(600, 0.6), bq.peaking(11000, 3, 2)]
TWEETER_GAIN = 10 ** (4 / 20)
W_RADIUS, T_RADIUS = 0.065, 0.013
W_Y, T_Y = -0.055, 0.055            # driver heights relative to the mic axis
W_DEPTH = 0.012                     # woofer acoustic centre behind tweeter (m)
DIRECTIONS = {"0": (0, 0), "V10": (0, 10), "V-10": (0, -10), "H15": (15, 0),
              "H-15": (-15, 0), "H30": (30, 0), "H-30": (-30, 0)}


def piston(f, radius, angle_deg):
    x = 2 * np.pi * f / C * radius * np.sin(np.radians(abs(angle_deg)))
    with np.errstate(invalid="ignore", divide="ignore"):
        d = np.where(x < 1e-6, 1.0, 2 * j1(x) / x)
    return d


def path(dist, y, depth, h_deg, v_deg):
    mx = dist * np.cos(np.radians(v_deg)) * np.cos(np.radians(h_deg))
    my = dist * np.sin(np.radians(v_deg))
    mz = dist * np.cos(np.radians(v_deg)) * np.sin(np.radians(h_deg))
    return np.sqrt((mx + depth) ** 2 + (my - y) ** 2 + mz ** 2)


def drivers(f, h_deg=0, v_deg=0, dist=1.0):
    """True complex (woofer, tweeter) responses at the mic, time zero = sound
    leaving the tweeter's plane, so both share one clock."""
    angle = np.degrees(np.arccos(np.cos(np.radians(h_deg)) * np.cos(np.radians(v_deg))))
    out = []
    for chain, gain, radius, y, depth in ((WOOFER, 1.0, W_RADIUS, W_Y, W_DEPTH),
                                          (TWEETER, TWEETER_GAIN, T_RADIUS, T_Y, 0.0)):
        r = path(dist, y, depth, h_deg, v_deg)
        h = bq.response(chain, f) * gain * piston(f, radius, angle) * (dist / r)
        out.append(h * np.exp(-2j * np.pi * f * r / C))
    return out


def reflections(f, dist=1.0):
    """Floor and side-wall bounces at 1 m (arrive ~3.5 and ~6 ms late)."""
    return 1 + 0.4 * np.exp(-2j * np.pi * f * 0.0035) + 0.3 * np.exp(-2j * np.pi * f * 0.006)


def room(f, k, boom=1.0):
    """Seat position k: room modes stay at the same frequencies (set by the
    room's size); only their strength and the reflection timing change.
    boom scales the modes (1.6: a typical boomy living room)."""
    v = [0, 1, -1, 0.5, -0.5][k % 5]
    modes = [bq.peaking(45, boom * (9 + 1.5 * v), 5), bq.peaking(70, boom * (-10 + 2 * v), 6),
             bq.peaking(110, boom * (6 - v), 4)]
    return 0.5 * bq.response(modes, f) + 0.2 * np.exp(-2j * np.pi * f * (0.012 + 0.0015 * v))
