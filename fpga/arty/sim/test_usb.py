"""How slow may USB be for the stage efpga of the self-test? arty.Card on the C++ model of the chip at 25 MHz, with a time for each
command to OpenOCD. It needs a C++ compiler and nothing else.

    .venv/bin/python -B fpga/arty/sim/test_usb.py"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / folder) for folder in ("sw/demo_board/tests", "fpga/arty", "sw")]

import cover  # noqa: E402 - the path above
import arty  # noqa: E402
import selftest  # noqa: E402

acorn = arty.acorn
HZ = 25_000_000
TCK = 25                                        # clocks for one bit at 1 MHz


class Usb:
    """scan() and scans() as arty.Ocd has them. Each command takes `delay` seconds and its bits; the data moves in the middle."""

    def __init__(self, chip, delay, wrong=0):
        self.chip, self.delay, self.wrong, self.ir, self.control, self.commands = chip, round(delay * HZ), wrong, None, 0, 0

    def scans(self, items):
        return [self.scan(*item) for item in items]

    def scan(self, ir, data, bits):
        if ir != self.ir:
            self.ir = ir
            self.command(12, lambda: None)
        return self.command(bits, lambda: self.host(data, bits) if ir == acorn.USER1 else self.registers(data))

    def command(self, bits, act):
        self.commands += 1
        self.chip.wait((self.delay + TCK * bits) // 2)
        answer = act()
        self.chip.wait((self.delay + TCK * bits) // 2)
        return answer

    def host(self, data, bits):
        sent = acorn.scan_to_spi(data, bits // 8)
        answer = bytearray(self.chip.transfer(sent))
        if self.wrong and (sent[0] << 8 | sent[1]) & 0xFFF in CAPS:
            answer[-1] ^= self.wrong            # an error on purpose: CAP of another moment
            answer[-2] ^= self.wrong
        return acorn.spi_to_scan(answer)

    def registers(self, data):
        if data >> acorn.REG_W - 1:
            self.control = data & (1 << acorn.REG_W - 1) - 1
            for n in range(13):
                name = acorn.PINS[n]
                if n >= 8 or self.control >> acorn.C_DRIVE + n & 1:
                    self.chip.outside[name] = self.control >> acorn.C_LEVEL + n & 1
                else:
                    self.chip.outside.pop(name, None)
        return acorn.MAGIC | 48 << 154 | (self.control & (1 << 61) - 1) << 93


CAPS = {at + arty.isa.LU_CAP for at in arty.isa.ADDR_LU}


class OldPins(acorn.Pins):
    """Without timed_drive: the way of before, and the one of the Acorn."""


def outputs(lib, logic, milliseconds, old=False, wrong=0):
    """The part of the stage that looks at CAP, in one line unit. Returns (errors, late, spans)."""
    chip = cover.Chip(lib, logic, 2)
    usb = Usb(chip, milliseconds / 1000, wrong)
    card = arty.Card(usb.scan, usb.scans)
    if old:
        card.pins = OldPins(card)
    test = selftest.Test(card.link, card.pins, True, HZ)
    test.n = 2
    test.clean()
    test.unit(0, 0, "PSEL", 0xBA98)             # as fabric() does before it
    test.outputs(0, 0)
    chip.close()
    return test.errors, test.late, test.spans


def main():
    lib, logic = cover.libraries(cover.build.native(), cover.build.logic())
    print("ms for a command | clocks around the edge, before: tries | now: tries")
    table = {}
    for delay in (0.1, 0.3, 0.4, 0.5, 0.55, 0.6, 0.8, 1.2):
        row = []
        for old in (True, False):
            errors, late, spans = outputs(lib, logic, delay, old)
            assert len(errors) == late, errors  # slow is never called wrong
            assert late == (min(spans) >= 0x10000) and len(spans) <= 1
            row.append((spans[0], late))
        table[delay] = row
        print("%16.2f | %s" % (delay, " | ".join("%6d %s" % (span, "not measured" if late else "measured") for span, late in row)))
    assert all(new[0] < 0.75 * old[0] for old, new in table.values())
    assert table[0.5] == [(table[0.5][0][0], 1), (table[0.5][1][0], 0)]         # here the new way is what makes the difference
    errors, late, _ = outputs(lib, logic, 0.3, wrong=0x80)
    assert late == 0 and len(errors) == 1 and "CAP is" in errors[0], errors
    print("a wrong CAP is still an error: " + errors[0])


if __name__ == "__main__":
    main()
