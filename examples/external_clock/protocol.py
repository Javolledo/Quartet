"""The three programs against the devices of other folders: the I2S controller of examples/i2s, and the SPI controller, flash
and checker of verif/devices/spi. The whole chip, with two threads of another group busy and the host reading all the time.

What limits the rate was counted first, and the tests confirm it: see limit() and "The clock" in README.md."""
from collections import namedtuple
import importlib.util
from pathlib import Path
import random

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, ValueChange

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board
from spi import device as spi

import external_clock as ec
import vectors

OUT_NS = 7 + 15.5                       # from a clock of the chip to the pin: the tile and the slow pad
SETUP_OUT = 5.0                         # what an SPI controller needs
BUSY = "loop: ld r0, [0]\n st r0, [0]\n jmp loop\n"
HOST_HZ = 9_900_000
CORNERS = ((100, -100), (-100, 100))    # ppm of the chip and of the other side

# From the pin to the tile, in ns (phys/flow/pads/pads.py --pins, with the widest of its guesses): the clock pin, when it rises and
# when it falls, and the data pins, the earliest and the latest. All of one tile, with the clock on the lowest pin.
Pads = namedtuple("Pads", "rise fall early late")
SLOW, FAST = Pads(6.5, 6.0, 6.3, 8.1), Pads(2.6, 2.2, 2.5, 3.9)
WINDOW_NS = 0.3                         # a flip-flop may miss a level that has just come
CLOCK_NS = 1e9 / 60e6 * 1.0001


def limit(duty, jitter):
    """The count: the highest rate for a clock whose shortest half is this part of the period, and whose edges come up to
    `jitter` ns early or late. The chip has to see each half in one of its clocks, so the half has to last longer than one."""
    half = CLOCK_NS + SLOW.rise - SLOW.fall + WINDOW_NS
    return 1e9 * duty / (half + 2 * jitter)


class Edges(Timebase):
    """Every edge comes as early or as late as it can."""

    def wait(self, ns):
        error = self.random.choice((-self.jitter_ns, self.jitter_ns))
        length = ns * self.scale + error - self.error_ns
        self.error_ns = error
        return delay(length)


def i2s_controller():
    """The device of examples/i2s/protocol.py, whose folder has modules with the names of this one."""
    import sys
    folder = Path(__file__).resolve().parents[1] / "i2s"
    sys.path.append(str(folder))
    found = importlib.util.spec_from_file_location("i2s_protocol", folder / "protocol.py")
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    return module.I2sControllerDevice


class Outside:
    """The wires of the board, each behind a pad of the chip: {pin of the chip: wire number}. Names of the board: free pins.
    The RTL has no delays, so a relay moves every level with the time of the pad."""

    def __init__(self, chip, clock, inputs, output=None, pads=SLOW, late=False):
        self.chip, self.of = chip, {}
        data = pads.late if late else pads.early
        free = iter(name for name in ("uio7", "uio6", "uio5", "uio4", "uio3") if name != output)
        for name in inputs:
            self.of[name] = next(free)
            times = (pads.fall, pads.rise) if name == clock else (data, data)
            chip.spawn(self.relay_in(chip.wire(self.of[name]), chip.wire(name, 3), times))
        if output:
            self.of[output] = next(free)
            chip.spawn(self.relay_out(chip.wire(output), chip.wire(self.of[output], 3)))

    def wire(self, name, device=None):
        return self.chip.wire(self.of[name], device)

    @staticmethod
    async def relay_in(source, target, times):
        async def move(level):
            await delay(times[level])
            target.drive(level)
        target.drive(source.read())
        while True:
            await source.change()
            cocotb.start_soon(move(source.read()))

    @staticmethod
    async def relay_out(source, target):
        """Level and enable."""
        async def move(level):
            await delay(OUT_NS)
            target.release() if level is None else target.drive(level)
        while True:
            driven = int(source.used.value) >> 4
            cocotb.start_soon(move(source.read() if driven else None))
            await First(source.change(), ValueChange(source.used))


class Window:
    """A line must not move near the edge that samples it. The RTL cannot tell, so this looks at the wires."""

    def __init__(self, report, clock, line, name, setup, hold, selected=None):
        self.report, self.clock, self.line, self.name = report, clock, line, name
        self.setup, self.hold, self.selected = setup, hold, selected
        self.worst_setup = self.worst_hold = 1e9

    async def run(self):
        moved = sampled = -1e9
        self.last = self.clock.read(), self.line.read()
        while True:
            await First(self.clock.change(), self.line.change())
            now, level = get_sim_time("ns"), (self.clock.read(), self.line.read())
            if level[1] != self.last[1]:
                moved = now
                self.worst_hold = min(self.worst_hold, now - sampled)
                self.report.at_least(self.name + "-HOLD", round(now - sampled, 3), self.hold)
            if level[0] and not self.last[0] and (self.selected is None or not self.selected.read()):
                sampled = now
                self.worst_setup = min(self.worst_setup, now - moved)
                self.report.at_least(self.name + "-SETUP", round(now - moved, 3), self.setup)
            self.last = level


class Traffic:
    """The host reads and writes the other cluster all the time."""

    def __init__(self, chip):
        self.chip, self.on = chip, True
        self.task = chip.spawn(self.run())

    async def run(self):
        while self.on:
            await self.chip.write(1, 0x020, [0x5555, 0xAAAA])
            await self.chip.read(1, 0x020, 2)

    async def stop(self):
        self.on = False
        await self.task


def neighbours(board, threads=(1, 3)):
    """Busy threads in the same cluster, in another group."""
    for thread in threads:
        board.thread(thread, assemble(BUSY), data={0: 0xA55A}, group=1)


def routes(*names):
    names = list(dict.fromkeys((*names, "uio7", "uio6", "uio5", "uio4", "uio3")))
    return {name: i for i, name in enumerate(names)}


async def until_done(chip, capture, us=100):
    for _ in range(us // 5):
        if await chip.host(lambda link: capture(link).done()):
            return
        await delay(5000)
    raise AssertionError("the capture does not end")


async def fails(run):
    """The same run has to lose data."""
    try:
        await run
    except (ec.Lost, AssertionError) as error:
        assert isinstance(error, ec.Lost) or "wrong data" in str(error) or "capture" in str(error), error
    else:
        raise AssertionError("it works, and README.md says that it does not")


# -- I2S receive ---------------------------------------------------------------------------------------------------
I2s = namedtuple("I2s", "hz duty jitter slot hold", defaults=(.5, 0, 32, None))


async def i2s_run(dut, cases, seed=0, corner=CORNERS[1], pads=SLOW, late=False, spare=0, words=128, where=0x200):
    """hold: ns from the rising edge until WS and SD change. None: they change with the falling edge."""
    rng = random.Random(seed)
    board = Board(2)
    ec.add_i2s(board, words=words, spare=spare, where=where)
    if words <= 256:
        neighbours(board)
    pins = ec.I2S_PINS
    async with Chip(dut, routes(*pins.values()), ppm=corner[0], clusters=2, host_hz=HOST_HZ) as chip:
        await chip.load(board)
        outside = Outside(chip, pins["sck"], pins.values(), pads=pads, late=late)
        chip.pull("uo0", 0)
        for case in cases:
            slot = case.slot
            device = i2s_controller()([outside.wire(pins[n], 0) for n in ("sck", "ws", "sd")] + [chip.wire("uo0")],
                                      Edges(corner[1], case.jitter, seed), sck_hz=case.hz, slot=slot, bits=slot, duty=case.duty,
                                      hold_ws=case.hold, hold_sd=case.hold)
            per_frame = slot // 8
            frames = [(rng.getrandbits(slot), rng.getrandbits(slot)) for _ in range(words // per_frame + 6)]
            await chip.host(lambda link: ec.Capture(link).start())
            await delay(200 + rng.uniform(0, 40))
            traffic = Traffic(chip)
            await device.exchange(frames, lead_frames=0)
            await traffic.stop()
            await until_done(chip, ec.Capture)
            got = await chip.host(lambda link: ec.Capture(link).words())
            sent = [half for frame in frames for sample in frame
                    for half in ((sample >> 16, sample & 0xFFFF) if slot == 32 else (sample,))]
            assert got in [sent[per_frame * k:][:words] for k in range(1, 5)], f"wrong data in {case}"
        chip.report.clean()


@cocotb.parametrize(corner=(0, 1))
async def test_i2s_receive(dut, corner):
    """25 MHz and 24.576 MHz (384 kHz, 32 bits), both clocks at the ends of their tolerance, any phase; and a slow clock."""
    await i2s_run(dut, (I2s(25e6), I2s(25e6, slot=16), I2s(25e6, .45), I2s(25e6, .55), I2s(25e6, .49, 1), I2s(24.576e6, .49, 1),
                        I2s(6e6)), corner, CORNERS[corner], late=corner == 1)


# -- SPI listen ----------------------------------------------------------------------------------------------------
Spi = namedtuple("Spi", "hz mode high jitter", defaults=(0, .5, 0))


async def listen_run(dut, cases, seed=0, corner=CORNERS[1], pads=SLOW, late=False, spare=0, words=256, gap=150, apart=750,
                     sizes=(1, 2, 3, 4, 5, 6, 7, 8, 9, 37, 64)):
    """gap: shortest time from the end of a transfer to the first edge of the next one. apart: between two ends. In ns."""
    rng = random.Random(seed)
    board = Board(2)
    ec.add_listener(board, words=words, spare=spare)
    if words <= 256:
        neighbours(board, (3,))
    pins = ec.LISTEN_PINS
    async with Chip(dut, routes(*pins.values()), ppm=corner[0], clusters=2, host_hz=HOST_HZ) as chip:
        outside = Outside(chip, pins["sck"], pins.values(), pads=pads, late=late)
        bus = [pins[n] for n in ("cs", "sck", "mosi", "miso")]
        outside.wire(pins["cs"], 0).drive(1)
        await chip.load(board)
        for case in cases:
            lead = 19 + 2 * case.jitter         # from the fall of the select to the first edge: 19 ns or more
            fmt = spi.Format(mode=case.mode)
            controller = spi.Controller([outside.wire(n, 0) for n in bus[:3]] + [outside.wire(bus[3])],
                                        Edges(corner[1], case.jitter, seed), fmt, period=1e9 / case.hz, lead=lead,
                                        high=1e9 / case.hz * case.high)
            await delay(200)
            flash = spi.Flash([outside.wire(n) for n in bus[:3]] + [outside.wire(bus[3], 1)], Timebase(), fmt=fmt, delay=6)
            flash.mem[0x1000:0x1400] = rng.randbytes(0x400)
            # The checker holds the clock to the rules of a real flash
            checker = spi.Checker([outside.wire(n) for n in bus], chip.report, fmt, spi.W25Q64)
            tasks = [chip.spawn(flash.run()), chip.spawn(checker.run())]
            await chip.host(lambda link: ec.Listener(link).start())
            await delay(2000)
            traffic = Traffic(chip)
            sent, rose, room = [], [], words
            while room > 0 and len(sent) < ec.LIST_ROOM:
                length = rng.choice(sizes)
                # Commands of a flash, whole if they fit
                head = rng.choice(([0x9F], [5], [0x0B, 0, 0x10 + rng.randrange(3), rng.randrange(256), 0],
                                   [3, 0, 0x10 + rng.randrange(3), rng.randrange(256)]))
                out = (head + [rng.randrange(256) for _ in range(64)])[:length]
                controller.lag = rng.choice((20, rng.uniform(20, 300)))         # after it the flash lets go of MISO
                shortest = max(gap - lead, apart - lead - 8 * length * 1e9 / case.hz - controller.lag)
                controller.idle = shortest + rng.choice((0, 0, rng.uniform(0, 3000)))
                back = await controller.transfer(out)
                sent.append((bytes(out), bytes(back)))
                rose.append(get_sim_time("ps"))
                room -= len(out)
                for _ in range(rng.choice((0, 0, 11))):                 # clocks for another device
                    await delay(100)
                    controller.ck.drive(1 - fmt.idle)
                    await delay(25)
                    controller.ck.drive(fmt.idle)
            await traffic.stop()
            await delay(1000)
            transfers = await chip.host(lambda link: ec.Listener(link).transfers())
            got = [(t.mosi, t.miso) for t in transfers]
            fit = len(sent) - (sum(len(out) for out, _ in sent) >= words)
            assert got == sent[:fit], \
                f"wrong data in {case}: {len(got)} of {fit}, {[a == b for a, b in zip(got, sent)]}"
            for (a, b), (x, y) in zip(zip(transfers, transfers[1:]), zip(rose, rose[1:])):
                assert abs((b.time - a.time & 0xFFFF) - (y - x) / chip.period) < 1.5, "wrong data: the time of a transfer"
            for task in tasks:
                task.cancel()
            await delay(1)
        chip.report.clean()


@cocotb.parametrize(corner=(0, 1))
async def test_spi_listen(dut, corner):
    """25 MHz in modes 0 and 3, both clocks at the ends of their tolerance, any phase, transfers of 1 to 64 bytes; and a slow clock."""
    await listen_run(dut, (Spi(25e6, 0), Spi(25e6, 3), Spi(25e6, 0, .49, 1), Spi(10e6, 3)), 10 + corner, CORNERS[corner],
                     late=corner == 1)


# -- SPI stream ----------------------------------------------------------------------------------------------------
async def stream_run(dut, cases, seed, corner, spare=0, idle=1300, lead=90, sizes=(1, 2, 3, 16, 61, 62, 130),
                     others=0):
    """cases: (Hz, mode, duty). others: clocks for another device before each transfer."""
    rng = random.Random(seed)
    frames = [[rng.getrandbits(16) for _ in range(61)] for _ in range(2)]
    board = Board(2)
    ec.add_stream(board, frames[0], spare=spare)
    board.memory(0x280, frames[1])
    neighbours(board)
    pins = ec.STREAM_PINS
    async with Chip(dut, routes(*pins.values()), ppm=corner[0], clusters=2, host_hz=HOST_HZ) as chip:
        outside = Outside(chip, pins["sck"], [pins["sck"], pins["cs"]], pins["miso"])
        outside.wire(pins["cs"], 0).drive(1)
        mosi = chip.wire("uo0")
        mosi.drive = lambda level: None                 # the chip does not have it
        window = Window(chip.report, outside.wire(pins["sck"]), outside.wire(pins["miso"]), "MISO", SETUP_OUT, 0,
                        outside.wire(pins["cs"]))
        chip.spawn(window.run())
        await chip.load(board)
        n = 0
        for hz, mode, duty in cases:
            controller = spi.Controller([outside.wire(pins["cs"], 0), outside.wire(pins["sck"], 0), mosi, outside.wire(pins["miso"])],
                                        Timebase(ppm=corner[1]), spi.Format(mode=mode), period=1e9 / hz, lead=lead,
                                        high=1e9 / hz * duty)
            traffic = Traffic(chip)
            for size in sizes:
                n += 1
                await chip.write(0, ec.WHERE, [0x200 + 0x80 * (n % 2)])
                controller.idle, controller.lag = idle, 50
                await controller.transfer([0])          # the new frame counts from the transfer after this one
                if others:
                    await delay(idle)
                    for _ in range(2 * others):
                        controller.ck.drive(1 - controller.ck.read())
                        await delay(100)
                controller.idle, controller.lag = idle + rng.uniform(0, 40), rng.uniform(5, 200)
                got = await controller.transfer([0] * 2 * size)
                want = [b for k in range(size) for b in frames[n % 2][k % 61].to_bytes(2, "big")]
                errors = await chip.read(0, isa.sys_address("ERR2"))
                assert got == want and not errors & 0x15, \
                    f"wrong data at {hz}, mode {mode}: ERR2 {errors:02x}, {bytes(got[:8]).hex()} {bytes(want[:8]).hex()}"
            await traffic.stop()
        chip.report.clean()
    print(f"stream {cases[0][0] / 1e6:.1f} MHz: set-up {window.worst_setup:.1f} ns, hold {window.worst_hold:.1f} ns "
          "at the controller", flush=True)


@cocotb.parametrize(hz=(9.6e6, 10.2e6))
async def test_spi_stream(dut, hz):
    """9.6 MHz is good, also when the clock runs for other devices. At 10.2 the set-up of the controller is too short."""
    try:
        await stream_run(dut, ((hz, 0, .5), (hz, 3, .5)), 30, CORNERS[0], sizes=(1, 2, 3, 16, 61, 62), others=8)
        good = True
    except AssertionError as error:
        assert "MISO-SETUP" in str(error), error
        good = False
    assert good == (hz < 10e6)


# -- The clock: the count of limit(), and the next step ------------------------------------------------------------
def steps(duty, jitter):
    """The rate of the count in steps of 0.1 MHz, and one 3 % higher, which has to fail."""
    good = int(limit(duty, jitter) / 1e5) * 1e5
    return good, 1.03 * good


SIDES = [(corner, pads, late) for corner in CORNERS for pads, late in ((SLOW, False), (FAST, True))]


@cocotb.parametrize(duty=(.45, .35), jitter=(0, 1))
async def test_i2s_clock(dut, duty, jitter):
    """Short high or short low, both corners of the pads, both ends of the tolerance, 2048 bits at any phase in each run."""
    good, bad = steps(duty, jitter)
    for seed, (corner, pads, late) in enumerate(SIDES):
        await i2s_run(dut, (I2s(good, duty, jitter), I2s(good, 1 - duty, jitter)), seed, corner, pads, late)
    await fails(i2s_run(dut, (I2s(bad, duty, jitter),)))
    print(f"CLOCK i2s, {duty:.0%}, +-{jitter} ns: {good / 1e6:.1f} MHz good, {bad / 1e6:.1f} fails", flush=True)


@cocotb.parametrize(duty=(.45, .35), jitter=(0, 1))
async def test_spi_clock(dut, duty, jitter):
    good, bad = steps(duty, jitter)
    for seed, (corner, pads, late) in enumerate(SIDES):
        await listen_run(dut, (Spi(good, 3 * (seed % 2), duty, jitter), Spi(good, 3 * (seed % 2), 1 - duty, jitter)),
                         seed, corner, pads, late)
    await fails(listen_run(dut, (Spi(bad, 0, duty, jitter),)))
    print(f"CLOCK spi, {duty:.0%}, +-{jitter} ns: {good / 1e6:.1f} MHz good, {bad / 1e6:.1f} fails", flush=True)


@cocotb.test()
async def test_gaps(dut):
    """How close two transfers can be at 25 MHz: 0.15 us from the end of one to the first edge of the next one, and 0.75 us
    between the ends of two short ones."""
    fast = Spi(25e6, 0), Spi(25e6, 3)
    await listen_run(dut, fast, sizes=(1,))
    await listen_run(dut, fast, sizes=(3, 4, 5, 6))
    await fails(listen_run(dut, fast, sizes=(1,), apart=600))
    await fails(listen_run(dut, fast, sizes=(3, 4, 5, 6), gap=60))


@cocotb.test()
async def test_start_in_traffic(dut):
    """start() in the middle of a transfer, and again: the list begins with a whole transfer and none is missing."""
    board = Board(2)
    ec.add_listener(board, words=512)
    pins = ec.LISTEN_PINS
    async with Chip(dut, routes(*pins.values()), clusters=2) as chip:
        controller = spi.Controller([chip.wire(pins[n], 0) for n in ("cs", "sck", "mosi")] + [chip.wire("uo0")],
                                    Timebase(ppm=77), period=40, lead=100, lag=20, idle=700)
        chip.pull("uo0", 0)
        chip.pull(pins["miso"], 1)
        await chip.load(board)
        sent = [[n, *range(n % 23)] for n in range(200)]
        for part in (sent[:120], sent[120:]):
            async def traffic():
                for out in part:
                    await controller.transfer(out)
            task = chip.spawn(traffic())
            await delay(5000 + 3333 * (part is sent))
            await chip.host(lambda link: ec.Listener(link).start())
            await task
            await delay(1000)
            got = [list(t.mosi) for t in await chip.host(lambda link: ec.Listener(link).transfers())]
            assert len(got) > 30 and got[0] in part, "wrong data"
            begin = part.index(got[0])
            assert 0 < begin < 60 and got == part[begin:begin + len(got)], "wrong data"


@cocotb.test()
async def test_data_window(dut):
    """WS and SD have to stand still from 2 ns before the rising edge to 17.5 ns after it, at the pins."""
    await i2s_run(dut, (I2s(6e6, hold=17.5),))
    await fails(i2s_run(dut, (I2s(6e6, hold=16),)))
    low = 20                                                    # ns, at 25 MHz: the data change that long before the edge
    await i2s_run(dut, (I2s(25e6),), pads=SLOW._replace(late=SLOW.late + low - 2), late=True)
    await fails(i2s_run(dut, (I2s(25e6),), pads=SLOW._replace(late=SLOW.late + low - 1), late=True))


@cocotb.test()
async def test_clock_of_without(dut):
    """The clock of verif/without: halves of 35 and 65 %, and equal pads. The limit is the same as there, 2.95 clocks."""
    equal = Pads(6, 6, 6, 6)
    for duty in (.35, .65):
        await i2s_run(dut, (I2s(60e6 / 2.95, duty, .1),), pads=equal)
        await fails(i2s_run(dut, (I2s(60e6 / 2.8, duty, .1),), pads=equal))


@cocotb.test()
async def test_long_capture(dut):
    """The longest ones, alone in the cluster."""
    await i2s_run(dut, (I2s(25e6),), words=896, where=0x080)
    await listen_run(dut, (Spi(25e6),), words=512, sizes=(1, 9, 64, 100))


# -- For the judge: sigrok reads the wires of the board in these, and has to find the list that the chip received -----
@cocotb.parametrize(clock=tuple(vectors.I2S_CLOCKS))
async def test_judge_i2s(dut, clock):
    hz, duty, jitter = vectors.I2S_CLOCKS[clock]
    frames = vectors.I2S_FRAMES
    board = Board(2)
    ec.add_i2s(board, words=4 * (len(frames) - 1))
    pins = ec.I2S_PINS
    async with Chip(dut, routes(*pins.values()), ppm=-100, clusters=2) as chip:
        await chip.load(board)
        outside = Outside(chip, pins["sck"], pins.values())
        chip.pull("uo0", 0)
        device = i2s_controller()([outside.wire(pins[n], 0) for n in ("sck", "ws", "sd")] + [chip.wire("uo0")],
                                  Edges(100, jitter), sck_hz=hz, slot=32, bits=32, duty=duty)
        await chip.host(lambda link: ec.Capture(link).start())
        await delay(1000)
        await device.exchange([*frames, (0, 0)], lead_frames=0)
        await until_done(chip, ec.Capture)
        got = await chip.host(lambda link: ec.Capture(link).words())
        assert got == [half for frame in frames[1:] for sample in frame for half in (sample >> 16, sample & 0xFFFF)], "wrong data"


@cocotb.parametrize(clock=tuple(vectors.SPI_CLOCKS))
async def test_judge_spi(dut, clock):
    hz, mode, high, jitter = vectors.SPI_CLOCKS[clock]
    board = Board(2)
    ec.add_listener(board)
    pins = ec.LISTEN_PINS
    async with Chip(dut, routes(*pins.values()), ppm=-100, clusters=2) as chip:
        outside = Outside(chip, pins["sck"], pins.values())
        bus = [pins[n] for n in ("cs", "sck", "mosi", "miso")]
        fmt = spi.Format(mode=mode)
        controller = spi.Controller([outside.wire(n, 0) for n in bus[:3]] + [outside.wire(bus[3])], Edges(100, jitter), fmt,
                                    period=1e9 / hz, high=1e9 / hz * high, lead=20, lag=25, idle=800)
        device = spi.Target([outside.wire(n) for n in bus[:3]] + [outside.wire(bus[3], 1)], Timebase(), fmt=fmt, delay=6,
                            initial=vectors.FIRST)
        await chip.load(board)
        chip.spawn(device.run())
        await chip.host(lambda link: ec.Listener(link).start())
        await delay(2000)
        for out in vectors.SPI_MOSI:
            await controller.transfer(out)
        await delay(1000)
        got = await chip.host(lambda link: ec.Listener(link).transfers())
        assert [(list(t.mosi), list(t.miso)) for t in got] == list(zip(vectors.SPI_MOSI, vectors.SPI_MISO)), "wrong data"


@cocotb.test()
async def test_judge_stream(dut):
    board = Board(2)
    ec.add_stream(board, vectors.STREAM)
    pins = ec.STREAM_PINS
    async with Chip(dut, routes(*pins.values()), clusters=2) as chip:
        outside = Outside(chip, pins["sck"], [pins["sck"], pins["cs"]], pins["miso"])
        mosi = chip.wire("uo0")
        mosi.drive = lambda level: None
        controller = spi.Controller([outside.wire(pins["cs"], 0), outside.wire(pins["sck"], 0), mosi, outside.wire(pins["miso"])],
                                    Timebase(), period=1e9 / 9.6e6, lead=90, lag=50, idle=1300)
        await chip.load(board)
        for size in vectors.STREAM_SIZES:
            got = await controller.transfer([0] * 2 * size)
            assert got == [b for k in range(size) for b in vectors.STREAM[k % len(vectors.STREAM)].to_bytes(2, "big")], "wrong data"


# -- The time that each thread has left ----------------------------------------------------------------------------
async def time_left(run, dut, cases, spare, **options):
    """The loop works with `spare` instructions more, that do nothing, and not with one more than that."""
    for seed in range(2):
        await run(dut, cases, seed, CORNERS[1], spare=spare, **options)         # slow chip, fast clock
    await fails(run(dut, cases, 0, CORNERS[1], spare=spare + 1, **options))


@cocotb.test()
async def test_time_left_i2s(dut):
    await time_left(i2s_run, dut, (I2s(25e6),), 4)


@cocotb.test()
async def test_time_left_listen(dut):
    """In a turn of four words."""
    await time_left(listen_run, dut, (Spi(25e6),), 4)


@cocotb.test()
async def test_stream_restart(dut):
    """RUN stop and start while select is low with an old EV0, or while select is high: the next transfer starts at word 0."""
    frame = [0x1234, 0x5678, 0x9ABC, 0xDEF0]
    want = [b for w in frame for b in w.to_bytes(2, "big")]
    board = Board(2)
    ec.add_stream(board, frame)
    pins = ec.STREAM_PINS
    async with Chip(dut, routes(*pins.values()), clusters=2) as chip:
        outside = Outside(chip, pins["sck"], [pins["sck"], pins["cs"]], pins["miso"])
        cs, sck = outside.wire(pins["cs"], 0), outside.wire(pins["sck"], 0)
        mosi = chip.wire("uo0")
        mosi.drive = lambda level: None
        controller = spi.Controller([cs, sck, mosi, outside.wire(pins["miso"])],
                                    Timebase(), period=1e9 / 9.6e6, lead=90, lag=50, idle=1300)
        cs.drive(1)
        await chip.load(board)
        assert await controller.transfer([0] * 8) == want

        # Stop, let select rise (old EV0) and fall again, restart while select is low, then select rises during first:
        t0 = get_sim_time("ns")
        await chip.write(0, isa.sys_address("RUN"), 1)
        write_ns = get_sim_time("ns") - t0
        for delta in (-100, 0, 100, 200, 300, 400):
            await chip.stop(0)
            await controller.transfer([0, 0])
            await delay(200)
            cs.drive(0)
            await delay(200)
            task = chip.spawn(chip.write(0, isa.sys_address("RUN"), 1))
            await delay(write_ns + delta)
            cs.drive(1)
            await task
            await delay(1500)
            got = await controller.transfer([0] * 8)
            errors = await chip.read(0, isa.sys_address("ERR2"))
            assert got == want and not errors & 0x15, f"old EV0 (delta={delta}): got={bytes(got).hex()} want={bytes(want).hex()} ERR2={errors:02x}"

        # Stop and restart while select stays high: the first transfer after restart still sends the whole frame
        await chip.stop(0)
        await delay(200)
        await chip.start(0)
        await delay(1500)
        got = await controller.transfer([0] * 8)
        errors = await chip.read(0, isa.sys_address("ERR2"))
        assert got == want and not errors & 0x15, f"idle restart: got={bytes(got).hex()} want={bytes(want).hex()} ERR2={errors:02x}"



