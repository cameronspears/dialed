"""The speaker's DSP as the tuner sees it: a fixed program (template) whose
outputs each have known filter slots and maybe a delay, plus the boot EEPROM.

Live changes go to DSP RAM (lost at power-off). `save()` writes the current
live slot values into the boot program so the speaker keeps them.
"""
import hashlib
import json
import time
from pathlib import Path

import numpy as np

from . import adau1701, eeprom

DSP = 0x34
UNITY = (1.0, 0.0, 0.0, 0.0, 0.0)
SILENT = (0.0, 0.0, 0.0, 0.0, 0.0)
PAGE = 32  # 24C64 write page


class Board:
    def __init__(self, template_json, usbi):
        path = Path(template_json)
        self.t = json.loads(path.read_text())
        if self.t.get("schema") != 2:
            raise ValueError(f"{path.name}: template schema 2 needed")
        self.u = usbi
        self.outputs = self.t["outputs"]

    def check_program(self):
        """Refuse to touch a board that runs a different DSP program: its
        parameter addresses would mean something else."""
        msgs, _ = eeprom.parse(self.read_eeprom())
        prog = next(m for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PROGRAM_RAM)
        got = hashlib.sha256(prog.data).hexdigest()[:16]
        if got != self.t["program_sha256"]:
            raise RuntimeError(f"The speaker runs a different DSP program than '{self.t['name']}' "
                               f"({got}). Install the matching engine first.")

    def slots(self, out):
        return self.outputs[out]["biquad_params"]

    def delay_max(self, out):
        d = self.outputs[out].get("delay")
        return d["max"] if d else 0

    # --- raw parameter access -------------------------------------------
    def read_words(self, param, n):
        raw = self.u.write_read(DSP, param.to_bytes(2, "big"), 4 * n)
        return [raw[i:i + 4] for i in range(0, len(raw), 4)]

    def write_words(self, param, words):
        self.u.write(DSP, param.to_bytes(2, "big") + b"".join(words))

    # --- filters ----------------------------------------------------------
    def write_biquad(self, param, bq):
        c = adau1701.sigma_biquad(bq)
        self.write_words(param, [adau1701.to_523(c[k]) for k in ("B0", "B1", "B2", "A1", "A2")])

    def read_biquad(self, param):
        b0, b1, b2, a1, a2 = (adau1701.from_523(w) for w in self.read_words(param, 5))
        return (b0, b1, b2, -a1, -a2)

    def write_way(self, out, biquads, gain_db=0.0, invert=False):
        """Fill an output's slots; gain and polarity are folded into the first
        filter after the template's fixed ones (which stay byte-identical),
        unused slots pass audio straight through."""
        slots = self.slots(out)
        if len(biquads) > len(slots):
            raise ValueError(f"{out}: {len(biquads)} filters, only {len(slots)} slots")
        chain = list(biquads) + [UNITY] * (len(slots) - len(biquads))
        i = min(self.outputs[out].get("fixed", 0), len(slots) - 1)
        k = 10 ** (gain_db / 20) * (-1 if invert else 1)
        b0, b1, b2, a1, a2 = chain[i]
        chain[i] = (b0 * k, b1 * k, b2 * k, a1, a2)
        for p, bq in zip(slots, chain):
            self.write_biquad(p, bq)

    # --- bass dynamics cells (engines that have them) -------------------------
    def dyn(self, out):
        return self.outputs[out].get("dyn")

    def write_dyn(self, out, cells):
        """cells: {lo, hi, detect, loud, loud_detect: [biquads]}; missing
        or short lists pass audio (lo) or stay silent (the rest)."""
        for kind, slots in self.dyn(out).items():
            chain = list(cells.get(kind, [])) or [UNITY if kind == "lo" else SILENT]
            if len(chain) > len(slots):
                raise ValueError(f"{out} {kind}: {len(chain)} filters, only {len(slots)} slots")
            for p, b in zip(slots, chain + [UNITY] * (len(slots) - len(chain))):
                self.write_biquad(p, b)

    def mute(self, out):
        self.write_biquad(self.slots(out)[0], SILENT)

    def set_delay(self, out, samples):
        d = self.outputs[out].get("delay")
        if not d:
            if samples:
                raise ValueError(f"{out} has no delay")
            return
        if not 0 <= samples <= d["max"]:
            raise ValueError(f"{out}: delay {samples} outside 0..{d['max']} samples")
        self.write_words(d["param"], [int(samples).to_bytes(4, "big")])

    # --- snapshot / restore -------------------------------------------------
    def _tuned_params(self):
        ps = [(p, 5) for o in self.outputs for p in self.slots(o)]
        ps += [(p, 5) for o in self.outputs.values() for sl in (o.get("dyn") or {}).values() for p in sl]
        ps += [(o["delay"]["param"], 1) for o in self.outputs.values() if o.get("delay")]
        return ps

    def snapshot(self):
        return {p: self.read_words(p, n) for p, n in self._tuned_params()}

    def decode(self, snap):
        """Snapshot -> {"chains": {output: [biquads]}, "delays": {output: n}}."""
        chains, delays, dyn = {}, {}, {}
        for out, o in self.outputs.items():
            if o.get("dyn"):
                dyn[out] = {k: [self._bq(snap[p]) for p in sl] for k, sl in o["dyn"].items()}
            chains[out] = []
            for p in self.slots(out):
                b0, b1, b2, a1, a2 = (adau1701.from_523(w) for w in snap[p])
                chains[out].append((b0, b1, b2, -a1, -a2))
            delays[out] = int.from_bytes(snap[o["delay"]["param"]][0], "big") if o.get("delay") else 0
        return {"chains": chains, "delays": delays, "dyn": dyn}

    @staticmethod
    def _bq(words):
        b0, b1, b2, a1, a2 = (adau1701.from_523(w) for w in words)
        return (b0, b1, b2, -a1, -a2)

    def restore(self, snap):
        for p, words in snap.items():
            self.write_words(p, words)

    # --- boot EEPROM --------------------------------------------------------
    def read_eeprom(self):
        return read_eeprom(self.u)

    def save(self, backup_dir):
        """Copy the live tuned slots into the boot program. Only changed 32-byte
        pages are written; the whole chip is read back and checked."""
        old = self.read_eeprom()
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (Path(backup_dir) / f"eeprom-before-save-{stamp}.bin").write_bytes(old)

        msgs, end = eeprom.parse(old)
        pm = next(m for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PARAM_RAM)
        data = bytearray(pm.data)
        for p, words in self.snapshot().items():
            data[4 * p:4 * p + 4 * len(words)] = b"".join(words)
        pm.data = bytes(data)
        new = eeprom.build(msgs, tail=old[end:])
        assert len(new) == len(old) and eeprom.parse(new)[1] == end

        return self.write_eeprom(new, old, backup_dir)

    def write_eeprom(self, new, old, backup_dir="backups"):
        """Write only the 32-byte pages that differ, then read the whole chip
        back and compare."""
        changed = 0
        for off in range(0, len(new), PAGE):
            if new[off:off + PAGE] != old[off:off + PAGE]:
                self.u.write(eeprom.EEPROM_ADDR, off.to_bytes(2, "big") + new[off:off + PAGE])
                time.sleep(0.01)  # EEPROM internal write cycle
                changed += 1
        if self.read_eeprom() != new:
            raise IOError("EEPROM verify failed; previous image is in " + str(backup_dir))
        return changed

    def load_live(self, image):
        """Do what the DSP does at power-up: replay the boot image's writes
        (core stop, program, parameters, registers, core start) over I2C."""
        msgs, _ = eeprom.parse(image)
        for m in msgs:
            if m.kind == eeprom.WRITE:
                self.u.write(DSP, m.sub.to_bytes(2, "big") + m.data)
        words = eeprom.params(msgs)
        if self.read_words(0, len(words)) != words:
            raise IOError("DSP parameters don't match the image after loading")

def read_eeprom(usbi):
    return b"".join(usbi.write_read(eeprom.EEPROM_ADDR, o.to_bytes(2, "big"), 4096)
                    for o in range(0, eeprom.EEPROM_SIZE, 4096))


def biquads_close(a, b, tol=2e-6):
    return all(np.allclose(x, y, atol=tol) for x, y in zip(a, b))
