"""Number formats for the ADAU1701 parameter memory.

Parameters are 28-bit two's complement in 5.23 fixed point, stored as
4 bytes. SigmaStudio's biquads use the opposite sign for a1 and a2
(y = ... + a1 y1 + a2 y2), so they are negated here.

The order of the five coefficients in memory, and their addresses, come
from the SigmaStudio template export, not from this file.
"""
import numpy as np

FRAC_BITS = 23
MIN_RAW = -(1 << 27)
MAX_RAW = (1 << 27) - 1


def to_523(x):
    raw = int(np.clip(round(x * (1 << FRAC_BITS)), MIN_RAW, MAX_RAW))
    return (raw & 0x0FFFFFFF).to_bytes(4, "big")


def from_523(b):
    raw = int.from_bytes(b, "big") & 0x0FFFFFFF
    if raw & (1 << 27):
        raw -= 1 << 28
    return raw / (1 << FRAC_BITS)


def sigma_biquad(bq):
    """Standard (b0, b1, b2, a1, a2) -> SigmaStudio named coefficients."""
    b0, b1, b2, a1, a2 = bq
    return {"B0": b0, "B1": b1, "B2": b2, "A1": -a1, "A2": -a2}


def quantize(bq):
    """What the chip will actually run after 5.23 rounding."""
    return tuple(from_523(to_523(c)) for c in bq)
