# Dialed

Automatic speaker tuning for DIY speakers on Dayton Audio's ADAU1701 amp boards
(KABD-230/250/4100), programmed through a Dayton KPX. Plug in, follow the mic,
listen, save. No settings to choose.

> **Status: early.** Every layout is tested end to end against a detailed
> simulator, but Dialed has not yet been run on real hardware. It writes your
> board's boot memory (always after a backup and your yes). Try it only if
> you're comfortable restoring a backup.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/results-dark.jpg"><img src="docs/images/results-light.jpg" alt="Dialed's results screen: the speakers' response before and after, and what was fixed at the seat"></picture>

<p>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/welcome-dark.jpg"><img src="docs/images/welcome-light.jpg" alt="Welcome screen" width="32%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-dark.jpg"><img src="docs/images/setup-light.jpg" alt="Setup: Dialed found a stereo pair of 2-way speakers" width="32%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/measure-dark.jpg"><img src="docs/images/measure-light.jpg" alt="Measuring: where the mic goes, and what it hears" width="32%"></picture>
</p>

## What it does

1. **Finds your wiring.** One speaker or two, 2-way or 3-way, with or without a
   sub. It sets the board up to match, after you say yes.
2. **Tunes the speaker.** The mic goes 1 m around the speaker. Dialed designs the
   crossover (LR4 or LR8, picked per crossover), EQ, levels, polarity and
   driver timing for a flat listening window. The speaker sounds right in any room.
3. **Fits it to your room.** The mic goes to your seat. Dialed makes only gentle
   fixes: it cuts bass booms (at most 3 cuts, below 300 Hz) and matches levels
   and timing between speakers and sub. It never fills dips it can't fix, and it
   tells you why each one is left alone.
4. **Protects and fills out the bass.** Short tone bursts find each bass
   driver's real clean limit. A limiter then acts on the deep bass only, and a
   bass lift fills out the low end at low volume.
5. **You listen, then decide.** It saves to the speaker only if you say yes.
   Your old program is always backed up first.

Safety is built in. Tweeters are protected while measuring, and a miswired
tweeter is caught before any full-range sweep. A board running a program
Dialed doesn't know is never touched without your yes. Custom engines are
left exactly as they are.

## If a write stops

Reconnect the same board to the same computer. Start Dialed the same way
you did before. The app and command line may save backups in different
folders.

Dialed checks the whole saved program. If it matches the backup or the
complete new program, Dialed tells you which one it found. If only part
of the new program made it onto the board, choose **Restore backup**.
Dialed asks first and checks every byte after the restore. **Not now**
keeps the backup for later.

If the contents don't match either program or a known point between writes,
Dialed stops. Keep the backups folder intact. Recovery needs a backup from
this version of Dialed. We've tested recovery only in the simulator.

## You need

- A Dayton KABD-230/250/4100 and a KPX (switches set to USBi and IIC)
- A UMIK-1 measurement mic, plus its calibration file from minidsp.com
- A Mac (Windows should work but is untested)
- One-time setup: the Dialed engines built in SigmaStudio, see [ENGINES.md](ENGINES.md)

## Run it

The desktop app (Tauri). Building it needs Node 22+ and Rust; see
[app/README.md](app/README.md):

```bash
cd app && npm install && npm run dev
```

Click **Try the demo** to walk through the whole flow on a simulated speaker,
without any hardware.

The command line:

```bash
uv venv --python 3.12 .venv && uv pip install -r requirements.txt
```

```bash
.venv/bin/python -m dialed.run --cal <your UMIK calibration file>
```

## Tests

The simulator models drivers, boxes, rooms, the board's DSP and the mic. Each
test runs the real tuning flow and then checks it against the simulator's
ground truth.

```bash
for t in tests/test_*.py; do PYTHONPATH=.:tests .venv/bin/python "$t" || break; done
```

## Docs

- [ENGINES.md](ENGINES.md): the one-time SigmaStudio build, plus cell naming
- [PLAN.md](PLAN.md): design notes, results, and what is not verified yet

## License

MIT
