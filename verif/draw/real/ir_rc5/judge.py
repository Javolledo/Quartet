"""The decoder ir_rc5 of sigrok reads what the chip sends, and what the remote control sends."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from drawn import Case, Fields, main                # noqa: E402

bits = Fields("ir_rc5")
FRAMES = [(bits.take(5), bits.take(6), bits.take(1)) for _ in range(21)]


def read(names):
    """Startbit1, Startbit2, Togglebit, Address, Command of each frame. The names behind the numbers are dropped."""
    rows = [re.fullmatch(r"(\w+): (\d+)( \(.*\))?", name).groups()[:2] for name in names]
    out = []
    for k in range(0, len(rows), 5):
        labels, values = zip(*rows[k:k + 5])
        if labels != ("Startbit1", "Startbit2", "Togglebit", "Address", "Command") or values[:2] != ("1", "1"):
            raise ValueError(rows[k:k + 5])
        out.append((int(values[3]), int(values[4]), int(values[2])))
    return out


FIELDS = "ir_rc5=startbit1:startbit2:togglebit-0:togglebit-1:address:command"
WRONG = {"offset_ns": -400_000, "duration_ns": 889_000}

if __name__ == "__main__":
    main(HERE, [
        Case("chip_sends", {"ir": 1}, "ir_rc5:ir=ir", FIELDS, read, FRAMES, dict(pin="ir", ref="ir", edge=30, **WRONG), 1000),
        Case("chip_receives", {"ir": 2}, "ir_rc5:ir=ir", FIELDS, read, FRAMES, dict(pin="ir", ref="ir", edge=30, **WRONG), 1000)])
