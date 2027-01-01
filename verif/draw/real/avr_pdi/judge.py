"""The decoder avr_pdi of sigrok reads the chip as the programmer and as the device."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from drawn import Case, main                        # noqa: E402
from traffic import HELD, KEY, WRITTEN              # noqa: E402


def data(word):
    return "Data: 0x" + word[::-1].hex()


WANT = ["Insn: KEY i8", data(KEY)]
for name, group in (("Insn: STS a4, i4", WRITTEN), ("Insn: LDS a4, m4", HELD)):
    for address, word in group:
        WANT += [name, data(address.to_bytes(4, "little")), data(word)]

SHOW = "avr_pdi=parity-err:stop-err:break:opcode:data-prog:data-dev:pdi-break"
BAD = {"pin": "data", "clk": "clk", "edge_start": 2 * 250, "edge_end": 2 * 251}

if __name__ == "__main__":
    main(HERE, [Case(test, {"clk": 0, "data": 1}, "avr_pdi:reset=clk:data=data", SHOW, list, WANT, BAD, 1)
                for test in ("chip_programmer", "chip_device")])
