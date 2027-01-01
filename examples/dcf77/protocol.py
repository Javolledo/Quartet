"""Tests of DCF77 against station.py. The host side is dcf77.py, as with the real chip.

A minute of the wire is 3,600 million clocks at 60 MHz, 7 minutes for the model. So the wire keeps its real times and
the chip runs at 60 kHz, the lowest clock that the programs allow. `at_60_mhz` has the real clock for some seconds,
and DCF77_FULL=1 adds `whole_minute`, a whole minute of it in both directions. The RTL does 9,000 clocks in a second of
the computer, so there a minute is cut after some pulses, unless DCF77_FULL=1.
"""
import datetime
import os
import random
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time

import dcf77 as lib
import station as far
from bench import Chip
from common import Report, delay
from quartet.asm import assemble
from quartet.board import Board

HERE = Path(__file__).parent
MODEL = os.environ.get("CHIP", "model") == "model"
FULL = bool(os.getenv("DCF77_FULL"))
SLOW, SECOND = 60_000, 1e9
OUT, IN = "uio0", "ui3"
WHEN = datetime.datetime(2027, 3, 28, 1, 59)


def minute_of(when, **more):
    return lib.Minute(when.year % 100, when.month, when.day, when.hour, when.minute, **more)


def later(when, minutes):
    return when + datetime.timedelta(minutes=minutes)


class Bench:
    """One side of DCF77 on the chip, at `hz` clocks in a second of the wire."""

    def __init__(self, dut, role, *, hz=SLOW, clock=None, routes=None, clusters=1, **settings):
        self.role, self.hz, self.settings = role, hz, dict(settings, hz=hz)
        self.clock = clock or hz
        self.pin = settings.get("pins", (OUT,) if role == "send" else (IN,))[0]
        self.second = SECOND * hz / self.clock
        self.chip = Chip(dut, routes or {self.pin: 0}, hz=self.clock, host_hz=min(8_000_000, self.clock / 6),
                         clusters=clusters)

    async def __aenter__(self):
        await self.chip.__aenter__()
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    def listener(self, report=None):
        ear = far.Listener(self.chip.wire(self.pin), report or self.chip.report, second_ns=self.second,
                           invert=self.settings.get("invert", False))
        self.chip.spawn(ear.run())
        return ear

    def station(self, **options):
        return far.Station(self.chip.wire(self.pin, 0), invert=self.settings.get("invert", False), **options)

    async def load(self, board=None, **data):
        board = board or Board(self.chip.clusters)
        lib.add(board, role=self.role, **self.settings)
        await self.chip.load(board, longest=3 if self.clock < 1_000_000 else None)
        place = {"thread": self.settings.get("threads", (0,))[0], "cluster": self.settings.get("cluster", 0),
                 "hz": self.hz}
        kind = lib.Dcf77Sender if self.role == "send" else lib.Dcf77Receiver
        self.port = await self.chip.host(lambda link: kind(link, **place))

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.port, method)(*args))

    async def seconds(self, number):
        await delay(number * self.second)

    async def errors(self):
        c, t = self.settings.get("cluster", 0), self.settings.get("threads", (0,))[0]
        assert await self.chip.read(c, 0x607) >> 4 * t & 15 == 0, "late, lost, deny or illegal"


# -- the chip sends ---------------------------------------------------------------------------------------------------
@cocotb.test()
async def sends(dut):
    """Case 1: a minute, read by the listener."""
    async with Bench(dut, "send") as bench:
        ear = bench.listener()
        await bench.load()
        before = get_sim_time("ns")
        await bench.host("send", [minute_of(WHEN, info=0x2A5B, change=True)])
        await bench.seconds(61.5 if MODEL or FULL else 7.5)
        rows = ear.all()
        if MODEL or FULL:
            assert [far.read(row) for row in rows] == [(WHEN, False, 0, 1, 0, 0x2A5B)], rows
        else:
            assert rows == [far.marks(WHEN, public=0x2A5B)[:6]], rows
        assert 2 * bench.second < ear.starts[0] - before < 2.1 * bench.second
        await bench.errors()
        bench.chip.report.clean()


@cocotb.test(skip=not MODEL)
async def sends_many(dut):
    """Any bits, 34 minutes in a row: more than the queue holds. Then silence, a new start, and a leap second."""
    dice = random.Random(77)
    rows = [[dice.randrange(2) for _ in range(59)] for _ in range(34)]
    async with Bench(dut, "send") as bench:
        ear = bench.listener()
        await bench.load()
        await bench.host("send_bits", rows[:32])
        assert await bench.host("waiting") == 32
        await bench.seconds(61)
        await bench.host("send_bits", rows[32:33])          # this one finds the queue full, and waits a second
        await bench.seconds(20)
        await bench.host("send_bits", rows[33:])
        await bench.seconds(31 * 60)
        await bench.host("flush")
        assert ear.all() == rows
        assert all(abs(b - a - 60 * SECOND) < 1000 for a, b in zip(ear.starts, ear.starts[1:])), "a gap"
        await bench.seconds(0.3)                            # too early for a lead mark: the thread has to wait
        new_year = datetime.datetime(2028, 1, 1, 1, 0)
        await bench.host("send", [minute_of(new_year, leap=True), minute_of(later(new_year, 1))])
        await bench.seconds(120)
        await bench.host("flush")
        *_, leap, after = ear.all()
        assert len(ear.all()) == 36 and len(leap) == 60 and far.read(leap)[:5] == (new_year, False, 0, 0, 1)
        assert far.read(after)[0] == later(new_year, 1)
        assert abs(ear.starts[-1] - ear.starts[-2] - 61 * SECOND) < 1000
        assert ear.starts[-2] - ear.starts[-3] > 62.9 * SECOND
        await bench.errors()
        bench.chip.report.clean()


@cocotb.test(skip=not MODEL)
async def sends_again(dut):
    """RUN 0 and 1 in the middle of a minute: silence first, and then that minute from its start."""
    async with Bench(dut, "send") as bench:
        ear = bench.listener(Report())
        await bench.load()
        await bench.host("send", [minute_of(WHEN), minute_of(later(WHEN, 1))])
        await bench.seconds(2 + 60 + 20.05)                 # inside a pulse, which now does not end
        await bench.chip.stop(0)
        await bench.seconds(0.7)
        await bench.chip.start(0)
        await bench.host("flush")
        good = []
        for row in ear.all():
            try:
                good.append(far.read(row)[0])
            except AssertionError:
                assert len(row) < 59
        assert good == [WHEN, later(WHEN, 1)], good
        await bench.errors()


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(hz=[60_000_000, 59_999_123, 66_000_000, 90_000_000])
async def at_60_mhz(dut, hz):
    """The real clock: every edge of two seconds in its exact place. hz is what the owner has measured."""
    async with Bench(dut, "send", hz=hz) as bench:
        ear = bench.listener()
        await bench.load()
        await bench.host("send_bits", [[1] + [0] * 58])
        await bench.seconds(2.3)
        one, two, three, four = ear.edges
        ticks = lib._ticks(hz)
        tick, rest = hz // ticks / hz, hz % ticks / hz      # the clocks that are left over go to the first tick
        for got, want in zip((two - one, three - one, four - three),
                             (ticks // 10 * tick + rest, 2, ticks // 5 * tick + rest)):
            assert abs(got - want * SECOND) < 20, (got, want)
        await bench.errors()
        bench.chip.report.clean()


# -- the chip receives ------------------------------------------------------------------------------------------------
def times(received):
    """The minutes that came without an error."""
    return [datetime.datetime(2000 + r.minute.year, *r.minute[1:5]) for r in received if not r.errors]


@cocotb.test()
async def receives(dut):
    """Case 1: a minute from the station, and when the minute that it tells begins."""
    async with Bench(dut, "receive") as bench:
        station = bench.station()
        await bench.load()
        row = far.marks(WHEN, call=1, a1=1, public=0x15A5)[:None if MODEL or FULL else 5]
        await bench.seconds(1)
        await station.lead()
        sending = bench.chip.spawn(station.minute(row))
        await bench.chip.wait_irq(61 * SECOND)
        one, = await bench.host("receive")
        assert one.bits == row, one
        if MODEL or FULL:
            sent = minute_of(WHEN, info=0x15A5, call=True, change=True, weekday=7)
            assert not one.errors and one.minute == sent, one
        else:
            assert one.errors == ("5 pulses",) and one.minute is None, one
        now = get_sim_time("ns")
        await sending
        assert abs(one.begins_in - (get_sim_time("ns") - now) / SECOND) < 0.015, one
        await bench.errors()


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(
    (("ppm", "zero_ms", "one_ms", "jitter_ms", "swing_ms", "invert"),
    [(0, 60, 160, 0, 0, False), (0, 130, 235, 0, 0, False), (100, 65, 165, 2, 60, False), (-100, 125, 230, 2, 60, True),
     (20_000, 100, 200, 5, 100, False), (-20_000, 100, 200, 5, 100, True)]))
async def receives_from_any_module(dut, ppm, zero_ms, one_ms, jitter_ms, swing_ms, invert):
    """The pulse widths of the data sheets, pulses early and late in turn, and clocks off by far more than a crystal."""
    async with Bench(dut, "receive", invert=invert) as bench:
        station = bench.station(ppm=ppm, zero_ms=zero_ms, one_ms=one_ms, jitter_ms=jitter_ms, swing_ms=swing_ms)
        await bench.load()
        await station.lead()
        dice, rows = random.Random(ppm), []
        for i in range(4):
            rows.append(far.marks(later(WHEN, dice.randrange(5_000_000)), public=dice.getrandbits(14)))
            await station.minute(rows[-1])
        got = await bench.host("receive")
        assert [r.bits for r in got] == rows and not any(r.errors for r in got), got
        await bench.errors()


def instead(*steps):
    """A second made of (level, milliseconds)."""
    async def second(station, _):
        for level, ms in steps:
            station.wire.drive(level ^ 1 ^ station.high)
            await station.wait(ms)
        station.wire.drive(1 - station.high)
        await station.wait(1000 - sum(ms for _, ms in steps))
    return second


def disturbed(level, at, length):
    """The usual second, with the wire at a level for a while."""
    async def second(station, width):
        moments = sorted({0, width, at, at + length, 1000})
        for start, end in zip(moments, moments[1:]):
            station.wire.drive(level if at <= start < at + length else int(start < width))
            await station.wait(end - start)
        station.wire.drive(0)
    return second


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(part=[0, 1, 2, 3])
async def disturbances(dut, part):
    """One disturbance of any length, in any place: no wrong time is given as good, and the chip is back after one
    minute more at most. A disturbance that touches a pulse can make a perfect 1 of a 0. Parity shows that in the time,
    and nothing can show it in the bits 1 to 16 and 19, which have none."""
    dice = random.Random(part)
    cases = [(level, at, length) for level in (0, 1) for at in (0, 30, 95, 150, 400, 850, 960)
             for length in (1, 8, 15, 45, 110, 205, 600, 1700, 3100)][part::4]
    async with Bench(dut, "receive") as bench:
        station = bench.station()
        await bench.load()
        when, doubtful, unseen = WHEN, 0, 0
        for level, at, length in cases:
            await station.again()
            place = dice.choice((0, 1, 7, 20, 30, 50, 57, 58))
            change = {place: disturbed(level, at, min(length, 1000 - at))}
            left, second = length - (1000 - at), place + 1
            while left > 0 and second < 59:
                change[second] = disturbed(level, 0, min(left, 1000))
                left, second = left - 1000, second + 1
            sent = [later(when, i) for i in range(3)]
            rows = [far.marks(t, public=dice.getrandbits(14)) for t in sent]
            await station.minute(rows[0], change)
            await station.minute(rows[1])
            await station.minute(rows[2])
            got = await bench.host("receive")
            good = [r.bits for r in got if not r.errors]
            where = (level, at, length, place, [(len(r.bits), r.errors) for r in got])
            told = [row[17:19] + row[20:] for row in rows]
            assert rows[2] in good and all(row[17:19] + row[20:] in told for row in good), where
            unseen += sum(row not in rows for row in good)
            if length <= 8:
                assert good == rows, where
            doubtful += rows[0] not in good
            when = later(when, 3)
        print("doubtful:", doubtful, "of", len(cases), "and wrong in a bit without parity:", unseen, flush=True)
        assert doubtful > len(cases) // 4                   # else they disturb nothing
        await bench.errors()


@cocotb.test(skip=not MODEL)
async def refuses(dut):
    """Each pattern that the code does not allow is noticed, by its name, and the next minute is right."""
    def flip(*places):
        return [bit ^ (i in places) for i, bit in enumerate(far.marks(WHEN))]

    def fields(first, last, value):
        row = far.marks(WHEN)
        row[first:last] = [value >> i & 1 for i in range(last - first)]
        for start, end in ((21, 28), (29, 35), (36, 58)):
            row[end] = sum(row[start:end]) % 2
        return row
    usual = far.marks(WHEN)
    cases = [(flip(0), {}, "start of the minute"), (flip(17), {}, "time zone"), (flip(18), {}, "time zone"),
             (flip(20), {}, "start of the time"), (flip(28), {}, "minute parity"), (flip(22), {}, "minute parity"),
             (flip(35), {}, "hour parity"), (flip(58), {}, "date parity"), (flip(44), {}, "date parity"),
             (fields(21, 28, 0x60), {}, "minute"), (fields(21, 28, 0x1A), {}, "minute"),
             (fields(29, 35, 0x24), {}, "hour"), (fields(29, 35, 0x0B), {}, "hour"),
             (fields(36, 42, 0x00), {}, "date"), (fields(36, 42, 0x32), {}, "date"),
             (fields(36, 42, 0x1C), {}, "date"), (fields(45, 50, 0x13), {}, "date"), (fields(45, 50, 0), {}, "date"),
             (fields(50, 58, 0xA0), {}, "date"), (fields(42, 45, 0), {}, "weekday"),
             (fields(36, 50, 0x30 | 2 << 9 | 1 << 6), {}, "date"),      # 30 February
             (usual[:58], {}, "58 pulses"), (usual + [0], {}, "leap second"), (usual + [0, 0], {}, "too many pulses"),
             (usual, {30: instead((1, 145))}, "width of a pulse"), (usual, {30: instead((1, 290))}, "width of a pulse"),
             (usual, {5: instead((1, 30))}, "59"), (usual, {5: instead((0, 1000))}, "5 pulses"),
             (usual, {5: instead((1, 100), (0, 300), (1, 100))}, "disturbance")]
    async with Bench(dut, "receive") as bench:
        station = bench.station()
        await bench.load()
        for row, change, name in cases:
            await station.again()
            await station.minute(row, change)
            await station.minute(usual)
            got = await bench.host("receive")
            assert got[-1].bits == usual and not got[-1].errors, (name, got)
            first = got[0]
            assert len(got) in (2, 3) and all(r.errors for r in got[:-1]), (name, got)
            if name != "59":                                # a pulse that is no pulse: the minute breaks in two
                assert name in first.errors, (name, got)
        await bench.errors()
        print(len(cases), "patterns refused", flush=True)


@cocotb.test(skip=not MODEL)
async def full_ring(dut):
    """Nobody takes the minutes: 16 stay, whole, and the next ones are counted. Then the host reads while more come."""
    async with Bench(dut, "receive") as bench:
        station = bench.station()
        await bench.load()
        await station.lead()
        rows = [far.marks(later(WHEN, i), public=i * 731) for i in range(24)]
        for row in rows[:18]:
            await station.minute(row)
        sending = bench.chip.spawn(station.minute(rows[18]))
        await bench.seconds(59.3)                           # the next one goes into the ring in these moments
        got = await bench.host("receive", 16)
        assert [r.bits for r in got] == rows[:16] and not any(r.errors for r in got)
        assert await bench.host("lost") in (2, 3)
        await sending
        await bench.host("receive")
        await station.again()
        for row in rows[19:]:
            await station.minute(row)
        assert [r.bits for r in await bench.host("receive")] == rows[19:]
        await bench.errors()


@cocotb.test(skip=not MODEL)
async def receives_again(dut):
    """RUN 0 and 1 in a minute, a wire that is stuck for 40 s, and silence for 40 s: back each time."""
    async with Bench(dut, "receive") as bench:
        station = bench.station()
        await bench.load()
        await station.lead()
        row, other = far.marks(WHEN), far.marks(later(WHEN, 1))
        sending = bench.chip.spawn(station.minute(row))
        await bench.seconds(20.05)
        await bench.chip.stop(0)
        await bench.seconds(0.7)
        await bench.chip.start(0)
        await sending
        await station.minute(other)
        assert times(await bench.host("receive")) == [later(WHEN, 1)]
        for level in (1, 0):
            for _ in range(5):
                await station.pulse(100)
            station.wire.drive(level)
            await bench.seconds(40)
            station.wire.drive(0)
            await bench.seconds(1)
            await station.lead()
            await station.minute(row)
            assert times(await bench.host("receive")) == [WHEN]
        await bench.errors()


# -- other protocols on the chip --------------------------------------------------------------------------------------
def add_noise(board):
    """Threads 1 to 3 use the bus in each instruction, in another group."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


async def run_of(dut, role, noise):
    """Edges of the wire, or words of the ring, of a run that starts in a fixed clock."""
    async with Bench(dut, role) as bench:
        chip, result = bench.chip, []
        ear = bench.listener() if role == "send" else None
        station = None if ear else bench.station()
        board = Board()
        if noise:
            add_noise(board)
        await bench.load(board)
        await delay(5e9 - get_sim_time("ns") + chip.start_ps / 1000)
        await chip.stop(0)
        await chip.start(0)

        ready = []

        async def busy():
            while not ready:
                await chip.read(0, 0x300)
                await delay(1e6)                            # else nobody else gets the port
        reader = chip.spawn(busy()) if noise else None
        if ear:
            value = sum(bit << i for i, bit in enumerate(far.marks(WHEN)))
            for i in range(4):
                await chip.write(0, lib.RING + i, value >> 16 * i & 0xFFFF)
            await delay(6e9 - get_sim_time("ns") + chip.start_ps / 1000)
            await chip.write(0, lib.HEAD, 1)
            await bench.seconds(14)
            result = [round(edge - ear.edges[0]) for edge in ear.edges]
        else:
            await station.lead()
            await station.minute(far.marks(WHEN)[:20])      # the chip gives also what it knows of a minute that breaks
            await bench.seconds(1)
            got, = await bench.host("receive")
            assert got.bits == far.marks(WHEN)[:20]
            result = [*got.bits, await chip.read(0, lib.RING + 6), await chip.read(0, lib.RING + 7)]
        if reader:
            ready.append(True)                              # to cancel it inside a transfer leaves the port taken
            await reader
        await bench.errors()
        return result


@cocotb.test(skip=not MODEL)
@cocotb.parametrize(role=["send", "receive"])
async def neighbours(dut, role):
    """Case 4: busy neighbours and a busy host do not move one clock. To receive, the time of the pulses may move by one
    tick, because the thread does not start in the same clock."""
    alone, crowded = await run_of(dut, role, False), await run_of(dut, role, True)
    assert len(alone) > 20
    if role == "send":
        assert alone == crowded
    else:
        assert alone[:20] == crowded[:20] and abs(alone[20] - crowded[20]) <= 300, (alone[20:], crowded[20:])


@cocotb.test(skip=not MODEL or int(os.getenv("CLUSTERS", "1")) < 2)
async def elsewhere(dut):
    """No fixed place: cluster 1, thread 3, group 2, other pins, low pulses. Both sides on one wire of one chip."""
    place = {"cluster": 1, "group": 2, "invert": True, "hz": SLOW}
    async with Bench(dut, "send", clusters=2, routes={"uo7": 0, "uio5": 0}, pins=("uo7",), threads=(3,),
                     **place) as bench:
        ear = bench.listener()
        board = Board(2)
        lib.add(board, role="receive", pins=("uio5",), threads=(0,), **place)
        await bench.load(board)
        taker = await bench.chip.host(lambda link: lib.Dcf77Receiver(link, cluster=1, hz=SLOW))
        minutes = [minute_of(later(WHEN, i), cest=True, weekday=3) for i in range(2)]
        await bench.host("send", minutes)
        got = await bench.chip.host(lambda _: taker.receive(2))
        assert [r.minute for r in got] == minutes and not any(r.errors for r in got), got
        assert len(ear.all()) == 2
        await bench.errors()
        bench.chip.report.clean()


# -- planted errors ---------------------------------------------------------------------------------------------------
@cocotb.test()
async def wrong_width(dut):
    """Case 5: a 0 of 105 ms, a wrong constant in the thread. The listener notices."""
    async with Bench(dut, "send") as bench:
        ear = bench.listener()
        await bench.load()
        await bench.chip.write(0, lib.TX_ZERO, 21)          # of 200 ticks: 105 ms
        await bench.host("send", [minute_of(WHEN)])
        await bench.seconds(8.5)
        assert len(ear.edges) > 10
        bench.chip.report.expect("DCF-WIDTH")


@cocotb.test(skip=not MODEL)
async def wrong_second(dut):
    """Case 5: one tick too many in a second."""
    async with Bench(dut, "send") as bench:
        bench.listener()
        await bench.load()
        await bench.chip.write(0, lib.TICKS, 201)
        await bench.host("send", [minute_of(WHEN)])
        await bench.seconds(8.5)
        bench.chip.report.expect("DCF-SECOND")


@cocotb.test(skip=not MODEL)
async def wrong_bit(dut):
    """Case 5: the station sends one bit wrong, and the host sees which part is not right."""
    async with Bench(dut, "receive") as bench:
        station = bench.station()
        await bench.load()
        await station.lead()
        row = far.marks(WHEN)
        row[30] ^= 1
        await station.minute(row)
        one, = await bench.host("receive")
        assert one.errors == ("hour parity",) and one.bits == row, one


# -- the README -------------------------------------------------------------------------------------------------------
@cocotb.test(skip=not MODEL)
async def readme(dut):
    """The use in README.md, as written, on a chip at 60 MHz whose seconds last 1 ms, as the README explains."""
    text = (HERE / "README.md").read_text()
    code = text.split("```python\n")[1].split("```")[0]
    assert code.count("HZ = 60_000_000") == 1
    async with Bench(dut, "send", hz=SLOW, clock=60_000_000, routes={OUT: 0, IN: 0}) as bench:
        printed = []
        await bench.chip.host(lambda link: exec(code.replace("60_000_000", str(SLOW)),
                                                {"link": link, "print": lambda *args: printed.append(args)}))
        assert len(printed) == 2 and printed[0][0] == lib.Minute(27, 3, 28, 1, 59, weekday=7), printed
        assert printed[0][1] == () and printed[1][1] == ()
    text = " ".join(text.split())
    for role, data in ("send", lib.RING + 9), ("receive", lib.RING + 26):      # the ring and the words before it
        claim = "To %s: %d program words, %d data words" % (role, len(lib.add(Board(), role=role).words), data)
        assert claim in text, claim


@cocotb.test(skip=not MODEL)
async def refused(dut):
    """Settings and minutes that make no sense."""
    bad = [lambda: lib.add(Board(), role="both"), lambda: lib.add(Board(), hz=59_999)]
    bad += [lambda m=m: lib.encode(lib.Minute(*m)) for m in (
        (27, 2, 29, 0, 0), (27, 13, 1, 0, 0), (27, 1, 1, 24, 0), (27, 1, 1, 0, 60), (127, 1, 1, 0, 0),
        (27, 1, 1, 0, 0, 0, 1 << 14), (27, 1, 1, 0, 0, 0, 0, 0, 0, 0, 8))]
    for call in bad:
        try:
            call()
        except (ValueError, lib.Dcf77Error):
            continue
        raise AssertionError("not refused: %d" % bad.index(call))
    for hz in (60_000, 61_234, 1_000_000, 32_768_000, 60_000_000, 66_666_667):
        ticks = lib._ticks(hz)
        assert ticks % 100 == 0 and hz // ticks >= lib.TICK_CLOCKS and hz // ticks + hz % ticks < 32_768, hz
    dice = random.Random(1)                                 # both descriptions of the code say the same
    for _ in range(3000):
        when = datetime.datetime(2000, 1, 1) + datetime.timedelta(minutes=dice.randrange(100 * 365 * 1440))
        cest, info = bool(dice.randrange(2)), dice.getrandbits(14)
        row = far.marks(when, cest=cest, public=info)
        assert lib.encode(minute_of(when, cest=cest, info=info)) == row and not lib.decode(row)[1]


@cocotb.test(skip=not MODEL or not FULL)
async def whole_minute(dut):
    """60 MHz and real seconds, both sides of one chip on one wire: a whole minute. About 15 minutes of computer."""
    async with Bench(dut, "send", hz=60_000_000, routes={OUT: 0, IN: 0}) as bench:
        ear = bench.listener()
        board = Board()
        lib.add(board, role="receive", threads=(1,))
        await bench.load(board)
        taker = await bench.chip.host(lambda link: lib.Dcf77Receiver(link, thread=1))
        sent = minute_of(WHEN, info=0x1234, weekday=7)
        await bench.host("send", [sent])
        await bench.chip.wait_irq(62 * SECOND)
        got, = await bench.chip.host(lambda _: taker.receive())
        assert got.minute == sent and not got.errors and abs(got.begins_in - 0.49) < 0.02, got
        assert far.read(ear.all()[0])[0] == WHEN
        await bench.errors()
        bench.chip.report.clean()
