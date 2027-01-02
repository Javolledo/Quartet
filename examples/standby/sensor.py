"""The I2C sensor of examples/i2c/target.s, the same words on threads 0 and 1, each with its own page. Thread 0 is
halted in one clock of a transfer of an independent controller; a checker of UM10204 listens.

Both pages hold the same registers, and a write of the controller reaches both: nothing is shared."""
import os
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

from bench import Chip
from common import delay
from devices.i2c import device
from quartet import isa
from quartet.asm import assemble_file
from quartet.board import Board

from standby import MODEL, RUN, Clock, Wire, now

__all__ = ["sensor", "sensor_wrong_second", "clock_from_any_moment"]

TARGET = Path(__file__).parents[1] / "i2c" / "target.s"
SDA, SCL = "uio0", "uio1"
ADDRESS, HELD, COUNT, REGISTERS = 0, 2, 3, 128          # words of the page of target.s
SENSOR, ODD = 0x48, 5                                   # the transfers start at an odd register: the low byte
BEFORE = (0x11A7, 0x5C44)                               # registers 4 to 7
WRITTEN = (0x96, 0x3A)                                  # what the write puts in registers 5 and 6
AFTER = (0x1196, 0x3A44)
STEP = int(os.getenv("STANDBY_STEP", "211"))
PART, PARTS = map(int, os.getenv("STANDBY_PART", "0/1").split("/"))


class Bus:
    def __init__(self, chip, second):
        self.chip = chip
        chip.pull(SDA, rise_ns=300)
        chip.pull(SCL, rise_ns=300)
        self.controller = device.I2cController(chip.wire(SDA, 0), chip.wire(SCL, 0), mode="fast")
        self.second = second                            # changes of the page of thread 1
        self.pulses = 0                                 # shorter than a clock, on SDA

    async def load(self):
        program = assemble_file(str(TARGET), pins={"SDA": SDA, "SCL": SCL})
        page = {ADDRESS: SENSOR, HELD: 0, COUNT: 0, REGISTERS + 2: BEFORE[0], REGISTERS + 3: BEFORE[1]}
        board = Board()
        board.thread(0, program, data=page)
        board.thread(1, program, data={**page, **self.second})
        for name in (SDA, SCL):
            board.pin(name, enable="opendrain", shared=True)
        await self.chip.load(board)
        await delay(5_000)
        self.sda, self.scl = Wire(self.chip, SDA), Wire(self.chip, SCL)
        checker = device.I2cChecker(self.chip.wire(SDA), self.chip.wire(SCL), self.chip.report, mode="fast")
        self.chip.spawn(checker.run())
        self.clock = Clock(self.chip)
        await self.clock.find(1, 3)

    async def restore(self):
        """Starts thread 0 again on an idle bus, and gives both pages the same registers."""
        for thread in (0, 1):
            page = isa.data_address(thread)
            await self.chip.write(0, page + HELD, 0)
            if thread == 0:
                await self.chip.write(0, page + REGISTERS + 2, list(BEFORE))
            else:
                await self.chip.write(0, page + REGISTERS + 2,
                                      [self.second.get(REGISTERS + 2 + i, v) for i, v in enumerate(BEFORE)])
        await self.chip.write(0, RUN, 3)
        await delay(3_000)

    async def transfer(self, kind, start):
        await self.clock.sleep(start)
        if kind == "write":
            return await self.controller.transfer(SENSOR, [ODD, *WRITTEN])
        return await self.controller.transfer(SENSOR, [ODD], read=2)

    async def trial(self, kind, start, halt=None):
        """One transfer that begins in clock `start`. Returns what went wrong, the edges of SDA in ps from the start,
        and the clock of the transfer in which thread 0 was seen to stop."""
        broken, edges = len(self.chip.report.violations), len(self.sda.edges)
        task = self.chip.spawn(self.transfer(kind, start))
        seen = None if halt is None else await self.clock.run(2, start + halt) - start
        wrong = []
        try:
            result = await task
        except (AssertionError, TimeoutError) as error:
            return ["the controller gave up: %s" % error], [], seen
        await delay(3_000)
        if not all(result.acks) or len(result.acks) != (4 if kind == "write" else 3):
            wrong.append("acknowledges %s" % result.acks)
        if kind == "read" and list(result.data or []) != [BEFORE[0] & 255, BEFORE[1] >> 8]:
            wrong.append("data %s" % result.data)
        if kind == "write":                             # of thread 1, which was never halted
            got = await self.chip.read(0, isa.data_address(1) + REGISTERS + 2, 2)
            if tuple(got) != AFTER:
                wrong.append("registers %04x %04x" % tuple(got))
        if len(self.chip.report.violations) != broken:
            wrong.append("rule " + self.chip.report.violations[broken].rule)
        zero = self.clock.ps(start)
        seen_sda, pulses = without_pulses([(t - zero, v) for t, v in self.sda.edges[edges:]], self.scl.edges, zero,
                                          self.chip.period)
        self.pulses += pulses
        return wrong, seen_sda, seen


def without_pulses(edges, scl, zero, width):
    """The edges of SDA without the pulses shorter than `width` ps, which have to come while SCL is low."""
    kept, pulses = [], 0
    for t, v in edges:
        if kept and t - kept[-1][0] < width:
            before = [level for at, level in scl if at - zero <= kept[-1][0]]
            assert before and before[-1] == 0, "a short pulse on SDA while SCL is high"
            kept.pop()
            pulses += 1
        else:
            kept.append((t, v))
    return kept, pulses


def bus_chip(dut):
    return Chip(dut, {SDA: 0, SCL: 1})


async def transfers(dut, kind, halts, second={}):
    """Returns the halting clocks that failed and what was measured."""
    async with bus_chip(dut) as chip:
        bus = Bus(chip, second)
        await bus.load()
        clock = bus.clock
        references = []                 # by the clock in which the transfer starts, modulo 4: the phase of the threads
        for phase in range(4):
            await bus.restore()
            start = (clock.now() + 600) // 4 * 4 + phase
            wrong, edges, _ = await bus.trial(kind, start)
            assert not wrong or second, "without a halt: %s" % wrong
            references.append(edges)
        length = references[0][-1][0] // round(chip.period) + 1     # clocks up to the last edge of SDA
        if halts is None:
            halts = list(range(0, length, STEP))[PART::PARTS]
        failed, moved, other, shift = [], 0, 0, 0
        alive, bus.pulses = bus.pulses, 0               # of the four transfers without a halt
        for halt in halts:
            await bus.restore()
            start = (clock.now() + 600) // 4 * 4 + halt % 4
            wrong, edges, seen = await bus.trial(kind, start, halt)
            assert seen == halt or second, "halted in clock %s, not %s" % (seen, halt)
            if wrong:
                failed.append((halt, wrong))
            reference = references[halt % 4]
            if [v for _, v in edges] != [v for _, v in reference]:
                moved, other = moved + 1, other + 1
            else:
                worst = max(abs(a - b) for (a, _), (b, _) in zip(edges, reference))
                if worst > 2:                           # ps: the period of the chip is not a whole number of them
                    moved, shift = moved + 1, max(shift, worst)
        return dict(failed=failed, tried=len(halts), length=length, moved=moved, other=other,
                    shift=shift / chip.period, pulses=bus.pulses, alive=alive)


@cocotb.test()
@cocotb.parametrize(kind=["read", "write"])
async def sensor(dut, kind):
    r = await transfers(dut, kind, None)
    print("I2C %s: halted in %d clocks of the %d of a transfer, failed %d. SDA as without a halt in %d of them; in "
          "%d an edge moves, at most %.1f clocks; in %d the edges differ in another way. Pulses shorter than a clock, "
          "SCL low: %d with a halt, %d in the 4 transfers without"
          % (kind, r["tried"], r["length"], len(r["failed"]), r["tried"] - r["moved"], r["moved"] - r["other"],
             r["shift"], r["other"], r["pulses"], r["alive"]),
          flush=True)
    assert not r["failed"], r["failed"][:10]


@cocotb.test()
async def clock_from_any_moment(dut):
    """The test finds the clock of the chip from any moment, 1/16 of a clock apart, in each of the four turns: a halt
    has to come in the clock that was asked for. Otherwise the sweeps would name the wrong clocks."""
    async with bus_chip(dut) as chip:
        bus = Bus(chip, {})
        await bus.load()
        clock, wrong = bus.clock, []
        steps = range(64) if MODEL else range(0, 64, 4)
        zero = clock.ps(clock.now() + 100)
        for k in steps:
            clock.origin = zero                         # the edges do not move: each step starts k/16 clocks after one
            await clock.sleep(clock.now() + 8)
            await Timer(clock.ps(clock.now() + 8 - clock.now() % 4 + k / 16) - now(), "ps")
            await clock.find(1, 3)
            true = Clock(chip)
            true.origin = zero
            at = clock.now() + 1000
            seen = await clock.run(2, at)
            if seen != at or abs(clock.ps(at) - true.ps(true.of(clock.ps(at)))) > 2:
                wrong.append((k / 16, seen - at))
            await chip.write(0, RUN, 3)
        print("clock of the chip found from %d moments: wrong from %d" % (len(steps), len(wrong)), flush=True)
        assert not wrong, wrong


@cocotb.test()
async def sensor_wrong_second(dut):
    """Errors on purpose in the page of thread 1: another address, another register. The test has to notice."""
    for name, change in (("address", {ADDRESS: SENSOR + 1}), ("register", {REGISTERS + 2: BEFORE[0] ^ 4})):
        r = await transfers(dut, "read", [100, 1500], change)
        print("error on purpose, second thread with another %s: %d of 2 halting clocks failed"
              % (name, len(r["failed"])), flush=True)
        assert r["failed"], name
