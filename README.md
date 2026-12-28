# Dialed is retired

I stopped maintaining Dialed on December 28, 2026. It was an experiment in
automatic speaker tuning for Dayton Audio KABD-230, KABD-250, and KABD-4100
boards. The two current [Pria speaker builds](https://github.com/cameronspears/pria-speaker#choose-your-amplifier)
use different amplifiers.

**Keep your backups.** I tested recovery only in a simulator. If a save or
install stopped partway through, [check the saved program](#if-a-write-stops)
before trying another write.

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
Dialed stops. Keep the backups folder intact. Automatic recovery needs both
the backup and its `pending-write.json` file. The [December 28 update](CHANGELOG.md)
added this file. Older backups alone won't start recovery.

## Where to find your backups

- The Mac app normally saves them in `~/Library/Application Support/app.dialed.tuner/backups/`.
- The command line saves them in `backups/` inside your copy of Dialed.

If you built the original Pria with a KABD-250, see its
[build guide](https://github.com/cameronspears/pria-speaker/blob/396eead55aa8a79089c356df6206d499a3a7ae63/README.md)
and [tuning files](https://github.com/cameronspears/pria-speaker/tree/396eead55aa8a79089c356df6206d499a3a7ae63/dsp).

## How the prototype worked

Dialed used microphone measurements to set the crossover, balance drivers,
and reduce bass peaks at the listening position. The screenshots show a simulation.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/results-dark.jpg"><img src="docs/images/results-light.jpg" alt="Dialed's results screen: the speakers' response before and after, and what was fixed at the seat"></picture>

<p>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/welcome-dark.jpg"><img src="docs/images/welcome-light.jpg" alt="Welcome screen" width="32%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-dark.jpg"><img src="docs/images/setup-light.jpg" alt="Setup: Dialed found a stereo pair of 2-way speakers" width="32%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/measure-dark.jpg"><img src="docs/images/measure-light.jpg" alt="Measuring: where the mic goes, and what it hears" width="32%"></picture>
</p>

## Run the simulator

With [uv](https://docs.astral.sh/uv/), run the interrupted install and
restore checks without connecting a board.

```sh
uv venv --python 3.12 .venv
uv pip install -r requirements.txt
PYTHONPATH=.:tests .venv/bin/python tests/test_engine.py
```

[App notes](app/README.md) · [Engine design](ENGINES.md) · [Measurements and limitations](PLAN.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
