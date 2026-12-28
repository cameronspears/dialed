"""Engine build from a SigmaStudio-style export, matching by program, and
install (boot memory + live load) on a fake board.

Run: .venv/bin/python tests/test_engine.py
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import json  # noqa: E402

import sim_world as sw  # noqa: E402
from dialed import eeprom, engine, recovery, ui  # noqa: E402
from dialed.board import Board  # noqa: E402


def fake_export(template):
    """What SigmaStudio writes to IC 1.params for the engine's cells."""
    blocks = []
    for out, o in template["outputs"].items():
        for k, p in enumerate(o["biquad_params"]):
            for j, c in enumerate(("B0", "B1", "B2", "A1", "A2")):
                blocks.append(f"Cell Name         = EQ {out}\nParameter Name    = EQ{k}{c}\n"
                              f"Parameter Address = {p + j}\nParameter Value   = 0\nParameter Data :\n"
                              "0x00\t, 0x80\t, 0x00\t, 0x00\t, \n")
        cell = {v[0]: c for c, v in engine.DYN.items()}
        for key, slots in (o.get("dyn") or {}).items():
            for k, p in enumerate(slots):
                for j, c in enumerate(("B0", "B1", "B2", "A1", "A2")):
                    blocks.append(f"Cell Name         = {cell[key]} {out}\nParameter Name    = EQ{k}{c}\n"
                                  f"Parameter Address = {p + j}\nParameter Value   = 0\n")
        d = o["delay"]
        blocks.append(f"Cell Name         = Delay {out} max{d['max']}\nParameter Name    = delay\n"
                      f"Parameter Address = {d['param']}\nParameter Value   = 0\nParameter Data :\n"
                      "0x00\t, 0x00\t, 0x00\t, 0x00\t, \n")
    blocks.append("Cell Name         = Volume\nParameter Name    = vol\nParameter Address = 900\n")
    return "\n\n".join(blocks)


def interrupted(path, old, img, tmp):
    usb = sw.FakeUSBi(old)
    board = Board(path, usb)
    marker = Path(tmp) / recovery.PENDING
    write = usb.write

    def drop_after(n):
        def send(addr, data):
            nonlocal n
            if not n:
                raise IOError("offline")
            n -= 1
            write(addr, data)
        return patch.object(usb, "write", send)

    with drop_after(3):
        try:
            engine.install(board, img, ask=lambda _: "y", log=lambda _: None, backup_dir=tmp)
            raise AssertionError("missed disconnect")
        except IOError as exc:
            assert "back to how it was" not in ui._plain(exc)
    mixed = bytes(usb.eeprom)
    assert mixed not in (old, img) and marker.exists()
    assert recovery.recover(usb, tmp, lambda _: "n").title == "Restore skipped."
    assert bytes(usb.eeprom) == mixed and marker.exists()
    usb.eeprom[-1] ^= 1
    try:
        recovery.recover(usb, tmp, lambda _: "y")
        raise AssertionError("unfamiliar board accepted")
    except RuntimeError:
        assert bytes(usb.eeprom[:-1]) == mixed[:-1] and marker.exists()
    usb.eeprom[-1] ^= 1
    with drop_after(1):
        try:
            recovery.recover(usb, tmp, lambda _: "y")
            raise AssertionError("missed second disconnect")
        except IOError:
            assert marker.exists()
    assert recovery.recover(usb, tmp, lambda _: "y").title == "Backup restored."
    assert bytes(usb.eeprom) == old and not marker.exists()
    assert len(list(Path(tmp).glob("eeprom-before-install-*.bin"))) == 3


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path, img = sw.build_board(sw.SYSTEMS["2-way stereo"], tmp)
        want = json.load(open(path))
        hexfile = os.path.join(tmp, "E2Prom.Hex")
        with open(hexfile, "w") as fh:
            fh.write(" , ".join(f"0x{b:02X}" for b in img))
        got = engine.build_template(engine.parse_params(fake_export(want)), engine.read_image(hexfile), "x")
        assert got["outputs"] == want["outputs"], (got["outputs"], want["outputs"])
        assert got["program_sha256"] == want["program_sha256"]
        assert engine.idle_dynamics(img, got) == img, "dynamics cells not idle in the built image"
        print("  build: template from the export matches the engine exactly (dynamics cells idle)")

        bad = fake_export(want).replace("EQ L.woofer", "EQ L.wooofer")
        try:
            engine.build_template(engine.parse_params(bad), img, "x")
            raise AssertionError("bad role accepted")
        except ValueError:
            pass
        print("  build: misnamed output refused")

        old = open(sw.PRIA.replace(".json", ".bin"), "rb").read()
        assert engine.find_template(old, os.path.dirname(sw.PRIA)).name == "pria5_t31_bass.json"
        assert engine.find_template(img, os.path.dirname(sw.PRIA)) is None
        print("  match: board program -> its template (unknown program -> none)")

        usbi = sw.FakeUSBi(old)
        board = Board(path, usbi)
        assert engine.install(board, img, ask=lambda p: "n", log=lambda s: None, backup_dir=tmp) is None
        assert bytes(usbi.eeprom) == old
        pages = engine.install(board, img, ask=lambda p: "y", log=lambda s: None, backup_dir=tmp)
        assert bytes(usbi.eeprom) == img and pages > 0
        assert usbi.params[:1024] == eeprom.params(eeprom.parse(img)[0])[:1024]
        board.check_program()
        backups = [f for f in os.listdir(tmp) if f.startswith("eeprom-before-install")]
        assert backups and open(os.path.join(tmp, backups[0]), "rb").read() == old
        print(f"  install: declined = untouched; accepted = {pages} pages, verified, running, backup kept")
        interrupted(path, old, img, tmp)
        print("  recovery: decline, unfamiliar board and second disconnect checked")
    print("all passed")


if __name__ == "__main__":
    main()
