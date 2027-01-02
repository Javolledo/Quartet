"""Tests of the SPI sensor against a controller and a checker with the limits of the LIS3DH."""
import os
import random
from collections import Counter
from dataclasses import replace

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import Timebase, delay
from devices.spi.device import LIS3DH, Checker, Controller, Format
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import spi_target as target_mod

RTL = os.getenv("CHIP") == "rtl"
ORDER = ("cs", "sck", "mosi", "miso")
PIN_MAP = {target_mod.DEFAULT_PINS[name]: k for k, name in enumerate(ORDER)}
SLOT = 4000 / 60                    # ns between two instructions of a thread

# What the wires and the other side need from half a clock: 15.5 ns of an output pad, 6.5 of an input pad, 5 of set-up.
AROUND = 15.5 + 6.5 + 5
FASTEST, FASTEST_OTHER = 200, 232   # ns of a clock: in thread 0, in any other. There an odd register is on MISO after 88.3 at most
SHORTEST_HIGH = 35                  # ns of select high
SHORTEST_LEAD, SHORTEST_LAG = 5, 20 # ns from the select to SCK, and back
SHORTEST_SCK, SHORTEST_LOW = 18, 80 # ns of SCK high, and of SCK low, which has to be long enough for MISO
TURN, TURN_ON = 60, 70              # select high, and select to SCK, when the checker looks: MISO turns off and on in three clocks
RELEASE = 3 * 1000 / 60 + 8         # ns from select high to a free MISO: three clocks and the delay of the output, 1.2 at the worst corner
SETTLE = 500                        # from RUN 1 to a select that the thread sees: eight instructions
GAP = 2_000                         # enough for a change of the host at any clock

WHO_AM_I, CTRL_REG1, READ, NEXT = 0x0F, 0x20, 0x80, 0x40
ERR2 = 0x608

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


class Bus:
    """The sensor in a chip, a controller, and a copy of the registers as they should be."""

    def __init__(self, chip, mode, period, *, high=SHORTEST_HIGH, ppm=0, seed=1):
        self.chip, self.random = chip, random.Random(seed)
        self.pins = [chip.wire(target_mod.DEFAULT_PINS[name], None if name == "miso" else 0) for name in ORDER]
        self.time, self.high, self.period = Timebase(ppm=ppm, jitter_ns=0.3), high, period
        self.fmt = Format(mode=mode, width=8)
        self.controller = Controller(self.pins, self.time, self.fmt, period=period, lead=TURN_ON if high == TURN else 50, lag=50, idle=high)
        self.registers = [0] * 64
        self.registers[WHO_AM_I], self.registers[CTRL_REG1] = 0x33, 0x07

    def check(self, timing=None):
        """Without other limits, MISO has to settle in time for a controller that samples half a clock later."""
        timing = timing or replace(LIS3DH, output=self.period / 2 - AROUND, disable=RELEASE)
        used = self.chip.wire(target_mod.DEFAULT_PINS["miso"]).used
        self.chip.spawn(Checker(self.pins, self.chip.report, self.fmt, timing, so_driven=used).run())

    async def transfer(self, words, cut=0):
        """The select stays high for `high` and up to one turn of the threads more, so the phase is another one each time."""
        self.controller.idle = self.high + self.random.random() * SLOT
        return await self.controller.transfer(words, cut)

    def _each(self, command, count):
        return [(command + k * bool(command & NEXT)) & 63 for k in range(count)]

    async def write(self, command, values):
        await self.transfer([command, *values])
        for address, value in zip(self._each(command, len(values)), values):
            if address != WHO_AM_I:
                self.registers[address] = value

    async def read(self, command, count):
        got = (await self.transfer([READ | command] + [0] * count))[1:]
        want = [self.registers[a] for a in self._each(command, count)]
        assert got == want, f"{self.period} ns, mode {self.fmt.mode}: read of 0x{command:02x} gives {got}, not {want}"

    async def finish(self, sensor):
        """All the registers as the host sees them, both copies of what goes to the wire, and the error flags."""
        await delay(GAP)

        def look(link):
            sensor.link = link
            sensor.check_errors()
            page = isa.data_address(sensor.thread, 0)
            return sensor.read_regs(0, 64), link.read(0, page + target_mod.PAIRS, 64)

        registers, pairs = await self.chip.host(look)
        assert registers == self.registers, (registers, self.registers)
        want = [target_mod._lane(0, registers[62 - 2 * k]) | target_mod._lane(1, registers[63 - 2 * k]) for k in range(32)]
        assert pairs == want * 2, (pairs, want)


def build(mode=3, threads=(0, 1), defines=None, noisy=False):
    board = Board()
    programs = target_mod.add(board, threads=threads, mode=mode, defines=defines)
    if noisy:
        noise = assemble(NOISY_ASM)
        for thread in (2, 3):
            board.thread(thread, noise, data={0: 0xA55A}, group=1)
            programs[thread] = noise
    return board, programs


@cocotb.test()
async def test_complete_use(dut):
    """Both modes at 5 MHz: single and burst reads and writes, the read-only register, the wrap, and the host."""
    for mode in (0, 3):
        board, programs = build(mode)
        if not mode:
            print(f"RESOURCES spi_target: threads=1 line_units=1 luts=16 prog_words={len(programs[0].words)} "
                  f"data_words={target_mod.PAGE_USED + 32} fastest_rate=5MHz", flush=True)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, FASTEST, high=TURN)
            bus.check()
            await delay(GAP)
            await bus.read(WHO_AM_I, 1)
            await bus.read(CTRL_REG1, 1)
            await bus.write(WHO_AM_I, [0xAA])
            await bus.read(WHO_AM_I, 1)
            await bus.write(NEXT | 0x3E, [0x52, 0x97, 0xA1, 0xB2])
            await bus.read(NEXT | 0x3E, 4)
            await bus.read(NEXT | 0x3F, 3)
            await bus.write(NEXT | (WHO_AM_I - 1), [0x12, 0x34, 0x56])
            await bus.read(NEXT | (WHO_AM_I - 1), 3)
            await bus.write(0x15, [1, 2, 3])
            await bus.read(0x15, 2)
            await delay(GAP)
            sensor = target_mod.SpiSensor(None)

            def host(link):
                sensor.link = link
                for address, value in ((0x21, 0x5C), (0x22, 0xC5)):
                    sensor.write_reg(address, value)
                return sensor.transactions()

            assert await chip.host(host) == 11
            bus.registers[0x21], bus.registers[0x22] = 0x5C, 0xC5
            await bus.read(NEXT | 0x21, 2)
            await bus.finish(sensor)
            chip.report.clean()


async def _sweep(dut, points, rounds):
    """Random bursts of writes and reads at each (threads, mode, period, ppm). Returns the faults of the checker."""
    for threads, mode, period, ppm in points:
        board, programs = build(mode, threads)
        async with Chip(dut, PIN_MAP, ppm=ppm) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, period, ppm=-ppm, high=TURN)
            bus.check()
            await delay(GAP)
            pick = bus.random.randrange
            for _ in range(rounds):
                start, more = pick(64), pick(2) * NEXT
                await bus.write(more | start, [pick(256) for _ in range(pick(1, 5))])
                await bus.read(more | (start + pick(2)) % 64, pick(1, 5))
                await bus.read(pick(128), 1)
            await bus.finish(target_mod.SpiSensor(None, threads=threads))
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """5 MHz in thread 0 and 4.31 MHz in the others, in both modes, at any phase and with +-100 ppm on each side.

    What stops it is the way from A1 to the first data bit, 1.5 clocks of SCK: the pins (2 clocks of the chip), up to 4
    until the thread sees the word, 4 instructions, the output, and then the pads. Other threads need one more instruction.
    """
    points = [(threads, mode, period, ppm) for mode in (0, 3) for ppm in (100, -100) for threads, period in
              (((0, 1), FASTEST), (0, FASTEST + 1.7), (1, FASTEST_OTHER), ((3, 2), FASTEST_OTHER + 1.3))]
    await _sweep(dut, points, rounds=12)


@cocotb.test(skip=RTL)
async def test_slower(dut):
    """Every clock down to 50 kHz: between two bytes the thread also looks for changes of the host."""
    periods = (213, 237, 251, 278, 300, 307, 333, 389, 450, 617, 1_000, 3_100)
    await _sweep(dut, [(threads, k % 2 * 3, period, 0) for k, period in enumerate(periods)
                       for threads in ((0, 1),) + (((2, 3),) if period > FASTEST_OTHER else ())], rounds=8)
    await _sweep(dut, [((0, 1), 0, 20_000, 100)], rounds=2)


@cocotb.test(skip=RTL)
async def test_stopped_clock(dut):
    """SCK stops for 30 us before any edge of a read and of a write, and then goes on at full speed."""
    board, programs = build(0)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, FASTEST)
        await delay(GAP)
        wait, left = bus.time.wait, [0]

        def wait_or_stop(ns):
            left[0] -= 1
            return wait(ns + 30_000 * (left[0] == 0))

        bus.time.wait = wait_or_stop
        for edge in range(2, 50):
            left[0] = edge
            await bus.write(NEXT | edge, [edge, 255 - edge])
            left[0] = edge
            await bus.read(NEXT | edge, 2)
        left[0] = 0
        await bus.finish(target_mod.SpiSensor(None))


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Each kind of transfer cut at each bit. The next one starts at once and gives the right byte, at full speed."""
    for mode in (0, 3):
        board, programs = build(mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, FASTEST)
            bus.controller.lead, bus.controller.lag = SHORTEST_LEAD, SHORTEST_LAG
            await delay(GAP)
            values, count = [0x11, 0x22, 0x44], 0
            for command in (0x08, 0x09, NEXT | 0x08, NEXT | 0x09):
                for cut in range(32):
                    for _ in range(2):
                        await bus.transfer([command, *values], cut)
                        for address, value in zip(bus._each(command, (32 - cut) // 8 - 1), values):
                            bus.registers[address] = value
                        await bus.read(WHO_AM_I, 1)
                        await bus.transfer([READ | command, 0, 0, 0], cut)
                        await bus.read(command & 63, 1)
                        count += 2 + 2 * (cut <= 24)
            sensor = target_mod.SpiSensor(None)
            await bus.finish(sensor)
            assert await chip.host(lambda link: target_mod.SpiSensor(link).transactions()) == count


@cocotb.test(skip=RTL)
async def test_host_changes(dut):
    """The host changes one register of a pair while the controller reads it and writes the other one.

    Every byte on the wire is an old or a new one, never a mixture, and no write of the controller is lost."""
    for mine, period, high in ((0x12, 550, SHORTEST_HIGH), (0x13, 800, SHORTEST_HIGH), (0x13, FASTEST, GAP)):
        board, programs = build(3)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, 3, period, high=high)
            await delay(GAP)
            await bus.write(mine, [0x00])

            def host(link):
                sensor = target_mod.SpiSensor(link)
                for k in range(12):
                    sensor.write_reg(mine, 0x00 if k % 2 else 0xFF)
                    assert sensor.read_reg(mine) == (0x00 if k % 2 else 0xFF)

            changes, seen, value = chip.spawn(chip.host(host)), Counter(), 0
            while not changes.done():
                value = (value + 37) % 256
                await bus.write(mine ^ 1, [value])
                seen.update((await bus.transfer([READ | mine, 0, 0, 0, 0]))[1:])
                await bus.read(mine ^ 1, 1)
            await changes
            assert set(seen) == {0x00, 0xFF} and min(seen.values()) > 3, seen
            await bus.finish(target_mod.SpiSensor(None))


@cocotb.test(skip=RTL)
async def test_host_changes_in_slow_read(dut):
    """A change of the host waits for a slow read. The thread serves it while the select rises, and the next read is a fast one."""
    for mode, threads, fastest, slow, count in ((0, (0, 1), FASTEST, 130, 70), (3, (0, 1), FASTEST, 130, 70),
                                                (3, 2, FASTEST_OTHER, 650, 15)):
        board, programs = build(mode, threads)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, fastest)
            await delay(GAP)
            await bus.write(NEXT | 0x10, [0x80, 0xFF])

            def host(link):
                sensor = target_mod.SpiSensor(link, threads=threads)
                for k in range(count):
                    sensor.write_reg(0x22, k)

            changes = chip.spawn(chip.host(host))
            bus.controller.lead, bus.controller.lag = SHORTEST_LEAD, SHORTEST_LAG
            while not changes.done():
                bus.controller.pulse = [bus.random.uniform(slow, 2 * slow)] * 2     # the thread looks at the host after 96 clocks, or 608
                await bus.read(NEXT | 0x10, bus.random.randrange(1, 3))
                bus.controller.pulse = [fastest / 2] * 2
                await bus.read(NEXT | 0x10, 2)
            await changes
            bus.registers[0x22] = count - 1
            await bus.finish(target_mod.SpiSensor(None, threads=threads))


@cocotb.test(skip=RTL)
async def test_short_times(dut):
    """The shortest times around each edge, at all the phases: from the select to SCK and back, and SCK high and low."""
    for mode, lead, lag, low, high in ((0, SHORTEST_LEAD, SHORTEST_LAG, 100, 100), (3, SHORTEST_LEAD, SHORTEST_LAG, 100, 100),
                                       (0, TURN_ON, 50, 200 - SHORTEST_SCK, SHORTEST_SCK),
                                       (3, TURN_ON, 50, 200 - SHORTEST_SCK, SHORTEST_SCK),
                                       (3, TURN_ON, 50, SHORTEST_LOW, 200 - SHORTEST_LOW)):
        board, programs = build(mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, FASTEST)
            bus.controller.lead, bus.controller.lag, bus.controller.pulse = lead, lag, [low, high]
            used = chip.wire(target_mod.DEFAULT_PINS["miso"]).used
            timing = replace(LIS3DH, lead=5, lag=20, output=low - AROUND)
            if lead == TURN_ON:
                bus.controller.idle = bus.high = TURN
                chip.spawn(Checker(bus.pins, chip.report, bus.fmt, timing, so_driven=used).run())
            await delay(GAP)
            for k in range(60):
                value = bus.random.randrange(256)
                await bus.write(NEXT | 0x10 + k % 2, [value, value ^ 0xFF])
                await bus.read(NEXT | 0x10 + k % 2, 2)
            await bus.finish(target_mod.SpiSensor(None))
            chip.report.clean()


@cocotb.test()
async def test_shortest_together(dut):
    """Mode 0, all the shortest times at once: the next clock comes 78 ns after the last bit of a write, for the next
    select or for another device. The host still reads the byte of the write in each register."""
    for threads, period in (((0, 1), FASTEST), ((3, 2), FASTEST_OTHER)):
        board, programs = build(0, threads)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, 0, period)
            bus.controller.lead, bus.controller.lag = SHORTEST_LEAD, SHORTEST_LAG
            bus.controller.pulse = [period - SHORTEST_SCK, SHORTEST_SCK]
            await delay(GAP)
            for address in range(0, 64, 5 if RTL else 1):
                await bus.write(address, [bus.random.randrange(1, 256)])
                if address % 3:
                    await bus.read(address, 1)
                else:
                    for _ in range(8):
                        await delay(SHORTEST_HIGH)
                        bus.pins[1].drive(1)
                        await delay(SHORTEST_HIGH)
                        bus.pins[1].drive(0)
            await bus.finish(target_mod.SpiSensor(None, threads=threads))


@cocotb.test()
async def test_restart(dut):
    """RUN 0 in a read, and RUN 1 in the same read or after it. The next select gives the right byte, no register changes,
    and the count begins again."""
    for threads, mode in (((0, 1), 3), ((3, 2), 0)):
        board, programs = build(mode, threads)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, 1_000)
            await delay(GAP)
            await bus.write(NEXT | 0x10, [0x5A, 0xC3])
            for start_in_it in (True, False):
                for at in range(0, 16_000, 5_300 if RTL else 700):
                    # To a program that takes them for a command, these bytes write register 3Ch
                    read = chip.spawn(bus.transfer([READ | NEXT] + [0x3C, 0xE4] * (20 if start_in_it else 8)))
                    await delay(at)
                    await chip.stop(threads[0])
                    if not start_in_it:
                        await read
                    await chip.start(threads[0])
                    assert read.done() != start_in_it, at
                    await (read if start_in_it else delay(SETTLE))
                    await bus.read(0x10, 1)
                    await bus.read(0x11, 1)
                    await delay(GAP)
                    count = await chip.host(lambda link: target_mod.SpiSensor(link, threads=threads).transactions())
                    assert count == 2, (start_in_it, at, count)
            await chip.write(0, ERR2, 0x3F)     # the line unit received words that nobody took
            await bus.finish(target_mod.SpiSensor(None, threads=threads))


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """The same edges on MISO with other threads that take the bus in each clock and a host that reads."""
    async def capture(noisy):
        board, programs = build(3, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            pins = [chip.wire(target_mod.DEFAULT_PINS[name], None if name == "miso" else 0) for name in ORDER]
            controller = Controller(pins, Timebase(), Format(mode=3, width=8), period=FASTEST, lead=50, lag=50, idle=200)

            async def record():
                while True:
                    await pins[3].change()
                    edges.append((get_sim_time("ps"), pins[3].read()))

            async def host_reads():
                for _ in range(15):
                    await chip.read(0, 0x200)

            chip.spawn(record())
            reads = chip.spawn(host_reads()) if noisy else None
            await delay(200)
            got = await controller.transfer([READ | NEXT | WHO_AM_I, 0x00, 0x00])
            if reads:
                await reads
            await delay(200)
            assert got == [0x00, 0x33, 0x00], got
        return [(at - edges[0][0], level) for at, level in edges]

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"MISO moved:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant: thread 0 takes the way of the other threads, with one instruction more. MISO comes too late."""
    board, programs = build(0, defines={"ANY_PAGE": 1})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, FASTEST, high=TURN)
        bus.check()
        await delay(GAP)
        await bus.write(WHO_AM_I - 1, [0xFF])
        for _ in range(60):             # one phase in fourteen is late
            await bus.transfer([READ | (WHO_AM_I - 1), 0])
        await delay(GAP)
        assert any(v.rule == "SO-V" for v in chip.report.violations), chip.report.violations


@cocotb.test()
async def test_negative_order(dut):
    """The odd register first in each pair of bits: the controller reads the partner of each register, and sees it."""
    lane = target_mod._lane
    target_mod._lane = lambda register, value: lane(register ^ 1, value)
    try:
        board, programs = build(0)
    finally:
        target_mod._lane = lane
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, FASTEST)
        await delay(GAP)
        got = [(await bus.transfer([READ | a, 0]))[1] for a in (WHO_AM_I, WHO_AM_I ^ 1, CTRL_REG1, CTRL_REG1 ^ 1)]
        assert got == [0x00, 0x33, 0x00, 0x07], got
