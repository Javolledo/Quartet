"""UART and RS-485: a transmitter, a receiver and a checker that only listens. README.md has the source of every limit."""
from dataclasses import dataclass

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Timebase, delay

FASTEST, SLOWEST = 1.023, 0.975      # legal rate of the sender divided by the nominal rate (V.14 clause 3)
EDGE_TOLERANCE = 1 / 16              # bits that one edge may be out of place: one tick of a 16x receiver
STOP_TOLERANCE = 1 / 8               # bits that the stop element may lose (V.14 clause 7.2)


@dataclass(frozen=True)
class UartConfig:
    baud: float = 115_200
    data_bits: int = 8
    parity: str = "none"
    stop_bits: float = 1

    def __post_init__(self):
        assert self.baud > 0
        assert self.data_bits in (5, 6, 7, 8, 9)
        assert self.parity in ("none", "even", "odd", "mark", "space")
        assert self.stop_bits in (1, 1.5, 2)

    @property
    def bit_ns(self):
        return 1e9 / self.baud

    @property
    def bits_before_stop(self):
        return 1 + self.data_bits + (self.parity != "none")

    @property
    def frame_bits(self):
        return self.bits_before_stop + self.stop_bits

    def parity_bit(self, data):
        ones = data.bit_count()
        return {"even": ones & 1, "odd": ~ones & 1, "mark": 1, "space": 0}[self.parity]


@dataclass
class UartFrame:
    data: int
    start_ns: float
    parity_ok: bool = True
    framing_ok: bool = True
    is_break: bool = False


@dataclass
class UartErrorInjection:
    """What the transmitter does wrong on purpose, to test the receiver of a stranger."""
    parity_error: bool = False
    framing_error: bool = False
    stop_bits: float | None = None       # length of the stop element instead of the right one
    glitch_ns: float = 0.0               # false start of this length one bit before the frame


class UartTransmitter:
    """Sends frames. With de_pin it is a node of an RS-485 bus: it drives the wire only while its enable is high."""

    def __init__(self, tx_pin, config, timebase=None, de_pin=None, de_setup_ns=0.0, de_hold_ns=0.0):
        self.tx, self.cfg, self.time = tx_pin, config, timebase or Timebase()
        self.de, self.de_setup_ns, self.de_hold_ns = de_pin, de_setup_ns, de_hold_ns

    def idle(self):
        if self.de is None:
            self.tx.drive(1)
        else:
            self.tx.release()
            self.de.drive(0)

    async def _put(self, level, bits):
        self.tx.drive(level)
        if bits:
            await self.time.wait(bits * self.cfg.bit_ns)

    async def _enable(self):
        self.tx.drive(1)
        if self.de is not None:
            self.de.drive(1)
            await self.time.wait(self.de_setup_ns)

    async def _disable(self):
        if self.de is not None:
            await self.time.wait(self.de_hold_ns)
            self.idle()

    async def _frame(self, value, inject):
        data = value & ((1 << self.cfg.data_bits) - 1)
        if inject.glitch_ns:
            self.tx.drive(0)
            await self.time.wait(inject.glitch_ns)
            await self._put(1, 1)
        await self._put(0, 1)
        for i in range(self.cfg.data_bits):
            await self._put((data >> i) & 1, 1)
        if self.cfg.parity != "none":
            await self._put(self.cfg.parity_bit(data) ^ inject.parity_error, 1)
        if inject.framing_error:
            await self._put(0, 1)
        await self._put(1, self.cfg.stop_bits if inject.stop_bits is None else inject.stop_bits)

    async def send_bytes(self, values, gap_ns=0.0, inject_at=None):
        """One burst: the enable stays high from the first frame to the last. inject_at: index -> UartErrorInjection."""
        await self._enable()
        for i, value in enumerate(values):
            if i and gap_ns:
                await self.time.wait(gap_ns)
            await self._frame(value, (inject_at or {}).get(i, UartErrorInjection()))
        await self._disable()

    async def send_frame(self, value, inject=None):
        await self.send_bytes([value], inject_at={0: inject or UartErrorInjection()})

    async def send_break(self, bits=None, recovery_bits=2):
        await self._enable()
        await self._put(0, bits or self.cfg.frame_bits + 2)
        await self._put(1, recovery_bits)
        await self._disable()


class UartReceiver:
    """Samples every bit in its middle, counted from the falling edge of the start bit by its own oscillator."""

    def __init__(self, rx_pin, config, timebase=None):
        self.rx, self.cfg, self.time = rx_pin, config, timebase or Timebase()
        self.frames = []

    async def receive_frame(self, timeout_ns=None):
        """The next frame. Raises TimeoutError when it does not start in timeout_ns, which is 100 frames by default."""
        bit_ns = self.cfg.bit_ns
        timeout_ns = timeout_ns or 100 * self.cfg.frame_bits * bit_ns
        end = get_sim_time("ns") + timeout_ns
        while True:
            for level in (1, 0):
                if not await self.rx.wait_level(level, max(end - get_sim_time("ns"), 0)):
                    raise TimeoutError(f"the line stayed {'low' if level else 'idle'} for {timeout_ns:.0f} ns")
            start_ns = get_sim_time("ns")
            await self.time.wait(0.5 * bit_ns)
            if self.rx.read() == 0:                      # still low in the middle: it was not a glitch
                break
        bits = []
        for _ in range(self.cfg.bits_before_stop):       # the rest of the bits and the first stop bit
            await self.time.wait(bit_ns)
            bits.append(self.rx.read())
        data = sum(bit << i for i, bit in enumerate(bits[:self.cfg.data_bits]))
        frame = UartFrame(data, start_ns, framing_ok=bits[-1] == 1)
        if self.cfg.parity != "none":
            frame.parity_ok = bits[-2] == self.cfg.parity_bit(data)
        if frame.framing_ok and self.cfg.stop_bits > 1:  # and just before the end of a longer stop element
            await self.time.wait((self.cfg.stop_bits - 0.75) * bit_ns)
            frame.framing_ok = self.rx.read() == 1
        elif not any(bits):
            frame.is_break = not await self.rx.wait_level(1, (self.cfg.stop_bits - 0.5) * bit_ns)
        self.frames.append(frame)
        return frame

    async def receive_n(self, count, timeout_ns=None):
        return [await self.receive_frame(timeout_ns) for _ in range(count)]


class UartChecker:
    """Checks the rules of README.md. Start run() before the first frame. `frames` keeps what was decoded.

    de_pins are the driver enables of an RS-485 bus. No standard gives their times, they come from the data sheet of the
    transceiver, so the caller has to give them.
    """

    def __init__(self, rx_pin, report, config, de_pins=(), min_de_setup_ns=None, min_de_hold_ns=0.0,
                 min_turnaround_ns=None):
        if de_pins and not (min_de_setup_ns and min_turnaround_ns):
            raise ValueError("RS-485 needs min_de_setup_ns and min_turnaround_ns")
        self.rx, self.report, self.cfg, self.de_pins = rx_pin, report, config, list(de_pins)
        self.min_de_setup_ns, self.min_de_hold_ns = min_de_setup_ns, min_de_hold_ns
        self.min_turnaround_ns = min_turnaround_ns
        self.frames = []
        self._de_rise_ns = {}            # start of every enable that is high now
        self._de_needed_until = 0.0
        self._stop_ends = 0.0            # earliest legal start of the next frame

    async def run(self):
        self._listening = True
        cocotb.start_soon(self._watch_enables())
        try:
            await self.rx.wait_level(1)
            while True:
                await self.rx.falling()
                if get_sim_time("ns") < self._stop_ends:
                    self.report.add("UART-STOP", f"next start {self._stop_ends - get_sim_time('ns'):.1f} ns too early")
                await self._frame()
        finally:
            self._listening = False

    async def _watch_enables(self):
        last_fall, last_owner = None, None
        for i, enable in enumerate(self.de_pins):
            if enable.read():
                self._de_rise_ns[i] = get_sim_time("ns")
        while self.de_pins:
            await First(*[enable.change() for enable in self.de_pins])
            if not self._listening:
                return
            now = get_sim_time("ns")
            for i, enable in enumerate(self.de_pins):
                if enable.read() and i not in self._de_rise_ns:
                    if self._de_rise_ns:
                        self.report.add("RS485-TURN", f"drivers {[*self._de_rise_ns, i]} enabled at the same time")
                    elif last_owner not in (None, i):
                        self.report.at_least("RS485-TURN", now - last_fall, self.min_turnaround_ns)
                    self._de_rise_ns[i] = now
                elif not enable.read() and i in self._de_rise_ns:
                    del self._de_rise_ns[i]
                    last_fall, last_owner = now, i
                    if now < self._de_needed_until:
                        self.report.add("RS485-DE-HOLD", f"released {self._de_needed_until - now:.1f} ns too early")

    def _check_setup(self, now):
        setup = max((now - rise for rise in self._de_rise_ns.values()), default=None)
        if setup is None:
            self.report.add("RS485-DE-PRE", "no driver enabled in the start bit")
        else:
            self.report.at_least("RS485-DE-PRE", setup, self.min_de_setup_ns)

    def _edge(self, now, position):
        """An edge between two bits: from it, the earliest legal end of the frame if nothing else moves."""
        shortest = (self.cfg.frame_bits - position) / FASTEST
        self._stop_ends = now + (shortest - STOP_TOLERANCE) * self.cfg.bit_ns
        self._de_needed_until = now + (shortest - EDGE_TOLERANCE) * self.cfg.bit_ns + self.min_de_hold_ns

    async def _frame(self):
        """From the edge of the start bit to the middle of the first stop bit."""
        bit_ns, total = self.cfg.bit_ns, self.cfg.bits_before_stop + 1
        start = last = get_sim_time("ns")
        if self.de_pins:
            self._check_setup(start)
        self._edge(start, 0)
        bits, level, misplaced = [], 0, None
        while True:
            if await self.rx.wait_level(1 - level, start + (total - 0.5) * bit_ns - get_sim_time("ns")) is False:
                bits += [level] * (total - len(bits))
                break
            now = get_sim_time("ns")
            length = (now - last) / bit_ns
            if not bits and length < 0.5:
                self.report.add("UART-START", f"start bit of {length:.2f} bits")
                self._stop_ends = self._de_needed_until = 0.0
                return
            position = round((now - start) / bit_ns)
            count = position - len(bits)
            if not count / FASTEST - EDGE_TOLERANCE <= length <= count / SLOWEST + EDGE_TOLERANCE or not count:
                misplaced = misplaced or f"level {level} for {length:.3f} bits, {len(bits)} bits after the start"
            bits += [level] * count
            level, last = 1 - level, now
            self._edge(now, position)
        await self._judge(start, bits, misplaced)

    async def _judge(self, start, bits, misplaced):
        data = sum(bit << i for i, bit in enumerate(bits[1:1 + self.cfg.data_bits]))
        frame = UartFrame(data, start, framing_ok=bits[-1] == 1)
        self.frames.append(frame)
        if not any(bits):
            frame.is_break = not await self.rx.wait_level(1, (self.cfg.stop_bits - 0.5) * self.cfg.bit_ns)
        if frame.is_break:
            self.report.add("UART-BREAK", f"low since {start:.1f} ns")
        else:
            if misplaced:
                self.report.add("UART-BIT", misplaced)
            if self.cfg.parity != "none" and bits[-2] != self.cfg.parity_bit(data):
                frame.parity_ok = False
                self.report.add("UART-PARITY", f"0x{data:X} with parity bit {bits[-2]}")
            if not frame.framing_ok:
                self.report.add("UART-FRAME", f"0x{data:X} without stop bit")
        if not frame.framing_ok:
            self._stop_ends = 0.0
            await self.rx.wait_level(1)
