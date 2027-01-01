"""The decoder xy2-100 of sigrok reads the chip as the controller and as the scan head. It has one axis for each run."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from drawn import Case, main                        # noqa: E402
from traffic import BACK, FRAMES                    # noqa: E402


def read(names):
    """Positions, here without a sign, pairs of command and parameter, and the status words with their control bits."""
    out = []
    for name in names:
        if m := re.fullmatch(r"-?\d+", name):
            out.append(int(m[0]) & 0xFFFF)
        elif m := re.fullmatch(r"Command 0x([0-9A-F]+)", name):
            out.append([int(m[1], 16)])
        elif m := re.fullmatch(r"Parameter 0x([0-9A-F]+) / \d+", name):
            out[-1] = (out[-1][0], int(m[1], 16))
        elif m := re.fullmatch(r"Status 0x([0-9A-F]+)", name):
            out.append(int(m[1], 16))
        elif not name.startswith(("Careful: 18-bit position frames with wrong parity", "16 bit Position", "Command Frame", "OK")):
            raise ValueError(name)
    return out


def axis(number):
    return [frame[number][1] for frame in FRAMES]


def pins(number):
    return {"clk": 0, "sync": 1, "data": 2 + number}


SHOW = "xy2-100=type:command:parameter:position:warning"
WITH = "xy2-100:clk=clk:sync=sync:data=data"
BAD = {"pin": "data", "clk": "clk", "edge_start": 2 * 27, "edge_end": 2 * 28}

if __name__ == "__main__":
    main(HERE, [Case(test, pins(n), WITH, SHOW, read, axis(n), BAD) for test in ("chip_controller", "chip_head") for n in (0, 1)]
         + [Case("chip_head", {**pins(0), "status": 4}, WITH + ":status=status", "xy2-100=status:warning", read,
                 [0, *(1 << 17 | value << 1 for value in BACK[1:])][1:], {**BAD, "pin": "status"})])
