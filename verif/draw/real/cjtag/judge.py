"""The decoder cjtag of sigrok reads the chip as the controller and as the device."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from drawn import Case, main                        # noqa: E402
from traffic import DATA, WORDS                     # noqa: E402


def read(names):
    """(IR or DR, TDI or TDO, value, bits) of each scan."""
    found = [re.fullmatch(r"(IR|DR) (TDI|TDO): [01]+ \(0x([0-9a-f]+)\), (\d+) bits", name) for name in names]
    return [(m[1], m[2], int(m[3], 16), int(m[4])) for m in found]


WANT = [("IR", "TDI", DATA, 4), ("IR", "TDO", 1, 4)]
for before, word in zip(WORDS, WORDS[1:]):
    WANT += [("DR", "TDI", word, 32), ("DR", "TDO", before, 32)]

SHOW = "cjtag=bitstring-tdi:bitstring-tdo"
BAD = {"pin": "tmsc", "clk": "tckc", "edge_start": 2 * 200, "edge_end": 2 * 201}

if __name__ == "__main__":
    main(HERE, [Case(test, {"tckc": 0, "tmsc": 1}, "cjtag:tckc=tckc:tmsc=tmsc", SHOW, read, WANT, BAD, 1)
                for test in ("chip_controller", "chip_device")])
