"""Sweep measurement: build the test signal, recover impulse responses, and
turn them into frequency responses.

All sweeps for one speaker are played in a single audio stream, so any
playback latency (Bluetooth included) is the same for every driver and the
relative timing between drivers is preserved exactly.
"""
import numpy as np

from .biquad import FS


def log_sweep(f1=20.0, f2=20000.0, seconds=3.0, fs=FS):
    t = np.arange(int(seconds * fs)) / fs
    k = seconds / np.log(f2 / f1)
    s = np.sin(2 * np.pi * f1 * k * (np.exp(t / k) - 1))
    fade = int(0.01 * fs)  # avoid clicks at the ends
    s[:fade] *= np.linspace(0, 1, fade)
    s[-fade:] *= np.linspace(1, 0, fade)
    return s


def build_stream(sweep, n_channels, level_db=-12.0, gap_seconds=1.0, fs=FS):
    """One stream that plays the sweep on each channel in turn.

    Returns (stream[samples, channels], start_sample_per_channel).
    """
    gap = int(gap_seconds * fs)
    seg = len(sweep) + gap
    out = np.zeros((gap + seg * n_channels, n_channels))
    starts = []
    g = 10 ** (level_db / 20)
    for ch in range(n_channels):
        s0 = gap + ch * seg
        out[s0:s0 + len(sweep), ch] = sweep * g
        starts.append(s0)
    return out, starts


def deconvolve(recording, sweep):
    """Impulse response of the system that turned `sweep` into `recording`."""
    n = 1 << int(np.ceil(np.log2(len(recording) + len(sweep))))
    X = np.fft.rfft(sweep, n)
    Y = np.fft.rfft(recording, n)
    eps = 1e-6 * np.max(np.abs(X)) ** 2  # regularise outside the sweep band
    return np.fft.irfft(Y * np.conj(X) / (np.abs(X) ** 2 + eps), n)


def split_impulses(ir, starts, first):
    """Positions of each driver's impulse inside one deconvolved recording.

    `first` is where the first sweep's impulse sits (from find_latency). The
    others follow at the exact spacing used when building the stream.
    """
    return [first + (s - starts[0]) for s in starts]


def find_latency(ir, fs=FS):
    """Sample index of the first significant arrival in an impulse response."""
    a = np.abs(ir)
    peak = np.argmax(a)
    # first point within 20 dB of the peak, a little before it
    lead = np.nonzero(a[:peak + 1] > a[peak] * 0.1)[0][0]
    return max(lead - int(0.001 * fs), 0)


def gated_response(ir, start, freqs, gate_ms=6.0, fs=FS):
    """Complex response of ir[start : start+gate], with a half-Hann fade out.

    A short gate removes room reflections, giving a quasi-anechoic response
    that is valid above roughly 1000 / gate_ms Hz.
    """
    n = int(gate_ms * fs / 1000)
    seg = ir[start:start + n].copy()
    fade = n // 3
    seg[-fade:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, fade)))
    k = np.arange(len(seg))
    return np.exp(-2j * np.pi * np.outer(freqs, k) / fs) @ seg


def full_response(ir, start, freqs, length_ms=300.0, fs=FS):
    """In-room response including reflections (for bass / room correction)."""
    return gated_response(ir, start, freqs, gate_ms=length_ms, fs=fs)


def log_freqs(f1=20.0, f2=20000.0, per_octave=48):
    n = int(np.log2(f2 / f1) * per_octave) + 1
    return f1 * 2 ** (np.arange(n) / per_octave)


def smooth_db(freqs, mag_db, fraction=1 / 6):
    """Fractional-octave smoothing, averaged in power."""
    p = 10 ** (mag_db / 10)
    out = np.empty_like(mag_db)
    half = 2 ** (fraction / 2)
    for i, f in enumerate(freqs):
        m = (freqs >= f / half) & (freqs <= f * half)
        out[i] = 10 * np.log10(np.mean(p[m]))
    return out


def average_positions(mags_db):
    """Power-average magnitude responses taken at several mic positions."""
    return 10 * np.log10(np.mean([10 ** (m / 10) for m in mags_db], axis=0))


def remove_protection(freqs, h, protect_biquads, protect_hz, fs=FS):
    """Undo the safety high-pass used while measuring a tweeter.

    Below ~0.7x the protection frequency there is too little signal to trust,
    so the response is continued downward at -12 dB/octave from there (a
    tweeter falls at least that fast below its resonance).
    """
    from .biquad import response
    out = h / response(protect_biquads, freqs, fs)
    f_valid = 0.7 * protect_hz
    i = int(np.searchsorted(freqs, f_valid))
    low = freqs < f_valid
    out[low] = out[i] * (freqs[low] / freqs[i]) ** 2
    return out


def auto_gate_ms(ir, start, fs=FS, threshold=0.2, lo_ms=2.5, hi_ms=12.0):
    """Gate length that stops just before the first reflection.

    Use a sharp impulse (the tweeter's). After the direct peak has had
    0.4 ms to decay, the first return above `threshold` x peak is taken as
    the first reflection (floor, desk, wall).
    """
    a = np.abs(ir)
    peak = start + int(np.argmax(a[start:start + int(0.01 * fs)]))
    s0 = peak + int(0.0004 * fs)
    hit = np.nonzero(a[s0:s0 + int(hi_ms * fs / 1000)] > threshold * a[peak])[0]
    end = s0 + hit[0] - int(0.0003 * fs) if len(hit) else start + int(hi_ms * fs / 1000)
    return float(np.clip((end - start) * 1000 / fs, lo_ms, hi_ms))


def harmonic_distortion(ir, pos, freqs, sweep_s, f1=20.0, f2=20000.0, orders=(2, 3),
                        gate_ms=4.0, fs=FS):
    """Harmonic distortion vs fundamental frequency, in dB relative to the
    fundamental, from the same log-sweep measurement (Farina's method: the
    k-th harmonic's impulse arrives L*ln(k) before the main one)."""
    L = sweep_s / np.log(f2 / f1)
    fund = bq_db(gated_response(ir, pos, freqs, gate_ms, fs))
    out = {}
    for k in orders:
        p = pos - int(round(L * np.log(k) * fs))
        hk = bq_db(gated_response(ir, p, freqs * k, gate_ms, fs))
        out[k] = np.where(freqs * k < f2, hk - fund, -120.0)
    return out


def bq_db(h):
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))


def baffle_step(freqs, f_step):
    """Free-standing box: full level above f_step, -6 dB well below it."""
    return (0.5 + 1j * freqs / f_step) / (1 + 1j * freqs / f_step)


def port_factor(freqs, fb, q_loss=7.0):
    """Vented box: total output / cone output. The box air couples cone and
    port (port flow = -cone flow * wb^2 / (s^2 + s wb/Q + wb^2)), so the
    total is the cone times s(s + wb/Q) / (s^2 + s wb/Q + wb^2): the cone's
    near-field notch at fb is exactly where the port takes over."""
    s = 2j * np.pi * freqs
    wb = 2 * np.pi * fb
    return s * (s + wb / q_loss) / (s * s + s * wb / q_loss + wb * wb)


def splice(freqs, far, near, f_lo, f_hi, port_hz=None):
    """Join a near-field response (valid low, no room, no baffle step) to
    gated 1 m responses (valid above f_lo) for every direction row.

    In the overlap f_lo..f_hi the baffle step and level are fitted on axis,
    then each row's own level and timing (a straight phase line); below
    f_lo the near-field model is used, with a smooth crossfade between.
    For a ported box (port_hz) the port's output is added from physics."""
    if port_hz:
        near = near * port_factor(freqs, port_hz)
    S = (freqs >= f_lo) & (freqs <= f_hi)
    fo = freqs[S]
    ratio = smooth_db(freqs, bq_db(far[0]) - bq_db(near), 1 / 3)[S]
    phase = np.unwrap(np.angle(far[0][S] / near[S]))
    best = None
    for fb in np.geomspace(80, 1200, 120):
        # magnitude and the shelf's phase bump both pin the step down; the
        # unknown timing between the two recordings is a straight phase line
        sh = baffle_step(fo, fb)
        e_mag = ratio - bq_db(sh)
        e_mag -= np.median(e_mag)
        e_ph = phase - np.angle(sh)
        e_ph -= np.polyval(np.polyfit(fo, e_ph, 1), fo)
        err = float(np.sum(e_mag ** 2) + np.sum((8.7 * e_ph) ** 2))
        if best is None or err < best[0]:
            best = (err, fb)
    model = near * baffle_step(freqs, best[1])
    x = np.log(freqs / f_lo) / np.log(f_hi / f_lo)
    w = np.where(x <= 0, 1.0, np.where(x >= 1, 0.0, 0.5 + 0.5 * np.cos(np.pi * np.clip(x, 0, 1))))
    out = np.empty_like(far)
    for i, row in enumerate(far):
        r = row[S] / model[S]
        ph = np.unwrap(np.angle(r))
        b, a = np.polyfit(fo, ph, 1)
        gain = float(np.exp(np.median(np.log(np.abs(r)))))
        out[i] = w * model * gain * np.exp(1j * (a + b * freqs)) + (1 - w) * row
    return out, dict(baffle_hz=float(best[1]))
