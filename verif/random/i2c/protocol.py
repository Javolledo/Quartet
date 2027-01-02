"""Random sessions of the I2C controller of examples/i2c. PLAN.md has the requirements and the bins.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/i2c

The host side is the driver of the example, with its calls in any order. The targets, the other controller and the
checker are those of verif/devices/i2c. A fourth driver of this file holds a wire or pulls it for a moment, which no
device model does. The target of the example has its sessions in verif/random/i2c_target.
"""
import copy
import importlib.util
import os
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

CLOCK = 1e9 / 60_000_000                # ns
UNIT = 65536 * CLOCK                    # ns: the unit of the patience of the driver
TOP = {"standard": 100_000, "fast": 400_000, "fast_plus": 1_000_000}        # bit/s
LOWEST = {"standard": 30_000, "fast": 120_000, "fast_plus": 450_000}        # of the sessions
RISE = {"standard": 1000, "fast": 300, "fast_plus": 120}                    # ns: the slowest that UM10204 allows
LOWEST_ADDRESS, HIGHEST_ADDRESS = 0x08, 0x77                                # the others are reserved (UM10204 table 4)

# Errors planted on purpose, QUARTET_PLANT=name: (file of the example, text, text that replaces it).
PLANTS = {
    # the acknowledge of a byte that was written is not looked at
    "deaf": ("controller.s", "        bz nacked                   ; the ninth", "        nop                         ; the ninth"),
    # SDA is low at the start: the nine clocks come at once, without the wait for the other device
    "hasty": ("controller.s", "low1:   ld r4, [CHUNK]", "low1:   ldi r4, 4"),
}
# "swap": the sensor model gives two bytes of a read in the wrong order. "last": the driver of the host acknowledges
# the last byte of a read like the others
OTHER_PLANTS = ("swap", "last")
# Faults that the sessions found and that nobody has corrected yet, each with its smallest case in faults/protocol.py.
# While a name is here the sessions stay away from it, so that they can look for the next one.
#   "restart": another controller starts with us, and both make a repeated START in the same place. The chip does
#           not look at the wires while it waits to make its own, so it puts a START or a bit into the address that
#           the other one is already sending. The sessions let two controllers meet only where ours has no repeated START
#   "slower": another controller starts with us and its clock is faster than ours. The chip looks at SCL only at the
#           end of its own high time, and misses clocks of the other one. The sessions let two controllers start
#           together only when ours is set to three quarters of the highest rate of the mode or more
OPEN_FAULTS = sessions.open_faults("restart", "slower")

LENGTH = {"0": 0, "1": 1, "2": 2, "3 to 16": (3, 16), "more": (17, 222)}
KIND = ["write", "read", "write then read", "address only"]
SETUP = sessions.Group("i2c.setup", {
    "mode": [*TOP], "rate": ["highest of the mode", "lower"], "rise": ["none", "middle", "slowest of the mode"],
    "chip ppm": [-100, 0, 100], "thread": [0, 1, 2, 3], "cluster": [0, 1], "group": [0, 1, 2, 3],
    "turn": sessions.TURN, "part": sessions.PART, "neighbours": [False, True], "host reads": [False, True],
    "target changes SDA": ["with the clock", "as the model", "at the last moment"], "second device": ["memory", "ten bits"],
}, crosses=[("mode", "rise", "chip ppm"), ("mode", "rate", "neighbours"), ("mode", "target changes SDA", "rise"),
            ("mode", "thread"), ("mode", "turn")])
# One sample for each transfer that nothing disturbed
TRANSFER = sessions.Group("i2c.transfer", {
    "kind": KIND, "written": LENGTH, "read": LENGTH, "mode": [*TOP],
    "address": ["lowest allowed", "highest allowed", "other", "ten bits", "general call"],
    "data": ["none", "zeros", "ones", "alternating", "one bit", "other"],
    "end": ["good", "no acknowledge"], "pause before": {"none": 0, "short": (0.001, 50_000), "long": (50_000, 1e12)},
}, crosses=[("kind", "mode"), ("kind", "address"), ("written", "mode"), ("read", "mode"), ("data", "mode"),
            ("pause before", "mode"), ("kind", "end")])
# A byte that nobody acknowledged, and the transfer after it
NACK = sessions.Group("i2c.nack", {
    "at": ["address", "second address byte", "address after a repeated START", "first data", "middle data", "last data"],
    "then": KIND, "to": ["same address", "other address"],
}, crosses=[("at", "then"), ("at", "to")])
STRETCH = sessions.Group("i2c.stretch", {
    "clock": [*range(1, 10)], "byte": ["address", "data written", "data read"],
    "length": ["under one bit", "1 to 10 bits", "long"], "by": ["the target", "another device"],
}, crosses=[("clock", "byte"), ("length", "byte"), ("by", "length")])
# A wire that somebody holds low: before a START, or SCL longer than the limit inside a transfer
HELD = sessions.Group("i2c.held", {"wire": ["SCL", "SDA"], "end": ["let go in time", "never", "freed by clocks"]},
                      crosses=[("wire", "end")])
FREED = sessions.Group("i2c.freed", {"clocks": [*range(1, 10)]})
# The clock in which SCL was held for longer than the limit
GIVEN_UP = sessions.Group("i2c.given up", {
    "byte": ["address", "data written", "data read", "condition"], "clock": [0, *range(1, 10)]})
# Another controller on the bus
RIVAL = sessions.Group("i2c.rival", {
    "bus": ["busy with a transfer of another", "STOP of another just seen", "started together"],
    "decided": ["nothing to decide", "address, we win", "address, they win", "direction, we win", "direction, they win",
                "data, we win", "data, they win", "our refusal of a byte, they win", "STOP against data, we win",
                "STOP against data, they win", "STOP against data, both in one transfer"],
    "their rate": ["faster", "same", "slower"], "ours": KIND[:3],
}, crosses=[("bus", "their rate")])
TRIES = sessions.Group("i2c.tries", {"lost": {"1": 1, "2": 2, "more": (3, 99)}, "end": ["got through", "gave up"]},
                       crosses=[("lost", "end")])
# The host stops the thread and starts it again
STOP = sessions.Group("i2c.stop", {
    "moment": ["at rest", "before the call", "before the START", "in the address", "in data", "while stretched",
               "at the end"],
    "stopped for": {"under 0.3 ms": (0, 300_000), "more": (300_000, 1e12)},
    "told": ["the call is good", "TimeoutError"], "after": ["the same object goes on", "a new object"],
    "call": ["write", "write then read", "memory write", "memory read"],
}, crosses=[("moment", "told"), ("moment", "stopped for"), ("told", "after")])
SPIKE = sessions.Group("i2c.spike", {
    "wire": ["SDA", "SCL"], "SCL is": ["low", "high"], "we": ["send", "receive"], "mode": ["fast", "fast_plus"],
}, crosses=[("wire", "SCL is", "we")])
MEMORY = sessions.Group("i2c.memory", {
    "call": ["write", "read"], "bytes": {"1": 1, "2 to 8": (2, 8), "more": (9, 256)},
    "pages": {"1": 1, "2": 2, "more": (3, 32)}, "from": ["start of a page", "inside a page"],
    "write cycle": {"short": (0, 300_000), "long": (300_000, 1e9)},
}, crosses=[("call", "bytes"), ("call", "pages", "from")])


def planted(name):
    """A copy of the example with one change. The driver then takes its program from the copy."""
    folder = Path(tempfile.mkdtemp(prefix="plant-"))
    for path in EXAMPLE.glob("*.s"):
        shutil.copy(path, folder)
    file, old, new = PLANTS[name]
    text = (folder / file).read_text()
    assert old in text, f"the planted error '{name}' no longer fits {file}"
    (folder / file).write_text(text.replace(old, new))
    return folder


class Mirror:
    """What the targets of the bus hold, as the transfers that ended must have left them.

    transfer() says what one transfer must do on the wire and changes the content, so a copy is asked first and kept
    when the transfer has really done that."""

    def __init__(self, place, values):
        self.address, self.second, self.second_address = place["address"], place["second"], place["second_address"]
        self.general = place["general"]
        self.store = {"sensor": bytearray(values["sensor"]), "memory": bytearray(values["second"]),
                      "ten": bytearray(values["second"])}
        self.pointer = {"sensor": 0, "memory": 0, "ten": 0}
        self.read_only = {"sensor": set(place["read_only"]), "memory": set(), "ten": set()}
        self.calls = []                 # the bytes of the general calls

    def who(self, address, ten_bit):
        """The device that takes this address, and how many of its bytes somebody acknowledges."""
        if ten_bit:
            if self.second != "ten bits" or address >> 8 != self.second_address >> 8:
                return None, 0
            return ("ten", 2) if address == self.second_address else (None, 1)
        if address == self.address:
            return "sensor", 1
        if address == self.second_address and self.second == "memory":
            return "memory", 1
        if address == 0 and self.general:
            return "general", 1
        return None, 0

    def take(self, name, data):
        """The device takes the bytes of a write one by one. Returns how many it acknowledges."""
        for index, value in enumerate(data):
            if name == "general":
                self.calls.append(value)
            elif index == 0:
                self.pointer[name] = value
            elif name == "memory":
                self.store[name][self.pointer[name]] = value
                self.pointer[name] = self.pointer[name] & 0xF8 | (self.pointer[name] + 1) & 0x07
            elif self.pointer[name] in self.read_only[name]:
                return index
            else:
                self.store[name][self.pointer[name]] = value
                self.pointer[name] = (self.pointer[name] + 1) & 0xFF
        return len(data)

    def give(self, name, count):
        data = bytearray()
        for _ in range(count):
            data.append(self.store[name][self.pointer[name]])
            self.pointer[name] = (self.pointer[name] + 1) & 0xFF
        return bytes(data)

    def transfer(self, address, write=b"", read=0, ten_bit=False):
        """(segments of the wire, bytes read or None, None or the refused byte as (an address, data bytes sent before
        it, its place in the list of the driver)). A segment is (first byte, the bytes after it, their acknowledges)."""
        write = bytes(write)
        head = [0xF0 | address >> 7 & 0x06, address & 0xFF] if ten_bit else [address << 1]
        name, answered = self.who(address, ten_bit)
        segments, place = [], 0
        if write or not read or ten_bit:
            if answered < len(head):
                return [(head[0], bytes(head[1:answered + 1]), "A" * answered + "N")], None, (True, 0, answered)
            taken = self.take(name, write)
            refused = taken < len(write)
            segments.append((head[0], bytes(head[1:]) + write[:taken + refused], "A" * (len(head) + taken) + "N" * refused))
            if refused:
                return segments, None, (False, taken, len(head) + taken)
            place = len(head) + len(write) + 1          # after the repeated START
        if not read:
            return segments, b"", None
        if name in (None, "general"):                   # nobody answers a read of the general call address
            return segments + [(head[0] | 1, b"", "N")], None, (True, 0, place)
        data = self.give(name, read)
        return segments + [(head[0] | 1, data, "A" * read + "N")], data, None


class Rival(device.I2cController):
    """Another controller. With `together` it starts when it sees the START of the chip, so that the bits decide."""
    together, late_ns = False, 0

    async def _start(self):
        if not self.together:
            return await super()._start()
        await self.sda.wait_level(0)
        if self.late_ns:
            await delay(self.late_ns)
        self.bus.sync()
        await self._hold_start()


class Swapped(device.I2cRegisterSensor):
    """The planted error of the device: the second and the third byte of a read change places."""

    def read_byte(self, index):
        if index == 1:
            self.held = super().read_byte(index)
            return super().read_byte(index)
        if index == 2:
            return self.held
        return super().read_byte(index)


def heads(checker, start=0):
    """What the checker has seen from transaction `start` on, as Mirror.transfer gives it."""
    return [[(s.head, bytes(s.data), "".join("A" if a else "N" for a in s.acks)) for s in t]
            for t in checker.transactions[start:]]


def text_of(transactions):
    def one(segments):
        return " + ".join("none" if head is None else f"{head:02X}:{data.hex()}:{acks}" for head, data, acks in segments)
    return "[" + ", ".join(one(t) for t in transactions) + "]"


def clock_labels(heads_written, written, read):
    """For each falling edge of SCL of a transfer, 0 being the one of the START: the clock that begins there, as
    (its byte, its bit from 1 to 9)."""
    labels = []

    def byte(kind):
        labels.extend((kind, bit) for bit in range(1, 10))
    for _ in range(heads_written):
        byte("address")
    for _ in range(written):
        byte("data written")
    if read:
        if labels:
            labels.append(("condition", 0))             # the repeated START
        byte("address")
        for _ in range(read):
            byte("data read")
    labels.append(("condition", 0))                     # the STOP
    return labels


def draw_data(s, count):
    kind = s.choice(("zeros", "ones", "alternating", "one bit", "other", "other")) if count else "none"
    if kind == "zeros":
        return bytes(count), kind
    if kind == "ones":
        return b"\xff" * count, kind
    if kind == "alternating":
        first = s.rng.getrandbits(1)
        return bytes((0x55, 0xAA)[(i + first) & 1] for i in range(count)), kind
    if kind == "one bit":
        return bytes(1 << s.rng.randrange(8) for _ in range(count)), kind
    return bytes(s.rng.randrange(256) for _ in range(count)), kind


def draw_place(s, clusters):
    mode = s.choice(TOP)
    speed = TOP[mode] if s.chance(0.7) else round(s.spread(LOWEST[mode], TOP[mode] * 0.98))
    rise = s.choice(("none", "middle", "slowest of the mode"))
    rise_ns = {"none": 0, "middle": s.rng.uniform(10, RISE[mode] - 10), "slowest of the mode": RISE[mode]}[rise]
    limits = device.MODES[mode]
    hold = s.choice(("with the clock", "as the model", "at the last moment"))
    hold_ns = {"with the clock": 0, "as the model": limits.hold,
               "at the last moment": limits.vd_dat - rise_ns - 5}[hold]
    sda, scl = s.rng.sample(isa.DRIVE_PINS[:8], 2)
    address = s.choice((LOWEST_ADDRESS, HIGHEST_ADDRESS, s.rng.randrange(0x09, 0x50), s.rng.randrange(0x58, 0x77)))
    second = s.choice(("memory", "ten bits"))
    second_address = s.rng.randrange(0x50, 0x58) if second == "memory" else s.rng.randrange(0x400)
    # A stretch of ten bits and more has to fit below the limit
    stretch_us = max(s.choice((150, 300, 600)), round(16e6 / speed))
    return dict(mode=mode, speed=speed, rise=rise, rise_ns=rise_ns, hold=hold, hold_ns=hold_ns, sda=sda, scl=scl,
                thread=s.choice(range(4)), cluster=s.choice(range(clusters)), group=s.choice(range(4)),
                chip_ppm=s.choice((-100, 0, 100)), address=address, second=second, second_address=second_address,
                read_only=s.rng.sample(range(256), 3), general=s.chance(0.5), stretch_us=stretch_us,
                free_us=s.choice((None, 8, 8)), busy_us=s.choice((500, 1500)), retries=s.choice((0, 1, 2, 3)),
                cycle_ns=s.choice((s.rng.uniform(20_000, 300_000), s.rng.uniform(300_000, 1_500_000))),
                neighbours=s.chance(0.4), host_reads=s.chance(0.3))


async def load(chip, place):
    board = Board(n_cluster=chip.clusters)
    folder, lib.HERE = lib.HERE, planted(sessions.PLANT) if sessions.PLANT in PLANTS else lib.HERE
    try:
        lib.add(board, cluster=place["cluster"], threads=(place["thread"],), group=place["group"],
                pins=(place["sda"], place["scl"]), speed=place["speed"], stretch_us=place["stretch_us"],
                free_us=place["free_us"], busy_us=place["busy_us"], retries=place["retries"])
    finally:
        lib.HERE = folder
    if place["neighbours"]:
        others = [t for t in range(4) if t != place["thread"]]
        sessions.busy_neighbours(board, assemble, others, place["cluster"], group=(place["group"] + 1) % 4)
    await chip.load(board)


class ReadsLast(lib.I2cController):
    """The planted error "last": the driver of the host acknowledges the last byte of a read."""

    def transfer(self, address, write=b"", read=0, ten_bit=False):
        if not read:
            return super().transfer(address, write, read, ten_bit)
        old, lib.READ_LAST = lib.READ_LAST, lib.READ
        try:
            return super().transfer(address, write, read, ten_bit)
        finally:
            lib.READ_LAST = old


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
    mode, speed, rise_ns, limits = place["mode"], place["speed"], place["rise_ns"], device.MODES[place["mode"]]
    period = 1e9 / speed
    limit_ns = place["stretch_us"] * 1000
    where = dict(thread=place["thread"], cluster=place["cluster"])
    page = isa.data_address(place["thread"])
    async with Chip(dut, {place["sda"]: 0, place["scl"]: 1}, ppm=place["chip_ppm"], clusters=clusters) as chip:
        for name in ("sda", "scl"):
            chip.pull(place[name], rise_ns=rise_ns)
        chip.spawn(s.watch(chip))
        sda, scl = chip.wire(place["sda"]), chip.wire(place["scl"])
        driven_high = []
        for pin, name in ((sda, "SDA"), (scl, "SCL")):
            chip.spawn(never_high(pin, name, driven_high))

        def wires(slot):
            return chip.wire(place["sda"], slot), chip.wire(place["scl"], slot)
        values = {"sensor": bytes(s.rng.randrange(256) for _ in range(256)),
                  "second": bytes(s.rng.randrange(256) for _ in range(256))}
        kind = Swapped if sessions.PLANT == "swap" else device.I2cRegisterSensor
        sensor = kind(*wires(0), place["address"], registers=dict(enumerate(values["sensor"])),
                      read_only=tuple(place["read_only"]), mode=mode, hold_ns=place["hold_ns"],
                      general_call=place["general"])
        if place["second"] == "memory":
            second = device.I2cEeprom24C02(*wires(1), place["second_address"], write_cycle_ns=place["cycle_ns"],
                                           contents=values["second"], mode=mode, hold_ns=place["hold_ns"])
        else:
            second = device.I2cRegisterSensor(*wires(1), place["second_address"], ten_bit=True, mode=mode,
                                              registers=dict(enumerate(values["second"])), hold_ns=place["hold_ns"])
        rival = Rival(*wires(2), mode, timebase=Timebase(ppm=s.choice((-100, 0, 100))))
        hold_sda, hold_scl = wires(3)
        checker = device.I2cChecker(sda, scl, chip.report, mode=mode)
        for model in (sensor, second, checker):
            chip.spawn(model.run())
        await load(chip, place)
        if place["host_reads"]:
            chip.spawn(sessions.host_reads(chip, s, place["cluster"]))
        driver = ReadsLast if sessions.PLANT == "last" else lib.I2cController
        w = SimpleNamespace(mirror=Mirror(place, values), done=0, spans=[], loose=False, budget=8e6, after_nack=None,
                            i2c=await chip.host(lambda link: driver(link, **where)), last=None, again=None)
        memory = lib.Eeprom24C02(w.i2c, place["second_address"], write_cycle=int(place["cycle_ns"] / UNIT) + 3)
        absent = [a for a in range(LOWEST_ADDRESS, HIGHEST_ADDRESS + 1)
                  if a not in (place["address"], place["second_address"])]
        free = [r for r in range(256) if not any((r + k) & 0xFF in place["read_only"] for k in range(40))]

        def now():
            return get_sim_time("ns")

        def worst(written, read, extra=0):
            """ns that a transfer of this size may take, with the words that the host writes and reads for it."""
            count = written + read + 6
            return 9 * count * (1.3 * period + rise_ns) + count * 6_000 + extra + 100_000

        async def call(function, worst_ns):
            """One call of the driver. (What it returned, None), or (None, the error that it raised)."""
            w.i2c.patience = int(worst_ns / UNIT) + 3
            try:
                return await chip.host(lambda link: function()), None
            except (lib.I2cError, TimeoutError) as error:
                return None, error

        def ours(args, got, error):
            """The end of one transfer of the host against the mirror. Returns its segments on the wire."""
            trial = copy.deepcopy(w.mirror)
            segments, data, nack = trial.transfer(*args)
            what = f"transfer(0x{args[0]:02X}, write={bytes(args[1]).hex() or 'none'}, read={args[2]}, ten_bit={args[3]})"
            if nack:
                assert isinstance(error, lib.Nack), f"{what} must end with Nack at {nack}, and it gave {error or got!r}"
                found = (error.address, error.sent, error.command)
                assert found == nack, f"{what}: Nack says (address, sent, command) = {found}, and the target refused {nack}"
            else:
                assert error is None, f"{what} raised {type(error).__name__}: {error}"
                assert got == data, f"{what} returned {got.hex()}, and the target holds {data.hex()}"
            w.mirror = trial
            return segments

        def theirs(args, result):
            """The same for a transfer of the other controller that went through."""
            trial = copy.deepcopy(w.mirror)
            segments, data, nack = trial.transfer(*args)
            assert bytes(result.data) == (data or b""), f"the other controller read {bytes(result.data).hex()}, not {(data or b'').hex()}"
            w.mirror = trial
            return segments

        async def wire(expected, what):
            """Nothing lost, nothing twice, nothing invented: the transactions since the last look, and the targets."""
            await delay(300)
            seen = heads(checker, w.done)
            w.done = len(checker.transactions)
            if w.loose:
                # Something cut a transfer before this one: the checker still holds the segments of that one
                flat = [segment for transaction in seen for segment in transaction if segment[0] is not None]
                wanted = [segment for transaction in expected for segment in transaction]
                good = flat[len(flat) - len(wanted):] == wanted
            else:
                good = seen == expected
            assert good, f"{what}: the wire had {text_of(seen)}, and the host asked for {text_of(expected)}"
            w.loose = False
            devices(what)

        def devices(what):
            for name, model, content in (("sensor", sensor, sensor.registers),
                                         (place["second"], second, getattr(second, "memory", None) or second.registers)):
                key = "sensor" if name == "sensor" else "memory" if name == "memory" else "ten"
                wrong = [i for i in range(256) if content[i] != w.mirror.store[key][i]]
                assert not wrong, (f"{what}: the {name} holds 0x{content[wrong[0]]:02X} at {wrong[0]}, and the host "
                                   f"left 0x{w.mirror.store[key][wrong[0]]:02X} there ({len(wrong)} bytes differ)")
            assert sensor.general_calls == w.mirror.calls, f"{what}: general calls {sensor.general_calls}, asked {w.mirror.calls}"

        def released():
            return all(int(pin.used.value) >> 4 == 0 for pin in (sda, scl))

        # ----------------------------------------------------------------------------------------- what the host asks
        def draw_transfer(longest, again=None):
            """One transfer of any kind: (address, write, read, ten_bit), its kind and the bin of its data.
            again: to the device and the address of the transfer before."""
            who = s.choice(("sensor",) * 7 + ("second",) * 3 + ("absent", "general", "general", "ten bits absent"))
            kind = s.choice(KIND)
            if again:
                who = again[0]
            count = min(longest, s.choice((1, 1, 2, s.between(3, 16), s.between(3, 16), s.between(17, 200))))
            read = min(longest, s.choice((1, 2, s.between(3, 16), s.between(3, 16), s.between(17, 200))))
            ten_bit = False
            if who == "sensor":
                address = place["address"]
                register = s.choice((0, 255, s.rng.randrange(256), s.choice(free), s.choice(free)))
                if s.chance(0.25) and count > 1:
                    # A register that refuses its byte, as the first, a middle or the last one of the data
                    at = s.choice((1, count - 1, s.rng.randrange(1, count)))
                    register = (s.choice(place["read_only"]) - at + 1) & 0xFF
            elif who == "second" and place["second"] == "memory":
                address, register, count = place["second_address"], s.rng.randrange(256), 1     # the word address only
            elif who == "second":
                address, register, ten_bit = place["second_address"], s.choice((0, 255, s.rng.randrange(256))), True
            elif who == "absent":
                address, register = s.choice(absent), 0
            elif who == "general":
                address, register = 0, s.rng.randrange(256)     # nobody answers a read of it
            else:
                # Ten bits that nobody has: with the first byte of the one that is there, or with another
                other = place["second_address"] ^ (1 << s.rng.randrange(8) if s.chance(0.6) else 0x100 << s.rng.randrange(2))
                address, register, ten_bit = other & 0x3FF, 0, True
            if again:
                address = again[1]
            w.again = (who, address)
            data, bin = draw_data(s, count - 1 if kind in ("write", "write then read") else 0)
            if kind == "write":
                return (address, bytes([register]) + data, 0, ten_bit), kind, bin
            if kind == "read":
                return (address, b"", read, ten_bit), kind, "none"
            if kind == "write then read":
                # Both together have to fit in the list of the driver
                read = min(read, w.i2c.longest_read(1 + len(data), ten_bit))
                return (address, bytes([register]) + data, read, ten_bit), kind, bin
            return (address, b"", 0, ten_bit), kind, "none"

        def draw_safe(longest, kinds=("write", "write then read")):
            """A transfer with the sensor that every byte of is acknowledged."""
            kind = s.choice(kinds)
            count = min(longest, s.choice((1, 2, s.between(3, 8))))
            read = min(longest, s.choice((1, 2, s.between(3, 8)))) if kind != "write" else 0
            data, _ = draw_data(s, count)
            write = bytes([s.choice(free)]) + data if kind != "read" else b""
            return (place["address"], write, read, False), kind

        def address_bin(args):
            if args[3]:
                return "ten bits"
            return {0: "general call", LOWEST_ADDRESS: "lowest allowed", HIGHEST_ADDRESS: "highest allowed"}.get(args[0], "other")

        def nack_bin(args, nack):
            is_address, sent, command = nack
            if is_address:
                return "address" if command == 0 else "second address byte" if command == 1 and args[3] else \
                    "address after a repeated START"
            return "first data" if sent == 1 else "last data" if sent == len(args[1]) - 1 else "middle data"

        async def plain(args=None, kind=None, bin="other"):
            """A transfer that nothing disturbs."""
            if args is None:
                again = w.again if w.after_nack and s.chance(0.4) else None
                args, kind, bin = draw_transfer(max(1, min(200, int(w.budget / 3 / (9 * period)))), again)
            pause = s.choice((0, s.rng.uniform(1, 50_000), s.rng.uniform(50_000, 400_000)))
            await delay(pause)
            s.note(f"{now():.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]}, ten_bit={args[3]})")
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2]))
            segments = ours(args, got, error)
            assert not w.i2c.lost, f"lost is {w.i2c.lost}, and no other controller was on the bus"
            await wire([segments], "a transfer")
            to = "same address" if w.last == (args[0], args[3]) else "other address"
            if w.after_nack:
                s.cover(NACK, at=w.after_nack, then=kind, to=to)
            w.after_nack = nack_bin(args, (error.address, error.sent, error.command)) if error else None
            w.last = (args[0], args[3])
            s.cover(TRANSFER, kind=kind, written=len(args[1]), read=args[2], mode=mode, address=address_bin(args),
                    data=bin, end="no acknowledge" if error else "good", **{"pause before": pause})

        async def memory_call():
            """The driver of the 24C02: a write of any length across pages, or a read."""
            if s.chance(0.5):
                count = s.choice((1, s.between(2, 8), s.between(2, 8), s.between(9, 24)))
                offset = s.choice((s.rng.randrange(0, 256, 8), s.rng.randrange(256)))
                offset = min(offset, 256 - count)
                data, _ = draw_data(s, count)
                s.note(f"{now():.0f} ns: memory.write({offset}, {data.hex()})")
                pages = (offset + count - 1) // 8 - offset // 8 + 1
                _, error = await call(lambda: memory.write(offset, data),
                                      pages * (worst(9, 0) + place["cycle_ns"] * 1.5) + 300_000)
                assert error is None, f"memory.write({offset}, {count} bytes) raised {type(error).__name__}: {error}"
                await delay(300)
                # A page at a time, each followed by questions until the memory answers again
                seen, at, left = heads(checker, w.done), offset, data
                w.done = len(checker.transactions)
                head, index = place["second_address"] << 1, 0
                while left:
                    piece = left[:8 - at % 8]
                    want = [(head, bytes([at]) + piece, "A" * (len(piece) + 2))]
                    assert index < len(seen) and seen[index] == want, \
                        f"memory.write({offset}, {data.hex()}): the wire had {text_of(seen)}, page {text_of([want])} is not in its place"
                    index += 1
                    while index < len(seen) and seen[index] == [(head, b"", "N")]:
                        index += 1
                    assert index < len(seen) and seen[index] == [(head, b"", "A")], \
                        f"memory.write({offset}, {data.hex()}): the wire had {text_of(seen)}, no answer of the memory after a page"
                    index += 1
                    w.mirror.store["memory"][at:at + len(piece)] = piece
                    at, left = at + len(piece), left[len(piece):]
                    w.mirror.pointer["memory"] = at - 1 & 0xF8 | at & 0x07
                assert index == len(seen), f"memory.write({offset}, {data.hex()}): the wire had more, {text_of(seen[index:])}"
                devices("memory.write")
                s.cover(MEMORY, call="write", bytes=count, pages=pages, **{
                    "from": "inside a page" if offset % 8 else "start of a page", "write cycle": place["cycle_ns"]})
            else:
                count = s.choice((1, s.between(2, 8), s.between(9, 16), s.between(9, 60)))
                offset = s.rng.randrange(256 - count + 1)
                if s.chance(0.3):
                    offset -= offset % 8                # the start of a page, as for the writes
                s.note(f"{now():.0f} ns: memory.read({offset}, {count})")
                got, error = await call(lambda: memory.read(offset, count), worst(1, count))
                assert error is None, f"memory.read({offset}, {count}) raised {type(error).__name__}: {error}"
                want = bytes(w.mirror.store["memory"][offset:offset + count])
                assert got == want, f"memory.read({offset}, {count}) returned {got.hex()}, and it holds {want.hex()}"
                w.mirror.pointer["memory"] = (offset + count) & 0xFF
                head = place["second_address"] << 1
                await wire([[(head, bytes([offset]), "AA"), (head | 1, want, "A" * count + "N")]], "memory.read")
                s.cover(MEMORY, call="read", bytes=count, pages=(offset + count - 1) // 8 - offset // 8 + 1, **{
                    "from": "inside a page" if offset % 8 else "start of a page", "write cycle": place["cycle_ns"]})
            w.after_nack = None

        # ----------------------------------------------------------------------------------------- a cut transfer
        async def renew(start, what, cut=None):
            """After a transfer that did not reach its STOP. The host makes a new driver object if the old one waits
            for a list that the thread has dropped, and sends one transfer that nobody judges. Then the targets must
            hold what they held, with some first bytes of the write that was cut: cut = (store, first place, data)."""
            number = await chip.read(place["cluster"], page + lib.DONE)
            fresh = number != w.i2c.number
            if fresh:
                w.i2c = await chip.host(lambda link: driver(link, **where))
                memory.i2c = w.i2c
            if place["second"] == "memory":
                await delay(place["cycle_ns"])          # a page that the cut has stored in part is being written
            register = s.choice(free)
            # A target that was sending keeps SDA low: the chip waits the whole limit and then sends the nine clocks
            _, error = await call(lambda: w.i2c.transfer(place["address"], bytes([register])),
                                  worst(1, 0) + 3 * limit_ns + 40 * period)
            assert error is None, f"{what}: the next transfer raised {type(error).__name__}: {error}"
            await delay(300 + 2 * period)
            w.done, w.loose = len(checker.transactions), False
            w.mirror.pointer["sensor"] = register
            key = "memory" if place["second"] == "memory" else "ten"
            w.mirror.pointer[key] = second.pointer
            if cut:
                name, first, data = cut
                content = sensor.registers if name == "sensor" else second.memory
                for count in range(len(data) + 1):
                    if bytes(content) == bytes(w.mirror.store[name]):
                        break
                    if count < len(data):
                        w.mirror.store[name][(first + count) & 0xFF] = data[count]
            devices(what + ", and then one transfer")
            w.spans.append((start, now()))
            w.after_nack = None
            return fresh

        # ----------------------------------------------------------------------------------------- a slow target
        async def stretched():
            """SCL held low for a time that the limit allows: the transfer ends as if nobody had held it."""
            args, kind = draw_safe(3, ("write", "write then read", "write then read", "read"))
            labels = clock_labels(bool(args[1]), max(len(args[1]) - 1, 0), args[2])
            by = s.choice(("the target", "another device"))
            length = s.choice(("under one bit", "1 to 10 bits", "long"))
            low, high = {"under one bit": (60, period), "1 to 10 bits": (period, 10 * period),
                         "long": (10 * period, 0.8 * limit_ns)}[length]
            ns = s.rng.uniform(low, high)
            if by == "the target":
                positions = s.rng.sample(range(9), 1 if length == "long" else s.choice((1, 1, 2, 3)))
                sensor.stretch = {position: ns for position in positions}
                bytes_ = len(labels) // 9
                extra, holder = ns * len(positions) * bytes_, None
                if extra > w.budget / 2 or ns < rise_ns + limits.su_dat + 1:
                    sensor.stretch = {}
                    return
                found = {(position + 1, label[0]) for position in positions for label in labels if label[1]}
            else:
                clock = s.rng.randrange(len(labels))
                extra, found = ns, {(labels[clock][1], labels[clock][0])} if labels[clock][1] else set()
                holder = chip.spawn(hold_at(hold_scl, clock, ns))
            s.note(f"{now():.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]}) with SCL held "
                   f"{ns:.0f} ns by {by}")
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2], extra))
            sensor.stretch = {}
            if holder:
                await holder
            segments = ours(args, got, error)
            await wire([segments], "a transfer with SCL held")
            for clock, byte in found:
                s.cover(STRETCH, clock=clock, byte=byte, length=length, by=by)
            w.after_nack = None

        async def hold_at(pin, clock, ns):
            """Pulls pin low for ns from the falling edge number `clock` of SCL, 0 being the one of the START."""
            for _ in range(clock + 1):
                await scl.falling()
            pin.drive(0)
            await delay(ns)
            pin.release()

        async def given_up():
            """SCL held low for longer than the limit in the middle of a transfer: the host is told, and the bus works."""
            args, kind = draw_safe(3)
            labels = clock_labels(1, len(args[1]) - 1, args[2])
            clock = s.rng.randrange(len(labels) - 1)
            conditions = [k for k, label in enumerate(labels) if label[0] == "condition"]
            if conditions and s.chance(0.2):
                clock = conditions[0]                   # one clock in forty: it needs help to be hit
            ns = limit_ns * s.rng.uniform(1.3, 1.8) + 3 * period
            start = now()
            holder = chip.spawn(hold_at(hold_scl, clock, ns))
            s.note(f"{start:.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex()}, read={args[2]}) with SCL held {ns:.0f} ns "
                   f"from clock {clock}")
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2], ns))
            assert isinstance(error, lib.SclHeld), \
                f"SCL was held {ns:.0f} ns, the limit is {limit_ns} ns, and the call gave {error or got!r}"
            assert released(), "after SclHeld the chip still holds a wire"
            await holder
            await renew(start, "after SclHeld", ("sensor", args[1][0], args[1][1:]))
            s.cover(GIVEN_UP, byte=labels[clock][0], clock=labels[clock][1])

        async def held():
            """A wire that is low when the host asks for a transfer."""
            wire_, end = s.choice((("SCL", "let go in time"), ("SCL", "never"), ("SDA", "let go in time"),
                                   ("SDA", "never"), ("SDA", "freed by clocks"), ("SDA", "freed by clocks")))
            args, kind = draw_safe(3, ("write", "write then read", "read"))
            pin = hold_scl if wire_ == "SCL" else hold_sda
            clocks = s.rng.randrange(1, 10)
            start = now()
            pin.drive(0)

            async def let_go():
                if end == "let go in time":
                    await delay(s.rng.uniform(0.02, 0.6) * limit_ns)
                elif end == "freed by clocks":
                    for _ in range(clocks):
                        await scl.rising()
                    await scl.falling()
                else:
                    return
                pin.release()
            task = chip.spawn(let_go())
            s.note(f"{start:.0f} ns: {wire_} is low, {end} ({clocks}), and transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]})")
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2], 3 * limit_ns + 40 * period))
            await task
            if end == "never":
                kind_ = lib.SclHeld if wire_ == "SCL" else lib.SdaStuck
                assert isinstance(error, kind_), f"{wire_} is low for ever, and the call gave {error or got!r}"
                assert released(), f"after {kind_.__name__} the chip still holds a wire"
                pin.release()
                await delay(2 * period)
                w.done = len(checker.transactions)
            else:
                w.loose = True
                segments = ours(args, got, error)
                assert w.i2c.recovered == (end == "freed by clocks"), \
                    f"{wire_} was low, {end}, and recovered is {w.i2c.recovered}"
                await wire([segments], f"a transfer with {wire_} low before it")
            w.loose = True
            w.spans.append((start, now() + 2 * period))
            s.cover(HELD, wire=wire_, end=end)
            if end == "freed by clocks":
                s.cover(FREED, clocks=clocks)
            w.after_nack = None

        # ----------------------------------------------------------------------------------------- another controller
        def rate_of(their_mode):
            ratio = device.MODES[their_mode].period * 1.02 / period
            return "faster" if ratio < 0.9 else "slower" if ratio > 1.1 else "same"

        def as_rival(args):
            address, write, read, _ = args
            return address, list(write) if write or not read else None, read

        async def busy():
            """The other controller is in a transfer, or has just ended one, when the host asks for ours."""
            slower = [name for name in TOP if TOP[name] <= TOP[mode]]
            their_mode = s.choice(slower)
            other = Rival(*wires(2), their_mode, timebase=rival.time)
            theirs_args, _ = draw_safe(6)
            args, kind = draw_safe(4, ("write", "write then read", "read"))
            their_ns = 9 * (len(theirs_args[1]) + theirs_args[2] + 3) * device.MODES[their_mode].period * 1.02
            if their_ns > w.budget / 2:
                return
            task = chip.spawn(other.transfer(*as_rival(theirs_args)))
            await sda.falling()                         # its START
            just = s.chance(0.3)
            if just:
                result = await task
                stop = now()
                await delay(s.rng.uniform(0, 12_000))
            else:
                await delay(s.rng.uniform(0, their_ns * 0.9))
            asked = now()
            s.note(f"{asked:.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]}) while another "
                   f"controller ({their_mode}) sends {theirs_args[1].hex()} and reads {theirs_args[2]}")
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2], their_ns))
            if not just:
                result = await task
                stop = asked + 1
            assert not result.arbitration_lost, "the other controller lost a bus that it had first"
            first = theirs(theirs_args, result)
            await wire([first, ours(args, got, error)], "a transfer while another controller used the bus")
            s.cover(RIVAL, bus="busy with a transfer of another" if asked < stop else "STOP of another just seen",
                    decided="nothing to decide", ours=kind, **{"their rate": rate_of(their_mode)})
            w.after_nack = None

        def draw_duel():
            """Two transfers that start together, and who must win: (ours, theirs, where it is decided, the winner)."""
            case = s.choice(("address", "direction", "data", "our refusal of a byte", "STOP against data"))
            register = s.choice(free)
            if case == "address":
                ours_args, _ = draw_safe(3, ("write", "write then read", "read"))
                other = s.choice(absent + [place["address"] ^ 1 << s.rng.randrange(7)] * 20)
                if other in (place["address"], place["second_address"]) or not LOWEST_ADDRESS <= other <= HIGHEST_ADDRESS:
                    other = s.choice(absent)
                theirs_args = (other, bytes([register, s.rng.randrange(256)]), 0, False)
                return ours_args, theirs_args, case, "we" if place["address"] < other else "they"
            if case == "direction":
                read = ((place["address"], b"", s.between(1, 3), False))
                write = (place["address"], bytes([register, s.rng.randrange(256)]), 0, False)
                return (read, write, case, "they") if s.chance(0.5) else (write, read, case, "we")
            if case == "data":
                data = bytearray(s.rng.randrange(256) for _ in range(s.between(1, 4)))
                other = bytearray(data)
                at = s.rng.randrange(len(data))
                other[at] ^= 1 << s.rng.randrange(8)
                first = (place["address"], bytes([register]) + data, 0, False)
                second = (place["address"], bytes([register]) + other, s.choice((0, 0, 2)), False)
                return first, second, case, "we" if data[at] < other[at] else "they"
            if case == "our refusal of a byte":
                write = s.choice((b"", bytes([register])))
                if "restart" in OPEN_FAULTS:
                    write = b""
                count = s.between(1, 3)
                return ((place["address"], write, count, False), (place["address"], write, count + s.between(1, 2), False),
                        case, "they")
            data = bytes(s.rng.randrange(256) for _ in range(s.between(0, 2)))
            more = bytes([s.rng.randrange(256), s.rng.randrange(256)])
            # UM10204 3.1.8 leaves it open. The README: on a 0 of the other controller we repeat, on a 1 it loses
            return ((place["address"], bytes([register]) + data, 0, False),
                    (place["address"], bytes([register]) + data + more, 0, False), case, "we" if more[0] & 0x80 else "they")

        async def duel():
            """The other controller starts with us: the first bit in which the two differ decides."""
            args, theirs_args, case, winner = draw_duel()
            if "slower" in OPEN_FAULTS and speed < 0.75 * TOP[mode]:
                return
            rival.together, rival.late_ns = True, s.rng.uniform(0, 70)
            start = now()
            task = chip.spawn(rival.transfer(*as_rival(theirs_args)))
            s.note(f"{now():.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]}) together with "
                   f"(0x{theirs_args[0]:02X}, {theirs_args[1].hex() or 'none'}, read={theirs_args[2]}): {case}, {winner} win")
            their_ns = 9 * (len(theirs_args[1]) + theirs_args[2] + 3) * limits.period * 1.1
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2], their_ns) * 2)
            result = await task
            rival.idle()
            expected = []
            if case == "STOP against data":
                # UM10204 3.1.8 leaves it open, and the bits of the other one and the times decide. Every end is
                # good in which a controller that says "done" has its bytes on the wire, in their order: they lose;
                # we lose and repeat; or both are done in the transfer of the other one, which begins with ours.
                winner = "we" if result.arbitration_lost else "they" if w.i2c.lost else "both in one transfer"
                w.spans.append((start, now()))          # our STOP can come in the middle of a bit of the other one
            if winner == "both in one transfer":
                assert error is None and got == b"", f"{case}: the call gave {error or got!r}"
                expected.append(theirs(theirs_args, result))
            elif winner == "they":
                assert not result.arbitration_lost, f"{case}: the other controller must win, and it lost"
                expected.append(theirs(theirs_args, result))
            else:
                assert result.arbitration_lost, f"{case}: the other controller must lose, and it went on"
            if winner == "they" and not place["retries"]:
                assert isinstance(error, lib.ArbitrationLost), \
                    f"{case}: the other controller won and retries is 0, and the call gave {error or got!r}"
            elif winner != "both in one transfer":
                expected.append(ours(args, got, error))
            assert w.i2c.lost == (winner == "they"), f"{case}, {winner} win: lost is {w.i2c.lost}"
            await wire(expected, f"two controllers that start together ({case})")
            kind = "address only" if not args[1] and not args[2] else "read" if not args[1] else \
                "write then read" if args[2] else "write"
            s.cover(RIVAL, bus="started together", ours=kind, **{"their rate": rate_of(mode)},
                    decided=f"{case}, {winner if winner.startswith('both') else winner + ' win'}")
            if winner == "they":
                s.cover(TRIES, lost=1, end="got through" if place["retries"] else "gave up")
            w.after_nack = None

        async def beaten():
            """The other controller wins several times in a row: our transfer comes after them, or the host is told."""
            if "slower" in OPEN_FAULTS and speed < 0.75 * TOP[mode]:
                return
            through = s.chance(0.6) and place["retries"] > 0
            count = s.between(1, place["retries"]) if through else place["retries"] + 1
            args, kind = draw_safe(3, ("write", "write then read", "read"))
            rival.together, rival.late_ns = True, s.rng.uniform(0, 70)

            async def always():
                for _ in range(count):
                    await rival.transfer(0, [])         # the general call address has a 0 where every other has a 1
            task = chip.spawn(always())
            s.note(f"{now():.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]}), and another "
                   f"controller wins {count} times; retries={place['retries']}")
            got, error = await call(lambda: w.i2c.transfer(*args),
                                    worst(len(args[1]), args[2]) * (count + 1) + count * (30 * limits.period + 100_000))
            await task
            rival.idle()
            expected = []
            for _ in range(count):
                trial = copy.deepcopy(w.mirror)
                expected.append(trial.transfer(0)[0])
            if through:
                expected.append(ours(args, got, error))
            else:
                assert isinstance(error, lib.ArbitrationLost), \
                    f"the other controller won {count} times with retries={place['retries']}, and the call gave {error or got!r}"
                assert released(), "after ArbitrationLost the chip still holds a wire"
            assert w.i2c.lost == count, f"the other controller won {count} times, and lost is {w.i2c.lost}"
            await wire(expected, f"another controller that wins {count} times")
            s.cover(TRIES, lost=count, end="got through" if through else "gave up")
            w.after_nack = None

        async def never_free():
            """Somebody clocks SCL for longer than busy_us: the host is told, and afterwards the bus works."""
            args, kind = draw_safe(3)
            start = now()

            async def clock():
                while True:
                    hold_scl.drive(0)
                    await delay(limits.low * 1.1)
                    hold_scl.release()
                    await delay(limits.high * 1.1 + rise_ns)
            task = chip.spawn(clock())
            await delay(3 * limits.period)
            s.note(f"{start:.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex()}, read={args[2]}) while somebody clocks SCL for ever")
            wait_ns = (place["busy_us"] * 1000 // UNIT + 2) * UNIT
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2], wait_ns + limit_ns))
            task.cancel()
            hold_scl.release()
            assert isinstance(error, lib.BusBusy), f"SCL was clocked for ever, and the call gave {error or got!r}"
            assert now() - start >= place["busy_us"] * 1000, \
                f"BusBusy after {now() - start:.0f} ns, and busy_us is {place['busy_us']}"
            assert released(), "after BusBusy the chip still holds a wire"
            await delay(3 * limits.period)
            w.done, w.loose = len(checker.transactions), True
            w.spans.append((start, now()))
            w.after_nack = None

        # ----------------------------------------------------------------------------------------- stop and start
        async def stop_at_rest():
            length = s.choice((s.rng.uniform(5_000, 300_000), s.rng.uniform(300_000, 1_500_000)))
            s.note(f"{now():.0f} ns: the host stops the thread at rest for {length:.0f} ns")
            await chip.stop(place["thread"], place["cluster"])
            await delay(length)
            assert released(), "the thread is stopped at rest and the chip holds a wire"
            await chip.start(place["thread"], place["cluster"])
            await delay(s.rng.uniform(0, 3_000))
            args, kind = draw_safe(4)
            await plain(args, kind)
            s.cover(STOP, moment="at rest", told="the call is good", after="the same object goes on", call=kind,
                    **{"stopped for": length})

        async def stop_before():
            """The thread stands still when the host asks: the call gives up, and the transfer comes once, after the
            start, before the next one. A second call that gives up leaves the list alone."""
            first, kind = draw_safe(4)
            second, _ = draw_safe(4)
            third, _ = draw_safe(4)
            s.note(f"{now():.0f} ns: the host stops the thread and calls transfer(0x{first[0]:02X}, {first[1].hex()}, read={first[2]})")
            await chip.stop(place["thread"], place["cluster"])
            start = now()
            twice = s.chance(0.5)
            for args in (first, second)[:1 + twice]:
                got, error = await call(lambda: w.i2c.transfer(*args), 0)
                assert isinstance(error, TimeoutError), f"the thread is stopped, and the call gave {error or got!r}"
            length = now() - start
            await chip.start(place["thread"], place["cluster"])
            await delay(s.rng.uniform(0, 3_000))
            got, error = await call(lambda: w.i2c.transfer(*third), worst(len(first[1]), first[2]) + worst(len(third[1]), third[2]))
            # The first list ran late and nobody has what it read: the mirror takes it as done
            trial = copy.deepcopy(w.mirror)
            late = trial.transfer(*first)[0]
            w.mirror = trial
            await wire([late, ours(third, got, error)], "a call to a stopped thread, a start and the next call")
            s.cover(STOP, moment="before the call", told="TimeoutError", after="the same object goes on", call=kind,
                    **{"stopped for": length})
            w.after_nack = None

        async def stopper(falls, after_ns, length, state):
            for _ in range(falls):
                await scl.falling()
            await delay(after_ns)
            state["asked"] = now()
            await chip.stop(place["thread"], place["cluster"])
            state["stopped"] = now()
            await delay(length)
            await chip.start(place["thread"], place["cluster"])
            state["started"] = now()

        async def stop_inside():
            """The host stops the thread while a call is running, and starts it again."""
            moment = s.choice(("before the START", "in the address", "in data", "in data", "while stretched", "at the end"))
            length = s.choice((s.rng.uniform(5_000, 300_000), s.rng.uniform(300_000, 1_500_000)))
            with_memory = place["second"] == "memory" and s.chance(0.3)
            if with_memory:
                count = s.between(2, 12)
                offset = min(s.rng.randrange(256), 256 - count)
                data, _ = draw_data(s, count)
                kind = s.choice(("memory write", "memory read"))
                function = (lambda: memory.write(offset, data)) if kind == "memory write" else (lambda: memory.read(offset, count))
                worst_ns = 3 * (worst(9, count) + place["cycle_ns"] * 1.5)
                cut = ("memory", offset, data) if kind == "memory write" else None
                falls_in_all, text = 9 * (count + 3), f"memory, {kind}, {offset}, {data.hex()}"
            else:
                args, kind = draw_safe(6)
                function, worst_ns = (lambda: w.i2c.transfer(*args)), worst(len(args[1]), args[2])
                cut = ("sensor", args[1][0], args[1][1:])
                falls_in_all = len(clock_labels(1, len(args[1]) - 1, args[2]))
                text = f"transfer(0x{args[0]:02X}, {args[1].hex()}, read={args[2]})"
            stretch_ns = 0
            if moment == "before the START":
                falls, after = 0, s.rng.uniform(0, 60_000)
            elif moment == "in the address":
                falls, after = 1, s.rng.uniform(0, 9 * period)
            elif moment == "in data":
                falls, after = s.rng.randrange(10, max(falls_in_all, 11)), s.rng.uniform(0, period)
            elif moment == "while stretched":
                position = s.rng.randrange(9)
                stretch_ns = s.rng.uniform(5 * period, 0.5 * limit_ns)
                sensor.stretch = {position: stretch_ns}
                falls, after = 1 + position + 9 * s.rng.randrange(0, 2), s.rng.uniform(0, stretch_ns)
            else:
                falls, after = falls_in_all - s.rng.randrange(0, 2), s.rng.uniform(0, 3 * period + 40_000)
            state = {}
            start = now()
            task = chip.spawn(stopper(falls, after, length, state))
            s.note(f"{start:.0f} ns: {text}, and a stop {moment} (fall {falls} and {after:.0f} ns) for {length:.0f} ns")
            got, error = await call(function, worst_ns + stretch_ns * 20 + length + 100_000)
            if "asked" not in state:
                task.cancel()                           # the transfer ended before the moment came
                task = None
            else:
                await task
            sensor.stretch = {}
            s.note(f"{now():.0f} ns: the call gave {type(error).__name__ if error else 'a result'}; the stop was {state}")
            if error is None and (task is None or with_memory):
                # Nothing was cut, or nothing that the host has to know
                if with_memory:
                    if kind == "memory write":
                        w.mirror.store["memory"][offset:offset + count] = data
                    else:
                        want = bytes(w.mirror.store["memory"][offset:offset + count])
                        assert got == want, f"memory.read({offset}, {count}) with a stop returned {got.hex()}, and it holds {want.hex()}"
                    await renew(start, "a stop in a call of the memory that ended well")
                else:
                    await wire([ours(args, got, error)], "a transfer")
                if task is not None:
                    s.cover(STOP, moment=moment, told="the call is good", after="the same object goes on", call=kind,
                            **{"stopped for": length})
                w.after_nack = None
                return
            if error is None:
                # The host was told that all is well: then all has to be well
                await wire([ours(args, got, error)], f"a transfer with a stop {moment}, which the call says went well")
                s.cover(STOP, moment=moment, told="the call is good", after="the same object goes on", call=kind,
                        **{"stopped for": length})
                w.after_nack = None
                return
            assert isinstance(error, TimeoutError), f"{text} with a stop {moment} raised {type(error).__name__}: {error}"
            # A list that the thread found after the start runs now: wait for it
            await delay(worst_ns)
            assert released(), f"after a stop {moment}, a start and a TimeoutError the chip holds a wire"
            fresh = await renew(start, f"a stop {moment}", cut)
            s.cover(STOP, moment=moment, told="TimeoutError", call=kind,
                    after="a new object" if fresh else "the same object goes on", **{"stopped for": length})

        # ----------------------------------------------------------------------------------------- spikes
        async def spiked():
            """A low pulse of less than 50 ns on a wire, at any moment of a transfer: it is not there."""
            args, kind = draw_safe(3, ("write then read", "write then read", "write", "read"))
            labels = clock_labels(bool(args[1]), max(len(args[1]) - 1, 0), args[2])
            clock = s.rng.randrange(len(labels) - 1)
            which, level = s.choice(("SDA", "SCL")), s.choice(("low", "high"))
            pin, ns = (hold_sda if which == "SDA" else hold_scl), s.rng.uniform(15, 45)
            after = s.rng.uniform(0, (limits.high if level == "high" else limits.low) - 50)
            seen = {}

            async def pulse():
                for _ in range(clock + 1):
                    await scl.falling()
                if level == "high":
                    await scl.rising()
                await delay(after)
                seen.update(time=now(), scl=scl.read())
                pin.drive(0)
                await delay(ns)
                pin.release()
            task = chip.spawn(pulse())
            s.note(f"{now():.0f} ns: transfer(0x{args[0]:02X}, {args[1].hex() or 'none'}, read={args[2]}) with a pulse of "
                   f"{ns:.0f} ns on {which}, clock {clock} {labels[clock]}, SCL {level}, {after:.0f} ns")
            got, error = await call(lambda: w.i2c.transfer(*args), worst(len(args[1]), args[2]))
            await task
            segments = ours(args, got, error)
            assert not w.i2c.lost, f"a pulse of {ns:.0f} ns on {which}, and lost is {w.i2c.lost}"
            await wire([segments], f"a transfer with a pulse of {ns:.0f} ns on {which}")
            # The pulse can run into an edge of the chip and move it by its length: the times around it are not judged
            w.spans.append((seen["time"] - 2 * period, seen["time"] + 2 * period))
            byte, bit = labels[clock]
            if bit:
                receive = (byte == "data read") != (bit == 9)
                s.cover(SPIKE, wire=which, we="receive" if receive else "send", mode=mode,
                        **{"SCL is": "high" if seen["scl"] else "low"})
            w.after_nack = None

        # ----------------------------------------------------------------------------------------- the session
        await delay(2_000 + s.rng.uniform(0, 300))
        choices = ["plain"] * 12 + ["stretched"] * 4 + ["given up", "held", "held", "stop at rest", "stop before",
                                                       "stop inside", "stop inside"]
        if place["second"] == "memory":
            choices += ["memory"] * 3
        if place["free_us"]:
            choices += ["busy", "busy", "duel", "duel", "duel", "beaten", "never free"]
        if mode != "standard" and rise_ns == 0:
            choices += ["spiked"] * 4
        calls = {"plain": plain, "stretched": stretched, "given up": given_up, "held": held, "memory": memory_call,
                 "busy": busy, "duel": duel, "beaten": beaten, "never free": never_free, "stop at rest": stop_at_rest,
                 "stop before": stop_before, "stop inside": stop_inside, "spiked": spiked}
        costly = 0
        for number in range(s.between(5, 30)):
            if w.budget < 30 * period:
                break
            name = s.choice(choices)
            if name not in ("plain", "memory", "stretched", "spiked", "duel", "busy"):
                costly += 1
                if costly > 3:
                    name = "plain"      # the ones that wait for a limit are long
            start = now()
            await calls[name]()
            w.budget -= now() - start
        await delay(5 * period)
        devices("at the end")
        assert released(), "at the end the chip holds a wire"
        assert sda.read() and scl.read(), "at the end a wire is low"
        assert not driven_high, driven_high[0]
        errors = await chip.read(place["cluster"], isa.sys_address("ERR"))
        assert errors == 0, f"ERR is 0x{errors:04X} at the end"
        chip.report.violations[:] = [v for v in chip.report.violations
                                     if not any(low <= v.time_ns <= high for low, high in w.spans)]
        chip.report.clean()
        s.cover(SETUP, mode=mode, rate="highest of the mode" if speed == TOP[mode] else "lower", rise=place["rise"],
                thread=place["thread"], cluster=place["cluster"], group=place["group"], turn=int(s.phase),
                part=s.phase % 1, neighbours=place["neighbours"],
                **{"chip ppm": place["chip_ppm"], "host reads": place["host_reads"],
                   "target changes SDA": place["hold"], "second device": place["second"]})


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "i2c", session, limit_ms=600)
