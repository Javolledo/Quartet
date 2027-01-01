"""What every player of captures needs: comparing, the flags of the chip, and a host that reads while the wires move."""
from bisect import bisect_left, bisect_right
import os

from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First, Timer, ValueChange

from quartet import isa

MODEL = os.environ.get("CHIP", "model") == "model"


def compare(what, got, expected, when):
    """[] if equal. Else the first difference, with the time in the capture of that item."""
    if got == expected:
        return []
    i = next((i for i, (a, b) in enumerate(zip(got, expected)) if a != b), min(len(got), len(expected)))
    wrong = sum(a != b for a, b in zip(got, expected))
    time = f" at {when[i]:.6f} s of the capture" if i < len(when) else ""
    return [f"{what}: chip {len(got)}, sigrok {len(expected)}, {wrong} differ in place. First is item {i}{time}: "
            f"chip {got[i:i+4]}, sigrok {expected[i:i+4]}"]


def times(data, samples):
    return [s / data["rate"] for s in samples]


def clean(chip):
    """The wires stay between the tests of one simulation: releases what an earlier one drove or pulled."""
    for name in chip.routes:
        chip.pull(name)
        for number in range(4):
            chip.wire(name, number).release()


async def errors(chip, ignore=None):
    """Error flags of threads and line units."""
    words = await chip.read(0, isa.sys_address("ERR")), await chip.read(0, isa.sys_address("ERR2"))
    return [] if words in ((0, 0), ignore) else [f"error flags of the chip: ERR=0x{words[0]:04x} ERR2=0x{words[1]:04x}"]


def peek(chip, address):
    """A word of the data memory of the model. It takes no time, so no gap of the capture changes."""
    from ctypes import byref, c_uint
    value = c_uint()
    assert chip.transport.lib.q_read(chip.transport.handle, b"c0.data%d" % address, byref(value))
    return value.value


class Poll:
    """Calls a function of the host again and again while the capture plays, as a program on the computer would."""

    def __init__(self, chip, every_ns, function):
        self.chip, self.every, self.function = chip, every_ns, function
        self.done = Event()
        self.task = chip.spawn(self.run())

    async def run(self):
        while True:
            last = self.done.is_set()
            await self.chip.host(lambda link: self.function())
            if last:
                return
            await First(self.done.wait(), Timer(round(self.every * 1000), "ps"))

    async def finish(self):
        self.done.set()
        await self.task


class Line:
    """What is on a wire of the chip while a capture plays, and when the chip drives it."""

    def __init__(self, chip, pin, wires):
        self.wires, self.levels, self.drives = wires, [], []
        chip.spawn(record(chip.wire(pin).wire, self.levels))
        chip.spawn(record(chip.bus.pin[chip.routes[pin]].dev[4 + int(pin[-1])].en, self.drives))

    def before(self, sample):
        """Level just before this sample of the capture: what somebody reads who samples at that edge."""
        i = bisect_left(self.levels, (self.wires.when(sample), "")) - 1
        return int(i < 0 or self.levels[i][1] in "1H")

    def outside(self, spans):
        """Times in the capture at which the chip begins to drive outside of these spans of samples."""
        spans = sorted((self.wires.when(begin), self.wires.when(end)) for begin, end in spans)
        found = []
        for at, value in self.drives:
            i = bisect_right(spans, (at, float("inf"))) - 1
            if value == "1" and (i < 0 or at > spans[i][1]):
                found.append(self.wires.seconds(at))
        if not found:
            return []
        return [f"the chip drives the wire {len(found)} times when it should not, first at {found[0]:.6f} s"]


async def record(wire, changes):
    while True:
        await ValueChange(wire)
        changes.append((round(get_sim_time("ps")), str(wire.value)))
