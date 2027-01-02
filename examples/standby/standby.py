"""What the tests of this folder share: the clock of the chip seen from the wires, a write of RUN that takes effect in a
chosen clock, and the UART stream of uart_tx.s."""
import os
import random
from bisect import bisect_left
from pathlib import Path

from cocotb.simtime import get_sim_time
from cocotb.triggers import Timer, ValueChange

from common import delay
from devices.uart import device
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

HERE = Path(__file__).parent
MODEL = os.environ.get("CHIP", "model") == "model"
HZ = 60_000_000
RUN = isa.sys_address("RUN")
HEAD, TAIL, NEXT, RING = 0x200, 0x201, 0x202, 0x210
SLOT_BITS, FILL = 11, 24


def now():
    return int(get_sim_time("step"))                    # ps


def source(name, *changes):
    """The text of a program of this folder, with errors put in on purpose: pairs (text, replacement)."""
    text = (HERE / name).read_text()
    for old, new in changes:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


class Clock:
    """The clock of the chip, as the test can know it from outside: ps = origin + clock * period."""

    def __init__(self, chip):
        self.chip, self.origin, self.lead = chip, None, None

    def ps(self, clock):
        return self.origin + round(clock * self.chip.period)

    def now(self):
        return round((now() - self.origin) / self.chip.period)

    def of(self, ps):
        return round((ps - self.origin) / self.chip.period)

    async def sleep(self, clock):
        """Until the middle of this clock."""
        time = self.ps(clock) + round(self.chip.period / 2)
        assert time > now(), "the test is late by %d ps" % (now() - time)
        await Timer(time - now(), "ps")

    async def _change(self, path, value):
        """Returns the first clock in which the register has this value."""
        if MODEL:
            await self.chip.until(path, value, 0xFFFF, timeout_ns=20_000_000)
        else:
            run = self.chip.dut.chip.u_core.g_cluster[0].u_cluster.u_regs.run_q
            while int(run.value) != value:
                await ValueChange(run)
        self.changed = now()
        return self.of(now())

    async def run(self, value, at):
        """Writes RUN so that it reads `value` first in clock `at`: the host port has a fixed delay, self.lead."""
        await self.sleep(at - self.lead)
        seen = self.chip.spawn(self._change("c0.run", value))
        await self.chip.write(0, RUN, value)
        return await seen

    async def calibrate(self, low, high):
        """Measures the lead with a write that changes RUN to `low`, and one that changes it back to `high`."""
        self.lead = 0
        at = self.now() + 1000
        seen = await self.run(low, at)
        self.lead = seen - at
        await self.chip.write(0, RUN, high)

    async def find(self, low, high):
        """Finds the edges of the clock when no wire shows them. The first origin is any moment: half a clock from an
        edge, the middle of a clock is an edge, and the lead can be one clock wrong. So it is measured again from the
        edge."""
        self.origin = now()
        await self.calibrate(low, high)
        self.origin = self.changed
        await self.calibrate(low, high)


class Wire:
    """Every edge of a wire, as (ps, level)."""

    def __init__(self, chip, name):
        self.edges = []
        chip.spawn(self._run(chip.wire(name)))

    async def _run(self, wire):
        while True:
            await wire.change()
            self.edges.append((now(), wire.read()))


def frame_bits(byte, parity):
    """The 11 bits of a slot: 8N2, or 8E1 with parity=True. None is an empty slot."""
    if byte is None:
        return [1] * SLOT_BITS
    return [0] + [byte >> i & 1 for i in range(8)] + [bin(byte).count("1") & 1 if parity else 1, 1]


class Stream:
    """One chip with the transmitter on thread 0 and a second program on thread 1, a ring that never runs empty, and
    an independent receiver on the wire."""

    def __init__(self, chip, second=None, bit=520, seed=1, phase=0):
        self.chip, self.bit, self.slot, self.phase = chip, bit, SLOT_BITS * bit, phase
        self.random = random.Random(seed)
        self.clock = Clock(chip)
        self.data, self.frames = [], []
        self.first = assemble(source("uart_tx.s"), "uart_tx.s", {"BIT": bit})
        self.second = assemble(second or source("uart_tx.s"), "second.s", {"BIT": bit})
        self.wire = Wire(chip, "uo4")
        self.receiver = device.UartReceiver(chip.wire("uo4"), device.UartConfig(baud=HZ / bit))

    async def _listen(self):
        while True:
            self.frames.append(await self.receiver.receive_frame(timeout_ns=1e9))

    async def load(self, threads=(0, 1), ring=FILL):
        """Loads the programs, gives them the first slot and starts them. The first byte goes out one slot later."""
        board = Board()
        for t in threads:
            board.thread(t, self.first if t == 0 else self.second, start=False)
        # No initial words: a later load that starts a thread of this group would write them again, over the ring.
        board.memory(HEAD, size=48)
        board.pin("uo4", idle=1, shared=True)
        await self.chip.load(board)
        self.chip.spawn(self._listen())
        await self.chip.write(0, TAIL, 0)
        await self.put(ring)
        first = (await self.chip.read(0, isa.sys_address("TIMEL")) + 4000) // 4 * 4 + self.phase
        await self.chip.write(0, NEXT, first & 0xFFFF)
        self.wire.edges.clear()                         # the load has taken the pin high
        await self.chip.write(0, RUN, sum(1 << t for t in threads))
        self.start = first + self.slot                  # the threads join: the first slot that they send in
        while not self.wire.edges:
            await delay(1000)
        # The first edge is the start bit of the first byte, performed one bit into that slot.
        self.clock.origin = self.wire.edges[0][0] - round((self.start + self.bit + 1) * self.chip.period)

    def at(self, slot, offset=0):
        return self.start + slot * self.slot + offset

    async def put(self, count):
        """Fills the ring up to `count` bytes that no thread has taken."""
        tail = await self.chip.read(0, TAIL) if self.data else 0
        more = count - ((len(self.data) - tail) & 0xFFFF)
        for _ in range(max(more, 0)):
            byte = self.random.randrange(256)
            await self.chip.write(0, RING + len(self.data) % 32, 0x600 | byte << 1)
            self.data.append(byte)
        await self.chip.write(0, HEAD, len(self.data) & 0xFFFF)

    def expected(self, slot, byte, parity=False):
        """The edges of one slot as (clock in which the action is performed, level)."""
        level, edges = 1, []
        for i, bit in enumerate(frame_bits(byte, parity)):
            if bit != level:
                edges.append((self.at(slot, (i + 1) * self.bit), bit))
                level = bit
        return edges

    def edges_of(self, first, slots=1):
        """The edges seen on the wire that belong to these slots."""
        low, high = (self.clock.ps(self.at(s, self.bit // 2) + 1) for s in (first, first + slots))
        seen = self.wire.edges
        part = seen[bisect_left(seen, (low,)):bisect_left(seen, (high,))]
        return [(self.clock.of(t) - 1, v) for t, v in part]

    def exact(self):
        """Every edge, in ps from the first one."""
        first = self.wire.edges[0][0]
        return [(t - first, v) for t, v in self.wire.edges]
