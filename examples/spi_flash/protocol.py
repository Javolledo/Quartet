"""Tests of the SPI boot flash against a controller, a checker, and a copy of what the memory should have."""
import os
import random
from collections import Counter, deque
from dataclasses import replace

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import Timebase, delay
from devices.spi.device import Checker, Controller, Format, Timing
from quartet.asm import assemble
from quartet.board import Board

import spi_flash as flash_mod

RTL = os.getenv("CHIP") == "rtl"
ORDER = ("cs", "sck", "mosi", "miso")
PIN_MAP = {flash_mod.DEFAULT_PINS[name]: k for k, name in enumerate(ORDER)}
SLOT = 4000 / 60                    # ns between two instructions of a thread

# What the wires and the other side need from half a clock: 15.5 ns of an output pad, 6.5 of an input pad, 5 of set-up.
AROUND = 15.5 + 6.5 + 5
ID, STATUS, ENABLE, DISABLE, READ, FAST_READ, PROGRAM, ERASE = 0x9F, 0x05, 0x06, 0x04, 0x03, 0x0B, 0x02, 0x20
FASTEST = {READ: 200, STATUS: 190, ID: 190, ENABLE: 190, DISABLE: 190, FAST_READ: 170, PROGRAM: 170, ERASE: 200}  # ns of a clock
FASTEST_OTHER = 270                 # 03h in another thread, or with less than 512 bytes
SHORTEST_HIGH = 50                  # ns of select high
SHORTEST_EDGE = 5                   # ns from the select to SCK, and back
SHORTEST_SCK, SHORTEST_LOW = 18, 80 # ns of SCK high, and of SCK low, which has to be long enough for MISO
TURN = 60                           # the same, and from select to SCK, when the checker looks: MISO turns on and off in 50 ns
JEDEC = [0xEF, 0x40, 0x17]
BUSY, ENABLED = 1, 2

# The limits of the checker that do not depend on the rate
TIMING = Timing(cycle=100, lead=5, lag=20, idle=50, setup=2, hold=3, output=50, earliest=5, disable=51)

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


class Late:
    """MISO as the controller sees it: after the pads and its own set-up time."""

    def __init__(self, chip, pin):
        self.pin, self.changes = pin, deque([(0, 1)], maxlen=40)
        chip.spawn(self.run())

    async def run(self):
        while True:
            self.changes.append((get_sim_time("ns"), self.pin.read()))
            await self.pin.change()

    def read(self):
        then = get_sim_time("ns") - AROUND
        return next(level for at, level in reversed(self.changes) if at <= then)


class Bus:
    """The flash in a chip, a controller, and a copy of the memory as it should be."""

    def __init__(self, chip, mode, image, size=1024, *, period=None, high=SHORTEST_HIGH, ppm=0, seed=1):
        self.chip, self.random, self.period, self.high = chip, random.Random(seed), period, high
        self.pins = [chip.wire(flash_mod.DEFAULT_PINS[name], None if name == "miso" else 0) for name in ORDER]
        self.time, self.fmt = Timebase(ppm=ppm, jitter_ns=0.3), Format(mode=mode, width=8)
        seen = [*self.pins[:3], Late(chip, self.pins[3])]
        self.controller = Controller(seen, self.time, self.fmt, lead=TURN if high == TURN else 50, lag=50, idle=high)
        self.memory = bytearray(image).ljust(size, b"\xFF")
        self.reads, self.enabled, self.sck = [], False, (0, 0)

    def check(self, period):
        """The times of MISO around the edges, if all the commands have this period or a shorter one."""
        used = self.chip.wire(flash_mod.DEFAULT_PINS["miso"]).used
        timing = replace(TIMING, output=period / 2 - AROUND)
        self.chip.spawn(Checker(self.pins, self.chip.report, self.fmt, timing, so_driven=used).run())

    async def transfer(self, words, cut=0, high=None):
        """The select stays high for `high` and up to one turn of the threads more, so the phase is another one each time."""
        period = self.period or FASTEST.get(words[0], 200)
        low, up = self.sck                  # 0: what is left of the period, or half of it
        low = low or (period - up if up else period / 2)
        self.controller.pulse = [low, period - low]
        self.controller.idle = (high or self.high) + self.random.random() * SLOT
        return await self.controller.transfer(words, cut)

    async def read(self, address, count, command=READ):
        head = [command, address >> 16, address >> 8 & 0xFF, address & 0xFF] + [0xFF] * (command == FAST_READ)
        got = (await self.transfer(head + [0] * count))[len(head):]
        want = [self.memory[(address + k) % len(self.memory)] for k in range(count)]
        assert got == want, f"{command:02x}h at 0x{address:x}, {self.period} ns, mode {self.fmt.mode}: {got}, not {want}"
        self.reads.append(address)

    async def identify(self):
        assert (await self.transfer([ID, 0, 0, 0]))[1:] == JEDEC

    async def status(self, count=1):
        return (await self.transfer([STATUS] + [0] * count))[1:]

    async def enable(self, on=True):
        await self.transfer([ENABLE if on else DISABLE])
        self.enabled = on

    async def ready(self):
        """Polls as a boot loader does. BUSY has to be there the first time."""
        got = await self.status()
        assert got == [BUSY], got
        for _ in range(2000):
            got = await self.status()
            if not got[0] & BUSY:
                break
        assert got == [0], got
        self.enabled = False

    async def program(self, address, data):
        await self.enable()
        await self.transfer([PROGRAM, address >> 16, address >> 8 & 0xFF, address & 0xFF, *data])
        page = min(256, len(self.memory))
        for k, byte in enumerate(data):
            self.memory[(address - address % page + (address + k) % page) % len(self.memory)] &= byte
        await self.ready()

    async def erase(self, address):
        await self.enable()
        await self.transfer([ERASE, address >> 16, address >> 8 & 0xFF, address & 0xFF])
        if address < 4096:
            self.memory[:] = b"\xFF" * len(self.memory)
        await self.ready()

    async def finish(self, thread=0):
        """The memory and the log as the host sees them, and the error flags."""
        await delay(3_000)

        def look(link):
            flash = flash_mod.SpiFlash(link, thread=thread)
            flash.check_errors()
            return flash.read_bytes(0, flash.size_bytes), flash.read_log()

        memory, (count, recent) = await self.chip.host(look)
        assert memory == self.memory, [(k, a, b) for k, (a, b) in enumerate(zip(memory, self.memory)) if a != b][:5]
        assert count == len(self.reads) and recent == self.reads[-15:], (count, recent, self.reads[-15:])


def picture(size, seed=1):
    return random.Random(seed).randbytes(size)


def build(image=b"", mode=0, *, words=None, thread=0, busy_clocks=60, defines=None, noisy=False):
    board = Board()
    programs = {thread: flash_mod.add(board, threads=thread, mode=mode, image=image, image_words=words,
                                      busy_clocks=busy_clocks, defines=defines)}
    if noisy:                       # the program of the flash also takes the program page of thread 1
        noise = assemble(NOISY_ASM)
        for other in (2, 3):
            board.thread(other, noise, data={0: 0xA55A}, group=1)
            programs[other] = noise
    return board, programs


@cocotb.test()
async def test_complete_use(dut):
    """A boot at full speed, the host that changes the image, and then erase and program with polls of BUSY."""
    image = picture(1024)
    board, programs = build(image, busy_clocks=300)
    print(f"RESOURCES spi_flash: threads=1 line_units=1 luts=15 prog_words={len(programs[0].words)} "
          f"data_words={flash_mod.IMAGE + 512 + flash_mod.LOG_WORDS} image_bytes=1024 "
          f"fastest_rate=5.0MHz(03h)/5.3MHz(05h/9Fh)/5.9MHz(0Bh/02h)", flush=True)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, image, high=TURN)
        bus.check(FASTEST[READ])    # the longest way to MISO is the one of 03h
        await delay(500)
        await bus.identify()
        assert await bus.status() == [0]
        await bus.read(0, 64)
        await bus.read(64, 64 if RTL else 960, FAST_READ)
        for address in (1020, 0x1001, 0x8000):      # the image repeats itself
            await bus.read(address, 8, FAST_READ)
            await bus.read(address + 1, 8)

        def host(link):
            flash = flash_mod.SpiFlash(link)
            flash.write_bytes(301, b"\x5A\xA5\x3C")
            return flash.read_bytes(300, 5)

        bus.memory[301:304] = b"\x5A\xA5\x3C"
        assert await chip.host(host) == bus.memory[300:305]
        await bus.read(300, 5)

        await bus.erase(0x07F000)                   # another sector: nothing happens
        await bus.read(0, 4)
        await bus.transfer([PROGRAM, 0, 0, 0, 0, 0])    # without 06h
        await bus.read(0, 4)
        await bus.enable()
        assert await bus.status(2) == [ENABLED] * 2
        if not RTL:                                 # 512 words, two or three in each poll
            await bus.erase(0x000123)
            await bus.read(1000, 30, FAST_READ)
        await bus.program(0x10, bytes(0xE0 ^ k for k in range(32)))
        await bus.program(0x11, [0x0F, 0xF0])       # bits only go to 0
        await bus.program(0x1FD, [1, 2, 3, 4, 5])   # the address stays in its page of 256 bytes
        await bus.read(0x0C, 40)
        await bus.read(0x1FC, 4, FAST_READ)
        await bus.read(0x100, 4, FAST_READ)
        await bus.finish()
        assert await chip.host(lambda link: flash_mod.SpiFlash(link).write_count()) == 4 + (not RTL)
        chip.report.clean()


async def _sweep(dut, points, rounds):
    """Random commands at each (thread, image_words, mode, period, ppm). Period None: each command at its own limit."""
    for k, (thread, words, mode, period, ppm) in enumerate(points):
        image = picture(2 * words, k)
        board, programs = build(image, mode, words=words, thread=thread)
        async with Chip(dut, PIN_MAP, ppm=ppm) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, image, 2 * words, period=period, ppm=-ppm, seed=k, high=TURN)
            bus.check(period or FASTEST[READ])
            await delay(500)
            pick = bus.random.randrange
            for _ in range(rounds):
                near = pick(2 * words - 3, 2 * words + 3)       # the end of the image
                await bus.read(pick(1 << 24), pick(1, 5))
                await bus.read(near, pick(1, 7), FAST_READ)
                await bus.identify()
                await bus.read(near, pick(1, 7))
                await bus.enable(pick(2))
                count = pick(1, 4)
                assert await bus.status(count) == [ENABLED * bus.enabled] * count
                await bus.program(pick(1 << 24), [pick(256) for _ in range(pick(1, 6))])
                await bus.read(pick(2 * words), 3, FAST_READ)
            await bus.finish(thread)
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """Each command at its highest rate, in both modes, at any phase and with +-100 ppm on each side.

    What stops 03h is the way from A1 to the first data bit, 1.5 clocks of SCK: the pins (2 clocks of the chip), up to 4
    until the thread sees the word, 3 instructions, the output, and then the pads. 05h and 9Fh have 2.5 clocks for 6
    instructions. 0Bh has the dummy byte, and its limit is the 19 instructions from A0 to the first byte."""
    points = [(0, 512, mode, period, ppm) for mode in (0, 3) for ppm in (100, -100) for period in (None, 200, 201.7)]
    await _sweep(dut, points, rounds=8)


@cocotb.test(skip=RTL)
async def test_other_threads(dut):
    """In another thread, or with a small image, 03h needs a sum: 3.7 MHz."""
    points = [(0, 16), (0, 64), (0, 128), (1, 16), (1, 512), (2, 32), (2, 256), (2, 128)]
    await _sweep(dut, [(*point, k % 2 * 3, FASTEST_OTHER + k, 0) for k, point in enumerate(points)], rounds=8)


@cocotb.test(skip=RTL)
async def test_slower(dut):
    """Every clock down to 50 kHz."""
    periods = (213, 237, 251, 278, 307, 333, 389, 450, 617, 1_000, 3_100)
    await _sweep(dut, [(0, 256, k % 2 * 3, period, 0) for k, period in enumerate(periods)], rounds=6)
    await _sweep(dut, [(0, 512, 0, 20_000, 100)], rounds=1)


@cocotb.test(skip=RTL)
async def test_stopped_clock(dut):
    """SCK stops for 30 us before any edge of a read and of a program, and then goes on at full speed."""
    image = picture(1024)
    board, programs = build(image)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, image)
        await delay(500)
        wait, left = bus.time.wait, [0]

        def wait_or_stop(ns):
            left[0] -= 1
            return wait(ns + 30_000 * (left[0] == 0))

        bus.time.wait = wait_or_stop
        for edge in range(2, 98):
            left[0] = edge
            await bus.read(edge, 2, (READ, FAST_READ)[edge % 2])
            if edge % 3 == 0:
                await bus.enable()
                left[0] = edge
                await bus.transfer([PROGRAM, 0, 1, edge, 0x0F, 0xF0])
                bus.memory[256 + edge] &= 0x0F
                bus.memory[257 + edge] &= 0xF0
                left[0] = 0
                await bus.ready()
        left[0] = 0
        await bus.finish()


async def _cuts(dut, mode, commands):
    """Each command cut at each bit. The next one starts at once and gives the right answer, at full speed."""
    image = picture(1024)
    board, programs = build(image, mode)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, mode, image, period=200)
        bus.controller.lead = bus.controller.lag = SHORTEST_EDGE
        await delay(500)
        for words in commands:
            for bits in range(1, 8 * len(words) + 1):
                write = words[0] in (PROGRAM, ERASE)
                done = write and bits >= (40 if words[0] == PROGRAM else 32)
                for probe in range(1 if done else 4):
                    if write:
                        await bus.enable()
                    await bus.transfer(words, 8 * len(words) - bits, high=300)      # the phase of the cut is another one each time
                    if done:
                        if words[0] == PROGRAM:
                            for k, byte in enumerate(words[4:bits // 8]):
                                bus.memory[words[2] * 256 + words[3] + k] &= byte
                        await bus.ready()
                    elif probe == 0:
                        await bus.read(bits, 2)
                    elif probe == 1:
                        await bus.read(bits + 1, 2, FAST_READ)
                    elif probe == 2:
                        await bus.identify()
                    else:
                        on = write or words[0] == ENABLE and bits == 8
                        assert await bus.status() == [ENABLED * on], (words, bits)
                    await bus.enable(False)
        await delay(3_000)

        def look(link):
            flash = flash_mod.SpiFlash(link)
            flash.check_errors()
            return flash.read_bytes(0, 1024)

        assert await chip.host(look) == bus.memory


CUT_READS = [[READ, 0, 1, 0x35, 0, 0], [FAST_READ, 0, 1, 0x34, 0xFF, 0, 0], [STATUS, 0, 0], [ID, 0, 0]]
CUT_WRITES = [[PROGRAM, 0, 1, 0x80, 0x0F, 0xF0, 0x55], [ERASE, 7, 0xF0, 0], [ENABLE], [0xAA, 0x55, 0x33]]


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    await _cuts(dut, 0, CUT_READS)


@cocotb.test(skip=RTL)
async def test_bad_neighbour_mode_3(dut):
    await _cuts(dut, 3, CUT_READS)


@cocotb.test(skip=RTL)
async def test_bad_neighbour_writes(dut):
    await _cuts(dut, 0, CUT_WRITES)


@cocotb.test(skip=RTL)
async def test_bad_neighbour_writes_mode_3(dut):
    await _cuts(dut, 3, CUT_WRITES)


@cocotb.test(skip=RTL)
async def test_bad_neighbour_many(dut):
    """Most of the commands are cut, so there are short selects one after another. The complete ones are right."""
    image = picture(1024)
    for mode in (0, 3):
        board, programs = build(image, mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, image, period=200, seed=mode)
            await delay(500)
            pick = bus.random.randrange
            for _ in range(700):
                bus.controller.lead, bus.controller.lag = (bus.random.choice((SHORTEST_EDGE, 50)) for _ in range(2))
                command = bus.random.choice((READ, FAST_READ, STATUS, ID, ENABLE, DISABLE))
                if pick(10) < 7:
                    await bus.transfer([command, 0, pick(4), pick(256), 0, 0], 48 - pick(1, 8 if command in (ENABLE, DISABLE) else 48))
                elif command in (READ, FAST_READ):
                    await bus.read(pick(1024), pick(1, 4), command)
                elif command in (ENABLE, DISABLE):
                    await bus.enable(command == ENABLE)
                elif command == ID:
                    await bus.identify()
                else:
                    assert await bus.status() == [ENABLED * bus.enabled]


@cocotb.test(skip=RTL)
async def test_short_times(dut):
    """The shortest times around each edge, at all the phases: from the select to SCK and back, and SCK high and low.

    In mode 3 the last edge of SCK and the select can come in the same clock of the chip."""
    image = picture(1024)
    for mode, lead, lag, low, high in ((0, SHORTEST_EDGE, SHORTEST_EDGE, 0, 0), (3, SHORTEST_EDGE, SHORTEST_EDGE, 0, 0),
                                       (0, TURN, 50, 0, SHORTEST_SCK), (3, TURN, 50, 0, SHORTEST_SCK),
                                       (3, TURN, 50, SHORTEST_LOW, 0)):
        board, programs = build(image, mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, image, high=SHORTEST_HIGH if lead == SHORTEST_EDGE else TURN)
            bus.controller.lead, bus.controller.lag, bus.sck = lead, lag, (low, high)
            if lead == TURN:
                bus.check(2 * (low or FASTEST[READ] - high))
            await delay(500)
            pick = bus.random.randrange
            for k in range(30):
                address = pick(1024)
                await bus.read(address, 2)
                await bus.read(address + 1, 2, FAST_READ)
                await bus.identify()
                await bus.enable(k % 3 > 0)
                assert await bus.status() == [ENABLED * bus.enabled]
                await bus.program(address, [pick(256) for _ in range(pick(1, 4))])
                await bus.read(address, 3)
            for address in (0x1000, 0):
                await bus.erase(address)
                await bus.read(pick(1024), 3, FAST_READ)
            await bus.finish()
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_first_status(dut):
    """05h right after a write sees BUSY, with the shortest times around the select, for every command and place."""
    image = bytes(1024)
    for mode in (0, 3):
        board, programs = build(image, mode, busy_clocks=150)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, image)
            bus.controller.lead = bus.controller.lag = SHORTEST_EDGE
            await delay(500)
            for k in range(160):
                await bus.enable()
                await bus.transfer([PROGRAM, 0, 0, k % 2, *bytes(1 + k // 2 % 3)] if k % 4 else [ERASE, 0, 0x10, 0])
                assert await bus.status() == [BUSY], (mode, k)
                await delay(2_500)


@cocotb.test(skip=RTL)
async def test_one_byte_more(dut):
    """06h, 04h and 20h count only if the select rises right after their last byte."""
    image = picture(1024)
    for mode, period in ((0, None), (3, None), (0, 1_000)):
        board, programs = build(image, mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, mode, image, period=period)
            await delay(500)
            for k in range(40):
                more = bytes(1 + k % 3)
                await bus.transfer([ENABLE, *more])
                assert await bus.status() == [0]
                await bus.enable()
                await bus.transfer([DISABLE, *more])
                await bus.transfer([ERASE, 0, 0, 0, *more])
                assert await bus.status() == [ENABLED]
                await bus.read(k, 2, (READ, FAST_READ)[k % 2])
                await bus.enable(False)
            await bus.finish()


@cocotb.test(skip=RTL)
async def test_host_changes(dut):
    """The host changes one byte while the controller reads it and its partner. No byte on the wire is a mixture."""
    image = picture(1024)
    for mine, command in ((0x12, READ), (0x13, READ), (0x12, FAST_READ), (0x13, FAST_READ)):
        board, programs = build(image)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            bus = Bus(chip, 0, image)
            await delay(500)

            def host(link):
                flash = flash_mod.SpiFlash(link)
                for k in range(8):
                    flash.write_bytes(mine, [0x00 if k % 2 else 0xFF])

            changes, seen = chip.spawn(chip.host(host)), Counter()
            head = [command, 0, 0, 0x10] + [0] * (command == FAST_READ)
            while not changes.done():
                got = (await bus.transfer(head + [0] * 6))[len(head):]
                seen[got.pop(mine - 0x10)] += 1
                want = list(image[0x10:0x16])
                want.pop(mine - 0x10)
                assert got == want, (got, want)
            await changes
            assert set(seen) - {image[mine]} == {0x00, 0xFF}, seen


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """The same edges on MISO with other threads that take the bus in each clock and a host that reads."""
    image = picture(256)

    async def capture(noisy):
        board, programs = build(image, words=128, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            pins = [chip.wire(flash_mod.DEFAULT_PINS[name], None if name == "miso" else 0) for name in ORDER]
            controller = Controller(pins, Timebase(), Format(mode=0, width=8), period=FASTEST[FAST_READ], lead=50, lag=50, idle=200)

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
            while chip.clock % 4:   # both times at the same turn of the threads
                await delay(1000 / 60)
            got = await controller.transfer([FAST_READ, 0, 0, 0, 0] + [0] * 16)
            if reads:
                await reads
            await delay(200)
            assert bytes(got[5:]) == image[:16]
        return [(at - edges[0][0], level) for at, level in edges]

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"MISO moved:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test(skip=RTL)
async def test_settings(dut):
    """Images and threads that do not fit are refused."""
    def other_thread():
        board = Board()
        board.thread(1, assemble(NOISY_ASM), group=0)
        return board

    for board, settings in ((Board(), {"image": bytes(65), "image_words": 32}), (other_thread(), {"image_words": 512}),
                            (Board(), {"image_words": 48}), (Board(), {"threads": 3, "image_words": 16}),
                            (Board(), {"mode": 1}), (Board(), {"busy_clocks": 40_000})):
        try:
            flash_mod.add(board, **settings)
        except ValueError:
            continue
        raise AssertionError(f"{settings} was accepted")


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant: thread 0 takes the way of the other threads, with a sum. The first bit of 03h comes too late."""
    image = b"\x80\xFF" * 32
    board, programs = build(image, defines={"FAST": 0})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, image, high=TURN)
        bus.check(FASTEST[READ])
        await delay(500)
        for _ in range(20):
            await bus.transfer([READ, 0, 0, 0, 0])
        await delay(500)
        assert any(v.rule == "SO-V" for v in chip.report.violations), chip.report.violations


@cocotb.test()
async def test_negative_order(dut):
    """The odd byte first in each pair of bits: the controller reads the partner of each byte, and sees it."""
    pair, image = flash_mod.pair, bytes(range(0x30, 0x40))
    flash_mod.pair = lambda even, odd: pair(odd, even)
    try:
        board, programs = build(image)
    finally:
        flash_mod.pair = pair
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        bus = Bus(chip, 0, image)
        await delay(500)
        for command in (READ, FAST_READ):
            head = [command, 0, 0, 2] + [0] * (command == FAST_READ)
            got = (await bus.transfer(head + [0] * 4))[len(head):]
            assert got == [0x33, 0x32, 0x35, 0x34], got
