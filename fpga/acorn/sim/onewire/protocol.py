"""The orders of Linux to the 1-Wire thermometer, good and with one bit too long, while other threads are replaced. Is w1_log.py right about all of
them, with the edges that our own chip records (pi/w1_edges.s)?

    HZ=60000000 .venv/bin/python -B verif/bench/run.py fpga/acorn/sim/onewire -j 4         # the C++ model, also 30000000
    CHIP=rtl CLUSTERS=2 in front: the RTL, one start of each kind
    COCOTB_TEST_FILTER=turn=0 and so on: a part. Four parts at once take about a minute each

Linux is w1_io.c, w1_therm.c and w1-gpio.c of the kernel 6.12 of the Pi: their times, and always Match ROM. The 750 ms between
the order and the read are 8 ms here. w1_log.py knows our program only from its source: what it predicts from the recorded edges has to be
what the three counters did, and it may excuse a lost order only if Linux spoiled it."""
import os
from collections import namedtuple
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Timer, ValueChange

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "examples/linux_board"), str(ROOT / "fpga/acorn/pi")]

import board as lb  # noqa: E402 - the path above
import w1_edges  # noqa: E402
import w1_log  # noqa: E402
from bench import Chip  # noqa: E402
from linux_ends import I2cGpioMaster  # noqa: E402
from model import ps  # noqa: E402
from quartet import isa  # noqa: E402

HZ = int(os.getenv("HZ", "60000000"))
MODEL = os.getenv("CHIP", "model") == "model"
WIRES = ("uio0", "uio1", "uio2", "uio3")
US = 1_000_000                                  # ps
OLD, NEW = 23.25, 21.75                         # of the program, and of the host in run 6
PARTS = 4                                       # of a clock
CHIP_PIN = 4 + isa.DRIVE_PINS.index("uio2")      # the chip among the drivers of a wire
w1_log.PAUSE = 4500                             # us: the 750 ms of Linux are 8 here
Half = namedtuple("Half", "recording says excuses")
Result = namedtuple("Result", "halves counters value present wire drives cut")


class Linux:
    """The bus master. late: {number of the bit after the reset: (part, us)}, one delay that an interrupt makes longer. Part
    "low" or "high"; the bit "reset" has both too."""

    def __init__(self, dq):
        self.dq, self.late, self.count = dq, {}, None

    async def wait(self, us, part=None):
        where, more = self.late.get(self.count, (None, 0))
        await Timer(round((us + (more if part and where == part else 0)) * US), "ps")

    async def reset(self):
        self.count = "reset"
        self.dq.open_drain(0)
        await self.wait(500, "low")
        self.dq.open_drain(1)
        await self.wait(70, "high")
        present = self.dq.read() == 0
        await self.wait(1000)
        self.count = 0
        return present

    async def write(self, *data):
        for byte in data:
            for n in range(8):
                one = byte >> n & 1
                self.dq.open_drain(0)
                await self.wait(6 if one else 60, "low")
                self.dq.open_drain(1)
                await self.wait(64 if one else 10, "high")
                self.count += 1

    async def read_bit(self):
        """With interrupts off in the kernel, up to the sample."""
        self.dq.open_drain(0)
        await self.wait(6)
        self.dq.open_drain(1)
        await self.wait(9)
        value = self.dq.read()
        await self.wait(55)
        return value

    async def read(self, count):
        data = []
        for _ in range(count):
            data.append(sum([(await self.read_bit()) << n for n in range(8)]))
        return bytes(data)

    async def select(self, rom):
        present = await self.reset()
        await self.write(0x55, *rom)
        return present

    async def add_slave(self, rom):
        """The search and what w1_therm asks a new thermometer, before its first Convert T."""
        assert await self.reset()
        await self.write(0xF0)
        for n in range(64):
            got = await self.read_bit(), await self.read_bit()
            assert got == (rom[n // 8] >> n % 8 & 1, 1 - (rom[n // 8] >> n % 8 & 1)), "the search fails"
            self.dq.open_drain(0)
            await self.wait(6 if got[0] else 60)
            self.dq.open_drain(1)
            await self.wait(64 if got[0] else 10)
        assert await self.select(rom)
        await self.write(0xB4)
        assert await self.read_bit() == 1
        assert await self.scratchpad(rom) == (True, OLD)

    async def scratchpad(self, rom):
        """(CRC YES, degrees) as in w1_slave."""
        await self.select(rom)
        await self.write(w1_log.READ)
        pad = await self.read(9)
        return lb.crc8_maxim(pad) == 0, lb.ds18b20_decode(pad[0] | pad[1] << 8)


async def first_order(dut, *, turn, part, seed, late=None, known=False, ppm=0, busy=True, mid_us=None, tap=True, read_late=None):
    """Loads everything, and sends Convert T and then the read of the scratchpad. The first edge comes `part` of a clock after one of turn `turn`.
    late, read_late: what is late in the first and in the second order."""
    rng, rom = random.Random(seed), lb.ds18b20_rom()
    async with Chip(dut, {pin: i for i, pin in enumerate(WIRES)}, hz=HZ, clusters=2, ppm=ppm) as chip:
        for pin in WIRES:
            chip.pull(pin, 1, 200)
        setup = lb.build(("i2c", "ds18b20", "dht11"), hz=HZ, slot_kw=dict(min_start_us=15_000))
        if mid_us:
            setup.board.drop_line_unit(lb.W1_UNIT, cluster=lb.W1_CLUSTER)
            setup.board.line_unit(lb.W1_UNIT, group=lb.W1_GROUP, cluster=lb.W1_CLUSTER, ctrl=0x1783, txc=7, div=round(48e-6 * HZ),
                                  mid=round(mid_us * 1e-6 * HZ), psel=isa.READ_PINS.index(lb.PINS["w1"]) | 0xFFF0,
                                  fabric=str(ROOT / "examples/linux_board/ds18b20.v"))
        if tap:
            w1_edges.add(setup.board, HZ)
        await chip.host(setup.board.plan().apply)
        thermometer = setup.ds18b20
        await chip.host(lambda link: thermometer(link).set_temp(NEW))
        linux, stop, swaps = Linux(chip.wire("uio2", 0)), [], []
        wire, edges, drives = chip.wire("uio2"), [], []

        async def record():
            while True:
                await wire.change()
                edges.append((ps() - begin, wire.read()))

        async def drive():
            """When the chip pulls the wire."""
            used, last = chip.bus.pin[chip.routes["uio2"]].used, "0"
            while True:
                await ValueChange(used)
                now = str(used.value)[::-1][CHIP_PIN]
                if now != last:
                    drives.append((ps() - begin, now))
                last = now

        async def swap():
            now = setup
            while not stop:
                other = lb.replace(now, "ir" if now.slot == "dht11" else "dht11")
                await chip.host(other.board.plan(previous=now.board).apply, 16)
                swaps.append(ps())
                now = other

        async def memory():
            bus = I2cGpioMaster(chip.wire("uio0", 0), chip.wire("uio1", 0), delay_us=10.0, jitter_us=5.0, seed=seed, report=chip.report)
            while not stop:
                assert lb.lm75_decode(int.from_bytes(await bus.read_reg(lb.ADDR_LM75, 0, 2), "big")) == 24.5

        async def half(since):
            """What T8a does after each order: the recording, the counters, and the recorder again."""
            recording = await chip.host(lambda link: recorder.stop())
            now = await chip.host(lambda link: thermometer(link).stats())
            await chip.host(lambda link: recorder.start())
            halves.append(Half(recording, *w1_log.judge(recording, [b - a for a, b in zip(since, now)], rom)))
            return now

        halves, others = [], [chip.spawn(work()) for work in (swap, memory)] if busy else []
        if known:
            await linux.add_slave(rom)
        before = await chip.host(lambda link: thermometer(link).stats())
        recorder = await chip.host(w1_edges.Tap, HZ) if tap else None
        if tap:
            await chip.host(lambda link: recorder.start())
        await Timer(round(rng.uniform(50, 1500) * US), "ps")
        clock = (chip.clock // 4 + 3) * 4 + turn
        await Timer(chip.time_of(clock) + round(part * chip.period / PARTS) - ps(), "ps")
        begin, linux.late = ps(), late or {}
        chip.spawn(record())
        chip.spawn(drive())
        present = await linux.select(rom)
        await linux.write(w1_log.CONVERT)
        linux.late = {}
        assert not [at for at, on in drives if on == "1"][1:] or late, "the chip pulls in the 80 bits: %s" % drives
        end = ps()
        await linux.wait(3500)
        middle = await half(before) if tap else before
        cut = ps() - begin
        await Timer(end + 8000 * US - ps(), "ps")           # the same with and without the recorder
        assert not busy or sum(t > begin for t in swaps) >= 2, "no thread was replaced during the order"
        linux.late = read_late or {}
        value = await linux.scratchpad(rom)
        await linux.wait(3500)
        after = await half(middle) if tap else await chip.host(lambda link: thermometer(link).stats())
        counters = tuple(b - a for a, b in zip(before, after))
        stop.append(True)
        for task in others:
            await task
        for cluster in (0, 1):
            assert await chip.read(cluster, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()
        return Result(halves, counters, value, present, edges, drives, cut)


def same_edges(result):
    """The recording is the wire: every edge, each at most two clocks from its place."""
    lows = [(a[0], b[0]) for a, b in zip(result.wire[::2], result.wire[1::2])]
    for half, there in zip(result.halves, ([low for low in lows if low[0] < result.cut], [low for low in lows if low[0] > result.cut])):
        recording = half.recording
        assert not recording.problem, recording.problem
        start = there[0][0]
        for n, count in reversed(recording.left_out):
            del there[n:n + count]
        assert len(there) == len(recording.lows), (len(there), len(recording.lows), recording.left_out)
        wrong = [(n, t * 1e6 / HZ, (at - start) / US) for n, (low, real) in enumerate(zip(recording.lows, there)) for t, at in zip(low, real)
                 if abs(t * 1e6 / HZ - (at - start) / US) > 2e6 / HZ + 1e-4 * (at - start) / US]
        assert not wrong, wrong[:3]


def agree(result):
    """What has to be true of every start: the edges say what the three counters did. A lost order has an excuse, and the value says the same."""
    same_edges(result)
    for half in result.halves:
        assert half.says == w1_log.AGREES, "THE CHIP DID SOMETHING ELSE: %s, %s" % (
            result.counters, w1_log.predict([low for part, _ in w1_log.orders(half.recording) for low in part], lb.ds18b20_rom()))
    first, second = (half.excuses for half in result.halves)
    crc, degrees = result.value
    assert (crc and degrees == NEW) == (result.counters[1:] == (1, 1)), result[1:4]
    assert bool(first) == (result.counters[1] == 0) or not result.present, (first, result[1:4])
    assert bool(second) == (result.counters[2] == 0), (second, result[1:4])
    return result.counters[1:] == (1, 1)


@cocotb.test()
@cocotb.parametrize(turn=range(4), ppm=(0, 100, -100))
async def good_orders(dut, turn, ppm):
    """Nothing late: the chip carries every order out, and the recording has every edge. With 0 ppm every edge of the order comes at the same
    part of the clock and the same turn, as all the times of Linux are whole turns. With 100 ppm it goes through about ten turns."""
    if not MODEL and (ppm or turn):
        return
    starts = [(part, again) for part in range(PARTS) for again in range(int(os.getenv("AGAIN", "3")))]
    for part, again in starts if MODEL else starts[:1]:
        seed = 1000 * again + 100 * part + 10 * turn + ppm // 100
        result = await first_order(dut, turn=turn, part=part, seed=seed, ppm=ppm, known=MODEL and again == 0)
        assert agree(result) and result.counters == (2, 1, 1), (turn, part, seed, result[1:4])
    print("TURN %d, %+d ppm: %d orders, all carried out and every edge recorded" % (turn, ppm, len(starts) if MODEL else 1), flush=True)


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(turn=range(4))
async def the_recorder_changes_nothing(dut, turn):
    """The same orders with and without the recorder: the chip pulls the wire in the same clocks after the first edge, good order or not. A
    clock is not a whole number of ps, so the same one may be 2 ps away."""
    for part, late in enumerate((None, {11: ("low", 30)}, {2: ("low", 330)}, {"reset": ("low", 20)})):
        runs = [await first_order(dut, turn=turn, part=part, seed=part, busy=part < 2, late=late, tap=tap) for tap in (True, False)]
        for name in ("drives", "wire"):
            one, other = (getattr(run, name) for run in runs)
            assert len(one) == len(other) > 20 and all(a[1] == b[1] and abs(a[0] - b[0]) <= 2 for a, b in zip(one, other)), (
                name, len(one), len(other), [(a, b) for a, b in zip(one, other) if a != b][:3])
        assert runs[0][1:4] == runs[1][1:4], (runs[0][1:4], runs[1][1:4])


@cocotb.test(skip=not MODEL)
async def a_chip_that_misses_is_noticed(dut):
    """The planted error: a line unit that looks at the wire 3 us after the edge takes every 1 for a 0. And one that looks too late, at 45 us,
    still carries out an order that Linux spoiled with 30 us more."""
    for mid, late in ((3, None), (45, {11: ("low", 30)})):
        result = await first_order(dut, turn=0, part=0, seed=1, mid_us=mid, late=late)
        same_edges(result)
        assert result.halves[0].says == w1_log.DIFFERS and not result.halves[0].excuses, result[1:4]


@cocotb.test(skip=not MODEL)
async def a_full_memory_excuses_nothing(dut):
    """The memory of the recorder ends before the order does."""
    pieces, room = w1_edges.PIECES, w1_edges.ROOM
    try:
        w1_edges.PIECES, w1_edges.ROOM = [(pieces[0][0], pieces[0][0] + 100)], 100
        result = await first_order(dut, turn=1, part=1, seed=1, late={11: ("low", 30)})
    finally:
        w1_edges.PIECES, w1_edges.ROOM = pieces, room
    for half in result.halves:
        assert "full" in half.recording.problem and half.says == w1_log.UNKNOWN and not half.excuses, half
        assert len(half.recording.lows) == 50, half


ORDER = w1_log.order(lb.ds18b20_rom(), w1_log.CONVERT)
LENGTHS = {                                     # us that the interrupt adds: on both sides of each limit, and far from them
    "low of a 1": (3, 8, 8.9, 9.1, 15, 20, 22.5, 22.9, 23.1, 23.5, 24, 24.5, 24.9, 25.1, 25.5, 30, 50, 100, 300, 370, 376, 377.5, 378.5, 380, 390, 500, 2000),
    "low of a 0": (5, 20, 50, 59, 61, 70, 150, 300, 320, 322.5, 323.5, 324.5, 325.5, 328, 400, 430, 1000, 2000),
    "high after a bit": (20, 100, 450, 3000),
    "low of the reset": (20, 200, 3000),
    "high of the reset": (20, 50, 90, 110, 200),
}


def expected(kind, us):
    """What the program should do, from its text: it looks 30 us after the edge, and 8 times 48 us of low are a reset."""
    if kind == "high of the reset":
        return us < 104                         # the presence ends 174 us after the release, and Linux looks after 70
    return {"low of a 1": us < 24, "low of a 0": us < 324}.get(kind, True)


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(kind=[name.replace(" ", "_") for name in LENGTHS], second=(0, 1))
async def one_long_interrupt(dut, kind, second):
    """One interrupt in one bit of Convert T, or of the order that reads the scratchpad. Linux sees nothing of the first kind."""
    kind, rng = kind.replace("_", " "), random.Random(7 + second)
    for us in LENGTHS[kind]:
        places = [n for n, b in enumerate(ORDER[:72]) if kind[-1] not in "01" or b == kind[-1]]
        place = "reset" if "reset" in kind else rng.choice(places)
        late = {place: (kind.split()[0], us)}
        result = await first_order(dut, turn=rng.randrange(4), part=rng.randrange(PARTS), seed=int(us), busy=False, **{"read_late" if second else "late": late})
        done = result.counters[1 + second]
        print("LATE | %s | %s | %.1f | %s | %s | %s, %.2f | %s |" % ("read" if second else "order", kind, us, place, result.counters,
              "YES" if result.value[0] else "NO", result.value[1], "; ".join(result.halves[0].excuses + result.halves[1].excuses) or ("" if result.present else "no presence, Linux tries again")), flush=True)
        if kind == "high of the reset" and us >= 104:
            same_edges(result)
            continue
        agree(result)
        limit = {"low of a 1": 24, "low of a 0": 324}.get(kind)
        assert done == expected(kind, us) or limit and abs(us - limit) < 1, (kind, us, place, result[1:4])


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(quarter=range(4))
async def every_bit_can_spoil_it(dut, quarter):
    """30 us more in any 1, or 330 in any 0, and the order is lost, and the recording names the bit. Linux gets the old value with a right CRC
    every time. Only a last bit that is a long 0 comes too late: the program has the whole order in the middle of it."""
    for place in range(quarter, len(ORDER), 4):
        late = {place: ("low", 30 if ORDER[place] == "1" else 330)}
        result = await first_order(dut, turn=place % 4, part=place // 4 % PARTS, seed=place, busy=False, late=late)
        agree(result)
        last = place == len(ORDER) - 1
        assert result.counters[1:] == (int(last), 1) and result.value == (True, NEW if last else OLD), (place, result[1:4])
        assert last or result.halves[0].excuses[0].startswith("bit %d of 0x44" % place), (place, result.halves[0].excuses)
