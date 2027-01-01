"""The decoder mdio of sigrok reads the chip as a station and as a PHY."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from drawn import Case, main                        # noqa: E402
from traffic import C22, C45, DEVICE, PHY, PORT     # noqa: E402


def read(names):
    """(clause, address of clause 45, operation, value, PHY or port, register or device) of each frame."""
    out = []
    for name in names:
        m = re.fullmatch(r"(?:ADDR: ([0-9A-F]{4}) )?(READ|WRITE): +([0-9A-F]{4}) (?:PHYAD|PRTAD): (\d+) (?:REGAD|DEVAD): (\d+)", name)
        out.append((m[1] and int(m[1], 16), m[2].lower(), int(m[3], 16), int(m[4]), int(m[5])))
    return out


WANT_22 = [(None, op, value, PHY, register) for op, register, value in C22]
WANT_45 = [(address, op, value, PORT, DEVICE) for op, (_, address), value in C45]
SHOW = "mdio=frame-error:decode"
BAD = {"pin": "mdio", "clk": "mdc", "edge_start": 2 * 50 - 1, "edge_end": 2 * 50 + 1}        # the 50th clock: address of the first frame

if __name__ == "__main__":
    main(HERE, [Case(test, {"mdc": 0, "mdio": 1}, "mdio:mdc=mdc:mdio=mdio", SHOW, read, want, BAD, 5)
                for test, want in (("station_22", WANT_22), ("station_45", WANT_45), ("phy_22", WANT_22), ("phy_45", WANT_45))])
