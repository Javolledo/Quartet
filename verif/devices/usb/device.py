"""Low-speed USB on D+, D-. Time in ns, packet bytes exclude SYNC."""
import struct
from dataclasses import dataclass, field

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer

from common import Report

BIT = 1e3 / 1.5
SE0, J, K, SE1 = range(4)
OUT, IN, SETUP = 0xe1, 0x69, 0x2d
DATA0, DATA1, ACK, NAK, STALL = 0xc3, 0x4b, 0xd2, 0x5a, 0x1e
TOKENS, DATA, HAND = (OUT, IN, SETUP), (DATA0, DATA1), (ACK, NAK, STALL)


def now():
    return get_sim_time("ps") / 1000


def delay(ns):
    return Timer(max(1, round(1000 * ns)), "ps")


def wait(clock, ns):
    error = clock.random.uniform(-clock.jitter_ns, clock.jitter_ns)
    dt = ns * clock.scale + error - clock.error_ns
    clock.error_ns = error
    return delay(dt)


def crc(value, count, width, poly):
    mask = reg = (1 << width) - 1
    for _ in range(count):
        reg = (reg >> 1) ^ (poly if (reg ^ value) & 1 else 0)
        value >>= 1
    return reg ^ mask


def crc5(n):
    return crc(n, 11, 5, 0x14)


def crc16(data):
    return crc(int.from_bytes(data, 'little'), len(data) * 8, 16, 0xa001)


def token(pid, address=0, endpoint=0):
    value = address | endpoint << 7
    return struct.pack("<BH", pid, value | crc5(value) << 11)


def data(toggle, payload=b""):
    return bytes([DATA[toggle]]) + payload + struct.pack("<H", crc16(payload))


def encode(raw, fault=None):
    if fault in ("PID", "CRC5", "CRC16"):
        buf = bytearray(raw)
        buf[0 if fault == "PID" else -1] ^= 0x80
        raw = bytes(buf)
    stream = []
    ones = 0
    for byte in (b'\x84' if fault == "SYNC" else b'\x80') + raw:
        for i in range(8):
            b = byte >> i & 1
            stream.append(b)
            ones = ones + 1 if b else 0
            if ones == 6:
                stream.append(int(fault == "STUFF"))
                ones = 0
    level = J
    states = []
    for b in stream:
        if not b:
            level ^= 3
        states.append(level)
    return states


def parse(stream, report):
    if stream[:8] != [0]*7 + [1]:
        report.add("SYNC", "expected KJKJKJKK")
        return
    ones = 1
    bits = []
    for bit in stream[8:]:
        if ones == 6:
            if bit:
                report.add("STUFF", "seven ones")
                return
            ones = 0
            continue
        ones = ones + 1 if bit else 0
        bits.append(bit)
    if ones == 6:
        report.add("STUFF", "missing final stuff bit")
        return
    if not bits or len(bits) % 8:
        report.add("SIZE", f"{len(bits)} bits after SYNC")
        return
    raw = bytes(sum(b << i for i, b in enumerate(bits[j:j+8])) for j in range(0, len(bits), 8))
    pid = raw[0]
    if pid >> 4 != (pid & 15) ^ 15 or pid not in TOKENS + DATA + HAND:
        report.add("PID", f"invalid low-speed PID {pid:02x}")
    elif ((pid in TOKENS and len(raw) != 3) or (pid in HAND and len(raw) != 1)
          or (pid in DATA and not 3 <= len(raw) <= 11)):
        report.add("SIZE", f"{len(raw)} bytes for {pid:02x}")
    elif pid in TOKENS and crc5(int.from_bytes(raw[1:], "little")) != raw[2] >> 3:
        report.add("CRC5", raw.hex())
    elif pid in DATA and crc16(raw[1:-2]) != int.from_bytes(raw[-2:], "little"):
        report.add("CRC16", raw.hex())
    else:
        return raw


def sense(pair):
    return pair[0].read() * 2 + pair[1].read()


def drive(pair, state):
    pair[0].drive(state >> 1)
    pair[1].drive(state & 1)


def release(pair):
    for pin in pair:
        pin.release()


@dataclass
class Event:
    start: float
    end: float = 0             # SE0 to J
    se0: float = 0
    kind: str = "packet"
    raw: bytes | None = None
    edges: list = field(default_factory=list)
    skew: float = 0


async def transition(pair, timeout=None):
    triggers = [p.change() for p in pair]
    if timeout is not None:
        timer = delay(timeout)
        if await First(*triggers, timer) is timer:
            return None
    else:
        await First(*triggers)
    start = now()
    await Timer(1, "ps")
    level = sense(pair)
    # A common-mode transient during a crossing is not an EOP.
    if level in (SE0, SE1):
        await First(pair[0].change(), pair[1].change(), delay(210))
        t = now()
        await Timer(1, "ps")
        if sense(pair) in (J, K):
            return start, sense(pair), t - start
    return start, level, 0


async def receive(pair, report, clock=None, timeout=None):
    """Resynchronize on each change. Each receiver uses its own interval counter."""
    item = await transition(pair, timeout)
    if item is None:
        return
    ev = Event(item[0])
    stream = []
    while True:
        t, level, skew = item
        ev.skew = max(ev.skew, skew)
        if ev.edges:
            elapsed = t - ev.edges[-1][0]
            if clock:
                elapsed = elapsed / clock.scale + clock.random.uniform(-clock.jitter_ns, clock.jitter_ns)
            n = max(1, round(elapsed / BIT))
            stream.extend([0] + [1] * (n - 1))
        if level == SE0:
            ev.se0 = t
            end, final, _ = await transition(pair)
            ev.end = end
            if final != J:
                report.add("EOP", "SE0 not followed by J")
            elif not ev.edges:
                ev.kind = "reset" if end - t > 2500 else "keep"
            elif end - t < 669.999:
                report.add("EOP", "SE0 below receiver minimum")
            else:
                ev.raw = parse(stream, report)
            return ev
        if level == SE1 or (not ev.edges and level != K):
            report.add("LINE", f"unexpected state {level}")
            if level != J:
                await transition(pair)
            ev.end = now()
            return ev
        ev.edges.append((t, len(stream)))
        item = await transition(pair, 9 * BIT)
        if item is None:
            report.add("STUFF", "no transition for nine bit times")
            ev.end = now()
            return ev


class Port:
    def __init__(self, pair, time, ms=1e6, skew=0):
        self.pair, self.time, self.ms, self.skew = pair, time, ms, skew
        self.errors = Report()
        self.sent = []
        self.next_offsets = None
        release(pair)

    async def send(self, raw, fault=None, offsets=None, eop=2 * BIT):
        """offsets shifts selected bit boundaries in ns. D- can lag D+."""
        if offsets is None:
            offsets, self.next_offsets = self.next_offsets, None
        self.sent.append(raw)
        states = encode(raw, fault)
        prev = J
        start = now()
        for i, state in enumerate(states):
            if state != prev:
                self.pair[0].drive(state >> 1)
                if self.skew:
                    await delay(self.skew)
                self.pair[1].drive(state & 1)
                prev = state
            error = self.time.random.uniform(-self.time.jitter_ns, self.time.jitter_ns)
            if offsets and i + 1 in offsets:
                error = offsets[i+1]
            await delay(start + (i + 1) * BIT * self.time.scale + error - now())
        await self.eop(eop)

    async def eop(self, width=2 * BIT):
        drive(self.pair, SE0)
        await wait(self.time, width)
        drive(self.pair, J)
        await wait(self.time, BIT)
        release(self.pair)

    async def read(self, bits=None):
        timeout = None if bits is None else bits * BIT * self.time.scale
        return await receive(self.pair, self.errors, self.time, timeout)


# USB 2.0 HID boot keyboard. Eight-byte report, no report IDs.
DEVICE = bytes.fromhex("120100020000000834127856000100000001")
HID_REPORT = bytes.fromhex(
    "05010906a101050719e029e715002501750195088102950175088101"
    "95057501050819012905910295017503910195067508150025650507190029658100c0")
CONFIG = (bytes.fromhex("09022200010100801909040000010301010009211101000122")
          + struct.pack("<H", len(HID_REPORT)) + bytes.fromhex("0705810308000a"))


class Keyboard(Port):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.reports = []
        self.faults = []
        self.resets = 0
        self.reset_state()

    def reset_state(self):
        self.address = self.configuration = self.toggle = 0
        self.action = self.ctrl = self.pending = self.out = None
        self.ctrl_toggle = 1

    def setup(self, body):
        typ, req, value, index, length = struct.unpack("<BBHHH", body)
        self.action, self.ctrl, self.ctrl_toggle = None, None, 1
        if typ in (0x80, 0x81) and req == 6 and index == 0:
            desc = {0x100: DEVICE, 0x200: CONFIG, 0x2200: HID_REPORT}.get(value)
            if desc is not None:
                self.ctrl = desc[:length]
        elif not typ and not index and not length and ((req == 5 and value < 128) or
                                                        (req == 9 and value in (0, 1))):
            self.action, self.ctrl = (req, value), b""

    def commit(self):
        ep = self.pending
        self.pending = None
        if ep == 1:
            self.reports.pop(0)
            self.toggle ^= 1
        elif ep == 0 and self.action:
            req, value = self.action
            if req == 5:
                self.address = value
            else:
                self.configuration, self.toggle = value, 0
            self.action = self.ctrl = None
        elif ep == 0:
            self.ctrl = self.ctrl[8:]
            self.ctrl_toggle ^= 1

    def reply(self, raw):
        pid = raw[0]
        if pid == ACK:
            self.commit()
            return
        self.pending = None
        if pid in TOKENS:
            self.out = None
            if raw[1] & 127 != self.address:
                return
            ep = (raw[1] >> 7) | ((raw[2] & 7) << 1)
            if pid != IN:
                self.out = (pid, ep)
                return
            if ep == 0 and self.ctrl is not None:
                self.pending = 0
                return data(self.ctrl_toggle, self.ctrl[:8])
            if ep == 1 and self.configuration:
                if not self.reports:
                    return bytes([NAK])
                self.pending = 1
                return data(self.toggle, self.reports[0])
            return bytes([STALL])
        if pid in DATA and self.out:
            op, ep = self.out
            self.out = None
            if ep == 0 and op == SETUP and pid == DATA0 and len(raw) == 11:
                self.setup(raw[1:-2])
                return bytes([ACK])
            if ep == 0 and op == OUT and pid == DATA1 and len(raw) == 3:
                self.ctrl = None
                return bytes([ACK])
            return bytes([STALL])

    async def run(self):
        while True:
            ev = await self.read(16 if self.pending is not None else None)
            if ev is None:
                self.pending = None
            elif ev.kind == "reset":
                self.reset_state()
                self.resets += 1
            elif ev.raw:
                response = self.reply(ev.raw)
                if response:
                    fault = self.faults.pop(0) if self.faults else None
                    if fault == "DROP":
                        self.pending = None
                        continue
                    await wait(self.time, 3 * BIT)
                    await self.send(response, fault)
            else:
                self.pending = self.out = None


class Host(Port):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.address = self.toggle = self.retries = 0
        self.due = None
        self.interval = 10

    async def reset(self):
        drive(self.pair, SE0)
        await wait(self.time, 51 * self.ms)
        release(self.pair)
        self.address = self.toggle = 0
        self.due = now() + 10 * BIT
        await self.sleep_ms(11)

    async def sleep_ms(self, frames):
        """Maintain frame phase across traffic and recovery periods."""
        for _ in range(frames):
            await delay(self.due - now())
            self.due += self.ms * min(self.time.scale, 1.0005)
            await self.eop()
            await wait(self.time, 2 * BIT)

    async def transaction(self, op, ep, toggle, payload=b"", attempts=4):
        for attempt in range(attempts):
            if attempt:
                self.retries += 1
            if self.due is not None and now() + 150000 >= self.due:
                await self.sleep_ms(1)
            await self.send(token(op, self.address, ep))
            if op != IN:
                await wait(self.time, 2 * BIT)
                await self.send(data(toggle, payload))
            ev = await self.read(18)
            if ev is None:
                continue
            await wait(self.time, 3 * BIT)
            if not ev.raw:
                await wait(self.time, 16 * BIT)
                continue
            pid = ev.raw[0]
            if pid == STALL:
                raise ValueError("endpoint stalled")
            if pid == NAK:
                if ep:
                    return None
                continue
            if op != IN and pid == ACK:
                return b""
            if op == IN and pid in DATA:
                await self.send(bytes([ACK]))
                await wait(self.time, 2 * BIT)
                if pid == DATA[toggle]:
                    return ev.raw[1:-2]
        raise TimeoutError("USB retry budget exhausted")

    async def control(self, typ, request, value, length):
        body = struct.pack("<BBHHH", typ, request, value, 0, length)
        await self.transaction(SETUP, 0, 0, body)
        result = b""
        if length:
            toggle = 1
            while len(result) < length:
                chunk = await self.transaction(IN, 0, toggle)
                result += chunk
                toggle ^= 1
                if len(chunk) < 8:
                    break
            await self.transaction(OUT, 0, 1)
        elif await self.transaction(IN, 0, 1) != b"":
            raise ValueError("nonempty status")
        return result

    async def enumerate(self, address=5):
        await self.reset()
        first = await self.control(0x80, 6, 0x100, 8)
        device = await self.control(0x80, 6, 0x100, 18)
        if first != device[:8] or len(device) != 18 or first[7] != 8:
            raise ValueError("invalid device descriptor")
        await self.control(0, 5, address, 0)
        self.address = address
        await self.sleep_ms(3)
        head = await self.control(0x80, 6, 0x200, 9)
        config = await self.control(0x80, 6, 0x200, int.from_bytes(head[2:4], 'little'))
        if head != config[:9] or len(config) != int.from_bytes(head[2:4], 'little'):
            raise ValueError("invalid configuration descriptor")
        await self.control(0, 9, config[5], 0)
        self.toggle = 0
        self.interval = config[-1]
        return device, config

    async def poll(self):
        if self.due is not None:
            await self.sleep_ms(self.interval)
        report = await self.transaction(IN, 1, self.toggle)
        if report is not None:
            self.toggle ^= 1
        return report


class Checker:
    """Independent bus observer. Infer direction from the transaction phase."""
    def __init__(self, pair, report, ms=1e6, receiver=False, edge_error=0, reset_ms=50):
        self.pair, self.report, self.ms = pair, report, ms
        self.receiver, self.edge_error, self.reset_ms = receiver, edge_error, reset_ms
        self.events, self.packets, self.keeps = [], [], []
        self.ready = self.previous = self.last_keep = None
        self.phase, self.toggles = None, {}
        self.timer = None

    async def watchdog(self, start):
        await delay(start + 1.0005 * self.ms + 1501 - now())
        self.report.add("KEEP", "no keep-alive for a frame")

    def arm(self, start):
        if self.timer:
            self.timer.cancel()
        self.timer = cocotb.start_soon(self.watchdog(start))

    def timing(self, ev, upstream):
        r = self.report
        edges = ev.edges
        if ev.skew >= .0995:
            r.add("SKEW", f"crossing separation {ev.skew:.3f} ns")
        if len(edges) < 2:
            return BIT
        elapsed = edges[-1][0] - edges[0][0]
        n = edges[-1][1]
        period = elapsed / n
        if not self.receiver:
            tol = .015 if upstream else .0005
            margin = 2 * self.edge_error + .002
            if not n * BIT / (1 + tol) - margin <= elapsed <= n * BIT / (1 - tol) + margin:
                r.add("RATE", f"{BIT / period * 1.5:.7f} Mbit/s")
        if upstream and not self.receiver and ev.se0:
            dt = ev.se0 - edges[-1][0]
            if round(dt / BIT) == 1 and not -40.002 <= dt - BIT <= 100.002:
                r.add("EOPT", f"differential to SE0 error {dt - BIT:.3f} ns")
        if self.receiver:
            limits = (152, 200) if upstream else (75, 45)
        else:
            limits = (95, 150) if upstream else (25, 14)
        for span in (1, 2):
            for (a, i), (b, j) in zip(edges, edges[span:]):
                error = abs(b - a - (j-i) * BIT)
                if error > limits[span-1] + .002:
                    r.add("RXJ" if self.receiver else "TXJ", f"{span} span {error:.3f} ns")
                if not self.receiver:
                    residual = abs(b - a - (j-i) * period)
                    if residual > (25 if span == 1 else 10) + .002:
                        r.add("TXJ", f"{span} span residual {residual:.3f} ns")
        return period

    def track(self, raw):
        p = raw[0]
        if p in TOKENS:
            if self.phase == "out":
                self.report.add("ORDER", "missing data after SETUP or OUT")
            self.op = p
            self.key = int.from_bytes(raw[1:], 'little') & 2047
            self.phase = "in" if p == IN else "out"
            return
        if p in DATA and self.phase in ("in", "out"):
            key = (self.key, self.op == IN)
            expected = 0 if self.op == SETUP else self.toggles.get(key, 0)
            if p != DATA[expected]:
                self.report.add("TOGGLE", f"expected DATA{expected}, got {p:02x}")
            self.next_toggle = 1 - expected
            self.phase = "host_ack" if self.op == IN else "device_ack"
            return
        if p == ACK and self.phase in ("host_ack", "device_ack"):
            if self.op == SETUP:
                for direction in (False, True):
                    self.toggles[self.key, direction] = 1
            else:
                self.toggles[self.key, self.op == IN] = self.next_toggle
        elif not (p in (NAK, STALL) and self.phase in ("in", "device_ack")):
            self.report.add("ORDER", f"unexpected {p:02x} in {self.phase}")
        self.phase = None

    def observe(self, ev):
        self.events.append(ev)
        r = self.report
        if ev.kind == "reset":
            r.at_least("RESET", ev.end - ev.start, self.reset_ms * self.ms)
            self.ready = ev.end + 10 * self.ms
            self.last_keep = self.previous = self.phase = None
            self.toggles.clear()
            self.arm(ev.end)
            return
        if ev.se0:
            width = round(ev.end - ev.se0, 3)
            r.at_least("EOP", width, 670 if self.receiver else 1250)
            if not self.receiver:
                r.at_most("EOP", width, 1500)
        if ev.kind == "keep":
            if self.last_keep is not None:
                error = abs(ev.start - self.last_keep - self.ms)
                r.at_most("KEEP", error, .0005 * self.ms + .002)
            self.keeps.append(ev.start)
            self.last_keep = ev.start
            self.arm(ev.start)
            self.phase = None
            self.previous = ev.end
            return
        if self.ready and ev.start < self.ready:
            r.add("RECOVER", "packet before reset recovery")
        token_start = ev.raw and ev.raw[0] in TOKENS
        upstream = not token_start and self.phase in ("in", "device_ack")
        period = self.timing(ev, upstream)
        if self.previous is not None:
            gap = (ev.start - self.previous) / period
            if gap < 2 - .0001:
                r.add("TURN", f"gap {gap:.4f} BT")
            elif self.phase and not token_start and (
                    gap > 7.5001 or (upstream and gap >= 7.49999)):
                r.add("TURN", f"response after {gap:.4f} BT")
            elif token_start and self.phase in ("in", "device_ack") and gap < 17.9999:
                r.add("TIMEOUT", f"new transaction after {gap:.4f} BT")
        self.previous = ev.end
        if ev.raw:
            self.packets.append(ev.raw)
            self.track(ev.raw)
        else:
            self.phase = None

    async def run(self):
        try:
            while True:
                self.observe(await receive(self.pair, self.report))
        finally:
            if self.timer:
                self.timer.cancel()
