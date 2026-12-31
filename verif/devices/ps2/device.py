"""PS/2: a keyboard or mouse, a host and a checker that only listens. README.md has the source of every limit."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Timebase, delay

CLOCK_NS = (30e3, 50e3)                  # low and high time
SETUP_NS = (5e3, 25e3)                   # the device moves DATA, and then CLK falls
HOLD_NS = 5e3                            # CLK rises, and then the device moves DATA
SAMPLE_NS = (5e3, 25e3)                  # CLK rises, and the device samples DATA of the host
STABLE_NS = 1e3                          # CLK rises, and DATA of the host does not move any more
GAP_NS = 50e3                            # end of a frame to the next one of the device
REQUEST_NS = 60e3                        # CLK low before the host sends
ABORT_NS = 100e3                         # CLK low that stops a frame for sure
ANSWER_NS = 15e6                         # request of the host to the first clock
REPLY_NS = 20e6                          # byte of the host to the reply
FRAME_NS = 2e6                           # the clocks of one frame


def now_ns():
    return get_sim_time("ns")


def odd_parity(byte):
    return 1 ^ byte.bit_count() & 1


@dataclass
class Ps2Frame:
    from_host: bool
    data: int
    parity_ok: bool = True
    stop_ok: bool = True
    acknowledged: bool = True            # only for a frame of the host


def _decode(from_host, bits, acknowledged=True):
    data = sum(bit << i for i, bit in enumerate(bits[:8]))
    return Ps2Frame(from_host, data, bits[8] == odd_parity(data), bool(bits[9]), acknowledged)


@dataclass
class Ps2DeviceBehaviour:
    """What the device does. Give it other numbers to break a rule on purpose."""
    low_ns: float = 40e3
    high_ns: float = 40e3
    setup_ns: float = 20e3
    gap_ns: float = 55e3
    sample_ns: float = 6e3               # when it reads a bit of the host, from the rising edge of CLK
    answer_ns: float = 100e3             # from the request of the host to the first clock
    reply_ns: float = 200e3
    start_bit: int = 0
    parity_flip: int = 0
    stop_bit: int = 1
    acknowledge: bool = True


class Ps2Device:
    """Sends the bytes of `queue`, and takes those of the host, which are left in `received`.

    replies: byte of the host -> bytes that it sends back, 0xFA for the rest. After a wrong parity it asks again with 0xFE.
    """

    def __init__(self, data_pin, clk_pin, timebase=None, behaviour=None, replies=None):
        self.data, self.clk, self.time = data_pin, clk_pin, timebase or Timebase()
        self.behaviour, self.replies = behaviour or Ps2DeviceBehaviour(), replies or {}
        self.queue, self.received = [], []

    def idle(self):
        self.data.release()
        self.clk.release()

    async def run(self):
        try:
            while True:
                if not self.clk.read():
                    await self.clk.wait_level(1)
                elif not self.data.read():
                    await self._receive()
                elif await self._quiet(self.behaviour.gap_ns) and self.queue:
                    if await self._send(self.queue[0]):
                        self.queue.pop(0)
                    self.idle()
        finally:
            self.idle()

    async def _quiet(self, ns):
        """False if the host does something in this time."""
        await First(self.clk.falling(), self.data.falling(), self.time.wait(ns))
        return bool(self.clk.read() and self.data.read())

    async def _clock(self):
        """Low period and rising edge. Returns False if the host holds CLK low."""
        self.clk.open_drain(0)
        await self.time.wait(self.behaviour.low_ns)
        self.clk.release()
        return await self.clk.wait_level(1, 5e3)

    async def _send(self, byte):
        """Returns False if the host stops the frame, which it may do until the last clock."""
        do = self.behaviour
        high_ns = 0
        bits = do.start_bit, *(byte >> i & 1 for i in range(8)), odd_parity(byte) ^ do.parity_flip, do.stop_bit
        for number, bit in enumerate(bits):
            if high_ns and await self.clk.wait_level(0, high_ns * self.time.scale):
                return False
            self.data.open_drain(bit)
            if await self.clk.wait_level(0, do.setup_ns * self.time.scale):
                return False
            sent = await self._clock()
            high_ns = do.high_ns - do.setup_ns
            if not sent and number < 10:
                return False
        return True

    async def _receive(self):
        """The host has released CLK with DATA low."""
        do = self.behaviour
        if await self.clk.wait_level(0, do.answer_ns * self.time.scale) or self.data.read():
            return
        bits = []
        while len(bits) < 10 or not bits[-1] and len(bits) < 100:      # without stop bit it goes on until DATA is high
            if not await self._clock():
                return
            await self.time.wait(do.sample_ns)
            bits.append(self.data.read())
            if len(bits) >= 10 and bits[-1] and do.acknowledge:
                self.data.open_drain(0)
            await self.time.wait(do.high_ns - do.sample_ns)
        await self._clock()
        self.data.release()
        frame = _decode(True, bits)
        self.received.append(frame)
        again = not frame.parity_ok or not frame.stop_ok
        self.queue[:0] = [0xFE] if again else self.replies.get(frame.data, [0xFA])
        await self._quiet(do.reply_ns)


@dataclass
class Ps2HostBehaviour:
    """What the host does. Give it other numbers to break a rule on purpose."""
    inhibit_ns: float = 120e3
    change_ns: float = 10e3              # CLK falls to DATA changes
    parity_flip: int = 0
    stop_bit: int = 1


class Ps2Host:
    def __init__(self, data_pin, clk_pin, timebase=None, behaviour=None):
        self.data, self.clk, self.time = data_pin, clk_pin, timebase or Timebase()
        self.behaviour = behaviour or Ps2HostBehaviour()

    def idle(self):
        self.data.release()
        self.clk.release()

    async def inhibit(self, ns=120e3):
        """Stops the device, also in the middle of a frame if ns is 100 us or more."""
        await self.time.wait(1e3)                      # not at the same instant as the last edge of the device
        self.clk.open_drain(0)
        await self.time.wait(ns)
        self.clk.release()
        await self._level(self.clk, 1, FRAME_NS, "CLK stays low")

    async def _level(self, wire, level, timeout_ns, what):
        if not await wire.wait_level(level, timeout_ns):
            raise TimeoutError(what)

    async def receive(self, timeout_ns=REPLY_NS):
        """The next frame of the device. Raises TimeoutError if it does not begin in this time, or if it does not end."""
        bits = []
        for number in range(11):
            await self._level(self.clk, 0, FRAME_NS if number else timeout_ns, f"no clock {number + 1}")
            bits.append(self.data.read())
            await self._level(self.clk, 1, FRAME_NS, "CLK stays low")
        return _decode(False, bits[1:])

    async def send(self, byte):
        """Returns True if the device acknowledges. Raises TimeoutError if it does not give all the clocks."""
        do = self.behaviour
        try:
            await self.time.wait(1e3)
            self.clk.open_drain(0)
            await self.time.wait(do.inhibit_ns)
            self.data.open_drain(0)
            await self.time.wait(5e3)
            self.clk.release()
            await self._level(self.clk, 1, FRAME_NS, "CLK stays low")
            timeout_ns = ANSWER_NS
            for bit in (*(byte >> i & 1 for i in range(8)), odd_parity(byte) ^ do.parity_flip,
                        *([1] if do.stop_bit else [0, 1])):
                await self._level(self.clk, 0, timeout_ns, "the device does not give clocks")
                await self.time.wait(do.change_ns)
                self.data.open_drain(bit)
                await self._level(self.clk, 1, FRAME_NS, "CLK stays low")
                timeout_ns = FRAME_NS
            await self._level(self.clk, 0, FRAME_NS, "no clock 11")
            self.data.release()
            await delay(1)
            acknowledged = not self.data.read()
            await self._level(self.clk, 1, FRAME_NS, "CLK stays low")
            await self._level(self.data, 1, FRAME_NS, "DATA stays low")
            return acknowledged
        finally:
            self.idle()


class _Stopped(Exception):
    """The clocks of a frame do not go on."""


class Ps2Checker:
    """Checks the rules of README.md. Start run() with the bus idle. `frames` keeps what was decoded, `aborted` counts."""

    def __init__(self, data_pin, clk_pin, report):
        self.data, self.clk, self.report = data_pin, clk_pin, report
        self.frames, self.aborted = [], 0

    async def _edge(self, timeout_ns=None):
        """Waits for the next edge and returns "clk" or "data", or None after timeout_ns. With both, CLK is the first."""
        end = float("inf") if timeout_ns is None else now_ns() + timeout_ns
        while True:
            if self.clk.read() != self.clk_level:
                self.clk_level ^= 1
                self.clk_time = now_ns()
                return "clk"
            if self.data.read() != self.data_level:
                self.data_level ^= 1
                self.data_time = now_ns()
                return "data"
            left = end - now_ns()
            if left <= 0:
                return None
            await First(self.clk.change(), self.data.change(), *([] if timeout_ns is None else [delay(left)]))
            await delay(0.001)                         # both wires may move at the same instant

    def _between(self, rule, measured, limits):
        """1 ns of margin for limits that are microseconds."""
        self.report.at_least(rule, measured + 1, limits[0])
        self.report.at_most(rule, measured - 1, limits[1])

    async def run(self):
        self.clk_level, self.data_level = self.clk.read(), self.data.read()
        self.clk_time = self.data_time = -1e12
        self.command_time = None                       # of a byte of the host without reply
        while True:
            left = None if self.command_time is None else self.command_time + REPLY_NS - now_ns()
            edge = await self._edge(left)
            if edge is None:
                self.report.add("PS2-REPLY", "no reply to the byte of the host")
                self.command_time = None
            elif edge == "clk":
                await self._host_holds_clk()
            elif not self.data_level:
                await self._frame(self._device_frame)

    async def _host_holds_clk(self):
        """CLK has fallen with DATA high and nothing going on. It is the host, or a device without start bit."""
        fall, self.command_time = self.clk_time, None
        while not self.clk_level:
            await self._edge()
        low = self.clk_time - fall
        if not self.data_level:
            self.report.at_least("PS2-INHIBIT", low, REQUEST_NS)
            await self._frame(self._host_frame)
        elif low <= CLOCK_NS[1] + 1 and await self._edge(CLOCK_NS[1] + 1) == "clk":
            self.report.add("PS2-START", "clocks without start bit")
            while await self._edge(ABORT_NS) is not None or not self.clk_level:
                pass

    async def _frame(self, kind):
        try:
            while await kind():                        # the host stopped it to send something itself
                kind = self._host_frame
        except _Stopped as error:
            self.report.add("PS2-CLK-HI", str(error))

    async def _clock(self, number, from_host):
        """From CLK high to its next rising edge. Returns the bit, or None if the host stops the frame."""
        rise, first = self.clk_time, number == 1
        begin = self.data_time if first else rise      # in the first clock the bit is already there
        bit, wrong = self.data_level, []
        while True:
            left = (ANSWER_NS if from_host and first else 4 * CLOCK_NS[1]) - (now_ns() - begin)
            edge = await self._edge(max(left, 0))
            if edge is None:
                raise _Stopped(f"no clock {number}")
            if edge == "clk":
                break
            high = self.data_time - rise
            if from_host:
                if high < SAMPLE_NS[0] - 1:
                    bit = self.data_level
                elif number >= 11 and bit:             # after the stop bit it is the acknowledge of the device
                    continue
                if high > STABLE_NS + 1:
                    wrong.append(("PS2-STABLE", high, 0, STABLE_NS))
            elif not first:
                wrong.append(("PS2-HOLD", high, HOLD_NS, CLOCK_NS[1]))
        fall = self.clk_time
        if not from_host:
            bit = self.data_level
            if self.data_time > rise:
                wrong.append(("PS2-SETUP", fall - self.data_time, *SETUP_NS))
        if not first:
            wrong.append(("PS2-CLK-HI", fall - rise, *CLOCK_NS))
        self.acknowledged = not self.data_level
        while not self.clk_level:
            if await self._edge() == "data" and not from_host:
                wrong.append(("PS2-HOLD", 0, HOLD_NS, 0))
        low = self.clk_time - fall
        if low + 1 >= ABORT_NS:
            if number < 11:
                self.aborted += 1
                return None
        else:
            wrong.append(("PS2-CLK-LO", low, *CLOCK_NS))
        for rule, measured, *limits in wrong:
            self._between(rule, measured, limits)
        return bit

    async def _device_frame(self):
        gap = self.data_time - self.clk_time
        bits = []
        for number in range(1, 12):
            bit = await self._clock(number, from_host=False)
            if bit is None:
                return not self.data_level
            bits.append(bit)
        self.report.at_least("PS2-GAP", gap + 1, GAP_NS)
        if bits[0]:
            self.report.add("PS2-START", "the start bit ends before the first clock")
        self._add(_decode(False, bits[1:]))
        self.command_time = None

    async def _host_frame(self):
        bits, number = [], 0
        while len(bits) < 11 or not bits[-1]:
            number += 1
            bit = await self._clock(number, from_host=True)
            if bit is None:
                return not self.data_level
            bits.append(bit)
        self._add(_decode(True, bits[1:], self.acknowledged))
        self.command_time = self.clk_time

    def _add(self, frame):
        self.frames.append(frame)
        for rule, good in (("PS2-PARITY", frame.parity_ok), ("PS2-STOP", frame.stop_ok), ("PS2-ACK", frame.acknowledged)):
            if not good:
                self.report.add(rule, f"0x{frame.data:02X} of the {'host' if frame.from_host else 'device'}")
