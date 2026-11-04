"""ADAU1701 self-boot EEPROM images (the program the board loads at power-up).

Format, as found on a KABD-250 and parsed back to its end marker exactly:
  0x01 len_hi len_lo chip sub_hi sub_lo data...   write (len counts chip+sub+data)
  0x03                                             no-op (padding)
  0x06                                             end of program
  0x00 / 0xFF                                      unused space
"""
from dataclasses import dataclass

WRITE, NOOP, END = 0x01, 0x03, 0x06
EEPROM_ADDR = 0x50       # 7-bit I2C address of the boot EEPROM
EEPROM_SIZE = 8192       # 24C64 on the KABD-250
PARAM_RAM, PROGRAM_RAM, CORE_CONTROL = 0x0000, 0x0400, 0x081C


@dataclass
class Message:
    kind: int
    sub: int = 0
    data: bytes = b""
    chip: int = 0
    count: int = 1  # run length for no-ops


def parse(img):
    msgs, i = [], 0
    while i < len(img):
        t = img[i]
        if t == WRITE:
            ln = int.from_bytes(img[i + 1:i + 3], "big")
            msgs.append(Message(WRITE, int.from_bytes(img[i + 4:i + 6], "big"),
                                bytes(img[i + 6:i + 3 + ln]), img[i + 3]))
            i += 3 + ln
        elif t == NOOP:
            j = i
            while j < len(img) and img[j] == NOOP:
                j += 1
            msgs.append(Message(NOOP, count=j - i))
            i = j
        elif t == END:
            msgs.append(Message(END))
            return msgs, i + 1
        else:
            raise ValueError(f"unknown message 0x{t:02x} at byte {i}")
    raise ValueError("no end marker")


def build(msgs, size=EEPROM_SIZE, tail=b""):
    """Image bytes for the messages; `tail` (e.g. the old image's leftover
    bytes) fills the rest, then 0xFF (erased EEPROM)."""
    out = bytearray()
    for m in msgs:
        if m.kind == WRITE:
            out += bytes([WRITE]) + (len(m.data) + 3).to_bytes(2, "big")
            out += bytes([m.chip]) + m.sub.to_bytes(2, "big") + m.data
        elif m.kind == NOOP:
            out += bytes([NOOP]) * m.count
        else:
            out.append(m.kind)
    if len(out) > size:
        raise ValueError(f"image is {len(out)} bytes, EEPROM holds {size}")
    out += tail[:size - len(out)]
    return bytes(out) + b"\xff" * (size - len(out))


def params(msgs):
    """Parameter RAM contents as a list of 4-byte words."""
    m = next(m for m in msgs if m.kind == WRITE and m.sub == PARAM_RAM)
    return [m.data[k:k + 4] for k in range(0, len(m.data), 4)]
