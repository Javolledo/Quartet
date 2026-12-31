"""10BASE-T at a digital slicer. Pair order is positive, negative."""
import struct
import zlib
from collections import deque
from dataclasses import dataclass

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer


def now():
    return get_sim_time("ps") / 1000


def delay(ns):
    return Timer(max(1, round(1000 * ns)), "ps")


def wait(clock, ns):
    error = clock.random.uniform(-clock.jitter_ns, clock.jitter_ns)
    dt = ns * clock.scale + error - clock.error_ns
    clock.error_ns = error
    return delay(dt)


def drive(pair, state):
    pair[0].drive(state == 1)
    pair[1].drive(state == -1)


def sense(pair):
    return (0, -1, 1, 2)[2 * pair[0].read() + pair[1].read()]


def bits(data):
    return [v >> i & 1 for v in data for i in range(8)]


def fcs(data):
    """Reflected serial CRC. Receiver uses zlib independently."""
    c = 0xffffffff
    for bit in bits(data):
        c = (c >> 1) ^ (0xedb88320 if (c ^ bit) & 1 else 0)
    return struct.pack("<I", c ^ 0xffffffff)


def frame(dst, src, kind, payload):
    body = (dst + src + struct.pack("!H", kind) + payload).ljust(60, b'\0')
    return body + fcs(body)


def checksum(data):
    data += bytes(len(data) & 1)
    total = sum(v[0] for v in struct.iter_unpack("!H", data))
    while total > 65535:
        total = (total & 65535) + (total >> 16)
    return struct.pack("!H", total ^ 65535)


def arp(op, src, ip, dst, target):
    return struct.pack("!HHBBH", 1, 0x800, 6, 4, op) + src + ip + dst + target


def echo(src, dst, body, request=True):
    msg = bytes((8 if request else 0, 0, 0, 0)) + body
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(msg), 1, 0, 64, 1, 0, src, dst)
    return hdr[:10] + checksum(hdr) + hdr[12:] + msg[:2] + checksum(msg) + body


@dataclass
class Burst:
    start: float
    edges: list
    stop: float = 0
    collision: float | None = None
    end: float = 0


async def capture(pair, begin=None):
    """Collect transitions until both pins go low. Sample after both writes settle."""
    while not sense(pair):
        await First(pair[0].change(), pair[1].change())
        await Timer(1, "ps")
    burst = Burst(now() - .001, [])
    while True:
        t, level = now() - .001, sense(pair)
        if level == 0:
            burst.stop = t
            return burst
        burst.edges.append((t - burst.start, level))
        if begin and len(burst.edges) == 2:
            begin(burst)  # A single positive link pulse cannot collide.
        await First(pair[0].change(), pair[1].change())
        await Timer(1, "ps")


def decode(burst, report, period=50, profile="di", preamble=56):
    """Recover half-bit slots from recent transitions, then verify timing globally."""
    edges = burst.edges
    if any(v == 2 for _, v in edges):
        report.add("PAIR", "both inputs high")
        return
    if len(edges) == 1:
        width = burst.stop - burst.start
        if edges[0][1] != 1 or not 85 - .01 <= width <= 130 + .01:
            report.add("NLP", f"pulse {edges[0][1]} for {width:g} ns")
        return
    # Retain short-term phase, so a 200 ppm relative drift over a long
    # packet doesn't cause a cycle slip. Slot zero is carrier onset.
    phase = deque([0.0], maxlen=96)
    slots = {0: edges[0][1]}
    lo = fixed_lo = 0
    hi = fixed_hi = float("inf")
    prior = 0
    for dt, level in edges[1:]:
        index = round((dt - sum(phase) / len(phase)) / period)
        if index <= prior or index > prior + 2:
            report.add("MANC", f"transition {prior} to {index}")
            return
        phase.append(dt - index * period)
        slots[index] = level
        prior = index
        limit = (12 if index < preamble * 2 else 18) if profile == "di" else 13.5
        # Find all clock periods compatible with every observed edge.
        allowance = limit + .002
        fixed_lo = max(fixed_lo, (dt - .002) / index)
        fixed_hi = min(fixed_hi, (dt + .002) / index)
        lo = max(lo, (dt - allowance) / index)
        hi = min(hi, (dt + allowance) / index)
    if fixed_lo <= fixed_hi:
        # A uniformly spaced signal permits a finer rate measurement.
        lo, hi = fixed_lo, fixed_hi
    if lo > hi:
        report.add("JITTER", "no constant period fits edge windows")
    elif lo > 50 / .9999 or hi < 50 / 1.0001:
        report.add("RATE", f"half-bit interval {lo:.5f} to {hi:.5f} ns")
    width = burst.stop - burst.start - edges[-1][0]
    if edges[-1][1] != 1 or not 224.97 <= width <= 600.07:
        report.add("EOF", f"last polarity {edges[-1][1]}, width {width:g} ns")
    burst.end = burst.start + edges[-1][0] + (prior % 2) * 50
    count = (prior + 1) // 2
    if any(i not in slots for i in range(1, 2 * count, 2)):
        report.add("MANC", "missing middle transition")
        return
    stream = [int(slots[i] > 0) for i in range(1, 2 * count, 2)]
    if burst.collision is not None:
        elapsed = burst.collision - burst.start
        jam = count - max(preamble + 8, round(elapsed / (2 * period)))
        if not 32 <= jam <= 34:
            report.add("JAM", f"{jam} bit times after collision")
        return
    if stream[:preamble] != [(preamble - 1 - i) % 2 for i in range(preamble)]:
        report.add("PRE", "invalid preamble")
        return
    if stream[preamble:preamble+8] != [1, 0, 1, 0, 1, 0, 1, 1]:
        report.add("SFD", "missing D5")
        return
    data = stream[preamble+8:]
    if len(data) % 8 or not 64 * 8 <= len(data) <= 1518 * 8:
        report.add("SIZE", f"{len(data)} frame bits")
        return
    raw = bytes(sum(b << i for i, b in enumerate(data[j:j+8])) for j in range(0, len(data), 8))
    if zlib.crc32(raw[:-4]) != int.from_bytes(raw[-4:], "little"):
        report.add("FCS", "CRC-32 mismatch")
        return
    return raw


class Checker:
    def __init__(self, pairs, report, half=False, ms=1e6, profile="di", preamble=56):
        self.pairs, self.report, self.half = pairs, report, half
        self.ms, self.profile, self.preamble = ms, profile, preamble
        self.frames, self.pulses, self.collisions = [], [], []
        self.times = []
        self.active = [None, None]

    def begin(self, side, burst):
        self.active[side] = burst
        other = self.active[1-side]
        if self.half and other and sense(self.pairs[1-side]):
            other.collision = burst.collision = burst.start
            self.collisions.append(burst.start)

    async def watch(self, side):
        idle = now()
        end = -1e12
        while True:
            pending = cocotb.start_soon(capture(self.pairs[side], lambda b: self.begin(side, b)))
            try:
                await First(pending.complete, delay(24 * self.ms + .01))
                if not sense(self.pairs[side]) and not pending.done():
                    self.report.add("LINK", f"side {side} silent over 24 ms")
                b = await pending
            finally:
                if not pending.done():
                    pending.cancel()
            self.active[side] = None
            raw = decode(b, self.report, profile=self.profile, preamble=self.preamble)
            if len(b.edges) == 1 and b.edges[0][1] != 2:
                self.pulses.append((side, b.start))
                self.report.at_least("LINK", round(b.start - idle, 3), 8 * self.ms)
            else:
                self.report.at_least("GAP", round(b.start - end, 3), 9600 / 1.0001 - .01)
                end = b.end
                if raw:
                    self.times.append(b.start)
                    self.frames.append((side, raw))
            idle = b.stop

    async def run(self):
        tasks = [cocotb.start_soon(self.watch(i)) for i in range(2)]
        try:
            await First(*(t.complete for t in tasks))
            for task in tasks:
                if task.done():
                    task.result()
        finally:
            for task in tasks:
                task.cancel()


class Endpoint:
    """One local oscillator, independent receive phase recovery and transmit schedule."""
    def __init__(self, tx, rx, time, mac, ip, half=False, ms=1e6, preamble=56, profile="di"):
        self.profile = profile
        self.tx, self.rx, self.time, self.mac, self.ip = tx, rx, time, mac, ip
        self.half, self.ms, self.preamble = half, ms, preamble
        self.busy = False
        self.last = now()
        self.end = -1e12
        self.received, self.replies, self.cache = [], [], {}
        self.collisions = 0
        drive(tx, 0)

    async def pulse(self, width=100, polarity=1):
        self.busy = True
        drive(self.tx, polarity)
        await wait(self.time, width)
        drive(self.tx, 0)
        self.last, self.busy = now(), False

    async def link(self, interval=16):
        while True:
            due = self.last + interval * self.ms * self.time.scale
            await delay(max(100, due - now()))
            if not self.busy and now() >= self.last + interval * self.ms * self.time.scale - .001:
                await self.pulse()

    async def send(self, raw, fault=None, gap=96, jam=32, eof=300, offsets=None, force=False):
        """One attempt. Return False on collision. offsets maps half-slot to edge shift in ns."""
        while True:
            if self.busy or (self.half and not force and sense(self.rx)):
                await wait(self.time, 100)
                if self.half:
                    self.end = now()
                continue
            due = self.end + gap * 100 * self.time.scale
            if now() >= due - .001:
                break
            await delay(due - now())
        self.busy = True
        stream = [(self.preamble - 1 - i) % 2 for i in range(self.preamble)] + bits(b'\xd5' + raw)
        if fault == "PRE":
            stream[8] ^= 1
        if fault == "SFD":
            stream[self.preamble + 1] ^= 1
        if fault == "FCS":
            stream[-1] ^= 1
        start = now()
        collided = detected = False
        last = 0
        i = 0
        while i < len(stream):
            # A positive link pulse may overlap transmission. A negative
            # half-cell distinguishes an incoming packet.
            detected |= self.half and sense(self.rx) == -1
            if detected and not collided and i >= self.preamble + 8:
                self.collisions += 1
                collided = True
                stream[i:] = [j % 2 for j in range(jam)]
            for half in (0, 1):
                slot = i * 2 + half
                if half and self.half and sense(self.rx) == -1:
                    detected = True
                level = 1 if stream[i] == half else -1
                if fault == "MANC" and slot == 41:
                    level = last
                if level != last:
                    drive(self.tx, level)
                    last = level
                if slot + 1 == len(stream) * 2 and last > 0:
                    break
                peak = self.time.jitter_ns
                if self.profile == "di" and slot + 1 < self.preamble * 2:
                    peak = min(peak, 12)
                error = self.time.random.uniform(-peak, peak)
                if offsets and slot + 1 in offsets:
                    error = offsets[slot + 1]
                await delay(start + (slot + 1) * 50 * self.time.scale + error - now())
            i += 1
        self.end = now() + (50 * self.time.scale if last > 0 else 0)
        drive(self.tx, 1)
        await wait(self.time, eof)
        drive(self.tx, 0)
        self.last, self.busy = now(), False
        return not collided

    async def transmit(self, raw, attempts=16):
        """Half-duplex truncated binary exponential backoff."""
        for n in range(1, attempts + 1):
            if await self.send(raw):
                return True
            if n < attempts:
                slots = self.time.random.randrange(1 << min(n, 10))
                if slots:
                    await wait(self.time, slots * 51200)
        return False

    async def resolve(self, ip):
        return await self.transmit(frame(b'\xff'*6, self.mac, 0x806, arp(1, self.mac, self.ip, bytes(6), ip)))

    async def ping(self, ip, payload=b"ping", seq=1):
        body = struct.pack("!HH", 1, seq) + payload
        return await self.transmit(frame(self.cache[ip], self.mac, 0x800, echo(self.ip, ip, body)))

    def answer(self, raw):
        if raw[:6] not in (self.mac, b'\xff'*6):
            return
        src, kind, data = raw[6:12], raw[12:14], raw[14:-4]
        if kind == b'\x08\x06' and data[:6] == bytes.fromhex("000108000604"):
            if data[24:28] != self.ip or data[8:14] != src:
                return
            ip = data[14:18]
            if data[6:8] in (b'\0\1', b'\0\2'):
                self.cache[ip] = src
            if data[6:8] == b'\0\1':
                return frame(src, self.mac, 0x806, arp(2, self.mac, self.ip, src, ip))
        if kind != b'\x08\0' or data[0] != 0x45 or data[9] != 1 or data[16:20] != self.ip:
            return
        size = int.from_bytes(data[2:4], 'big')
        if not 28 <= size <= len(data) or int.from_bytes(data[6:8], 'big') & 0x3fff:
            return
        msg, ip = data[20:size], data[12:16]
        if checksum(data[:20]) != bytes(2) or checksum(msg) != bytes(2):
            return
        if msg[:2] == b'\x08\0':
            return frame(src, self.mac, 0x800, echo(self.ip, ip, msg[4:], False))
        if msg[:2] == bytes(2):
            self.replies.append((ip, msg[4:]))

    async def run(self):
        from common import Report
        while True:
            burst = await capture(self.rx)
            if len(burst.edges) == 1:
                continue
            errors = Report()
            raw = decode(burst, errors, 50 * self.time.scale, self.profile, self.preamble)
            if raw and not errors.violations:
                self.received.append(raw)
                reply = self.answer(raw)
                if reply:
                    await wait(self.time, 10000)
                    await self.transmit(reply)
