"""Biquad filters (RBJ cookbook) and their frequency responses.

A biquad is a tuple (b0, b1, b2, a1, a2), normalised so a0 == 1, using the
standard convention y = b0 x + b1 x1 + b2 x2 - a1 y1 - a2 y2.
"""
import numpy as np

FS = 48000  # ADAU1701 on the KABD-250 runs at 48 kHz


def _norm(b0, b1, b2, a0, a1, a2):
    return (b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def peaking(f0, gain_db, q, fs=FS):
    A = 10 ** (gain_db / 40)
    w = 2 * np.pi * f0 / fs
    alpha = np.sin(w) / (2 * q)
    c = np.cos(w)
    return _norm(1 + alpha * A, -2 * c, 1 - alpha * A, 1 + alpha / A, -2 * c, 1 - alpha / A)


def lowpass(f0, q=0.7071, fs=FS):
    w = 2 * np.pi * f0 / fs
    alpha = np.sin(w) / (2 * q)
    c = np.cos(w)
    return _norm((1 - c) / 2, 1 - c, (1 - c) / 2, 1 + alpha, -2 * c, 1 - alpha)


def highpass(f0, q=0.7071, fs=FS):
    w = 2 * np.pi * f0 / fs
    alpha = np.sin(w) / (2 * q)
    c = np.cos(w)
    return _norm((1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + alpha, -2 * c, 1 - alpha)


def lr4_lowpass(f0, fs=FS):
    """Linkwitz-Riley 4th order = two cascaded Butterworth 2nd-order sections."""
    return [lowpass(f0, 0.7071, fs), lowpass(f0, 0.7071, fs)]


def lr4_highpass(f0, fs=FS):
    return [highpass(f0, 0.7071, fs), highpass(f0, 0.7071, fs)]


def response(biquads, freqs, fs=FS):
    """Complex response of a cascade of biquads at the given frequencies."""
    z = np.exp(-1j * 2 * np.pi * np.asarray(freqs) / fs)
    h = np.ones_like(z)
    for b0, b1, b2, a1, a2 in biquads:
        h *= (b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z)
    return h


def db(h):
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))


def lr8_lowpass(f0, fs=FS):
    """Linkwitz-Riley 8th order = two cascaded 4th-order Butterworths."""
    return [lowpass(f0, 0.5412, fs), lowpass(f0, 1.3066, fs)] * 2


def lr8_highpass(f0, fs=FS):
    return [highpass(f0, 0.5412, fs), highpass(f0, 1.3066, fs)] * 2


def allpass(f0, q=0.7071, fs=FS):
    """2nd-order all-pass. At Q 0.7071 it equals an LR4 low + high pair summed."""
    w = 2 * np.pi * f0 / fs
    alpha = np.sin(w) / (2 * q)
    c = np.cos(w)
    return _norm(1 - alpha, -2 * c, 1 + alpha, 1 + alpha, -2 * c, 1 - alpha)


def lowshelf(f0, gain_db, q=0.7071, fs=FS):
    A = 10 ** (gain_db / 40)
    w = 2 * np.pi * f0 / fs
    alpha = np.sin(w) / (2 * q)
    c = np.cos(w)
    sa = 2 * np.sqrt(A) * alpha
    return _norm(A * ((A + 1) - (A - 1) * c + sa), 2 * A * ((A - 1) - (A + 1) * c),
                 A * ((A + 1) - (A - 1) * c - sa), (A + 1) + (A - 1) * c + sa,
                 -2 * ((A - 1) + (A + 1) * c), (A + 1) + (A - 1) * c - sa)


def minus_one(b):
    """The biquad H - 1 (same poles): a parallel path that adds H's change."""
    b0, b1, b2, a1, a2 = b
    return (b0 - 1, b1 - a1, b2 - a2, a1, a2)


def gain(db_):
    return (10 ** (db_ / 20), 0.0, 0.0, 0.0, 0.0)
