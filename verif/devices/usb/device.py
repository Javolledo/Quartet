"""Low- and full-speed USB (1.5 and 12 Mbit/s) on D+, D-. Time in ns, packet bytes exclude SYNC."""
import struct
from dataclasses import dataclass, field
from math import ceil

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer

from common import Report

BIT = 1e3 / 1.5
SE0, J, K, SE1 = range(4)
OUT, IN, SOF, SETUP = 0xe1, 0x69, 0xa5, 0x2d
DATA0, DATA1, ACK, NAK, STALL = 0xc3, 0x4b, 0xd2, 0x5a, 0x1e
TOKENS, DATA, HAND = (OUT, IN, SETUP), (DATA0, DATA1), (ACK, NAK, STALL)
T_MIN, T_MAX = 16, 18                       # §7.1.19.1: who waits for a packet gives up between these bit times


class Stalled(ValueError):
    """The device answered STALL."""


@dataclass(frozen=True)
class Speed:
    name: str
    bit: float
    j: int
    k: int
    dev_tol: float
    eop_min: float
    eop_max: float
    eop_rx_min: float
    glitch_max: float
    tx_down: tuple
    tx_up: tuple
    rx_down: tuple
    rx_up: tuple
    drv: tuple
    eopt: tuple
    eopt_both: bool
    max_payload: int
    rise_min: float

    @property
    def skew_max(self):
        """Distance of both edges that still cross between 1.3 and 2.0 V (§7.1.2.1, V_CRS). Our derivation: with equal
        edges from 0 to 3.3 V, 10 to 90 % in rise_min, a skew s moves the crossing by s / 2 times the slope."""
        slope = .8 * 3.3 / self.rise_min
        return 2 * min(3.3 / 2 - 1.3, 2.0 - 3.3 / 2) / slope


LOW = Speed("low", 1e3 / 1.5, 1, 2, .015, 1250, 1500, 670, 210,
            (25, 14), (95, 150), (75, 45), (152, 200), (25, 10), (-40, 100), False, 8, 75)
FULL = Speed("full", 1e3 / 12, 2, 1, .0025, 160, 175, 82, 14,
             (3.5, 4.0), (3.5, 4.0), (18.5, 9.0), (18.5, 9.0), (2.0, 1.0), (-2, 5), True, 64, 4)
SPEEDS = {"low": LOW, "full": FULL}


def get_speed(speed):
    return speed if isinstance(speed, Speed) else SPEEDS[speed]


def now():
    return get_sim_time("ps") / 1000


def delay(ns):
    return Timer(max(1, round(1000 * ns)), "ps")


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


def sof(frame):
    value = frame & 0x7ff
    return struct.pack("<BH", SOF, value | crc5(value) << 11)


def data(toggle, payload=b""):
    return bytes([DATA[toggle]]) + payload + struct.pack("<H", crc16(payload))


def encode(raw, fault=None, speed="low"):
    sp = get_speed(speed)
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
    level = sp.j
    states = []
    for b in stream:
        if not b:
            level ^= 3
        states.append(level)
    return states


def parse(stream, report, speed="low", dribble=True):
    sp = get_speed(speed)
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
    # Hub skew can add one apparent NRZI one, even a sixth one (§7.1.9.1).
    # A complete octet ending in six ones still needs its stuffed zero.
    if dribble and ones and len(bits) % 8 == 1:
        bits.pop()
    elif ones == 6:
        report.add("STUFF", "missing final stuff bit")
        return
    if not bits or len(bits) % 8:
        report.add("SIZE", f"{len(bits)} bits after SYNC")
        return
    raw = bytes(sum(b << i for i, b in enumerate(bits[j:j+8])) for j in range(0, len(bits), 8))
    pid = raw[0]
    tok_pids = TOKENS + ((SOF,) if sp is FULL else ())
    if pid >> 4 != (pid & 15) ^ 15 or pid not in tok_pids + DATA + HAND:
        report.add("PID", f"invalid {sp.name}-speed PID {pid:02x}")
    elif ((pid in tok_pids and len(raw) != 3) or (pid in HAND and len(raw) != 1)
          or (pid in DATA and not 3 <= len(raw) <= sp.max_payload + 3)):
        report.add("SIZE", f"{len(raw)} bytes for {pid:02x}")
    elif pid in tok_pids and crc5(int.from_bytes(raw[1:], "little")) != raw[2] >> 3:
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


async def transition(pair, timeout=None, glitch_max=210):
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
        await First(pair[0].change(), pair[1].change(), delay(glitch_max))
        t = now()
        await Timer(1, "ps")
        if sense(pair) in (J, K):
            return start, sense(pair), t - start
    return start, level, 0


async def receive(pair, report, clock=None, timeout=None, speed="low", dribble=True):
    """Resynchronize on each change. Each receiver uses its own interval counter."""
    sp = get_speed(speed)
    item = await transition(pair, timeout, sp.glitch_max)
    if item is None:
        return
    ev = Event(item[0])
    stream = []
    prev_level = sp.j
    while True:
        t, level, skew = item
        ev.skew = max(ev.skew, skew)
        if ev.edges:
            elapsed = t - ev.edges[-1][0]
            if clock:
                elapsed = elapsed / clock.scale + clock.random.uniform(-clock.jitter_ns, clock.jitter_ns)
            n = max(1, round(elapsed / sp.bit))
            stream.extend([0] + [1] * (n - 1))
        if level == SE0:
            ev.se0 = t
            end, final, _ = await transition(pair, glitch_max=sp.glitch_max)
            ev.end = end
            if final != sp.j:
                report.add("EOP", "SE0 not followed by J")
            elif end - t > 2500:
                ev.kind = "reset"                               # also if it cuts a packet
            elif not ev.edges:
                ev.kind = "keep" if sp is LOW else "se0"
                if ev.kind == "se0":
                    report.add("EOP", "unexpected isolated SE0 at full speed")
            elif end - t < sp.eop_rx_min - .001:
                report.add("EOP", "SE0 below receiver minimum")
            else:
                ev.raw = parse(stream, report, sp) if dribble else parse(stream, report, sp, dribble=False)
            return ev
        if level == SE1 or (not ev.edges and level != sp.k) or (ev.edges and level == prev_level):
            report.add("LINE", f"unexpected state {level}")
            if level != sp.j:
                await transition(pair, glitch_max=sp.glitch_max)
            ev.end = now()
            return ev
        prev_level = level
        ev.edges.append((t, len(stream)))
        item = await transition(pair, 9 * sp.bit, sp.glitch_max)
        if item is None:
            report.add("STUFF", "no transition for nine bit times")
            ev.end = now()
            return ev


class Port:
    def __init__(self, pair, time, ms=1e6, skew=0, speed="low"):
        self.pair, self.time, self.ms, self.skew = pair, time, ms, skew
        self.sp = get_speed(speed)
        self.errors = Report()
        self.sent = []
        self.next_offsets = None
        release(pair)

    async def send(self, raw, fault=None, offsets=None, eop=None):
        """offsets shifts selected bit boundaries in ns. D- can lag D+."""
        sp = self.sp
        if eop is None:
            eop = 2 * sp.bit
        if offsets is None:
            offsets, self.next_offsets = self.next_offsets, None
        self.sent.append(raw)
        states = encode(raw, fault, sp)
        prev = sp.j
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
            await delay(start + (i + 1) * sp.bit * self.time.scale + error - now())
        await self.eop(eop)

    async def eop(self, width=None):
        sp = self.sp
        if width is None:
            width = 2 * sp.bit
        drive(self.pair, SE0)
        await self.time.wait(width)
        drive(self.pair, sp.j)
        await self.time.wait(sp.bit)
        release(self.pair)

    async def read(self, bits=None):
        timeout = None if bits is None else bits * self.sp.bit * self.time.scale
        return await receive(self.pair, self.errors, self.time, timeout, self.sp)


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
        elif (typ, req, value, index, length) in ((1, 11, 0, 0, 0), (2, 1, 0, 0x81, 0)) and self.configuration:
            self.action, self.ctrl = ("restart", 0), b""        # SET_INTERFACE, CLEAR_FEATURE(ENDPOINT_HALT)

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
            elif req == "restart":
                self.toggle = 0
            else:
                self.configuration, self.toggle = value, 0
            self.action = self.ctrl = None
        elif ep == 0:
            self.ctrl = self.ctrl[8:]
            self.ctrl_toggle ^= 1

    def reply(self, raw):
        pid = raw[0]
        if pid == SOF:
            return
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
                    await self.time.wait(3 * self.sp.bit)
                    await self.send(response, fault)
            else:
                self.pending = self.out = None


class Host(Port):
    def __init__(self, *args, naks=1000, **kw):
        super().__init__(*args, **kw)
        self.address = self.toggle = self.retries = self.frame = 0
        self.naks, self.nak_limit = 0, naks
        self.due = None
        self.interval = 10

    async def reset(self):
        drive(self.pair, SE0)
        await self.time.wait(51 * self.ms)
        release(self.pair)
        self.address = self.toggle = self.frame = 0
        self.due = now() + 10 * self.sp.bit
        await self.sleep_ms(11)

    async def sleep_ms(self, frames):
        """Maintain frame phase across traffic and recovery periods."""
        for _ in range(frames):
            await delay(self.due - now())
            self.due += self.ms * min(self.time.scale, 1.0005)
            if self.sp is FULL:
                await self.send(sof(self.frame))
                self.frame = (self.frame + 1) & 0x7ff
            else:
                await self.eop()
            await self.time.wait(2 * self.sp.bit)

    def transaction_time(self, op, payload):
        # §11.3.3 allows a conservative prediction. Reserve a stuffed
        # token, data and handshake, three EOPs and both turnarounds
        # (including the wait after a damaged response) at the slowest rate.
        # Keep low-speed scheduling independent of the actual payload.
        size = self.sp.max_payload if op == IN or self.sp is LOW else len(payload)
        packet_bits = (32 + 32 + 8 * size + 16) * 7 / 6
        bits = packet_bits + 3 * 3 + 18 + 19
        # EOF1 and the low-speed prefix allowance are in full-speed bits.
        guard = 41 + (20 if self.sp is LOW else 0)
        budget = bits * self.sp.bit / (1 - self.sp.dev_tol) + guard * FULL.bit / (1 - .0005)
        return ceil(budget / 1000) * 1000

    async def transaction(self, op, ep, toggle, payload=b"", attempts=4, naks=None):
        bt = self.sp.bit
        margin = self.transaction_time(op, payload)
        if naks is None:
            naks = 0 if ep else self.nak_limit
        if naks < 0:
            raise ValueError("negative NAK limit")
        while attempts > 0:
            if self.due is not None and now() + margin >= self.due:
                # Raw fault injection can occupy several frame slots. Resume
                # on the original phase instead of sending overdue SOFs in a burst.
                if self.due < now():
                    period = self.ms * min(self.time.scale, 1.0005)
                    missed = ceil((now() - self.due) / period)
                    self.due += missed * period
                    self.frame = (self.frame + missed) & 0x7ff
                await self.sleep_ms(1)
                if now() + margin >= self.due:
                    raise ValueError("transaction cannot fit in a frame")
            await self.send(token(op, self.address, ep))
            if op != IN:
                await self.time.wait(2 * bt)
                await self.send(data(toggle, payload))
            ev = await self.read(18)
            if ev is not None:
                await self.time.wait((3 if ev.raw else 19) * bt)
            pid = ev.raw[0] if ev and ev.raw else None
            if pid == STALL:
                raise Stalled("endpoint stalled")
            if pid == NAK:
                self.naks += 1
                if op == SETUP:
                    raise ValueError("SETUP cannot be NAKed")
                if not naks:
                    if ep:
                        return None
                    raise TimeoutError("USB NAK budget exhausted")
                # Flow control leaves the error budget and toggle intact.
                naks -= 1
                if self.due is None:
                    await self.time.wait(self.ms)
                else:
                    await self.sleep_ms(1)
                continue
            if op != IN and pid == ACK:
                return b""
            if op == IN and pid in DATA:
                await self.send(bytes([ACK]))
                await self.time.wait(2 * bt)
                if pid == DATA[toggle]:
                    return ev.raw[1:-2]
            attempts -= 1
            if attempts:
                self.retries += 1
        raise TimeoutError("USB retry budget exhausted")

    async def control(self, typ, request, value, length, index=0, payload=b""):
        reading = bool(typ & 0x80) and length > 0
        if len(payload) != (0 if reading else length):
            raise ValueError("control payload does not match direction or wLength")
        body = struct.pack("<BBHHH", typ, request, value, index, length)
        await self.transaction(SETUP, 0, 0, body)
        result = b""
        toggle = 1
        if reading:
            while len(result) < length:
                chunk = await self.transaction(IN, 0, toggle)
                result += chunk
                toggle ^= 1
                if len(chunk) < 8:
                    break
            await self.transaction(OUT, 0, 1)
        else:
            for offset in range(0, length, 8):
                await self.transaction(OUT, 0, toggle, payload[offset:offset+8])
                toggle ^= 1
            if await self.transaction(IN, 0, 1) != b"":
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
    def __init__(self, pair, report, ms=1e6, receiver=False, edge_error=0, reset_ms=50,
                 speed="low", single_device=True, interfaces=None):
        """interfaces: {number: addresses of its endpoints}. None: interface 0 has all of them."""
        self.pair, self.report, self.ms = pair, report, ms
        self.sp = get_speed(speed)
        self.receiver, self.edge_error, self.reset_ms = receiver, edge_error, reset_ms
        self.single_device, self.interfaces = single_device, interfaces
        self.events, self.packets, self.keeps = [], [], []
        self.ready = self.previous = self.last_keep = None
        self.phase, self.toggles = None, {}
        self.addr = self.pending_addr = self.setup_req = None
        self.timer = None

    async def watchdog(self, start):
        slack = self.sp.eop_max + (0 if self.sp is LOW else 40 * self.sp.bit) + 1
        await delay(start + 1.0005 * self.ms + slack - now())
        if sense(self.pair) != SE0:
            self.report.add("KEEP", "no keep-alive or SOF for a frame")

    def arm(self, start):
        if self.timer:
            self.timer.cancel()
        self.timer = cocotb.start_soon(self.watchdog(start))

    def timing(self, ev, upstream):
        r, sp = self.report, self.sp
        edges = ev.edges
        if ev.skew > sp.skew_max:
            r.add("SKEW", f"crossing separation {ev.skew:.3f} ns")
        if len(edges) < 2:
            return sp.bit
        # Measure rate between same-direction edges so static rise/fall skew cancels.
        ref = edges[-1] if (len(edges) - 1) % 2 == 0 or len(edges) < 3 else edges[-2]
        elapsed = ref[0] - edges[0][0]
        n = ref[1]
        period = elapsed / n
        if not self.receiver:
            tol = sp.dev_tol if upstream else .0005
            margin = 2 * self.edge_error + .002
            if not n * sp.bit / (1 + tol) - margin <= elapsed <= n * sp.bit / (1 - tol) + margin:
                r.add("RATE", f"{sp.bit / period * (12 if sp is FULL else 1.5):.7f} Mbit/s")
        if (upstream or sp.eopt_both) and not self.receiver and ev.se0:
            dt = ev.se0 - edges[-1][0]
            if round(dt / sp.bit) == 1 and not sp.eopt[0] - .002 <= dt - sp.bit <= sp.eopt[1] + .002:
                r.add("EOPT", f"differential to SE0 error {dt - sp.bit:.3f} ns")
        if self.receiver:
            limits = sp.rx_up if upstream else sp.rx_down
        else:
            limits = sp.tx_up if upstream else sp.tx_down
        for span in (1, 2):
            for (a, i), (b, j) in zip(edges, edges[span:]):
                error = abs(b - a - (j-i) * sp.bit)
                if error > limits[span-1] + .002:
                    r.add("RXJ" if self.receiver else "TXJ", f"{span} span {error:.3f} ns")
        if not self.receiver:
            # Whole-packet driver jitter relative to recovered clock:
            # same-direction (even/odd) pairs within sp.drv[1], opposite-direction within sp.drv[0].
            res = [t - i * period for t, i in edges]
            evens, odds = res[0::2], res[1::2]
            if max(evens) - min(evens) > sp.drv[1] + .002 or max(odds) - min(odds) > sp.drv[1] + .002:
                r.add("TXJ", "paired whole-packet residual exceeds limit")
            if max(max(evens) - min(odds), max(odds) - min(evens)) > sp.drv[0] + .002:
                r.add("TXJ", "opposite-edge whole-packet residual exceeds limit")
        return period

    def restart(self, request):
        """Endpoints that go back to DATA0 when this request ends: (number, IN) of each, §§9.1.1.5, 9.4.5."""
        typ, req, value, index, length = request
        every = {(key >> 7, direction) for key, direction in self.toggles if key >> 7}
        if (typ, req, length) == (0, 9, 0):
            return every
        if (typ, req, length) == (1, 11, 0):
            addresses = None if self.interfaces is None else self.interfaces.get(index, ())
            return every if addresses is None else {(a & 15, bool(a & 0x80)) for a in addresses}
        if (typ, req, value, length) == (2, 1, 0, 0):
            return {(index & 15, bool(index & 0x80))}
        return set()

    def track(self, raw, end_time, gap=0):
        """gap: bit times since the packet before."""
        p = raw[0]
        if p == SOF:
            if self.phase in ("out", "host_ack"):
                self.report.add("ORDER", f"SOF interrupted {self.phase}")
            self.phase = None
            return
        if p in TOKENS:
            if self.phase in ("out", "host_ack"):
                self.report.add("ORDER", f"missing packet in {self.phase} before token")
            self.op = p
            self.key = int.from_bytes(raw[1:], 'little') & 2047
            self.phase = "in" if p == IN else "out"
            return
        if p in DATA and self.phase == "out" and gap >= T_MAX:
            self.phase = None                               # the device has given up: no answer
            return
        if p == ACK and self.phase == "host_ack" and gap > T_MIN:
            # The same for the ACK of its data. In between it may have given up or not, so any toggle is right.
            if gap < T_MAX:
                self.toggles[self.key, True] = None
            self.phase = None
            return
        if p in DATA and self.phase in ("in", "out"):
            if self.op == SETUP and len(raw) != 11:
                self.report.add("SIZE", f"SETUP data must be 8 bytes, got {len(raw) - 3}")
            key = (self.key, self.op == IN)
            expected = 0 if self.op == SETUP else self.toggles.get(key, 0)
            if expected is None:
                expected = DATA.index(p)
            if p != DATA[expected]:
                self.report.add("TOGGLE", f"expected DATA{expected}, got {p:02x}")
            if self.op == SETUP and len(raw) == 11:
                self.setup_req = struct.unpack("<BBHHH", raw[1:-2])
            self.next_toggle = 1 - expected
            self.phase = "host_ack" if self.op == IN else "device_ack"
            return
        if p == ACK and self.phase in ("host_ack", "device_ack"):
            if self.op == SETUP:
                for direction in (False, True):
                    self.toggles[self.key, direction] = 1
            else:
                self.toggles[self.key, self.op == IN] = self.next_toggle
                if self.op == IN and (self.key >> 7) == 0 and self.setup_req:
                    typ, req, val, idx, length = self.setup_req
                    if (typ, req, idx, length) == (0, 5, 0, 0) and val < 128:
                        self.pending_addr = (val, end_time + 2 * self.ms)
                    for endpoint, direction in self.restart(self.setup_req):
                        self.toggles[self.key & 127 | endpoint << 7, direction] = 0
                    self.setup_req = None
        elif p in (NAK, STALL) and self.phase in ("in", "device_ack"):
            if self.op == SETUP:
                self.report.add("ORDER", f"SETUP cannot return {p:02x}")
        else:
            self.report.add("ORDER", f"unexpected {p:02x} in {self.phase}")
        self.phase = None

    def observe(self, ev):
        self.events.append(ev)
        r, sp = self.report, self.sp
        if ev.kind == "reset":
            r.at_least("RESET", ev.end - ev.start, self.reset_ms * self.ms)
            self.ready = ev.end + 10 * self.ms
            self.last_keep = self.previous = self.phase = None
            self.addr, self.pending_addr, self.setup_req = 0, None, None
            self.toggles.clear()
            self.arm(ev.end)
            return
        if ev.se0:
            width = round(ev.end - ev.se0, 3)
            r.at_least("EOP", width, sp.eop_rx_min if self.receiver else sp.eop_min)
            if not self.receiver:
                r.at_most("EOP", width, sp.eop_max)
        if ev.kind == "keep":
            if self.previous is not None and (ev.start - self.previous) / sp.bit < 2 - .0001:
                r.add("TURN", f"keep-alive gap {(ev.start - self.previous) / sp.bit:.4f} BT")
            if self.phase in ("out", "host_ack"):
                r.add("ORDER", f"keep-alive interrupted {self.phase}")
            if self.last_keep is not None:
                error = abs(ev.start - self.last_keep - self.ms)
                r.at_most("KEEP", error, .0005 * self.ms + .002)
            self.keeps.append(ev.start)
            self.last_keep = ev.start
            self.arm(ev.start)
            self.phase = None
            self.previous = ev.end
            return
        if ev.kind == "se0":
            self.previous = ev.end
            return
        is_sof = bool(ev.raw and ev.raw[0] == SOF)
        if self.ready and ev.start < self.ready and not is_sof:
            r.add("RECOVER", "packet before reset recovery")
        token_start = bool(ev.raw and ev.raw[0] in TOKENS + (SOF,))
        upstream = not token_start and self.phase in ("in", "device_ack")
        period, gap = self.timing(ev, upstream), 0
        if self.previous is not None:
            gap = (ev.start - self.previous) / period
            if gap < 2 - .0001:
                r.add("TURN", f"gap {gap:.4f} BT")
            elif self.phase in ("in", "out", "host_ack", "device_ack") and not token_start and (
                    gap > 7.5001 or (upstream and gap >= 7.49999)):
                r.add("TURN", f"response after {gap:.4f} BT")
            elif token_start and self.phase in ("in", "device_ack", "corrupt_wait") and gap < 17.9999:
                r.add("TIMEOUT", f"new transaction after {gap:.4f} BT")
        if is_sof:
            if self.last_keep is not None:
                error = abs(ev.start - self.last_keep - self.ms)
                r.at_most("KEEP", error, .0005 * self.ms + .002)
            self.keeps.append(ev.start)
            self.last_keep = ev.start
            self.arm(ev.start)
        if upstream and self.single_device and self.addr is not None and ev.raw:
            if self.pending_addr and ev.start >= self.pending_addr[1]:
                self.addr, self.pending_addr = self.pending_addr[0], None
            allowed = {self.addr} | ({self.pending_addr[0]} if self.pending_addr else set())
            tok_addr = self.key & 127
            if tok_addr not in allowed:
                r.add("ADDR", f"device answered address {tok_addr}, expected {sorted(allowed)}")
        self.previous = ev.end
        if ev.raw:
            self.packets.append(ev.raw)
            self.track(ev.raw, ev.end, gap)
        else:
            self.phase = "corrupt_wait" if self.phase in ("in", "out", "device_ack") else None

    async def run(self):
        try:
            while True:
                self.observe(await receive(self.pair, self.report, speed=self.sp, dribble=self.receiver))
        finally:
            if self.timer:
                self.timer.cancel()
