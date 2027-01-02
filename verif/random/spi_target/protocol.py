"""Random sessions of the SPI target, the sensor of examples/spi_target. PLAN.md has the requirements and the bins.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/spi_target

The other end is a controller of this file: it has to stop the clock in any place, cut a transfer at any bit and give a
clock to other devices, which the one of verif/devices/spi does not. The checker is that of verif/devices/spi, and the
host side is the driver of the example, with its calls at any moment.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[2] / "examples/spi_target"
sys.path.insert(0, str(EXAMPLE))
spec = importlib.util.spec_from_file_location("sessions", HERE.parent / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)

import spi_target as lib                            # noqa: E402  the driver of the example
from bench import Chip                              # noqa: E402
from common import Timebase, delay                  # noqa: E402
from devices.spi import device                      # noqa: E402
from quartet import isa                             # noqa: E402
from quartet.asm import assemble                    # noqa: E402
from quartet.board import Board                     # noqa: E402

CLOCK = 1e9 / 60_000_000                # ns
# The limits of the README, in ns
FASTEST = {True: 200.0, False: 233.0}   # a clock of SCK: in thread 0 (5 MHz), in any other (4.3 MHz is 232.6 ns)
SELECT_HIGH, LEAD, LAG, SCK_HIGH, SCK_LOW = 35, 5, 20, 18, 80
AROUND = 15.5 + 6.5 + 5                 # of the low half of SCK: the pins both ways, and 5 ns of set-up for the controller
RELEASE = 52                            # from the select to a free MISO, at the chip
HOST_LAG = 2_000                        # from the last bit of a byte to the register that the host reads
READ, NEXT, WHO_AM_I = 0x80, 0x40, 0x0F

# Errors planted on purpose, QUARTET_PLANT=name: (file of the example, text, text that replaces it).
PLANTS = {
    # a burst goes on at register 0 after register 31, not after 63
    "wrap": ("spi_target.s", "next:   addi  r3, 1\n", "next:   addi  r3, 1\n        andi  r3, 15\n"),
    # the read-only register can be written
    "only": ("spi_target.s", "        cmp   r3, r0\n        bz    skip\n", "        cmp   r3, r0\n"),
    # a byte of seven bits is written when the select rises
    "cut": ("spi_target.v", "assign rx_cut = sample & q[2] & q[1];", "assign rx_cut = 1'b0;"),
}
DEVICE_PLANTS = ("bit",)                # the controller sends bit 6 wrong in the first bytes that end in 0b101
# Faults that the sessions found and that nobody has corrected yet, each with its smallest case in faults/protocol.py.
# While a name is here the sessions stay away from it, so that they can look for the next one. Take it out to try again.
# None is open. Two were, and faults/protocol.py checks both:
#   "copy": mode 0, a write, and the next rising edge of the clock less than 145 ns after the last one of the write:
#           the copy of the register that the host reads was moved by one bit
#   "start": a thread that started in a select, or with the line unit as a stop in a select left it, read wrong data
#           or wrote a register that nobody addressed. Now a start waits until it has seen the select high
OPEN_FAULTS = sessions.open_faults()

RATE = {"highest": (1, 1.05), "high": (1.05, 5), "middle": (5, 25), "low": (25, 1e6)}   # in clocks of the fastest one
NEAR = ["at the limit", "short", "long"]
SETUP = sessions.Group("spi_target.setup", {
    "mode": [0, 3], "thread": [0, 1, 2, 3], "pages": ["one", "two"], "cluster": [0, 1], "group": [0, 1, 2, 3],
    "chip ppm": [-100, 0, 100], "controller ppm": [-100, 0, 100], "turn": sessions.TURN, "part": sessions.PART,
    "neighbours": [False, True], "host reads": [False, True], "output at rest": [0, 1], "others on the wire": [False, True],
}, crosses=[("mode", "thread"), ("thread", "pages"), ("thread", "neighbours")])
# One sample for each select
SELECT = sessions.Group("spi_target.select", {
    "kind": ["read", "write"], "next": ["same", "increment"], "mode": [0, 3],
    "bytes": {"none": 0, "1": 1, "2": 2, "3 to 16": (3, 16), "more": (17, 200)},
    "address": {"first": 0, "last": 63, "read only": WHO_AM_I, "other": (0, 63)},
    "passes the last": [False, True],
    "rate": RATE, "shape": ["shortest high", "shortest low", "half", "other"],
    "high before": NEAR, "lead": NEAR, "lag": NEAR,
    "turn": sessions.TURN, "part": sessions.PART,
    "before": ["whole", "cut in a byte", "cut in the command", "no clock", "a clock for others"],
}, crosses=[("kind", "next", "mode"), ("kind", "bytes"), ("kind", "address"), ("rate", "shape"), ("rate", "kind", "mode"),
            ("high before", "kind"), ("lead", "mode"), ("lag", "kind"), ("before", "kind"), ("rate", "turn"),
            ("rate", "part")])
# A select that rises before a byte is whole
CUT = sessions.Group("spi_target.cut", {
    "bits": [*range(8)], "byte": ["command", "first data", "later data"], "kind": ["read", "write"],
    "then": ["read", "write"],
}, crosses=[("bits", "byte"), ("byte", "kind", "then")])
PAUSE = sessions.Group("spi_target.pause", {
    "bit": [*range(8)], "byte": ["command", "data"], "length": {"short": (0, 1_500), "long": (1_500, 1e9)},
    "clock": ["at rest", "away"], "kind": ["read", "write"],
}, crosses=[("bit", "byte"), ("length", "byte", "kind"), ("clock", "kind")])
OTHERS = sessions.Group("spi_target.others", {
    "clocks": {"some": (1, 7), "a whole transfer": (8, 1000)}, "output wire": ["free", "driven by another"],
    "to our select": NEAR})
HOST = sessions.Group("spi_target.host", {
    "call": ["read", "write", "count", "errors"],
    "wire": ["at rest", "command", "read", "write", "clock for others"],
    "register": ["in use on the wire", "its partner", "other"],
}, crosses=[("call", "wire"), ("call", "register")])
# The host stops the thread and starts it again
STOP = sessions.Group("spi_target.stop", {
    "when": ["around the select", "command", "read", "write"], "started": ["in the select", "after it"],
}, crosses=[("when", "started")])
# From the moment the host asks for the stop to the moment the thread runs again. The two writes of `RUN` take the
# host about 10 us each
STOP_AT_REST = sessions.Group("spi_target.stop at rest", {"stopped for": {"under 30 us": (0, 30_000), "more": (30_000, 1e9)}})
# What a byte on the wire shows of a change of the host that came while its read was running
CHANGE = sessions.Group("spi_target.change", {"seen": ["old", "new"], "by": ["the wire", "the host"]},
                        crosses=[("seen", "by")])


def planted(name):
    """A copy of the example with one change. The driver then takes its program and its Verilog from the copy."""
    folder = Path(tempfile.mkdtemp(prefix="plant-"))
    for path in EXAMPLE.glob("spi_target.*"):
        shutil.copy(path, folder)
    file, old, new = PLANTS[name]
    text = (folder / file).read_text()
    assert old in text, f"the planted error '{name}' no longer fits {file}"
    (folder / file).write_text(text.replace(old, new))
    return folder


class Registers:
    """The 64 registers as the wire must show them, and as the host must read them.

    A change has a time that nobody knows exactly: a call of the host takes effect somewhere between its start and its
    return. So each register keeps its changes as [earliest ns, latest ns, value], and a look at it in a span of time
    may find any value that can be the last one somewhere in that span."""

    def __init__(self, values):
        self.wire = [[[-1e18, -1e18, value]] for value in values]
        self.host = [[[-1e18, -1e18, value]] for value in values]

    def change(self, view, register, early, late, value):
        entry = [early, late, value]
        if early == late:
            # What ended for sure before a change at a known moment can never be the last one again
            view[register][:] = [old for old in view[register] if old[1] >= early]
        view[register].append(entry)
        return entry

    def possible(self, view, register, early, late):
        history = view[register]
        found = {value for low, high, value in history if high >= early and low <= late}
        settled = [entry for entry in history if entry[1] < early]
        if settled:
            last = max(settled, key=lambda entry: entry[0])
            found |= {value for low, high, value in settled if high >= last[0]}     # either of them came last
        return found

    def now(self, view, register):
        return self.possible(view, register, 1e17, 1e17)


class Controller:
    """The other end of the wires. It also is the other devices of the bus, which use the clock and the output wire
    while our select is high."""

    def __init__(self, chip, s, place):
        self.s, self.mode = s, place["mode"]
        self.cs, self.ck, self.si = (chip.wire(place[name], 0) for name in ("cs", "sck", "mosi"))
        self.so = chip.wire(place["miso"])
        self.other = chip.wire(place["miso"], 1)
        self.jitter = s.choice((0, 0.3))
        self.time = Timebase(ppm=place["controller_ppm"], jitter_ns=self.jitter, seed=s.rng.randrange(1 << 30))
        self.rest = self.mode >> 1
        self.cs.drive(1)
        self.ck.drive(self.rest)
        self.si.drive(0)
        self.state = "at rest"          # what the wire does now, for the calls of the host
        self.registers = ()             # registers that the select of this moment uses

    def least(self, limit):
        """A time at a limit of the README. The jitter of the clock of the controller must not take it below."""
        return limit + 2 * self.jitter + 0.05

    async def select(self, bits, plan):
        """One select with the first `clocked` bits of `bits`. Returns the bits of the output, and when each was read."""
        cs, ck, si, so, wait = self.cs, self.ck, self.si, self.so, self.time.wait
        clocked, pauses = plan["clocked"], plan["pauses"]
        if sessions.PLANT == "bit" and bits[13:16] == [1, 0, 1]:
            bits = bits[:9] + [1 - bits[9]] + bits[10:]     # the planted error of the device
        got, times = [], []
        cs.drive(0)
        fall = get_sim_time("ns")
        if self.mode == 0 and bits:
            si.drive(bits[0])
        await wait(plan["lead"])
        for number in range(clocked):
            length, level = pauses.get(number, (0, None))
            if self.mode == 3:
                ck.drive(0)
                si.drive(bits[number])
                await wait(plan["low"] + (length if level == "away" else 0))
            got.append(so.read())
            ck.drive(1)
            times.append(get_sim_time("ns"))
            if number % 8 == 7:
                plan["whole"](number // 8, times[-1])
            if self.mode == 3:
                if number + 1 < clocked:
                    await wait(plan["high"] + (length if level == "at rest" else 0))
            else:
                await wait(plan["high"] + (length if level == "away" else 0))
                ck.drive(0)
                if number + 1 < len(bits):
                    si.drive(bits[number + 1])
                if number + 1 < clocked:
                    await wait(plan["low"] + (length if level == "at rest" else 0))
        await wait(plan["lag"])
        cs.drive(1)
        return got, times, fall, get_sim_time("ns")

    async def others(self, clocks, period, drive, gap):
        """A transfer for another device: our select stays high. The other device may answer on the output wire."""
        rng = self.s.rng
        if drive:
            self.other.drive(rng.getrandbits(1))
        for _ in range(clocks):
            self.ck.drive(1 - self.rest)
            self.si.drive(rng.getrandbits(1))
            await self.time.wait(period / 2)
            self.ck.drive(self.rest)
            if drive:
                self.other.drive(rng.getrandbits(1))
            await self.time.wait(period / 2)
        self.other.release()
        await self.time.wait(gap)


def near(s, limit, least):
    """A time from a limit of the README on: (ns, its bin)."""
    which = s.choice(NEAR)
    if which == "at the limit":
        return least(limit) + s.rng.uniform(0, 1), which
    if which == "short":
        return least(limit) + s.rng.uniform(2, 150), which
    return least(limit) + s.rng.uniform(150, 6_000), which


def near_bin(value, limit, least):
    return "at the limit" if value <= least(limit) + 1 else "short" if value <= least(limit) + 150 else "long"


def draw_clock(s, fastest, least, budget):
    """The clock of some selects: (ns low, ns high, bin of the rate, bin of the shape)."""
    rate = s.choice(RATE) if budget > 60 else "highest"
    low_, high_ = RATE[rate]
    period = fastest * (1.0 if rate == "highest" and s.chance(0.6) else s.spread(max(low_, 1.0001), min(high_, 120)))
    shape = s.choice(("shortest high", "shortest low", "half", "other"))
    if shape == "shortest high":
        high = least(SCK_HIGH) + s.rng.uniform(0, 1)
    elif shape == "shortest low":
        high = period - least(SCK_LOW) - s.rng.uniform(0, 1)
    elif shape == "half":
        high = period / 2
    else:
        high = s.rng.uniform(least(SCK_HIGH) + 1, period - least(SCK_LOW) - 1)
    return period - high, high, rate, shape


def draw_place(s, clusters):
    miso = s.choice([name for name in isa.DRIVE_PINS if name.startswith("uio")])
    cs, sck, mosi = s.rng.sample([name for name in isa.READ_PINS[:13] if name != miso], 3)
    thread = s.choice((0, 0, 1, 2, 3))
    return dict(cs=cs, sck=sck, mosi=mosi, miso=miso, mode=s.choice((0, 3)), thread=thread,
                pages=s.choice(("one", "two")), cluster=s.choice(range(clusters)), group=s.choice(range(4)),
                chip_ppm=s.choice((-100, 0, 100)), controller_ppm=s.choice((-100, 0, 100)), pull=s.choice((0, 1)),
                others=s.chance(0.4), neighbours=s.chance(0.4), host_reads=s.chance(0.3))


def threads_of(place):
    return place["thread"] if place["pages"] == "one" else (place["thread"], place["thread"] ^ 1)


async def load(chip, place, values):
    board = Board(n_cluster=chip.clusters)
    folder, lib.HERE = lib.HERE, planted(sessions.PLANT) if sessions.PLANT in PLANTS else lib.HERE
    try:
        lib.add(board, cluster=place["cluster"], threads=threads_of(place), group=place["group"], mode=place["mode"],
                pins={name: place[name] for name in ("cs", "sck", "mosi", "miso")},
                registers=dict(enumerate(values)))
    finally:
        lib.HERE = folder
    if place["neighbours"]:
        # The partner of the thread stays free: with two pages its page holds the odd registers
        free = [t for t in range(4) if t not in (place["thread"], place["thread"] ^ 1)]
        sessions.busy_neighbours(board, assemble, free, place["cluster"], group=(place["group"] + 1) % 4)
    await chip.load(board)


def addresses(command, count):
    """The register of each data byte of a select."""
    return [(command + k * bool(command & NEXT)) & 63 for k in range(count)]


async def host_calls(s, chip, sensor, model, bus, seen):
    """The program of the host: it reads and writes registers and asks for the counters, whatever the wire does."""
    try:
        await host_loop(s, chip, sensor, model, bus, seen)
    except Exception as error:          # the session raises it: a failure in a task of its own would end all sessions
        seen["error"] = error


async def host_loop(s, chip, sensor, model, bus, seen):
    last_count = stops = 0
    while not seen["over"]:
        await delay(s.choice((s.rng.uniform(0, 3_000), s.rng.uniform(3_000, 60_000))))
        call = s.choice(("read", "read", "write", "write", "count", "errors"))
        if seen["dirty"] and call == "count":
            call = "read"               # the thread counts from 0 after a start: the session looks at it afterwards
        while seen["hold"] and not seen["over"]:
            await delay(500)            # the session compares the wire, the host and its own registers: nothing moves
        if stops != seen["stops"]:
            last_count, stops = 0, seen["stops"]
        seen["calling"] = True
        wire, used = bus.state, bus.registers
        which = s.choice(("in use on the wire", "its partner", "other")) if used else "other"
        register = s.rng.randrange(64)
        if which == "in use on the wire":
            register = s.choice(used)
        elif which == "its partner":
            register = s.choice(used) ^ 1
        elif register in used:
            which = "in use on the wire"
        start = get_sim_time("ns")
        if call == "read":
            got = await chip.host(lambda link: sensor.read_reg(register))
            want = model.possible(model.host, register, start, get_sim_time("ns")) | seen["maybe"].get(register, set())
            assert got in want, (f"the host reads register 0x{register:02X} from {start:.0f} to {get_sim_time('ns'):.0f} ns: "
                                 f"0x{got:02X}, and it holds {[hex(v) for v in sorted(want)]}")
            for written, time, value in seen["wire writes"][-40:]:
                # A byte of the wire that became whole while this call was running: did the host get it?
                if written == register and time <= get_sim_time("ns") and time + HOST_LAG >= start and len(want) > 1:
                    s.cover(CHANGE, seen="new" if got == value else "old", by="the host")
        elif call == "write":
            value = s.choice((0x00, 0xFF, 0x55, 0xAA, s.rng.randrange(256), s.rng.randrange(256)))
            # It takes effect at some moment before the call returns: both views get it now, with no end yet
            entries = [model.change(view, register, start, 1e18, value) for view in (model.wire, model.host)]
            seen["writes"].append((register, entries[0]))
            seen["apart"].discard(register)
            s.note(f"the host writes 0x{value:02X} to register 0x{register:02X} from {start:.0f} ns, the wire is {wire}")
            await chip.host(lambda link: sensor.write_reg(register, value))
            for entry in entries:
                entry[1] = get_sim_time("ns")
            s.note(f"the write of the host returned at {get_sim_time('ns'):.0f} ns")
        elif call == "count":
            got = await chip.host(lambda link: sensor.transactions())
            assert last_count <= got <= seen["selects"], \
                f"transactions() says {got}. It said {last_count} before, and the wire had {seen['selects']} selects of a byte or more"
            last_count = got
        else:
            try:
                await chip.host(lambda link: sensor.check_errors())
            except lib.SpiTargetError:
                # A thread that stands still takes no words from the line unit, and that is an error of the chip
                assert seen["asked"], "check_errors() finds an error, and nobody stopped the thread"
        s.cover(HOST, call=call, wire=wire, register=which)
        seen["calling"] = False


async def read_all(bus, fastest, count=64):
    """The 64 registers in one select, at two thirds of the highest rate."""
    bits = [byte >> (7 - i) & 1 for byte in [READ | NEXT, *[0] * count] for i in range(8)]
    plan = dict(clocked=len(bits), pauses={}, lead=100, lag=100, low=fastest * 0.75, high=fastest * 0.75,
                whole=lambda index, time: None)
    got = (await bus.select(bits, plan))[0]
    return [sum(bit << (7 - i) for i, bit in enumerate(got[8 * k:8 * k + 8])) for k in range(1, count + 1)]


async def stopper(s, chip, place, bus, seen, after_ns):
    """The host stops the thread at some moment around a select, and starts it again. What the wire did at the stop."""
    await delay(max(after_ns, 0) + s.rng.uniform(0, 70))
    asked, when = get_sim_time("ns"), bus.state
    # A call of the host that runs while the thread stands still may already find the error of the line unit
    seen["asked"] += 1
    await chip.stop(place["thread"], place["cluster"])
    stopped = get_sim_time("ns")
    await delay(s.choice((s.rng.uniform(100, 3_000), s.rng.uniform(3_000, 100_000))))
    await chip.start(place["thread"], place["cluster"])
    s.note(f"the host stops the thread from {asked:.0f} to {stopped:.0f} ns, the wire is {when}, and it runs again at "
           f"{get_sim_time('ns'):.0f} ns")
    return when, asked, stopped, get_sim_time("ns")


async def session(dut, s):
    clusters = 2 if sessions.MODEL else int(os.environ.get("CLUSTERS", "1"))
    place = draw_place(s, clusters)
    s.note("place: " + ", ".join(f"{k}={v}" for k, v in place.items()))
    fastest = FASTEST[place["thread"] == 0]
    routes = {place[name]: number for number, name in enumerate(("cs", "sck", "mosi", "miso"))}
    async with Chip(dut, routes, ppm=place["chip_ppm"], clusters=clusters) as chip:
        chip.pull(place["miso"], place["pull"])
        chip.spawn(s.watch(chip))
        bus = Controller(chip, s, place)
        values = [s.rng.randrange(256) for _ in range(64)]
        await load(chip, place, values)
        model = Registers(values)
        where = dict(cluster=place["cluster"], threads=threads_of(place))
        sensor = await chip.host(lambda link: lib.SpiSensor(link, **where))
        if place["host_reads"]:
            chip.spawn(sessions.host_reads(chip, s, place["cluster"]))
        # apart: registers that a stop left different for the host and for the wire. written at: when each register
        # of the select of a stop was whole on the wire
        seen = dict(over=False, selects=0, writes=[], falls=[], dirty=False, stops=0, maybe={}, spans=[], hold=False,
                    calling=False, apart=set())
        seen["written at"], seen["wire writes"], seen["asked"] = {}, [], 0
        host = chip.spawn(host_calls(s, chip, sensor, model, bus, seen)) if s.chance(0.7) else None
        pins = [bus.cs, bus.ck, bus.si, bus.so]
        fmt = device.Format(mode=place["mode"], width=8)
        used = bus.so.used
        checker = None
        await delay(2_000 + s.rng.uniform(0, 200))
        budget = 2.5e6                  # ns of wire in a session
        before, then_cut = "whole", None

        async def judge_stop(asked, stopped, over, extra=0):
            """After a stop and a start: a read of the 64 registers must be right, for the wire and for the host, and
            only the registers of the select of the stop may have changed."""
            # README: "A stop in the microsecond after a written byte can leave that register different for the host
            # and the wire, until the next write." The stop takes effect somewhere between `asked` and `stopped`
            near_stop = {register for register, times in seen["written at"].items()
                         if any(asked - 1_200 <= time <= stopped + 200 for time in times)}
            seen["spans"].append((asked, over + 100))
            seen["stops"] += 1
            seen["hold"] = True
            while seen["calling"]:
                await delay(500)
            if "error" in seen:
                raise seen["error"]
            await delay(s.rng.uniform(500, 4_000))
            if extra:
                await read_all(bus, fastest, 1)
                await delay(s.rng.uniform(100, 4_000))
            on_wire = await read_all(bus, fastest)
            await delay(4_000)
            at_host, counted = await chip.host(lambda link: (sensor.read_regs(0, 64), sensor.transactions()))
            for register in range(64):
                want = model.now(model.wire, register) | seen["maybe"].get(register, set())
                if register in seen["apart"]:
                    want |= model.now(model.host, register)
                assert on_wire[register] in want, (
                    f"after the stop register 0x{register:02X} reads 0x{on_wire[register]:02X} on the wire and "
                    f"0x{at_host[register]:02X} for the host, and it holds {[hex(v) for v in sorted(want)]}. "
                    f"{sum(a != b for a, b in zip(on_wire, at_host))} registers differ between wire and host")
                if register in near_stop and at_host[register] != on_wire[register]:
                    assert at_host[register] in want, (
                        f"after the stop register 0x{register:02X} is 0x{at_host[register]:02X} for the host, and it "
                        f"holds {[hex(v) for v in sorted(want)]}")
                    seen["apart"].add(register)
                else:
                    assert at_host[register] == on_wire[register], (
                        f"after the stop register 0x{register:02X} is 0x{at_host[register]:02X} for the host and "
                        f"0x{on_wire[register]:02X} on the wire")
                time = get_sim_time("ns")
                if len(want) > 1:
                    model.change(model.wire, register, time, time, on_wire[register])
                    model.change(model.host, register, time, time, at_host[register])
            # The thread counts from 0 again: the read of all registers, and the select of the stop if it saw its
            # first byte
            assert counted - extra in (1, 2), \
                f"transactions() says {counted} after a stop, a start and {1 + extra} or {2 + extra} selects"
            seen.update(selects=counted, dirty=False, maybe={}, hold=False)
            seen["written at"] = {}

        for number in range(s.between(4, 40)):
            if budget < 20_000:
                break
            if number == 0 or s.chance(0.15):
                # Another clock. The checker measures the output against the low half of this one.
                low, high, rate, shape = draw_clock(s, fastest, bus.least, budget / 300)
                if checker:
                    checker.cancel()
                timing = replace(device.LIS3DH, cycle=fastest - 1, lead=LEAD, lag=LAG, idle=SELECT_HIGH,
                                 output=low - AROUND, disable=RELEASE)
                await delay(100)
                checker = chip.spawn(device.Checker(pins, chip.report, fmt, timing,
                                                    so_driven=lambda: int(used.value) >> 4 != 0).run())
                s.note(f"clock: {low:.1f} ns low, {high:.1f} ns high")
            period = low + high
            # What the controller asks for
            kind = s.choice(("read", "write"))
            command = (READ if kind == "read" else 0) | (NEXT if s.chance(0.6) else 0)
            first = s.choice((0, 63, WHO_AM_I, 0x0E, 62, s.rng.randrange(64), s.rng.randrange(64)))
            longest = max(1, min(200, int(budget / 3 / (8 * period)) - 1))
            count = min(longest, s.choice((0, 1, 1, 2, s.between(3, 16), s.between(3, 16), s.between(17, 70))))
            data = [s.choice((0x00, 0xFF, 0x55, 0xAA, s.rng.randrange(256), s.rng.randrange(256))) for _ in range(count)]
            bits = [byte >> (7 - i) & 1 for byte in [command | first, *data] for i in range(8)]
            cut = 0
            if s.chance(0.2):
                cut = s.rng.randrange(1, min(len(bits), 24) + 1) if s.chance(0.5) else s.rng.randrange(1, 8)
            clocked = len(bits) - cut
            pauses = {}
            if clocked and s.chance(0.25):
                for _ in range(s.choice((1, 1, 2, 3))):
                    at = s.rng.randrange(min(clocked, 32)) if s.chance(0.7) else s.rng.randrange(clocked)
                    length = s.choice((s.rng.uniform(10, 1_500), s.rng.uniform(1_500, 12_000), s.rng.uniform(12_000, 40_000)))
                    pauses[at] = (length, s.choice(("at rest", "away")))
            lead, lead_bin = near(s, LEAD, bus.least)
            lag, lag_bin = near(s, LAG, bus.least)
            idle, idle_bin = near(s, SELECT_HIGH, bus.least)
            used_registers = addresses(command | first, count)
            stopping = s.chance(0.05)
            in_select = stopping and s.chance(0.7)

            def whole_byte(index, time, kind=kind, used_registers=used_registers, data=data, stopping=in_select):
                """A byte is whole on the wire. From now on a write is in its register, and the host may read it."""
                register = used_registers[index - 1] if index else None
                if not index:
                    seen["selects"] += 1                # the thread counts a select when its first byte is whole
                if stopping and kind == "write" and index and register != WHO_AM_I:
                    seen["maybe"].setdefault(register, set()).add(data[index - 1])  # a thread that stands still may miss it
                    # A write without increment puts many bytes into one register
                    seen["written at"].setdefault(register, []).append(time)
                elif kind == "write" and index and register != WHO_AM_I:
                    seen["apart"].discard(register)
                    seen["wire writes"].append((register, time, data[index - 1]))
                    model.change(model.wire, register, time, time, data[index - 1])
                    model.change(model.host, register, time, time + HOST_LAG, data[index - 1])
            plan = dict(clocked=clocked, pauses=pauses, lead=lead, lag=lag, low=low, high=high, whole=whole_byte)
            # A clock for other devices first, in some selects
            if s.chance(0.12):
                clocks = s.choice((s.between(1, 7), s.between(8, 40)))
                gap, gap_bin = near(s, LAG, bus.least)
                drive = place["others"] and s.chance(0.7)
                await delay(RELEASE + 10)               # our output is free before another device uses the wire
                bus.state = "clock for others"
                await bus.others(clocks, period, drive, gap)
                bus.state = "at rest"
                s.cover(OTHERS, clocks=clocks, **{"output wire": "driven by another" if drive else "free",
                                                  "to our select": gap_bin})
                before = "a clock for others"
            if stopping and not in_select:
                # While the select is high: the next select is judged like any other
                await delay(RELEASE + 10)
                seen["dirty"] = True
                when, asked, stopped, started = await stopper(s, chip, place, bus, seen, 0)
                s.cover(STOP_AT_REST, **{"stopped for": started - asked})
                await judge_stop(asked, stopped, started)
                budget -= 70 * 8 * fastest * 1.5
            if not in_select:
                await bus.time.wait(idle)
            whole = clocked // 8 - 1                    # data bytes that arrive whole
            bus.state, bus.registers = "command", tuple(set(used_registers))
            s.note(f"select {number} at {get_sim_time('ns'):.0f} ns: {kind} 0x{command | first:02X} with {count} bytes, {clocked} of {len(bits)} bits, "
                   f"lead {lead:.1f} lag {lag:.1f} high before {idle:.1f} ns, pauses {pauses}")
            if in_select:
                seen["dirty"] = True
                wire_ns = lead + clocked * period + sum(length for length, _ in pauses.values()) + lag
                # One stop in four is asked just before the select, so that some of them end inside it
                after = s.choice((s.rng.uniform(-idle, 0), *[s.rng.uniform(0, 1.2 * wire_ns) for _ in range(3)]))
                stop = chip.spawn(stopper(s, chip, place, bus, seen, after))
                bus.state = "at rest"
                await bus.time.wait(idle)
                bus.state = "command"
            task = chip.spawn(bus.select(bits, plan))
            if clocked >= 8:
                # From the first data bit on the wire is in a read or in a write
                await delay(plan["lead"] + 8 * period)
                bus.state = kind
            got, times, fall, rise = await task
            bus.state, bus.registers = "at rest", ()
            if "error" in seen:
                raise seen["error"]
            if in_select:
                # What this select read and wrote is not judged. The next one must be right in all.
                when, asked, stopped, started = await stop
                seen["falls"].append(fall)              # its output turns on like that of any other select
                s.cover(STOP, when="around the select" if when == "at rest" else when,
                        started="in the select" if started < rise else "after it")
                await judge_stop(asked, stopped, max(started, rise))
                budget -= rise - fall + idle + 70 * 8 * fastest * 1.5
                before, then_cut = "whole", None
                continue
            budget -= rise - fall + idle
            seen["falls"].append(fall)
            ends = [fall] + [times[8 * k + 7] for k in range(clocked // 8)]         # when each byte was whole
            # Nothing lost, nothing twice, nothing invented
            for k in range(1, max(whole, 0) + 1):
                register = used_registers[k - 1]
                if kind == "write":
                    continue
                byte = sum(bit << (7 - i) for i, bit in enumerate(got[8 * k:8 * k + 8]))
                # The thread takes a byte from its page up to three bytes before it goes to the wire
                want = model.possible(model.wire, register, ends[max(k - 3, 0)], ends[k - 1])
                if register in seen["apart"]:
                    # The page holds a register three times: for the host, and in two pairs for the wire. A stop
                    # between the three stores leaves them different, and the form of the read picks the pair
                    want = want | model.possible(model.host, register, ends[max(k - 3, 0)], ends[k - 1])
                assert byte in want, (f"select {number}, byte {k}: the read of register 0x{register:02X} gives 0x{byte:02X}, "
                                      f"and it holds {[hex(v) for v in sorted(want)]}")
                for written, entry in seen["writes"]:
                    if written == register and entry[1] >= fall and entry[0] <= ends[k] and len(want) > 1:
                        s.cover(CHANGE, seen="new" if byte == entry[2] else "old", by="the wire")
            # Coverage of this select
            s.cover(SELECT, kind=kind, next="increment" if command & NEXT else "same", mode=place["mode"],
                    bytes=max(whole, 0), address=first, rate=period / fastest, shape=shape, lead=lead_bin, lag=lag_bin,
                    turn=int(s.phase), part=s.phase % 1, before=before,
                    **{"passes the last": bool(command & NEXT) and first + max(whole, 0) > 64, "high before": idle_bin})
            if then_cut:
                s.cover(CUT, **then_cut, then=kind)
            then_cut = None
            if cut % 8 or clocked < 8:
                byte = "command" if clocked < 8 else "first data" if clocked < 16 else "later data"
                then_cut = dict(bits=clocked % 8, byte=byte, kind=kind)
                before = "no clock" if not clocked else "cut in the command" if clocked < 8 else "cut in a byte"
            else:
                before = "whole"
            for at, (length, level) in pauses.items():
                s.cover(PAUSE, bit=at % 8, byte="command" if at < 8 else "data", length=length, clock=level, kind=kind)
        # The end: the host and the wire see the same registers, and nobody saw an error
        seen["over"] = True
        if host:
            await host
        if "error" in seen:
            raise seen["error"]
        await delay(4_000)
        on_wire = await read_all(bus, fastest)
        seen["selects"] += 1
        await delay(4_000)

        def look(link):
            if not seen["stops"]:
                sensor.check_errors()
            return sensor.read_regs(0, 64), sensor.transactions()
        at_host, count = await chip.host(look)
        for register in range(64):
            want = model.now(model.wire, register)
            if register in seen["apart"]:
                want = want | model.now(model.host, register)
            assert on_wire[register] in want, (f"at the end register 0x{register:02X} reads 0x{on_wire[register]:02X} on "
                                               f"the wire, and it holds {[hex(v) for v in sorted(want)]}")
            if register in seen["apart"]:
                want = model.now(model.host, register)
                assert at_host[register] in want, (f"at the end register 0x{register:02X} is 0x{at_host[register]:02X} for "
                                                   f"the host, and it holds {[hex(v) for v in sorted(want)]}")
                continue
            assert at_host[register] == on_wire[register], (f"at the end register 0x{register:02X} is 0x{at_host[register]:02X} "
                                                           f"for the host and 0x{on_wire[register]:02X} on the wire")
        assert count == seen["selects"] & 0xFFFF, f"transactions() says {count} after {seen['selects']} selects of a byte or more"
        # WORD is a select that ends in the middle of a byte: the controller of the session does that on purpose.
        # The output turns on three clocks after the select falls. That is in the first bit of the command, where no
        # controller reads it, and the checker takes it for a bit that comes too early or too late.
        # And a thread that stood still gives the line unit its words late. The output is still free when it must be.
        turn_on = 4 * CLOCK + 8
        chip.report.violations[:] = [
            v for v in chip.report.violations if v.rule != "WORD" and not (v.rule in ("SO-H", "SO-V") and (
                any(0 <= v.time_ns - fall <= turn_on for fall in seen["falls"])
                or any(low <= v.time_ns <= high for low, high in seen["spans"])))]
        chip.report.clean()
        s.cover(SETUP, mode=place["mode"], thread=place["thread"], pages=place["pages"], cluster=place["cluster"],
                group=place["group"], turn=int(s.phase), part=s.phase % 1, neighbours=place["neighbours"],
                **{"chip ppm": place["chip_ppm"], "controller ppm": place["controller_ppm"],
                   "host reads": place["host_reads"], "output at rest": place["pull"],
                   "others on the wire": place["others"]})


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "spi_target", session, limit_ms=400)
