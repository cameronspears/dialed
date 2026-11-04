"""Play test signals to the speaker and record the measurement mic.

Output and input are separate devices (e.g. Bluetooth to the KABD, USB
UMIK-1), so playback and recording run as two streams. That is fine: every
measurement plays all its sweeps in one stream, so the unknown offset
between the two streams cancels out.
"""
import threading
import time

import numpy as np
import sounddevice as sd

from .biquad import FS


def find_device(kind, prefer=()):
    """Index of an input/output device whose name contains a preferred word."""
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    devs = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d[key] > 0]
    for word in prefer:
        for i, name in devs:
            if word.lower() in name.lower():
                return i, name
    return None, None


def play_record(signal, out_dev, in_dev, fs=FS, tail_s=1.5, events=()):
    """Play `signal` (mono or [n, ch]) and record the mic meanwhile.

    `events` is a list of (seconds_after_start, callable), used to switch
    which driver is playing between sweeps.
    """
    sig = signal if signal.ndim == 2 else np.column_stack([signal, signal])
    chunks = []

    def cb(indata, frames, t, status):
        chunks.append(indata[:, 0].copy())

    timers = [threading.Timer(t, fn) for t, fn in events]
    with sd.InputStream(device=in_dev, channels=1, samplerate=fs, callback=cb):
        time.sleep(0.3)
        for t in timers:
            t.start()
        sd.play(sig.astype(np.float32), fs, device=out_dev, blocking=True)
        time.sleep(tail_s)
    for t in timers:
        t.join()
    return np.concatenate(chunks)


def noise_burst(seconds=1.0, fs=FS, seed=0):
    """Pink-ish noise, 200 Hz - 5 kHz, for setting the level."""
    n = int(seconds * fs)
    spec = np.fft.rfft(np.random.default_rng(seed).normal(size=n))
    f = np.fft.rfftfreq(n, 1 / fs)
    spec[(f < 200) | (f > 5000)] = 0
    spec[f > 0] /= np.sqrt(f[f > 0])
    x = np.fft.irfft(spec, n)
    return x / np.max(np.abs(x))


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)


def auto_level(out_dev, in_dev, start_db=-50.0, max_db=-12.0, want_snr=40.0, mic_max_db=-30.0,
               record=play_record, log=print):
    """Raise the test level in 6 dB steps until the mic hears it well above
    the room noise. Stops early to keep the speaker quiet and safe."""
    silence = record(np.zeros(int(0.5 * FS)), out_dev, in_dev, tail_s=0.2)
    floor = rms_db(silence)
    burst = noise_burst()
    level = start_db
    while True:
        rec = record(burst * 10 ** (level / 20), out_dev, in_dev, tail_s=0.3)
        heard = rms_db(rec)
        log(f"  level {level:+.0f} dBFS: mic {heard:+.1f} dB, room noise {floor:+.1f} dB")
        if heard - floor >= want_snr or heard >= mic_max_db or level + 6 > max_db:
            break
        level += 6
    snr = heard - floor
    # Linearity: 6 dB less in must give 6 dB less out in every band. If not,
    # a limiter / dynamic bass / the driver itself is compressing: back off.
    while level > start_db:
        a = _bands(record(burst * 10 ** (level / 20), out_dev, in_dev, tail_s=0.3))
        b = _bands(record(burst * 10 ** ((level - 6) / 20), out_dev, in_dev, tail_s=0.3))
        dev = float(np.max(np.abs(a - b - 6)))
        if dev <= 1.0:
            log(f"  linear at {level:+.0f} dBFS (within {dev:.1f} dB)")
            break
        log(f"  {level:+.0f} dBFS compresses by {dev:.1f} dB, backing off")
        level -= 6
        snr -= 6
    return level, snr


def _bands(rec, fs=FS, lo=150.0, hi=4000.0):
    """Third-octave band levels (dB) of a recording."""
    p = np.abs(np.fft.rfft(rec)) ** 2
    f = np.fft.rfftfreq(len(rec), 1 / fs)
    centres = lo * 2 ** (np.arange(int(np.log2(hi / lo) * 3) + 1) / 3)
    return np.array([10 * np.log10(np.sum(p[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))]) + 1e-30)
                     for c in centres])


def load_calibration(path):
    """UMIK-1/2 calibration file: rows of 'freq dB [phase]' after a header."""
    rows = []
    for line in open(path, encoding="latin-1"):
        parts = line.replace(",", " ").split()
        try:
            rows.append((float(parts[0]), float(parts[1])))
        except (ValueError, IndexError):
            continue
    return np.array(rows)


def read_sensitivity(path):
    """The UMIK 'Sens Factor' (mic dBFS at 94 dB SPL, the common reading of
    it), or None. Only used to set where the low-volume bass lift fades."""
    import re
    m = re.search(r"Sens Factor\s*=\s*([-+]?\d+(?:\.\d+)?)", open(path, encoding="latin-1").read())
    return float(m.group(1)) if m else None


def apply_calibration(freqs, h, cal):
    """Remove the mic's own response from a complex measurement."""
    if cal is None or not len(cal):
        return h
    corr = np.interp(np.log(freqs), np.log(cal[:, 0]), cal[:, 1])
    return h * 10 ** (-corr / 20)
