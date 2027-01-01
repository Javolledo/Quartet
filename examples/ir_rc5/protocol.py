"""Tests of RC-5. The other end is written here from the data sheet of the SAA3010 and the limits of ST AN4834, and
knows nothing of the chip. The host side is ir_rc5.py, as with the real chip."""
import os
import random
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange

import ir_rc5 as lib
from bench import Chip
from common import Report, Timebase, delay
from quartet.asm import assemble
from quartet.board import Board
from quartet.fabric import compile_file

HERE = Path(__file__).parent
MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
LED, DATA, RX = "uo0", "uio0", "ui3"
ROUTES = {LED: 0, DATA: 1, RX: 2}
SLOW = 3_600_000                # a clock of the chip for long tests: the same program, 17 times fewer clocks
FAST = int(os.environ.get("HZ", 60_000_000 if MODEL else SLOW))     # HZ=60000000 on the RTL: 3 minutes for a frame

# The standard. Times in ns
CYCLE = 1e9 / 36_000
HALF = 32 * CYCLE               # 888.9 us
BIT = 2 * HALF
REPEAT = 64 * BIT               # 113.8 ms
CYCLE_LIMITS = 27_233, 28_349                       # AN4834, table 1
HALF_LIMITS, FULL_LIMITS = (640e3, 1140e3), (1340e3, 2220e3)
REPEAT_LIMITS = 108.089e6, 119.467e6
CLOCK = 50_000                  # ppm: the message time of the same table is 24.889 ms +-5 %


def now():
    return get_sim_time("ns")


def frame_bits(address, command, toggle):
    """S1, S2 (command bit 6 inverted, RC-5X), toggle, address and command, highest bit first."""
    return [1, 1 - (command >> 6)] + [toggle] + [address >> i & 1 for i in (4, 3, 2, 1, 0)] \
        + [command >> i & 1 for i in (5, 4, 3, 2, 1, 0)]


def half_bits(bits):
    """1 is a burst. A 0 has it in the first half, a 1 in the second."""
    return [level for bit in bits for level in ((0, 1) if bit else (1, 0))]


class Remote:
    """A remote control, and the infrared receiver behind it if carrier is False. Its clock is off by ppm."""

    def __init__(self, wire, ppm=0, carrier=False, duty=1 / 4, active=0, stretch=0.0, jitter=0.0, seed=1):
        """stretch: ns that every burst lasts longer than it should, or shorter if it is negative. jitter: +-ns."""
        self.wire, self.time = wire, Timebase(ppm=ppm)
        self.carrier, self.duty, self.active, self.stretch, self.jitter = carrier, duty, active, stretch, jitter
        self.random = random.Random(seed)
        self.light(0)

    def light(self, on):
        self.wire.drive(self.active if on else 1 - self.active)

    async def play(self, levels, unit=HALF):
        """A list of levels of one unit each. Ends idle."""
        runs, last = [], 0
        for level in levels:
            if runs and runs[-1][0] == level:
                runs[-1][1] += unit
            else:
                runs.append([level, unit])
        for i, (level, length) in enumerate(runs):
            moved = self.random.uniform(-self.jitter, self.jitter) + (0 if level else self.stretch)
            if i == len(runs) - 1 or i == 0 and not level:
                moved = 0 if not level else self.stretch
            await self.burst(level, length + moved - last)
            last = moved
        self.light(0)

    async def burst(self, level, length):
        if not (level and self.carrier):
            self.light(level)
            await self.time.wait(length)
            return
        for _ in range(round(length / CYCLE)):
            self.light(1)
            await self.time.wait(self.duty * CYCLE)
            self.light(0)
            await self.time.wait((1 - self.duty) * CYCLE)

    async def send(self, frames, period=None):
        for frame in frames:
            await self.play(half_bits(frame_bits(*frame)))
            await self.time.wait((period or 20 * BIT) - 14 * BIT)


class Listener:
    """Keeps the edges of a wire, and then reads the frames in them and checks each time against the standard."""

    def __init__(self, chip, name, carrier, active, report=None):
        self.wire, self.carrier, self.active = chip.wire(name), carrier, active
        self.report = report or chip.report
        self.edges = []
        self.raw = []
        self.task = chip.spawn(self.run(chip))

    async def run(self, chip):
        await delay(10)                         # the pulls settle
        level = False
        while True:
            value = self.wire.read() == self.active
            if value != level:
                self.edges.append((now(), value))
                self.raw.append(round(now() * 1000 - chip.start_ps))
            level = value
            await ValueChange(self.wire.wire)

    def bursts(self):
        """(start, end) of each burst. With carrier a burst is all the pulses less than two cycles apart."""
        edges = self.edges[:len(self.edges) & ~1]
        pulses = [(a, b) for (a, _), (b, _) in zip(edges[::2], edges[1::2])]
        if not self.carrier:
            return pulses
        bursts, group = [], []
        for pulse in pulses + [(float("inf"), 0)]:
            if group and pulse[0] - group[-1][0] > 2 * CYCLE:
                bursts.append(self.one_burst(group))
                group = []
            group.append(pulse)
        return bursts

    def one_burst(self, pulses):
        for (a, b), (c, _) in zip(pulses, pulses[1:]):
            self.report.at_least("RC5-CARRIER", c - a, CYCLE_LIMITS[0])
            self.report.at_most("RC5-CARRIER", c - a, CYCLE_LIMITS[1])
        for a, b in pulses:
            self.report.at_least("RC5-DUTY", (b - a) / CYCLE, 0.245)
            self.report.at_most("RC5-DUTY", (b - a) / CYCLE, 0.34)
        if len(pulses) not in (32, 64):
            self.report.add("RC5-CYCLES", f"a burst of {len(pulses)} cycles, and not 32 or 64")
        return pulses[0][0], pulses[0][0] + len(pulses) * CYCLE

    def frames(self, repeats=True, tolerance=0.02):
        """[(address, command, toggle)]. tolerance: of a sender, for which the carrier has to fit too."""
        found, group = [], []
        for burst in self.bursts() + [(float("inf"), 0)]:
            if group and burst[0] - group[-1][1] > 3 * BIT:
                found.append(group)
                group = []
            group.append(burst)
        if repeats:
            for a, b in zip(found, found[1:]):
                self.report.at_least("RC5-REPEAT", b[0][0] - a[0][0], REPEAT_LIMITS[0])
                self.report.at_most("RC5-REPEAT", b[0][0] - a[0][0], REPEAT_LIMITS[1])
        return [frame for frame in (self.one_frame(group, tolerance) for group in found) if frame]

    def one_frame(self, bursts, tolerance):
        edges = [t for burst in bursts for t in burst]
        for a, b in zip(edges, edges[1:]):
            length = (b - a) / HALF
            if min(abs(length / 1 - 1), abs(length / 2 - 1)) > tolerance:
                self.report.add("RC5-HALF", f"{(b - a) / 1000:.1f} us between two edges")
        middle = [edges[0] + (i - 0.5) * HALF for i in range(28)]           # the first half bit is silence
        levels = [int(any(a <= t < b for a, b in bursts)) for t in middle]
        bits = []
        for first, second in zip(levels[::2], levels[1::2]):
            if first == second:
                self.report.add("RC5-CODE", f"bit {len(bits) + 1} has two equal halves")
                return None
            bits.append(second)
        if edges[-1] > edges[0] + 27.5 * HALF or bits[0] != 1:
            self.report.add("RC5-CODE", "not 14 bits with a start bit")
            return None
        number = int("".join(map(str, bits)), 2)
        return number >> 6 & 31, number & 63 | (1 - bits[1]) << 6, bits[2]


class Bench:
    def __init__(self, chip, hz=60_000_000, active="low", **settings):
        self.chip, self.settings = chip, dict(hz=hz, active=active, **settings)
        self.level = int(active == "high")
        chip.pull(DATA, 1 - self.level)
        chip.pull(RX, 1 - self.level)
        self.led = Listener(chip, LED, True, 1)
        self.data = Listener(chip, DATA, False, self.level)

    def remote(self, **how):
        return Remote(self.chip.wire(RX, 0), active=self.level, **how)

    async def load(self, board=None):
        board = board or Board()
        lib.add(board, pins=(LED, DATA, RX), **self.settings)
        await self.chip.load(board)
        self.port = await self.host_new()
        return self

    async def host_new(self):
        return await self.chip.host(lambda link: lib.Rc5(link))

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.port, method)(*args))


def chip_at(dut, hz=60_000_000, **more):
    return Chip(dut, ROUTES, hz=hz, host_hz=8_000_000 if hz == 60_000_000 else hz / 8, **more)


# first and last bit of each field, both values of the last bit of the frame, RC-5X
FRAMES = [(5, 53, 0), (0, 0, 1), (31, 63, 1), (20, 64, 0), (10, 127, 1), (1, 32, 0)]


@cocotb.test()
async def send(dut):
    """The LED and the wire without carrier, at the rate of the standard."""
    frames = FRAMES if MODEL else FRAMES[:1]
    async with chip_at(dut, FAST) as chip:
        bench = await Bench(chip, hz=FAST).load()
        await bench.host("send", frames)
        await delay((len(frames) - 1) * REPEAT + 15 * BIT)
        assert bench.led.frames() == frames and bench.data.frames() == frames
        assert all(abs(a[0] - b[0]) < 400 for a, b in zip(bench.led.bursts(), bench.data.bursts()))
        chip.report.clean()


@cocotb.test()
@cocotb.parametrize(carrier=[False, True])
async def receive(dut, carrier):
    """From an infrared receiver, and the bursts themselves."""
    frames = FRAMES if MODEL else FRAMES[2:3] if FAST > SLOW else FRAMES[2:5]
    async with chip_at(dut, FAST) as chip:
        bench = Bench(chip, hz=FAST)
        remote = bench.remote(carrier=carrier)
        await bench.load()
        await remote.send(frames)
        assert await bench.host("receive") == frames
        assert await bench.host("lost") == (0, 0)
        chip.report.clean()


async def both(dut, hz, chip_ppm=0, sent=FRAMES, heard=FRAMES[::-1], settings={}, **how):
    """Sends and receives at the same time. The two directions slide past each other."""
    async with chip_at(dut, hz, ppm=chip_ppm) as chip:
        bench = Bench(chip, hz=hz, **settings)
        remote = bench.remote(**how)
        await bench.load()
        await bench.host("send", sent)
        end = now() + (len(sent) - 1) * REPEAT + 15 * BIT
        await remote.send(heard, period=30 * BIT)
        await delay(max(1, end - now()))
        assert await bench.host("receive") == heard and await bench.host("lost") == (0, 0)
        assert bench.led.frames() == sent and bench.data.frames() == sent
        chip.report.clean()


@cocotb.test()
async def both_ways(dut):
    """The slowest clock of the chip: the thread has the fewest instructions for a sample."""
    some = FRAMES[3:5]
    await both(dut, SLOW, sent=FRAMES if MODEL else some, heard=FRAMES[::-1] if MODEL else some, carrier=True)


@cocotb.test(skip=model_only)
@cocotb.parametrize((("ppm", "chip_ppm", "stretch", "carrier", "active"), [
    (CLOCK, -100, 160e3, False, "low"), (CLOCK, -100, -160e3, False, "high"),
    (-CLOCK, 100, 160e3, False, "high"), (-CLOCK, 100, -160e3, False, "low"),
    (20_000, -100, 0, True, "low"), (-20_000, 100, 0, True, "high")]))
async def limits(dut, ppm, chip_ppm, stretch, carrier, active):
    """All at once: the remote 5 % off (with carrier 2 %, which is what the carrier may be), the bursts longer and
    shorter as an infrared receiver makes them (6 cycles), 30 us of jitter, both directions, the chip 100 ppm off."""
    await both(dut, 60_000_000, chip_ppm, settings=dict(active=active, duty=1 / 3), ppm=ppm, stretch=stretch,
               jitter=0 if carrier else 30e3, carrier=carrier, duty=1 / 3 if ppm > 0 else 1 / 4)


@cocotb.test(skip=model_only)
async def every_edge(dut):
    """Each half and each whole bit as short and as long as AN4834 allows: the four corners, then any mixture."""
    rng = random.Random(3)
    corners = [(a, b) for a in HALF_LIMITS for b in FULL_LIMITS]
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW)
        remote = bench.remote()
        await bench.load()
        sent = []
        for turn in range(40):
            frame = rng.randrange(32), rng.randrange(128), rng.randrange(2)
            sent.append(frame)
            half, full = corners[turn % 4]
            for level, count in runs(half_bits(frame_bits(*frame))[1:]):
                if turn >= 8:
                    half, full = rng.choice(HALF_LIMITS), rng.choice(FULL_LIMITS)
                remote.light(level)
                await delay(half if count == 1 else full)
            remote.light(0)
            await delay(5 * BIT)
        assert await bench.host("receive") == sent and await bench.host("lost") == (0, 0)


def runs(levels):
    found = []
    for level in levels:
        if found and found[-1][0] == level:
            found[-1][1] += 1
        else:
            found.append([level, 1])
    return found


@cocotb.test(skip=model_only)
async def not_a_frame(dut):
    """What the standard does not name is refused and counted, and the frame after it is good."""
    good = half_bits(frame_bits(21, 42, 1))
    wrong = {"13 bits": (good[:26], HALF), "15 bits": (good + [1, 0], HALF), "16 bits": (good + [0, 1, 0, 1], HALF),
             "a pulse": ([1], HALF), "a long burst": ([1] * 90, HALF),
             "NEC": ([1] * 16 + [0] * 8 + [1, 0] * 33, 562.5e3),
             "too fast": (good, 560e3), "too slow": (good, 1260e3), "RC-6": ([1] * 6 + [0] * 2 + good, 444.4e3)}
    for i in range(14):
        for pair in ([0, 0], [1, 1]):
            wrong[f"bit {i + 1} is {pair}"] = good[:2 * i] + pair + good[2 * i + 2:], HALF
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW)
        remote = bench.remote()
        await bench.load()
        for n, (name, (levels, unit)) in enumerate(wrong.items()):
            before = (await bench.host("lost"))[1]
            await remote.play(levels, unit)
            await delay(3 * BIT)
            got, after = await bench.host("receive"), (await bench.host("lost"))[1]
            assert got == [] and after > before, (name, got, before, after)
            await remote.send([(n % 32, n, n % 2)])
            assert await bench.host("receive") == [(n % 32, n, n % 2)], name


@cocotb.test(skip=model_only)
async def disturbance(dut):
    """One disturbance of any length in any place, light or no light: never a wrong frame, and the next one is good."""
    rng, spoilt = random.Random(5), 0
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW)
        remote = bench.remote()
        await bench.load()
        for turn in range(300):
            first, second = [(rng.randrange(32), rng.randrange(128), rng.randrange(2)) for _ in range(2)]
            levels = half_bits(frame_bits(*first))
            lead = 6 * HALF
            points = [lead + i * HALF for i in range(1, 28) if levels[i] != levels[i - 1]]
            if len(points) % 2:
                points.append(lead + 28 * HALF)
            start = rng.uniform(0, lead + 29 * HALF)
            end = start + 10 ** rng.uniform(3, 6.6)             # 1 us to 4 ms
            light = turn % 2
            await play_disturbed(remote, points, start, end, light, max(lead + 28 * HALF, end) + 4 * BIT)
            await remote.send([second])
            got = await bench.host("receive")
            assert got in ([first, second], [second]), (turn, first, second, got, start / HALF, end / HALF, light)
            spoilt += got == [second]
        print(f"{spoilt} of 300 frames lost", flush=True)
        assert 50 < spoilt < 280


async def play_disturbed(remote, points, start, end, light, total):
    """points: where the level changes, from idle. Between start and end it is `light`."""
    times = sorted({*points, start, end, total})
    at = 0
    for a in times:
        await delay(a - at)
        at = a
        level = light if start <= a < end else sum(p <= a for p in points) & 1
        remote.light(level if a < total else 0)


@cocotb.test(skip=model_only)
async def noise(dut):
    """A spike of up to 80 us in every half bit and in the silence, as under a lamp: nothing is lost. Not at the edges:
    disturbance() has those."""
    rng = random.Random(8)
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW)
        remote = bench.remote()
        await bench.load()
        for frame in FRAMES * 3:
            levels = half_bits(frame_bits(*frame)) + [0] * 12
            for level in levels:
                a, b = rng.uniform(150e3, 700e3), rng.uniform(1e3, 80e3)
                remote.light(level)
                await delay(a)
                remote.light(1 - level)
                await delay(b)
                remote.light(level)
                await delay(HALF - a - b)
        assert await bench.host("receive") == FRAMES * 3 and await bench.host("lost") == (0, 0)


@cocotb.test(skip=model_only)
async def held_key(dut):
    """press(): the same toggle while the key is held, the other one for the next press. 64 bit times from one
    frame to the next, also when the ring of 32 has to wait."""
    async with chip_at(dut, SLOW) as chip:
        bench = await Bench(chip, hz=SLOW).load()
        await bench.host("press", 0, 16, 33)
        await bench.host("press", 0, 16, 2)
        await bench.host("flush")
        assert bench.led.frames() == [(0, 16, 0)] * 33 + [(0, 16, 1)] * 2 == bench.data.frames()
        chip.report.clean()


@cocotb.test(skip=model_only)
async def full_ring(dut):
    """Nobody reads: 64 frames are kept, the rest are counted, and after a read new ones come in."""
    frames = [(i % 32, i, i % 2) for i in range(70)]
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW)
        remote = bench.remote()
        await bench.load()
        await remote.send(frames)
        assert await bench.host("waiting") == 64 and await bench.host("lost") == (6, 0)
        assert await bench.host("receive", 10) == frames[:10]
        reader = chip.spawn(bench.host("receive", 54 + 30))         # while they come
        await remote.send(frames[:30])
        assert await reader == frames[10:64] + frames[:30] and await bench.host("lost") == (6, 0)


@cocotb.test(skip=model_only)
@cocotb.parametrize(after=[0.5, 6.3, 12.2, 30])
async def restart(dut, after):
    """RUN 0 and 1 in a frame, `after` bit times from the start. The frame that was cut is sent again, whole, after a
    silence; one that had left is not."""
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW)
        remote = bench.remote()
        await bench.load()
        bench.data.report = Report()                                # the cut frame breaks its rules
        await bench.host("send", FRAMES[:2])
        heard = chip.spawn(remote.send(FRAMES[2:3]))
        await delay(after * BIT)
        await chip.stop(0)
        await delay(20e3)
        await chip.start(0)
        await heard
        await delay(2.2 * REPEAT)
        assert bench.data.frames(repeats=False)[-2:] == FRAMES[:2], bench.data.frames(repeats=False)
        assert len(bench.data.frames(repeats=False)) == 2
        await remote.send(FRAMES[3:5])
        assert (await bench.host("receive"))[-2:] == FRAMES[3:5]


async def edges_of_run(dut, busy):
    async with chip_at(dut) as chip:
        bench = Bench(chip)
        remote = bench.remote(carrier=True)
        board = Board()
        program = lib.add(board, pins=(LED, DATA, RX))
        # The frames are in the ring before the thread starts, so the start is the only write of the host that counts.
        data = {word: 0 for word in range(lib.VARIABLES)}
        data.update({lib.TX_HEAD: 2, lib.WORDS: 8, lib.TXC: 15})
        for i, frame in enumerate(FRAMES[:2]):
            data.update(enumerate(lib.halves(lib.encode(*frame)), lib.TX_RING + 2 * i))
        board.drop_thread(0)
        board.thread(0, program, data=data, start=False)
        if busy:
            code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
            for thread in (1, 2, 3):
                board.thread(thread, code, group=1)
        await chip.load(board)

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)
        await delay(3e6 - (now() - chip.start_ps / 1000))           # after either load
        await chip.start(0)
        heard = chip.spawn(remote.send(FRAMES[2:4]))
        if busy:
            reader = chip.spawn(read_all_the_time())
        await delay(REPEAT + 15 * BIT)
        await heard
        if busy:
            reader.cancel()
            await delay(20e3)
        port = await bench.host_new()
        got = await chip.host(lambda _: port.receive())
        assert bench.led.frames() == FRAMES[:2] and got == FRAMES[2:4]
        chip.report.clean()
        return bench.led.raw + bench.data.raw


@cocotb.test(skip=model_only)
async def neighbours(dut):
    """The pins move in the same picosecond with and without three busy threads and a busy host."""
    alone = await edges_of_run(dut, False)
    crowded = await edges_of_run(dut, True)
    assert len(alone) > 1000 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test()
async def planted_send(dut):
    """Planted error: the program takes the clock of the chip for 3 % faster than it is. The checker notices."""
    async with chip_at(dut, SLOW) as chip:
        bench = await Bench(chip, hz=SLOW * 1.03).load()
        bench.led.report = Report()
        await bench.host("send", FRAMES[:1])
        await delay(16 * BIT)
        bench.led.frames()
        rules = {v.rule for v in bench.led.report.violations}
        assert "RC5-CARRIER" in rules, rules
        print("caught:", sorted(rules), flush=True)


@cocotb.test(skip=model_only)
async def planted_receive(dut):
    """Planted error: the input is active low and the program is told that it is high. No frame comes out."""
    async with chip_at(dut, SLOW) as chip:
        bench = Bench(chip, hz=SLOW, active="high")
        bench.level = 0
        chip.pull(RX, 1)
        remote = bench.remote()
        await bench.load()
        await remote.send(FRAMES)
        assert await bench.host("receive") == []


@cocotb.test(skip=model_only)
@cocotb.parametrize(rule=["RC5-CARRIER", "RC5-DUTY", "RC5-CYCLES", "RC5-REPEAT", "RC5-HALF", "RC5-CODE", None])
async def checker(dut, rule):
    """Each rule of the checker, broken once on purpose by the remote. None: a good remote breaks no rule."""
    async with chip_at(dut, SLOW) as chip:
        chip.pull(RX, 0)
        report = Report()
        listener = Listener(chip, RX, rule not in ("RC5-HALF", "RC5-CODE"), 1, report)
        remote = Remote(chip.wire(RX, 0), active=1, carrier=listener.carrier,
                        ppm=-30_000 if rule == "RC5-CARRIER" else 0, duty=0.4 if rule == "RC5-DUTY" else 0.25,
                        stretch={"RC5-CYCLES": CYCLE, "RC5-HALF": 30e3}.get(rule, 0))
        if rule == "RC5-CODE":
            good = half_bits(frame_bits(5, 53, 0))
            await remote.play(good[:14] + [1, 1] + good[16:])       # between a 0 and a 1: no burst is too long
        else:
            await remote.send(FRAMES[:2], period=70 * BIT if rule == "RC5-REPEAT" else 64 * BIT)
        frames = listener.frames()
        rules = {v.rule for v in report.violations}
        # a carrier 3 % off also makes the half bits and the frame longer, and a cycle too many its half bit
        others = {"RC5-CARRIER": {"RC5-HALF", "RC5-CODE"}, "RC5-CYCLES": {"RC5-HALF"}}.get(rule, set())
        assert rules == ({rule} | others if rule else set()), (rule, rules)
        assert rule or frames == FRAMES[:2], frames


@cocotb.test(skip=model_only)
async def refused(dut):
    """What add() and send() do not take."""
    for wrong, says in ((dict(hz=1_000_000), "3600000"), (dict(hz=200_000_000), "147420000"),
                        (dict(period=60), "multiple"), (dict(period=32), "multiple"), (dict(duty=0.5), "duty"),
                        (dict(active=0), "low"),
                        (dict(pins=("uo0", "ui3")), "led, data, rx"), (dict(pins=("uo0", "uio0", "uo1")), "rx one of"),
                        (dict(threads=(4,)), "0 to 3"), (dict(unit=2), "0 or 1")):
        try:
            lib.add(Board(), **wrong)
        except ValueError as error:
            assert says in str(error), (wrong, str(error))
        else:
            raise AssertionError(f"accepted: {wrong}")
    for wrong in ((32, 0, 0), (0, 128, 0), (0, 0, 2), (-1, 0, 0)):
        try:
            lib.encode(*wrong)
        except ValueError:
            continue
        raise AssertionError(f"accepted: {wrong}")


@cocotb.test(skip=model_only)
async def elsewhere(dut):
    """Another thread with the other line unit, another group, other pins. And without an input nothing is received."""
    async with Chip(dut, {"uo5": 0, "ui6": 1}, hz=SLOW, host_hz=SLOW / 8) as chip:
        chip.pull("ui6")
        led, remote = Listener(chip, "uo5", True, 1), Remote(chip.wire("ui6", 0))
        board = Board()
        lib.add(board, threads=(3,), unit=0, group=2, pins=("uo5", None, "ui6"), hz=SLOW)
        lib.add(board, threads=(0,), unit=1, group=1, pins=(None, None, None), hz=SLOW)
        await chip.load(board)
        port = await chip.host(lambda link: lib.Rc5(link, thread=3, unit=0))
        other = await chip.host(lambda link: lib.Rc5(link))
        await chip.host(lambda _: port.send(FRAMES[:2]))
        await remote.send(FRAMES[2:])
        await delay(REPEAT + 16 * BIT - 4 * 20 * BIT)
        assert await chip.host(lambda _: port.receive()) == FRAMES[2:] and led.frames() == FRAMES[:2]
        assert await chip.host(lambda _: (other.waiting(), other.lost())) == (0, (0, 0))
        chip.report.clean()


def readme_text():
    return " ".join((HERE / "README.md").read_text().split())


@cocotb.test(skip=model_only)
async def readme_numbers(dut):
    """The sizes that README.md states."""
    sizes = (int(compile_file(HERE / "ir_rc5.v").report.split("/")[0]), len(lib.add(Board()).words),
             lib.VARIABLES + 2 * lib.TX_SIZE + lib.RX_SIZE)
    for claim in ("%d LUTs, %d program words, %d data words" % sizes, "%d frames to send, %d received" % (32, 64)):
        assert claim in readme_text(), claim


@cocotb.test(skip=model_only)
async def readme(dut):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with chip_at(dut) as chip:
        bench = Bench(chip)
        remote = bench.remote()
        printed = []

        async def answer():
            await chip.wire(DATA).falling()
            await remote.send([(0, 12, 1)])
        chip.spawn(answer())
        await chip.host(lambda link: exec(code, {"link": link, "print": lambda *a: printed.append(a)}))
        assert printed == [(0, 12, 1)], printed
        await delay(2 * REPEAT)
        assert bench.led.frames() == [(5, 53, 0), (5, 53, 0), (5, 54, 1)]
        chip.report.clean()
