"""Stops if the card on the PCIe bus is not the one of the plan. To run before `fpgas-acorn-flash dump`, which writes
registers of whatever is at that address:

    python3 fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump FILE

It only reads four files of Linux, and nothing of the card."""
import sys
from pathlib import Path

FOLDER = "/sys/bus/pci/devices/0001:01:00.0"    # the address that the tool uses if it gets no other
# Other boards have 10ee:7021 too. The second pair says that it is the design of fpgas.online for this card.
CARD = {"vendor": 0x10EE, "device": 0x7021, "subsystem_vendor": 0x1E24, "subsystem_device": 0x021F}


def wrong(folder):
    """What is not as in the plan; empty if all is."""
    found = []
    for name, want in CARD.items():
        try:
            value = int(Path(folder, name).read_text(), 16)
        except (OSError, ValueError) as error:
            return ["no card at %s: %s" % (folder, error)]
        if value != want:
            found.append("%s is %04x, not %04x" % (name, value, want))
    return found


def main(arguments):
    found = wrong(arguments[0] if arguments else FOLDER)
    print("STOP: " + "; ".join(found) if found else "the card is %04x:%04x, %04x:%04x" % tuple(CARD.values()))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
