"""Fresh board, unknown program: Dialed finds the wiring, installs the
matching engine after a yes, and tunes. Miswiring is explained; a custom
engine is never swapped."""
import hashlib
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

import sim_world as sw
from dialed import engine, layout, run
from dialed.board import Board

ROOT = Path(__file__).resolve().parent.parent
FACTORY = (ROOT / "templates/pria5_t31_bass.bin").read_bytes()   # a program the library doesn't know

EXPECT = {"2-way stereo": "two_way_stereo", "3-way ported": "three_way_mono", "full-range stereo": "full_stereo",
          "2-way tight": "two_way_mono", "2.1": "two_one", "full + sub": "full_mono_sub",
          "2-way + sub": "two_way_mono_sub"}


def world_for(system, tmp, image=FACTORY):
    lib = sw.build_library(tmp)
    usbi = sw.FakeUSBi(image)
    boards = [Board(p, usbi) for p in sorted(Path(lib).glob("*.json"))]
    world = sw.World(boards[0], system)
    world.add(*boards)
    return lib, usbi, world


def setup(system, tmp, answer="y", image=FACTORY):
    lib, usbi, world = world_for(system, tmp, image)
    log = []
    path = layout.auto_setup(usbi, lib, image, world.record, None, None, ask=lambda p: world.ask(p, answer),
                             log=log.append, move=world.move, level_fn=lambda: (-20.0, 60.0), backup_dir=tmp)
    return path, usbi, world, log


def test_each_layout():
    for name, stem in EXPECT.items():
        with tempfile.TemporaryDirectory() as tmp:
            path, usbi, world, log = setup(sw.SYSTEMS[name], tmp)
            assert Path(path).stem == stem, (name, path)
            assert engine.program_hash(bytes(usbi.eeprom)) == Board(path, usbi).t["program_sha256"]
            assert list(Path(tmp).glob("eeprom-before-install-*.bin")), "no backup"
            print(f"  {name}: {log[-2] if 'Found' in log[-2] else log[-1]} -> {stem}")


def test_then_tunes():
    for name in ("2-way tight", "2.1"):
        with tempfile.TemporaryDirectory() as tmp:
            system = sw.SYSTEMS[name]
            path, usbi, world, _ = setup(system, tmp)
            result, summary = run.run(Board(path, usbi), record=world.record, ask=lambda p: world.ask(p, "y"),
                                      log=lambda s: None, backup_dir=tmp, report_dir=tmp,
                                      level_fn=lambda: (-20.0, 60.0), move=world.move, sens=system.sens_db)
            assert result == "saved"
            print(f"  {name}: fresh board -> found, installed, tuned: listening window "
                  f"+-{summary['listening_window_flatness_db']['after']:.2f} dB")


def test_miswired():
    swapped = sw.System("swapped", {"main": sw.TWO_WAY()},
                        {"tweeter": ("main", 1, "tweeter"), "woofer": ("main", 0, "woofer")}, {"main": (0, 2.8)})
    with tempfile.TemporaryDirectory() as tmp:
        try:
            setup(swapped, tmp)
        except RuntimeError as e:
            assert "Swap those two wires" in str(e) and "output 1" in str(e), e
            print(f"  tweeter on output 1: {e}")
        else:
            raise AssertionError("swapped wiring not caught")


def test_declined():
    with tempfile.TemporaryDirectory() as tmp:
        lib, usbi, world = world_for(sw.SYSTEMS["2-way tight"], tmp)
        before = bytes(usbi.eeprom)
        try:
            layout.auto_setup(usbi, lib, FACTORY, world.record, None, None, ask=lambda p: world.ask(p, "n"),
                              log=lambda s: None, move=world.move, level_fn=lambda: (-20.0, 60.0),
                              backup_dir=tmp)
        except RuntimeError as e:
            assert "exactly as it was" in str(e)
        assert bytes(usbi.eeprom) == before
        assert hashlib.sha256(usbi.program).hexdigest()[:16] == engine.program_hash(FACTORY), "old program not running"
        print("  declined: boot memory untouched, old program running again")


def test_custom_engine_kept():
    with tempfile.TemporaryDirectory() as tmp:
        lib, usbi, world = world_for(sw.SYSTEMS["2-way tight"], tmp)
        for ext in (".json", ".bin"):
            shutil.copy(ROOT / f"templates/pria5_t31_bass{ext}", lib)
        played = []
        path = layout.auto_setup(usbi, lib, FACTORY, lambda *a, **k: played.append(1), None, None,
                                 ask=lambda p: "y", log=lambda s: None)
        assert Path(path).stem == "pria5_t31_bass" and not played
        print("  custom engine (Pria): kept, nothing played")


if __name__ == "__main__":
    for t in (test_each_layout, test_miswired, test_declined, test_custom_engine_kept, test_then_tunes):
        print(t.__name__)
        t()
    print("all passed")
