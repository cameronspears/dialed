"""Bass dynamics: how loud each bass driver can really play, a limiter that
holds it there, and loudness that keeps the bass full at low volume.

Three regimes, one smooth law (what Pria 5 was tuned toward by hand):
  quiet   - bass lifted along the equal-loudness contours, fading out by a
            normal listening level (calibrated in dB SPL at the seat);
  normal  - exactly the tuned response;
  loud    - only the deep bass is held back, and only on the peaks that
            would push the cone past its clean limit. Mids and treble are
            never pulled down with it.

The limit is measured, not guessed: short tone bursts (CEA-2010 style,
6.5 cycles) at rising level, mic at the cone, stopping at the first sign of
strain (10 % distortion or 2 dB compression). The limiter's detector is a
filter shaped like the measured limit, so 0 dB on the detector means "at
the limit" at every frequency (an excursion-model limiter, like the ones in
commercial smart speakers, but fitted to this speaker).

Engine side (fixed in SigmaStudio, see ENGINES.md), per bass output:
  in -> EQ -> (+ Loud path x loudness gain) -> Lo/Hi split -> Lo x limiter + Hi -> delay
The limiter (peak, external detector, hold 30 ms, release 20 dB/s, flat
above LIMIT_DB) senses Detect(Lo). The loudness gain (RMS, flat above
LOUD_DB) senses LoudDetect(program input). Dialed writes only biquads.
"""
import numpy as np
from scipy.optimize import least_squares
from scipy.signal import sosfilt

from . import biquad as bq

FS = bq.FS
# fixed in the engine
LIMIT_DB, HOLD_MS, DECAY_DB_S = -24.0, 30.0, 20.0
LOUD_DB, LOUD_TC_MS = -40.0, 500.0
# design
THD_LIMIT_DB = -20.0          # 10 % distortion: the clean limit (Klippel's Xmax definition)
COMPRESSION_LIMIT_DB = 2.0
MARGIN_DB = 3.0               # the limiter holds this far below the measured limit
UNBOUNDED_DB = 6.0            # "never reached": the DAC runs out first
LOUD_SHELF_HZ, LOUD_BOOST_DB = 100.0, 12.0
REF_SPL = 80.0                # loudness lift has faded to ~0.5 dB at this seat level
LOUD_SPAN_DB = 30.0           # full lift this far below REF_SPL
LOUD_DETECT_HZ = 300.0   # lift detector: level from the mids up (like A-weighting)
CAL_DETECT_DB = 20.0          # detector gain for the level calibration
THIRD_OCTAVES = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250]

BYPASS = dict(lo=[bq.gain(0)], hi=[(0.0,) * 5], detect=[(0.0,) * 5], loud=[(0.0,) * 5],
              loud_detect=[(0.0,) * 5])


# --- signals ------------------------------------------------------------------
def burst(f, level_db, cycles=6.5, fs=FS):
    n = int(round(cycles * fs / f))
    t = np.arange(n) / fs
    return 10 ** (level_db / 20) * np.hanning(n) * np.sin(2 * np.pi * f * t)


def staircase(f, levels_db, step_s=0.15, fs=FS):
    n = int(step_s * fs)
    t = np.arange(n * len(levels_db)) / fs
    amp = np.repeat(10 ** (np.asarray(levels_db) / 20), n)
    return amp * np.sin(2 * np.pi * f * t), n


def _locate(rec, sent):
    m = 1 << int(np.ceil(np.log2(len(rec) + len(sent))))
    c = np.fft.irfft(np.fft.rfft(rec, m) * np.conj(np.fft.rfft(sent, m)), m)[:len(rec)]
    return int(np.argmax(np.abs(c)))


def analyse_burst(rec, sent, f, fs=FS, orders=(2, 3, 4, 5), corr=None):
    """(fundamental dB, THD dB re fundamental, mic peak) of one recorded burst.
    corr(freq) -> dB: how much louder the cone's near-field is than the mic
    position at that frequency; it turns a distant (or in-room) reading
    into distortion at the cone."""
    i = _locate(rec, sent)
    seg = rec[i:i + len(sent)]
    m = 8 * (1 << int(np.ceil(np.log2(len(sent)))))
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), m))
    fr = np.fft.rfftfreq(m, 1 / fs)

    def peak(k):
        w = (fr > k * f * 0.85) & (fr < k * f * 1.15)
        return float(np.max(spec[w])) if w.any() else 0.0
    c = (lambda k: 10 ** ((corr(k * f) - corr(f)) / 20)) if corr else (lambda k: 1.0)
    h1 = peak(1)
    thd = np.sqrt(sum((peak(k) * c(k)) ** 2 for k in orders)) / max(h1, 1e-30)
    return 20 * np.log10(max(h1, 1e-30)), 20 * np.log10(max(thd, 1e-12)), float(np.max(np.abs(seg)))


def knee(levels_db, rec, n_step, f, fs=FS):
    """Input level where a staircase stops rising (the limiter's onset)."""
    i = _locate(rec, staircase(f, levels_db, n_step / fs)[0])
    m = []
    for k in range(len(levels_db)):
        seg = rec[i + k * n_step + n_step // 3:i + (k + 1) * n_step]
        m.append(10 * np.log10(np.mean(seg ** 2) + 1e-30))
    lv, m = np.asarray(levels_db, float), np.asarray(m)
    best = None
    for k in np.arange(lv[2], lv[-3], 0.1):
        lin = lv <= k
        c = np.mean(m[lin] - lv[lin])
        e = np.sum((m - np.minimum(lv + c, k + c)) ** 2)
        if best is None or e < best[0]:
            best = (e, k)
    return float(best[1])


def test_track(seconds=8.0, fs=FS, seed=1):
    """Loud bass-heavy music stand-in: kick drums, a low bass line, mids.
    Peak 0 dBFS, crest factor ~12 dB like mastered pop/EDM. Other seeds
    give other notes, kick tunings and tempos (for independent checks)."""
    rng = np.random.default_rng(seed)
    kick_hz, beat = 45.0, 0.5
    notes = [41.2, 55.0, 49.0, 36.7]
    if seed != 1:
        kick_hz, beat = rng.uniform(38, 62), rng.choice([0.375, 0.43, 0.5])
        notes = list(rng.choice([30.9, 32.7, 36.7, 41.2, 43.7, 49.0, 55.0, 61.7, 73.4], 4))
    t = np.arange(int(seconds * fs)) / fs
    x = np.zeros_like(t)
    for start in np.arange(0, seconds, beat):    # kick: pitch drops 2x to kick_hz
        k = t >= start
        tt = t[k] - start
        ph = 2 * np.pi * (kick_hz * tt + kick_hz * 0.04 * (1 - np.exp(-tt / 0.04)))
        x[k] += np.sin(ph) * np.exp(-tt / 0.15)
    for j, f in enumerate(notes * int(np.ceil(seconds / len(notes)))):
        k = (t >= j) & (t < j + 1)
        tt = t[k] - j
        x[k] += 0.6 * sum(np.sin(2 * np.pi * f * h * tt) / h for h in (1, 2, 3)) * np.minimum(1, tt / 0.01)
    n = rng.normal(size=len(t))
    n = sosfilt(_sos([bq.highpass(200, 0.7), bq.lowpass(5000, 0.7)]), n)
    x += 0.25 * n / np.std(n)
    return x / np.max(np.abs(x))


# --- the engine's processing, sample by sample ------------------------------------
def _sos(biquads):
    return np.array([[b0, b1, b2, 1.0, a1, a2] for b0, b1, b2, a1, a2 in biquads]) if biquads else None


def filt(biquads, x):
    s = _sos(biquads)
    return x.copy() if s is None else sosfilt(s, x)


def limiter_gain(det, threshold_db=LIMIT_DB, hold_ms=HOLD_MS, decay_db_s=DECAY_DB_S, fs=FS):
    """Peak limiter, instant attack, hold then constant-rate release; flat
    output above the threshold (the ADAU1701 peak compressor, hard knee)."""
    thr = 10 ** (threshold_db / 20)
    a = np.abs(det)
    g = np.ones_like(a)
    if a.max() <= thr:
        return g
    hold, r = int(hold_ms * fs / 1000), 10 ** (-decay_db_s / 20 / fs)
    env, left = 0.0, 0
    for n, v in enumerate(a.tolist()):
        if v >= env:
            env, left = v, hold
        elif left:
            left -= 1
        else:
            env *= r
        if env > thr:
            g[n] = thr / env
    return g


def loud_gain(det, threshold_db=LOUD_DB, tc_ms=LOUD_TC_MS, fs=FS):
    """RMS compressor, flat above the threshold: the lift path's gain."""
    from scipy.signal import lfilter
    k = np.exp(-1000 / (tc_ms * fs))
    p = lfilter([1 - k], [1, -k], det ** 2)
    return np.minimum(1.0, 10 ** (threshold_db / 20) / np.sqrt(np.maximum(p, 1e-30)))


def process(x, chain, dyn=None):
    """One output's DAC signal for program input x (before the delay)."""
    y = filt(chain, x)
    if not dyn:
        return y
    lift = filt(dyn["loud"], y)
    if np.any(lift):
        y = y + loud_gain(filt(dyn["loud_detect"], x)) * lift
    lo, hi = filt(dyn["lo"], y), filt(dyn["hi"], y)
    return limiter_gain(filt(dyn["detect"], lo)) * lo + hi


# --- design -----------------------------------------------------------------------
def limit_curve(freqs, points, ported):
    """Measured limit points {f: DAC dBFS} -> curve on freqs. Below the
    lowest point a vented box unloads (limit falls 12 dB/oct); a sealed one
    stays flat. Above the highest it stays flat (cautious)."""
    fp = np.array(sorted(points))
    lp = np.array([points[f] for f in fp])
    c = np.interp(np.log2(freqs), np.log2(fp), lp)
    below = freqs < fp[0]
    if ported:
        c[below] = lp[0] - 12 * np.log2(fp[0] / freqs[below])
    return c


def need(freqs, chain_db, lmax_db):
    """How far a full-scale input would push past the limit (dB, >0 = over).
    The DAC itself stops at 0 dBFS."""
    return np.minimum(chain_db, 0.0) - lmax_db


def plan_split(freqs, chain_db, lmax_db):
    """Lo/Hi split frequency: 1.5x above the highest frequency that can go
    over the limit, or None when the amp can't overdrive the driver at all."""
    over = (need(freqs, chain_db, lmax_db) > -MARGIN_DB) & (freqs < 400)
    if not over.any():
        return None
    return float(np.clip(1.5 * freqs[over][-1], 40.0, 300.0))


def design_detector(freqs, lmax_db, f_split, n_slots, threshold_db=LIMIT_DB):
    """Detector filter W with |W·Lo| = threshold / limit at each frequency
    (in the band where the limiter acts), as n_slots biquads."""
    lo_db = bq.db(bq.response(bq.lr4_lowpass(f_split), freqs))
    tgt = threshold_db - (lmax_db - MARGIN_DB) - lo_db
    band = (freqs >= 15) & (freqs <= f_split)
    f, t = freqs[band], tgt[band]
    n_pk = max(n_slots - 1, 0)
    f0 = float(f[np.argmax(t)])

    def chain(x):
        b = [bq.lowpass(np.exp(x[0]), np.exp(x[1]))]
        for k in range(n_pk):
            b.append(bq.peaking(np.exp(x[3 + 3 * k]), x[4 + 3 * k], np.exp(x[5 + 3 * k])))
        g = x[2]
        b[0] = tuple(v * 10 ** (g / 20) if i < 3 else v for i, v in enumerate(b[0]))
        return b

    def resid(x):
        e = bq.db(bq.response(chain(x), f)) - t
        return np.where(e < 0, 4 * e, e)          # under-detecting lets the cone overshoot

    x0 = [np.log(max(f0, 20.0)), np.log(0.7), float(np.max(t))]
    lo, hi = [np.log(15), np.log(0.4), -60], [np.log(400), np.log(3), 23]
    for k in range(n_pk):
        x0 += [np.log(f0 * 2 ** (k - n_pk / 2 + 0.5)), 0.0, np.log(1.0)]
        lo += [np.log(15), -15, np.log(0.4)]
        hi += [np.log(400), 15, np.log(5)]
    x = least_squares(resid, np.clip(x0, np.array(lo) + 1e-6, np.array(hi) - 1e-6), bounds=(lo, hi)).x
    w = chain(x)
    err = bq.db(bq.response(w, f)) - t
    return w, float(np.min(err)), float(np.max(err))


def loudness(seat_gain_db, sens_db):
    """Lift path and its detector gain. seat_gain_db: seat level (mic dBFS)
    of a 0 dBFS-RMS program at the DSP input; sens_db: the mic's dBFS at
    94 dB SPL (UMIK 'Sens Factor'). Without it the lift fades by a program
    level of -18 dBFS RMS, about full volume."""
    lift = [bq.minus_one(bq.lowshelf(LOUD_SHELF_HZ, LOUD_BOOST_DB, 0.5))]
    if sens_db is None:
        x_star = -18.0 - LOUD_SPAN_DB
    else:
        k = seat_gain_db - sens_db + 94.0           # SPL of a 0 dBFS-RMS (mid-band) program
        x_star = REF_SPL - LOUD_SPAN_DB - k
    # the detector hears the program as the ear judges level, from the mids
    # up: a bass-heavy track must not read louder (and get less lift) than it sounds
    b0, b1, b2, a1, a2 = bq.highpass(LOUD_DETECT_HZ, 0.7071)
    g = 10 ** ((LOUD_DB - x_star) / 20)
    return lift, [(g * b0, g * b1, g * b2, a1, a2)]


def lift_db(program_spl, f=40.0, ref=REF_SPL):
    """Bass lift (dB at f) at a program level, as the engine will apply it."""
    g = min(1.0, 10 ** (-(program_spl - (ref - LOUD_SPAN_DB)) / 20))
    s = bq.response([bq.minus_one(bq.lowshelf(LOUD_SHELF_HZ, LOUD_BOOST_DB, 0.5))], np.array([f]))[0]
    return float(bq.db(1 + g * s))


def steady_check(freqs, chain, dyn, lmax_db, f_check):
    """Full-scale sine at each check frequency through the engine model:
    worst DAC level above the measured limit (dB; <= -MARGIN_DB+0.5 is good)."""
    worst = -99.0
    for f in f_check:
        t = np.arange(int(0.6 * FS)) / FS
        y = process(np.sin(2 * np.pi * f * t), chain, dyn)
        lvl = 20 * np.log10(np.max(np.abs(y[len(y) // 2:])) + 1e-12)
        worst = max(worst, lvl - float(np.interp(np.log2(f), np.log2(freqs), lmax_db)))
    return worst


def cone_model(freqs, lmax_db, n):
    """Minimum-phase filter (rfft bins of an n-point FFT) whose output is 1.0
    exactly at the measured limit: the cone's excursion in "limit units".
    A driver in a box is minimum phase, so the limit's shape fixes its phase."""
    f = np.fft.rfftfreq(n, 1 / FS)
    lf = np.log(np.maximum(f, freqs[0] / 2))
    mag_db = -np.interp(lf, np.log(freqs), lmax_db)
    logm = np.log(10) * mag_db / 20
    cep = np.fft.irfft(logm, n)
    fold = np.zeros(n)
    fold[0], fold[n // 2] = cep[0], cep[n // 2]
    fold[1:n // 2] = 2 * cep[1:n // 2]
    return np.exp(np.fft.rfft(fold, n))


def tighten(freqs, lmax_db, chain, cells, rounds=4, track=None):
    """Play bass-heavy music at full scale (lift active from a silent start,
    the worst case) through the engine model and the cone model; raise the
    detector gain until the modelled cone stays under the limit minus the
    margin. Steady tones alone miss this: on mixed kick + bass the detector's
    phase and the cone's differ. Returns (detect biquads, peak in limit units)."""
    x = test_track() if track is None else track
    n = 1 << int(np.ceil(np.log2(len(x) + FS)))
    E = cone_model(freqs, lmax_db, n)
    goal = 10 ** (-MARGIN_DB / 20)
    det = list(cells["detect"])
    peak = 0.0
    for _ in range(rounds):
        y = process(x, chain, dict(cells, detect=det))
        peak = float(np.max(np.abs(np.fft.irfft(np.fft.rfft(y, n) * E, n)[:len(x)])))
        if peak <= goal * 1.02:
            break
        k = min(peak / goal, 4.0)
        b0, b1, b2, a1, a2 = det[0]
        det[0] = (b0 * k, b1 * k, b2 * k, a1, a2)
    return det, peak
