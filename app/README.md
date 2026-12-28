# Dialed app

Dialed is retired. These notes document the prototype. If a save stopped,
[check your backup](../README.md#if-a-write-stops) before rebuilding the app.

The desktop wizard for Dialed: plug in, follow the mic, listen, save. Tauri 2
(Rust shell + web UI in `ui/`). The tuner itself stays the Python core in
`../dialed`, which the shell runs as a child process speaking JSON lines
(`python -m dialed.run --json`, protocol in `dialed/ui.py`).

The original plan was to bundle the Python code with the desktop app.
I didn't test that bundle or run the full tuning process on a physical board.

## Run it

Needs Node 22+, Rust (stable) and the repo's `.venv` (numpy, scipy, sounddevice, pyusb).

```bash
cd app && npm install
```

```bash
npm run dev        # the real app window (debug build), real or demo mode
```

```bash
npm run preview    # same UI in a browser at http://localhost:5178, no Rust needed
```

In the app, **Start** uses the real KPX + UMIK-1. **Try the demo** runs the
full real tuning flow against the simulated 2-way stereo speaker and room in
`tests/sim_world.py`: no hardware, nothing real is written.

The UMIK calibration file is found by itself in Downloads, Desktop or
Documents (`7xxxxxx.txt`, plus `_90deg.txt`), matched to the plugged-in mic's
serial where macOS reports it, else the newest.

## Package it

1. Bundle the core once per platform (needs PyInstaller in the venv:
   `.venv/bin/python -m pip install pyinstaller`):

   ```bash
   npm run package
   ```

   This builds `src-tauri/binaries/dialed-core-<target>` (templates and the
   demo simulator included) and then the installer with it, in
   `src-tauri/target/release/bundle/` (.app/.dmg on Mac, .msi/.exe on Windows).
2. Without step 1, `npm run build` makes a `.app` that runs the core from this
   repo's `.venv`: fine for this machine, not for sharing.
3. Windows: run `sidecar/build.sh` from Git Bash. The KPX needs the WinUSB
   driver (Zadig) for libusb, which stops SigmaStudio using it until switched back.
4. Shipping to other Macs needs signing and notarising (an Apple Developer ID).

## Where things are

- `ui/app.js` the flow; `ui/ill.js` mic-placement drawings; `ui/chart.js` response charts; `ui/style.css` the look.
- `src-tauri/src/main.rs` starts/stops the core, relays events, opens the report.
- `dev/bridge.mjs` the browser stand-in for the Rust shell.
- Backups and reports: the app's data folder (`DIALED_DATA`), e.g.
  `~/Library/Application Support/app.dialed.tuner/`.

## Safety (kept in the core, the UI only forwards answers)

- Dialed asks you to confirm each save, install or restore.
  Closing the window or pressing Stop declines a pending prompt. Neither
  can undo a write that has already started. [Check the saved program](../README.md#if-a-write-stops).
- Backups before every EEPROM write; the KPX's own EEPROM is never written;
  unknown DSP programs are refused (or the engine is offered, with a backup);
  the wiring/tweeter check runs before any full-range sweep.

## Checked so far

- Demo mode, every screen, light and dark, in the browser preview: connect,
  engine install, 16 mic placements, results, listen, save, done; plus
  "Not now" on the install, and Stop mid-run.
- In the simulator, declining a save restores the previous live tuning.
  If the connection drops, Dialed checks the saved program on reconnect.
- The release `.app` builds (4 MB) and starts the core.
- Single, pair and pair + sub, end to end in the preview: `2-way tight`,
  `3-way ported` (kept old) and `2.1` (saved). The demo speaker toggle sits on
  the welcome screen; `?demo=<layout>` picks any sim layout. Hardware mode
  has no choice: it reads the layout from the board.
- First run finds the wiring (`layout.auto_setup`): one mic spot, then the
  found layout and its outputs on the guarded install screen. The demo starts
  from a fresh board with an unknown program. Checked end to end: single,
  single + sub, pair, pair + sub, full + sub (all saved), and
  `?demo=swapped wires` (plain-words "swap those two wires").
- The demo room is boomy (`room_boom=1.6`). Results show what room EQ fixed,
  which dips it left alone and why, and one tip; the seat chart marks both.

## What remains untested

- A run on the real KPX + UMIK-1 from the app (only the simulator).
- Clicking through the packaged Tauri window itself (same UI code as the preview).
- The PyInstaller sidecar and the Windows build (scripts written, not run).
