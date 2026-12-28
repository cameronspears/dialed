"""Keep a backup and the intended boot image until a full read verifies the write."""
import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from . import eeprom

PAGE = 32  # 24C64 write page
PENDING = "pending-write.json"


class Result(NamedTuple):
    title: str
    text: str


def read_eeprom(usbi):
    image = b"".join(usbi.write_read(eeprom.EEPROM_ADDR, o.to_bytes(2, "big"), 4096)
                     for o in range(0, eeprom.EEPROM_SIZE, 4096))
    if len(image) != eeprom.EEPROM_SIZE:
        raise IOError("Incomplete read of the speaker program.")
    return image


def check_pending(folder):
    if (Path(folder) / PENDING).exists():
        raise RuntimeError("A previous write needs checking. Reconnect the same board and start Dialed again.")


def backup(folder, kind, image):
    check_pending(folder)
    if len(image) != eeprom.EEPROM_SIZE:
        raise IOError("Incomplete backup.")
    Path(folder).mkdir(parents=True, exist_ok=True)
    prefix = time.strftime(f"eeprom-before-{kind}-%Y%m%d-%H%M%S-")
    with tempfile.NamedTemporaryFile(dir=folder, prefix=prefix, suffix=".bin", delete=False) as f:
        f.write(image)
        f.flush()
        os.fsync(f.fileno())
    return Path(f.name)


@contextmanager
def _exclusive(folder):
    # A second window must not mistake a write in progress for an interrupted one.
    with (folder / ".write.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another copy of Dialed is checking this board. Wait for it to finish.") from exc
        yield


def _apply(usbi, current, target, *, reverse=False):
    pages = [i for i in range(0, len(target), PAGE) if current[i:i + PAGE] != target[i:i + PAGE]]
    # Undo from the end. Another disconnect still leaves a prefix of the new program.
    if reverse:
        pages.reverse()
    if read_eeprom(usbi) != current:
        raise RuntimeError("The saved program changed. Reconnect the original board and try again.")
    for off in pages:
        usbi.write(eeprom.EEPROM_ADDR, off.to_bytes(2, "big") + target[off:off + PAGE])
        time.sleep(0.01)
    if read_eeprom(usbi) != target:
        raise RuntimeError("The saved program failed verification. Keep the backup and reconnect the board.")
    return len(pages)


def write(usbi, old, new, path):
    marker = path.parent / PENDING
    with _exclusive(path.parent):
        check_pending(path.parent)
        if len(old) != eeprom.EEPROM_SIZE or len(new) != len(old) or path.read_bytes() != old:
            raise RuntimeError("Dialed couldn't verify the backup. It stopped before writing.")
        record = dict(backup=path.name, target=new.hex(), digest=hashlib.sha256(old + new).hexdigest())
        # Publish only a complete record. Keep it on any interruption, even a failed readback.
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w") as f:
            json.dump(record, f)
            f.flush()
            os.fsync(f.fileno())
            os.link(f.name, marker)
        if os.name == "posix":
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        count = _apply(usbi, old, new)
        marker.unlink()
        return count


def recover(usbi, folder, ask=input):
    """Check before parsing a possibly incomplete boot image. Never write on reconnect alone."""
    marker = Path(folder) / PENDING
    if not marker.exists():
        return None
    with _exclusive(marker.parent):
        try:
            record = json.loads(marker.read_text())
            name = record["backup"]
            if Path(name).name != name or not name.startswith("eeprom-before-"):
                raise ValueError()
            path = marker.parent / name
            old = path.read_bytes()
            new = bytes.fromhex(record["target"])
            if (len(old) != eeprom.EEPROM_SIZE or len(new) != len(old)
                    or hashlib.sha256(old + new).hexdigest() != record["digest"]):
                raise ValueError()
        except (OSError, KeyError, ValueError, TypeError) as exc:
            raise RuntimeError("Dialed couldn't verify the backup. Keep the backups folder intact. "
                               "Dialed left the board alone.") from exc

        current = read_eeprom(usbi)
        if current == old:
            result = Result("Backup verified.", "The saved program already matches the backup.")
        elif current == new:
            result = Result("Write verified.", "The complete new program is on the board.")
        else:
            # Only complete pages in the exact order we wrote them qualify.
            first = next(i for i in range(0, len(new), PAGE) if current[i:i + PAGE] != new[i:i + PAGE])
            if current[first:] != old[first:]:
                raise RuntimeError("This board doesn't match the interrupted write. Dialed left it alone. "
                                   "Check the board and keep the backup.")
            when = time.strftime("%b %d, %Y at %I:%M %p", time.localtime(path.stat().st_mtime))
            if ask(f"Restore the backup from {when}? [y/N] ").strip().lower() != "y":
                return Result("Restore skipped.", "The saved program is incomplete. Reconnect this board "
                              "and start Dialed again to restore the backup.")
            _apply(usbi, current, old, reverse=True)
            result = Result("Backup restored.", "Dialed checked the whole saved program against the backup.")
        marker.unlink()
        return Result(result.title, result.text + " Restart the speaker before tuning again.")
