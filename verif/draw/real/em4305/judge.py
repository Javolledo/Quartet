"""The decoder em4305 of sigrok reads the field that the chip makes as a reader, and the one that it hears as a tag.

It loses the ones at the end of a command, because there is no stop of the field behind them: `read` ends with the parity of its
address. And it names no field of a `read`. So the bits of all the commands are compared, and apart from that the names and values
of the login and the writes. It shows each byte with its first bit as the highest one."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "devices")]

from drawn import Case, main                        # noqa: E402
from traffic import HELD, PASSWORD, WRITTEN         # noqa: E402


def parity(bits):
    return bits + [sum(bits) % 2]


def low_first(value, count):
    return [value >> k & 1 for k in range(count)]


def data(value):
    """Table 12 of the data sheet: four rows with parity, the parity of the columns, and a zero."""
    rows = [low_first(value >> 8 * k, 8) for k in range(4)]
    return sum(map(parity, rows), []) + [sum(column) % 2 for column in zip(*rows)] + [0]


def strip(bits):
    while bits[-1]:
        bits = bits[:-1]
    return bits


LOGIN, WRITE, READ = [0, 0, 0, 1, 1], [0, 0, 1, 0, 1], [0, 1, 0, 0, 1]      # a zero, the code and its parity: figure 11
FRAMES = [LOGIN + data(PASSWORD)]
FRAMES += [WRITE + parity(low_first(address, 6)) + data(value) for address, value in WRITTEN.items()]
FRAMES += [strip(READ + parity(low_first(address, 6))) for address in HELD]


def frames(names):
    out = []
    for name in names:
        if name == "First field stop":
            out.append([])
        elif name != "Write mode exit":
            out[-1].append(int(name))
    return [frame for frame in out if frame]            # the decoder takes the silence before the field as a stop too


def shown(value):
    return ["Data: %X" % int("".join(map(str, low_first(value >> 8 * k, 8))), 2) for k in range(4)]


def fields(names):
    """Without the lines that only say that a parity is right, and without the numbers of an EM4100 that it looks for."""
    return [name for name in names if not name.endswith("OK")]


FIELDS = ["Login", *shown(PASSWORD), "Stop bit"]
for number, word in WRITTEN.items():
    FIELDS += ["Write word", f"Addr: {number}", "Zero bits", *shown(word), "Stop bit"]

WITH = "em4305:data=data:em4100_decode=off"
BAD = {"pin": "data", "ref": "data", "edge": 2400, "offset_ns": 1000, "duration_ns": 130_000}
WORDS = ("error", "failed", "invalid")

if __name__ == "__main__":
    main(HERE, [Case(test, {"data": 0}, WITH, f"em4305={show}", read, want, BAD, 100, complaints=WORDS)
                for test in ("chip_reader", "chip_tag")
                for show, read, want in (("first_field_stop:write_mode_exit:bit_value", frames, FRAMES),
                                         ("opcode:lock:data:address", fields, FIELDS))])
