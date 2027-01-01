"""Tests of the JTAG target. The other side is a controller of verif/devices, the one of examples/jtag, or OpenOCD."""
from collections import Counter
import importlib.util
import os
import random
import socket
import subprocess

import cocotb

from bench import Chip
from common import Timebase, delay
from devices.jtag.device import Checker, Controller, Tap as OtherTap, Timing
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import jtag_target as target
from soft_tap import STATES, SoftTap

RTL = os.getenv("CHIP") == "rtl"
OPENOCD = os.getenv("OPENOCD")          # name of a Docker image
NAMES = ("tck", "tms", "tdi", "tdo")
PIN_MAP = {target.DEFAULT_PINS[name]: k for k, name in enumerate(NAMES)}
CLOCK = 1000 / 60                   # ns
FASTEST, FASTEST_LONG = 34, 52      # clocks of the chip in one of TCK: registers up to 32 bits, and a long one or a mailbox
SETUP, HOLD = 17, 17                # ns of TMS and TDI around the rising edge
OUTPUT = 67                         # ns from the falling edge to TDO, without pads


class Link:
    """A controller, the chip, and a software TAP that says what the chip has to do."""

    def __init__(self, chip, tap, period, *, high=None, ppm=0, jitter=0.0, seed=1, thread=0):
        self.chip, self.tap, self.random = chip, tap, random.Random(seed)
        self.pins = [chip.wire(target.DEFAULT_PINS[name], None if name == "tdo" else 0) for name in NAMES]
        self.controller = Controller(self.pins, Timebase(ppm=ppm, jitter_ns=jitter, seed=seed), period, high)
        self.soft = SoftTap(tap.ir_width, tap.idcode, tap.codes.get("IDCODE"),
                            {name: (r.code, r.width) for name, r in tap.registers.items() if name != tap.mailbox},
                            keep=[name for name, r in tap.registers.items() if r.keep])
        for name, register in tap.registers.items():
            self.soft.value[name] = register.value
        self.soft.updates, self.trace = [], []
        self.used = self.pins[3].used
        self.stopped = set()                    # (state, level) where it did
        self.stop = 0                           # one clock in this many stands still for 30 us, low or high
        self.window = None                      # (set-up, hold) of TMS and TDI, ns: outside of it both have the wrong level

    async def _pulse(self, tms, tdi):
        if self.window is None:
            return await self.controller.pulse(tms, tdi)
        (setup, hold), c = self.window, self.controller
        c.ms.drive(1 - tms)
        c.di.drive(1 - tdi)
        await c.time.wait(c.low - setup)
        c.ms.drive(tms)
        c.di.drive(tdi)
        await c.time.wait(setup)
        bit = c.do.read()
        c.ck.drive(1)
        await c.time.wait(hold)
        c.ms.drive(1 - tms)
        c.di.drive(1 - tdi)
        await c.time.wait(c.high - hold)
        c.ck.drive(0)
        return bit

    async def clock(self, tms, tdi=0):
        """One clock of TCK. TDO has to be what the software TAP says, also when nobody drives it."""
        expected = self.soft.out
        driven = None

        async def look():
            nonlocal driven
            await delay(max(self.controller.low - 1, 0.1))
            driven = int(self.used.value)

        self.trace.append((self.soft.state, tms, tdi))
        c, (high, low) = self.controller, (self.controller.high, self.controller.low)
        if self.stop and self.random.randrange(self.stop) == 0:
            still = self.random.choice(("high", "low"))
            setattr(c, still, 30_000)
            self.stopped.add((self.soft.state, still))
        task = cocotb.start_soon(look())
        bit = await self._pulse(tms, tdi)
        await task
        c.high, c.low = high, low
        where = f"clock {len(self.trace)}, {self.soft.state}, {self.soft.selected}: {self.trace[-40:]}"
        assert bool(driven) == (expected is not None), f"TDO driven: {driven}. {where}"
        assert expected is None or self.soft.seen(bit), f"TDO is {bit}. {where}"
        self.soft.rise(tms, tdi)
        self.soft.fall()
        return bit

    async def reset(self):
        for tms in (1, 1, 1, 1, 1, 0):
            await self.clock(tms)

    async def scan(self, value, width, ir=False, idle=0):
        """idle -1: it ends in Update, and the next scan starts from there."""
        out = 0
        for tms in ((1, 1, 0, 0) if ir else (1, 0, 0)):
            await self.clock(tms)
        for i in range(width):
            out |= await self.clock(int(i == width - 1), value >> i & 1) << i
        for tms in (1,) + (0,) * (idle + 1):
            await self.clock(tms)
        return out

    async def clocks(self, value, width, idle=0, then=None):
        """A scan of the mailbox, which the software TAP does not have. then: an instruction that comes at once."""
        out = 0
        for tms in (1, 0, 0):
            await self.controller.pulse(tms)
        for i in range(width):
            out |= await self.controller.pulse(int(i == width - 1), value >> i & 1) << i
        if then is not None:
            for tms in (1, 1, 1, 0, 0):
                await self.controller.pulse(tms)
            seen = [await self.controller.pulse(int(i == self.tap.ir_width - 1), then >> i & 1) for i in range(self.tap.ir_width)]
            assert seen == [1] + [0] * (self.tap.ir_width - 1), seen
        for tms in (1, 0) + (0,) * idle:
            await self.controller.pulse(tms)
        return out

    async def select(self, name, idle=0):
        await self.scan(self.tap.codes[name], self.tap.ir_width, ir=True, idle=idle)


def caller(chip, host):
    """call(host.read, "name") runs a method of the driver."""
    async def call(function, *args, **kw):
        def run(port):
            host.link = port
            return function(*args, **kw)
        return await chip.host(run)
    return call


def build(tap, thread=0, **kw):
    board = Board()
    return board, target.add(board, tap, thread=thread, **kw)


def example(**kw):
    return target.Tap(4, 0x1234_5001, 1, {
        "short": target.Register(2, 8, 0xA5), "kept": target.Register(3, 20, 0x54321, keep=True),
        "long": target.Register(8, 40, 0x12_3456_789A), **kw})


def random_tap(pick, *, long=False, keep=True):
    """A TAP with a random instruction width, random registers and sometimes no IDCODE."""
    width = pick.choice((2, 3, 4, 5, 6, 8, 11, 15, 16, 17, 18, 24, 31, 32))
    most = 1 if width > 16 else 2
    codes, low = [], {15: 1}                    # all ones is BYPASS
    while len(codes) < min((1 << width) - 2, 7):
        code = pick.randrange((1 << width) - 1)
        if code not in codes and low.get(code & 15, 0) < most:
            codes.append(code)
            low[code & 15] = low.get(code & 15, 0) + 1
        elif width == 2 and len(codes) == 2:
            break
    sizes = [pick.choice((1, 2, 3, 15, 16, 17, 31, 32, pick.randrange(1, 33))) for _ in codes[1:]]
    if long:
        sizes[0] = pick.choice((33, 34, 47, 48, 49, 63, 64))
    registers = {f"r{k}": target.Register(code, size, pick.getrandbits(size), keep=keep and size < 33 and pick.random() < 0.4)
                 for k, (code, size) in enumerate(zip(codes[1:], sizes))}
    return target.Tap(width, None if pick.random() < 0.1 else pick.getrandbits(32) | 1, codes[0], registers)


async def walk(link, clocks, idle_after_update=0):
    """Random steps, with more or fewer ones in TMS from time to time, and instructions that exist more often than not."""
    pick, soft = link.random, link.soft
    ones, plan = 0.5, []
    for _ in range(clocks):
        if pick.random() < 0.02:
            ones = pick.choice((0.1, 0.3, 0.5, 0.5, 0.7))
        if soft.state == "capture ir" and pick.random() < 0.7:
            code = link.tap.codes[pick.choice(list(link.tap.codes))]
            if pick.random() < 0.15:                                # almost one of them
                code ^= 1 << pick.randrange(link.tap.ir_width)
            lead = pick.choice((0, 0, 0, 1, 5))                     # bits for a device that is not there
            plan = [(0, pick.randrange(2))] * (1 + lead) + [(int(i == link.tap.ir_width - 1), code >> i & 1)
                                                            for i in range(link.tap.ir_width)]
            if pick.random() < 0.3:                                 # a pause inside
                cut = pick.randrange(1 + lead, len(plan))
                plan[cut - 1:cut] = [(1, plan[cut - 1][1]), (0, 0), (0, 0), (1, 1), (0, 1)] if cut > 1 + lead else plan[cut - 1:cut]
        elif soft.state.startswith("update") and idle_after_update and not plan:
            plan = [(0, 1)] * idle_after_update
        elif soft.state == "capture dr" and not plan and pick.random() < 0.3:
            plan = [(0, pick.randrange(2)) for _ in range(pick.randrange(1, 90))]
        tms, tdi = plan.pop(0) if plan else (int(pick.random() < ones), pick.randrange(2))
        await link.clock(tms, tdi)


def user_registers(tap):
    return [name for name in tap.registers if name != tap.mailbox]


async def same_as_soft(link, host):
    """What the host sees: the last Update of each register, whole, and how many there were."""
    def look(port):
        host.link = port
        host.check_errors()
        return {name: host.read(name) for name in user_registers(link.tap)}

    got, last = await link.chip.host(look), {}
    for number, (name, values) in enumerate(link.soft.updates):
        last[name] = (number + 1, values)
    for name, (number, value) in got.items():
        expected, values = last.get(name, (0, {0}))
        assert number == expected and value in values, f"{name}: update {number} is 0x{value:x}, not {expected}, {values}"


async def busy_host(link, host, seed, moves):
    """Sets registers and reads others while the controller works. Each value that it reads is one that an Update brought."""
    pick, soft, names = random.Random(seed), link.soft, user_registers(link.tap)
    writable = [name for name in names if not link.tap.registers[name].keep]
    for _ in range(moves):
        if writable:
            name = pick.choice(writable)
            soft.coming[name] = pick.getrandbits(link.tap.registers[name].width)

            def write(port):
                host.link = port
                host.write(name, soft.coming[name])

            await link.chip.host(write)
            soft.value[name] = soft.coming.pop(name)
        name = pick.choice(names if pick.random() < 0.5 or not soft.updates else [soft.updates[-1][0]])

        def read(port):
            host.link = port
            return host.read(name)

        number, value = await link.chip.host(read)
        if number:
            assert soft.updates[number - 1][0] == name and value in soft.updates[number - 1][1], (name, number, hex(value))


@cocotb.test()
async def test_complete_use(dut):
    """IDCODE after a reset, BYPASS, and registers of 8, 20 and 40 bits in both directions, at 1 MHz."""
    tap = example()
    board, programs = build(tap)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        link = Link(chip, tap, 1000)
        host = target.JtagTarget(None, tap)

        call = caller(chip, host)
        await link.reset()
        assert await link.scan(0, 32) == 0x1234_5001
        await link.select("BYPASS")
        assert await link.scan(0b1011, 5) == 0b10110
        for name, value, new in (("short", 0x3C, 0x5A), ("kept", 0xABCDE, 0x13579), ("long", 0xFE_DCBA_9876, 0x11_2233_4455)):
            width = tap.registers[name].width
            await link.select(name)
            assert await link.scan(value, width) == tap.registers[name].value
            await delay(2000)
            assert (await call(host.read, name)).value == value
            await call(host.write, name, new)
            link.soft.value[name] = new
            assert await link.scan(0, width) == new
        await call(host.check_errors)


async def one_walk(dut, seed, *, clocks, long=False, steps=3000, idle=0, high=None, hz=60_000_000, window=None, tap=None, stop=0):
    """One random TAP, one random walk. With an odd seed the host works meanwhile, and with seed % 3 = 0 two other threads."""
    pick = random.Random(seed)
    tap = tap or random_tap(pick, long=long)
    thread, ppm = seed % 4, pick.choice((-100, 100))
    board, programs = build(tap, thread)
    if seed % 3 == 0:
        noise = assemble("loop: ld r0, [0]\n st r0, [0]\n jmp loop")
        for other in {0, 1, 2, 3} - {thread, thread ^ 1}:
            board.thread(other, noise, data={0: 0xA55A}, group=1)
    period = clocks * 1e9 / hz
    async with Chip(dut, PIN_MAP, hz=hz, ppm=ppm, host_hz=hz // 8) as chip:
        await chip.load(board, programs)
        link = Link(chip, tap, period, high=(high or pick.uniform(0.3, 0.7)) * period, ppm=-ppm,
                    jitter=0.0 if window else 0.3, seed=seed, thread=thread)
        link.window, link.stop = window, stop
        await delay(3000 + pick.random() * 100)
        sizes = {name: register.width for name, register in tap.registers.items()}
        print(f"seed {seed}: thread {thread}, {clocks} clocks at {hz / 1e6:.0f} MHz, IR of {tap.ir_width}, {sizes}", flush=True)
        host = target.JtagTarget(None, tap, thread=thread)
        busy = chip.spawn(busy_host(link, host, seed, 10**6)) if seed % 2 else None
        for _ in range(1 if busy else 20):                          # TCK stands still while the host looks
            await walk(link, steps if busy else steps // 20, idle)
            if not busy:
                await delay(5000)
                await same_as_soft(link, host)
        if busy:
            assert not busy.done(), busy.result()
            busy.cancel()
            await link.reset()
            await delay(60_000)                                     # its last transfer ends
        await delay(5000)
        await same_as_soft(link, host)
        return link


@cocotb.test()
async def test_walk(dut):
    """Random walks through the 16 states with random TAPs at the highest TCK: TDO in every clock, and every Update.

    SEED, WALKS, STEPS, CLOCKS (of the chip in one of TCK), LONG and IDLE (clocks in Run-Test/Idle after each Update) for others."""
    first, walks = int(os.getenv("SEED", "1")), int(os.getenv("WALKS", "2" if RTL else "12"))
    steps, idle = int(os.getenv("STEPS", "1200" if RTL else "3000")), int(os.getenv("IDLE", "0"))
    for long in (False, True) if "LONG" not in os.environ else (os.environ["LONG"] == "1",):
        for seed in range(first, first + walks):
            clocks = float(os.getenv("CLOCKS", FASTEST_LONG if long else FASTEST))
            await one_walk(dut, seed, clocks=clocks, long=long, steps=steps, idle=idle)


@cocotb.test(skip=RTL)
async def test_rates(dut):
    """The same with TCK high for 30 and for 70 %, with slow clocks, and with a chip at 20 and at 66 MHz: the limit is in clocks."""
    for seed, (clocks, high, hz, long) in enumerate((
            (FASTEST, 0.3, 60_000_000, False), (FASTEST, 0.7, 60_000_000, False), (FASTEST_LONG, 0.3, 60_000_000, True),
            (FASTEST_LONG, 0.7, 60_000_000, True), (FASTEST, 0.5, 20_000_000, False), (FASTEST, 0.5, 66_000_000, False),
            (FASTEST_LONG, 0.5, 20_000_000, True), (FASTEST_LONG, 0.5, 66_000_000, True), (37.7, None, 60_000_000, False),
            (601, None, 60_000_000, True), (6000, None, 60_000_000, True)), 100):
        await one_walk(dut, seed, clocks=clocks, high=high, hz=hz, long=long, steps=300 if clocks > 1000 else 2500)


@cocotb.test(skip=RTL)
async def test_torn(dut):
    """The host reads 17 bits all the time while the controller writes all zeros and all ones in turn: never a mixture."""
    tap = target.Tap(4, None, registers={"word": target.Register(2, 17)})
    board, programs = build(tap)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        link, host = Link(chip, tap, FASTEST * CLOCK), target.JtagTarget(None, tap)
        await delay(3000)
        await link.reset()
        await link.select("word")

        def reads(port):
            host.link = port
            return [host.read("word") for _ in range(1000)]

        job, sent = chip.spawn(chip.host(reads)), 0
        while not job.done():
            sent += 1
            await link.scan(0x1FFFF * (sent & 1), 17, idle=link.random.randrange(8))
        got = await job
        assert all(value == 0x1FFFF * (number & 1) for number, value in got), got
        assert len({number for number, _ in got}) > 300


@cocotb.test()
async def test_new_values(dut):
    """The host sets the register that the controller reads, or another: each scan gives the old value or the new one.

    Often the next scan, of data or of an instruction, comes at once: then the thread has the least time."""
    fast, slow = (float(os.getenv("CLOCKS", clocks)) for clocks in (FASTEST, FASTEST_LONG))
    for size, clocks in ((1, fast), (8, fast), (32, fast), (40, slow)):
        if "LONG" in os.environ and (size > 32) != (os.environ["LONG"] == "1"):
            continue
        tap = target.Tap(6, None, registers={"word": target.Register(0x11, size), "other": target.Register(0x21, 3),
                                         "kept": target.Register(6, 3, keep=True)})
        board, programs = build(tap)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            link = Link(chip, tap, clocks * CLOCK, jitter=0.3, seed=int(os.getenv("SEED", "1")))
            host = target.JtagTarget(None, tap)
            await delay(3000)
            await link.reset()
            name = "word"
            await link.select(name)
            busy = chip.spawn(busy_host(link, host, int(os.getenv("SEED", "1")), 10 if RTL else int(os.getenv("WRITES", "60"))))
            while not busy.done():
                if link.random.random() < 0.5:
                    if link.random.random() < 0.5:                  # no shift: what Capture-IR gave is the instruction, 1.
                        for tms in (1, 1, 0, 1, 1):                 # Nobody has it, and that takes longest in the table
                            await link.clock(tms)
                        if link.random.random() < 0.5:              # Test-Logic-Reset at once
                            for tms in (1, 1, 1, 0):
                                await link.clock(tms)
                        await link.scan(link.random.getrandbits(3), 3, idle=-1)
                    name = link.random.choice(("word", "kept", "other"))
                    await link.select(name, link.random.randrange(-1, 4))
                await link.scan(link.random.getrandbits(40), tap.registers[name].width, idle=link.random.randrange(-1, 4))
            await busy
            await delay(5000)
            await same_as_soft(link, host)


@cocotb.test(skip=RTL)
async def test_stopped_clock(dut):
    """TCK stands still for 30 us, low and high, in each of the 16 states, and goes on at full speed."""
    stopped = set()
    for seed in range(300, 306):
        long = seed % 2 == 0
        link = await one_walk(dut, seed, clocks=FASTEST_LONG if long else FASTEST, long=long, stop=20)
        stopped |= link.stopped
    assert stopped == {(state, level) for state in STATES for level in ("high", "low")}, len(stopped)


@cocotb.test()
async def test_inputs(dut):
    """TMS and TDI are right only from 17 ns before the rising edge of TCK to 17 ns after it."""
    for seed in range(200, 201 if RTL else 206):
        await one_walk(dut, seed, clocks=FASTEST_LONG, long=True, window=(SETUP, HOLD), high=0.5, steps=1000 if RTL else 2500)


async def mailbox_traffic(link, call, host, pick, count, idle):
    """Words in both directions until all have arrived. The controller repeats a word until its scan had room for it."""
    down, up = ([pick.getrandbits(16) for _ in range(count)] for _ in range(2))
    got_down, got_up, to_send, scans = [], [], list(up), 0
    sent = 0

    async def computer():
        while len(got_down) < count:
            got_down.extend(await call(host.receive))
            del to_send[:await call(host.send, to_send)]

    job = link.chip.spawn(computer())
    while not job.done() or len(got_up) < count:
        word = down[sent] if sent < count else 0
        take = pick.random() < 0.9                                  # sometimes it leaves the word there
        again = link.tap.codes["box"] if pick.random() < 0.3 else None
        seen = await link.clocks(word | (sent < count) << 16 | take << 17, 18, pick.randrange(idle + 1), again)
        scans += 1
        sent += seen >> 16 & 1 and sent < count
        if seen >> 17 and take:
            got_up.append(seen & 0xFFFF)
        assert scans < 30 * count, (sent, len(got_up), len(got_down))
    await job
    assert got_down == down and got_up == up
    return scans


@cocotb.test()
async def test_mailbox(dut):
    """Words through the rings in both directions, from the highest rate to a slow one, also when a ring is full.

    Then RUN 0 and 1, and TRST in two of the four: nothing that waits in the rings is lost."""
    clocks = float(os.getenv("CLOCKS", "0"))
    for number, (thread, period) in enumerate([(0, clocks)] if clocks else [(0, FASTEST_LONG), (3, FASTEST_LONG), (1, 200), (2, 600)]):
        tap = target.Tap(5, 0x1234_5001, 1, {"box": target.Mailbox(0x11), "word": target.Register(4, 16)})
        with_trst = number % 2 == 0
        board, programs = build(tap, thread, pins={"trst": "ui6"} if with_trst else None)
        async with Chip(dut, {**PIN_MAP, "ui6": 4}) as chip:
            trst = chip.wire("ui6", 1)
            await chip.load(board, programs)
            link = Link(chip, tap, period * CLOCK, seed=number, jitter=0.3, thread=thread)
            host = target.JtagTarget(None, tap, thread=thread)
            call = caller(chip, host)
            await link.reset()
            await link.select("box")
            await delay(5000)
            # The ring fills up: 32 words get in, and the next one does not
            for k in range(40):
                room = await link.clocks(k | 1 << 16, 18, idle=12) >> 16 & 1
                assert room == (k < 32), k
            assert await call(host.receive) == list(range(32))
            assert await call(host.send, range(100, 150)) == 32 and await call(host.send, [1]) == 0
            await delay(3000)
            for k in range(100, 132):
                assert await link.clocks(1 << 17, 18, idle=12) == k | 3 << 16
            scans = await mailbox_traffic(link, call, host, link.random, int(os.getenv("WORDS", "20" if RTL else "150")), 8)
            await link.select("word")                               # an instruction in between loses nothing
            await link.scan(0x1234, 16)
            await link.select("box")
            await mailbox_traffic(link, call, host, link.random, 20, 0)
            for again in range(1 + with_trst):
                assert await call(host.send, [7, 8, 9]) == 3
                await delay(3000)
                if again:
                    trst.drive(0)
                    await delay(500)
                    trst.drive(1)
                    await delay(9000)
                    link.soft.reset()
                else:
                    await chip.stop(thread)
                    await chip.start(thread)
                    await delay(3000)
                    for _ in range(5):
                        await link.controller.pulse(1)
                    link.soft.reset()
                await link.clock(0)
                await link.select("box")
                await delay(5000)
                assert [await link.clocks(1 << 17, 18, idle=12) for _ in range(3)] == [3 << 16 | word for word in (7, 8, 9)]
                await mailbox_traffic(link, call, host, link.random, 20, 0)
            await call(host.check_errors)
            print(f"mailbox: thread {thread}, {period} clocks of TCK, {scans} scans", flush=True)


@cocotb.test()
async def test_trst(dut):
    """TRST for 100 ns to 5 us in every state, without TCK: the TAP is in Test-Logic-Reset, and there is no false Update."""
    tap = example()
    board, programs = build(tap, 2, pins={"trst": "ui6"})
    async with Chip(dut, {**PIN_MAP, "ui6": 4}) as chip:
        trst = chip.wire("ui6", 0)
        trst.drive(1)
        await chip.load(board, programs)
        link = Link(chip, tap, FASTEST_LONG * CLOCK, thread=2)
        host = target.JtagTarget(None, tap, thread=2)
        await delay(3000)
        seen = set()
        while len(seen) < (20 if RTL else 48):
            name = link.random.choice(("long", "short", "kept"))
            await link.select(name)
            await walk(link, link.random.randrange(30))
            if (link.soft.state, name) in seen:
                continue
            seen.add((link.soft.state, name))
            await delay(link.random.choice((20, 5000)))
            trst.drive(0)
            await delay(200)
            assert not int(link.used.value), "TDO is driven"
            await delay(link.random.choice((1, 4800)))
            trst.drive(1)
            await delay(9000)
            link.soft.reset()
            await link.clock(0)
            assert await link.scan(0, 32) == tap.idcode
        await same_as_soft(link, host)


@cocotb.test()
async def test_restart(dut):
    """RUN 0 and 1 in the middle of a scan: after five ones in TMS all is right again, and no value is half old."""
    tap = example()
    board, programs = build(tap)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        link, host = Link(chip, tap, FASTEST_LONG * CLOCK), target.JtagTarget(None, tap)
        call = caller(chip, host)
        for turn in range(6 if RTL else 40):
            name = ("long", "short", "kept")[turn % 3]
            await link.reset()
            await link.select(name)
            await walk(link, link.random.randrange(60))
            await chip.stop(0)
            for _ in range(link.random.randrange(20)):              # nobody listens
                await link.controller.pulse(link.random.randrange(2), 1)
            await chip.start(0)
            await delay(3000)
            await call(host.clear_errors)
            number, _ = await call(host.read, name)
            assert number == 0
            for tms in (1, 1, 1, 1, 1):
                await link.controller.pulse(tms)
            link.soft.reset()
            link.soft.updates = []
            number, value = await call(host.read, "kept")           # what the register holds now
            await call(host.write, name, 5)
            link.soft.value[name] = 5
            row = target.ROW * tap.rows["kept"]
            high, low = [await chip.read(0, row + k) for k in range(2)]
            link.soft.value["kept"] = target.mirror(high << 16 | low, 32) & 0xFFFFF
            await link.clock(0)
            assert await link.scan(0, 32) == tap.idcode
            await link.select(name)
            width = tap.registers[name].width
            await link.scan(turn * 77 & (1 << width) - 1, width)
            await delay(5000)
            assert await call(host.read, name) == (1, turn * 77 & (1 << width) - 1)
            await call(host.check_errors)


@cocotb.test()
async def test_chain(dut):
    """Between two other devices, with the checker of verif/devices on the whole chain."""
    tap = example()
    board, programs = build(tap)
    async with Chip(dut, {"ui3": 0, "ui5": 1, "ui4": 4, "uio0": 5, "ui6": 2, "ui7": 3}) as chip:
        await chip.load(board, programs)
        tck, tms = chip.wire("ui3", 0), chip.wire("ui5", 0)
        tdi, tdo = chip.wire("ui6", 0), chip.wire("ui7", 1)
        first = OtherTap([chip.wire("ui3"), chip.wire("ui5"), chip.wire("ui6"), chip.wire("ui4", 1)], Timebase(seed=1), 0x87654003, 5, 12)
        last = OtherTap([chip.wire("ui3"), chip.wire("ui5"), chip.wire("uio0"), tdo], Timebase(seed=2), 0x0BADC0D1, 4, 8)
        controller = Controller([tck, tms, tdi, tdo], Timebase(ppm=300, jitter_ns=0.3), FASTEST_LONG * CLOCK)
        chip.spawn(first.run())
        chip.spawn(last.run())
        # The checker looks at the end of the chain and at the chip
        whole = Checker([tck, tms, tdi, tdo], chip.report, Timing(), tdo_driven=tdo.used)
        own = Checker([tck, tms, chip.wire("ui4"), chip.wire("uio0")], chip.report, Timing(output=OUTPUT), tdo_driven=chip.wire("uio0").used)
        chip.spawn(whole.run())
        chip.spawn(own.run())
        await delay(3000)
        await controller.reset()
        ids = 0x87654003 << 64 | tap.idcode << 32 | 0x0BADC0D1
        assert await controller.scan(0, 96) == ids
        for name, width in (("short", 8), ("kept", 20), ("long", 40)):
            # TDI, the first device, the chip, the last one, TDO
            code = 2 << 8 | tap.codes[name] << 4 | 2
            assert await controller.scan(code, 13, ir=True, pause_at=6) == 1 << 8 | 1 << 4 | 1
            value, before = random.Random(width).getrandbits(width), last.data
            total = 12 + width + 8
            got = await controller.scan(0xABC << 8 + width | value << 8 | 0x5A, total, pause_at=17)
            assert got & 0xFF == before and got >> 8 & (1 << width) - 1 == tap.registers[name].value
            await delay(3000)
            assert last.data == 0x5A and first.data == 0xABC
            assert (await chip.host(lambda link: target.JtagTarget(link, tap).read(name))).value == value
        assert await controller.scan(0x1FFF, 13, ir=True) >= 0
        assert await controller.scan(0b1011, 7) == 0b1011000        # three times BYPASS
        await delay(500)
        chip.report.clean()


@cocotb.test()
async def test_controller_of_examples(dut):
    """The controller of examples/jtag in the other half of the same cluster, at 1.15 MHz."""
    spec = importlib.util.spec_from_file_location("jtag", target.HERE.parent / "jtag/jtag.py")
    jtag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(jtag)
    tap = example(box=target.Mailbox(4))
    board = Board()
    programs = {0: jtag.add(board, threads=0, div=52)}
    programs |= target.add(board, tap, thread=2, group=1, pins={"tck": "ui4", "tms": "ui5", "tdi": "ui6", "tdo": "uio3"})
    async with Chip(dut, {"uio0": 0, "ui4": 0, "uio1": 1, "ui5": 1, "uio2": 2, "ui6": 2, "ui3": 3, "uio3": 3}) as chip:
        await chip.load(board, programs)
        await delay(3000)

        def both_sides(link):
            j, t = jtag.Jtag(link), target.JtagTarget(link, tap, thread=2)
            assert j.read_idcodes(1) == [tap.idcode]
            for name in ("short", "kept", "long"):
                width = tap.registers[name].width
                j.scan_ir(tap.codes[name], 4)
                value = (1 << width) // 3
                assert j.scan_dr(value, width) == tap.registers[name].value
                assert t.read(name).value == value
                t.write(name, value >> 1)
                assert j.scan_dr(0, width) == value >> 1
            j.scan_ir(tap.codes["box"], 4)
            t.send([0x1234, 0xBEEF])
            assert j.scan_dr(0xCAFE | 3 << 16, 18) == 0x1234 | 3 << 16
            assert j.scan_dr(2 << 16, 18) == 0xBEEF | 3 << 16
            assert t.receive() == [0xCAFE]
            t.check_errors()

        await chip.host(both_sides)


@cocotb.test(skip=RTL)
async def test_too_fast(dut):
    """Negative control of the limit, and what a TCK above it does. At a good rate five ones in TMS repair everything."""
    for clocks in (26, 20, 15, 10, 7):
        seen = Counter()
        for seed in range(10):
            pick = random.Random(seed)
            tap = random_tap(pick)
            board, programs = build(tap)
            async with Chip(dut, PIN_MAP) as chip:
                await chip.load(board, programs)
                link, host = Link(chip, tap, clocks * CLOCK, seed=seed, jitter=0.3), target.JtagTarget(None, tap)
                call = caller(chip, host)
                await delay(3000)
                try:
                    await walk(link, 3000)
                    seen["no wrong bit"] += 1
                except AssertionError:
                    seen["wrong bit on TDO"] += 1
                    for _ in range(200):
                        await link.controller.pulse(pick.randrange(2), pick.randrange(2))
                await delay(3000)
                try:
                    await call(host.check_errors)
                except target.JtagTargetError:
                    seen["the chip noticed"] += 1
                link.controller.high = link.controller.low = 500
                for _ in range(5):
                    await link.controller.pulse(1)
                link.soft.reset()
                await link.clock(0)
                assert tap.idcode is None or await link.scan(0, 32) == tap.idcode
                name = next(iter(tap.registers))
                await link.select(name)
                width = tap.registers[name].width
                link.soft.other = None
                await call(host.write, name, 1)
                link.soft.value[name] = 1
                assert await link.scan(0, width) == 1
        print(f"too fast: {clocks} clocks in one of TCK, 10 walks: {dict(seen)}", flush=True)
        assert clocks > 20 or seen["wrong bit on TDO"] == 10


@cocotb.test()
async def test_settings(dut):
    """What cannot work is a ValueError."""
    def refused(error, function, *args, **kw):
        try:
            function(*args, **kw)
        except error:
            return True
        return False

    register = target.Register
    for kw in ({"ir_width": 1}, {"ir_width": 33}, {"idcode": 2}, {"idcode": 1 << 32}, {"idcode_code": 15}, {"idcode_code": 16},
               {"registers": {"a": register(2, 0)}}, {"registers": {"a": register(2, 65)}}, {"registers": {"a": register(1, 8)}},
               {"registers": {"a": register(15, 8)}}, {"registers": {"a": register(2, 8, 256)}},
               {"registers": {"a": register(2, 33, keep=True)}}, {"registers": {"IDCODE": register(2, 8)}},
               {"registers": {"a": register(2, 33), "b": register(3, 64)}},
               {"registers": {"a": target.Mailbox(2), "b": target.Mailbox(3)}},
               {"ir_width": 6, "registers": {"a": register(0x11, 8), "b": register(0x21, 8)}},
               {"ir_width": 17, "registers": {"a": register(0x11, 8)}},
               {"ir_width": 6, "registers": {f"r{k}": register(k, 8) for k in range(2, 17)}}):
        assert refused(ValueError, target.Tap, **kw), kw
    host = target.JtagTarget(None, example(box=target.Mailbox(4)))
    for function, args in ((host.write, ("short", 256)), (host.write, ("box", 1)), (host.read, ("IDCODE",)), (host.write, ("none", 1))):
        assert refused(ValueError, function, *args), args


@cocotb.test(skip=not OPENOCD)
async def test_openocd(dut):
    """OpenOCD as the controller, through its remote_bitbang adapter. OPENOCD is the name of a Docker image that has it."""
    tap = example(box=target.Mailbox(4))
    board, programs = build(tap)
    commands = ["scan_chain"]
    checks = []
    for name, value in (("short", 0x3C), ("kept", 0x13579), ("long", 0xFEDCBA9876)):
        width = tap.registers[name].width
        commands += [f"irscan chip.tap 0x{tap.codes[name]:x}", f"echo \"{name} [drscan chip.tap {width} 0x{value:x}]\""]
        checks.append((name, tap.registers[name].value, value))
    commands += ["irscan chip.tap 0x3", "echo \"again [drscan chip.tap 20 0]\"", "irscan chip.tap 0xf",
                 "echo \"bypass [drscan chip.tap 8 0x5a]\"", "irscan chip.tap 0x4", "echo \"box [drscan chip.tap 18 0x1cafe]\""]
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(60)
    config = ["bindto 127.0.0.1", "gdb_port disabled", "tcl_port disabled", "telnet_port disabled",
              "adapter driver remote_bitbang", "remote_bitbang host host.docker.internal",
              f"remote_bitbang port {server.getsockname()[1]}", "transport select jtag",
              f"jtag newtap chip tap -irlen 4 -expected-id 0x{tap.idcode:08x}", "init", *commands, "shutdown"]
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        tck, tms, tdi, tdo = [chip.wire(target.DEFAULT_PINS[name], None if name == "tdo" else 0) for name in NAMES]
        arguments = ["docker", "run", "--rm", OPENOCD, "openocd"] + [x for line in config for x in ("-c", line)]
        process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            connection, _ = server.accept()
            while data := connection.recv(4096).decode():
                for char in data:
                    if char in "01234567":
                        level = int(char)
                        tck.drive(level >> 2)
                        tms.drive(level >> 1 & 1)
                        tdi.drive(level & 1)
                        await delay(500)
                    elif char == "R":
                        connection.sendall(b"01"[tdo.read():][:1])
                if "Q" in data:
                    break
            output = process.communicate(timeout=30)[0]
        finally:
            process.kill()
            server.close()
        print("\n".join("openocd: " + line for line in output.splitlines()), flush=True)
        await delay(5000)
        lines = dict(line.split(" ", 1) for line in output.splitlines() if line.count(" ") == 1)
        host = target.JtagTarget(None, tap)
        call = caller(chip, host)
        assert "tap/device found: 0x12345001" in output and "UNEXPECTED" not in output
        for name, before, value in checks:
            assert int(lines[name], 16) == before, (name, lines)
            if name != "kept":
                assert (await call(host.read, name)).value == value
        assert int(lines["again"], 16) == 0x13579 and int(lines["bypass"], 16) == 0xB4, lines
        assert int(lines["box"], 16) >> 16 & 1 and await call(host.receive) == [0xCAFE]
