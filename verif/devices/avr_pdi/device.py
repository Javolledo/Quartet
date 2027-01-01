"""XMEGA AU synchronous two-wire PDI. Pins are PDI_CLK, PDI_DATA. Times in ns."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, with_timeout

from common import Timebase, delay

GUARD = (128, 64, 32, 16, 8, 4, 2, 2)
NVM_KEY = bytes.fromhex("ff 88 d8 cd 45 ab 89 12")  # AU 32.5.3, little endian
LDS, LD, STS, ST, LDCS, REPEAT, STCS, KEY = range(8)


def frame(byte):
    """AU figure 32-4, in wire order."""
    if byte not in range(256):
        raise ValueError(byte)
    return [0, *((byte >> i) & 1 for i in range(8)), byte.bit_count() & 1, 1, 1]


@dataclass(frozen=True)
class Character:
    data: int | None  # None for BREAK
    idle: int
    errors: tuple = ()


class _Framer:
    def __init__(self):
        self.bits = []
        self.idle = self.zeros = 0

    def sample(self, bit):
        # Detect BREAK even if the previous frame was interrupted.
        self.zeros = 0 if bit else self.zeros + 1
        if self.zeros >= 12:
            self.bits.clear()
            self.idle = 0
            return Character(None, 0) if self.zeros == 12 else None
        if not self.bits and bit:
            self.idle += 1
            return None
        self.bits.append(bit)
        if len(self.bits) < 12:
            return None
        bits, idle = self.bits, self.idle
        self.bits, self.idle = [], 0
        data = sum(b << i for i, b in enumerate(bits[1:9]))
        errors = []
        if sum(bits[1:10]) & 1:
            errors.append("PARITY")
        if bits[10:] != [1, 1]:
            errors.append("STOP")
        return Character(data, idle, tuple(errors))


class Receiver:
    """Passive byte listener. Reject damaged characters and skip BREAKs."""

    def __init__(self, pins):
        self.clk, self.data = pins
        self.framer = _Framer()

    async def receive_frame(self):
        while True:
            await self.clk.rising()
            char = self.framer.sample(self.data.read())
            if char is not None:
                return char

    async def _receive(self, count):
        result = bytearray()
        while len(result) < count:
            char = await self.receive_frame()
            if char.errors:
                raise ValueError(char.errors)
            if char.data is not None:
                result.append(char.data)
        return bytes(result)

    async def receive(self, count=1, timeout_ns=None):
        if timeout_ns is None:
            return await self._receive(count)
        return await with_timeout(self._receive(count), timeout_ns, "ns")


class Transmitter:
    """Programmer-side raw clock and data source. None releases DATA for one bit."""

    def __init__(self, pins, time=None, hz=1_000_000):
        self.clk, self.data = pins
        self.time = time or Timebase()
        self.half = 5e8 / hz
        self.clk.drive(1)
        self.data.drive(1)

    async def cycle(self, bit):
        self.clk.drive(0)
        if bit is None:
            self.data.release()
        else:
            self.data.drive(bit)
        await self.time.wait(self.half)
        sample = self.data.read()
        self.clk.drive(1)
        await self.time.wait(self.half)
        return sample

    async def bits(self, values):
        for bit in values:
            await self.cycle(bit)

    async def send(self, values):
        for byte in values:
            await self.bits(frame(byte))

    async def enable(self, lead_ns=2000):
        self.data.drive(1)
        await self.time.wait(lead_ns)
        await self.bits([1] * 16)

    async def send_break(self, length=12):
        await self.bits([0] * length + [1])


class Programmer(Transmitter):
    async def transfer(self, request, read=0, timeout_cycles=256):
        """Send opcode and operands. Continue clocking through the reply and one return idle."""
        await self.send(request)
        result = bytearray()
        framer = _Framer()
        for _ in range(read):
            for _ in range(timeout_cycles):
                char = framer.sample(await self.cycle(None))
                if char is not None:
                    if char.errors or char.data is None:
                        raise ValueError(char)
                    result.append(char.data)
                    break
            else:
                raise TimeoutError("no complete PDI reply byte")
        if read:
            await self.cycle(None)
        return bytes(result)


def widths(op):
    """AU figure 32-14. Number of programmer operands and target bytes per execution."""
    cmd, mode, size = op >> 5, (op >> 2) & 3, (op & 3) + 1
    if (op & 0x10 or cmd in (LD, ST) and mode == 3 or cmd in (LDCS, STCS) and (op & 15) > 2
            or cmd == REPEAT and mode or cmd == KEY and op != 0xe0):
        raise ValueError("OPCODE")
    addr = mode + 1
    return ((addr, size), (0, size), (addr + size, 0), (size, 0),
            (0, 1), (size, 0), (1, 0), (8, 0))[cmd]


class _Instructions:
    """Consume only programmer bytes. Process repetitions one at a time, even for a 32-bit count."""

    def __init__(self):
        self.op = None
        self.args = bytearray()
        self.repeat = self.remaining = 0
        self.writes = self.reads = 0

    def put(self, value):
        if self.op is None:
            self.writes, self.reads = widths(value)
            if value >> 5 == REPEAT and self.repeat:
                raise ValueError("REPEAT")
            self.op = value
            self.remaining = 1 if value >> 5 == KEY else self.repeat + 1
            self.repeat = 0
        else:
            self.args.append(value)

    @property
    def ready(self):
        return self.op is not None and len(self.args) == self.writes

    def take(self):
        op, args = self.op, bytes(self.args)
        if op >> 5 == REPEAT:
            self.repeat = int.from_bytes(args, "little")
        self.args.clear()
        self.remaining -= 1
        if not self.remaining:
            self.op = None
        return op, args


class Target:
    """PDI responder with control registers and a sparse byte store in place of NVM."""

    def __init__(self, pins, memory=None, enable=False):
        self.clk, self.data = pins
        self.data.release()
        self.memory = {} if memory is None else memory
        self.cs = [0, 0, 0]
        self.pointer = 0
        self.transactions = []
        self.preamble = 16 if enable else 0

    def _address(self, raw):
        # 32.6.2: a partial update leaves the high bytes alone.
        mask = (1 << (8 * len(raw))) - 1
        self.pointer = (self.pointer & ~mask) | int.from_bytes(raw, "little")

    def _execute(self, op, args):
        cmd, mode, size = op >> 5, (op >> 2) & 3, (op & 3) + 1
        reg = op & 15
        if cmd == LDCS:
            return bytes([self.cs[reg]])
        if cmd == STCS:
            if reg == 0:
                self.cs[0] &= ~(args[0] & 2)
            elif reg == 1:
                self.cs[1] = int(args[0] == 0x59)
            else:
                self.cs[2] = args[0] & 7
        elif cmd == KEY:
            if args == NVM_KEY:
                self.cs[0] = 2
        elif cmd in (LD, ST) and mode == 2:
            if cmd == LD:
                return self.pointer.to_bytes(4, "little")[:size]
            self._address(args)
        elif cmd != REPEAT:
            if cmd in (LDS, STS):
                self._address(args[:mode + 1])
            addresses = [(self.pointer + i) & 0xffffffff for i in range(size)]
            if cmd in (LD, ST) and mode == 1:
                self.pointer = (self.pointer + size) & 0xffffffff
            if cmd in (LD, LDS):
                return bytes(self.memory.get(a, 0xff) for a in addresses)
            self.memory.update(zip(addresses, args[-size:]))
        return b""

    async def run(self):
        stream, framer = _Instructions(), _Framer()
        error = False
        while True:
            await self.clk.falling()
            self.data.release()
            await self.clk.rising()
            bit = self.data.read()
            if self.preamble:
                self.preamble = self.preamble - 1 if bit else 16
                continue
            char = framer.sample(bit)
            if char is None:
                continue
            if char.data is None:
                stream, error = _Instructions(), False
                continue
            if error or char.errors:
                error = True
                continue
            try:
                stream.put(char.data)
            except ValueError:
                error = True
                continue
            first = True
            while stream.ready:
                op, args = stream.take()
                reply = self._execute(op, args)
                if reply and first:
                    for _ in range(GUARD[self.cs[2]]):
                        await self.clk.falling()
                        await self.clk.rising()
                for byte in reply:
                    for bit in frame(byte):
                        await self.clk.falling()
                        self.data.drive(bit)
                        await self.clk.rising()
                self.transactions.append((op, args, reply))
                first = False


# Each diagnostic carries its source, including the distinction between a test profile and a limit.
SOURCE = {
    "LEAD": "AU 32.3.1, DS40002058A table 37-18",
    "LATE": "AU 32.3.1",
    "ENABLE": "AU 32.3.1",
    "SLOW": "AU 32.3.2 (approximate)",
    "FAST": "DS40002058A fig. 38-82 (test profile)",
    "EDGE": "AU 32.3.4",
    "PARITY": "AU 32.3.3, 32.3.6",
    "STOP": "AU 32.3.3, 32.3.6",
    "GUARD": "AU 32.3.7, table 32-1",
    "RETURN": "AU 32.3.7",
    "TURN": "AU 32.3.8",
    "OPCODE": "AU fig. 32-14",
    "REPEAT": "AU 32.5.6.8",
    "REG": "AU 32.7.1-3",
    "SHORT": "AU 32.3.3, 32.5.6, 32.6.4",
}


class Checker:
    """Listen only. With commands=False any byte stream is legal. Call finish at capture end."""

    def __init__(self, pins, report, commands=True, enable=False, enables=None, max_hz=25_000_000):
        self.clk, self.data = pins
        self.report, self.commands, self.enables = report, commands, enables
        self.max_hz = max_hz
        self.preamble = 16 if enable else 0
        self.framer = _Framer()
        self.transactions = []
        self.bytes = bytearray()
        self.breaks = 0
        self.guard = GUARD[0]
        self._reset()

    def _reset(self):
        self.stream = _Instructions()
        self.answer = bytearray()
        self.previous = None
        self.error = False

    def _bad(self, rule, detail):
        self.report.add(rule, f"{SOURCE[rule]}: {detail}")

    def _character(self, char):
        if char.data is None:
            self.breaks += 1
            self._reset()
            return
        if char.errors:
            for rule in char.errors:
                self._bad(rule, f"invalid {rule.lower()} for {char.data:02x}")
            self.error = True
            return
        self.bytes.append(char.data)
        if not self.commands or self.error:
            return

        stream = self.stream
        target = stream.ready
        if target and self.previous is False and char.idle < self.guard:
            self._bad("GUARD", f"{char.idle} idle bits before reply, need {self.guard}")
        if not target and self.previous is True and not char.idle:
            self._bad("RETURN", "need one idle bit before programmer resumes")
        self.previous = target
        if target:
            self.answer.append(char.data)
        else:
            try:
                stream.put(char.data)
            except ValueError as exc:
                self._bad(str(exc), f"invalid instruction {char.data:02x}")
                self.error = True
                return
        if stream.ready and len(self.answer) == stream.reads:
            op, args = stream.take()
            if op >> 5 in (STCS, LDCS):
                reg = op & 15
                value = (args or self.answer)[0]
                mask = (2, 1 if op >> 5 == LDCS else 255, 7)[reg]
                if value & ~mask:
                    self._bad("REG", f"reserved bits set in register {reg}: {value:02x}")
                if op == 0xc2:
                    self.guard = GUARD[value & 7]
            self.transactions.append((op, args, bytes(self.answer)))
            self.answer.clear()

    def _sample(self, bit):
        if self.preamble:
            if not bit:
                self._bad("ENABLE", f"low with {self.preamble} enable cycles left")
                self.preamble = 16
            else:
                self.preamble -= 1
            return
        if self.enables:
            host, device = self.enables()
            if host and device:
                self._bad("TURN", "both drivers active")
            elif self.commands and not self.error and (self.framer.bits or not bit):
                if (host and self.stream.ready) or (device and not self.stream.ready):
                    self._bad("TURN", "unexpected DATA driver")
        char = self.framer.sample(bit)
        if char is not None:
            self._character(char)

    async def run(self):
        clk, data = self.clk.read(), self.data.read()
        high_since = get_sim_time("ps") if data else None
        fall = None
        changed = False
        while True:
            await First(self.clk.change(), self.data.change())
            now = get_sim_time("ps")
            await delay(0.001)                  # both wires may change in the same instant, one event after the other
            level, bit = self.clk.read(), self.data.read()
            if clk and not level:
                changed = False
            if bit != data:
                if fall is not None and level:
                    self._bad("EDGE", "DATA changed during CLK high or at sample")
                elif not level and changed:
                    self._bad("EDGE", "multiple DATA changes after one falling edge")
                changed = True
                high_since = now if bit else None
                data = bit
            if level == clk:
                continue
            clk = level
            if clk:
                self._sample(bit)
            else:
                if fall is None and self.preamble:
                    lead = 0 if high_since is None else (now - high_since) / 1000
                    if lead <= 1000:
                        self._bad("LEAD", f"DATA high {lead} ns, need >1000 ns")
                    if lead > 101000:
                        self._bad("LATE", f"first clock after {lead} ns, limit 101000 ns")
                if fall is not None:
                    period = now - fall
                    if period > 100_000_000:
                        self._bad("SLOW", f"clock period {period / 1000} ns exceeds 100 us")
                    if self.max_hz and period * self.max_hz < 1e12:
                        self._bad("FAST", f"{period / 1000} ns period too short for {self.max_hz} Hz profile")
                fall = now

    def finish(self):
        if self.preamble:
            self._bad("ENABLE", f"missing {self.preamble} enable clocks")
        elif self.framer.bits or (not self.error and (self.stream.op is not None or self.stream.repeat)):
            self._bad("SHORT", "capture ended inside a character or instruction")
