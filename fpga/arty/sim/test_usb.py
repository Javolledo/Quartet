"""How slow may USB be for the stage efpga of the self-test, and is a wrong CAP then still seen? arty.Card on the C++ model of the
chip at 25 MHz, with a time for each command to OpenOCD. It needs a C++ compiler and nothing else.

    .venv/bin/python -B fpga/arty/sim/test_usb.py"""
import concurrent.futures
import importlib.util
import random
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / folder) for folder in ("sw/demo_board/tests", "fpga/arty", "sw")]

import cover  # noqa: E402 - the path above
import arty  # noqa: E402
import selftest  # noqa: E402

spec = importlib.util.spec_from_file_location("run_on_the_pi", ROOT / "fpga/arty/pi/run.py")   # there is more than one run.py
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
acorn = arty.acorn
HZ = 25_000_000
TCK = 25                                        # clocks for one bit at 1 MHz


class Usb:
    """scan() and scans() as arty.Ocd has them. Each command takes `delay` seconds and its bits; the data moves in the middle."""

    def __init__(self, chip, delay, wrong=None, hz=HZ, tck=TCK):
        self.chip, self.delay, self.wrong, self.ir, self.control, self.commands = chip, round(delay * hz), wrong, None, 0, 0
        self.tck = tck

    def scans(self, items):
        return [self.scan(*item) for item in items]

    def scan(self, ir, data, bits):
        if ir != self.ir:
            self.ir = ir
            self.command(12, lambda: None)
        return self.command(bits, lambda: self.host(data, bits) if ir == acorn.USER1 else self.registers(data))

    def command(self, bits, act):
        self.commands += 1
        self.chip.wait((self.delay + self.tck * bits) // 2)
        answer = act()
        self.chip.wait((self.delay + self.tck * bits) // 2)
        return answer

    def host(self, data, bits):
        sent = acorn.scan_to_spi(data, bits // 8)
        answer = bytearray(self.chip.transfer(sent))
        if self.wrong and (sent[0] << 8 | sent[1]) & 0xFFF in CAPS:
            value = self.wrong(answer[-2] << 8 | answer[-1])              # an error on purpose
            answer[-2], answer[-1] = value >> 8, value & 255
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


CAPS = {at + arty.acorn.isa.LU_CAP for at in arty.acorn.isa.ADDR_LU}


class OldPins(acorn.Pins):
    """Without timed_drive: the way of before."""

    @property
    def timed_drive(self):
        raise AttributeError


def outputs(lib, logic, milliseconds, old=False, wrong=None, sure=run.SURE, edges=run.EDGES, start=0, hz=HZ, tck=TCK):
    """The part of the stage that looks at CAP, in one line unit. Returns (errors, late, spans, chance)."""
    chip = cover.Chip(lib, logic, 2)
    usb = Usb(chip, milliseconds / 1000, wrong, hz, tck)
    card = arty.Card(usb.scan, usb.scans)
    if old:
        card.pins = OldPins(card)
    test = selftest.Test(card.link, card.pins, True, hz)
    test.n, test.sure, test.edges = 2, sure, edges
    test.clean()
    test.unit(0, 0, "PSEL", 0xBA98)             # as fabric() does before it
    chip.wait(start)
    test.outputs(0, 0)
    chip.close()
    return test.errors, test.late, test.spans, test.chance


def wrong_cap(name, delay, tries=50, **link):
    """How many times a wrong CAP is not noticed: with one edge, and with the rule of P1."""
    lib, logic = cover.libraries(cover.build.native(), cover.build.logic())
    rng = random.Random(name + str(delay))
    old = [0]

    def previous(value):
        old.append(value)
        return old[-2]

    wrong = {"at random": lambda value: rng.randrange(65536), "stuck at 0": lambda value: 0, "one edge old": previous}[name]
    starts = [rng.randrange(65536) for _ in range(tries)]           # the moment of the first edge in the turn of CAP
    one, now = (sum(not outputs(lib, logic, delay, wrong=wrong, start=start, **rule, **link)[0] for start in starts)
                for rule in ({"sure": 1, "edges": 10}, {}))
    return name, delay, tries, one, now


def acorn_60():
    """The Acorn with the chip at 60 MHz. Its GPIO give a TCK of 322 to 364 kHz (results/run1 to run5.txt), and one command takes
    about 0.06 ms: run 3 has 31,000 of them and 3.7 Mbit in the 12 s of T1. In one line of Tcl it is less: 0.01 is a guess."""
    lib, logic = cover.libraries(cover.build.native(), cover.build.logic())
    rule = {"hz": 60_000_000, "sure": acorn.SURE, "edges": acorn.EDGES}
    lines = []
    for khz, delay, old in ((364, 0.06, True), (364, 0.01, False), (322, 0.01, False), (300, 0.01, False), (270, 0.01, False)):
        errors, late, spans, chance = outputs(lib, logic, delay, old=old, tck=60_000 // khz, **rule)
        assert len(errors) == late
        lines.append((khz, old, late))
        print("Acorn at 60 MHz, TCK %d kHz, %s: %6d clocks, %3d %% of a turn, %2d edges, %s" % (khz, "as before" if old else "one line of Tcl",
              max(spans), max(spans) * 100 // 65536, len(spans), "not measured" if late else "measured, chance %.4f" % chance))
    assert [bool(late) for _, _, late in lines] == [True, False, False, False, True]


def main():
    lib, logic = cover.libraries(cover.build.native(), cover.build.logic())
    print("ms for a command | six commands around the edge, as before | four, as now: clocks, part of a turn, edges, result")
    table = {}
    for delay in (0.05, 0.1, 0.2, 0.3, 0.4, 0.45, 0.5, 0.6):
        old = outputs(lib, logic, delay, old=True)
        errors, late, spans, chance = new = outputs(lib, logic, delay)
        for entry in (old, new):
            assert len(entry[0]) == entry[1], entry[0]                      # slow is never called wrong
        assert late == (chance > run.SURE)
        table[delay] = late
        print("%16.2f | %6d, %s | %6d  %3d %%  %2d  %s" % (delay, max(old[2]), "not measured" if old[1] else "measured",
              max(spans), max(spans) * 100 // 65536, len(spans), "not measured" if late else "measured, chance %.4f" % chance))
    assert not table[0.4] and table[0.6]

    acorn_60()

    # A wrong CAP, at random or stuck. The attack a3: with one edge it passes as often as the span is a part of the turn
    cases = [(name, delay) for name in ("at random", "stuck at 0", "one edge old") for delay in (0.1, 0.4)]
    with concurrent.futures.ProcessPoolExecutor(4) as pool:
        for name, delay, tries, one, now in pool.map(wrong_cap, *zip(*cases)):
            print("CAP %s, %.1f ms: it passes %d of %d times with one edge, and %d with as many as are needed" % (name, delay, one, tries, now))
            assert now <= 4 and one > now       # 50 / 64 is the mean at most


if __name__ == "__main__":
    main()
