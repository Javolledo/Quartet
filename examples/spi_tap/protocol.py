"""Verification tests for the tap between an SPI controller and its flash (examples/spi_tap)."""
from contextlib import asynccontextmanager
from dataclasses import replace
import os
import random
from types import SimpleNamespace

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board
from devices.spi.device import Checker, Controller, Flash, Format, W25Q64

import spi_tap as tap

RTL = os.getenv("CHIP") == "rtl"
SEED = int(os.getenv("QUARTET_SEED", "1"))
PINS = tap.DEFAULT_PINS
PIN_MAP = {"ui5": 0, "ui3": 1, "ui4": 2, "ui6": 3, "uio0": 4, "uo4": 5}
CLOCK = 1000 / 60                       # ns
FAST = 240                              # ns per bit: the fastest clock for a table with changes, 4.2 MHz

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def controller_side(period):
    """What the controller sees: the flash plus the chip. The first new byte of a read may use all of the half period."""
    return replace(W25Q64, output=period / 2, earliest=1.5, disable=3 * CLOCK + 8, idle=500)


@asynccontextmanager
async def wired(dut, *, period=300, mode=0, pages=2, ppm=0, controller_ppm=0, cut=True, noisy=False, table=None, seed=0,
                flash_delay=6, attached=True, idle=1500):
    """Controller, tap and flash. cut=False: the MISO of the flash goes straight to the controller."""
    board = Board()
    sources = tap.add(board, pages=pages)
    if noisy:
        for t in (2, 3):
            sources[t] = assemble(NOISY_ASM)
            board.thread(t, sources[t], data={i: 0xA55A for i in range(64)}, group=1)
    r = random.Random(1000 * SEED + seed)
    async with Chip(dut, PIN_MAP, ppm=ppm) as chip:
        chip.pull(PINS["cs"])
        bus = [PINS[n] for n in ("cs", "sck", "mosi")]
        to_controller, to_flash = PINS["miso_out" if cut else "miso_in"], PINS["miso_in"]
        near = [*(chip.wire(n, 1) for n in bus), chip.wire(to_controller)]
        far = [*(chip.wire(n) for n in bus), chip.wire(to_flash, 2)]
        fmt = Format(mode)
        controller = Controller(near, Timebase(ppm=controller_ppm), fmt, period=period, lead=period / 2, lag=period / 2, idle=idle)
        await delay(100)
        await chip.load(board, sources)
        flash = Flash(far, Timebase(), fmt=fmt, delay=flash_delay, disable=3, program_ns=20_000)
        for i in range(0x1000):
            flash.mem[i] = r.randrange(256)
        near_checker = Checker(near, chip.report, fmt, controller_side(period) if cut else W25Q64)
        far_checker = Checker(far, chip.report, fmt, W25Q64)
        if attached:
            chip.spawn(flash.run())
        chip.spawn(near_checker.run())
        chip.spawn(far_checker.run())
        host = await chip.host(lambda link: tap.Tap(link, pages=pages))

        async def read(address, count, opcode=tap.READ):
            controller.idle = idle + r.random() * CLOCK         # any phase between the two clocks
            dummy = [0xFF] * (opcode == tap.FAST_READ)
            got = await controller.transfer([opcode, *address.to_bytes(3, "big"), *dummy] + [0] * count)
            return bytes(got[4 + len(dummy):])

        def seen(address, count):
            """The bytes that the controller has to get."""
            new = {a + i: b for a, data in table_now[0] for i, b in enumerate(data)}
            return bytes(new.get(a % (1 << 23), flash.mem[a % (1 << 23)]) for a in range(address, address + count))

        table_now = [[]]

        async def patch(ranges):
            await chip.host(lambda _: host.patch(ranges))
            table_now[0] = ranges

        if table:
            await patch(table)
        await delay(500)
        yield SimpleNamespace(chip=chip, controller=controller, flash=flash, near=near_checker, far=far_checker, host=host,
                              read=read, seen=seen, patch=patch, after=60_000, random=r, period=period, sources=sources)


def eight_ranges(r, start=0x100, step=40):
    return [(start + step * k, bytes(r.randrange(256) for _ in range(3 + k))) for k in range(8)]


@cocotb.test()
async def test_complete_use(dut):
    """Transparent with an empty table. Then eight ranges, the log and the trigger. The flash keeps its bytes."""
    async with wired(dut, period=FAST, pages=4) as w:
        assert await w.controller.transfer([0x9F, 0, 0, 0]) == [0xFF, 0xEF, 0x40, 0x17]
        assert await w.controller.transfer([5, 0]) == [0xFF, 0]
        await w.controller.transfer([6])
        assert await w.controller.transfer([5, 0]) == [0xFF, 2]
        w.flash.mem[0x800:0x810] = b"\xff" * 16
        await w.controller.transfer([2, 0, 8, 0, *range(0x30, 0x40)])
        assert (await w.controller.transfer([5, 0]))[1] & 1
        await delay(20_000)
        assert await w.controller.transfer([5, 0]) == [0xFF, 0]
        assert await w.read(0x7FE, 20) == w.flash.mem[0x7FE:0x812] and w.flash.mem[0x800:0x810] == bytes(range(0x30, 0x40))
        w.chip.report.clean()

        await w.chip.host(lambda _: w.host.log())
        before = bytes(w.flash.mem)
        ranges = eight_ranges(w.random)
        await w.patch(ranges)
        start = w.chip.clock
        got = await w.read(0x0F0, 64)               # crosses the first range and the second one
        assert got == w.seen(0x0F0, 64) != before[0x0F0:0x130], got.hex()
        for a, count in ((0x100, 3), (0x101, 1), (0x1F0, 45), (0x7FFFF0, 0x130)) if not RTL else ((0x101, 2),):
            assert await w.read(a, count) == w.seen(a, count), hex(a)
        await delay(1000)
        entries, lost = await w.chip.host(lambda _: w.host.log())
        expected = [(3, 0x0F0, 64)] + ([(3, 0x101, 2)] if RTL else [(3, 0x100, 3), (3, 0x101, 1), (3, 0x1F0, 45), (3, 0x7FFFF0, 0x130)])
        assert [e[1:] for e in entries] == expected and not lost, entries
        assert [e.time for e in entries] == sorted(e.time for e in entries) and entries[0].time > start
        assert bytes(w.flash.mem) == before and not w.flash.wel
        assert [[b for b, _ in t] for t in w.near.transactions] == [[b for b, _ in t] for t in w.far.transactions]
        await w.chip.host(lambda _: w.host.check())
        w.chip.report.clean()
        words = [len(w.sources[t].words) for t in (0, 1)]
        print(f"RESOURCES spi_tap: threads=2 line_units=1 luts=16 prog_words={sum(words)} data_words=512 (1024 for eight ranges) "
              f"fastest_rate={1000 / FAST:.1f}MHz (transparent {1000 / 114:.1f}MHz)", flush=True)


async def wrong_reads(w, reads, spread=0x180):
    """Random reads over the ranges. How many came back wrong."""
    wrong = 0
    for _ in range(reads):
        a, count = 0xE0 + w.random.randrange(spread), w.random.randrange(1, 12)
        wrong += await w.read(a, count) != w.seen(a, count)
    return wrong


async def measure(chip, delays):
    """ns from each edge of MISO at the flash side to the same edge at the controller side."""
    before, after = chip.wire(PINS["miso_in"]), chip.wire(PINS["miso_out"])
    select = chip.wire(PINS["cs"])
    while True:
        await before.change()
        start, level = get_sim_time("ps"), before.read()
        if after.read() != level and not select.read():
            await after.change()
            if after.read() == level and not select.read():
                delays.append((get_sim_time("ps") - start) / 1000)


@cocotb.test(skip=RTL)
async def test_limits_transparent(dut):
    """The same controller and flash with the chip and without it: what the way through the chip costs."""
    fastest, delays = {}, []
    for cut, periods in ((True, (120, 114, 100, 90)), (False, (40, 20, 12, 8))):
        for period in periods:
            async with wired(dut, period=period, cut=cut, seed=period) as w:
                task = cocotb.start_soon(measure(w.chip, delays)) if period == 120 else None
                if await wrong_reads(w, 40) == 0:
                    fastest[cut] = period
                if task:
                    task.cancel()
    assert 33 < min(delays) and max(delays) < 50.1, (min(delays), max(delays))
    assert fastest == {True: 114, False: 20}, fastest


@cocotb.test(skip=RTL)
async def test_limits_patched(dut):
    """Fastest clock with changes, at the ends of the tolerances, in modes 0 and 3. What stops it: the first byte of a read."""
    ranges = eight_ranges(random.Random(SEED))
    for ppm, controller_ppm, mode in ((100, -500, 0), (-100, 500, 3)):
        async with wired(dut, period=FAST, mode=mode, pages=4, ppm=ppm, controller_ppm=controller_ppm, table=ranges, seed=mode) as w:
            assert await wrong_reads(w, 60) == 0
            await w.chip.host(lambda _: w.host.check())
            w.chip.report.clean()
    async with wired(dut, period=200, pages=4, table=ranges) as w:
        first = wrong = 0
        for _ in range(20):
            wrong += await w.read(0x100, 1) != w.seen(0x100, 1)
            first += await w.read(0x0E8, 4) != w.seen(0x0E8, 4)
        assert wrong and not first, "the first byte is what fails"


@cocotb.test(skip=RTL)
async def test_limits_slow(dut):
    """A controller at 50 kHz. Nothing in the chip has a time limit."""
    async with wired(dut, period=20_000, table=[(0x100, b"\x5A\xC3")]) as w:
        assert await w.read(0x0FF, 4) == w.seen(0x0FF, 4)
        await w.chip.host(lambda _: w.host.check())
        w.chip.report.clean()


async def pulse_clocks(w, address, bit, start, count):
    """Read and measure on the pins: clocks from the edge of the chip that sees this bit to the pulse, and its width. None: no pulse."""
    w.chip.trigger_edges.clear()
    edges, cs, sck = [], w.chip.wire(PINS["cs"]), w.chip.wire(PINS["sck"])

    async def rises():
        while True:
            await sck.rising()
            edges.append(w.chip.clock + 1)          # the first edge of the chip after this one

    task = cocotb.start_soon(rises())
    data = await w.read(start, count)
    task.cancel()
    await delay(w.after)
    assert data == w.seen(start, count) and cs.read()
    seen = edges[8 * (4 + address - start) + 7 - bit] if start <= address < start + count else None
    pulses = list(w.chip.trigger_edges)
    if not pulses:
        return None
    (up, high), (down, low) = pulses
    assert high and not low
    return up - seen, down - up


def watch_trigger(chip):
    chip.trigger_edges = []
    pin = chip.wire(PINS["trigger"])

    async def run():
        while True:
            await pin.change()
            chip.trigger_edges.append((chip.clock, pin.read()))

    chip.spawn(run())


@cocotb.test()
async def test_trigger(dut):
    """The pulse comes the same number of clocks after the bit, whatever its place in the read and whatever the neighbours do."""
    places = [(0x105, 0x105, 1), (0x105, 0x104, 2), (0x105, 0x103, 4), (0x120, 0x11A, 9), (0x200000, 0x1FFFFE, 4)]
    async with wired(dut, period=FAST, noisy=True, table=[(0x104, b"\x3C\x81")]) as w:
        watch_trigger(w.chip)
        polling = [True]

        def poll(link):
            while polling[0]:
                link.read(0, 2 * 256, 8)            # the data page of a neighbour

        task = cocotb.start_soon(w.chip.host(poll))
        for n, (address, start, count) in enumerate(places[1:3] if RTL else places):
            for bit in ((7 - n,) if RTL else (7, 6, 3, 0)):
                delay_, width = w.random.randrange(400, 3000) if not RTL else 400, w.random.randrange(12, 60)
                await w.chip.host(lambda _: w.host.trigger(address, bit, delay_, width))
                for _ in range(1 if RTL else 3):
                    assert await pulse_clocks(w, address, bit, start, count) == (delay_, width), (hex(address), hex(start), bit)
        address, start, count = places[1 if RTL else -1]
        assert await pulse_clocks(w, address, bit, address - 4, 4) is None      # the read ends one byte before
        assert await pulse_clocks(w, address, bit, address + 1, 4) is None      # and it begins one byte after
        polling[0] = False
        await task
        await w.chip.host(lambda _: w.host.check())
        if not RTL:                                 # a delay that is too short is an error for the host
            await w.chip.host(lambda _: w.host.trigger(0x105, 7, 40, 12))
            await w.read(0x105, 3)
            assert await w.chip.host(fails, w.host.check)
        w.chip.report.clean()


def fails(_, function, *args):
    try:
        function(*args)
    except tap.TapError:
        return True
    return False


@cocotb.test(skip=RTL)
async def test_fast_read(dut):
    """0Bh: the same new bytes, the log and the trigger."""
    async with wired(dut, period=FAST, table=[(0x104, b"\x3C\x81")]) as w:
        watch_trigger(w.chip)
        await w.chip.host(lambda _: w.host.log())
        for start, count in ((0x0F0, 64), (0x104, 2), (0x105, 1), (0x100, 5), (0x0E0, 64), (0x11F, 3), (0x100, 0), (0x101, 0)):
            assert await w.read(start, count, tap.FAST_READ) == w.seen(start, count), hex(start)
            await delay(500)
            assert [e[1:] for e in (await w.chip.host(lambda _: w.host.log()))[0]] == [(0x0B, start, count)]
        await w.chip.host(lambda _: w.host.trigger(0x105, 2, 700, 40))
        for start, pulses in ((0x105, 2), (0x106, 0), (0x100, 2)):
            w.chip.trigger_edges.clear()
            await w.read(start, 8, tap.FAST_READ)
            await delay(16_000)
            assert len(w.chip.trigger_edges) == pulses, hex(start)
        w.chip.report.clean()


async def log_of(w, commands):
    """Commands one after another, as close as the chip allows. The data has to be right, and then the log and the error flags."""
    for opcode, address, count in commands:
        if address is None:
            w.controller.idle = 1500 + w.random.random() * CLOCK
            await w.controller.transfer([opcode] + [0] * count)
        else:
            assert await w.read(address, count, opcode) == w.seen(address, count), (hex(opcode), hex(address), count)
    await delay(1000)
    entries, lost = await w.chip.host(lambda _: w.host.log())
    assert [e[1:] for e in entries] == commands and not lost, (entries, commands)
    await w.chip.host(lambda _: w.host.check())


@cocotb.test(skip=RTL)
async def test_log_lengths(dut):
    """Every length, for opcodes with an address and without one. Bit 3 of an opcode is not enough to tell a fast read."""
    async with wired(dut, period=FAST) as w:
        commands = [(opcode, None, count) for opcode in (0x9F, 0xAB, 0x5A, 0x4B, 0x05, 0x35) for count in (*range(1, 9), 31, 32, 36, 37, 40)]
        commands += [(opcode, None, 0) for opcode in (0x04, 0x66, 0x99)]
        commands += [(opcode, 0, count) for opcode in (3, 0x0B) for count in range(1, 67)]
        w.random.shuffle(commands)
        for n in range(0, len(commands), 5):
            await log_of(w, commands[n:n + 5])
        w.chip.report.clean()


@cocotb.test(skip=RTL)
async def test_boundaries(dut):
    """Reads that begin at, before and after the places where a counter of the program wraps, with any phase between the clocks.

    The slowest turns of the loop meet there. Three tables: none, new bytes at the place, and ranges at the same line of every 2 MB."""
    places = (0, 0x200, 0x10000, 0x200000)         # 0 is also the end of the flash
    tables = [[], [(p + o, bytes([0x5A ^ o, 0xC3])) for p in (0, 0x200000) for o in (0, 3, 32)],
              [(high << 21 | o, b"\x77") for high in range(4) for o in (0, 64)]]
    for n, table in enumerate(tables):
        async with wired(dut, period=FAST, pages=4, table=table, seed=n) as w:
            commands = [(opcode, (place + offset) % (1 << 23), w.random.choice((1, 2, 3, 4, 5, 30, 31, 32, 33, 34, 37, 64, 66)))
                        for opcode in (3, 0x0B) for place in places for offset in (-33, -32, -31, -2, -1, 0, 0, 0, 1, 2)]
            w.random.shuffle(commands)
            for k in range(0, len(commands), 5):
                await log_of(w, commands[k:k + 5])
            w.chip.report.clean()


@cocotb.test(skip=RTL)
async def test_new_table(dut):
    """The host changes the table again and again while the controller reads: every read is of one table, the old one or the new one."""
    tables = [[(0x100, bytes([v] * 6)), (0x118, bytes([v ^ 0xFF] * 12))] for v in (0x11, 0x22, 0x44)]
    async with wired(dut, period=FAST, pages=4, table=tables[0]) as w:
        running, writes = [True], [0]

        def change(_):
            while running[0]:
                writes[0] += 1
                w.host.patch(tables[writes[0] % 3])

        task = cocotb.start_soon(w.chip.host(change))
        valid, used = [], set()
        for table in tables:
            memory = bytearray(w.flash.mem[:0x200])
            for a, data in table:
                memory[a:a + len(data)] = data
            valid.append(bytes(memory))
        for n in range(40):
            a, count = (0x0F0, 60) if n % 2 else (0x100 + w.random.randrange(6), 40)
            got = await w.read(a, count)
            assert got in [m[a:a + count] for m in valid], got.hex()
            used.add([m[a:a + count] for m in valid].index(got))
        running[0] = False
        await task
        assert used == {0, 1, 2} and writes[0] > 5, (used, writes)
        await w.chip.host(lambda _: w.host.check())
        w.chip.report.clean()


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Commands cut at any bit, no flash, a select that is too short, a table that does not fit. The next read is right."""
    ranges = [(0x100, b"\x12\x34\x56")]
    async with wired(dut, period=FAST, table=ranges, idle=2000) as w:   # after a cut byte the chip needs a little more
        await w.chip.host(lambda _: w.host.log())
        for truncate in range(0, 56):
            await w.controller.transfer([3, 0, 1, 0, 0, 0, 0], truncate=truncate)
            assert await w.read(0x0FE, 6) == w.seen(0x0FE, 6), truncate
            (cut, good), lost = await w.chip.host(lambda _: w.host.log())
            whole = (57 - truncate) // 8            # the log counts a byte from its seventh bit
            assert good[1:] == (3, 0x0FE, 6) and not lost
            if truncate % 8 and whole < 4:
                continue                            # cut in the middle of the opcode or the address: the log has the entry, without more
            assert cut.opcode == (3 if whole else None) and cut.length == max(0, whole - 4 if whole >= 4 else whole - 1), (truncate, cut)
            assert cut.address == (0x100 if whole >= 4 else None), (truncate, cut)
        await w.chip.host(lambda _: w.host.check())
        assert {v.rule for v in w.chip.report.violations} == {"WORD"}

        w.controller.idle = 300                     # shorter than the chip needs between two commands
        await w.controller.transfer([5, 0])
        await w.controller.transfer([3, 0, 1, 0, 0, 0])
        assert await w.chip.host(fails, w.host.check)
        assert await w.read(0x0FE, 6) == w.seen(0x0FE, 6)
        await w.chip.host(lambda _: w.host.check())
        assert await w.chip.host(fails, w.host.patch, [(k << 12, w.random.randbytes(40)) for k in range(16)])
        assert await w.read(0x0FE, 6) == w.seen(0x0FE, 6)       # the old table stays
    async with wired(dut, period=FAST, table=ranges, attached=False) as w:
        assert (await w.read(0x0FF, 5))[1:4] == b"\x12\x34\x56"
        assert (await w.chip.host(lambda _: w.host.log()))[0][-1][1:] == (3, 0x0FF, 5)


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """The edges of MISO and of the pulse are at the same times with every free thread on the bus and the host reading."""
    async def capture(noisy):
        async with wired(dut, period=FAST, noisy=noisy, table=[(0x100, b"\x00\xFF\x55\xAA")]) as w:
            await w.chip.host(lambda _: w.host.trigger(0x102, 4, 300, 20))
            pins = [w.chip.wire(PINS[n]) for n in ("cs", "miso_out", "trigger")]
            edges, reading = [], [True]

            async def record():
                while True:
                    await First(*(p.change() for p in pins))
                    edges.append((get_sim_time("ps"), tuple(p.read() for p in pins)))

            def poll(link):
                while reading[0]:
                    link.read(0, 2 * 256, 64)

            task = cocotb.start_soon(w.chip.host(poll)) if noisy else None
            # The same phase between the controller and the chip in both runs
            w.controller.idle = 0
            target = w.chip.time_of(w.chip.clock + 200) + 5000
            await Timer(target - get_sim_time("ps"), "ps")
            watch = cocotb.start_soon(record())
            await w.controller.transfer([3, 0, 0, 0xFC] + [0] * 12)
            await delay(8000)
            watch.cancel()
            reading[0] = False
            if task:
                await task
            return [(t - edges[0][0], state) for t, state in edges]

    alone, busy = await capture(False), await capture(True)
    assert len(alone) == len(busy) > 30 and all(a[1] == b[1] and abs(a[0] - b[0]) <= 2 for a, b in zip(alone, busy))


@cocotb.test()
async def test_negative_control(dut):
    """A table that is moved by one address has to be caught."""
    async with wired(dut, period=FAST) as w:
        await w.chip.host(lambda _: w.host.patch([(0x101, b"\x5A\xA5\x3C")]))
        w.flash.mem[0x100:0x104] = b"\x00\x11\x22\x33"
        got = await w.read(0x0F0, 64)
        wanted = bytearray(w.flash.mem[0x0F0:0x130])
        wanted[0x10:0x13] = b"\x5A\xA5\x3C"
        assert got != wanted and [i for i in range(64) if got[i] != wanted[i]] == [0x10, 0x11, 0x12, 0x13]
