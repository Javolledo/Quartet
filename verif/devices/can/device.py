"""Classical CAN on one dominant-low resolved pin. No CAN FD."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer


def duration(time, ns):
    """Timebase.wait in integer ps to avoid binary float rejection by Timer."""
    error = time.random.uniform(-time.jitter_ns, time.jitter_ns)
    delay = ns * time.scale + error - time.error_ns
    time.error_ns = error
    return max(1, round(delay * 1000))


def bits(n, width):
    return [(n >> i) & 1 for i in reversed(range(width))]


def number(seq):
    n = 0
    for bit in seq:
        n = n * 2 + bit
    return n


def crc15(seq):
    reg = 0
    for bit in seq:
        feedback = bit ^ (reg >> 14)
        reg = (reg << 1) & 0x7fff
        if feedback:
            reg ^= 0x4599
    return reg


@dataclass(frozen=True)
class Frame:
    identifier: int
    data: bytes = b""
    extended: bool = False
    remote: bool = False
    dlc: int | None = None

    def __post_init__(self):
        if self.dlc is None:
            object.__setattr__(self, 'dlc', len(self.data))
        if not (0 <= self.identifier < (1 << (29 if self.extended else 11))
                and 0 <= self.dlc <= 8 and len(self.data) == (0 if self.remote else self.dlc)):
            raise ValueError(self)


def encode(frame, fault=None):
    """Return stuffed wire bits and the last arbitration bit's physical index."""
    f = frame
    if f.extended:
        raw = [0] + bits(f.identifier >> 18, 11) + [1, 1] + bits(f.identifier, 18)
        raw += [int(f.remote), 0, 0]
        arb = 32
    else:
        raw = [0] + bits(f.identifier, 11) + [int(f.remote), 0, 0]
        arb = 13
    raw += bits(f.dlc, 4)
    for byte in f.data:
        raw += bits(byte, 8)
    raw += bits(crc15(raw) ^ int(fault == "CRC"), 15)
    wire, stuff = [], []
    for i, bit in enumerate(raw):
        wire.append(bit)
        if i == arb:
            last = len(wire) - 1
        if wire[-5:] == [bit] * 5:
            stuff.append(len(wire))
            wire.append(1 - bit)
    if fault == "STUFF":
        wire[stuff[0]] ^= 1
    # CRC delimiter, ACK slot, ACK delimiter, EOF
    wire += [1] * 10
    if fault in ("CRCDEL", "ACKDEL", "EOF"):
        wire[{"CRCDEL": -10, "ACKDEL": -8, "EOF": -6}[fault]] = 0
    return wire, last


class Decoder:
    """Streaming destuffer. CRC includes the final logical bit, never a stuff bit."""
    def __init__(self):
        self.raw = []
        self.last = self.length = None
        self.repeat = 0
        self.stage = "body"
        self.crc_bad = False
        self.eof = 0

    def feed(self, b):
        if self.stage == "body":
            stuffed = self.repeat == 5
            if stuffed and b == self.last:
                return "STUFF"
            self.repeat = self.repeat + 1 if b == self.last else 1
            self.last = b
            a = self.raw
            if not stuffed:
                a.append(b)
            if len(a) < 14:
                return
            ext = bool(a[13])
            start = 39 if ext else 19
            if len(a) == start:
                self.dlc = min(8, number(a[start-4:start]))
                self.rtr = bool(a[32 if ext else 12])
                self.length = start + (0 if self.rtr else self.dlc * 8) + 15
            if len(a) == self.length and self.repeat != 5:
                self.crc_bad = crc15(a) != 0
                ident = number(a[1:12])
                if ext:
                    ident = ident << 18 | number(a[14:32])
                data = bytes(number(a[i:i+8]) for i in range(start, len(a)-15, 8))
                self.frame = Frame(ident, data, ext, self.rtr, self.dlc)
                self.stage = "crc_del"
        elif self.stage == "crc_del":
            self.stage = "ack"
            if not b:
                return "CRCDEL"
        elif self.stage == "ack":
            self.stage = "ack_del"
            if b and not self.crc_bad:
                return "ACK"
        elif self.stage == "ack_del":
            self.stage = "eof"
            if self.crc_bad:
                return "CRC"
            if not b:
                return "ACKDEL"
        elif self.stage == "eof":
            self.eof += 1
            if self.eof == 7:
                self.stage = "done"
            elif not b:
                return "EOF"


@dataclass(frozen=True)
class Timing:
    rate: int = 500000
    prop: int = 7
    ph1: int = 4
    ph2: int = 4
    sjw: int = 2

    def __post_init__(self):
        if not (0 < self.rate <= 1000000 and 1 <= self.prop <= 8 and
                1 <= self.ph1 <= 8 and 2 <= self.ph2 <= 8 and
                1 <= self.sjw <= min(4, self.ph1, self.ph2) and 8 <= self.n <= 25):
            raise ValueError(self)

    @property
    def n(self):
        return 1 + self.prop + self.ph1 + self.ph2

    @property
    def tq(self):
        return 1e9 / self.rate / self.n

    @property
    def ppm(self):
        return 1e6 * min(self.sjw / (20 * self.n),
                         min(self.ph1, self.ph2) / (2 * (13 * self.n - self.ph2)))


def now():
    return get_sim_time("ps") / 1000


class Clock:
    """One local bit timer. Only falling edges with a prior recessive sample qualify."""
    def __init__(self, bus, time, timing):
        self.bus, self.time, self.t = bus, time, timing
        self.corrections = []
        self.prev = 1
        self.edge = None

    async def bit(self, drive=None, sof=False):
        bus, t = self.bus, self.t
        tq = t.tq * self.time.scale
        start = now()
        jump = t.sjw * tq
        if drive is not None:
            bus.open_drain(drive)
        # Split Phase_Seg1 and Phase_Seg2 at the sample point. If an edge
        # arrives early in Phase_Seg2 it belongs to the NEXT sync segment.
        leading = duration(self.time, (1 + t.prop + t.ph1) * t.tq)
        self.edge = start if sof else None
        if not sof and self.prev and drive != 0 and bus.read():
            falling = bus.falling()
            deadline = start + leading / 1000
            if await First(Timer(leading, "ps"), falling) is falling:
                self.edge = now()
                delta = min(jump, now() - start)
                self.corrections.append(delta)
                await Timer(max(1, round((deadline + delta - now()) * 1000)), "ps")
        else:
            if not sof and self.prev and (drive == 0 or not bus.read()):
                self.edge = start
            await Timer(leading, "ps")
        b = self.prev = bus.read()
        tail = duration(self.time, t.ph2 * t.tq)
        if b and self.edge is None:
            falling = bus.falling()
            deadline = now() + tail / 1000
            if await First(Timer(tail, "ps"), falling) is falling:
                delta = min(jump, deadline - now())
                self.corrections.append(-delta)
                left = round((deadline - delta - now()) * 1000)
                if left > 0:
                    await Timer(left, "ps")
        else:
            await Timer(tail, "ps")
        return b


class Node:
    """A single bus attempt can start as TX and finish as RX after arbitration."""
    def __init__(self, bus, time, timing=Timing()):
        self.bus, self.clock = bus, Clock(bus, time, timing)
        self.tec = self.rec = self.lost = 0
        self.sent, self.received, self.errors, self.flags = [], [], [], []
        self.overloads = 0
        self.suspend = False
        self.ack = True
        self._sof_seen = False

    @property
    def state(self):
        if self.tec >= 256:
            return "bus-off"
        return "passive" if max(self.tec, self.rec) >= 128 else "active"

    async def recover(self, timeout_ns=None):
        self.bus.release()
        deadline = None if timeout_ns is None else now() + timeout_ns
        groups = run = 0
        while groups < 128:
            if deadline is not None and now() >= deadline:
                raise TimeoutError(f"CAN bus-off recovery timed out after {timeout_ns} ns")
            run = run + 1 if await self.clock.bit() else 0
            if run == 11:
                groups += 1
                run = 0
        self.tec = self.rec = 0
        self.suspend = False

    def penalize(self, tx, amount):
        if tx:
            self.tec += amount
        else:
            self.rec += amount

    async def flag(self, tx, error=None, exception=False):
        passive = error and self.state == "passive"
        self.flags.append(("passive" if passive else "active") if error else "overload")
        dominant = False
        if passive:
            # CAN 2.0B §3.2.3: passive error flag ends after 6 consecutive equal bits.
            run, prev = 0, None
            while run < 6:
                b = await self.clock.bit(1)
                dominant |= b == 0
                run = run + 1 if b == prev else 1
                prev = b
        else:
            for _ in range(6):
                b = await self.clock.bit(0)
                dominant |= b == 0
                if b:
                    self.penalize(tx, 8)
        if error and not (exception or (tx and passive and error == "ACK" and not dominant)):
            self.penalize(tx, 8 if tx else 1)
        extra = 0
        while not await self.clock.bit(1):
            extra += 1
            if extra == 1 and not tx and error:
                self.rec += 8
            if extra % 8 == 0:
                self.penalize(tx, 8)
                if tx and self.state == "bus-off":
                    self.bus.release()
                    return False
        for i in range(7):
            if not await self.clock.bit(1):
                if i == 6:
                    return True
                self.errors.append("DELIM")
                return await self.flag(tx, "DELIM")
        return False

    async def intermission(self, tx, overload=False):
        self._sof_seen = False
        for _ in range(3):
            if overload or self.overloads:
                if self.overloads:
                    self.overloads -= 1
                overload = await self.flag(tx)
                continue
            for _ in range(2):
                if not await self.clock.bit(1):
                    overload = await self.flag(tx)
                    break
            else:
                self._sof_seen = not await self.clock.bit(1)
                return

    async def attempt(self, frame=None, fault=None, timeout_ns=None):
        """Begin on an idle bus. With no pending frame wait for the next SOF."""
        begun = now()
        self.bus.release()
        if self.state == "bus-off":
            return "bus-off"
        sof_seen = self._sof_seen
        self._sof_seen = False
        tx = frame is not None and not sof_seen
        if tx and self.suspend:
            # Remain a receiver during the eight extra bit times. Do not
            # consume SOF while waiting for permission to transmit.
            falling = self.bus.falling()
            pause = Timer(duration(self.clock.time, 8 * self.clock.t.n * self.clock.t.tq), "ps")
            if not self.bus.read() or await First(falling, pause) is falling:
                tx = False
        suspended, self.suspend = self.suspend, False
        if tx and not self.bus.read():
            tx = False
        if tx:
            wire, last = encode(frame, fault)
        elif not sof_seen and self.bus.read():
            if timeout_ns is None:
                await self.bus.falling()
            else:
                falling = self.bus.falling()
                if await First(falling, Timer(max(1, round(timeout_ns * 1000)), "ps")) is not falling:
                    raise TimeoutError(f"no CAN start of frame within {timeout_ns} ns")
        dec = Decoder()
        i = 0
        if sof_seen:
            dec.feed(0)
            i = 1
        while True:
            stage = dec.stage
            out = wire[i] if tx else int(not (stage == "ack" and self.ack and not dec.crc_bad))
            b = await self.clock.bit(out, sof=i == 0)
            if i == 0 and b and not tx:
                # A pulse that is over before the sample point is no start of frame. The bus is still idle.
                self.suspend = suspended
                left = None if timeout_ns is None else timeout_ns - (now() - begun)
                if left is not None and left <= 0:
                    raise TimeoutError(f"no CAN start of frame within {timeout_ns} ns")
                return await self.attempt(frame, fault, left)
            stuff_exception = False
            if tx and out != b and i <= last and out and not b:
                if dec.repeat == 5:
                    stuff_exception = True
                else:
                    tx = False
                    self.lost += 1
            error = dec.feed(b)
            if tx and out != b and stage != "ack" and not error:
                error = "BIT"
            if error == "ACK" and not tx:
                error = None
            if error:
                self.errors.append(error)
                overload = await self.flag(tx, error, stuff_exception)
                result = error
                break
            if dec.stage == "done":
                if tx:
                    self.tec = max(0, self.tec - 1)
                    self.sent.append(frame)
                else:
                    self.rec = min(127, max(0, self.rec - 1))
                    self.received.append(dec.frame)
                result = "sent" if tx else "received"
                overload = not b
                break
            i += 1
        self.suspend = tx and self.state == "passive"
        if self.state != "bus-off":
            await self.intermission(tx, overload)
        self.bus.release()
        return result

    async def receive(self):
        """Keep acknowledging frames until canceled or bus-off."""
        while self.state != "bus-off":
            await self.attempt()

    async def send(self, frame, attempts=32):
        if attempts < 1:
            raise ValueError(attempts)
        for _ in range(attempts):
            result = await self.attempt(frame)
            if result in ("sent", "bus-off"):
                return result
        return result


class Checker:
    """Receive only. Reference timing is measured from actual bus edges."""
    def __init__(self, bus, time, report, timing=Timing(), jitter_ns=0):
        self.bus, self.clock, self.report = bus, Clock(bus, time, timing), report
        self.frames, self.errors, self.overloads = [], [], 0
        self.jitter_ns = jitter_ns
        self.falls = []

    async def edges(self):
        while True:
            await self.bus.falling()
            self.falls.append(now())

    def timing(self, start, end):
        t = self.clock.t
        nominal = t.tq * t.n
        prev = None
        # Both ends of the interval must belong to the winner. ACK can
        # come from another oscillator, as can any edge during arbitration.
        for edge in self.falls:
            if not start < edge < end:
                continue
            if prev is None:
                prev = edge
                continue
            elapsed = edge - prev
            n = max(1, round(elapsed / nominal))
            measured = n * nominal / elapsed
            bound = t.ppm * 1e-6 + (2 * self.jitter_ns + .002 * n) / elapsed
            self.report.at_most("RATE", abs(measured - 1), bound)
            prev = edge

    async def delimiter(self, first=0):
        """Consume superposed dominant flags then the eight recessive bits."""
        count = first
        while not await self.clock.bit():
            count += 1
            if count > 12:
                self.report.at_most("FLAG", count, 12)
                while not await self.clock.bit():
                    pass
                return False
        if count:
            self.report.at_least("FLAG", count, 6)
        while True:
            for i in range(7):
                if not await self.clock.bit():
                    if i == 6:
                        return True
                    self.report.add("DELIM", "dominant inside delimiter")
                    rec = 0
                    while not await self.clock.bit():
                        rec += 1
                        if rec > 12:
                            self.report.at_most("FLAG", rec, 12)
                            while not await self.clock.bit():
                                pass
                            return False
                    if not rec:
                        return False
                    self.report.at_least("FLAG", rec, 6)
                    break
            else:
                return False

    async def listen(self, sof_already=False):
        if not sof_already and self.bus.read():
            await self.bus.falling()
        start = None
        dec = Decoder()
        if sof_already:
            dec.feed(0)
        overload = False
        while True:
            if dec.stage == "crc_del":
                self.timing(start, now())
            b = await self.clock.bit(sof=not dec.raw)
            error = dec.feed(b)
            # Count destuffed bits through IDE (standard vs extended)
            # or through the extended RTR. A stuff bit must not move the boundary.
            if start is None and len(dec.raw) >= 14 and (not dec.raw[13] or len(dec.raw) == 33):
                start = now()
            if error:
                self.report.add(error, f"invalid {dec.stage} at logical length {len(dec.raw)}")
                self.errors.append(error)
                # With bad CRC the transmitter can already have started an
                # ACK error flag in the ACK delimiter.
                overload = await self.delimiter(int(error == "CRC" and not b))
                break
            if dec.stage == "done":
                self.frames.append(dec.frame)
                overload = not b
                break
        count = 0
        while True:
            if not overload:
                for _ in range(2):
                    if not await self.clock.bit():
                        break
                else:
                    third = await self.clock.bit()
                    if not third:
                        return True
                    return False
            count += 1
            self.overloads += 1
            self.report.at_most("OVERLOAD", count, 2)
            overload = await self.delimiter(0 if overload else 1)

    async def run(self):
        import cocotb
        recorder = cocotb.start_soon(self.edges())
        try:
            sof_next = False
            while True:
                self.falls.clear()
                sof_next = await self.listen(sof_next)
        finally:
            recorder.cancel()
