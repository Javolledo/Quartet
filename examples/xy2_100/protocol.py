"""Tests of both ends of XY2-100 against models written from Newson's data sheet (rev. 0703) and Raylase's XY2-100-E manual."""
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board

import xy2_100 as xy

RTL = os.getenv("CHIP") == "rtl"
WIRES = {name: k for k, name in enumerate(("clk", "sync", "x", "y", "x_status", "y_status"))}
CONTROLLER = {xy.CONTROLLER_PINS[name]: k for name, k in WIRES.items()}
HEAD = {xy.HEAD_PINS[name]: k for name, k in WIRES.items()}
SETUP_NS, HOLD_NS = 50, 100             # Newson, page 2, at the falling edge of CLK
NOISE = """
loop:   ld    r0, [0]
        addi  r0, 1
        st    r0, [0]
        signal SELF0
        jmp   loop
"""


def bits20(value):
    return [value >> k & 1 for k in reversed(range(20))]


def frame(kind, value):
    """20 bits as the manuals draw them (Newson page 2, Raylase diagram 3), without the code of the driver."""
    if kind == "position":
        text = "001" + f"{value:016b}"
    elif kind == "position18":
        text = "1" + f"{value:018b}"
    else:
        text = "111" + f"{value[0]:08b}{value[1]:08b}"
    ones = text.count("1") + (kind == "position18")
    return int(text + str(ones % 2), 2)


def status_frame(kind, value):
    """Raylase diagram 4."""
    return int({"16": f"01{value:016b}00", "old16": f"11{value:016b}00", "18": f"1{value:018b}0"}[kind], 2)


class HeadModel:
    """Scan head: samples at the falling edge of CLK, and the frame ends with the bit that has SYNC low. Its status
    changes `late_ns` after the same edge. It also measures the edges of the controller."""

    def __init__(self, chip, names, *, clk_hz, status=(), late_ns=20, stops=True, drives=True):
        self.clk, self.sync, self.x, self.y = (chip.wire(names[n]) for n in ("clk", "sync", "x", "y"))
        self.out = [chip.wire(names[n], k) for k, n in enumerate(("x_status", "y_status"))] if drives else []
        self.report, self.period, self.late, self.stops = chip.report, 1e9 / clk_hz, late_ns, stops
        self.status = list(status)
        self.frames, self.edges, self.start_ns = [], 0, []
        for wire in self.out:
            wire.drive(0)
        chip.spawn(self.listen())
        for wire in (self.sync, self.x, self.y):
            chip.spawn(self.watch(wire))
        self.chip = chip
        self.rise = self.fall = None
        # Newson's numbers need 150 ns. Raylase allows 10 MHz and gives none: there, 40 % of the period.
        fast = self.period < 200
        self.setup, self.hold = (0.4 * self.period,) * 2 if fast else (SETUP_NS, HOLD_NS)

    async def watch(self, wire):
        while True:
            await wire.change()
            now = get_sim_time("ns")
            if self.fall is not None:
                self.report.at_least("T-DH", now - self.fall, self.hold)
            wire.changed = now

    async def answer(self, bits):
        await delay(self.late)
        for wire, bit in zip(self.out, bits):
            wire.drive(bit)

    async def listen(self):
        x = y = count = 0
        now = self.status.pop(0) if self.status else (0, 0)
        while True:
            await self.clk.falling()
            t = get_sim_time("ns")
            self.edges += 1
            for wire in (self.sync, self.x, self.y):
                self.report.at_least("T-DS", t - getattr(wire, "changed", 0), self.setup)
            if self.fall is not None and (count or not self.stops) and abs(t - self.fall - self.period) > 0.02 * self.period:
                self.report.add("T-CLK", f"period of {t - self.fall:.1f} ns, not {self.period:.1f}")
            if self.rise is not None:
                self.report.at_least("T-HIGH", t - self.rise, 0.48 * self.period)
            if not count:
                self.start_ns.append(t)
            self.fall = t
            x, y = x << 1 | self.x.read(), y << 1 | self.y.read()
            if count < 20 and self.out:
                self.chip.spawn(self.answer([v >> 19 - count & 1 for v in now]))
            count += 1
            if not self.sync.read():
                if count != 20:
                    self.report.add("LENGTH", f"a frame of {count} bits")
                for value in (x, y):
                    odd, first = bin(value).count("1") % 2, value >> 17
                    if first == 1 and odd:
                        self.report.add("PARITY", f"{value:020b}")
                    elif first != 1 and not (first >> 2 and odd or first == 7):
                        self.report.add("TYPE", f"{value:020b}")
                self.frames.append((x, y))
                x = y = count = 0
                if self.status:
                    now = self.status.pop(0)
            await self.clk.rising()
            self.report.at_least("T-LOW", get_sim_time("ns") - t, 0.48 * self.period)
            self.rise = get_sim_time("ns")


class ControllerModel:
    """Controller: data changes at the rising edge of CLK, and it reads the status just before the next rising edge.

    setup_ns, hold_ns: None changes X, Y and SYNC at the rising edge. With numbers they are right only from setup_ns before
    the falling edge to hold_ns after it, and wrong the rest of the time."""

    def __init__(self, chip, names, *, clk_hz=2e6, ppm=0, jitter_ns=0, window=None):
        self.clk, self.sync, *self.data = (chip.wire(names[n], k) for k, n in enumerate(("clk", "sync", "x", "y")))
        self.back = [chip.wire(names[n]) for n in ("x_status", "y_status")]
        self.time = Timebase(ppm=ppm, jitter_ns=jitter_ns)
        self.half, self.window = 5e8 / clk_hz, window
        self.clk.drive(1)
        self.sync.drive(1)
        for wire in self.data:
            wire.drive(0)
        self.status = []

    def put(self, sync, x, y):
        self.sync.drive(sync)
        self.data[0].drive(x)
        self.data[1].drive(y)

    async def bit(self, x, y, sync):
        """One period. CLK is high when it starts, or rises now."""
        self.clk.drive(1)
        if self.window is None:
            self.put(sync, x, y)
            await self.time.wait(self.half)
            self.clk.drive(0)
            await self.time.wait(self.half)
        else:
            setup, hold = self.window
            self.put(1 - sync, 1 - x, 1 - y)
            await delay(self.half - setup)
            self.put(sync, x, y)
            await delay(setup)
            self.clk.drive(0)
            await delay(hold)
            self.put(1 - sync, 1 - x, 1 - y)
            await delay(self.half - hold)
        return [wire.read() for wire in self.back]

    async def send(self, x, y, length=20):
        """One frame. With another length the last bits are missing, or there are zeros before them."""
        pairs = (list(zip(bits20(x), bits20(y))) + [(0, 0)] * 100)[:length]
        got = [0, 0]
        for k, pair in enumerate(pairs):
            new = await self.bit(*pair, int(k != length - 1))
            got = [v << 1 | b for v, b in zip(got, new)]
        self.status.append(tuple(got))

    async def rest(self, ns):
        """The clock stops, high (Raylase, diagram 1)."""
        self.clk.drive(1)
        self.sync.drive(1)
        await delay(ns)


def any_frames(count, seed=1):
    """(what the driver gets, the 20 bits of the manuals, what decode() says) for both axes, all kinds."""
    rng = random.Random(seed)
    found = []
    edge = [("position", 0), ("position", 65535), ("position", 32768), ("position18", 0), ("position18", 0x3FFFF),
            ("position18", 0x30000), ("command", (5, 0)), ("command", (0xFF, 0xFF))]
    for k in range(count):
        pair = []
        for axis in range(2):
            kind = rng.choice(("position", "position", "position18", "command"))
            value = {"position": rng.randrange(1 << 16), "position18": rng.randrange(1 << 18),
                     "command": (rng.randrange(256), rng.randrange(256))}[kind]
            if k < 8:
                kind, value = edge[(k + 3 * axis) % 8]
            asked = {"position": lambda v: v, "position18": xy.position18, "command": lambda v: xy.command(*v)}[kind](value)
            pair.append((asked, frame(kind, value), (kind, value)))
        found.append(pair)
    return [[tuple(axis[k] for axis in pair) for pair in found] for k in range(3)]


def statuses(count, kind="16", seed=2):
    rng = random.Random(seed)
    values = [tuple(rng.randrange(1 << (18 if kind == "18" else 16)) for _ in range(2)) for _ in range(count)]
    return values, [tuple(status_frame(kind, v) for v in pair) for pair in values]


def build(ends=("controller",), busy=True, clusters=1, cluster=0, controller=None, head=None):
    board, programs = Board(clusters), {}
    if "controller" in ends:
        programs.update({(cluster, t): p for t, p in
                         xy.add_controller(board, cluster=cluster, **(controller or {})).items()})
    if "head" in ends:
        programs.update({(cluster, t): p for t, p in xy.add_head(board, cluster=cluster, **(head or {})).items()})
    if busy:                                        # the neighbours use the bus and their flags all the time
        for t in range(4):
            if (cluster, t) not in programs:
                programs[cluster, t] = assemble(NOISE)
                board.thread(t, programs[cluster, t], data={0: 0}, group=1, cluster=cluster)
    return board, programs


async def controller_run(dut, count, *, clk_hz=2_000_000, late_ns=20, kind="16", ppm=0, aperture_ps=0, cluster=0, clusters=1):
    asked, wanted, _ = any_frames(count)
    values, back = statuses(count, kind)
    board, programs = build(controller={"clk_hz": clk_hz}, cluster=cluster, clusters=clusters)
    real = 30e6 / xy.half_period(clk_hz)
    async with Chip(dut, CONTROLLER, ppm=ppm, aperture_ps=aperture_ps, clusters=clusters) as chip:
        await chip.load(board, programs)
        model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=real, status=back, late_ns=late_ns)

        def work(link):
            port = xy.Controller(link, cluster=cluster)
            got = []
            for k in range(0, count, 20):
                port.send(asked[k:k + 20])
                got += port.receive(kind=kind)
            got += port.receive(count - len(got), kind)
            port.check_errors()
            return got, port.counts()
        got, counts = await chip.host(work)
        await delay(25e9 / real)
        assert model.frames == wanted, first_difference(model.frames, wanted)
        assert got == values, first_difference(got, values)
        assert counts == (0, 0), counts
        assert model.edges == 20 * count and model.clk.read() == model.sync.read() == 1
        chip.report.clean()
        return model


def first_difference(got, wanted):
    for k, (a, b) in enumerate(zip(got, wanted)):
        if a != b:
            return f"frame {k}: {a}, not {b}"
    return f"{len(got)} frames, not {len(wanted)}"


@cocotb.test()
async def controller_sends_and_reads(dut):
    """2 MHz. All frame types, no pause in the clock while there are frames, the status of every frame, busy neighbours."""
    model = await controller_run(dut, 12 if RTL else 200)
    pauses = [b - a for a, b in zip(model.start_ns, model.start_ns[1:]) if b - a > 10_001]
    assert len(pauses) <= (0 if RTL else 200 // 20), pauses


@cocotb.test(skip=RTL)
async def controller_rates(dut):
    """Slow, the 3.75 MHz that a request of 4 MHz gives, and 10 MHz. The status late by almost the whole period."""
    for clk_hz, kind in ((100_000, "16"), (1_000_000, "old16"), (2_000_000, "18"), (4_000_000, "16"), (10_000_000, "18")):
        period = xy.half_period(clk_hz) * 2 * 1e3 / 60
        for late in (1, period * 0.9998 - 67):
            await controller_run(dut, 40 if clk_hz > 1e6 else 6, clk_hz=clk_hz, late_ns=late, kind=kind, ppm=100, aperture_ps=100)


@cocotb.test(skip=RTL)
async def controller_repeats(dut):
    """repeat=True: CLK never stops, the last frame goes out until there is a new one, and no status is lost in between."""
    board, programs = build(controller={"repeat": True, "first": (1000, 2000)})
    async with Chip(dut, CONTROLLER) as chip:
        await chip.load(board, programs)
        model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=2e6, stops=False, status=[(0x50000, 0x50004)] * 1000)
        await delay(55_000)
        asked, wanted, _ = any_frames(150, seed=5)

        def work(link):
            port = xy.Controller(link)
            port.send(asked)
            port.flush()
            port.clear()
            return port.receive(5)
        got = await chip.host(work)
        await delay(40_000)
        assert got == [(0x4000, 0x4001)] * 5, got
        seen = [f for k, f in enumerate(model.frames) if k == 0 or f != model.frames[k - 1]]
        if len(seen[0]) and seen[0] not in ((frame("position", 1000), frame("position", 2000)),):
            seen = seen[1:]                             # the model began in the middle of a frame
        assert seen == [(frame("position", 1000), frame("position", 2000))] + wanted, first_difference(seen[1:], wanted)
        assert model.frames[-3:] == [wanted[-1]] * 3
        chip.report.violations = [v for v in chip.report.violations if v.time_ns > model.start_ns[0] + 10_100]
        chip.report.clean()


@cocotb.test(skip=RTL)
async def controller_alone(dut):
    """One frame now and then, without the thread that receives: 20 falling edges each, and the lines rest high."""
    board, programs = build(controller={"status": False}, busy=False)
    async with Chip(dut, CONTROLLER) as chip:
        await chip.load(board, programs)
        model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=2e6, drives=False)
        for k in range(1, 6):
            await chip.host(lambda link: (port := xy.Controller(link)).send([(k, 65535 - k)]) or port.flush())
            await delay(13_000 + 777 * k)
            assert model.frames[-1] == (frame("position", k), frame("position", 65535 - k)) and model.edges == 20 * k
            assert model.clk.read() == model.sync.read() == 1
        chip.report.clean()


async def head_run(dut, count, *, clk_hz=2e6, kind="16", cluster=0, clusters=1, aperture_ps=0, gap_ns=0, answers=True, **wires):
    """Frames without a pause, or with one. The host reads them meanwhile. It has queued one status for each, 62 at most."""
    _, sent, wanted = any_frames(count, seed=3)
    values, back = statuses(count if answers else 1, kind)
    board, programs = build(("head",), head={"first": values[0], "kind": kind}, cluster=cluster, clusters=clusters)
    async with Chip(dut, HEAD, aperture_ps=aperture_ps, clusters=clusters) as chip:
        model = ControllerModel(chip, xy.HEAD_PINS, clk_hz=clk_hz, **wires)
        await chip.load(board, programs)
        queued = Event()

        async def talk():
            await queued.wait()
            await model.rest(1000)
            for pair in sent:
                await model.send(*pair)
                if gap_ns:
                    await model.rest(gap_ns)
            await model.rest(1000)

        def work(link):
            port = xy.Head(link, cluster=cluster)
            got = []
            while len(got) < count:
                got += port.receive(max(1, min(count - len(got), port.waiting())))
            port.check_errors()
            return got, port.counts()
        if answers:
            await chip.host(lambda link: xy.Head(link, cluster=cluster).send_status(values[1:], kind))
        queued.set()
        chip.spawn(talk())
        got, counts = await chip.host(work)
        assert got == wanted, first_difference(got, wanted)
        assert counts == (0, 0), counts
        await delay(2e10 / clk_hz)
        back += back[-1:] * (count - len(back))
        assert model.status == back, first_difference(model.status, back)


@cocotb.test()
async def head_receives_and_answers(dut):
    """2 MHz. All frame types without a pause, a new status in each frame, busy neighbours."""
    await head_run(dut, 12 if RTL else 62, ppm=10_000)


@cocotb.test(skip=RTL)
async def head_receives_for_long(dut):
    """Five times the ring at 2 MHz without a pause, while the host reads. The status stays the same."""
    await head_run(dut, 320, ppm=10_000, answers=False)


@cocotb.test(skip=RTL)
async def head_rates(dut):
    """The clock of the controller off, with jitter, with pauses, and up to the 4 MHz of XY2-200."""
    for clk_hz, kind, ppm in ((50_000, "16", 0), (2e6, "old16", -10_000), (2e6, "18", 10_000), (4e6, "18", 10_000), (4e6, "16", 0)):
        await head_run(dut, 60 if clk_hz > 1e6 else 6, clk_hz=clk_hz, kind=kind, ppm=ppm, jitter_ns=10, aperture_ps=100)
    await head_run(dut, 20, gap_ns=1234)


@cocotb.test(skip=RTL)
async def head_window(dut):
    """Data that is right only from 50 ns before the falling edge to 100 ns after it, and wrong the rest of the time."""
    for ppm in range(4):
        await head_run(dut, 30, clk_hz=2e6 * (1 + ppm / 777), window=(SETUP_NS, HOLD_NS), aperture_ps=100)


async def after_damage(dut, damage, *, lost=1, clk_hz=2e6, seed=0, hit=None):
    """Three good frames, then `damage`, then six good ones. No wrong frame may come out as good, and all of the good ones
    come, but the first `lost` after the damage. The same for the status, where one more may be missing.
    hit: a frame that may also come, if the damage did not touch it."""
    values, back = statuses(1, seed=seed + 9)
    board, programs = build(("head",), head={"first": values[0]})
    async with Chip(dut, HEAD) as chip:
        model = ControllerModel(chip, xy.HEAD_PINS, clk_hz=clk_hz)
        await chip.load(board, programs)
        before = [(frame("position", 100 + k), frame("position", 200 + k)) for k in range(3)]
        after = [(frame("position", 1000 + k), frame("position", 2000 + k)) for k in range(6)]
        for pair in before:
            await model.send(*pair)
        assert model.status == back * 3, model.status
        await damage(model)
        model.status.clear()
        for pair in after:
            await model.send(*pair)
        await delay(30_000)
        got, (full, bad) = await chip.host(lambda link: ((port := xy.Head(link)).receive(), port.counts()))
        good = [pair for pair in got if "error" not in (pair[0][0], pair[1][0])]
        if hit and good[3:4] == [tuple(map(xy.decode, hit))]:
            del good[3]
        wanted = [(xy.decode(x), xy.decode(y)) for x, y in before + after]
        assert good[:3] == wanted[:3] and good[3:] in [wanted[3 + k:] for k in range(lost + 1)], (good, bad)
        assert full == 0 and bad <= 60
        # Newson has no check in the status, so what counts is the frame where it is right again.
        assert model.status[lost + 1:] == back * (5 - lost), model.status
        for pair in model.status:
            assert all(v == w or xy.decode_status(v) is None for v, w in zip(pair, back[0])), model.status
        return bad


@cocotb.test(skip=RTL)
async def head_wrong_length(dut):
    """One frame of 1 to 62 bits, and a few in a row. The next good frame is right, and so is the status after it."""
    for length in [n for n in range(1, 63) if n != 20]:
        async def damage(model):
            await model.send(frame("position", 0x1234), frame("position", 0xABCD), length)
        assert await after_damage(dut, damage, lost=0, seed=length) == 1, length
    rng = random.Random(4)
    for k in range(25):
        lengths = [rng.choice((1, 2, 3, 8, 12, 16, 19, 21, 24, 28, 32, 40)) for _ in range(rng.randrange(2, 7))]

        async def several(model):
            for n in lengths:
                await model.send(frame("position", 0x1234), frame("position", 0xABCD), n)
        await after_damage(dut, several, lost=1, seed=k, clk_hz=rng.choice((1e6, 2e6, 3.9e6)))


@cocotb.test(skip=RTL)
async def head_noise(dut):
    """A pulse of 5 to 400 ns on CLK or SYNC in any place of a frame, a clock that stops in the middle, a lost edge."""
    rng = random.Random(6)
    pair = (frame("position", 0x1234), frame("position", 0xABCD))
    for k in range(60):
        async def pulse(model):
            wire = model.clk if k % 2 else model.sync
            at, long = rng.uniform(100, 9500), rng.choice((5, 17, 34, 60, 150, 400))

            async def disturb():
                await delay(at)
                wire.drive(1 - wire.read())
                await delay(long)
                wire.drive(1 - wire.read())
            task = cocotb.start_soon(disturb())
            await model.send(*pair)
            await task
        await after_damage(dut, pulse, seed=k, hit=pair)
    for stop_ns in (1_000, 50_000, 2_000_000):
        async def pause(model):
            for bit in range(7):
                await model.bit(1, 0, 1)
            await model.rest(stop_ns)
        await after_damage(dut, pause, lost=1)


@cocotb.test(skip=RTL)
async def head_refuses(dut):
    """Each of the 8 values of the first three bits with each parity: only the three frame types of the manuals are good."""
    board, programs = build(("head",))
    async with Chip(dut, HEAD) as chip:
        model = ControllerModel(chip, xy.HEAD_PINS)
        await chip.load(board, programs)
        words = [first << 17 | 0x5A5B << 1 | parity for first in range(8) for parity in range(2)]
        for word in words:
            await model.send(word, frame("position", 7))
        got = await chip.host(lambda link: xy.Head(link).receive(16))
        for word, (x, y) in zip(words, got):
            first, odd = word >> 17, bin(word).count("1") % 2
            kind = ("position18" if first >= 4 and odd else "command" if first == 7 else
                    "position" if first == 1 and not odd else "error")
            assert x[0] == kind and y == ("position", 7), (f"{word:020b}", x)


@cocotb.test(skip=RTL)
async def head_ring_full(dut):
    """Nobody reads 100 frames: 63 stay, whole and in order, and 37 are counted. Then it goes on, also while the host reads."""
    board, programs = build(("head",))
    async with Chip(dut, HEAD) as chip:
        model = ControllerModel(chip, xy.HEAD_PINS)
        await chip.load(board, programs)
        for k in range(100):
            await model.send(frame("position", k), frame("position", 1000 + k))
        task = chip.spawn(chip.host(lambda link: ((port := xy.Head(link)).receive(63), port.counts())))
        for k in range(100, 140):
            await model.send(frame("position", k), frame("position", 1000 + k))
        got, _ = await task
        await delay(20_000)
        rest, (lost, bad) = await chip.host(lambda link: ((port := xy.Head(link)).receive(), port.counts()))
        numbers = [x[1] for x, y in got + rest]
        assert all(y[1] == x[1] + 1000 for x, y in got + rest) and numbers[:63] == list(range(63))
        assert numbers == sorted(set(numbers)) and numbers[-1] == 139 and len(numbers) + lost == 140 and not bad, (numbers, lost)


@cocotb.test(skip=RTL)
async def head_stop_and_start(dut):
    """RUN 0 and 1 of both threads in the middle of a frame: right again after one frame."""
    for wait_ns in range(200, 10_400, 850):
        async def restart(model):
            task = cocotb.start_soon(model.send(frame("position", 0x1234), frame("position", 0xABCD)))
            await delay(wait_ns)
            run = await chip_now[0].read(0, 0x600)
            await chip_now[0].write(0, 0x600, run & 3)
            await chip_now[0].write(0, 0x600, run)
            await task
            await model.send(frame("position", 1), frame("position", 1))
        values, back = statuses(1)
        board, programs = build(("head",), head={"first": values[0]})
        async with Chip(dut, HEAD) as chip:
            chip_now = [chip]
            model = ControllerModel(chip, xy.HEAD_PINS)
            await chip.load(board, programs)
            await model.send(frame("position", 5), frame("position", 6))
            await restart(model)
            model.status.clear()
            for k in range(4):
                await model.send(frame("position", k), frame("position", k))
            await delay(20_000)
            got = await chip.host(lambda link: xy.Head(link).receive())
            assert got[-4:] == [(("position", k),) * 2 for k in range(4)] and len(got) in (5, 6), got
            assert model.status[1:] == back * 3, model.status


@cocotb.test()
async def both_ends(dut):
    """A controller and a head in one chip, on the same wires, at 2 MHz. On the RTL with two clusters, in the second one."""
    clusters = int(os.getenv("CLUSTERS", "1"))
    cluster = clusters - 1
    asked, wanted, told = any_frames(12 if RTL else 60, seed=8)
    values, _ = statuses(len(asked), "18")
    board, programs = build(("controller", "head"), clusters=clusters, cluster=cluster, head={"first": values[0], "kind": "18"})
    async with Chip(dut, {**CONTROLLER, **HEAD}, clusters=clusters) as chip:
        await chip.load(board, programs)

        def work(link):
            head, port = xy.Head(link, cluster=cluster), xy.Controller(link, cluster=cluster)
            head.send_status(values[1:], "18")
            port.send(asked)
            result = port.receive(len(asked), "18"), head.receive(len(asked)), head.counts(), port.counts()
            head.check_errors()
            port.check_errors()
            return result
        got, heard, *counts = await chip.host(work)
        assert heard == told, first_difference(heard, told)
        assert got == values, first_difference(got, values)
        assert counts == [(0, 0), (0, 0)], counts


def no_change(board):
    pass


def wrong_word(thread, old, new):
    """The same program with another text in one place."""
    def change(board):
        data = board.page(thread)
        board.drop_thread(thread)
        source = (xy.HERE / "send.s").read_text()
        assert source.count(old) == 1
        board.thread(thread, assemble(source.replace(old, new), "send.s"), data=data)
    return change


def wrong_unit(folder, old, new):
    """The same eFPGA with another text in one place."""
    def change(board):
        unit = dict(board._units[0, 0])
        source = (xy.HERE / "controller.v").read_text()
        assert source.count(old) == 1
        path = Path(folder) / "broken.v"
        path.write_text(source.replace(old, new))
        board.drop_line_unit(0)
        board.line_unit(0, fabric=path, **{k: v for k, v in unit.items() if k != "cfg"})
    return change


@cocotb.test(skip=RTL)
async def planted_errors(dut):
    """Faults in the program and in the eFPGA. The model of the head notices each one, and each rule of it is broken once."""
    good = [(frame("position", 0x1234), frame("position", 0x4321)), (frame("position", 0x8000), frame("position", 1))]
    with TemporaryDirectory() as folder:
        cases = [
            (no_change, None, None),
            (wrong_word(0, "ld    r0, [r4+1]", "ld    r0, [r4]"), None, None),          # a wrong word: PARITY or wrong data
            (wrong_word(0, "st    r3, LU.TXC", "st    r5, LU.TXC"), None, None),        # SYNC never low: no frame
            (wrong_unit(folder, "LIMIT(3)", "LIMIT(2)"), "LENGTH", None),               # SYNC one bit early
            (wrong_unit(folder, "x <= x_next;", "x <= ~x_next;"), "TYPE", None),
            (wrong_unit(folder, "x <= x_next;", "x <= x_next | parity;"), "PARITY", None),
            (wrong_unit(folder, "{y, x, ~latch, started & ~low}", "{y, x, ~latch, low}"), "T-DH", None),      # CLK inverted
            (wrong_unit(folder, "if (second) begin", "if (~second) begin"), "T-DH", None),
            (no_change, "T-CLK", 2.5e6),
            (no_change, "T-HIGH", 1.9e6), (no_change, "T-LOW", 1.9e6), (no_change, "T-DS", None),
        ]
        for change, rule, clk_hz in cases:
            board, programs = build(busy=False, controller={"status": False})
            change(board)
            async with Chip(dut, CONTROLLER) as chip:
                await chip.load(board, programs)
                model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=clk_hz or 2e6, drives=False)
                model.setup += 201 * (rule == "T-DS")       # the chip gives 250 ns
                await chip.host(lambda link: xy.Controller(link).send([(0x1234, 0x4321), (0x8000, 1)]))
                await delay(30_000)
                rules = {v.rule for v in chip.report.violations}
                if change is no_change and not rule:
                    assert model.frames == good and not rules, rules
                else:
                    assert (rule in rules) if rule else model.frames != good, f"{rule} was not noticed, only {sorted(rules)}"


@cocotb.test(skip=RTL)
async def controller_stop_and_start(dut):
    """RUN 0 and 1 of both threads in the middle of a frame: it is not finished, and the next ones go out whole."""
    for wait_ns in range(300, 10_300, 700):
        board, programs = build()
        async with Chip(dut, CONTROLLER) as chip:
            await chip.load(board, programs)
            clk, start = chip.wire(xy.CONTROLLER_PINS["clk"]), None
            task = chip.spawn(chip.host(lambda link: xy.Controller(link).send([(0x1234, 0xABCD)])))
            await clk.falling()
            await task
            await delay(wait_ns)
            run = await chip.read(0, 0x600)
            await chip.write(0, 0x600, run & 12)
            await delay(1000)
            await chip.write(0, 0x600, run)
            await delay(15_000)
            model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=2e6, status=[(0x50000, 0x50004)] * 9)

            def work(link):
                port = xy.Controller(link)
                port.clear()
                port.send([(k, k) for k in range(5)])
                return port.receive(5)
            got = await chip.host(work)
            await delay(5000)
            assert model.frames[-5:] == [(frame("position", k),) * 2 for k in range(5)], model.frames
            assert got == [(0x4000, 0x4001)] * 5, got
            chip.report.clean()


@cocotb.test(skip=RTL)
async def restart_old_events(dut):
    """Stop and start both threads with old MAIL0, LU.RXF and LU.EV0: no lost/BAD frame and no ERR2 overrun."""
    from quartet import isa

    # 1. Unread LU.RXD (LU.RXF + rfull) across a joint stop/start must not raise ERR2.OVERRUN.
    board, programs = build(busy=False)
    async with Chip(dut, CONTROLLER, host_hz=None) as chip:
        await chip.load(board, programs)
        await chip.stop(1)
        await chip.host(lambda link: xy.Controller(link).send([(100, 200)]))
        await delay(15_000)
        flags = await chip.read(0, isa.sys_address("FLAGS"))
        assert flags & 0x0600 == 0x0600, f"expected LU0.RXF and LU0.EV0 set, FLAGS={flags:04x}"
        await chip.stop(0)
        await chip.write(0, isa.sys_address("ERR2"), 0x3F)       # clear any pre-restart overrun
        assert await chip.read(0, isa.sys_address("ERR2")) == 0
        await chip.write(0, 0x600, 3)
        await delay(1_000)
        model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=2e6, status=[(0x50000, 0x50004)] * 10)
        await chip.host(lambda link: ((port := xy.Controller(link)).clear(), port.send([(1, 2), (3, 4)])))
        await delay(30_000)
        got, counts = await chip.host(lambda link: (
            (port := xy.Controller(link)).receive(),
            port.counts(),
            port.check_errors(),
        )[:2])
        assert got == [(0x4000, 0x4001)] * 2, got
        assert counts == (0, 0), counts
        assert len(model.frames) == 2
        chip.report.clean()

    # 2. Old MAIL0 with LU.RXF and LU.EV0 on threads=(1, 0): receive.s must wait for send.s to reset LU.
    board, programs = build(busy=False, controller={"threads": (1, 0)})
    async with Chip(dut, CONTROLLER, host_hz=None) as chip:
        await chip.load(board, programs)
        await chip.stop(0)
        await chip.stop(1)
        await chip.start(1)                                     # send.s raises MAIL0 on stopped thread 0
        await chip.host(lambda link: xy.Controller(link, threads=(1, 0)).send([(100, 200)]))
        await delay(15_000)                                     # frame completes: LU0.RXF and LU0.EV0 set
        await chip.stop(1)
        await chip.write(0, isa.sys_address("ERR2"), 0x3F)       # clear any pre-restart overrun
        assert await chip.read(0, isa.sys_address("ERR2")) == 0
        flags = await chip.read(0, isa.sys_address("FLAGS"))
        assert flags & 0x0601 == 0x0601, f"expected t0 MAIL0 + LU0.RXF + LU0.EV0, FLAGS={flags:04x}"
        await chip.write(0, 0x600, 3)                           # start both threads together
        await delay(1_000)
        model = HeadModel(chip, xy.CONTROLLER_PINS, clk_hz=2e6, status=[(0x50000, 0x50004)] * 10)
        await chip.host(lambda link: ((port := xy.Controller(link, threads=(1, 0))).clear(), port.send([(1, 2), (3, 4)])))
        await delay(30_000)
        got, counts = await chip.host(lambda link: (
            (port := xy.Controller(link, threads=(1, 0))).receive(),
            port.counts(),
            port.check_errors(),
        )[:2])
        assert got == [(0x4000, 0x4001)] * 2, got
        assert counts == (0, 0), counts
        assert len(model.frames) == 2
        chip.report.clean()
