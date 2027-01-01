"""Tests of the MDIO station and PHY. The models of the other end and the checker know nothing of the chip. Their rules are
those of IEEE 802.3, clauses 22 and 45, as the data sheets of the LAN8720A and DP83848 and the decoder of sigrok give them."""
import importlib.machinery
import importlib.util
import os
import random
import sys
import types
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import mdio
from mdio import Phy, Station, Write, address45, read22, read45, read45_next, write22, write45

RTL = os.getenv("CHIP") == "rtl"
WIRES = {"uio0": 0, "ui3": 0, "uio1": 1, "uio2": 1}     # MDC and MDIO, both roles of the chip on the same bus
PERIOD, LEVEL, MARGIN, ANSWER = 400, 160, 10, 300       # ns: MDC, its high and low time, set-up and hold, delay of a PHY
STEP = 0.01                                             # ns: the times of the simulator are rounded
NOISY = "loop: ld r0, [0]\n st r0, [0]\n jmp loop\n"


def frame_bits(frame):
    """The 32 bits after the preamble. None: the station lets go."""
    bits = [(frame.head << 16 | frame.data) >> i & 1 for i in range(31, -1, -1)]
    return bits[:14] + [None] * 18 if frame.is_read else bits


class StationModel:
    """Drives MDC, and MDIO `change` ns after each rise. With `hold` the level is right only from `setup` ns before the
    rise to `hold` ns after it, and wrong the rest of the time."""

    def __init__(self, chip, time, period=PERIOD, high=PERIOD / 2, change=PERIOD / 2, hold=None):
        self.ck, self.io = chip.wire("ui3", 0), chip.wire("uio2", 0)
        self.chip, self.time, self.period, self.high, self.change, self.hold = chip, time, period, high, change, hold
        self.ck.drive(0)
        self.late = []                              # answers that came after 300 ns, or moved

    async def _fall(self):
        await delay(self.high * self.time.scale)
        self.ck.drive(0)

    def _put(self, bit):
        self.io.release() if bit is None else self.io.drive(bit)

    async def clock(self, bit):
        """One period, from a rise to the next. Returns MDIO at that rise."""
        if self.hold is not None and bit is not None:
            await self.time.wait(self.hold)
            self._put(1 - bit)
            await self.time.wait(self.change - self.hold)
        else:
            await self.time.wait(self.change)
        self._put(bit)
        await self.time.wait(self.period - self.change)
        level = self.io.read()
        self.ck.drive(1)
        self.chip.spawn(self._fall())
        return level

    async def send(self, bits, ones=32):
        return [await self.clock(bit) for bit in [1] * ones + list(bits)][ones:]

    async def end(self):
        await self.time.wait(self.change)
        self.io.release()
        await self.time.wait(max(self.period - self.change, self.high))

    async def frame(self, frame, ones=32):
        """The value of a read, None without an answer."""
        heard = await self.send(frame_bits(frame), ones)
        await self.end()
        if not frame.is_read:
            return frame.data
        return None if heard[15] else int("".join(map(str, heard[16:])), 2)


class PhyModel:
    """A PHY with all its registers, clause 22 and every MMD of clause 45. It drives the wrong level from 0 to `valid` ns."""

    def __init__(self, chip, address=5, valid=ANSWER, seed=3):
        self.ck, self.io = chip.wire("uio0"), chip.wire("uio1", 1)
        self.chip, self.address, self.valid = chip, address, valid
        self.regs, self.mmd, self.pointer, self.random = {}, {}, {}, random.Random(seed)

    async def _output(self, bit):
        if bit is None:
            await delay(self.random.uniform(0, ANSWER))
            self.io.release()
            return
        if self.valid > 1:
            self.io.drive(1 - bit)
            await delay(self.valid)
        self.io.drive(bit)

    async def run(self):
        ones = 0
        while True:
            await self.ck.rising()
            bit = self.io.read()
            if bit or ones < 32:
                ones = ones + 1 if bit else 0
                continue
            ones = 0
            await self._frame()

    async def _take(self, n):
        value = 0
        for _ in range(n):
            await self.ck.rising()
            value = value << 1 | self.io.read()
        return value

    async def _frame(self):
        start, op, phy, second = [await self._take(n) for n in (1, 2, 5, 5)]
        if phy != self.address:
            return
        if not op & 2:
            turn, data = await self._take(2), await self._take(16)
            assert turn == 2, turn
            if start:
                self.regs[second] = data
            elif op:
                self.mmd[second, self.pointer.get(second, 0)] = data
            else:
                self.pointer[second] = data
            return
        pointer = self.pointer.get(second, 0)
        data = self.regs.get(second, 0) if start else self.mmd.get((second, pointer), 0)
        if not start and op == 2:
            self.pointer[second] = min(pointer + 1, 0xFFFF)
        for bit in [0] + [data >> i & 1 for i in range(15, -1, -1)] + [None]:
            await self.ck.rising()
            self.chip.spawn(self._output(bit))


class Checker:
    """Listens to the bus, and to who drives it. frames: (start, op, address, address, turnaround, data) of each frame."""

    def __init__(self, chip, station, phy, rate=True):
        self.ck, self.io, self.report, self.rate = chip.wire("uio0"), chip.wire("uio1"), chip.report, rate
        self.station, self.phy, self.frames, self.levels = station, phy, [], []
        self.slowest = 0                                # ns from a rise of MDC to a change of the PHY

    def drivers(self):
        used = int(self.io.used.value)
        return bool(used >> self.station & 1), bool(used >> self.phy & 1)

    async def run(self):
        now = lambda: get_sim_time("ps") / 1000
        rise = fall = changed = -1e9
        ones, bits = 0, []
        level, clock = self.io.read(), self.ck.read()
        while True:
            await First(self.ck.change(), self.io.change(), self.io.used.value_change)
            t, by_station, by_phy = now(), *self.drivers()
            if by_station and by_phy:
                self.report.add("FIGHT", "the station and the PHY drive MDIO")
                return
            if self.io.read() != level:
                level, changed = self.io.read(), t
                if by_station and bits is not None:
                    self.report.at_least("HOLD", t - rise, MARGIN - STEP)
                if by_phy:
                    self.slowest = max(self.slowest, t - rise)
                    self.report.at_most("ANSWER", t - rise, ANSWER + STEP)
            if self.ck.read() == clock:
                continue
            clock = self.ck.read()
            if not clock:
                self.report.at_least("HIGH", t - rise, LEVEL - STEP if self.rate else 0)
                fall = t
                continue
            if self.rate:
                self.report.at_least("PERIOD", t - rise, PERIOD - STEP)
                self.report.at_least("LOW", t - fall, LEVEL - STEP)
            if by_station:
                self.report.at_least("SETUP", t - changed, MARGIN - STEP)
            rise = t
            self.levels.append(level)
            if ones < 32 or not bits and level:
                ones = ones + 1 if level and by_station else 0
                continue
            bits.append(level)
            n, read = len(bits), len(bits) > 2 and bits[2]
            wanted = (False, n > 15) if read and n > 14 else (True, False)
            if (by_station, by_phy) != wanted and not (read and n > 15 and not by_phy and not by_station):
                self.report.add("TURNAROUND" if read and n > 14 else "DRIVE", f"bit {n}: station {by_station}, PHY {by_phy}")
            if n == 32:
                if read and by_phy and bits[15]:
                    self.report.add("ZERO", "the turnaround has no 0")
                if read:
                    bits[14] = 1                # released: the pull-up may still be raising it
                value = int("".join(map(str, bits)), 2)
                self.frames.append(tuple(value >> low & (1 << size) - 1 for low, size in
                                         ((30, 2), (28, 2), (23, 5), (18, 5), (16, 2), (0, 16))))
                ones, bits = 0, []


def drive_number(pin):
    """Bit of a pin of the chip in `used`. The models are 0 and 1."""
    return 4 + isa.DRIVE_PINS.index(pin)


def fields(frame, data=None, answered=True):
    """What the checker has to see for a frame."""
    turn = (0 if answered else 3) if frame.is_read else 2
    if frame.is_read and answered:
        turn = 2                                    # released, high, and then the 0
    return (frame.head >> 14, frame.head >> 12 & 3, frame.head >> 7 & 31, frame.head >> 2 & 31, turn,
            frame.data if data is None else data)


def sigrok(levels):
    """What the decoder of sigrok says: needs SIGROK_MDIO, the path of its pd.py. Without it, None."""
    path = os.getenv("SIGROK_MDIO")
    if not path:
        return None

    class Base:
        def register(self, kind):
            return kind

        def put(self, start, end, kind, data):
            (self.python if kind == 1 else self.notes).append(data)

    sys.modules["sigrokdecode"] = types.SimpleNamespace(Decoder=Base, OUTPUT_ANN=0, OUTPUT_PYTHON=1)
    loader = importlib.machinery.SourceFileLoader("sigrok_mdio", path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("sigrok_mdio", loader))
    loader.exec_module(module)
    decoder = module.Decoder()
    decoder.python, decoder.notes, decoder.samplenum = [], [], 0
    decoder.options = {"show_debug_bits": "no"}
    decoder.start()
    for level in levels:
        decoder.samplenum += 10
        decoder.handle_bit(level)
    errors = [note for note in decoder.notes if note[0] == 4]
    assert not errors, errors
    return [item for data in decoder.python for item in data]


def sigrok_wants(seen):
    """The same for the frames of the checker."""
    out, address = [], -1                       # one address for everybody, and it stays for clause 22 too
    for start, op, phy, second, _, data in seen:
        if start == 0 and op == 0:
            address = data
            continue
        out.append((start == 0, address, op >= 2, phy, second, data))
        address += start == 0 and op == 2
    return out


def noise(board, busy, threads):
    for t in threads if busy else ():
        board.thread(t, assemble(NOISY), data={0: 0xA55A}, group=1)


def station_board(busy=(), **kw):
    board = Board()
    sources = {0: mdio.add(board, **kw)}
    noise(board, busy, (1, 2, 3))
    return board, sources


def phy_board(busy=(), **kw):
    board = Board()
    sources = {2: mdio.add_phy(board, **kw)}
    noise(board, busy, (0, 1, 3))
    return board, sources


def conversation(rng, count, phy=5, device=3, base=0):
    """Random frames for one PHY, and what each one has to give back."""
    regs, mmd, pointer, work = {}, {}, None, []
    for _ in range(count):
        kind = rng.randrange(6 if pointer is not None else 3)
        value = rng.choice((0, 0xFFFF, 0x8001, rng.getrandbits(16)))
        reg = rng.randrange(32)
        if kind == 0:
            regs[reg] = value
            work.append((write22(phy, reg, value), value))
        elif kind == 1:
            work.append((read22(phy, reg), regs.get(reg, 0)))
        elif kind == 2:
            pointer = base + rng.randrange(mdio.WINDOW_WORDS - 50)
            work.append((address45(phy, device, pointer), pointer))
        elif kind == 3:
            mmd[pointer] = value
            work.append((write45(phy, device, value), value))
        else:
            work.append(((read45, read45_next)[kind - 4](phy, device), mmd.get(pointer, 0)))
            pointer += kind - 4
    return work


# ---------------------------------------------------------------- the chip is the station

@cocotb.test()
async def test_station(dut):
    """Every frame of both clauses at 2.4 MHz. The PHY gives the wrong level until 300 ns after the rise of MDC."""
    board, src = station_board()
    print(f"RESOURCES station: threads=1 line_units=1 luts=5 prog_words={len(src[0].words)}", flush=True)
    work = conversation(random.Random(1), 12 if RTL else 60)
    async with Chip(dut, WIRES, clusters=2 if RTL else 1) as chip:
        chip.pull("uio1", rise_ns=500)
        await chip.load(board, src)
        checker = Checker(chip, drive_number("uio1"), 1)
        chip.spawn(PhyModel(chip).run())
        chip.spawn(checker.run())
        await delay(100)
        got = await chip.host(lambda link: Station(link).transfer([f for f, _ in work]))
        assert got == [v for _, v in work], (got, work)

        def single(link):
            s = Station(link)
            s.write(5, 4, 0x01E1)
            assert s.read(5, 4) == 0x01E1
            s.write_mmd(5, 30, 0xFFFF, 0x1234)
            assert s.read_mmd(5, 30, 0xFFFF) == 0x1234
            try:
                s.read(6, 4)
            except mdio.NoAnswer:
                return True

        assert await chip.host(single)
        await delay(1000)
        chip.report.clean()
        assert checker.frames[:len(work)] == [fields(f, v) for f, v in work]
        if os.getenv("SIGROK_MDIO"):
            # Without an answer the turnaround has no 0, and that is an error for sigrok too.
            heard = sigrok(checker.levels[:-64])
            assert heard == sigrok_wants(checker.frames[:-1]), heard
            print(f"sigrok reads the same {len(heard)} frames", flush=True)


@cocotb.test(skip=RTL)
async def test_station_clock(dut):
    """The clock of the chip 100 ppm off, MDC at its highest rate and slow, and PHYs that answer at 0 ns and at 300 ns."""
    for ppm in (100, -100):
        for div, valid in ((25 if ppm > 0 else 24, 0), (25 if ppm > 0 else 24, ANSWER), (600, 0)):
            board, src = station_board(div=div)
            async with Chip(dut, WIRES, ppm=ppm) as chip:
                await chip.load(board, src)
                checker = Checker(chip, drive_number("uio1"), 1)
                chip.spawn(PhyModel(chip, valid=valid).run())
                chip.spawn(checker.run())
                await delay(100)
                work = conversation(random.Random(ppm + div), 8 if div > 100 else 20)
                got = await chip.host(lambda link: Station(link).transfer([f for f, _ in work]))
                assert got == [v for _, v in work], (ppm, div, valid)
                await delay(1000)
                chip.report.clean()


@cocotb.test(skip=RTL)
async def test_station_fast(dut):
    """Above the standard, for PHYs that allow it: the delay of the answer that each rate leaves."""
    for div, valid in ((int(d), int(v)) for d, v in (x.split(":") for x in os.getenv("FAST", "12:100,6:30").split(","))):
        board, src = station_board(div=div)
        async with Chip(dut, WIRES) as chip:
            await chip.load(board, src)
            checker = Checker(chip, drive_number("uio1"), 1, rate=False)
            chip.spawn(PhyModel(chip, valid=valid).run())
            await delay(100)
            work = conversation(random.Random(div), 30)
            got = await chip.host(lambda link: Station(link).transfer([f for f, _ in work]))
            assert got == [v for _, v in work], (div, valid, got)


@cocotb.test(skip=RTL)
async def test_station_restart(dut):
    """RUN 0 and 1 at many moments of a frame: the call fails or is right, and the next one is right."""
    board, src = station_board()
    async with Chip(dut, WIRES) as chip:
        await chip.load(board, src)
        checker = Checker(chip, drive_number("uio1"), 1)
        phy = PhyModel(chip)
        phy.regs[7] = 0xA5C3
        chip.spawn(phy.run())
        chip.spawn(checker.run())
        await delay(100)
        cuts = 0
        for at in range(8_000, 75_000, 2_900):
            def read(link):
                try:
                    return Station(link).read(5, 7)
                except mdio.NoAnswer:
                    raise
                except mdio.MdioError:
                    return "cut"

            job = chip.spawn(chip.host(read))
            await delay(at)
            await chip.stop(0)
            await delay(at % 7 * 1000)
            await chip.start(0)
            first = await job
            cuts += first == "cut"
            assert first in ("cut", 0xA5C3), (at, first)
            assert await chip.host(read) == 0xA5C3, at
        assert cuts > 5, cuts
        assert not [v for v in chip.report.violations if v.rule in ("FIGHT", "HIGH", "LOW", "PERIOD")]


# ---------------------------------------------------------------- the chip is the PHY

async def ask(station, work):
    for frame, value in work:
        got = await station.frame(frame)
        assert got == value, (hex(frame.head), hex(frame.data), got, value)


@cocotb.test()
async def test_phy(dut):
    """Every frame of both clauses at 2.5 MHz, without a pause between them, with the limits of MDC high and low."""
    board, src = phy_board(phy=5, device=3, base=0x8000)
    print(f"RESOURCES phy: threads=1 line_units=1 luts=13 prog_words={len(src[2].words)}", flush=True)
    for high in (160, 240):
        work = conversation(random.Random(high), 10 if RTL else 60, base=0x8000)
        async with Chip(dut, WIRES, clusters=2 if RTL else 1) as chip:
            await chip.load(board, src)
            checker = Checker(chip, 0, drive_number("uio2"))
            chip.spawn(checker.run())
            station = StationModel(chip, Timebase(), high=high)
            received = []

            async def collect():
                while True:
                    received.extend(await chip.host(lambda link: Phy(link).received()))
                    await delay(50_000)

            chip.spawn(collect())
            await ask(station, work)
            await delay(3000)
            def last(link):
                phy = Phy(link)
                phy.check_errors()
                return phy.received(), phy.lost

            await delay(60_000)
            rest, lost = await chip.host(last)
            received += rest
            wanted, pointer = [], 0
            for f, _ in work:
                if f.head >> 12 == 5:
                    wanted.append(Write(None, f.head >> 2 & 31, f.data))
                elif f.head >> 12 == 0:
                    pointer = f.data
                elif f.head >> 12 == 1:
                    wanted.append(Write(3, pointer, f.data))
                elif f.head >> 12 == 2:
                    pointer += 1
            assert received == wanted and not lost, (received, wanted)
            chip.report.clean()
            assert checker.frames == [fields(f, v) for f, v in work]
            if os.getenv("SIGROK_MDIO"):
                heard = sigrok(checker.levels)
                assert heard == sigrok_wants(checker.frames), heard
                print(f"sigrok reads the same {len(heard)} frames", flush=True)


@cocotb.test(skip=RTL)
async def test_phy_limits(dut):
    """MDIO is right only from SETUP ns before the rise of MDC to 0.1 ns after it, and the rest of the time it is wrong. Or
    it changes once, at any moment that a station may choose. Clocks 100 ppm off, jitter, busy neighbours."""
    setup = float(os.getenv("SETUP", 17))
    cases = [(PERIOD - setup, .1, 0)] * 2 + [(change, None, jitter) for change, jitter in
                                                      ((10, 0), (20, 0), (200, 0), (383, 0), (16, 3), (200, 3), (383, 3))]
    slowest = 0
    for n, (change, hold, jitter) in enumerate(cases):
        ppm = 100 - 200 * (n % 2)
        board, src = phy_board(busy=True, phy=31, device=31)
        async with Chip(dut, WIRES, ppm=-ppm) as chip:
            await chip.load(board, src)
            checker = Checker(chip, 0, drive_number("uio2"), rate=not jitter)
            # Each edge moves alone: a period, the set-up and the hold are up to 6 ns shorter.
            station = StationModel(chip, Timebase(ppm, jitter, seed=n), period=PERIOD + .1 + 2 * jitter, change=change,
                                   hold=hold)
            if hold is None:
                chip.spawn(checker.run())
            await ask(station, conversation(random.Random(n), 40, phy=31, device=31))
            chip.report.clean()
            slowest = max(slowest, checker.slowest)
    print(f"slowest answer: {slowest:.0f} ns after the rise of MDC", flush=True)


@cocotb.test(skip=RTL)
async def test_phy_host(dut):
    """The host sets registers and the station sees them. What does not exist reads 0. Address 65535 stays."""
    board, src = phy_board(phy=0, device=1, base=0xFF80, registers={2: 0x0022, 3: 0x1550}, registers45={0xFFFF: 0xBEEF})
    async with Chip(dut, WIRES) as chip:
        await chip.load(board, src)
        station = StationModel(chip, Timebase(ppm=100))
        await ask(station, [(read22(0, 2), 0x22), (read22(0, 3), 0x1550), (address45(0, 1, 0xFFFF), 0xFFFF),
                            (read45_next(0, 1), 0xBEEF), (read45_next(0, 1), 0xBEEF), (address45(0, 1, 7), 7),
                            (write45(0, 1, 9), 9), (read45(0, 1), 0)])

        def change(link):
            phy = Phy(link)
            phy.set(1, 0x796D)
            phy.set_mmd(0xFF81, 0x4321)
            return phy.get(1), phy.get_mmd(0xFF81), phy.get_mmd(0xFFFF), phy.received()

        assert await chip.host(change) == (0x796D, 0x4321, 0xBEEF, [Write(1, 7, 9)])
        await ask(station, [(read22(0, 1), 0x796D), (address45(0, 1, 0xFF80), 0xFF80), (read45_next(0, 1), 0),
                            (read45_next(0, 1), 0x4321)])
        # Seventeen writes while the host does not look: the last one is counted and is in the registers.
        await ask(station, [(write22(0, n, n * 3), n * 3) for n in range(17)])

        def full(link):
            phy = Phy(link)
            return phy.received(), phy.lost, phy.get(16)

        assert await chip.host(full) == ([Write(None, n, n * 3) for n in range(16)], 1, 48)


@cocotb.test(skip=RTL)
async def test_phy_refuses(dut):
    """Frames that are not for it or that the standard does not have: no answer, no write. The next good frame works."""
    good = [(write22(5, 1, 0x5A5A), 0x5A5A), (read22(5, 1), 0x5A5A), (address45(5, 3, 2), 2), (read45(5, 3), 0xC0DE)]
    for clause22, device in ((True, 3), (False, 3), (True, None)):
        board, src = phy_board(phy=5, clause22=clause22, device=device, registers45={2: 0xC0DE}, registers={9: 9})
        async with Chip(dut, WIRES) as chip:
            await chip.load(board, src)
            checker = Checker(chip, 0, drive_number("uio2"))
            chip.spawn(checker.run())
            station = StationModel(chip, Timebase())
            bad = [mdio.Frame(head, 0x1111) for head in (0x4000 | 5 << 7 | 1 << 2 | 2, 0x7000 | 5 << 7 | 1 << 2 | 3)]  # OP
            bad += [mdio.Frame(write22(5, 1, 0).head ^ flip, 0x1111) for flip in (1, 2, 3)]          # turnaround
            bad += [mdio.Frame(write45(5, 3, 0).head ^ flip, 0x1111) for flip in (1, 2, 3)]
            bad += [read22(p, 1) for p in range(32) if p != 5] + [read22(p, 9) for p in (4, 7, 13, 21)]
            bad += [read45(4, 3), read45(5, 2), read45(5, 7), read45_next(5, 19), write22(4, 1, 3), write45(5, 2, 3)]
            bad += [address45(5, 2, 9), address45(4, 3, 9)]
            if not clause22:
                bad += [read22(5, 9), write22(5, 9, 1)]
            if device is None:
                bad += [read45(5, d) for d in range(32)]
            mine = [g for g in good if (g[0].head >> 14 and clause22) or (not g[0].head >> 14 and device is not None)]
            # The address of the MMD is set by the good frames, and the bad ones must not move it.
            await ask(station, mine)
            for n, frame in enumerate(bad):
                got = await station.frame(frame)
                assert got is None or not frame.is_read, (hex(frame.head), got)
                if n % 8 == 0 or n < 8:
                    await ask(station, [g for g in mine if g[0].is_read])
            for ones in (0, 1, 8, 16, 24, 31):                 # preambles that are too short, after a 0
                await station.frame(write22(4, 1, 0))
                got = await station.frame(mine[-1][0], ones=ones)
                assert got is None, (ones, got)
            await ask(station, mine)
            got = await chip.host(lambda link: Phy(link).received())
            assert got == ([Write(None, 1, 0x5A5A)] * 2 if clause22 else []), got
            await chip.host(lambda link: Phy(link).check_errors())
            assert {v.rule for v in chip.report.violations} <= {"TURNAROUND", "DRIVE"}


@cocotb.test(skip=RTL, timeout_time=100, timeout_unit="ms")
async def test_phy_cut(dut):
    """The station stops after any bit and starts again with a preamble: the next frame is right. If the PHY was sending, it
    first needs 32 clocks with MDIO free, as any PHY."""
    board, src = phy_board(phy=5, device=3, registers={9: 0x0F0F}, registers45={0: 0x5555})
    async with Chip(dut, WIRES) as chip:
        await chip.load(board, src)
        station = StationModel(chip, Timebase())
        again = [(read22(5, 9), 0x0F0F), (read45(5, 3), 0x5555)]
        for frame in (write22(5, 9, 0x1234), read22(5, 9), read45(5, 3)):
            for bits in range(1, 32):
                await station.send(frame_bits(frame)[:bits])
                await station.end()
                if frame.is_read and bits >= 8:             # the PHY takes ones for the missing address, and answers
                    await station.send([None] * 32, ones=0)
                elif bits % 3 == 0:
                    await delay(5_000)
                if not frame.is_read and bits >= 16:
                    # Ones of the next preamble take the place of the missing data. The standard has no defence against it.
                    value = (0x1234 | 0xFFFF >> bits - 16) & 0xFFFF
                    await ask(station, [(read22(5, 9), value), (write22(5, 9, 0x0F0F), 0x0F0F)])
                    got = await chip.host(lambda link: Phy(link).received())
                    assert got == [Write(None, 9, value), Write(None, 9, 0x0F0F)], (bits, got)
                await ask(station, again)
        for pulse in (5, 40, 300):                          # a pulse on MDC or a 0 on MDIO, between two frames
            for wire in (station.ck, station.io):
                wire.drive(wire is station.ck)
                await delay(pulse)
                wire.drive(wire is not station.ck)
                await delay(300)
                await ask(station, again)
        assert await chip.host(lambda link: Phy(link).received()) == []
        # RUN 0 and 1 at any moment of a frame: the next frame is right.
        for at in range(0, 27_000, 1_300):
            job = chip.spawn(station.frame(read22(5, 9)))
            await delay(at)
            await chip.stop(2)
            await chip.start(2)
            await job
            await ask(station, again)


@cocotb.test(skip=RTL)
async def test_phy_fast(dut):
    """Above the standard: 2.9 MHz works, with the worst ratio of the two clocks and busy neighbours."""
    board, src = phy_board(busy=True, phy=5, device=3)
    for period in [float(os.getenv("MDC_NS", 345))]:
        async with Chip(dut, WIRES) as chip:
            await chip.load(board, src)
            checker = Checker(chip, 0, drive_number("uio2"), rate=False)
            chip.spawn(checker.run())
            station = StationModel(chip, Timebase(), period=period, high=period / 2, change=period / 2)
            await ask(station, conversation(random.Random(8), 120))
            chip.report.clean()


# ---------------------------------------------------------------- both, neighbours, planted errors

@cocotb.test()
async def test_both(dut):
    """The chip talks to itself on the same two wires: threads 0 and 2 of cluster 0, and 3 and 1 of cluster 1."""
    for cluster, station, phy in ((0, 0, 2), (1, 3, 1)):
        board = Board(2)
        src = {(cluster, station): mdio.add(board, group=0, cluster=cluster, thread=station),
               (cluster, phy): mdio.add_phy(board, group=1, cluster=cluster, thread=phy, phy=5, device=3)}
        work = conversation(random.Random(4), 10 if RTL else 60)
        async with Chip(dut, WIRES, clusters=2) as chip:
            await chip.load(board, src)
            checker = Checker(chip, drive_number("uio1"), drive_number("uio2"))
            chip.spawn(checker.run())
            await delay(100)

            def talk(link):
                s, p = Station(link, cluster=cluster, thread=station), Phy(link, cluster=cluster, thread=phy)
                assert s.transfer([f for f, _ in work]) == [v for _, v in work]
                assert RTL or s.scan() == [5]
                p.check_errors()
                return p.received()

            writes = [v for f, v in work if f.head >> 12 in (1, 5)][:mdio.RING_ENTRIES]
            assert [w.value for w in await chip.host(talk)] == writes
            await delay(1000)
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_neighbours(dut):
    """Busy threads and a busy host do not move one edge, in both roles."""
    async def edges(busy, role):
        board, src = (station_board if role == "station" else phy_board)(busy)
        found = []
        async with Chip(dut, WIRES) as chip:
            await chip.load(board, src)
            io, ck = chip.wire("uio1"), chip.wire("uio0")

            number = drive_number("uio1" if role == "station" else "uio2")

            async def record():
                last = None
                while True:
                    await First(io.change(), io.used.value_change, ck.change())
                    await delay(0.01)                       # both wires have moved
                    drives = int(io.used.value) >> number & 1
                    now = drives, drives and io.read(), role == "station" and ck.read()     # only what the chip does
                    if now != last:
                        found.append((round(get_sim_time("ps") / chip.period), *now))
                    last = now

            async def host():
                while busy:
                    await chip.read(0, 0x180, 8)

            work = [read22(0, 1), write22(0, 1, 0xA5A5), read22(0, 1)]
            if role == "station":
                chip.spawn(PhyModel(chip, address=0, valid=100).run())
                await chip.write(0, mdio.FRAMES, [w for f in work for w in (f.head, f.data)])
                await chip.write(0, mdio.COUNT, len(work))
                chip.spawn(record())
                await chip.write(0, isa.sys_address("MAIL"), 1)
                chip.spawn(host())
                await delay(90_000)
            else:
                # Its clock is exactly 24 clocks of the chip, and it starts at the same clock in both runs.
                await delay((chip.time_of(200_000) - get_sim_time("ps")) / 1000)
                station = StationModel(chip, Timebase())
                chip.spawn(record())
                chip.spawn(host())
                for f in work:
                    await station.frame(f)
        first = found[0][0]
        return [(t - first, *levels) for t, *levels in found]

    for role in ("station", "phy"):
        alone, busy = await edges(False, role), await edges(True, role)
        assert len(alone) > (300 if role == "station" else 10) and alone == busy, [(a, b) for a, b in zip(alone, busy) if a != b][:5]


@cocotb.test(skip=RTL)
async def test_readme(dut):
    """The example of the README, as it is there."""
    code = Path(__file__).with_name("README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, WIRES) as chip:
        def run(link):
            names = {"link": link}
            exec(code, names)
            station, phy = names["station"], names["phy"]
            return station.transfer([read22(5, 4), address45(5, 3, 7), read45(5, 3), read22(5, 1)]), phy.received()

        assert await chip.host(run) == ([0x01E1, 7, 1, 0x796D], [])


@cocotb.test()
async def test_planted_station(dut):
    """A station that does not let go for the answer is noticed."""
    board, src = station_board(defines={"RELEASED": 0x10})
    async with Chip(dut, WIRES, clusters=2 if RTL else 1) as chip:
        await chip.load(board, src)
        chip.spawn(Checker(chip, drive_number("uio1"), 1).run())
        await delay(100)
        assert await chip.host(lambda link: Station(link).transfer([read22(5, 1)])) == [None]
        chip.report.expect("TURNAROUND")


@cocotb.test()
async def test_planted_phy(dut):
    """A PHY without the 0 of the turnaround is noticed: the station takes it for an address without a PHY."""
    board, src = phy_board(phy=5, registers={1: 0x1234}, defines={"TA_BIT": 1})
    async with Chip(dut, WIRES, clusters=2 if RTL else 1) as chip:
        await chip.load(board, src)
        station = StationModel(chip, Timebase())
        assert await station.frame(read22(5, 1)) is None


@cocotb.test(skip=RTL)
async def test_settings(dut):
    """What is outside the ranges is refused. Without a thread a call ends with an error."""
    def refused(function, *args, **kw):
        try:
            function(*args, **kw)
        except ValueError:
            return True

    for kw in ({"div": 5}, {"div": 4097}, {"mid": 2}, {"thread": 4}, {"unit": 1}):
        assert refused(mdio.add, Board(), **kw), kw
    for kw in ({"phy": 32}, {"device": 32}, {"base": 0xFF81}, {"registers": {32: 0}}, {"registers45": {128: 0}}):
        assert refused(mdio.add_phy, Board(), **kw), kw
    for call in ((read22, 32, 0), (read22, 0, 32), (write22, 0, 0, 65536), (address45, 0, 0, -1)):
        assert refused(*call), call
    board, src = station_board()
    async with Chip(dut, WIRES) as chip:
        await chip.load(board, src)
        await chip.stop(0)

        def silent(link):
            try:
                Station(link).read(1, 1)
            except mdio.MdioError as error:
                return "is it running" in str(error)

        assert await chip.host(silent)
        assert await chip.host(lambda link: refused(Station(link).transfer, [read22(0, 0)] * 125))
