"""T13 without a board: the chip listens to the clock that the PIO of the Pi makes. The PIO here runs the words and the configuration of pi/pio.py, clock
by clock at 200 MHz, and everything else is T13 itself (pi/t13_outside_clock.py).

    HZ=60000000 .venv/bin/python -B verif/bench/run.py fpga/acorn/sim/pio -j 4          # the C++ model. CHIP=rtl in front: the RTL

Not here: the pads of the Pi and of the FPGA, and the wires. `later` makes every rising edge of the clock late, as a slow pad does."""
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.task import resume
from cocotb.triggers import Timer

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / folder) for folder in ("fpga/acorn/pi", "fpga/acorn", "examples/external_clock")]

import pio  # noqa: E402 - the path above
import t13_outside_clock as t13  # noqa: E402
from bench import Chip  # noqa: E402
from quartet.board import Board  # noqa: E402

HZ = int(os.getenv("HZ", "60000000"))
MODEL = os.getenv("CHIP", "model") == "model"
LAST = 5000                                     # ps
STEP = 5000                                     # ps: one clock of the PIO
PROGRAMS = {program.kind: program for program in t13.PROGRAMS}


class SimPio(pio.Pio):
    """The methods of pio.Pio, and behind them a state machine in place of the kernel. It knows only the instructions that the program has."""

    def __init__(self, chip, program, later=0, jitter=0, gaps=0, seed=1):
        self.chip, self.later, self.jitter, self.gaps, self.rng = chip, later, jitter, gaps, random.Random(seed)
        gpio = {t13.GPIO[wire]: pin for wire, pin in program.wires.items()}
        self.wires = {n: chip.wire(pin, 0) for n, pin in gpio.items()}
        self.levels, self.taken, self.on = {n: 0 for n in pio.PINS}, False, False
        self.seconds = 0

    def setup(self, half, div):
        self.code = pio.program(half)
        clkdiv, execctrl, shiftctrl, pinctrl = pio.config(0, div)
        self.div = clkdiv >> 16
        assert clkdiv & 0xFFFF == 0 and execctrl == (len(self.code) - 1) << 12 and shiftctrl == 1 << 30 | 1 << 17
        assert pinctrl >> 29 == 1 and pinctrl >> 20 & 63 == 2, "one side pin and two data pins"
        self.side, self.out, self.set = pinctrl >> 10 & 31, pinctrl & 31, pinctrl >> 5 & 31

    def _drive(self, changes):
        for n, level in changes.items():
            self.levels[n] = level
            if self.taken and n in self.wires:
                self.wires[n].drive(level)

    def take_pins(self):
        """Never both ends on one wire: the chip must not drive any of the four."""
        for wire in self.wires.values():
            assert "1" not in str(wire.used.value)[::-1][4:], "TWO DRIVERS: the chip drives a wire that the PIO takes"
        self.taken = True
        resume(self._now)({n: int(n == pio.SELECT) for n in pio.PINS})

    async def _now(self, changes):
        """A call of the kernel takes longer than this, and the program of the chip needs 2 us after its start."""
        await Timer(3, "us")
        self._drive(changes)
        await Timer(1, "us")

    def enable(self, on):
        self.on = on

    def select(self, level):
        resume(self._now)({self.set: level})

    def send(self, words):
        assert self.on
        resume(self._run)(list(words))
        return self.seconds

    async def _run(self, words):
        """Until the FIFO is empty: then `out` waits, with its side pin already low."""
        shift, left, at = 0, 0, 0
        start = cocotb.simtime.get_sim_time("ps")
        while True:
            code = self.code[at]
            changes, delay = {self.side: code >> 12 & 1}, code >> 8 & 15
            if code & 0xE0FF == pio.OUT_2:
                if not left:
                    if not words:
                        await Timer(LAST, "ps")         # this edge has the same place on the grid as the others
                        self._drive(changes)
                        break
                    if self.rng.random() < self.gaps:   # Linux is late: `out` waits, and the clock is low already
                        await Timer(LAST, "ps")
                        self._drive(changes)
                        await Timer(self.rng.randrange(1, 60_000) * STEP, "ps")
                    shift, left = words.pop(0), 32
                pair, shift, left = shift >> 30 & 3, shift << 2 & 0xFFFFFFFF, left - 2
                changes.update({self.out: pair & 1, self.out + 1: pair >> 1})
            else:
                assert code & 0xE0FF == pio.NOP, "an instruction that this model does not know"
            # Each instruction has its place on the grid of the PIO; its edges come up to LAST ps after or before it.
            late = LAST + self.rng.choice((-self.jitter, self.jitter)) + (self.later if changes[self.side] else 0)
            await Timer(late, "ps")
            self._drive(changes)
            await Timer((1 + delay) * self.div * STEP - late, "ps")
            at = (at + 1) % len(self.code)
        self.seconds = (cocotb.simtime.get_sim_time("ps") - start) / 1e12
        await Timer(3, "us")


async def listen(dut, kind, half, div, *, later=0, jitter=0, gaps=0, ppm=0, seed=1, captures=2, slow=False):
    """Words wrong of each capture."""
    program = PROGRAMS[kind]
    async with Chip(dut, {pin: n for n, pin in enumerate(program.wires.values())}, hz=HZ, clusters=2 if MODEL else 1, ppm=ppm) as chip:
        board = Board(2 if MODEL else 1)
        program.add(board)
        out, rng = SimPio(chip, program, later, jitter, gaps, seed), random.Random(seed)
        await chip.host(board.plan().apply)
        found = []

        def run(link):
            host = program(link)
            out.setup(half, div)
            out.take_pins()
            out.enable(True)
            for _ in range(captures):
                wrong, count, crc, (_, seconds) = t13.capture(host, out, host.draw(rng, slow))
                assert crc == (not wrong) and count > 800 and seconds > 0
                found.append(wrong)
        await Timer(1000 + rng.randrange(20_000), "ps")
        await chip.host(run)
        return found


@cocotb.test()
@cocotb.parametrize(kind=list(PROGRAMS), rate=[n for n, rate in enumerate(t13.RATES) if HZ == 60_000_000 or rate[0] <= t13.must(HZ)])
async def every_rate(dut, kind, rate):
    """Without an error at each rate of T13, with the chip 100 ppm slow and fast. And with every rising edge of the clock 1 ns late."""
    _, half, div = t13.RATES[rate]
    for ppm, later in ((-100, 0), (100, 1000)) if MODEL else ((0, 0),):
        found = await listen(dut, kind, half, div, ppm=ppm, later=later, captures=(2 if MODEL and rate else 1), seed=rate + 1)
        assert not any(found), (kind, half, div, ppm, later, found)


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(kind=list(PROGRAMS), half=(4, 5))
async def a_late_linux_changes_nothing(dut, kind, half):
    """The FIFO runs empty now and then, for up to 0.3 ms, as on the board in trial 3: the clock waits low, and no bit is lost."""
    found = await listen(dut, kind, half, 1, gaps=0.05, ppm=100, seed=half)
    assert not any(found), (kind, half, found)


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(kind=list(PROGRAMS))
async def too_fast_is_noticed(dut, kind):
    """33 MHz, halves of 15 ns: less than a clock of the chip. And 25 MHz with every rising edge 4 ns late: the high half has 16 ns."""
    for half, later in ((3, 0), (4, 4000)):
        found = await listen(dut, kind, half, 1, later=later, ppm=100)
        assert all(found), (kind, half, later, found)
        print("%s, halves of %d ns, rising edges %d ps late: %s words wrong" % (kind, 5 * half, later, found), flush=True)


@cocotb.test(skip=not MODEL)
async def the_margin_at_25_mhz(dut):
    """How late may the rising edges be? No condition: it says what to expect on the board."""
    for kind in PROGRAMS:
        line = []
        for later in range(-3000, 3001, 500):
            line.append("%+.1f ns: %s" % (later / 1000, "ok" if not any(await listen(dut, kind, 4, 1, later=later, captures=1, ppm=100)) else "errors"))
        print("MARGIN %s, 25 MHz, rising edges late by %s" % (kind, ", ".join(line)), flush=True)


@cocotb.test(skip=not MODEL)
async def two_drivers_are_noticed(dut):
    """The planted case: the chip still drives a wire that the PIO takes. On the board T13 reads the card first (only_inputs), and dry.py plants it there."""
    class Held(t13.Spi):
        wires = {**t13.Spi.wires, "J2": "uio0"}

    async with Chip(dut, {pin: n for n, pin in enumerate(Held.wires.values())}, hz=HZ, clusters=2) as chip:
        board = Board(2)
        board.pin("uio0", enable="always", idle=0)
        out = SimPio(chip, Held)
        await chip.host(board.plan().apply)
        try:
            await chip.host(lambda link: out.take_pins())
        except AssertionError as error:
            assert "TWO DRIVERS" in str(error), error
        else:
            raise AssertionError("not noticed")
