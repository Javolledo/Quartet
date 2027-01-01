"""RC-5 infrared: a transmitter, a receiver and a checker that only listens. README.md has the source of every limit.

The wire is the output of a demodulator (active low, idle high) or, with carrier=True, the drive of the LED: on while
the wire is high, and pulsing at 36 kHz.
"""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Timebase, delay

CARRIER_NS = 1e9 / 36e3                      # one period of the carrier
HALF_NS = 32 * CARRIER_NS                    # half a bit
BIT_NS = 2 * HALF_NS
PERIOD_NS = 64 * BIT_NS                      # a held key: start of a frame to the start of the next one
HALF_LIMITS = (640e3, 1140e3)                # ST AN3174, Table 1, as the three below
FULL_LIMITS = (1340e3, 2220e3)
BIT_LIMITS = (23.644e6 / 14, 26.133e6 / 14)  # average, from the time of a message
PERIOD_LIMITS = (108.089e6, 119.467e6)
CARRIER_LIMITS = (27_233.0, 28_349.0)
DUTY_LIMITS = (0.20, 0.50)
SPLIT_NS = 1240e3                            # a shorter interval is half a bit, a longer one a whole bit
GAP_NS = 1.5 * CARRIER_NS                    # no new pulse after this time: the burst has ended
BITS = 14


def now_ns():
    return get_sim_time("ns")


@dataclass(frozen=True)
class Rc5Frame:
    """command is 0 to 127. Bit 6 goes inverted in the place of the second start bit (64 to 127: extended RC-5)."""
    address: int
    command: int
    toggle: int = 0

    def __post_init__(self):
        if not (0 <= self.address < 32 and 0 <= self.command < 128 and self.toggle in (0, 1)):
            raise ValueError(f"no such frame: {self}")

    @property
    def bits(self):
        """The 14 bits in the order of the wire: S1, field, toggle, 5 of the address, 6 of the command, MSB first."""
        return [1, int(self.command < 64), self.toggle, *(self.address >> i & 1 for i in range(4, -1, -1)),
                *(self.command >> i & 1 for i in range(5, -1, -1))]

    @property
    def halves(self):
        """28 half bits, True with carrier. A 1 is silence and then carrier, a 0 the other way round."""
        return [on for bit in self.bits for on in (not bit, bool(bit))]

    @classmethod
    def from_bits(cls, bits):
        value = int("".join(map(str, bits)), 2)
        return cls(value >> 6 & 31, value & 63 | (not bits[1]) << 6, bits[2])


def segments(halves, half_ns=HALF_NS):
    """[on, ns] for each stretch of one level."""
    out = []
    for on in halves:
        if out and out[-1][0] == bool(on):
            out[-1][1] += half_ns
        else:
            out.append([bool(on), half_ns])
    return out


def _on_level(polarity, carrier):
    """Level of the wire during a mark."""
    polarity = polarity or ("active-high" if carrier else "active-low")
    return {"active-low": 0, "active-high": 1}[polarity]


@dataclass
class Rc5Behaviour:
    """What the transmitter does. Give it other numbers to break a rule on purpose."""
    half_ns: float = HALF_NS
    period_ns: float = PERIOD_NS             # start to start, at least
    stretch_ns: float = 0.0                  # every mark longer, or shorter: a demodulator does that
    alternate_ns: float = 0.0                # the edges late and early in turn
    carrier_ns: float = CARRIER_NS
    duty: float = 0.25
    pulses: int = 32                         # in half a bit


class Rc5Transmitter:
    """Sends frames with a clock of its own. `press` is a key of a remote control: it repeats and it toggles."""

    def __init__(self, pin, timebase=None, behaviour=None, polarity=None, carrier=False):
        self.pin, self.time, self.behaviour = pin, timebase or Timebase(), behaviour or Rc5Behaviour()
        self.carrier, self.on = carrier, _on_level(polarity, carrier)
        self.toggle, self.start = 0, None

    def idle(self):
        self.pin.drive(1 - self.on)

    def _set(self, on):
        self.pin.drive(self.on if on else 1 - self.on)

    async def _until(self, time_ns):
        if time_ns - now_ns() > 0.001:
            await delay(time_ns - now_ns())

    async def send(self, frame):
        """One frame. Waits until period_ns after the start of the one before."""
        await self.send_segments(segments(frame.halves, self.behaviour.half_ns))

    async def send_halves(self, halves):
        await self.send_segments(segments(halves, self.behaviour.half_ns))

    async def send_segments(self, parts):
        """Any stretches of [on, ns], for frames that no transmitter should send."""
        do, scale, jitter = self.behaviour, self.time.scale, self.time.jitter_ns
        if self.start is not None:
            await self._until(self.start + do.period_ns * scale)
        self.start = begin = now_ns()
        edges, nominal = [begin], 0.0
        for number, (_, ns) in enumerate(parts):
            nominal += ns
            error = self.time.random.uniform(-jitter, jitter) + do.alternate_ns * (-1) ** number
            if parts[number][0]:
                error += do.stretch_ns
            edges.append(begin + nominal * scale + error)
        for (on, ns), first, last in zip(parts, edges, edges[1:]):
            await self._until(first)
            self._set(on)
            if on and self.carrier:
                period = do.carrier_ns * scale
                for number in range(round(ns / do.half_ns * do.pulses)):
                    await self._until(first + number * period)
                    self._set(True)
                    await self._until(first + (number + do.duty) * period)
                    self._set(False)
            await self._until(last)
        self._set(False)

    async def press(self, address, command, frames=1):
        """A key held for `frames` frames and then released. Returns the frame that was sent."""
        frame = Rc5Frame(address, command, self.toggle)
        for _ in range(frames):
            await self.send(frame)
        self.toggle ^= 1
        return frame


class _Envelope:
    """The marks of a wire: next() gives the time and the new state, mark or space, whatever the carrier does.

    After the end of a burst, `highs` has the high time of every pulse and `periods` the time between pulses.
    """

    def __init__(self, pin, polarity, carrier):
        self.pin, self.carrier, self.level = pin, carrier, _on_level(polarity, carrier)
        self.on, self.periods, self.highs = False, [], []

    async def _wait(self, mark, end):
        level = self.level if mark else 1 - self.level
        return await self.pin.wait_level(level, None if end is None else end - now_ns())

    async def next(self, timeout_ns=None):
        """(time_ns, mark) of the next change, or None after timeout_ns."""
        end = None if timeout_ns is None else now_ns() + timeout_ns
        if not self.on:
            if not await self._wait(True, end):
                return None
            self.on, self.rise, self.fall = True, now_ns(), None
            self.periods, self.highs = [], []
            return self.rise, True
        if not self.carrier:
            if not await self._wait(False, end):
                return None
            self.on = False
            return now_ns(), False
        while True:
            if self.fall is None:
                if not await self._wait(False, end):
                    return None
                self.fall = now_ns()
            limit = self.rise + GAP_NS
            if await self._wait(True, limit if end is None else min(limit, end)):
                self.periods.append(now_ns() - self.rise)
                self.highs.append(self.fall - self.rise)
                self.rise, self.fall = now_ns(), None
            elif now_ns() >= limit - 0.001:
                self.highs.append(self.fall - self.rise)
                self.on = False
                return self.rise + self.mean_period(), False
            else:
                return None

    def mean_period(self):
        return sum(self.periods) / len(self.periods) if self.periods else CARRIER_NS


class Rc5Error(ValueError):
    """The receiver saw something that is no frame."""


class Rc5Receiver:
    """Takes each bit from the edge in its middle. Refuses an interval that is not half a bit or a whole one.

    receive() gives one frame. run() listens for ever and leaves them in `frames`, and what it refused in `errors`.
    """

    def __init__(self, pin, timebase=None, polarity=None, carrier=False):
        self.time = timebase or Timebase()
        self.envelope = _Envelope(pin, polarity, carrier)
        self.frames, self.errors = [], []

    async def receive(self, timeout_ns=200e6):
        """The next frame. TimeoutError if none starts in this time, Rc5Error if it is broken."""
        edge = await self.envelope.next(timeout_ns)
        if edge is None:
            raise TimeoutError("no frame")
        try:
            return await self._frame(*edge)
        except Rc5Error:
            await self._drain()
            raise

    async def run(self):
        while True:
            try:
                self.frames.append(await self.receive(None))
            except Rc5Error as error:
                self.errors.append(str(error))

    async def _edge(self):
        """The next edge, None if the line stays as it is. Rc5Error if it is not half a bit or a whole one later."""
        scale = self.time.scale
        late = GAP_NS if self.envelope.carrier else 0.0
        edge = await self.envelope.next(self.previous + FULL_LIMITS[1] * scale + late - now_ns())
        if edge is None:
            return None
        length = (edge[0] - self.previous) / scale
        low, high = FULL_LIMITS if length >= SPLIT_NS else HALF_LIMITS
        if not low <= length <= high:
            raise Rc5Error(f"{length / 1e3:.0f} us between two edges")
        if length >= SPLIT_NS and self.previous != self.middle:
            raise Rc5Error("no edge in the middle of a bit")
        self.previous = edge[0]
        return edge

    async def _frame(self, time_ns, mark):
        if not mark:
            raise Rc5Error("the line was active before the frame")
        split = SPLIT_NS * self.time.scale
        bits, self.middle, self.previous = [1], time_ns, time_ns
        while len(bits) < BITS:
            edge = await self._edge()
            if edge is None:
                raise Rc5Error(f"no edge after bit {len(bits)}")
            time_ns, mark = edge
            if time_ns - self.middle >= split:
                self.middle = time_ns
                bits.append(int(mark))
        if mark:                                              # a last bit of 1 ends half a bit later
            edge = await self._edge()
            if edge is None or edge[0] - self.middle >= split:
                raise Rc5Error("the line stays active after bit 14")
        if await self.envelope.next(FULL_LIMITS[1] * self.time.scale) is not None:
            raise Rc5Error("more than 14 bits")
        return Rc5Frame.from_bits(bits)

    async def _drain(self):
        while await self.envelope.next(None if self.envelope.on else FULL_LIMITS[1]) is not None:
            pass


class Rc5Checker:
    """Checks the rules of README.md. `frames` keeps what was decoded. One rule at most for a broken frame.

    min_period_ns: 0 for a test that sends different frames close together. held=True: equal frames one after the other
    are a held key, and have to be one period apart.
    """

    def __init__(self, pin, report, polarity=None, carrier=False, min_period_ns=PERIOD_LIMITS[0], held=False):
        self.report, self.carrier, self.min_period_ns, self.held = report, carrier, min_period_ns, held
        self.envelope = _Envelope(pin, polarity, carrier)
        self.frames = []

    def _between(self, rule, measured, limits, margin=1.0):
        """False and one violation if measured is outside."""
        if limits[0] - margin <= measured <= limits[1] + margin:
            return True
        self.report.add(rule, f"{measured:.4g} is not in {limits[0]:.6g} to {limits[1]:.6g}")
        return False

    async def run(self):
        last_start, last = None, None
        while True:
            start, mark = await self.envelope.next()
            if not mark:
                continue
            if last_start is not None:
                self.report.at_least("RC5-PERIOD", start - last_start + 1, self.min_period_ns)
            previous_start, last_start = last_start, start
            frame = await self._frame(start)
            if frame is None:
                while await self.envelope.next(None if self.envelope.on else FULL_LIMITS[1]) is not None:
                    pass
                continue
            if self.held and frame == last and start - previous_start > PERIOD_LIMITS[1] + 1:
                self.report.add("RC5-REPEAT", f"a held key came again after {(start - previous_start) / 1e6:.3f} ms")
            last = frame
            self.frames.append(frame)

    def _burst(self):
        """The pulses of the mark that has just ended."""
        envelope = self.envelope
        for period in envelope.periods:
            if not self._between("RC5-CARRIER", period, CARRIER_LIMITS):
                return False
        pulses = len(envelope.highs)
        if not self._between("RC5-DUTY", sum(envelope.highs) / pulses / envelope.mean_period(), DUTY_LIMITS, 0.001):
            return False
        halves = min(max(round(pulses / 32), 1), 2)
        if abs(pulses - 32 * halves) > 1:
            self.report.add("RC5-BURST", f"{pulses} pulses in a burst, not 32 or 64")
            return False
        return True

    async def _frame(self, start):
        bits, at_middle, last, middle = [1], True, start, start
        while True:
            late = GAP_NS if self.carrier else 0.0          # the end of a burst is known only this much later
            edge = await self.envelope.next(last + FULL_LIMITS[1] + late + 1 - now_ns())
            if edge is None:
                if self.envelope.on:
                    self.report.add("RC5-STUCK", "the mark does not end")
                    return None
                if len(bits) < BITS:
                    self.report.add("RC5-LEN", f"the frame ends after {len(bits)} bits")
                    return None
                break
            time_ns, mark = edge
            if not mark and self.carrier and not self._burst():
                return None
            length = time_ns - last
            if mark and len(bits) == BITS:
                self.report.add("RC5-LEN", "more than 14 bits")
                return None
            if not mark and length > FULL_LIMITS[1] + 1:
                self.report.add("RC5-STUCK", f"mark of {length / 1e3:.0f} us")
                return None
            whole = length >= SPLIT_NS
            if not self._between("RC5-FULL" if whole else "RC5-HALF", length, FULL_LIMITS if whole else HALF_LIMITS):
                return None
            if whole and not at_middle:
                self.report.add("RC5-BIPHASE", "no edge in the middle of a bit")
                return None
            at_middle = whole or not at_middle
            if at_middle:
                bits.append(int(mark))
                middle = time_ns
            if len(bits) > BITS:
                self.report.add("RC5-LEN", "more than 14 bits")
                return None
            last = time_ns
        self._between("RC5-RATE", (middle - start) / (BITS - 1), BIT_LIMITS)
        return Rc5Frame.from_bits(bits)
