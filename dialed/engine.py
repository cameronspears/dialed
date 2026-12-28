"""DSP engines: build a tuner template from a SigmaStudio export, and
install an engine on a board from the Mac (no SigmaStudio needed after the
one-time build).

Naming convention inside the SigmaStudio project (cell names):
  EQ <output> [fixed<N>]     filter slots of an output; the first N stay as
                             designed in SigmaStudio (e.g. protection)
  Delay <output> max<N>      the output's delay, N = the block's max samples
Bass outputs (sub, woofer, full) may add the bass-dynamics cells (all
single-precision EQ bands, see ENGINES.md for the fixed limiter settings):
  Lo <output>, Hi <output>   2 bands each: the limiter's band split
  Detect <output>            3-4 bands: the limiter's detector filter
  Loud <output>              1 band: the low-volume lift path
  LoudDetect <output>        1 band: the lift's level detector gain
<output> is "<speaker>.<role>" (e.g. L.woofer, R.tweeter) or just the role
for a single speaker (woofer, tweeter, full) or "sub". Roles: sub, woofer,
mid, tweeter, full.

  python -m dialed.engine build --params IC1.params --image E2Prom.Hex --name "2-way stereo" --out templates/two_way_stereo
  python -m dialed.engine install templates/two_way_stereo.json
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

from . import adau1701, biquad as bq, dynamics, eeprom, recovery, topology

ROLES = ("sub", "woofer", "mid", "tweeter", "full")
DYN = {"Lo": ("lo", 2, 2), "Hi": ("hi", 2, 2), "Detect": ("detect", 3, 4), "Loud": ("loud", 1, 1),
       "LoudDetect": ("loud_detect", 1, 1)}          # cell -> (key, min bands, max bands)


def parse_params(text):
    """SigmaStudio .params export -> {cell name: [parameter addresses]}."""
    cells = {}
    for block in re.split(r"\n\s*\n", text):
        cell = re.search(r"Cell Name\s*=\s*(.+)", block)
        addr = re.search(r"Parameter Address\s*=\s*(\d+)", block)
        if cell and addr:
            cells.setdefault(cell.group(1).strip(), []).append(int(addr.group(1)))
    return {k: sorted(v) for k, v in cells.items()}


def read_image(path):
    """Boot image from E2Prom.Hex (0x.. byte list) or a raw .bin."""
    raw = Path(path).read_bytes()
    if Path(path).suffix.lower() == ".bin":
        return eeprom.build(eeprom.parse(raw)[0], tail=raw[eeprom.parse(raw)[1]:])
    data = bytes(int(h, 16) for h in re.findall(r"0x([0-9A-Fa-f]{2})", raw.decode("latin-1")))
    msgs, end = eeprom.parse(data)
    return eeprom.build(msgs, tail=data[end:])


def program_hash(image):
    msgs, _ = eeprom.parse(image)
    prog = next(m for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PROGRAM_RAM)
    return hashlib.sha256(prog.data).hexdigest()[:16]


def _output(name):
    parts = name.split(".")
    role = parts[-1]
    if role not in ROLES or len(parts) > 2:
        raise ValueError(f"output {name!r}: use <speaker>.<role> or <role>, role one of {ROLES}")
    return ("sub" if role == "sub" else (parts[0] if len(parts) == 2 else "main")), role


def build_template(cells, image, name):
    outs = {}
    for cell, addrs in sorted(cells.items()):
        m = re.fullmatch(r"(EQ|Delay|Lo|Hi|Detect|Loud|LoudDetect)\s+(\S+)((?:\s+\w+)*)", cell)
        if not m:
            continue
        kind, out, opts = m.group(1), m.group(2), m.group(3).split()
        spk, role = _output(out)
        o = outs.setdefault(out, dict(role=role, speaker=spk, biquad_params=[], fixed=0, delay=None))
        if kind in DYN:
            key, lo, hi = DYN[kind]
            if role not in ("sub", "woofer", "full"):
                raise ValueError(f"{cell}: bass-dynamics cells belong on sub, woofer or full outputs")
            if len(addrs) % 5 or not lo <= len(addrs) // 5 <= hi:
                raise ValueError(f"{cell}: needs {lo}-{hi} EQ bands")
            o.setdefault("dyn", {})[key] = addrs[::5]
        elif kind == "EQ":
            if len(addrs) % 5 or any(b - a != 1 for a, b in zip(addrs, addrs[1:])):
                raise ValueError(f"{cell}: expected runs of 5 coefficients")
            slots = addrs[::5]
            fx = next((int(x[5:]) for x in opts if x.startswith("fixed")), 0)
            o["biquad_params"] = slots[:fx] + o["biquad_params"] + slots[fx:]
            o["fixed"] += fx
        else:
            mx = next((int(x[3:]) for x in opts if x.startswith("max")), None)
            if mx is None or len(addrs) != 1:
                raise ValueError(f"{cell}: name it 'Delay <output> max<N>' (one delay parameter)")
            o["delay"] = dict(param=addrs[0], max=mx)
    if not outs:
        raise ValueError("no 'EQ <output>' cells found; see the naming convention")
    for n, o in outs.items():
        if o.get("dyn") and set(o["dyn"]) != {v[0] for v in DYN.values()}:
            missing = [c for c, v in DYN.items() if v[0] not in o["dyn"]]
            raise ValueError(f"{n}: bass-dynamics cells incomplete, missing {', '.join(missing)}")
    topology.plan(outs)  # raises if the layout can't be tuned
    words = eeprom.params(eeprom.parse(image)[0])
    for o in outs.values():
        top = max(o["biquad_params"]) + 4
        if top >= len(words):
            raise ValueError("filter slots lie outside the image's parameter block")
    t = dict(schema=2, name=name, program_sha256=program_hash(image), outputs=outs)
    if any(o.get("dyn") for o in outs.values()):
        t["dynamics"] = dict(limit_db=dynamics.LIMIT_DB, hold_ms=dynamics.HOLD_MS,
                             decay_db_s=dynamics.DECAY_DB_S, loud_db=dynamics.LOUD_DB,
                             loud_tc_ms=dynamics.LOUD_TC_MS)
    return t


def idle_dynamics(image, template):
    """Boot image with every bass-dynamics cell idle: Lo passes, Hi,
    Detect and Loud silent (limiter and lift off) until Dialed tunes them."""
    msgs, end = eeprom.parse(image)
    pm = next(m for m in msgs if m.kind == eeprom.WRITE and m.sub == eeprom.PARAM_RAM)
    data = bytearray(pm.data)
    for o in template["outputs"].values():
        for key, slots in (o.get("dyn") or {}).items():
            for i, p in enumerate(slots):
                b = (0.0,) * 5 if i == 0 and key != "lo" else bq.gain(0)
                c = adau1701.sigma_biquad(b)
                data[4 * p:4 * p + 20] = b"".join(adau1701.to_523(c[k]) for k in ("B0", "B1", "B2", "A1", "A2"))
    pm.data = bytes(data)
    return eeprom.build(msgs, tail=image[end:])


def find_template(image, folder):
    """The template whose program matches the board's, if any."""
    h = program_hash(image)
    for p in sorted(Path(folder).glob("*.json")):
        try:
            if json.loads(p.read_text()).get("program_sha256") == h:
                return p
        except ValueError:
            continue
    return None


def install(board, image, ask=input, log=print, backup_dir="backups"):
    """Put an engine on the board: back up, write the boot memory (changed
    pages only, verified), then load it live."""
    old = board.read_eeprom()
    bk = recovery.backup(backup_dir, "install", old)
    log(f"Current speaker program backed up to {bk.name}.")
    if old == image:
        log("This engine is already installed.")
        return 0
    if ask(f"Replace the speaker's DSP program with '{board.t['name']}'? [y/N] ").strip().lower() != "y":
        log("Nothing changed.")
        return None
    pages = board.write_eeprom(image, old, backup_dir, backup=bk)
    board.load_live(image)
    board.check_program()
    log(f"Installed ({pages} memory pages written, verified) and running.")
    return pages


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="template from a SigmaStudio export")
    b.add_argument("--params", required=True)
    b.add_argument("--image", required=True)
    b.add_argument("--name", required=True)
    b.add_argument("--out", required=True, help="path without extension")
    i = sub.add_parser("install", help="put an engine on the board")
    i.add_argument("template")
    a = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    if a.cmd == "build":
        img = read_image(a.image)
        t = build_template(parse_params(Path(a.params).read_text(errors="replace")), img, a.name)
        img = idle_dynamics(img, t)
        out = Path(a.out)
        t["image"] = out.name + ".bin"
        out.with_suffix(".bin").write_bytes(img)
        out.with_suffix(".json").write_text(json.dumps(t, indent=2))
        plans = topology.plan(t["outputs"])
        for n, p in plans.items():
            print(f"{n}: {p.role} of {p.speaker}, {len(t['outputs'][n]['biquad_params'])} slots "
                  f"({p.n_eq} EQ, {p.room} room), delay {t['outputs'][n]['delay']}")
        print(f"Wrote {out.with_suffix('.json')} and .bin")
    else:
        from .board import Board
        from .usbi import USBi
        tp = Path(a.template)
        t = json.loads(tp.read_text())
        img = (tp.parent / t["image"]).read_bytes()
        if program_hash(img) != t["program_sha256"]:
            raise SystemExit("Template and image don't belong together.")
        usbi = USBi()
        result = recovery.recover(usbi, root / "backups")
        if result:
            print(result.title, result.text)
            return
        install(Board(tp, usbi), img, backup_dir=str(root / "backups"))


if __name__ == "__main__":
    main()
