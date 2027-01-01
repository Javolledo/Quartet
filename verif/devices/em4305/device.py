"""EM4305 digital reader and tag. Times on the forward link are in RF periods."""
from dataclasses import dataclass

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, with_timeout

from common import Report, Timebase, delay

# The numbers spell cc0, cc1, cc2 from left to right, as in Fig. 11.
LOGIN, WRITE, READ, DISABLE, PROTECT = 1, 2, 4, 5, 6
LENGTH = {LOGIN: 50, WRITE: 57, READ: 12, DISABLE: 50, PROTECT: 50}
OK = [0, 0, 0, 0, 1, 0, 1, 0]
ERR = [0, 0, 0, 0, 0, 0, 0, 1]

SOURCE = {
    "RF": "DS Table 2, frequency on coil pins",
    "FIRST": "AN604010 p.1 step 1",
    "ON": "DS p.9 Sending a logic 1/0, AN604010 p.1 steps 2-3",
    "OFF": "DS p.9 Sending a logic 0",
    "START": "DS p.8 Forward Link Communication",
    "LENGTH": "DS pp.10-11 Commands, Fig.12",
    "COMMAND": "DS Fig.11",
    "PARITY": "DS Table 11.a",
    "RESERVED": "DS Table 11.b",
    "ADDRESS": "DS Table 11.b",
    "ROW": "DS Table 12",
    "COLUMN": "DS Table 12",
    "STOP": "DS Table 12",
    "DISABLE": "DS p.11 Disable Command",
    "PREAMBLE": "DS pp.10-11 Commands, AN604010 p.3",
    "CODE": "DS p.13 Return Link Encoder, Fig.14",
    "EDGE": "DS Tables 8-9, Fig.14",
    "REPLY": "DS Fig.12, AN604010 p.2 step 1a (bench timeout)",
}


def _bad(report, rule, detail):
    report.add("EM-" + rule, f"{SOURCE[rule]}: {detail}")


@dataclass(frozen=True)
class Config:
    hz: int = 125_000
    carrier: bool = False            # True for sigrok's gated RF instead of EM4095 MOD
    divider: int = 32
    encoding: str = "biphase"
    tolerance: float = 0.5          # measurement allowance in RF periods
    first: int = 55
    on: int = 18
    off: int = 18

    def __post_init__(self):
        if not 100_000 <= self.hz <= 150_000:
            raise ValueError("DS Table 2: 100 to 150 kHz")
        if self.divider not in (8, 16, 32, 40, 64) or self.encoding not in ("biphase", "manchester"):
            raise ValueError("DS Tables 8 and 9: invalid return link")
        if not 0 <= self.tolerance < 2:
            raise ValueError("tolerance must be less than two RF clocks")

    @property
    def rf(self):
        return 1e9 / self.hz


def _lsb(value, width):
    if not isinstance(value, int) or not 0 <= value < 1 << width:
        raise ValueError(f"expected a {width}-bit unsigned integer")
    return [value >> i & 1 for i in range(width)]


def _number(bits):
    return sum(bit << i for i, bit in enumerate(bits))


def _even(bits):
    return bits + [sum(bits) % 2]


def _word(value):
    data = _lsb(value, 32)
    rows = [_even(data[i:i + 8]) for i in range(0, 32, 8)]
    return sum(rows, []) + [sum(data[i::8]) % 2 for i in range(8)] + [0]


def _read_word(bits, report):
    value = 0
    for i in range(4):
        row = bits[9 * i:9 * i + 9]
        if sum(row) % 2:
            _bad(report, "ROW", f"odd parity in row {i}")
        value |= _number(row[:8]) << (8 * i)
    for i in range(8):
        if sum(bits[i::9]) % 2:
            _bad(report, "COLUMN", f"odd parity in column {i}")
    if bits[44]:
        _bad(report, "STOP", "expected zero")
    return value


@dataclass(frozen=True)
class Command:
    opcode: int
    address: int | None = None
    data: int | None = None

    def bits(self):
        if self.opcode not in LENGTH:
            raise ValueError("unknown command")
        bits = [0] + _even(_lsb(self.opcode, 3)[::-1])
        if self.opcode in (READ, WRITE):
            bits += _even(_lsb(self.address, 4) + [0, 0])
        elif self.address is not None:
            raise ValueError("unexpected address")
        if self.opcode != READ:
            if self.opcode == DISABLE and self.data != 0xffffffff:
                raise ValueError("Disable requires all ones")
            bits += _word(self.data)
        elif self.data is not None:
            raise ValueError("unexpected data")
        return bits


@dataclass(frozen=True)
class Reply:
    ok: bool = True
    data: int | None = None

    def bits(self):
        if not self.ok and self.data is not None:
            raise ValueError("error reply has no word")
        return (OK if self.ok else ERR) + ([] if self.data is None else _word(self.data))


class FrameError(ValueError):
    """The receiver did not get a valid frame."""

    def __init__(self, report):
        self.violations = report.violations
        super().__init__(", ".join(v.rule for v in self.violations))


class Transmitter:
    def __init__(self, wire, cfg=Config(), timebase=None):
        self.wire, self.cfg, self.time = wire, cfg, timebase or Timebase()

    async def field(self, on, cycles):
        """One stretch of RF power, or a field stop."""
        if self.cfg.carrier and on:
            for _ in range(cycles):
                for level in (1, 0):
                    self.wire.drive(level)
                    await self.time.wait(self.cfg.rf / 2)
        else:
            self.wire.drive(int(not on and not self.cfg.carrier))
            await self.time.wait(cycles * self.cfg.rf)

    async def send_bits(self, bits):
        """Includes the initial zero in bits. Allows bad parity and short frames."""
        c = self.cfg
        await self.field(True, 4)
        await self.field(False, c.first)
        for bit in bits:
            await self.field(True, 32 if bit else c.on)
            if not bit:
                await self.field(False, c.off)
        await self.field(True, 2)

    async def send(self, command):
        await self.send_bits(command.bits())


def _now():
    return get_sim_time("ns")


async def _within(coro, ns):
    if ns is None:
        return await coro
    return await with_timeout(coro, round(ns * 1000), "ps")


class Receiver:
    """Measure gaps in the field. Each gap ends a zero, with zero or more ones before it."""

    def __init__(self, wire, cfg=Config()):
        self.wire, self.cfg = wire, cfg
        self.pending = None
        self.resync = False
        self.last_fall = 0

    async def _stop(self, report):
        w, c = self.wire, self.cfg
        if not c.carrier:
            await w.rising()
            return _now()
        # A stopped square wave has one extra half cycle low. Measure
        # frequency over the uninterrupted train, excluding the gap.
        rise = _now() if w.read() else None
        cycles = 0
        while True:
            await w.falling()
            fall = self.last_fall = _now()
            await w.rising()
            if _now() - fall > 2.5 * c.rf:
                if cycles:
                    span = fall - rise
                    slack = c.tolerance * c.rf
                    if not (cycles + 0.5) * 1e9 / 150_000 - slack <= span <= (cycles + 0.5) * 1e4 + slack:
                        _bad(report, "RF", f"{(cycles + 0.5) * 1e6 / span:.2f} kHz")
                return fall + c.rf / 2
            if rise is None:
                rise = _now()
            else:
                cycles += 1

    async def _gap(self, report, timeout_ns=None):
        start = await _within(self._stop(report), timeout_ns)
        if not self.cfg.carrier:
            if not await self.wire.wait_level(0, 102 * self.cfg.rf):
                _bad(report, "FIRST" if timeout_ns is None else "OFF", "field did not resume")
                return None
        return start, _now()

    async def _first(self, report):
        if self.pending is not None:
            gap, self.pending = self.pending, None
            return gap
        while True:
            gap = await self._gap(report)
            if gap is None or not self.resync or gap[1] - gap[0] >= 28 * self.cfg.rf:
                return gap

    async def _frame(self, report, timeout_ns=None):
        c = self.cfg
        gap = await _within(self._first(report), timeout_ns)
        if gap is None:
            return None
        start, end = gap
        first = (end - start) / c.rf
        if not 32 - c.tolerance <= first <= 100 + c.tolerance:
            _bad(report, "FIRST", f"{first:.3f} clocks outside 32..100")
        self.resync = True
        bits = []
        size = None
        while size is None or len(bits) < size:
            # There is no edge for a final one (Read address parity). A valid
            # word can join two runs of eight ones across a row boundary.
            remaining = size - len(bits) if size else 57
            # For RF the end of a stop reveals the gap, so allow up to
            # 18 on + 23 off and the configured measurement tolerance.
            limit = 32 * min(remaining - 1, 16) + (45 if c.carrier else 32)
            try:
                gap = await self._gap(report, limit * c.rf)
                if gap is None:
                    return None
                begin, finish = gap
            except TimeoutError:
                # In a raw RF capture the field must actually be present
                # throughout the one. Losing the carrier is not a one.
                if remaining == 1 and (not c.carrier or self.last_fall - end >= (31.5 - c.tolerance) * c.rf):
                    bits.append(1)
                    break
                _bad(report, "LENGTH", f"frame ended after {len(bits)} bits")
                return None
            off = (finish - begin) / c.rf
            if off >= 28:
                self.pending = begin, finish
                _bad(report, "LENGTH", "new first stop inside frame")
                return None
            on = (begin - end) / c.rf
            ones = max(0, round((on - 17.5) / 32))
            if not 17 - c.tolerance <= on - 32 * ones <= 18 + c.tolerance:
                _bad(report, "ON", f"{on:.3f} clocks before zero after {ones} ones")
            if not 14 - c.tolerance <= off <= 23 + c.tolerance:
                _bad(report, "OFF", f"{off:.3f} clocks")
            bits.extend([1] * ones + [0])
            end = finish
            if size is None and len(bits) >= 5:
                if bits[0]:
                    _bad(report, "START", "expected zero")
                opcode = _number(bits[1:4][::-1])
                if sum(bits[1:5]) % 2:
                    _bad(report, "PARITY", "odd command parity")
                size = LENGTH.get(opcode)
                if size is None:
                    _bad(report, "COMMAND", f"reserved code {opcode:03b}")
                    return None
        if len(bits) != size:
            _bad(report, "LENGTH", f"{len(bits)} bits for a {size}-bit command")
            return None
        self.resync = False
        address = data = None
        if opcode in (READ, WRITE):
            address = _number(bits[5:9])
            if any(bits[9:11]):
                _bad(report, "RESERVED", "A4 and A5 must be zero")
            if sum(bits[5:12]) % 2:
                _bad(report, "ADDRESS", "odd address parity")
        if opcode != READ:
            data = _read_word(bits[-45:], report)
            if opcode == DISABLE and data != 0xffffffff:
                _bad(report, "DISABLE", "expected all ones")
        return Command(opcode, address, data)

    async def receive(self, timeout_ns=None):
        report = Report()
        cmd = await self._frame(report, timeout_ns)
        if report.violations:
            raise FrameError(report)
        return cmd


class Tag(Receiver):
    """Script the reply to one command at a time. No EEPROM or access policy."""

    def __init__(self, wire, reply, cfg=Config(), timebase=None):
        super().__init__(wire, cfg)
        self.reply, self.time = reply, timebase or Timebase()

    async def send_bits(self, bits):
        half = self.cfg.rf * self.cfg.divider / 2
        level = 0
        for bit in bits:
            level = bit if self.cfg.encoding == "manchester" else 1 - level
            self.reply.drive(level)
            await self.time.wait(half)
            if self.cfg.encoding == "manchester" or not bit:
                level ^= 1
            self.reply.drive(level)
            await self.time.wait(half)
        self.reply.drive(0)

    async def answer(self, reply, timeout_ns=None, pause_ns=None):
        cmd = await self.receive(timeout_ns)
        if reply is None:
            if cmd.opcode == DISABLE:
                return cmd
            raise ValueError("only Disable can succeed silently")
        if (reply.data is not None) != (reply.ok and cmd.opcode == READ) or (cmd.opcode == DISABLE and reply.ok):
            raise ValueError("reply does not match command")
        # DS Table 4 typical times at 125 kHz and Fig.12, not hard limits.
        if pause_ns is None:
            pause_ns = 586_000
            if cmd.opcode in (WRITE, PROTECT):
                pause_ns = 1_480_000
                if reply.ok:
                    pause_ns += 9_340_000 if cmd.opcode == WRITE else 12_160_000
        if self.cfg.carrier and cmd.opcode == READ and cmd.address.bit_count() % 2:
            # Deciding the last one used 45 clocks instead of 32.
            pause_ns = max(0, pause_ns - 13 * self.cfg.rf)
        await self.time.wait(pause_ns)
        await self.send_bits(reply.bits())
        return cmd


async def _reply(wire, cfg, cmd, report, timeout_ns):
    if not await wire.wait_level(1, timeout_ns):
        if cmd.opcode != DISABLE:
            _bad(report, "REPLY", "no response before timeout")
        return None

    # Both preambles start with zero. The first rising edge is at the
    # midpoint for Manchester, at the beginning for bi-phase.
    man = cfg.encoding == "manchester"
    half = cfg.divider * cfg.rf / 2
    halves = [0, 1] if man else [1]
    boundary = _now()
    count = 8
    bits = []
    while len(bits) < count:
        while len(halves) < 2 * (len(bits) + 1):
            boundary += half
            # Inspect the entire window around the next half-bit boundary.
            edges = 0
            while (left := boundary + half / 2 - _now()) > 0.001:
                timer = delay(left)
                if await First(wire.change(), timer) is timer:
                    break
                error = (_now() - boundary) / cfg.rf
                edges += 1
                if abs(error) > cfg.tolerance + 1e-6 or edges > 1:
                    _bad(report, "EDGE", f"edge offset {error:.3f} clocks at half {len(halves)}")
                else:
                    boundary = _now()
            halves.append(wire.read())
        a, b = halves[-2:]
        if (man and a == b) or (not man and bits and a == halves[-3]):
            _bad(report, "CODE", f"missing {cfg.encoding} transition at bit {len(bits)}")
        bits.append(a if man else int(a == b))
        if len(bits) == 8:
            if bits == ERR:
                return Reply(False)
            if bits != OK or cmd.opcode == DISABLE:
                _bad(report, "PREAMBLE", f"unexpected reply {bits}")
                return None
            if cmd.opcode == READ:
                count += 45
    return Reply(True, _read_word(bits[8:], report) if count > 8 else None)


class Reader(Transmitter):
    def __init__(self, wire, reply, cfg=Config(), timebase=None):
        super().__init__(wire, cfg, timebase)
        self.reply = reply

    async def exchange(self, command, timeout_ns=20_000_000):
        await self.send(command)
        report = Report()
        response = _reply(self.reply, self.cfg, command, report, timeout_ns)
        if self.cfg.carrier:
            task = cocotb.start_soon(response)
            try:
                while not task.done():
                    await self.field(True, 1)
                result = await task
            finally:
                task.cancel()
        else:
            result = await response
        # The last sample was at three quarters of a bit.
        if result is not None:
            await self.field(True, self.cfg.divider // 4 + 1)
        if report.violations:
            raise FrameError(report)
        return result


class Checker:
    """Listen only. Omit reply to monitor just the sigrok direction."""

    def __init__(self, wire, report, cfg=Config(), reply=None, timeout_ns=20_000_000):
        self.rx = Receiver(wire, cfg)
        self.report, self.reply, self.timeout_ns = report, reply, timeout_ns
        self.commands, self.replies = [], []

    async def run(self):
        while True:
            before = len(self.report.violations)
            cmd = await self.rx._frame(self.report)
            if len(self.report.violations) != before:
                continue
            self.commands.append(cmd)
            if self.reply is not None:
                result = await _reply(self.reply, self.rx.cfg, cmd, self.report, self.timeout_ns)
                if len(self.report.violations) == before:
                    self.replies.append(result)
