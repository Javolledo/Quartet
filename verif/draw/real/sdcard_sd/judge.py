"""The decoder sdcard_sd of sigrok reads CMD and CLK, with the chip as the host and as the card. It does not read the lines of data.

It gives the index and the argument of each token, except in the answers R2 and R3, where it gives the bits."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[3] / "examples" / "sdcard_sd"), str(HERE.parents[3] / "sw")]

from drawn import Case, main                            # noqa: E402
from sdcard_sd import make_csd                          # noqa: E402
from traffic import CID, RCA, WHERE                     # noqa: E402


def read(names):
    """(who, index, argument) of each token, from its bits. The names of sigrok have to say the same where they say something."""
    bits = "".join(name for name in names if name in ("0", "1"))
    who = [name.split()[1] for name in names if name.startswith("Transmission: ")]
    indices = [re.search(r"\((\d+)\)$", name) for name in names if name.startswith("Command: ") or name == "Reserved"]
    arguments = [name for name in names if name.startswith("Argument")]
    out = []
    for sender, index, argument in zip(who, indices, arguments, strict=True):
        long = index is None and out[-1][1] in (2, 9)
        token, bits = bits[:136 if long else 48], bits[136 if long else 48:]
        out.append((sender, int(token[2:8], 2), int(token[8:-8], 2)))
        said = ("host" if token[1] == "1" else "card", int(index[1]) if index else 63)
        assert said == (sender, out[-1][1]) and (argument == "Argument" or int(argument.split()[1], 16) == out[-1][2]), token
    assert not bits
    return out


def exchange(index, argument, answer=None, head=None):
    """A command and its answer. In R2 and R3 the place of the index has ones."""
    return [("host", index, argument)] + ([] if answer is None else [("card", index if head is None else head, answer)])


ADDRESS = RCA << 16


def identification(ocr, csd):
    return (exchange(0, 0) + exchange(8, 0x1AA, 0x1AA) + exchange(55, 0, 0x120) + exchange(41, 0x40FF8000, ocr, 63)
            + exchange(2, 0, CID, 63) + exchange(3, 0, ADDRESS | 0x500) + exchange(9, ADDRESS, csd, 63) + exchange(7, ADDRESS, 0x700))


AS_HOST = (identification(0xC0FF8000, 0x400E00325B5900001FFF7F800A4000) + exchange(55, ADDRESS, 0x920) + exchange(6, 2, 0x920)
           + exchange(24, WHERE[0], 0x900) + exchange(13, ADDRESS, 0x900) + exchange(17, WHERE[1], 0x900))
AS_CARD = (identification(0x80FF8000, make_csd(65536)) + exchange(16, 512, 0x900) + exchange(24, 512 * WHERE[0], 0x900)
           + exchange(17, 512 * WHERE[1], 0x900))
SHOW = "sdcard_sd=field-transmission:field-cmd:field-arg:bit_0:bit_1"
BAD = {"pin": "cmd", "ref": "cmd", "edge": 100, "offset_ns": 0, "duration_ns": 2500}

if __name__ == "__main__":
    main(HERE, [Case(test, {"clk": 0, "cmd": 1}, "sdcard_sd:clk=clk:cmd=cmd", SHOW, read, want, BAD, 20)
                for test, want in (("host_4", AS_HOST), ("card_2_5_mhz", AS_CARD))])
