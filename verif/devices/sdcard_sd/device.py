"""Native SD, CMD and CLK only. SD Physical Layer, Part 1. See README for editions."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, with_timeout

from common import Timebase


def crc7(data):
    """§4.5, x^7 + x^3 + 1, MSB first. No start value or final XOR."""
    crc = 0
    for byte in data:
        for shift in range(7, -1, -1):
            feedback = (crc >> 6) ^ (byte >> shift)
            crc = (crc << 1) & 127
            if feedback & 1:
                crc ^= 9
    return crc


def reply_type(index, arg=None):
    """§4.7.4, one selected card with a nonzero RCA. Index 41 means ACMD41."""
    if index in (0, 4, 15):
        return None
    if arg is not None:
        if index == 7 and not arg >> 16:
            return None
        if index == 8 and arg >> 8 & 15 != 1:  # §4.2.2, 3.3 V card
            return None
    if index in (2, 9, 10):
        return "R2"
    if index in (7, 12, 28, 29, 38):
        return "R1b"
    return {3: "R6", 8: "R7", 41: "R3"}.get(index, "R1")


def _encode(kind, index, value):
    if not 0 <= index < 64:
        raise ValueError(index)
    if kind == "R2":
        body = value.to_bytes(15, "big")
        return b"\x3f" + body + bytes([crc7(body) << 1 | 1])
    if kind == "R3":
        return b"\x3f" + value.to_bytes(4, "big") + b"\xff"
    body = bytes([index | (64 if kind == "CMD" else 0)]) + value.to_bytes(4, "big")
    return body + bytes([crc7(body) << 1 | 1])


def command(index, arg=0):
    return _encode("CMD", index, arg)


def response(index, value):
    """For R2 supply the top 120 register bits, without CRC or end bit."""
    kind = reply_type(index)
    if kind is None:
        raise ValueError(f"CMD{index} has no response")
    return _encode(kind, index, value)


def fields(frame):
    return frame[0] & 63, int.from_bytes(frame[1:-1], "big")


def _errors(frame, kind, index=None, arg=None):
    """Start is the first low sample after idle. The caller collects the fixed length."""
    if (frame[0] >> 6) != int(kind == "CMD"):
        yield "DIR", "wrong transmission bit"
    if not frame[-1] & 1:
        yield "END", "low end bit"
    if kind == "R3":
        if frame[-1] >> 1 != 127:
            yield "R3", "expected seven ones in place of CRC"
    elif frame[-1] >> 1 != crc7(frame[1:-1] if kind == "R2" else frame[:-1]):
        yield "CRC", f"bad {kind} CRC7"
    code, value = fields(frame)
    if kind == "CMD":
        if code == 8 and (value >> 12 or (value >> 8).bit_count() != 1):
            yield "VHS", f"invalid CMD8 argument {value:#x}"
        if code == 41 and value & 0xae0000ff:
            yield "OCR", f"reserved ACMD41 bits in {value:#x}"
    else:
        expected = 63 if kind in ("R2", "R3") else index
        if code != expected:
            yield "INDEX", f"{kind} index {code}, expected {expected}"
        if kind == "R7" and value != (arg & 0xfff):
            yield "ECHO", f"R7 {value:#x} does not echo CMD8 {arg:#x}"
        if kind == "R3" and value & 0x1e0000ff:
            yield "OCR", f"reserved R3 bits in {value:#x}"


def _bits(data):
    for byte in data:
        for i in range(7, -1, -1):
            yield byte >> i & 1


class Transmitter:
    """Host clock source. Launch on falling edges, sample on rising edges."""

    def __init__(self, clk, cmd, hz=400_000, ppm=0, jitter_ns=0, seed=1):
        self.clk, self.cmd = clk, cmd
        self.time = Timebase(ppm, jitter_ns, seed)
        self.half = 5e8 / hz
        clk.drive(0)
        cmd.release()

    async def tick(self):
        await self.time.wait(self.half)
        self.clk.drive(1)
        bit = self.cmd.read()
        await self.time.wait(self.half)
        self.clk.drive(0)
        return bit

    async def idle(self, cycles=8):
        self.cmd.release()
        for _ in range(cycles):
            await self.tick()

    async def send(self, data):
        """Raw bytes, including framing. Does not add idle clocks."""
        try:
            for bit in _bits(data):
                self.cmd.drive(bit)
                await self.tick()
        finally:
            self.cmd.release()


class Receiver:
    """A passive sampler, also used by the card. Returns exact wire bytes."""

    def __init__(self, clk, cmd):
        self.clk, self.cmd = clk, cmd

    async def _read(self, size):
        while True:
            await self.clk.rising()
            if not self.cmd.read():
                break
        value = 0
        for _ in range(size * 8 - 1):
            await self.clk.rising()
            value = (value << 1) | self.cmd.read()
        return value.to_bytes(size, "big")

    async def receive(self, size=6, timeout_ns=None):
        if size not in (6, 17):
            raise ValueError(size)
        read = self._read(size)
        return await read if timeout_ns is None else await with_timeout(read, timeout_ns, "ns")


class Host(Transmitter):
    async def command(self, index, arg=0):
        """Return response payload or None for a silent command. Clock eight trailing bits."""
        await self.send(command(index, arg))
        kind = reply_type(index, arg)
        if kind is None:
            await self.idle()
            return None
        for gap in range(65):
            if not await self.tick():
                break
        else:
            raise TimeoutError(f"no reply to CMD{index}")
        size = 17 if kind == "R2" else 6
        value = 0
        for _ in range(size * 8 - 1):
            value = (value << 1) | await self.tick()
        await self.idle()
        frame = value.to_bytes(size, "big")
        errors = list(_errors(frame, kind, index, arg))
        if errors:
            raise ValueError(errors)
        return fields(frame)[1]


class SDHC:
    """Small 3.3 V card for identification, selection and status. §4.2, §4.8, §4.10.1."""

    def __init__(self, rca=1, cid=0x035344544553543110123456780181, csd=0x400e00325b5900001fff7f800a4000):
        self.rca, self.cid, self.csd = rca, cid, csd
        self.state = 0
        self.app = self.v2 = False

    def __call__(self, index, arg):
        app, self.app = self.app, False
        state = self.state
        status = (state << 9) | 0x100
        addressed = arg >> 16 == self.rca
        if index == 0:
            self.state, self.v2 = 0, False
        elif index == 8 and state == 0 and arg >> 8 == 1:
            self.v2 = True
            return arg
        elif index == 55 and ((state == 0 and not arg >> 16) or (state in (3, 4) and addressed)):
            self.app = True
            return status | 0x20
        elif index == 41 and app and state == 0:
            if self.v2 and arg & (1 << 30) and arg & 0xff8000:
                self.state = 1
                return 0xc0ff8000
            return 0x00ff8000
        elif index == 2 and state == 1:
            self.state = 2
            return self.cid
        elif index == 3 and state in (2, 3):
            self.state = 3
            return (self.rca << 16) | status
        elif index in (9, 10) and state == 3 and addressed:
            return self.csd if index == 9 else self.cid
        elif index == 7 and state == 3 and addressed:
            self.state = 4
            return status
        elif index == 7 and state == 4 and not addressed:
            self.state = 3
        elif app and state == 4 and index in (6, 13, 51):
            return status | 0x20
        elif index == 13 and state in (3, 4) and addressed:
            return status
        elif index in (6, 16) and state == 4:
            return status
        return None


class Card(Receiver):
    """Reply on CMD using the host clock. Start run() before the first command."""

    def __init__(self, clk, cmd, reply=None, gap=5, delay_ns=8, jitter_ns=0, seed=1, mode="default"):
        super().__init__(clk, cmd)
        self.launch = clk.rising if mode == "high" else clk.falling         # v1.10 figures 41 and 42
        self.reply = SDHC() if reply is None else reply
        self.gap, self.delay_ns = gap, delay_ns
        self.time = Timebase(jitter_ns=jitter_ns, seed=seed)
        self.commands, self.rejected = [], []

    async def send(self, frame, gap):
        """Enter on the rising edge of command end. Two released cycles, then driven ones."""
        try:
            if self.launch == self.clk.falling:
                await self.launch()
            for i in range(gap):
                if i == 2:
                    await self.time.wait(self.delay_ns)
                    self.cmd.drive(1)
                await self.launch()
            for bit in _bits(frame):
                await self.time.wait(self.delay_ns)
                self.cmd.drive(bit)
                await self.launch()
            await self.time.wait(self.delay_ns)
        finally:
            self.cmd.release()

    async def run(self):
        self.cmd.release()
        while True:
            frame = await self.receive()
            if any(_errors(frame, "CMD")):
                self.rejected.append(frame)
                continue
            index, arg = fields(frame)
            self.commands.append((index, arg))
            value = self.reply(index, arg)
            if value is not None:
                await self.send(response(index, value), 5 if index in (2, 41) else self.gap)


@dataclass(frozen=True)
class Timing:
    period: float
    pulse: float
    setup: float
    hold: float
    earliest: float
    latest: float


# Part 1 v1.10 tables 55–56, v6.00 figures 6-10 to 6-13. One card, ns.
TIMING = {
    "ident": Timing(2500, 10, 5, 5, 0, 50),
    "default": Timing(40, 10, 5, 5, 0, 14),
    "high": Timing(20, 7, 6, 2, 2.5, 14),
}

SOURCE = {
    "POWER": "6.4.1.1", "TAIL": "4.4", "CRC": "4.5",
    "DIR": "4.7.2, 4.9", "END": "4.7.2, 4.9", "LENGTH": "4.7.2, 4.9",
    "INDEX": "4.9.1–6", "ECHO": "4.9.6", "R3": "4.9.4",
    "WIDTH": "4.7.4", "ACK": "4.3.9.1",
    "VHS": "4.2.2, 4.7.4", "APP": "4.3.9.1", "OCR": "4.2.3 figs 4-3, 4-4",
}


class Checker:
    """Listen only. Call finish() once at the end of the capture, after the last clock."""

    def __init__(self, clk, cmd, report, mode="default", power_up=False, commands_only=False, driven=None):
        self.clk, self.cmd, self.report = clk, cmd, report
        self.mode, self.power_up, self.commands_only = mode, power_up, commands_only
        self.driven = driven
        self.frames = []
        self.pending = None
        self.app = self.expect_app = False
        self.gap = self.count = self.word = 0

    def _bad(self, rule, detail):
        if rule in SOURCE:
            ref = "v6.00 §" + SOURCE[rule]
        elif rule in ("NCR", "NID", "NRC", "NCC", "TURN"):
            ref = "v1.10 §4.12.1, §4.12.4 table 28"
        else:
            ref = "v1.10 §6.9 table 56" if self.mode == "high" else "v1.10 §6.8 table 55"
        self.report.add(rule, f"{ref}: {detail}")

    def _min(self, rule, ps, ns):
        if ps < ns * 1000:
            self._bad(rule, f"{ps / 1000:g} ns < {ns:g} ns")

    def _start(self):
        if self.pending:
            index, _ = self.pending
            if index in (2, 41):
                if self.gap != 5:
                    self._bad("NID", f"{self.gap} idle clocks, need 5")
            elif self.gap < 2:
                self._bad("NCR", f"{self.gap} idle clocks, need 2–64")
        elif not self.frames:
            if self.power_up and self.gap < 74:
                self._bad("POWER", f"{self.gap} high clocks before first command, need 74")
        elif self.gap < 8:
            rule = "NCC" if self.frames[-1][0] == "CMD" else "NRC"
            self._bad(rule, f"{self.gap} idle clocks, need at least 8")
        self.gap = 0

    def _sample(self, bit):
        if not self.count:
            if bit:
                self.gap += 1
                if self.pending and self.gap <= 2 and self.driven and self.driven():
                    self._bad("TURN", f"CMD driven on turnaround clock {self.gap}")
                if self.pending and self.gap == 65:
                    self._missing()
                return
            self._start()
        self.word = self.word << 1 | bit
        self.count += 1
        kind = reply_type(*self.pending) if self.pending else "CMD"
        size = 17 if kind == "R2" else 6
        if self.count != 8 * size:
            return

        frame = self.word.to_bytes(size, "big")
        self.frames.append((kind, frame))
        self.word = self.count = 0
        errors = list(_errors(frame, kind, *(self.pending or ())))
        for rule, detail in errors:
            self._bad(rule, detail)
        self.pending = None
        if kind == "CMD":
            index, arg = fields(frame)
            if index in (41, 51) and not self.app:
                self._bad("APP", f"ACMD{index} without CMD55")
            if self.app and index == 6 and arg & 1:
                self._bad("WIDTH", f"ACMD6 width code {arg & 3}, expected 0 or 2")
            self.expect_app = index == 55 or (self.app and index in (6, 13, 51))
            self.app = index == 55 and not errors
            if not errors and not self.commands_only and reply_type(index, arg):
                self.pending = (index, arg)
        elif kind == "R1" and self.expect_app:
            _, status = fields(frame)
            if not status & ((1 << 22) | (1 << 5)):
                self._bad("ACK", "APP_CMD clear on accepted application command")

    def _missing(self):
        index, _ = self.pending
        rule = "NID" if index in (2, 41) else "NCR"
        self._bad(rule, f"no reply to CMD{index} after {self.gap} idle clocks")
        self.pending = None

    def finish(self):
        if self.count:
            self._bad("LENGTH", f"capture ended {self.count} bits into token")
        elif self.pending:
            self._missing()
        elif self.frames and self.gap < 8:
            self._bad("TAIL", f"clock stopped after {self.gap} trailing clocks, need 8")

    async def run(self):
        level, bit = self.clk.read(), self.cmd.read()
        last_edge = rise = launch = changed = host_sample = None
        while True:
            await First(self.clk.change(), self.cmd.change())
            now = get_sim_time("ps")
            clk, cmd = self.clk.read(), self.cmd.read()
            timing = TIMING[self.mode]
            if cmd != bit:
                changed = now
                if host_sample is not None:
                    self._min("HOLD", now - host_sample, timing.hold)
                if self.pending and launch is not None:
                    elapsed = now - launch
                    self._min("OUT-H", elapsed, timing.earliest)
                    if elapsed > timing.latest * 1000:
                        self._bad("OUT-V", f"card changed at {elapsed / 1000:g} ns, max {timing.latest:g} ns")
            if clk != level:
                if last_edge is not None:
                    self._min("LOW" if clk else "HIGH", now - last_edge, timing.pulse)
                last_edge = now
                if clk == (self.mode == "high"):        # v1.10 figures 41 and 42: default falls, high speed rises
                    launch = now
                if clk:
                    if rise is not None:
                        self._min("PERIOD", now - rise, timing.period)
                    rise = now
                    if not self.pending and (self.count or not cmd):
                        if changed is not None:
                            self._min("SETUP", now - changed, timing.setup)
                        host_sample = now
                    self._sample(cmd)
            level, bit = clk, cmd
