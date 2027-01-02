"""Random sessions of the I2C target of examples/i2c, with and without the line unit. ../i2c/PLAN.md has the
requirements and the bins.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/i2c_target

The other end is a controller of this file: it has to make a START or a STOP in any clock, hold the clock in any place
and use every time at its limit, which the one of verif/devices/i2c does not. The checker is that of verif/devices/i2c,
and the host side is the driver of the example, with its calls at any moment.

QUARTET_LOOK=ns compares all the registers with the host after every transaction that begins at that time or later,
to find the one that went wrong. The host then takes time that the session without it does not take.
"""
import importlib.util
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[2] / "examples/i2c"
sys.path.insert(0, str(EXAMPLE))
spec = importlib.util.spec_from_file_location("sessions", HERE.parent / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)

import i2c as lib                                   # noqa: E402  the driver of the example
from bench import Chip                              # noqa: E402
from common import Timebase, delay                  # noqa: E402
from devices.i2c import device                      # noqa: E402
from quartet import isa                             # noqa: E402
from quartet.asm import assemble                    # noqa: E402
from quartet.board import Board                     # noqa: E402

# The highest rate of the README for each version, as the period of SCL in ns
README_PERIOD = {"thread": 1e9 / 492_000, "line unit": 1e9 / 1_179_000}
RISE = {"standard": 1000, "fast": 300, "fast_plus": 120}    # ns: the slowest that UM10204 allows
LAG = 3_000                 # ns from the clock that ends a byte or a transfer to the word in the page of the thread
PULSES = bool(os.environ.get("QUARTET_PULSES"))           # with QUARTET_TRACE: every pulse is a line of the notes
LOOK = float(os.environ.get("QUARTET_LOOK", "inf"))     # ns: from here on, every transaction ends with a look
SPIKE = 45                  # ns: the longest pulse of the sessions. The README promises 50, and 49.9 with the line unit

# Errors planted on purpose, QUARTET_PLANT=name: (file of the example, text, text that replaces it).
PLANTS = {
    # thread: the low byte of a read comes from the page again, not from the word that gave the high byte
    "torn": ("target.s", "low_byte:\n        ld r1, [SNAP]\n", "low_byte:\n        shr r2, r0\n        addi r2, 127\n"
             "        addi r2, REGISTERS - 127\n        own r2, r2\n        ld r1, [r2]\n"),
    # thread: a high byte that waits for its low byte is not written at the STOP
    "half": ("target.s", "        ld r1, [HELD]\n        cmpi r1, 0\n        bz held_done\n        ld r5, [r2]",
             "        ld r1, [HELD]\n        cmpi r1, 2\n        bnz held_done\n        ld r5, [r2]"),
    # line unit: the same
    "unit half": ("target_unit.s", "        ld r1, [HELD]\n        cmpi r1, 0\n        bz held_done\n        shr r2, r0",
                  "        ld r1, [HELD]\n        cmpi r1, 1\n        bnz held_done\n        shr r2, r0"),
}
OTHER_PLANTS = ("bit",)     # the controller of the session sends bit 6 wrong in the data bytes that end in 0b101
# Faults that the sessions found and that nobody has corrected yet, each with its smallest case in faults/protocol.py.
# While a name is here the sessions stay away from it, so that they can look for the next one.
#   answer  thread: at the rate of the README a controller that changes SDA with the fall of SCL has its acknowledge
#           taken for a refusal after an odd register that ends in 1
#   waits   thread: a START while a high byte waits for its low byte, with the shortest START hold and low time of
#           Fast mode: the address that follows is not acknowledged
#   eighth  line unit: a START in the eighth clock of our address, with short times: the address that follows is
#           not acknowledged
#   held    both: a stop of the thread while a high byte waits. A later read that ends with a START or a STOP in
#           place of the answer writes a register that nobody wrote
OPEN_FAULTS = sessions.open_faults("answer", "waits", "eighth", "held")

NEAR = ["at the limit", "short", "long"]
BYTES = {"0": 0, "1": 1, "2": 2, "3 to 16": (3, 16), "more": (17, 300)}
SETUP = sessions.Group("i2c_target.setup", {
    "version": ["thread", "line unit"], "mode": ["standard", "fast", "fast_plus"], "thread": [0, 1, 2, 3],
    "cluster": [0, 1], "group": [0, 1, 2, 3], "rise": ["none", "middle", "slowest of the mode"],
    "chip ppm": [-100, 0, 100], "controller ppm": [-100, 0, 100], "turn": sessions.TURN, "part": sessions.PART,
    "neighbours": [False, True], "host reads": [False, True], "host calls": [False, True],
}, crosses=[("version", "mode", "rise"), ("version", "mode", "chip ppm"), ("version", "thread"),
            ("version", "neighbours"), ("version", "turn")])
# One sample for each transfer that the controller ended as the standard says
TRANSFER = sessions.Group("i2c_target.transfer", {
    "version": ["thread", "line unit"], "kind": ["write", "read", "write then read", "address only"],
    "written": BYTES, "read": BYTES, "register": ["first", "last", "even", "odd"],
    "passes the last": [False, True],
    "rate": ["slow", "highest of the mode", "highest of the README"],
    "shape": ["shortest high", "shortest low", "other"],
    "SDA changes": ["with the clock", "in the middle", "at the last moment"],
    "START hold": NEAR, "STOP set-up": NEAR, "free before": NEAR,
    "turn": sessions.TURN, "part": sessions.PART,
}, crosses=[("version", "kind", "rate"), ("version", "rate", "shape"), ("version", "written"), ("version", "read"),
            ("kind", "register"), ("rate", "SDA changes"), ("version", "free before"), ("rate", "turn"), ("rate", "part")])
# A transfer for somebody else: the chip must not drive SDA at any time
OTHERS = sessions.Group("i2c_target.others", {
    "address": ["one bit away", "far", "general call", "ten bits", "reserved"], "kind": ["write", "read"],
    "bytes": {"0": 0, "some": (1, 8), "many": (9, 300)}, "ours as data": [False, True],
}, crosses=[("address", "kind"), ("address", "bytes")])
# A START or a STOP in the middle of a byte, or a read that ends with an acknowledge
CUT = sessions.Group("i2c_target.cut", {
    "by": ["START", "STOP"], "after bit": [*range(9)], "byte": ["address", "register number", "data written", "data read"],
    "then": ["write", "read", "write then read", "address only", "another"],
}, crosses=[("by", "after bit", "byte"), ("by", "byte", "then")])
PAUSE = sessions.Group("i2c_target.pause", {
    "clock": [*range(1, 10)], "byte": ["address", "register number", "data written", "data read"], "SCL": ["low", "high"],
    "length": {"short": (0, 20_000), "long": (20_000, 1e9)},
}, crosses=[("clock", "byte"), ("SCL", "length", "byte")])
SPIKES = sessions.Group("i2c_target.spike", {
    "wire": ["SDA", "SCL"], "SCL is": ["low", "high"], "bus": ["free", "address", "write", "read", "for another"],
}, crosses=[("wire", "SCL is", "bus")])
HOST = sessions.Group("i2c_target.host", {
    "call": ["read", "write pairs", "write a half", "set", "written"],
    "wire": ["free", "address", "write", "read", "for another"],
    "register": ["in use on the wire", "other"],
}, crosses=[("call", "wire"), ("call", "register")])
# What a pair on the wire shows of a change of the host that came while its read was running
CHANGE = sessions.Group("i2c_target.change", {"seen": ["old", "new"], "version": ["thread", "line unit"]},
                        crosses=[("seen", "version")])
# The host stops the thread and starts it again
STOP = sessions.Group("i2c_target.stop", {
    "version": ["thread", "line unit"],
    "when": ["bus free", "for another", "address", "register number", "write, a high byte waits", "write", "read"],
    "stopped for": {"under 0.1 ms": (0, 100_000), "more": (100_000, 1e12)},
    "then": ["write", "read", "write then read", "address only", "another"],
}, crosses=[("version", "when"), ("when", "then"), ("version", "stopped for")])


def planted(name):
    """A copy of the example with one change. The driver then takes its program from the copy."""
    folder = Path(tempfile.mkdtemp(prefix="plant-"))
    for path in [*EXAMPLE.glob("*.s"), *EXAMPLE.glob("*.v")]:
        shutil.copy(path, folder)
    file, old, new = PLANTS[name]
    text = (folder / file).read_text()
    assert old in text, f"the planted error '{name}' no longer fits {file}"
    (folder / file).write_text(text.replace(old, new))
    return folder


class Words:
    """The 128 words of the registers, as the wire and the host must see them.

    A change has a time that nobody knows exactly: a call of the host takes effect somewhere between its start and its
    return. So each word keeps its changes as [earliest ns, latest ns, value], and a look at it in a span of time may
    find any value that can be the last one somewhere in that span."""

    def __init__(self, content):
        self.words = [[[-1e18, -1e18, content[2 * i] << 8 | content[2 * i + 1]]] for i in range(128)]

    def change(self, index, early, late, value):
        entry = [early, late, value]
        if early == late:
            # What ended for sure before a change at a known moment can never be the last one again
            self.words[index][:] = [old for old in self.words[index] if old[1] >= early]
        self.words[index].append(entry)
        return entry

    def possible(self, index, early, late):
        history = self.words[index]
        found = {value for low, high, value in history if high >= early and low <= late}
        settled = [entry for entry in history if entry[1] < early]
        if settled:
            last = max(settled, key=lambda entry: entry[0])
            found |= {value for low, high, value in settled if high >= last[0]}     # either of them came last
        return found

    def now(self, index):
        return self.possible(index, 1e17, 1e17)

    def byte(self, register):
        """The values that a register can have now."""
        return {value >> (0 if register & 1 else 8) & 0xFF for value in self.now(register >> 1)}


class Bus:
    """The controller, clock by clock. Every time is one that the session gave it: `t` has them, in ns.

    low is from the fall of SCL to the wire being high again, so SCL is released one rise time before. high is from
    there to the next fall."""

    def __init__(self, chip, s, place):
        self.sda, self.scl = chip.wire(place["sda"], 0), chip.wire(place["scl"], 0)
        self.rise = place["rise_ns"]
        self.jitter = s.choice((0, 0.3))
        self.time = Timebase(ppm=place["controller_ppm"], jitter_ns=self.jitter, seed=s.rng.randrange(1 << 30))
        self.t, self.pauses, self.clock = {}, {}, 0
        self.filter = False             # pulses are on the wires: a level is what two looks agree on
        self.blind = False              # the thread stands still: nothing is as it must be
        self.free_at = -1e9
        self.state, self.words = "free", ()     # what the wire does now and the words in use, for the calls of the host
        self.sda.release()
        self.scl.release()

    def least(self, limit):
        """A time at a limit. The error and the jitter of the clock of the controller must not take it below."""
        return limit * 1.0002 + 2 * self.jitter + 0.05

    async def wait(self, ns):
        if ns > 0:
            await self.time.wait(ns)

    async def up(self):
        """Releases SCL and waits for the wire. Nobody may hold it: the target does not stretch."""
        self.scl.release()
        if not await self.scl.wait_level(1, self.rise + 2_000):
            raise AssertionError(f"SCL stays low after the controller released it at {get_sim_time('ns'):.0f} ns")

    async def level(self):
        """SDA as a controller with a filter of 50 ns reads it in the high time of SCL."""
        seen = self.sda.read()
        if self.filter:
            await delay(SPIKE + 10)
            if self.sda.read() != seen:
                await delay(SPIKE + 10)
                seen = self.sda.read()
        return seen

    async def start(self):
        await delay(max(self.free_at + self.t["buf"] - get_sim_time("ns"), 0))
        free = self.sda.read() and self.scl.read()
        if not free and self.filter:
            await delay(SPIKE + 10)         # a pulse: the next one is 200 ns away at least
            free = self.sda.read() and self.scl.read()
        assert self.blind or free, "the bus is not free before a START"
        self.clock = 0
        self.sda.drive(0)
        self.begin = get_sim_time("ns")
        await self.wait(self.t["hd_sta"])
        self.scl.drive(0)

    async def bit(self, level):
        """One clock, from SCL low to SCL low. Returns SDA in its high time, and when that began."""
        t = self.t
        extra, where = self.pauses.get(self.clock, (0, None))
        self.clock += 1
        await self.wait(t["hold"])
        self.sda.open_drain(level)
        await self.wait(t["low"] - self.rise - t["hold"] + (extra if where == "low" else 0))
        await self.up()
        rose = get_sim_time("ns")
        seen = await self.level()
        await self.wait(t["high"] - (get_sim_time("ns") - rose) + (extra if where == "high" else 0))
        self.scl.drive(0)
        return seen, rose

    async def condition(self, which, after=None):
        """A repeated START or a STOP, from SCL low. after: the level of SDA that its clock shows first, for one that
        comes in the middle of a byte. Returns when it was made."""
        t = self.t
        first = (1 if which == "start" else 0) if after is None else after
        await self.wait(t["hold"])
        self.sda.open_drain(first)
        await self.wait(t["low"] - self.rise - t["hold"])
        await self.up()
        await self.wait(t["su_sta"] if which == "start" else t["su_sto"])
        if which == "start":
            assert self.blind or await self.level(), "SDA is low where the controller wants to make a START"
            self.sda.drive(0)
            made = get_sim_time("ns")
            await self.wait(t["hd_sta"])
            self.scl.drive(0)
            return made
        self.sda.release()
        if not await self.sda.wait_level(1, self.rise + (3e6 if self.blind else 2_000)):
            raise AssertionError(f"SDA stays low after the controller released it for a STOP at {get_sim_time('ns'):.0f} ns")
        self.free_at = get_sim_time("ns")
        return self.free_at


def near(s, limit, least):
    """A time from a limit on: (ns, its bin)."""
    which = s.choice(NEAR)
    if which == "at the limit":
        return least(limit) + s.rng.uniform(0, 1), which
    if which == "short":
        return least(limit) + s.rng.uniform(2, 0.3 * limit), which
    return least(limit) + s.rng.uniform(0.3 * limit, 8 * limit), which


def draw_place(s, clusters):
    version, mode = s.choice((("thread", "standard"), ("thread", "fast"), ("thread", "fast"), ("line unit", "fast"),
                              ("line unit", "fast_plus"), ("line unit", "fast_plus"), ("line unit", "standard")))
    rise = s.choice(("none", "middle", "slowest of the mode"))
    rise_ns = {"none": 0, "middle": s.rng.uniform(10, RISE[mode] - 10), "slowest of the mode": RISE[mode]}[rise]
    sda, scl = s.rng.sample(isa.DRIVE_PINS[:8], 2)
    return dict(version=version, mode=mode, rise=rise, rise_ns=rise_ns, sda=sda, scl=scl, thread=s.choice(range(4)),
                cluster=s.choice(range(clusters)), group=s.choice(range(4)), chip_ppm=s.choice((-100, 0, 100)),
                controller_ppm=s.choice((-100, 0, 100)), address=s.choice((0x08, 0x77, s.rng.randrange(0x09, 0x77))),
                neighbours=s.chance(0.4), host_reads=s.chance(0.3), host_calls=s.chance(0.7),
                spikes=mode != "standard" and rise_ns == 0 and s.chance(0.5))


async def load(chip, place, content):
    board = Board(n_cluster=chip.clusters)
    folder, lib.HERE = lib.HERE, planted(sessions.PLANT) if sessions.PLANT in PLANTS else lib.HERE
    try:
        lib.add(board, role="target", cluster=place["cluster"], threads=(place["thread"],), group=place["group"],
                unit=place["thread"] // 2 if place["version"] == "line unit" else None,
                pins=(place["sda"], place["scl"]), address=place["address"], registers=content,
                speed={"standard": 100_000, "fast": 400_000, "fast_plus": 1_000_000}[place["mode"]])
    finally:
        lib.HERE = folder
    if place["neighbours"]:
        # The thread that shares the line unit stays free
        others = [t for t in range(4) if t // 2 != place["thread"] // 2]
        sessions.busy_neighbours(board, assemble, others, place["cluster"], group=(place["group"] + 1) % 4)
    await chip.load(board)


async def never_high(pin, name, found):
    """An I2C device only pulls a wire down (UM10204 3.1.1): while the chip drives a wire, that wire is low. The first
    moment at which it is not goes into the list `found`."""
    while True:
        await ValueChange(pin.used)
        await delay(1)
        if int(pin.used.value) >> 4 and pin.wire.value.is_resolvable and int(pin.wire.value) and not found:
            found.append(f"the chip drives {name} high at {get_sim_time('ns'):.0f} ns")


async def session(dut, s):
    clusters = 2 if sessions.MODEL else int(os.environ.get("CLUSTERS", "1"))
    place = draw_place(s, clusters)
    s.note("place: " + ", ".join(f"{k}={v}" for k, v in place.items()))
    version, mode, rise_ns, ours = place["version"], place["mode"], place["rise_ns"], place["address"]
    limits = device.MODES[mode]
    async with Chip(dut, {place["sda"]: 0, place["scl"]: 1}, ppm=place["chip_ppm"], clusters=clusters) as chip:
        for name in ("sda", "scl"):
            chip.pull(place[name], rise_ns=rise_ns)
        chip.spawn(s.watch(chip))
        sda, scl = chip.wire(place["sda"]), chip.wire(place["scl"])
        pulse_sda, pulse_scl = chip.wire(place["sda"], 3), chip.wire(place["scl"], 3)
        bus = Bus(chip, s, place)
        bus.filter = place["spikes"]
        # Not many 0xFF: a target that sends nothing looks like 0xFF
        content = bytearray()
        for _ in range(256):
            value = s.rng.randrange(256)
            content.append(s.choice((0xFF, value, value)))
        content = bytes(content)
        await load(chip, place, content)
        model = Words(content)
        sensor = await chip.host(lambda link: lib.I2cSensor(link, thread=place["thread"], cluster=place["cluster"]))
        checker = device.I2cChecker(sda, scl, chip.report, mode=mode)
        chip.spawn(checker.run())
        if place["host_reads"]:
            chip.spawn(sessions.host_reads(chip, s, place["cluster"]))
        # pointers: where the next read can begin. held: the high byte of a write that waits, as (word, byte).
        # stored: for each data byte that was written, when it was whole and when its clock of the acknowledge ended
        # base: what written() said when the session last asked with nothing moving
        w = SimpleNamespace(pointers={0}, held=None, stored=[], spans=[], drives=[], budget=8e6, stops=0, over=False,
                            hold=False, calling=False, error=None, writes=[], reserved=set(), base=0, cut=None,
                            stretched=None)

        def now():
            return get_sim_time("ns")

        async def watch_chip():
            """When the chip drives SDA, and whether it ever drives SCL."""
            since = None
            while True:
                await ValueChange(sda.used)
                driving = int(sda.used.value) >> 4 != 0
                if driving and since is None:
                    since = now()
                elif not driving and since is not None:
                    w.drives.append((since, now()))
                    since = None

        async def watch_clock():
            while True:
                await ValueChange(scl.used)
                if int(scl.used.value) >> 4 and w.stretched is None:
                    w.stretched = now()
        chip.spawn(watch_chip())
        chip.spawn(watch_clock())
        driven_high = []
        chip.spawn(never_high(sda, "SDA", driven_high))

        def released():
            return all(int(pin.used.value) >> 4 == 0 for pin in (sda, scl))

        # ----------------------------------------------------------------------------------------- the host
        def half(value, register):
            return value >> (0 if register & 1 else 8) & 0xFF

        async def host_calls():
            """The program of the host: it reads and writes registers and asks for the count, whatever the wire does."""
            try:
                await host_loop()
            except Exception as error:      # the session raises it: a failure in a task of its own would end all sessions
                w.error = error

        async def host_loop():
            while not w.over:
                await delay(s.choice((s.rng.uniform(0, 5_000), s.rng.uniform(5_000, 150_000))))
                while w.hold and not w.over:
                    await delay(500)        # the session compares the host with its own registers: nothing moves
                if w.over:
                    break
                w.calling = True
                call = s.choice(("read", "read", "write pairs", "write pairs", "write a half", "set", "written"))
                wire, used = bus.state, bus.words
                in_use = bool(used) and s.chance(0.6)
                word = s.choice(used) if in_use else s.rng.randrange(128)
                start = now()
                if call == "read":
                    count = min(s.choice((1, 2, 2, 3, 4, 8)), 256 - 2 * word)
                    register = 2 * word + (s.rng.getrandbits(1) if count < 256 - 2 * word else 0)
                    got = await chip.host(lambda link: sensor.read(register, count))
                    for k in range(count):
                        want = {half(v, register + k) for v in model.possible((register + k) >> 1, start, now())}
                        assert got[k] in want, (f"the host reads register {register + k} from {start:.0f} to {now():.0f} ns: "
                                                f"0x{got[k]:02X}, and it holds {[hex(v) for v in sorted(want)]}")
                elif call in ("write pairs", "set"):
                    count = 1 if call == "set" else min(s.choice((1, 1, 2, 3)), 128 - word)
                    if any(word + k in w.reserved for k in range(count)):
                        w.calling = False
                        continue
                    data = bytes(s.choice((0x00, 0xFF, 0x55, s.rng.randrange(256))) for _ in range(2 * count))
                    # It takes effect at some moment before the call returns: the words get it now, with no end yet
                    entries = [model.change(word + k, start, 1e18, data[2 * k] << 8 | data[2 * k + 1]) for k in range(count)]
                    w.writes.extend((word + k, entries[k]) for k in range(count))
                    s.note(f"{start:.0f} ns: the host writes {data.hex()} to register {2 * word}, the wire is {wire}")
                    if call == "set":
                        await chip.host(lambda link: sensor.set(2 * word, data[0] << 8 | data[1]))
                    else:
                        await chip.host(lambda link: sensor.write(2 * word, data))
                    for entry in entries:
                        entry[1] = now()
                elif call == "write a half":
                    # The driver reads the other byte of the pair and writes the word: a byte that a controller writes
                    # between the two is lost, as the driver says
                    register, value = 2 * word + s.rng.getrandbits(1), s.rng.randrange(256)
                    if word in w.reserved:
                        w.calling = False
                        continue

                    def merged(old):
                        return old & 0xFF00 | value if register & 1 else old & 0x00FF | value << 8
                    entries = {merged(old): None for old in model.possible(word, start, start)}
                    for new in entries:
                        entries[new] = model.change(word, start, 1e18, new)
                    s.note(f"{start:.0f} ns: the host writes 0x{value:02X} to register {register} alone, the wire is {wire}")
                    await chip.host(lambda link: sensor.write(register, bytes([value])))
                    for old in model.possible(word, start, now()):
                        if merged(old) not in entries:      # the other byte changed while the call was running
                            entries[merged(old)] = model.change(word, start, now(), merged(old))
                    for entry in entries.values():
                        entry[1] = now()
                else:
                    got = await chip.host(lambda link: sensor.written())
                    low = w.base + sum(1 for whole, acked in w.stored if acked is not None and acked + LAG < start)
                    high = w.base + sum(1 for whole, acked in w.stored if whole <= now())
                    assert low <= got <= high, f"written() says {got}, and the wire has written {low} to {high} bytes"
                s.cover(HOST, call=call, wire=wire, register="in use on the wire" if in_use else "other")
                w.calling = False

        # ----------------------------------------------------------------------------------------- one transaction
        def draw_times():
            """The times of one transaction, and the bins of some of them."""
            rates = ["slow", "highest of the mode", "highest of the mode"]
            if (version, mode) in (("thread", "fast"), ("line unit", "fast_plus")):
                rates += ["highest of the README"] * 2
            rate = s.choice(rates)
            period = {"slow": limits.period * s.spread(1.3, 8), "highest of the mode": bus.least(limits.period),
                      "highest of the README": bus.least(README_PERIOD[version])}[rate]
            shape = s.choice(("shortest high", "shortest low", "other"))
            # At its highest rate the README was measured with SCL low for 1305 ns, and 520 ns with the line unit
            low_least = bus.least({"thread": 1305, "line unit": 520}[version] if rate == "highest of the README" else limits.low)
            high_least = bus.least(limits.high)
            if shape == "shortest high":
                high = high_least + s.rng.uniform(0, 1)
            elif shape == "shortest low":
                high = period - low_least - s.rng.uniform(0, 1)
            else:
                high = s.rng.uniform(high_least + 1, period - low_least - 1)
            low = period - high
            # Not later than the set-up time allows, and not later than a device may change SDA (tVD;DAT)
            # With pulses on the wires SDA is there earlier: a low pulse between its change and the rise of SCL would
            # leave it high for less than the set-up time, and then a 0 is a fair reading (seed 26 of the first runs)
            spare = SPIKE + 60 if place["spikes"] else 0
            latest = min(low - rise_ns - bus.least(limits.su_dat) - spare, limits.vd_dat - rise_ns - 1)
            changes = s.choice(("with the clock", "in the middle", "at the last moment"))
            hold = {"with the clock": 0, "in the middle": s.rng.uniform(1, latest - 1), "at the last moment": latest}[changes]
            if "answer" in OPEN_FAULTS and version == "thread" and rate == "highest of the README" and hold < 150:
                hold, changes = 150, "in the middle"
            if place["spikes"] and hold < spare:
                # The same at the other end: a low pulse on SDA that ends just before SCL falls, and then the
                # controller pulls SDA down with the fall, is a START to anyone (seed 498 of the first runs)
                hold, changes = spare, "in the middle"
            t = dict(low=low, high=high, hold=hold)
            bins = dict(rate=rate, shape=shape, **{"SDA changes": changes})
            for name, limit, bin in (("hd_sta", limits.hd_sta, "START hold"), ("su_sto", limits.su_sto, "STOP set-up"),
                                     ("buf", limits.buf, "free before"), ("su_sta", limits.su_sta, None)):
                t[name], which = near(s, limit, bus.least)
                if bin:
                    bins[bin] = which
            if "waits" in OPEN_FAULTS and version == "thread" and t["hd_sta"] + low < 2150:
                t["hd_sta"] = 2150 - low
                bins["START hold"] = "short" if t["hd_sta"] - bus.least(limits.hd_sta) <= 0.3 * limits.hd_sta else "long"
            return t, bins

        def certain(register, count):
            """True if the session knows what these registers hold and no call of the host is changing them."""
            return all(len(model.now(((register + k) & 0xFF) >> 1)) == 1 for k in range(count))

        def draw_segment(longest, kind, last_one):
            """One part of a transaction, from a START to the next START or the STOP."""
            segment = dict(read=kind == "read", end="stop" if last_one else "start", cut=None, last="nack", data=b"",
                           count=0, head=ours << 1 | (kind == "read"), ours=True)
            size = min(longest, s.choice((0, 1, 1, 2, 2, s.between(3, 16), s.between(3, 16), s.between(17, 60))))
            if kind == "read":
                segment["count"] = max(size, 1)
                if s.chance(0.1):
                    segment["last"] = "ack"             # the controller acknowledges the last byte and makes the STOP at once
                    segment["end"] = "stop"
            else:
                register = s.choice((0, 255, 254, s.rng.randrange(256), s.rng.randrange(256)))
                patterns = (0x00, 0xFF, 0x55, 0xAA, s.rng.randrange(256), s.rng.randrange(256))
                segment["data"] = bytes([register] + [s.choice(patterns) for _ in range(size)]) if kind == "write" else b""
            return segment

        def draw_plan(longest):
            """A transaction: one to three parts, and what is not as the standard draws it."""
            kind = s.choice(("write", "write", "read", "write then read", "write then read", "address only", "another"))
            if kind == "another":
                return [draw_other(longest)], kind
            if kind == "write":
                parts = [draw_segment(longest, "write", True)]
            elif kind == "read":
                parts = [draw_segment(longest, "read", True)]
            elif kind == "write then read":
                first = draw_segment(min(longest, 3) if s.chance(0.7) else longest, "write", False)
                if s.chance(0.6):
                    first["data"] = first["data"][:1]   # the register number alone
                parts = [first, draw_segment(longest, "read", True)]
                if s.chance(0.15):
                    parts[0]["end"] = "stop"            # a STOP and a START in place of the repeated START
                if s.chance(0.1) and parts[-1]["last"] == "nack":
                    parts[-1]["end"] = "start"
                    parts.append(draw_segment(min(longest, 4), s.choice(("write", "read")), True))
            else:
                parts = [dict(read=False, end="stop", cut=None, last="nack", data=b"", count=0, ours=True, head=ours << 1)]
            if s.chance(0.18):
                draw_cut(parts)
            return parts, kind

        def draw_other(longest):
            """A transfer to somebody else."""
            which = s.choice(("one bit away", "one bit away", "far", "general call", "ten bits", "reserved"))
            if which == "one bit away":
                address = ours ^ 1 << s.rng.randrange(7)
            elif which == "far":
                address = s.choice([a for a in range(0x08, 0x78) if bin(a ^ ours).count("1") > 1])
            elif which == "general call":
                address = 0
            elif which == "ten bits":
                address = 0x78 | s.rng.randrange(4)
            else:
                address = s.choice((1, 2, 3, 4, 5, 6, 7, 0x7C, 0x7D, 0x7E, 0x7F))
            read = s.chance(0.4) and which != "general call"
            size = min(longest, s.choice((0, s.between(1, 8), s.between(1, 8), s.between(9, 40))))
            data = bytearray(s.rng.randrange(256) for _ in range(size))
            as_data = bool(size) and s.chance(0.4)
            if as_data:
                data[s.rng.randrange(size)] = ours << 1 | s.rng.getrandbits(1)
            return dict(read=read, end="stop", cut=None, last="nack", data=bytes(data), count=size, head=address << 1 | read,
                        ours=False, which=which, as_data=as_data)

        def draw_cut(parts):
            """Puts a START or a STOP into the middle of a byte of one part: byte 0 is the address, and the condition
            comes in the clock after `bits` whole ones. What the plan had after that part is dropped."""
            index = s.rng.randrange(len(parts))
            part = parts[index]
            by = s.choice(("start", "stop"))
            if part["read"]:
                byte = s.rng.randrange(0, part["count"] + 1)
                # Before the first bit of a byte read: the last byte was acknowledged. After the eighth: the controller
                # leaves SDA high in the clock of its answer and makes a START there. (A STOP there, after an
                # acknowledge, is `last` of the part.)
                bits = s.rng.randrange(0, 9 if byte and by == "start" else 8)
            else:
                byte = s.rng.randrange(0, len(part["data"]) + 1)
                # Before the first bit of a byte written is where the standard has a START or a STOP: not a cut.
                # Before the first bit of the address it is a transfer with nothing in it
                bits = s.rng.randrange(0 if byte == 0 else 1, 8)
            if "eighth" in OPEN_FAULTS and version == "line unit" and (byte, bits, by) == (0, 7, "start"):
                bits = 6
            part["cut"], part["last"] = (byte, bits, by), "nack"
            del parts[index + 1:]
            if by == "start":
                parts.append(draw_segment(4, s.choice(("write", "read")), True))

        def labels_of(part, index):
            """The kind of byte number `index` of a part, for the bins."""
            if index == 0:
                return "address"
            if part["read"]:
                return "data read"
            return "register number" if index == 1 else "data written"

        def flush(time):
            """A START or a STOP: a high byte that waits is written now, with the low byte that the word has."""
            if w.held is None:
                return
            word, high = w.held
            for old in model.possible(word, time, time + LAG):
                model.change(word, time, time + LAG, old & 0xFF | high << 8)
            w.held = None

        def store(register, value, time):
            """A data byte of a write is whole."""
            word = register >> 1
            if not register & 1:
                w.held = (word, value)
            else:
                if w.held is not None:
                    model.change(word, time, time + LAG, w.held[1] << 8 | value)
                else:
                    for old in model.possible(word, time, time + LAG):
                        model.change(word, time, time + LAG, old & 0xFF00 | value)
                w.held = None

        async def send(value, bits=8):
            """The first `bits` bits of a byte. Returns when the last clock began."""
            if sessions.PLANT == "bit" and value & 7 == 5 and bus.state == "write":
                value ^= 0x40
            rose = None
            for k in range(bits):
                seen, rose = await bus.bit(value >> (7 - k) & 1)
                assert bus.blind or seen == value >> (7 - k) & 1, (
                    f"the controller sends a 1 in bit {k} of the byte 0x{value:02X} at {rose:.0f} ns, and SDA is low")
            return rose

        async def transaction(parts, t, judged=True):
            """Runs a plan. Checks every acknowledge and every byte read, and keeps the model of the registers."""
            bus.t = t
            bus.state = "address" if parts[0]["ours"] else "for another"
            await bus.start()
            began = when = bus.begin
            index, cut_seen = 0, None
            while index < len(parts):
                part = parts[index]
                mine = part["ours"]
                cut = part["cut"]
                segment_start = when
                bus.state = "address" if mine else "for another"
                # The address
                if cut and cut[0] == 0:
                    await send(part["head"], cut[1])
                else:
                    await send(part["head"])
                    # Another device acknowledges its address: the controller plays it. That the chip is silent
                    # there is seen in who drives the wire
                    level, _ = await bus.bit(1 if mine else 0)
                    if judged and mine:
                        assert not level, f"our address byte 0x{part['head']:02X} at {segment_start:.0f} ns was not acknowledged"
                if cut and cut[0] == 0:
                    pass
                elif not part["read"]:
                    bus.state = "write" if mine else "for another"
                    for number, value in enumerate(part["data"], 1):
                        if cut and cut[0] == number:
                            await send(value, cut[1])
                            break
                        await send(value)
                        whole = now()                   # the falling edge of the eighth clock
                        if mine and judged and number == 1:
                            w.pointers = {value}
                        elif mine and judged:
                            register, = w.pointers
                            store(register, value, whole)
                            w.pointers = {(register + 1) & 0xFF}
                            w.stored.append([whole, None])
                        level, _ = await bus.bit(1 if mine else 0)          # the other device acknowledges
                        if mine and judged and number > 1:
                            w.stored[-1][1] = now()
                        if judged and mine:
                            assert not level, f"byte {number} of a write at {whole:.0f} ns was not acknowledged"
                elif mine:
                    bus.state = "read"
                    await read_part(part, segment_start, judged)
                else:
                    for number, value in enumerate(part["data"]):       # the other device sends, and the controller plays it
                        await send(value)
                        await bus.bit(0 if number + 1 < part["count"] else 1)
                # The condition that ends the part
                which = cut[2] if cut else part["end"]
                if part["read"] and part["last"] == "ack" and not cut:
                    when = await stop_in_acknowledge()
                else:
                    when = await bus.condition(which, after=None if not cut else 1 if which == "start" else 0)
                if judged:
                    flush(when)
                if cut:
                    cut_seen = dict(by=which.upper(), byte=labels_of(part, cut[0]), **{"after bit": cut[1]})
                    w.spans.append((when - 2 * (t["low"] + t["high"]), when + 100))
                elif part["read"] and part["last"] == "ack":
                    cut_seen = dict(by="STOP", byte="data read", **{"after bit": 8})
                    w.spans.append((when - 2 * (t["low"] + t["high"]), when + 100))
                index += 1
                if which == "stop" and index < len(parts):
                    await bus.start()                   # a STOP and a START in place of a repeated START
                    when = bus.begin
            bus.state, bus.words = "free", ()
            if judged and not any(part["ours"] for part in parts):
                mine_spans = [(a, b) for a, b in w.drives if b > began and a < when]
                assert not mine_spans and released(), (
                    f"the chip drove SDA in a transfer for another address, from {began:.0f} to {when:.0f} ns"
                    + (f": {mine_spans[0][0]:.0f} to {mine_spans[0][1]:.0f} ns" if mine_spans else ""))
            return began, when, cut_seen

        async def stop_in_acknowledge():
            """The last byte of a read is whole. The controller acknowledges it and lets SDA go in the same clock."""
            t = bus.t
            await bus.wait(t["hold"])
            bus.sda.drive(0)
            await bus.wait(t["low"] - rise_ns - t["hold"])
            await bus.up()
            await bus.wait(t["su_sto"])
            bus.sda.release()
            if not await bus.sda.wait_level(1, rise_ns + 2_000):
                raise AssertionError(f"SDA stays low after an acknowledge and a STOP in one clock at {now():.0f} ns")
            bus.free_at = now()
            return bus.free_at

        async def read_part(part, segment_start, judged):
            """Reads the bytes of one part from the target. Returns how many were whole."""
            cut = part["cut"]
            firsts = [segment_start]                    # when each byte began: the word of a pair is taken before
            got, times = [], []
            for number in range(1, part["count"] + 1):
                bits = cut[1] if cut and cut[0] == number else 8
                value = 0
                for k in range(bits):
                    seen, rose = await bus.bit(1)
                    value = value << 1 | seen
                    if k == 0:
                        firsts.append(rose)
                if bits < 8:
                    got.append((value, bits))
                    break
                got.append((value, 8))
                if cut and cut[0] == number:
                    break                               # the START comes in the clock of the answer
                last = number == part["count"]
                if last and part["last"] == "ack":
                    break                               # the acknowledge comes with the STOP
                await bus.bit(1 if last else 0)
            whole = sum(1 for _, bits in got if bits == 8)
            if not judged:
                return whole
            # Each pointer that the model allows is tried: a read that did not end with a refusal leaves more than one
            good, why = set(), ""
            for pointer in sorted(w.pointers):
                problem = compare(pointer, got, firsts)
                if problem:
                    why = problem
                else:
                    good.add(pointer)
            if not good and len(w.pointers) == 1:
                # What the registers around the place hold tells where the target really was
                first = min(w.pointers)
                why += ". The registers before and after hold " + ", ".join(
                    f"{(first + k) & 0xFF}: {'/'.join(f'{v:02X}' for v in sorted(model.byte((first + k) & 0xFF)))}"
                    for k in range(-3, len(got) + 3))
            assert good, (f"a read of {len(got)} bytes at {segment_start:.0f} ns: {why}. "
                          f"It gave {bytes(value for value, _ in got).hex()}")
            # The thread goes on after the last byte that went out whole. With the line unit, a read that did not end
            # with a refusal has taken one byte more into the buffer of the unit, and a second one when the first bit
            # of that one has gone out
            step = {whole}
            if version == "line unit" and part["last"] == "ack" and not cut:
                step = {whole + 1}
            elif version == "line unit" and cut and cut[0] > 0 and cut[1] == 8:
                step = {whole}                          # SDA was high when SCL rose: a refusal, and then the START
            elif version == "line unit" and cut and cut[0] > 0:
                step = {whole + 2} if got[-1][1] else {whole + 1, whole + 2}
            w.pointers = {(pointer + k) & 0xFF for pointer in good for k in step}
            return whole

        def compare(pointer, got, firsts):
            """None if the bytes read are what the registers from `pointer` on held when each word was taken."""
            snap = None
            for k, (value, bits) in enumerate(got):
                if not bits:
                    break                               # the condition came before the first bit: nothing to compare
                register = (pointer + k) & 0xFF
                word = register >> 1
                if not register & 1 or snap is None:
                    # The word is taken up to two bytes before its high byte goes out
                    early, late = firsts[max(k - 1, 0)] - 100, firsts[k + 1]
                    snap = model.possible(word, early, late)
                want = {half(v, register) >> (8 - bits) for v in snap}
                if value not in want:
                    return (f"byte {k + 1}, register {register}, gives 0x{value:02X} in {bits} bits, and the register "
                            f"holds {[hex(v) for v in sorted(want)]}")
                if bits == 8:
                    kept = {v for v in snap if half(v, register) == value}
                    if len(snap) > 1:
                        for written, entry in w.writes:
                            if written == word and entry[1] >= firsts[max(k - 1, 0)] - 100 and entry[0] <= firsts[k + 1]:
                                s.cover(CHANGE, seen="new" if entry[2] in kept else "old", version=version)
                    snap = kept if not register & 1 else None
            return None

        async def spikes():
            """Low pulses of less than 50 ns on either wire, at moments of their own, for the whole session."""
            rng = random.Random(s.rng.random())
            while not w.over:
                await delay(rng.uniform(200, 40_000))
                pin, name = rng.choice(((pulse_sda, "SDA"), (pulse_scl, "SCL")))
                seen.append(dict(wire=name, bus=bus.state, **{"SCL is": "high" if scl.read() else "low"}))
                pin.drive(0)
                length = rng.uniform(15, SPIKE)
                if PULSES:
                    s.note(f"{now():.1f} ns: pulse on {name} for {length:.1f} ns, clock {bus.clock}, SCL {scl.read()}, SDA {sda.read()}")
                await delay(length)
                pin.release()

        async def round_(after_stop=None):
            """One transaction with all that goes with it. Returns its kind."""
            longest = max(1, min(60, int(w.budget / 4 / (9 * limits.period))))
            parts, kind = draw_plan(longest)
            if after_stop and after_stop["when"] == "write, a high byte waits" and s.chance(0.5):
                # What found the fault `held`: the read ends with an acknowledge and a STOP in one clock
                parts, kind = [draw_segment(4, "read", True)], "read"
                parts[0]["last"] = "ack"
            t, bins = draw_times()
            pauses = {}
            clocks = sum(9 * (1 + (part["count"] if part["read"] else len(part["data"]))) for part in parts)
            if s.chance(0.25):
                for _ in range(s.choice((1, 1, 2))):
                    length = s.choice((s.rng.uniform(100, 20_000), s.rng.uniform(20_000, 120_000)))
                    pauses[s.rng.randrange(min(clocks, 40))] = (length, s.choice(("low", "high")))
            if any(part["cut"] for part in parts) or len(parts) > 2:
                pauses = {}                             # the clocks of a part that was cut count from another place
            bus.pauses = pauses
            if not legal(parts):
                return None
            bus.words = tuple(sorted(in_use(parts)))
            text = "; ".join(describe(part) for part in parts)
            s.note(f"{now():.0f} ns: {text}. low {t['low']:.0f} high {t['high']:.0f} hold {t['hold']:.0f} "
                   f"START {t['hd_sta']:.0f}/{t['su_sta']:.0f} STOP {t['su_sto']:.0f} free {t['buf']:.0f}, pauses {pauses}")
            phase = s.turn(chip)
            pointer = min(w.pointers)
            began, ended, cut_seen = await transaction(parts, t)
            w.reserved.clear()
            if w.error:
                raise w.error
            assert w.stretched is None, f"the chip drove SCL at {w.stretched:.0f} ns"
            # Coverage
            if after_stop:
                s.cover(STOP, **after_stop, then=kind)
            if w.cut:
                s.cover(CUT, **w.cut, then=kind)
            w.cut = cut_seen
            if kind == "another":
                part = parts[0]
                s.cover(OTHERS, address=part["which"], kind="read" if part["read"] else "write", bytes=part["count"],
                        **{"ours as data": part["as_data"]})
            elif not cut_seen and not any(part["last"] == "ack" for part in parts) and len(parts) <= 2:
                written = sum(len(part["data"]) for part in parts if not part["read"])
                read = sum(part["count"] for part in parts if part["read"])
                first = parts[0]["data"][0] if parts[0]["data"] else pointer
                register = "first" if first == 0 else "last" if first == 255 else "odd" if first & 1 else "even"
                s.cover(TRANSFER, version=version, kind=kind, written=written, read=read, register=register, turn=phase[0],
                        part=phase[1], **bins, **{"passes the last": first + max(written - 1, 0) + read > 256})
            for clock, (length, level) in pauses.items():
                label = clock_label(parts, clock)
                if label:
                    s.cover(PAUSE, clock=label[1], byte=label[0], SCL=level, length=length)
            w.budget -= ended - began + t["buf"]
            if began >= LOOK or s.chance(0.15):
                await look("after " + text)
            return kind

        async def look(what):
            """With the bus free and the host quiet: every register is what the session says, for the host."""
            w.hold = True
            while w.calling:
                await delay(500)
            if w.error:
                raise w.error
            await delay(LAG)
            at_host = await chip.host(lambda link: sensor.read(0, 256))
            for register in range(256):
                want = model.byte(register)
                assert at_host[register] in want, (f"{what}: register {register} is 0x{at_host[register]:02X} for the "
                                                   f"host, and it holds {[hex(v) for v in sorted(want)]}")
            w.hold = False

        def clock_label(parts, clock):
            """(kind of byte, clock 1 to 9) of clock number `clock` of the first part."""
            part = parts[0]
            size = 1 + (part["count"] if part["read"] else len(part["data"]))
            if clock >= 9 * size:
                return None
            return labels_of(part, clock // 9), clock % 9 + 1

        def describe(part):
            what = f"read {part['count']}" if part["read"] else f"write {part['data'].hex() or 'nothing'}"
            cut = f", {part['cut'][2].upper()} after bit {part['cut'][1]} of byte {part['cut'][0]}" if part["cut"] else ""
            last = ", acknowledge and STOP in one clock" if part["read"] and part["last"] == "ack" else ""
            return f"0x{part['head']:02X} {what}{cut}{last}, then {part['end']}"

        def in_use(parts):
            """The words that a plan writes or reads, as far as the session knows where it begins."""
            words, pointers = set(), set(w.pointers)
            for part in parts:
                if not part["ours"]:
                    continue
                if not part["read"] and part["data"]:
                    first = part["data"][0]
                    words |= {((first + k) & 0xFF) >> 1 for k in range(len(part["data"]) - 1)}
                    pointers = {(first + len(part["data"]) - 1) & 0xFF}
                elif part["read"] and len(pointers) == 1:
                    first = min(pointers)
                    words |= {((first + k) & 0xFF) >> 1 for k in range(part["count"])}
                    pointers = {(first + part["count"]) & 0xFF}
            return words

        def legal(parts):
            """A START or a STOP in a byte that the target sends needs a 1 from it there: the controller can only
            pull SDA down. So the session must know what the register holds, and the host must leave it alone."""
            pointers, written = set(w.pointers), set()
            for part in parts:
                cut = part["cut"]
                if not part["ours"] or (cut and cut[0] == 0):
                    continue
                if not part["read"]:
                    whole = cut[0] - 1 if cut else len(part["data"])        # bytes that arrive whole
                    if whole >= 1:
                        first = part["data"][0]
                        pointers = {(first + whole - 1) & 0xFF}
                        written |= {(first + k) & 0xFF for k in range(whole - 1)}
                    continue
                if cut:
                    if len(pointers) != 1:
                        return False
                    register = (min(pointers) + cut[0] - 1) & 0xFF
                    values = model.byte(register)
                    high = cut[1] == 8 or min(values) >> (7 - cut[1]) & 1       # in the ninth clock the target sends nothing
                    if len(values) != 1 or not high or {register, register ^ 1} & written:
                        return False
                    w.reserved.add(register >> 1)
                pointers = {(pointer + part["count"]) & 0xFF for pointer in pointers}
            return True

        # ----------------------------------------------------------------------------------------- stop and start
        async def stop_and_start():
            """The host stops the thread at some moment of a transaction, and starts it again. The transaction is not
            judged. Afterwards the registers hold what they held, or what the transaction wrote before the stop, the
            chip drives nothing, and the next transaction is judged like any other."""
            longest = max(1, min(12, int(w.budget / 4 / (9 * limits.period))))
            parts, kind = draw_plan(longest)
            for part in parts:
                part["cut"], part["last"] = None, "nack"
            parts[-1]["end"] = "stop"                   # a cut that was drawn may have dropped the part with the STOP
            t, _ = draw_times()
            bus.pauses = {}
            clocks = sum(9 * (1 + (part["count"] if part["read"] else len(part["data"]))) for part in parts)
            free = s.chance(0.15)
            period = t["low"] + t["high"]
            after = s.rng.uniform(0, clocks * period + t["hd_sta"])
            if not free and s.chance(0.3):
                # Aimed: a write of a pair, and the controller holds the clock after the acknowledge of the high byte.
                # The stop comes there, where the high byte waits for the low one
                parts = [dict(read=False, end="stop", cut=None, last="nack", count=0, head=ours << 1, ours=True,
                              data=bytes([2 * s.rng.randrange(128), s.rng.randrange(256), s.rng.randrange(256)]))]
                bus.pauses = {29: (80_000, "low")}
                after = t["hd_sta"] + 29 * period + s.rng.uniform(5_000, 40_000)
            length = s.choice((s.rng.uniform(3_000, 100_000), s.rng.uniform(100_000, 400_000)))
            w.hold = True
            while w.calling:
                await delay(500)
            if w.error:
                raise w.error
            before = [model.now(index) for index in range(128)]
            state = {}

            def waits():
                """True if the target has acknowledged a byte for an even register and its low byte has not come."""
                part, whole = parts[0], (bus.clock - 19) // 9           # data bytes whose acknowledge is over
                return (not free and bus.state == "write" and bus.clock < 9 * (1 + len(part["data"])) and whole >= 1
                        and (part["data"][0] + whole - 1) % 2 == 0)

            async def stopper():
                await delay(after)
                state.update(asked=now(), when=bus.state, held=waits(), number=bus.clock)
                await chip.stop(place["thread"], place["cluster"])
                state["held"] &= waits()                # the stop takes the host some time: true at both ends
                await delay(length)
                if "held" in OPEN_FAULTS:
                    # What the program does not do when it begins: forget a high byte that waited. Traffic cannot
                    # do it for it: with the line unit a START after the start can already write that byte
                    await chip.write(place["cluster"], isa.data_address(place["thread"]) + lib.HELD, 0)
                await chip.start(place["thread"], place["cluster"])
                state["started"] = now()
            start = now()
            s.note(f"{start:.0f} ns: the host stops the thread {after:.0f} ns into {'a free bus' if free else '; '.join(describe(p) for p in parts)} for {length:.0f} ns")
            if free:
                await delay(max(bus.free_at + 2_000 - now(), 0))
                task = chip.spawn(stopper())
                await task
            else:
                bus.blind = True
                bus.t = t
                await delay(max(bus.free_at + t["buf"] - now(), 0))
                task = chip.spawn(stopper())
                try:
                    await transaction(parts, t, judged=False)
                finally:
                    bus.blind = False
                ended = now()
                await task
            await delay(s.rng.uniform(2_000, 6_000))
            assert released(), f"the thread runs again since {state['started']:.0f} ns, and the chip still holds a wire"
            assert sda.read() and scl.read(), "after a stop and a start a wire is low"
            bus.free_at = max(bus.free_at, now())
            # The registers: every word is as before, or has bytes of the transaction that the stop cut
            touched = {}
            for part in parts:
                if part["ours"] and not part["read"] and len(part["data"]) > 1 and not free:
                    for k, value in enumerate(part["data"][1:]):
                        touched.setdefault((part["data"][0] + k) & 0xFF, set()).add(value)
            at_host, counted = await chip.host(lambda link: (sensor.read(0, 256), sensor.written()))
            time = now()
            for index in range(128):
                allowed = set()
                for old in before[index]:
                    highs = {old >> 8} | touched.get(2 * index, set())
                    lows = {old & 0xFF} | touched.get(2 * index + 1, set())
                    allowed |= {high << 8 | low for high in highs for low in lows}
                value = at_host[2 * index] << 8 | at_host[2 * index + 1]
                assert value in allowed, (
                    f"after a stop ({state}) the registers {2 * index} and {2 * index + 1} hold 0x{value:04X} for the host. "
                    f"They held {[hex(v) for v in sorted(before[index])]}, and the transaction wrote "
                    f"{ {r: [hex(v) for v in sorted(values)] for r, values in touched.items() if r >> 1 == index} }")
                model.change(index, time, time, value)
            # The thread begins at register 0 again. If it ran again before the transaction was over, a later part
            # of the transaction may have moved it
            alone = free or len(parts) == 1 or state["started"] > ended
            w.pointers, w.held, w.stops = ({0} if alone else set(range(256))), None, w.stops + 1
            w.stored, w.base = [], counted
            w.spans.append((start, now()))
            w.hold = False
            when = "bus free" if free or state["when"] == "free" else "for another" if state["when"] == "for another" else \
                "address" if state["when"] == "address" else "read" if state["when"] == "read" else \
                "register number" if state["number"] <= 18 and state["when"] == "write" else \
                "write, a high byte waits" if state["held"] else "write"
            w.budget -= now() - start
            return dict(version=version, when=when, **{"stopped for": length})

        # ----------------------------------------------------------------------------------------- the session
        host = chip.spawn(host_calls()) if place["host_calls"] else None
        seen = []
        if place["spikes"]:
            chip.spawn(spikes())
        await delay(3_000 + s.rng.uniform(0, 300))
        after_stop = None
        for number in range(s.between(5, 40)):
            if w.budget < 40 * limits.period:
                break
            if s.chance(0.06) and w.stops < 3:
                after_stop = await stop_and_start()
                continue
            kind = await round_(after_stop)
            if kind:
                after_stop = None
        # The end: the host and the wire see the same registers, and nobody saw an error
        w.over = True
        if host:
            await host
        if w.error:
            raise w.error
        await delay(2 * limits.period + LAG)
        flush(now())
        t, _ = draw_times()
        first = s.rng.randrange(256)
        w.cut = None
        parts = [dict(read=False, end="start", cut=None, last="nack", data=bytes([first]), count=0, head=ours << 1, ours=True),
                 dict(read=True, end="stop", cut=None, last="nack", data=b"", count=24, head=ours << 1 | 1, ours=True)]
        bus.pauses = {}
        s.note(f"{now():.0f} ns: the last read, from register {first}. low {t['low']:.0f} high {t['high']:.0f} hold {t['hold']:.0f} "
               f"START {t['hd_sta']:.0f}/{t['su_sta']:.0f} STOP {t['su_sto']:.0f} free {t['buf']:.0f}")
        await transaction(parts, t)
        at_host, counted = await chip.host(lambda link: (sensor.read(0, 256), sensor.written()))
        for register in range(256):
            want = model.byte(register)
            assert at_host[register] in want, (f"at the end register {register} is 0x{at_host[register]:02X} for the host, "
                                               f"and it holds {[hex(v) for v in sorted(want)]}")
        assert counted == (w.base + len(w.stored)) & 0xFFFF, \
            f"written() says {counted} at the end, and the wire wrote {w.base + len(w.stored)} bytes"
        for sample in seen:
            s.cover(SPIKES, **sample)
        assert released(), "at the end the chip holds a wire"
        assert not driven_high, driven_high[0]
        assert w.stretched is None, f"the chip drove SCL at {w.stretched:.0f} ns"
        if not w.stops:
            errors = await chip.read(place["cluster"], isa.sys_address("ERR"), 2)
            assert errors == [0, 0], f"ERR and ERR2 are {errors} at the end"
        # The rules of the checker are those of the mode. A clock at the rate of the README is faster than the mode
        # allows, and the session makes a START and a STOP in the middle of a byte on purpose.
        faster = ("I2C-FREQ", "I2C-TLOW", "I2C-THIGH", "I2C-VD-DAT") if (version, mode) in (("thread", "fast"), ("line unit", "fast_plus")) else ()
        # With pulses on the wires the checker is not asked: a pulse next to an edge moves that edge for it, or makes
        # a clock, and it reports that many clocks later. There the session judges alone: every acknowledge, every
        # byte and every moment at which the chip drives a wire. The sessions without pulses have the checker
        chip.report.violations[:] = [v for v in chip.report.violations if v.rule not in faster and not place["spikes"]
                                     and not any(low <= v.time_ns <= high for low, high in w.spans)]
        chip.report.clean()
        s.cover(SETUP, version=version, mode=mode, thread=place["thread"], cluster=place["cluster"], group=place["group"],
                rise=place["rise"], turn=int(s.phase), part=s.phase % 1, neighbours=place["neighbours"],
                **{"chip ppm": place["chip_ppm"], "controller ppm": place["controller_ppm"],
                   "host reads": place["host_reads"], "host calls": place["host_calls"]})


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "i2c_target", session, limit_ms=600)
