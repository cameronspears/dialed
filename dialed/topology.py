"""What is connected to the DSP outputs, and how each output's filter slots
are shared out.

Roles (low to high): sub, woofer, mid, tweeter; "full" is a single
full-range driver. Outputs with the same `speaker` name are one box; the
"sub" speaker is a separate subwoofer. Each output's slots run, in order:
  fixed (template's own) | protect | EQ | crossover | sub high-pass | room | all-pass
The all-pass slot exists on the upper drivers of a speaker whose bass
output has the engine's limiter split: it matches the split's phase.
"""
from dataclasses import dataclass

ORDER = {"sub": 0, "woofer": 1, "full": 1, "mid": 2, "tweeter": 3}
ROOM_SLOTS = 3
XO = 2           # biquads per crossover side (acoustic LR4 target)


@dataclass
class Plan:
    name: str
    role: str
    speaker: str
    n_fixed: int
    protect: int     # box-type subsonic filter, when the template has none
    n_eq: int
    hp: bool         # crossover high-pass from the way below
    lp: bool         # crossover low-pass to the way above
    sub_hp: int      # high-pass to hand the deep bass to a subwoofer
    room: int
    ap: int = 0      # all-pass matching the bass output's limiter split

    @property
    def xo(self):
        return XO * (self.hp + self.lp)


def speakers(outputs):
    """{speaker: [output names, low to high]}; mains first, sub last."""
    out = {}
    for name, o in outputs.items():
        if o["role"] not in ORDER:
            raise ValueError(f"{name}: unknown role {o['role']!r}")
        out.setdefault("sub" if o["role"] == "sub" else o["speaker"], []).append(name)
    for spk, names in out.items():
        names.sort(key=lambda n: ORDER[outputs[n]["role"]])
        roles = [outputs[n]["role"] for n in names]
        if spk != "sub" and ("full" in roles and len(roles) > 1 or len(set(roles)) != len(roles)):
            raise ValueError(f"speaker {spk}: roles {roles} don't make one speaker")
    return dict(sorted(out.items(), key=lambda kv: kv[0] == "sub"))


def plan(outputs):
    """Slot plan per output. Raises if an output has too few slots."""
    spk = speakers(outputs)
    has_sub = "sub" in spk
    plans = {}
    for s, names in spk.items():
        for i, n in enumerate(names):
            o = outputs[n]
            free = len(o["biquad_params"]) - o.get("fixed", 0)
            lowest = i == 0
            p = Plan(n, o["role"], s, o.get("fixed", 0),
                     protect=XO if lowest and not o.get("fixed", 0) else 0, n_eq=0,
                     hp=s != "sub" and i > 0, lp=(s == "sub") or i < len(names) - 1,
                     sub_hp=XO if has_sub and s != "sub" and lowest else 0,
                     room=ROOM_SLOTS if lowest else 0,
                     ap=int(not lowest and bool(outputs[names[0]].get("dyn"))))
            if s == "sub":
                p.room = max(free - p.protect - p.xo, 0)
            p.n_eq = free - p.protect - p.xo - p.sub_hp - p.room - p.ap
            while p.n_eq < 0 and p.room > 1:      # room EQ gives way first
                p.room -= 1
                p.n_eq += 1
            if p.n_eq < 0 or (s == "sub" and p.room < 1):
                raise ValueError(f"{n}: {free} free filter slots is too few for a {o['role']}")
            plans[n] = p
    return plans
