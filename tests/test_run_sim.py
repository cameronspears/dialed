"""Pria 5 Tuning 31 on its real boot image: a full run must leave everything
outside the tuned slots (bass management, limiters, the woofer's own
protection) byte-identical, and a declined run must change nothing.

Run: .venv/bin/python tests/test_run_sim.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import sim_world as sw  # noqa: E402
import test_layouts as tl  # noqa: E402
from dialed import eeprom, run  # noqa: E402

SYSTEM = sw.SYSTEMS["pria 5 (real template)"]


def _run(tmp, answer):
    img, usbi, board, world = sw.make(SYSTEM, tmp)
    before = list(usbi.params)
    result, summary = run.run(board, record=world.record, ask=lambda p: world.ask(p, answer),
                              log=lambda s: None, backup_dir=tmp, report_dir=tmp,
                              level_fn=lambda: (-20.0, 60.0), move=world.move)
    return img, usbi, board, world, before, result, summary


def test_full_run_saves(tmp):
    img, usbi, board, world, before, result, summary = _run(tmp, "y")
    assert result == "saved"
    dev = tl.true_lw(world, "main")
    print(f"  TRUE listening window 300 Hz-16 kHz: +-{dev:.2f} dB")
    assert dev < 1.5, dev
    tuned = {p + i for o in board.outputs for p in board.slots(o) for i in range(5)}
    tuned |= {o["delay"]["param"] for o in board.outputs.values() if o.get("delay")}
    changed = [i for i in range(1024) if i not in tuned and usbi.params[i] != before[i]]
    assert not changed, f"params outside the tuned slots changed: {changed}"
    prot = board.slots("woofer")[:2]
    assert [usbi.params[p:p + 5] for p in prot] == [before[p:p + 5] for p in prot], "protection changed"
    saved = eeprom.params(eeprom.parse(bytes(usbi.eeprom))[0])
    assert saved == usbi.params[:len(saved)], "boot image != live tuning"
    print("  protection + bass management untouched; boot image == live")


def test_declined_run_restores(tmp):
    img, usbi, board, world, before, result, _ = _run(tmp, "n")
    assert result == "discarded" and usbi.params == before and bytes(usbi.eeprom) == img
    print("  declined: live settings and boot memory exactly as before")


def test_wrong_program_refused(tmp):
    img = bytearray(open(os.path.join(sw.ROOT, "templates/pria5_t31_bass.bin"), "rb").read())
    msgs, _ = eeprom.parse(bytes(img))
    prog = next(m for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PROGRAM_RAM)
    prog.data = prog.data[:-1] + bytes([prog.data[-1] ^ 1])
    usbi = sw.FakeUSBi(eeprom.build(msgs, tail=bytes(img[eeprom.parse(bytes(img))[1]:])))
    before = list(usbi.params)
    try:
        run.run(sw.Board(sw.PRIA, usbi), ask=lambda p: "", log=lambda s: None)
        raise AssertionError("ran on a different program")
    except RuntimeError as e:
        assert "different DSP program" in str(e)
    assert usbi.params == before
    print("  different DSP program: refused, nothing written")


def test_miswired_tweeter_caught(tmp):
    img, usbi, board, world = sw.make(SYSTEM, tmp)
    world.sys = sw.System("swapped", SYSTEM.boxes, {"woofer": ("main", 1, "tweeter"),
                                                    "tweeter": ("main", 0, "woofer")}, SYSTEM.seat)
    before = list(usbi.params)
    try:
        run.run(board, record=world.record, ask=lambda p: "", log=lambda s: None,
                level_fn=lambda: (-20.0, 60.0), move=world.move)
        raise AssertionError("swapped drivers not caught")
    except RuntimeError as e:
        assert "wiring" in str(e), e
    assert usbi.params == before
    print("  tweeter on the woofer output: caught before any full-range sweep")


if __name__ == "__main__":
    for t in (test_full_run_saves, test_declined_run_restores, test_wrong_program_refused,
              test_miswired_tweeter_caught):
        print(t.__name__)
        with tempfile.TemporaryDirectory() as tmp:
            t(tmp)
    print("all passed")
