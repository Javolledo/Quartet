"""XY2-100: the controller (Transmitter), the scan head (Receiver) and a checker that only listens.

Wires: CLOCK, SYNC, one data wire for each axis (X, Y, maybe Z) and STATUS from the head. Each is the "+" wire of its
RS-422 pair. A frame is 20 clocks, most significant bit first. Data and SYNC change when CLOCK rises, sampled when
it falls. SYNC is low in the last bit of a frame. README.md has the documents behind the short names below.
"""
from dataclasses import dataclass

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First

from common import Timebase, delay

BITS = 20
KINDS = ("pos16", "pos18", "command")                 # the three frames that sigrok reads
WIDTH = {"pos16": 16, "pos18": 18, "command": 16}
AXES = "XYZ"

SOURCES = {
    "XY-PERIOD": "[Newson] SENDCK: 2 MHz; [SMC] 10.2; the tolerance is our choice",
    "XY-PHASE": "our choice: no document limits the duty cycle",
    "XY-RATE": "[E1803] appendix B: a frame lasts 10 us; the tolerance is our choice",
    "XY-RUN": "[Newson] pin configuration: continuously running clock",
    "XY-SETUP": "[Newson] clock to data timing, tDS; [SMC] 10.1",
    "XY-HOLD": "[Newson] clock to data timing, tDH; [SMC] 10.1 asks for 50 ns only",
    "XY-SYNC": "[Newson] SYNC; [SMC] 10.4: a missing sync discards the word",
    "XY-LENGTH": "[Newson] SYNC: high for 19 bits; [SMC] 10.2: 20 clocks per frame",
    "XY-CONTROL": "[Newson] DATA; [SMC] 10.4; [E1803] appendix B (1xx); [sigrok] pd.py (111)",
    "XY-PARITY": "[Newson] DATA and [SMC] 10.4: even; [E1803] appendix B: odd for 18 bits",
    "XY-STATUS-SETUP": "[SMC] 10.5: latched on the falling edge; the time is our choice, as for data",
    "XY-STATUS-EDGE": "[SMC] 10.5 latches on the falling edge, [sigrok] pd.py samples on the rising one",
    "XY-STATUS-CONTROL": "[SMC] 10.5, status data formats",
    "XY-STATUS-PARITY": "[SMC] 10.5, status data formats",
}


@dataclass(frozen=True)
class Timing:
    clock_hz: float = 2e6
    setup_ns: float = 50.0           # data and SYNC before the falling edge
    hold_ns: float = 100.0           # and after it
    period_tolerance: float = 0.05   # of one clock period
    rate_tolerance: float = 0.01     # of the 20 periods of one frame
    phase: float = 0.2               # shortest high or low time, in periods

    @property
    def period_ns(self):
        return 1e9 / self.clock_hz


XY2_100 = Timing()
XY2_200 = Timing(clock_hz=4e6)       # frames of 5 us, [E1803] appendix B


def to_bits(value, width):
    return [(value >> i) & 1 for i in reversed(range(width))]


def from_bits(bits):
    value = 0
    for bit in bits:
        value = (value << 1) | bit
    return value


@dataclass(frozen=True)
class Word:
    """What one data wire carries in one frame. value is the field as it is on the wire, without a sign.

    pos16: 0..0xFFFF, offset binary, 0x8000 is the middle. pos18: 0..0x3FFFF. command: code << 8 | parameter.
    bad: a frame that a head discards, value has all its 20 bits.
    """
    kind: str
    value: int

    def bits(self):
        """The 20 bits of the wire, first bit first."""
        if self.kind == "bad":
            return to_bits(self.value, BITS)
        assert 0 <= self.value < 1 << WIDTH[self.kind], self
        head = {"pos16": [0, 0, 1], "pos18": [1], "command": [1, 1, 1]}[self.kind]
        body = head + to_bits(self.value, WIDTH[self.kind])
        odd = self.kind == "pos18"
        return body + [(sum(body) + odd) & 1]


def pos16(value):
    return Word("pos16", value)


def pos18(value):
    return Word("pos18", value)


def command(code, parameter=0):
    assert 0 <= code < 256 and 0 <= parameter < 256
    return Word("command", code << 8 | parameter)


def decode(bits):
    """(Word, None), or (Word "bad", (rule, text)). The order of the tests is that of pd.py of sigrok."""
    odd = sum(bits) & 1
    head = from_bits(bits[:3])
    if bits[0] and odd:
        return Word("pos18", from_bits(bits[1:19])), None
    if head == 0b001 and not odd:
        return Word("pos16", from_bits(bits[3:19])), None
    if head == 0b111 and not odd:
        return Word("command", from_bits(bits[3:19])), None
    raw = Word("bad", from_bits(bits))
    if head == 0b001 or bits[0]:
        return raw, ("XY-PARITY", f"0x{raw.value:05X}: control {head:03b} with the wrong parity")
    return raw, ("XY-CONTROL", f"0x{raw.value:05X}: control {head:03b} is not used")


@dataclass(frozen=True)
class Status:
    """A status frame of the head: 3 control bits, 16 status bits, parity. control 001: 3 axes, even parity.
    control 011: 2 axes, no parity (the last bit is then sent as 0). pd.py of sigrok prints control << 16 | value.
    """
    value: int
    control: int = 0b001

    def bits(self):
        body = to_bits(self.control, 3) + to_bits(self.value, 16)
        return body + [sum(body) & 1 if self.control == 0b001 else 0]

    @classmethod
    def from_bits(cls, bits):
        return cls(from_bits(bits[3:19]), from_bits(bits[:3]))


class Framer:
    """Cuts the samples of the falling edges into frames at the bit where SYNC is low."""

    def __init__(self):
        self.samples, self.first, self.lost = [], True, False

    def sample(self, sync, values):
        """None while a frame is open. Else (event, samples): "frame", "short", "missing" or "start".

        "start" is a short group before the first low SYNC: the listener came late, or the sender began with its sync.
        """
        self.samples.append(values)
        if sync:
            if len(self.samples) == BITS and not self.lost:
                self.lost = True
                return "missing", self.samples
            return None
        samples, lost, first = self.samples, self.lost, self.first
        self.samples, self.lost, self.first = [], False, False
        if lost:
            return None
        if len(samples) == BITS:
            return "frame", samples
        return ("start" if first else "short"), samples


class Transmitter:
    """The controller. Makes CLOCK and SYNC, sends the data wires, and reads STATUS if it has that pin.

    A frame is a sequence with one entry for each data wire: a Word, or an int that means pos16. The clock stands low
    when no frame is being sent, so send all frames of a run with one call, or call again at once.
    data_delay_ns moves the changes of SYNC and data from the rising edge: positive is later (less than half a period),
    negative is earlier.
    """

    def __init__(self, clk, sync, data, timebase=None, timing=XY2_100, status=None, data_delay_ns=0.0):
        self.clk, self.sync, self.data = clk, sync, list(data)
        self.time, self.timing, self.status = timebase or Timebase(), timing, status
        self.data_delay_ns = data_delay_ns
        self.statuses = []
        self._status_bits = []
        assert abs(data_delay_ns) < timing.period_ns / 2

    def idle(self):
        self.clk.drive(0)
        self.sync.drive(1)
        for pin in self.data:
            pin.drive(0)

    def _put(self, sync, bits):
        self.sync.drive(sync)
        for pin, bit in zip(self.data, bits):
            pin.drive(bit)

    async def _wait(self, ns):
        if ns > 0:
            await self.time.wait(ns)

    async def send_bits(self, syncs, wires):
        """Any pattern, right or wrong: syncs[i] and wires[axis][i] are the levels in clock period i."""
        assert len(wires) == len(self.data) and all(len(w) == len(syncs) for w in wires)
        half, shift = self.timing.period_ns / 2, self.data_delay_ns
        for i, sync in enumerate(syncs):
            bits = [w[i] for w in wires]
            if shift <= 0:
                self._put(sync, bits)
                await self._wait(-shift)
            self.clk.drive(1)
            if shift > 0:
                await self._wait(shift)
                self._put(sync, bits)
            await self._wait(half - max(shift, 0))
            if self.status is not None:
                self._read_status(sync)
            self.clk.drive(0)
            await self._wait(half + min(shift, 0))

    def _read_status(self, sync):
        self._status_bits.append(self.status.read())
        if not sync:
            if len(self._status_bits) == BITS:
                self.statuses.append(Status.from_bits(self._status_bits))
            self._status_bits = []

    async def send(self, frames):
        """Sends the frames back to back. Returns the Status of each one, if there is a status pin."""
        syncs, wires = [], [[] for _ in self.data]
        for frame in frames:
            words = [pos16(w) if isinstance(w, int) else w for w in frame]
            assert len(words) == len(self.data), frame
            syncs += [1] * (BITS - 1) + [0]
            for wire, word in zip(wires, words):
                wire += word.bits()
        before = len(self.statuses)
        await self.send_bits(syncs, wires)
        return self.statuses[before:]


class Receiver:
    """The scan head. `frames` has one tuple of Word for each frame of 20 clocks, one Word for each data wire.

    Frames of another length are discarded and counted in `errors`. With a status pin it answers: statuses[n] goes out
    during frame n (an int is a Status with control 001), the last one again when the list ends. STATUS changes
    status_delay_ns after each rising edge.
    """

    def __init__(self, clk, sync, data, status=None, statuses=(0,), timebase=None, status_delay_ns=50.0):
        self.clk, self.sync, self.data = clk, sync, list(data)
        self.status, self.statuses = status, list(statuses)
        self.time, self.status_delay_ns = timebase or Timebase(), status_delay_ns
        self.frames, self.errors = [], 0
        self._new, self._taken, self._bit = Event(), 0, 0

    async def _answer(self):
        word = self.statuses[min(len(self.frames), len(self.statuses) - 1)]
        bit = (Status(word) if isinstance(word, int) else word).bits()[min(self._bit, BITS - 1)]
        await self.time.wait(self.status_delay_ns)
        self.status.drive(bit)

    async def run(self):
        framer, started = Framer(), False
        while True:
            await self.clk.change()
            if self.clk.read():
                started = True
                if self.status is not None:
                    cocotb.start_soon(self._answer())
            elif started:                     # the first fall of a wire that nobody drove yet is not a bit
                sync = self.sync.read()
                found = framer.sample(sync, [pin.read() for pin in self.data])
                self._bit = self._bit + 1 if sync else 0
                if found and found[0] == "frame":
                    self.frames.append(tuple(decode(list(wire))[0] for wire in zip(*found[1])))
                    self._new.set()
                elif found and found[0] != "start":
                    self.errors += 1

    async def receive(self, count, timeout_ns=1e6):
        """The next `count` frames. run() has to be running. Raises TimeoutError after timeout_ns."""
        end = get_sim_time("ns") + timeout_ns
        while len(self.frames) < self._taken + count:
            left = end - get_sim_time("ns")
            if left <= 0:
                raise TimeoutError(f"{len(self.frames) - self._taken} of {count} frames in {timeout_ns:.0f} ns")
            self._new.clear()
            await First(self._new.wait(), delay(left))
        self._taken += count
        return self.frames[self._taken - count:self._taken]


class Checker:
    """Listens and reports the rules of README.md. Start run() before the first rising edge of the clock.

    `frames` is like that of the Receiver, `statuses` has the status frames if there is a status pin. modes: the kinds
    of Word that the sender may use. A clock that stops for good is only seen by check_running().
    """

    def __init__(self, clk, sync, data, report, timing=XY2_100, status=None, modes=KINDS):
        self.clk, self.sync, self.data = clk, sync, list(data)
        self.report, self.timing, self.status, self.modes = report, timing, status, tuple(modes)
        self.frames, self.statuses = [], []
        self._rise = self._fall = None           # last edges of the clock
        self._changed = {}                       # name of a wire -> time of its last change

    def _add(self, rule, text):
        self.report.add(rule, f"{text} [{SOURCES[rule]}]")

    def check_running(self):
        """Call it at a moment in which the clock has to run."""
        if self._rise is None or get_sim_time("ns") - self._rise > 2 * self.timing.period_ns:
            self._add("XY-RUN", f"no rising edge since {self._rise} ns")

    async def run(self):
        wires = [("SYNC", self.sync)] + [(AXES[i], pin) for i, pin in enumerate(self.data)]
        tasks = [cocotb.start_soon(self._watch(name, pin)) for name, pin in wires]
        if self.status is not None:
            tasks.append(cocotb.start_soon(self._watch_status()))
        try:
            await self._watch_clock()
        finally:
            for task in tasks:
                task.cancel()

    async def _watch(self, name, pin):
        """SYNC or a data wire: hold after the falling edge. The setup is measured at the edge."""
        while True:
            await pin.change()
            now = get_sim_time("ns")
            self._changed[name] = now
            if self._fall is not None and now - self._fall < self.timing.hold_ns - 1e-3:
                self._add("XY-HOLD", f"{name} changed {now - self._fall:.1f} ns after the falling edge, "
                                     f"{self.timing.hold_ns:.0f} needed")

    async def _watch_status(self):
        while True:
            await self.status.change()
            self._changed["STATUS"] = now = get_sim_time("ns")
            if self._fall is not None and not self.clk.read():
                self._add("XY-STATUS-EDGE", f"STATUS changed with CLOCK low, {now - self._fall:.1f} ns after it fell")

    def _check_setup(self, now):
        for name, changed in self._changed.items():
            rule = "XY-STATUS-SETUP" if name == "STATUS" else "XY-SETUP"
            if now - changed < self.timing.setup_ns - 1e-3:
                self._add(rule, f"{name} changed {now - changed:.1f} ns before the falling edge, "
                                f"{self.timing.setup_ns:.0f} needed")

    async def _watch_clock(self):
        timing, period = self.timing, self.timing.period_ns
        shortest = timing.phase * period
        framer, status_bits = Framer(), []
        steady, last_frame = True, None          # no wrong period since the last frame, and when that one ended
        while True:
            await self.clk.change()
            now = get_sim_time("ns")
            if self.clk.read():
                if self._fall is not None and now - self._fall < shortest:
                    self._add("XY-PHASE", f"CLOCK low for {now - self._fall:.1f} ns, {shortest:.0f} needed")
                if self._rise is not None and abs(now - self._rise - period) > timing.period_tolerance * period + 1e-3:
                    steady = False
                    self._add("XY-PERIOD", f"clock period of {now - self._rise:.1f} ns instead of {period:.0f}")
                self._rise = now
                continue
            if self._rise is None:               # the wire goes from its resistor to the sender, that is no bit
                continue
            self._fall = now
            if now - self._rise < shortest:
                self._add("XY-PHASE", f"CLOCK high for {now - self._rise:.1f} ns, {shortest:.0f} needed")
            self._check_setup(now)
            sync = self.sync.read()
            if self.status is not None:
                status_bits.append(self.status.read())
            found = framer.sample(sync, [pin.read() for pin in self.data])
            if found:
                event, samples = found
                if event == "missing":
                    self._add("XY-SYNC", "SYNC is still high in the 20th bit of the frame")
                elif event == "short":
                    self._add("XY-LENGTH", f"SYNC is low after {len(samples)} bits instead of 20")
                elif event == "frame":
                    self._frame(samples)
                    frame_ns = BITS * period
                    if steady and last_frame is not None and \
                            abs(now - last_frame - frame_ns) > timing.rate_tolerance * frame_ns:
                        self._add("XY-RATE", f"{now - last_frame:.1f} ns from frame to frame instead of {frame_ns:.0f}")
                    if self.status is not None:
                        self._status_frame(status_bits)
                last_frame = now if event == "frame" else None
                steady = True
            if not sync:
                status_bits = []

    def _frame(self, samples):
        words = []
        for axis, bits in zip(AXES, zip(*samples)):
            word, broken = decode(list(bits))
            words.append(word)
            if broken:
                self._add(broken[0], f"{axis}: {broken[1]}")
            elif word.kind not in self.modes:
                self._add("XY-CONTROL", f"{axis}: a {word.kind} frame, expected {' or '.join(self.modes)}")
        self.frames.append(tuple(words))

    def _status_frame(self, bits):
        status = Status.from_bits(bits)
        self.statuses.append(status)
        if status.control not in (0b001, 0b011):
            self._add("XY-STATUS-CONTROL", f"status control {status.control:03b}")
        elif status.control == 0b001 and sum(bits) & 1:
            self._add("XY-STATUS-PARITY", f"status 0x{status.value:04X} with parity bit {bits[19]}")
