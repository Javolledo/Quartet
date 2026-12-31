"""LIN 2.2A: the commander, a responder and a checker that only listens. README.md has the source of every limit."""
from dataclasses import dataclass, field

from cocotb.simtime import get_sim_time

from common import Timebase

HEADER_MAX_BITS = 1.4 * 34
MASTER_TOLERANCE = 0.005
RESPONDER_TOLERANCE = 0.02
EDGE_TOLERANCE = 1 / 16                  # bits that one edge may be out of place besides the error of the clock
WAKE_UP_NS = (250e3, 5e6)
DIAGNOSTIC_IDS = (0x3C, 0x3D)


def now_ns():
    return get_sim_time("ns")


def make_pid(frame_id):
    """Protected identifier: the 6 bits of the identifier and their two parity bits."""
    b = [(frame_id >> i) & 1 for i in range(6)]
    return frame_id | (b[0] ^ b[1] ^ b[2] ^ b[4]) << 6 | (1 ^ b[1] ^ b[3] ^ b[4] ^ b[5]) << 7


def compute_checksum(data, pid=0, enhanced=True):
    """Inverted sum with carry of the data, and of the protected identifier when it is enhanced."""
    total = pid if enhanced else 0
    for byte in data:
        total += byte
        if total >= 256:
            total -= 255
    return ~total & 0xFF


def response_max_bits(data_length):
    return 1.4 * 10 * (data_length + 1)


@dataclass
class LinFrame:
    frame_id: int
    pid: int
    data: list = field(default_factory=list)
    checksum: int | None = None
    checksum_ok: bool = False            # false too without a response, with a bad stop bit or with a wrong length
    enhanced: bool = True

    @property
    def no_response(self):
        return self.checksum is None


@dataclass
class LinHeaderInjection:
    """What the commander does wrong on purpose, to test the responder of a stranger."""
    break_bits: float | None = None
    delimiter_bits: float | None = None
    sync: int = 0x55
    space_bits: float = 0.0              # between the sync field and the identifier
    pid_flip: int = 0                    # bits of the protected identifier to invert
    pid_framing_error: bool = False


@dataclass
class LinResponseInjection:
    """What the publisher of a response does wrong on purpose."""
    space_bits: float | None = None      # before the response
    inter_byte_bits: float = 0.0
    checksum_flip: int = 0
    framing_error_byte: int | None = None
    omit_checksum: bool = False
    clock_ppm: float = 0.0               # error left after the synchronization


class _Node:
    """What both roles do: bytes on the bus, timed with an oscillator of their own."""

    def __init__(self, bus_pin, timebase=None):
        self.bus, self.time = bus_pin, timebase or Timebase()
        self.low_since = None            # start of a byte without stop bit, which can be the break of a new frame

    def idle(self):
        self.bus.release()

    async def _put(self, level, ns):
        self.bus.open_drain(level)
        if ns > 0:
            await self.time.wait(ns)

    async def _send_byte(self, value, bit_ns, framing_error=False, stop_bits=1.0):
        await self._put(0, bit_ns)
        for i in range(8):
            await self._put((value >> i) & 1, bit_ns)
        if framing_error:
            await self._put(0, bit_ns)
        await self._put(1, stop_bits * bit_ns)

    async def _receive_byte(self, bit_ns, timeout_ns):
        """(value, stop bit) as soon as the stop bit is sampled, or None if nothing starts in timeout_ns."""
        if not await self.bus.wait_level(0, timeout_ns):
            return None
        start = now_ns()
        await self.time.wait(0.5 * bit_ns)
        bits = []
        for _ in range(9):
            await self.time.wait(bit_ns)
            bits.append(self.bus.read())
        if not bits[8]:
            self.low_since = start
        return sum(bit << i for i, bit in enumerate(bits[:8])), bits[8]

    async def _send_response(self, frame, bit_ns, inject):
        bit_ns = bit_ns / (1 + inject.clock_ppm * 1e-6)
        for i, value in enumerate(frame.data + [frame.checksum] * (not inject.omit_checksum)):
            await self._send_byte(value, bit_ns, i == inject.framing_error_byte, 1 + inject.inter_byte_bits)

    async def _receive_response(self, frame, length, bit_ns):
        end = now_ns() + response_max_bits(length) * bit_ns * self.time.scale
        values, stops = [], []
        while len(values) <= length:
            byte = await self._receive_byte(bit_ns, end - now_ns())
            if byte is None:
                break
            values.append(byte[0])
            stops.append(byte[1])
            if not byte[1]:
                break
        if values:
            *frame.data, frame.checksum = values
            frame.checksum_ok = all(stops) and len(frame.data) == length \
                and frame.checksum == compute_checksum(frame.data, frame.pid, frame.enhanced)
        return frame


class LinCommander(_Node):
    """Sends the headers, and the response of the frames that it publishes."""

    def __init__(self, bus_pin, baud=19_200, timebase=None, break_bits=13.5, delimiter_bits=1.5):
        super().__init__(bus_pin, timebase)
        self.bit_ns, self.break_bits, self.delimiter_bits = 1e9 / baud, break_bits, delimiter_bits

    async def send_header(self, frame_id, inject=None, stop_bits=1.0):
        inject = inject or LinHeaderInjection()
        await self._put(0, (inject.break_bits or self.break_bits) * self.bit_ns)
        await self._put(1, (inject.delimiter_bits or self.delimiter_bits) * self.bit_ns)
        await self._send_byte(inject.sync, self.bit_ns)
        await self._put(1, inject.space_bits * self.bit_ns)
        await self._send_byte(make_pid(frame_id) ^ inject.pid_flip, self.bit_ns, inject.pid_framing_error, stop_bits)

    def _new_frame(self, frame_id, enhanced):
        enhanced = frame_id not in DIAGNOSTIC_IDS if enhanced is None else enhanced
        return LinFrame(frame_id, make_pid(frame_id), enhanced=enhanced)

    async def publish(self, frame_id, data, enhanced=None, space_bits=1.0, header=None, response=None):
        """A frame whose response comes from the commander itself."""
        response = response or LinResponseInjection()
        frame = self._new_frame(frame_id, enhanced)
        frame.data = list(data)
        frame.checksum = compute_checksum(data, frame.pid, frame.enhanced) ^ response.checksum_flip
        await self.send_header(frame_id, header)
        await self._put(1, (space_bits if response.space_bits is None else response.space_bits) * self.bit_ns)
        await self._send_response(frame, self.bit_ns, response)
        return frame

    async def request(self, frame_id, length, enhanced=None, header=None):
        """A frame whose response comes from a responder. Look at no_response and checksum_ok of the result."""
        await self.send_header(frame_id, header, stop_bits=0.5)      # the response may start with the end of the stop bit
        return await self._receive_response(self._new_frame(frame_id, enhanced), length, self.bit_ns)


class LinResponder(_Node):
    """Detects the break with its own oscillator, which can be 14 % off, and measures the bit time in the sync field.

    publishes: identifier -> (data, enhanced), the frames that it answers. listens: identifier -> (length, enhanced).
    `received` has every frame with one of those identifiers.
    """

    def __init__(self, bus_pin, baud=19_200, timebase=None, publishes=None, listens=None, space_bits=1.0, inject=None):
        super().__init__(bus_pin, timebase)
        self.bit_ns = 1e9 / baud
        self.publishes, self.listens = publishes or {}, listens or {}
        self.space_bits, self.inject = space_bits, inject or LinResponseInjection()
        self.received = []

    async def _wait_break(self):
        while True:
            start, self.low_since = self.low_since, None
            if start is None:
                await self.bus.wait_level(1)
                await self.bus.falling()
                start = now_ns()
            await self.bus.wait_level(1)
            if now_ns() - start >= 11 * self.bit_ns * self.time.scale:
                return

    async def _measure_bit(self):
        """Real length of a bit of the commander, or None if five falling edges do not come in the time of a header."""
        end = now_ns() + HEADER_MAX_BITS * self.bit_ns
        falls = []
        while len(falls) < 5:
            if not await self.bus.wait_level(0, end - now_ns()):
                return None
            falls.append(now_ns())
            await self.bus.wait_level(1)
        return (falls[4] - falls[0]) / 8

    async def handle_header(self):
        """Waits for a header and does what the identifier asks for. Returns the frame, or None if it was not for us."""
        await self._wait_break()
        real_bit_ns = await self._measure_bit()
        if real_bit_ns is None:
            return None
        bit_ns = real_bit_ns / self.time.scale           # the same time, counted with the oscillator of this node
        byte = await self._receive_byte(bit_ns, HEADER_MAX_BITS * real_bit_ns)
        if byte is None or not byte[1]:
            return None
        frame = LinFrame(byte[0] & 0x3F, byte[0])
        if frame.pid != make_pid(frame.frame_id):
            return None
        if frame.frame_id in self.publishes:
            data, frame.enhanced = self.publishes[frame.frame_id]
            frame.data = list(data)
            frame.checksum = compute_checksum(data, frame.pid, frame.enhanced) ^ self.inject.checksum_flip
            frame.checksum_ok = not self.inject.checksum_flip
            space = self.space_bits if self.inject.space_bits is None else self.inject.space_bits
            await self.time.wait((0.5 + space) * bit_ns)
            await self._send_response(frame, bit_ns, self.inject)
        elif frame.frame_id in self.listens:
            length, frame.enhanced = self.listens[frame.frame_id]
            await self._receive_response(frame, length, bit_ns)
        else:
            return None
        self.received.append(frame)
        return frame

    async def run(self):
        while True:
            await self.handle_header()


class LinChecker:
    """Checks the rules of README.md. Start run() with the bus idle and leave it idle 130 bits before the end, because
    only silence tells that a frame is over. `frames` keeps what was decoded.

    checksum_enhanced: identifier -> False for the frames of LIN 1.x nodes. data_lengths: identifier -> bytes of data,
    which the nodes of a cluster agree beforehand; without it a frame of another length passes if its checksum is right.
    """

    def __init__(self, bus_pin, report, baud=19_200, checksum_enhanced=None, data_lengths=None):
        self.bus, self.report, self.nominal_ns = bus_pin, report, 1e9 / baud
        self.checksum_enhanced = {**dict.fromkeys(DIAGNOSTIC_IDS, False), **(checksum_enhanced or {})}
        self.data_lengths = data_lengths or {}
        self.frames = []
        self.wake_ups = 0

    async def run(self):
        await self.bus.wait_level(1)
        next_break = None
        while True:
            if next_break is None:
                await self.bus.falling()
                next_break = now_ns()
            next_break = await self._frame(next_break)

    async def _byte(self, bit_ns, tolerance):
        """Decodes the byte that starts now, up to the middle of its stop bit.

        Returns the value, the stop bit, its edges as (time, position) and the first edge that is out of place.
        """
        start, level, bits, edges, misplaced = now_ns(), 0, [], [], None
        while await self.bus.wait_level(1 - level, start + 9.5 * bit_ns - now_ns()):
            time = now_ns() - start
            position = round(time / bit_ns)
            if abs(time / bit_ns - position) > position * tolerance + EDGE_TOLERANCE or position == len(bits):
                misplaced = misplaced or f"edge {time / bit_ns:.3f} bits after the start of the byte"
            bits += [level] * (position - len(bits))
            edges.append((time, position))
            level = 1 - level
        bits += [level] * (10 - len(bits))
        return sum(bit << i for i, bit in enumerate(bits[1:9])), bits[9], edges, misplaced

    def _check_space(self, last_start, bit_ns, tolerance):
        shortest = (10 * (1 - tolerance) - EDGE_TOLERANCE) * bit_ns
        self.report.at_least("LIN-SPACE", now_ns() - last_start, shortest)

    async def _frame(self, start):
        """One frame from the falling edge of its break. Returns the edge of the next break if it has already come."""
        nominal, header_max = self.nominal_ns, HEADER_MAX_BITS * self.nominal_ns
        if not await self.bus.wait_level(1, max(header_max, WAKE_UP_NS[1]) + 1):
            self.report.add("LIN-BRK-LEN", "the bus stays dominant")
            await self.bus.wait_level(1)
            return None
        rise = now_ns()
        header_comes = await self.bus.wait_level(0, start + header_max - rise)
        if not header_comes and WAKE_UP_NS[0] <= rise - start <= WAKE_UP_NS[1]:
            self.wake_ups += 1
            return None
        self.report.at_least("LIN-BRK-LEN", rise - start, 13 * nominal * (1 - MASTER_TOLERANCE))
        if not header_comes:
            return None
        self.report.at_least("LIN-BRK-DELIM", now_ns() - rise, nominal * (1 - MASTER_TOLERANCE))

        sync_start = now_ns()
        value, stop, edges, misplaced = await self._byte(nominal, MASTER_TOLERANCE)
        bit_ns = nominal
        if value != 0x55 or not stop:
            self.report.add("LIN-SYNC", f"0x{value:02X} with stop bit {stop}")
        else:
            bit_ns = edges[7][0] / 8                     # fifth falling edge of the field, the first one is its start
            if abs(bit_ns / nominal - 1) > MASTER_TOLERANCE + 1e-6 or misplaced:
                self.report.add("LIN-MASTER-CLK", misplaced or f"bit of {bit_ns:.1f} ns instead of {nominal:.1f}")

        await self.bus.wait_level(1)
        if not await self.bus.wait_level(0, start + header_max - now_ns()):
            self.report.add("LIN-HDR-TIME", "no identifier")
            return None
        self._check_space(sync_start, bit_ns, MASTER_TOLERANCE)
        pid_start = now_ns()
        pid, stop, _, misplaced = await self._byte(bit_ns, MASTER_TOLERANCE)
        frame = LinFrame(pid & 0x3F, pid)
        self.frames.append(frame)
        if misplaced:
            self.report.add("LIN-MASTER-CLK", "identifier: " + misplaced)
        if not stop:
            self.report.add("LIN-FRAME-ERR", f"identifier 0x{pid:02X}")
        if pid != make_pid(frame.frame_id):
            self.report.add("LIN-PID-PARITY", f"0x{pid:02X}")
        header_end = pid_start + 10 * bit_ns
        self.report.at_most("LIN-HDR-TIME", header_end - start, header_max)
        return await self._response(frame, pid_start, bit_ns)

    async def _response(self, frame, last_start, bit_ns):
        header_end = last_start + 10 * bit_ns
        values, times, positions, misplaced, tolerance = [], 0.0, 0, None, MASTER_TOLERANCE
        next_break = None
        while True:
            await self.bus.wait_level(1)
            if not await self.bus.wait_level(0, response_max_bits(8) * self.nominal_ns):
                break
            start = now_ns()
            self._check_space(last_start, bit_ns, tolerance)
            value, stop, edges, wrong = await self._byte(bit_ns, RESPONDER_TOLERANCE)
            if not edges and not await self.bus.wait_level(1, bit_ns):
                next_break = start                       # low for 10.5 bits, longer than any byte
                break
            if not stop:
                self.report.add("LIN-FRAME-ERR", f"byte {len(values)} of the response, 0x{value:02X}")
            misplaced = misplaced or wrong
            values.append(value)
            times += sum(time for time, _ in edges)
            positions += sum(position for _, position in edges)
            last_start, tolerance = start, RESPONDER_TOLERANCE
        if values:
            clock_error = times / (positions * bit_ns) - 1 if positions else 0
            if misplaced or abs(clock_error) > RESPONDER_TOLERANCE + 1e-4:
                self.report.add("LIN-SLAVE-CLK", misplaced or f"{100 * clock_error:.2f} % from the commander")
            self._judge(frame, values, last_start + 10 * bit_ns - header_end)
        return next_break

    def _judge(self, frame, values, duration_ns):
        *frame.data, frame.checksum = values
        frame.enhanced = self.checksum_enhanced.get(frame.frame_id, True)
        length = len(frame.data)
        if not 1 <= length <= 8 or length != self.data_lengths.get(frame.frame_id, length):
            self.report.add("LIN-DATA-LEN", f"{length} bytes of data")
            return
        right = compute_checksum(frame.data, make_pid(frame.frame_id), frame.enhanced)
        frame.checksum_ok = frame.checksum == right
        if not frame.checksum_ok:
            self.report.add("LIN-CHKSUM", f"0x{frame.checksum:02X} instead of 0x{right:02X}")
        self.report.at_most("LIN-RESP-TIME", duration_ns, response_max_bits(length) * self.nominal_ns)
