"""The side of the device in a protocol with a clock wire, for protocol.py: when CLK starts and stops. The rest comes from the drawing engine."""
from math import ceil

import cocotb
from cocotb.triggers import Event, First, with_timeout
from cocotb.simtime import get_sim_time

from common import delay
from engine import ClockSource, Receiver, Transmitter, _fit_rate
import clockwire
import exchange
import frame as wire

PATIENCE = 2                        # times that a frame may last
GAP_SLACK = 0.05                    # bits: the checker measures the silence from edges that have jitter
HOLDS = 0.1                         # periods: the chip may keep the last level so long after the end, and the checker counts from there
ASKED = 0.9                         # part of the longest answer time. The description does not say when a device begins to ask
APART = 1.85                        # periods without an edge: with less, the checker takes a command and its answer for one frame
STILL = 1.2                         # periods without CLK between a command and its answer
READY_NS = 30_000                   # the chip has seen the words of the host by then


class ShownClock:
    """CLK as a checker may see it: only the periods of the frames.

    The checker takes every period for a part of a frame. The wire has more of them, all with data at rest: while the chip asks the device for a
    frame, and while a device listens until it is sure of the end. frame(n) lets the next n periods through."""

    def __init__(self, chip, clock, name):
        self.clock, self.shown, self.left, self.open, self.end = clock, chip.wire(name, 0), 0, False, 0
        self.rises = []                             # of the frames, for the rate
        self.seen = chip.wire(name)
        chip.pull(name, 0)
        self.shown.drive(0)
        chip.spawn(self._run())

    def frame(self, periods):
        self.left += periods

    async def still(self, ns, most_ns):
        """True when CLK has not moved for so long. False if that does not come."""
        end = get_sim_time("ns") + most_ns
        while get_sim_time("ns") < end:
            start = get_sim_time("ns")
            await First(self.clock.change(), delay(ns))
            if get_sim_time("ns") - start >= ns - 0.01:
                return True
        return False

    async def over(self, spec):
        """Returns when the last of them has passed, with the time in which it ends."""
        longest = get_sim_time("ns") + round(PATIENCE * (self.left + 20) * clockwire.cycle_ns(spec) + READY_NS)
        while self.left or self.open:
            await First(self.clock.change(), delay(longest - get_sim_time("ns")))
            await delay(0.01)
            assert get_sim_time("ns") < longest, f"CLK stops {self.left} periods before the end of a frame"
        return self.end + (0 if clockwire.rising(spec) else clockwire.cycle_ns(spec) / 2)

    def steady(self, spec, hz):
        """The chip makes CLK. The engine judges the rate of each frame, as it does with data: the edges are inside the jitter of a clock that is
        inside the tolerance. And no period is more than a clock of the chip away from its length."""
        period, frames = clockwire.cycle_ns(spec), []
        for at in self.rises:
            if not frames or at - frames[-1][-1] > 1.5 * period:
                frames.append([])
            frames[-1].append(at)
        drift = spec["clock"]["ppm"] * 1e-6
        clock = spec["clock"]
        return all(_fit_rate([(n * period, at) for n, at in enumerate(f)], clock["ppm"], clock["jitter_ns"])
                   and all(abs(b - a - period) <= 1e9 / hz + drift * period for a, b in zip(f, f[1:])) for f in frames if len(f) > 1)

    async def _run(self):
        while True:
            await self.clock.change()
            level = self.clock.read()
            if level and self.left:
                self.left, self.open = self.left - 1, True
                self.shown.drive(1)
                self.rises.append(get_sim_time("ns"))
            elif not level and self.open:
                self.open, self.end = False, get_sim_time("ns")
                self.shown.drive(0)


class LastMove:
    """When the wires moved last, and the checker counts the silence from there. The chip lets data go a few clocks after the last period, and a
    device of the engine may give one period more."""

    def __init__(self, spec, pins):
        self.at = 0
        half = 0 if clockwire.rising(spec) else clockwire.cycle_ns(spec) / 2       # where CLK falls
        cocotb.start_soon(self._run(pins["data"], 0))
        cocotb.start_soon(self._run(pins["clk"], half))

    async def _run(self, pin, more):
        while True:
            await pin.change()
            self.at = max(self.at, get_sim_time("ns") + more)


async def settled(spec, data, clock, faults):
    """With the clock of a device, data has to be at rest around each edge that takes it. The engine only samples the edge."""
    await delay(100)                                # the wires get their first levels
    wires, shake = spec["wires"], 2 * spec["clock"]["jitter_ns"] + 0.1
    moved, taken, before, rises = -1e9, -1e9, (data.read(), clock.read()), clockwire.rising(spec)
    while True:
        await First(data.change(), clock.change())
        now, levels = get_sim_time("ns"), (data.read(), clock.read())
        if levels[0] != before[0]:
            moved = now
            if now - taken < wires["hold_ns"] - shake:
                faults.append(f"{now:.1f} ns: data changes {now - taken:.1f} ns after the edge that takes it")
        if levels[1] != before[1] and levels[1] == rises:
            taken = now
            if now - moved < wires["setup_ns"] - shake:
                faults.append(f"{now:.1f} ns: data has changed {now - moved:.1f} ns before the edge that takes it")
        before = levels


async def leaves_rest(pin, idle, most_ns):
    """True when the wire is not at its idle level. False if that takes too long."""
    end = get_sim_time("ns") + most_ns
    while pin.read() == idle:
        left = end - get_sim_time("ns")
        if left <= 0:
            return False
        await First(pin.change(), delay(left))
    return True


def only_clock(spec, payload):
    """The bench gives the cycles of the frame, and only the checker reads it. A device of the engine takes the last bits at rest for the silence of
    the end, and it stops CLK before a stuffed bit that ends a frame."""
    return wire.quiet_cycles(spec) or wire.ends_stuffed(spec, payload)


async def takes_frames(spec, device, ready, frames, report, gap, shown=None):
    """A device that gives the clock takes frames from the chip, each one as soon as the description allows it.

    If the chip can show its first level before CLK moves, the device waits for it. If not, nothing tells that there is a frame, and the device
    starts when the gap is over. gap: bits of silence. ready: an Event for each frame, when the host has given it. Gives the payloads, or
    None for a frame that only the checker reads."""
    idle, bit, got = spec["wires"]["idle"], 1e9 / spec["rate_bps"], []
    end, moved = None, LastMove(spec, device.pins)
    for number, payload in enumerate(frames):
        cycles = wire.cycles(spec, payload)
        late = not ready[number].is_set()
        await ready[number].wait()
        if end is not None:                         # the last level of a frame is not the first one of the next
            await delay(max(end + gap * bit / 2 - get_sim_time("ns"), 0))
        if clockwire.shows_start(spec):
            assert await leaves_rest(device.pins["data"], idle, 200 * bit + READY_NS), "the chip shows nothing"
            await device.time.wait(clockwire.LOOKS * clockwire.cycle_ns(spec))
        elif late or end is None:
            await delay(READY_NS + (4 + gap) * bit)
        else:
            await delay(max(end + (gap * max(device.time.scale, 1) + GAP_SLACK) * bit - get_sim_time("ns"), 0))
        if shown:
            shown.frame(cycles)
        start = get_sim_time("ns")
        if only_clock(spec, payload):
            await ClockSource(spec, device.pins["clk"], device.time).run_cycles(cycles + wire.quiet_cycles(spec))
            got.append(None)
        else:
            got.append((await device.receive_frame(report=report)).payload)
        end = start + cycles * clockwire.cycle_ns(spec) * device.time.scale
        end = max(end, moved.at)
    return got


class Talker:
    """A device that follows the clock of the chip and sends. It keeps the shortest silence, counted from the end of the last period."""

    def __init__(self, chip, spec, device, shown):
        self.chip, self.spec, self.device, self.shown = chip, spec, device, shown

    async def send_frame(self, payload, inject=None):
        spec, wrong = self.spec, bool(inject and inject.bad_bit)
        if clockwire.rising(spec) and not clockwire.shows_start(spec):      # the checker needs the period of the first level, too
            await self.shown.clock.falling()
        cycles = wire.cycles(spec, payload, bad=wrong)
        self.shown.frame(cycles)
        longest = round(PATIENCE * (cycles + 20) * clockwire.cycle_ns(spec) + READY_NS)     # without CLK the device waits for ever
        await with_timeout(cocotb.start_soon(self.device.send_frame(payload, inject=inject)), longest, "ns")
        await delay(max(await self.shown.over(spec) - get_sim_time("ns"), 0))


class Conversation:
    """A device that sends a command and takes the answer. The checker sees both, without the periods of CLK around them."""

    def __init__(self, chip, spec, pins, time, shown, gap):
        self.spec, self.pins, self.time, self.shown, self.gap = spec, pins, time, shown, gap
        self.device = Transmitter(spec, pins, time)
        self.talker = Talker(chip, spec, self.device, shown)
        self.bit = 1e9 / spec["rate_bps"]
        self.moved = LastMove(spec, pins)
        self.limit, self.report = spec["conversation"]["response_max_ns"], chip.report

    async def ask(self, payload, answer, inject=None):
        """False if nothing answers. Returns when the next command may begin. answer: what the chip has to say."""
        if clockwire.makes_clock(self.spec):
            await self.talker.send_frame(payload, inject=inject)
            self.device.release()
            return await self._listen(answer)
        if not inject:
            self.shown.frame(wire.cycles(self.spec, payload))
        await self.device.send_frame(payload, inject=inject)
        self.device.release()
        return await self._fetch(answer)

    async def _rest(self, end):
        gap = (self.gap * max(self.time.scale, 1) + GAP_SLACK) * self.bit + 2 * self.time.jitter_ns
        await delay(max(end + gap - get_sim_time("ns"), 0))

    async def _listen(self, answer):
        """The chip gives CLK. It stops between the command and the answer."""
        idle, limit = self.spec["wires"]["idle"], self.limit + 20 * self.bit
        if answer is None:
            await delay(exchange.QUIETS * self.bit)
            return await leaves_rest(self.pins["data"], idle, limit)
        if not await self.shown.still(STILL * clockwire.cycle_ns(self.spec), limit):
            return False
        self.shown.frame(wire.cycles(self.spec, answer))
        if not await leaves_rest(self.pins["data"], idle, limit):
            return False
        await self._rest(await self.shown.over(self.spec))
        return True

    async def _fetch(self, answer):
        """The device gives CLK. Without a first level to see, it asks near the end of the time that the chip has."""
        spec, idle, end = self.spec, self.spec["wires"]["idle"], get_sim_time("ns")
        if clockwire.shows_start(spec):
            await delay(exchange.QUIETS * self.bit)  # the last level of the command is not the first one of the answer
            if not await leaves_rest(self.pins["data"], idle, self.limit + 20 * self.bit):
                return False
            await self.time.wait(clockwire.LOOKS * clockwire.cycle_ns(spec))
        else:
            await delay(max(ASKED * self.limit, min(APART * clockwire.cycle_ns(spec), self.limit)))
        clock = ClockSource(spec, self.pins["clk"], self.time)
        if answer is None:
            cycles = ceil(wire.min_gap_bits(spec) / clockwire.cycle_bits(spec))
            ticking = cocotb.start_soon(clock.run_cycles(cycles))
            moved = await leaves_rest(self.pins["data"], idle, cycles * clockwire.cycle_ns(spec))
            await ticking
            await self._rest(get_sim_time("ns"))
            return moved
        cycles, begin = wire.cycles(spec, answer), get_sim_time("ns")
        self.shown.frame(cycles)
        if only_clock(spec, answer):
            await clock.run_cycles(cycles + wire.quiet_cycles(spec))
        else:
            got = await Receiver(spec, self.pins, self.time).receive_frame(report=self.report)
            assert got.payload == answer, f"the device reads {got.payload}"
        await self._rest(max(begin + (cycles * self.time.scale + HOLDS) * clockwire.cycle_ns(spec), self.moved.at))
        return True


def events(count):
    return [Event() for _ in range(count)]
