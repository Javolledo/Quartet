"""The first Convert T after a load, as Linux sends it, while the other threads are replaced. Did the chip lose it in run 6?

    HZ=60000000 .venv/bin/python -B verif/bench/run.py fpga/acorn/sim/onewire -j 4         # the C++ model, also 30000000
    CHIP=rtl CLUSTERS=2 in front: the RTL, one start of each kind
    COCOTB_TEST_FILTER=turn=0 and so on: a part. Four parts at once take about a minute each

Linux is w1_io.c, w1_therm.c and w1-gpio.c of the kernel 6.12 of the Pi: their times, and always Match ROM. The 750 ms between
the order and the read are 1 ms here. pi/w1_log.py reads the wire and decides whether the order was good: it knows
neither the chip nor what Linux wanted. Then CNT_CONV of the program has to agree."""
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "examples/linux_board"), str(ROOT / "fpga/acorn/pi")]

import board as lb  # noqa: E402 - the path above
import w1_log  # noqa: E402
from bench import Chip  # noqa: E402
from linux_ends import I2cGpioMaster  # noqa: E402
from model import ps  # noqa: E402
from quartet import isa  # noqa: E402
from recorder import looks  # noqa: E402

HZ = int(os.getenv("HZ", "60000000"))
MODEL = os.getenv("CHIP", "model") == "model"
WIRES = ("uio0", "uio1", "uio2", "uio3")
US = 1_000_000                                  # ps
OLD, NEW = 23.25, 21.75                         # of the program, and of the host in run 6
PARTS = 4                                       # of a clock
SEEN = {}                                       # what the recorder of the Pi would have said, and how often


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


async def first_order(dut, *, turn, part, seed, late=None, known=False, ppm=0, busy=True, mid_us=None):
    """Loads everything, and sends the first Convert T so that its first edge comes `part` of a clock after one of turn `turn`.
    Returns (tries on the wire, CNT_CONV, CRC YES, degrees, whether there was a presence)."""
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
        await chip.host(setup.board.plan().apply)
        thermometer = setup.ds18b20
        await chip.host(lambda link: thermometer(link).set_temp(NEW))
        linux, stop, swaps = Linux(chip.wire("uio2", 0)), [], []
        wire, edges = chip.wire("uio2"), []

        async def record():
            while True:
                await wire.change()
                edges.append((ps() // 1000, ps() // 1000, wire.read()))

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

        others = [chip.spawn(work()) for work in (swap, memory)] if busy else []
        if known:
            await linux.add_slave(rom)
        await Timer(round(rng.uniform(50, 1500) * US), "ps")
        clock = (chip.clock // 4 + 3) * 4 + turn
        await Timer(chip.time_of(clock) + round(part * chip.period / PARTS) - ps(), "ps")
        chip.spawn(record())
        begin, linux.late = ps(), late or {}
        present = await linux.select(rom)
        await linux.write(w1_log.CONVERT)
        linux.late = {}
        await linux.wait(1000)
        assert not busy or sum(t > begin for t in swaps) >= 2, "no thread was replaced during the order"
        tries = w1_log.converts(edges, [], rom)
        seen = w1_log.converts(*looks(edges, rng), rom)
        truth, said = ({what for what, _ in one} for one in (tries, seen))
        assert said != {w1_log.SPOILED} or w1_log.GOOD not in truth, (seen, tries)
        assert w1_log.GOOD not in said or w1_log.GOOD in truth, (seen, tries)
        count = (await chip.host(lambda link: thermometer(link).stats()))[1]
        good, degrees = await linux.scratchpad(rom)
        stop.append(True)
        for task in others:
            await task
        for cluster in (0, 1):
            assert await chip.read(cluster, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()
        SEEN[seen[0][0] if seen else "nothing"] = SEEN.get(seen[0][0] if seen else "nothing", 0) + 1
        return tries, count, good, degrees, present


def agree(result):
    """What has to be true of every start: a good order is carried out, once. The value is the new one exactly if it was."""
    tries, count, crc, degrees, _ = result
    good = [what for what, _ in tries].count(w1_log.GOOD)
    assert w1_log.UNKNOWN not in [what for what, _ in tries], tries
    assert count >= good, "THE CHIP MISSED A GOOD ORDER: %s" % (result,)
    assert crc and degrees == (NEW if count else OLD), result
    return good


@cocotb.test()
@cocotb.parametrize(turn=range(4), ppm=(0, 100, -100))
async def good_orders(dut, turn, ppm):
    """Nothing late: every order is good on the wire, and the chip carries it out. With 0 ppm every edge of the order comes at the same
    part of the clock and the same turn, as all the times of Linux are whole turns. With 100 ppm it goes through about ten turns."""
    if not MODEL and (ppm or turn):
        return
    starts = [(part, again) for part in range(PARTS) for again in range(int(os.getenv("AGAIN", "3")))]
    for part, again in starts if MODEL else starts[:1]:
        seed = 1000 * again + 100 * part + 10 * turn + ppm // 100
        result = await first_order(dut, turn=turn, part=part, seed=seed, ppm=ppm, known=MODEL and again == 0)
        assert agree(result) == 1 and result[1] == 1, (turn, part, seed, result)
    print("TURN %d, %+d ppm: %d orders good on the wire, all carried out. The recorder: %s" % (turn, ppm, len(starts) if MODEL else 1, SEEN), flush=True)


@cocotb.test(skip=not MODEL)
async def a_chip_that_misses_is_noticed(dut):
    """The planted error: a line unit that looks at the wire 3 us after the edge takes every 1 for a 0."""
    try:
        agree(await first_order(dut, turn=0, part=0, seed=1, mid_us=3))
    except AssertionError as error:
        assert "MISSED A GOOD ORDER" in str(error), error
    else:
        raise AssertionError("not noticed")


ORDER = w1_log.order(lb.ds18b20_rom(), w1_log.CONVERT)
LENGTHS = {                                     # us that the interrupt adds: around the limits of the program, and far from them
    "low of a 1": (3, 8, 10, 15, 20, 23, 25, 30, 50, 100, 300, 370, 390, 500, 2000),
    "low of a 0": (5, 20, 50, 70, 150, 300, 320, 328, 400, 430, 1000),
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
@cocotb.parametrize(kind=[name.replace(" ", "_") for name in LENGTHS])
async def one_long_interrupt(dut, kind):
    """One interrupt in one bit of the first Convert T. Linux then reads the scratchpad: does it notice anything?"""
    kind, rng = kind.replace("_", " "), random.Random(7)
    for us in LENGTHS[kind]:
        places = [n for n, b in enumerate(ORDER) if kind[-1] not in "01" or b == kind[-1]]
        place = "reset" if "reset" in kind else rng.choice(places)
        tries, count, crc, degrees, present = result = await first_order(
            dut, turn=rng.randrange(4), part=rng.randrange(PARTS), seed=us, busy=False, late={place: (kind.split()[0], us)})
        print("LATE | %s | %d | %s | %s | %d | %s, %.2f | %s |" % (
            kind, us, place, ", ".join(what for what, _ in tries), count, "YES" if crc else "NO", degrees,
            "presence" if present else "no presence, Linux tries again"), flush=True)
        agree(result)
        if kind == "high of the reset":
            assert present == expected(kind, us), result
        else:
            assert present and count == expected(kind, us), (kind, us, place, result)


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(quarter=range(4))
async def every_bit_can_spoil_it(dut, quarter):
    """30 us more in any 1, or 330 in any 0, and the order is lost. Linux gets the old value with a right CRC every time. Only the last
    bit is too late for it: the program has the whole order in the middle of it."""
    for place in range(quarter, len(ORDER), 4):
        late = {place: ("low", 30 if ORDER[place] == "1" else 330)}
        result = await first_order(dut, turn=place % 4, part=place // 4 % PARTS, seed=place, busy=False, late=late)
        agree(result)
        last = place == len(ORDER) - 1
        assert result[1:] == (int(last), True, NEW if last else OLD, True), (place, result)
