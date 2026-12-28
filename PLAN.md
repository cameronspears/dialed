# Dialed design notes

I retired Dialed on December 28, 2026. This page preserves the original plan
and test results. See [recovery instructions](README.md#if-a-write-stops) for existing boards.

Working name. Goal: Dirac-style plug and play. Plug in board + mic, click Start,
follow the prompts, done. No SigmaStudio, no filter knowledge. Mac and Windows.

## How to start
1. Plug the KPX (board) and a USB measurement mic into the computer.
2. Pick "2-way speaker" or "stereo pair". That is the only choice.
3. Hold the mic 30 cm in front of the speaker. Click Start. The app plays quiet
   sweeps through each driver (tweeter always protected by a high-pass).
4. Move the mic to the listening spot and 2 more nearby spots. Click Start each time.
5. Done. The app writes the result to the board and it boots with it from then on.

## What the app does automatically
- Finds where each driver behaves well and picks the crossover (LR4), keeping
  the tweeter at about 2x its resonance or higher.
- Flattens each driver, matches levels, time-aligns them, picks polarity.
- Room correction in the bass (where EQ really works), power-averaged over
  positions. Cuts peaks fully, only gently lifts dips (nulls can't be fixed).
- Subsonic filter below the speaker's natural bass limit. Never boosts below it.
- Total boost capped at 3 dB, with matching gain trim, so the DSP can't clip.

## Honest limit vs Dirac
The ADAU1701 can only run IIR filters (no long FIR). So we match Dirac on
frequency response, crossover and timing between drivers, but cannot do Dirac's
full impulse/phase correction. For a DIY speaker, the automatic crossover is a
bigger win than that anyway.

## Status
Done and checked in simulation (`python3 tests/test_sim.py`):
- Sweep stream, deconvolution, gating. Recovers simulated drivers within 0.5 dB,
  despite unknown latency, noise and a reflection.
- Automatic 2-way design: within +-0.4 to +-1.2 dB (250 Hz-18 kHz) across 7
  different simulated speakers. Still holds after 5.23 fixed-point rounding.
- Room correction removes bass peaks; total boost within 3 dB.

Not done / not verified:
1. **Talking to the KPX: working on Mac (2026-11-02).** It shows up as ADI USBi
   0456:7031 with firmware already running. `dialed/usbi.py` speaks ADI's USBi I2C
   requests (taken from the BSD-licensed Clockworks A2B port) through libusb, no
   drivers needed. Verified by reading the KPX's own firmware EEPROM at 0x51 (an
   FX2 boot image). That address is write-protected in code so it can't be bricked.
   Board reached 2026-11-02 once the cable/switches were fixed: DSP at 0x34, boot
   EEPROM (24C64, 8 KB) at 0x50. Stock program backed up to `backups/` (read twice,
   identical). `dialed/eeprom.py` parses and rebuilds it byte for byte. Stock image:
   687 of 1024 instructions, 426 parameters, 5320 of 8192 bytes. Our template must
   fit in 8 KB. The board's boot program is Dayton's factory stereo program
   (mirrored L/R bass-boost tables, no woofer/tweeter split). None of the 11 Pria 5
   .dspproj EQ sets match it, consistent with PROJECT_STATE: tunings were only
   ever loaded to RAM, so the speaker boots factory after a power cycle.
   Live readback of DSP RAM over the KPX works (program RAM identical to the boot
   copy). **Template plan:** user loads keeper T26 from SigmaStudio to RAM as usual,
   moves the KPX USB to the Mac with the board still powered, and we read back the
   compiled program + params + registers. That gives a T26 boot image (which also
   persists T26), and its EQ slots get mapped by matching the T26 .dspproj rows.
   Pria 5 .dspproj files parse with the repo's NRBF reader
   (`pria-5/.../2026-09-29_dsp_project_audit/read_nrbf.py`). On Windows, libusb
   needs WinUSB (via Zadig), which stops SigmaStudio using the KPX until it's switched back.
2. **DSP program: first template captured (2026-11-02).** User wrote Pria 5
   Tuning 31 (bass-management variant) to EEPROM from SigmaStudio; backed up and
   mapped in `templates/pria5_t31_bass.json`: woofer 10 biquad slots, tweeter 4,
   B0 B1 B2 A1 A2 with A negated (confirmed on hardware). Live param RAM writes and
   EEPROM writes from the Mac both verified with identical-data writes. Delay slot
   not yet identified. Original plan text:
    The ADAU1701 instruction set is not public, so we build one
   fixed layout in SigmaStudio once (common EQ -> split -> per-way EQ and
   crossover -> delay -> gain), export its parameter addresses and EEPROM image,
   and ship that. The app only rewrites filter numbers. Biquad memory order and
   the EEPROM format get confirmed from that export.
3. **Guided run built (2026-11-02):** `python -m dialed.run --cal <umik file>`.
   `dialed/board.py` (slots, mute, delay 0-4, snapshot/restore, page-wise EEPROM
   save with backup + verify; hardware-checked with identity writes),
   `dialed/audio.py` (play/record, auto level, UMIK cal), `dialed/run.py` (flow).
   Rehearsed end to end on a fake board holding the real T31 image
   (`tests/test_run_sim.py`): +-0.38 dB, protection + bass management untouched,
   decline restores exactly. Not yet run acoustically on the real speaker.
   Old item: **Live audio I/O** (play through analog in or Bluetooth, record from the mic)
   and the mic's calibration file.
4. **App window and installers** for Mac and Windows.
5. **Real-world test:** your speaker, our result vs a manual REW tune.

## Hardware
- KABD-250 + KPX (set to USBi + IIC).
- Mic: miniDSP UMIK-1 or UMIK-2 (USB, per-unit calibration file). Same mics
  Dirac uses.

## Upgrade to lab-grade method (2026-11-02, done in simulation)
- 7 directions at 1 m (on-axis, +-10 deg vertical, +-15/+-30 deg horizontal), auto gate
  from the first reflection, linearity check (backs off if limiters/bass mgmt compress),
  harmonic distortion check (Farina; flags >3%).
- `dialed/xover.py`: one optimiser fits each driver's acoustic output to LR4, then
  refines crossover sections, EQ, levels, polarity, tweeter delay together for a flat
  listening window and no off-axis notches. Tweeter sections never go below the safe fc.
- Closed loop: re-measures with the tuning and refines; room EQ checked at the seat.
- Report PNG + JSON vs the previous tuning (`dialed/report.py`).
- Targets: speaker flat on the listening window; at the seat, bass-only house curve
  (+3 dB below ~120 Hz). Bass lift could become a user setting (Harman: +4-6 dB).
- Directional simulated speaker (`tests/speaker_model.py`, piston directivity, real
  vertical path differences, reflections, realistic room): TRUE listening window
  +-0.48 dB; room bass peaks +3.4 -> +0.2 dB over 5 seat spots; checks within 0.3 dB.

## Any speaker design (built 2026-11-02, simulated; real board read-checked)
- Templates (schema 2) describe each output: role, speaker, slots, fixed slots, delay.
- The tuner finds the template on its own from the board's program hash. It refuses an unknown program.
- Layouts: full-range, 2-way, 3-way, stereo pairs, subwoofer (topology.py plans slot use).
- Run flow (run.py):
  1. Safe wiring probe (catches a miswired tweeter or swapped L/R).
  2. Near-field box type (sealed/ported) sets the subsonic filter and the room-EQ boost floor.
  3. 1 m lab per speaker; the second speaker of a pair is measured on-axis only.
  4. N-way optimiser (xover.py), then the closed-loop check.
  5. Seat (seat.py): L/R level and time match; sub crossover, delay, polarity and level; room EQ.
- Engines (engine.py, ENGINES.md):
  - Build a template from a SigmaStudio export (cell naming convention).
  - Install from the Mac: back up, write changed pages, verify, then load live by replaying the boot image.
- Simulated results (TRUE model):
  - Listening window: 2-way ±0.36, 3-way ported ±0.77, 2-way stereo ±0.65/0.75, full-range ±1.2–1.35 to 10 kHz.
  - Seat bass peaks ≤ +1.2 dB. L/R within 0.04 dB and 0 ms. Sub adds +1.5 dB vs power sum.
- Not done:
  - No real acoustic run yet (needs the UMIK-1 and its calibration file).
  - Engines are not built in SigmaStudio yet; the engine install has only run in simulation.
- Near-field splice (built):
  - Every bass/mid driver is measured at 1 cm. Below the 1 m window's limit that data replaces the gated data.
  - The baffle step is fitted from magnitude and phase in the overlap. A ported box gets its port output added by physics (measure.port_factor), so no port measurement is needed.
  - Box type now comes from the slope dip in the cone's near-field; it catches lossy ports too.
  - Effect in simulation:
    - Bass/mid data error at 150-300 Hz: 2-4 dB -> 0.3-0.4 dB.
    - Normal room: same final result.
    - Small room (2.5 ms window): the 3-way improves from +-0.91 to +-0.68 dB, and its crossover stays at the mid's real limit (346 Hz instead of 576).
  - Limit: a very lossy port tuned at 30 Hz can read as sealed. The only effect is a gentler subsonic filter.

## Crossover slopes, bass dynamics, minimal room EQ (built)

**Crossover slopes.** Targets stay acoustic Linkwitz-Riley. Slope is chosen
per crossover, no user choice:
- 48 dB/oct (LR8) into every tweeter, and wherever two drivers share under
  an octave of clean overlap, if both sides keep 2+ EQ filters.
- 24 dB/oct (LR4) otherwise, including the sub crossover (LR8 group delay at
  80 Hz is too long).
- In simulation:
  - Tight 2-way: ±0.57 → ±0.40 dB, tweeter drive in the bass −50 → −96 dB.
  - Normal 2-way: same flatness, −25 → −58 dB tweeter drive.
- Not offered:
  - Butterworth, Bessel, 1st/2nd order: wider overlap means more lobing and
    more tweeter excursion.
  - Linear-phase FIR: doesn't fit on the ADAU1701.

**Bass dynamics** (`dialed/dynamics.py`). Lessons from Pria 5: every limiter
setting was a guess, and the woofer-detected final limiter pulled the
tweeter down too.
- **Level calibration.** The engine limiter's fixed threshold is a reference
  inside the DSP. A quiet tone staircase finds the source → DSP offset (sim:
  exact).
- **Clean limit.** CEA-2010-style 6.5-cycle bursts at rising level, measured
  at 1 m (sub: at the seat), so the mic never clips.
  - Readings are referred back to the cone with the near-field response.
  - It stops at 10 % distortion or 2 dB compression.
  - Sim: within ~1 dB of the true 10 % point.
- **Limiter.** It acts only on the band below the split. The split is 1.5×
  the highest frequency that can overdrive the driver, or there is no
  limiter at all when the amp can't.
  - Its detector is fitted to the measured limit.
  - It is then tightened on music through a minimum-phase cone model:
    steady tones alone let mixed kick + bass through by ~3 dB.
  - Sim truth on music it never saw, at full volume: cone 0.81 × Xmax with
    the limiter, ~2 × without.
- **Phase.** Upper drivers get a matching all-pass, so the crossover is
  untouched.
- **Sub crossover** is raised (≤ 120 Hz) when that keeps the mains under
  their limit.
- **Loudness.** A parallel low-shelf lift (+12 dB max) fades with program
  level and is calibrated to seat SPL from the UMIK Sens Factor.
  - Lift: +10 dB at 50 dB SPL, +4 at 60, +2 at 70, +0.5 at 80.
  - Gentler than ISO 226 in the middle, on purpose.
- **Engine.** Dialed writes only biquads; the compressors are fixed in
  SigmaStudio (ENGINES.md). The Pria T31 engine has no dynamics cells, so
  its own limiters are left alone.

**Minimal room correction.**
- Room EQ is only below 300 Hz (was 500), with at most 3 filters.
- It ignores anything within 1 dB of target, makes no filter weaker than
  1 dB, and boosts at most 3 dB (none near the box limit).
- Everything above 300 Hz is speaker correction from the anechoic (gated
  plus near-field) data.

**Not verified.**
- The Sens Factor convention (94 dB SPL reading) varies between sources;
  the lift only shifts by that error.
- None of this has run on real hardware or SigmaStudio yet.

## Room story: what was fixed, what was left, one tip (built)

- `dialed/roomdiag.py`: booms cut (room resonances) and dips left alone, each with a likely cause: seat null (dip changes a lot across the 5 positions) or wall bounce (same everywhere; wall distance = 343 / (4 f)). One placement tip. In `summary["room"]`, shown on the app's results card.
- Room EQ now never boosts within 1/3 octave of a cancellation dip (`design_room(keep_dips=...)`). Before, it put a 3 dB boost beside the 65 Hz dip. Side effect: ~3 dB less headroom trim needed.
- That louder chain exposed limiter over-fitting: tightening now uses three different music tracks (seeds 1-3), truth is checked on seeds 7-9. All layouts pass; cone 0.77-0.89 x Xmax with the limiter.
- Sim: `System.room_boom` (1.6 = boomy demo room). Tests keep 1.0.
- Not verified: the seat-null / wall-bounce rule on real rooms.

## Automatic layout: mono, stereo, sub (built)

- `dialed/layout.py`: on a board with an unknown program (or a library engine), Dialed loads the probe engine (`two_way_stereo`) into working memory only, all outputs muted at boot, then plays the wiring probe's low-level, bass-filtered sweep on each output. Tweeter = strong treble; no treble at all = a bass sweep (safe) decides sub or nothing; a passive sub counts as a sub only with almost no treble (< -25 dB). The pattern picks the engine from ENGINES.md; the board's own program is reloaded after.
- Then one yes installs it (backup first, as `engine.install`). Declining leaves the board exactly as it was. A custom engine (e.g. Pria's) is never probed or swapped.
- Two swapped wires are named ("swap those two wires"); other patterns say how to wire the closest layout.
- Sim: the running program picks the board; DAC i drives the system's i-th output. New layouts `full + sub`, `2-way + sub`. `tests/test_layout_detect.py`: all 7 layouts found from a fresh board, swapped wires, declined install, custom engine kept, fresh board -> tuned.
- Not verified: real drivers' treble balance (thresholds from the sim models), and a live program load on the real KPX. Not supported: a single one-driver speaker (no engine for it).
- Loudness lift fix: its level detector now hears the program from 300 Hz up (one biquad: high-pass x gain), so a bass-heavy track no longer reads louder than it sounds and gets too little lift. Checked against A-weighted seat level at three volumes: within ~0.6 dB of the law (was up to 2.3 dB off).
