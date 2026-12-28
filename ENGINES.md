# SigmaStudio engines

Dialed is retired. These are prototype notes. For an interrupted install,
[check the saved program](README.md#if-a-write-stops) first.

An engine is a fixed DSP program with empty, flat filter slots and delays per
output. Dialed fills the slots (crossovers, EQ, protection, room correction,
levels, delays) from the Mac. You build each engine once in SigmaStudio on
Windows. The original command to install it from a Mac on a compatible board was

```bash
python -m dialed.engine install templates/<engine>.json
```

The tuner finds the right engine by itself: it reads the board's program and
matches it to a template.

## The library to build

All outputs: 15 filter slots. Delays are in samples at 48 kHz.

Save each as `templates/<engine>.json` + `.bin` with exactly these names:
Dialed picks the engine for your wiring by name (`dialed/layout.py`).
Build `two_way_stereo` first: it is also the wiring probe (4 outputs it can
play one at a time, loaded into working memory only). Without it, only the
2-output engines can be told apart.

| Board | Engine | Outputs (DAC order) | Delay max |
|---|---|---|---|
| KABD-230/250 | `two_way_mono` | woofer, tweeter | 48 each |
| KABD-230/250 | `full_stereo` | L.full, R.full | 240 each |
| KABD-230/250 | `full_mono_sub` | full, sub | 240 / 480 |
| KABD-4100 | `two_way_stereo` | L.woofer, L.tweeter, R.woofer, R.tweeter | 240 each |
| KABD-4100 | `three_way_mono` | woofer, mid, tweeter (4th output silent) | 48 each |
| KABD-4100 | `two_one` | L.full, R.full, sub (4th output silent) | 240 / 240 / 480 |
| KABD-4100 | `two_way_mono_sub` | woofer, tweeter, sub | 240 / 240 / 480 |

Every bass output (sub, woofer, full) also gets the bass-dynamics cells
below. Budget check (ADAU1701), worst case `two_one`: 60 EQ biquads + 30
dynamics biquads + 3 limiters + 3 RMS compressors is about 750 of the 1024
instructions and about 520 of the 1024 parameter words. Total delay stays
under 1000 samples. If SigmaStudio reports the program too big, cut the EQ
cells to 12 bands first.

## Signal flow per engine

```
input L ─┐
         ├─ (mono engines: (L+R)/2) ─ [EQ <output>] ─ [Delay <output> max<N>] ─ DAC
input R ─┘
sub: (L+R)/2 ─ [EQ sub] ─ [Delay sub max480] ─ DAC
```

Bass outputs (sub, woofer, full) add the bass dynamics between EQ and delay:

```
in ─ [EQ X] ─┬───────────────────────── (+) ─┬─ [Lo X] ─ [Limit X] ─ (+) ─ [Delay X] ─ DAC
             └─ [Loud X] ─ [Loudness X] ─┘   │            ▲ detector  │
in ─ [LoudDetect X] ─────────► detector of [Loudness X]   │           │
                                             ├─ [Lo X] ─ [Detect X] ──┘ (taps Lo's output)
                                             └─ [Hi X] ───────────────────┘
```

- `in` is the same program signal the EQ gets: after any volume control,
  so the loudness lift follows the volume.
- `Lo X` output feeds both the limiter's audio input and `Detect X`.
- `Limit X`: Dynamics Processors → Peak, external detect, no post gain.
  Hard knee. Hold **30 ms**, Decay **20 dB/s**. Curve **(-90,-90), (-24,-24),
  (+6,-24)**: unity, then flat above -24 dB.
- `Loudness X`: Dynamics Processors → RMS, external detect, no post gain.
  RMS TC **500 ms**, Hold 0, Decay **20 dB/s**. Curve **(-90,-90), (-40,-40),
  (+6,-40)**. Its output adds to the main path.
- The limiter timing is Pria 5's bass limiter (Tuning 18-22, no pumping heard). Dialed never writes the
  compressors; it only fills the EQ cells, so their numbers must match.
- Leave the cells flat; `engine build` sets them idle in the image (Lo
  passes, the rest silent) until a tuning run fills them.
- A final safety limiter per output just before the DAC (Peak, internal
  detect, threshold -1 dBFS, Hold 10 ms, Decay 30 dB/s) is recommended.

- No crossover, protection or EQ blocks. Dialed puts all of those in the
  EQ slots.
- EQ block: the same multi-band single-precision EQ that Pria 5 uses.
  Its parameters are named like `EQ1940SingleS1B0`, five per band. Use 15
  bands, all flat.
- A volume control or limiter before the EQ is fine. Dialed never touches
  cells it doesn't know.

## Naming (this is how Dialed maps the engine)

| Cell name | Meaning |
|---|---|
| `EQ L.woofer` | filter slots for that output |
| `EQ woofer fixed2` | the first 2 slots stay as set in SigmaStudio, e.g. your own protection |
| `Delay R.tweeter max240` | that output's delay; set the block's max to the same number |
| `Lo woofer`, `Hi woofer` | 2 bands each: the limiter's band split |
| `Detect woofer` | 4 bands: the limiter's detector filter |
| `Loud woofer` | 1 band: the low-volume lift path |
| `LoudDetect woofer` | 1 band: the lift's level detector |
| `Limit woofer`, `Loudness woofer` | the two compressors (fixed settings above) |

- Outputs are named `<speaker>.<role>`, or just `<role>` for a single
  speaker.
- Roles: `sub`, `woofer`, `mid`, `tweeter`, `full`.

## Export and build (once per engine)

1. In SigmaStudio, link and compile. Then write the program to the board's
   EEPROM as usual (Self-boot memory).
2. Action → Export System Files into a folder. You need `IC 1.params` and
   `E2Prom.Hex`.
3. On the Mac, build the template:

```bash
python -m dialed.engine build --params "IC 1.params" --image E2Prom.Hex --name "2-way stereo" --out templates/two_way_stereo
```

The build checks:
- every output has a valid role;
- slots come in runs of 5;
- the layout has enough slots to tune;
- the program in the image is the one the template describes.

## Bring your own project

Any SigmaStudio project works if you rename its EQ and delay cells as
described above. For example, Pria 5 Tuning 31 would be:
- `EQ woofer fixed2` for the 10 woofer bands;
- `EQ tweeter` for its 4 bands;
- `Delay tweeter max4`.

Then export and build. The existing `templates/pria5_t31_bass.json` was
mapped by hand the same way and verified on hardware.
