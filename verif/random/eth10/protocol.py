"""10BASE-T: random sessions against IEEE 802.3, clauses 3, 4, 7 and 14. The rows are in PLAN.md.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/eth10

One end of the cable is the chip with its driver. The other one is `Line`, which sends any bits with any fault, and the decoder of
verif/devices/eth10, which looks at what the chip sends. Both directions have a list of the frames that have to come, in their order.
"""
import importlib.util
import os
import random
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("sessions", ROOT / "verif/random/common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)
sys.path.insert(0, str(ROOT / "examples/eth10"))

from bench import Chip
from common import delay
from devices.eth10 import device
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import eth10

BIT = 100                                       # ns
ERR = isa.sys_address("ERR")
SETTLE = 3_000                                  # ns from the moment when the host frees a buffer until the receiver is on for sure
PLANT = os.environ.get("QUARTET_PLANT", "")
PLANTS = {                                      # file, old text, new text
    "short_frame": ("eth10.s", "0 - 2 * WORDS - SHORTEST\n", "1 - 2 * WORDS - SHORTEST\n"),     # 63 bytes are enough
    "long_frame": ("eth10.s", "        st    r0, LU.CRCL\n        jmp   loop\n", "        jmp   loop\n"),      # a frame too long keeps its CRC
    "early_silence": ("eth10.v", ".LIMIT(7)", ".LIMIT(6)"),                                     # 7 clocks without an edge end a frame
}

PPM = [-100, 0, 100]
SIZES = {"1 to 4": (1, 4), "5 to 13": (5, 13), "14 to 59": (14, 59), "60 to 63": (60, 63), "64": 64, "65 to 127": (65, 127), "128 to 255": (128, 255),
         "256 to 1516": (256, 1516), "1517": 1517, "1518": 1518, "1519": 1519, "over 1519": (1520, 2100)}
GOOD_SIZES = {k: v for k, v in SIZES.items() if k in ("64", "65 to 127", "128 to 255", "256 to 1516", "1517", "1518")}
GAPS = {"47": 47, "48 to 60": (47.01, 60), "61 to 95": (60.01, 95.99), "96": 96, "97 to 200": (96.01, 200), "more": (200.01, 1e9)}
PREAMBLES = {"16 to 39": (16, 39), "40 to 50": (40, 50), "51 to 55": (51, 55), "56": 56, "57 to 160": (57, 160)}
BEFORE = ["nothing", "good", "bad", "pulse", "noise"]
PARTS = ["idle", "preamble", "data", "CRC", "end"]
CONTENT = ["random", "00", "FF", "55", "D5", "55 and D5", "AA", "a frame inside"]
FAULTS = ["CRC: one bit", "CRC: two bits", "CRC: many bits", "short", "short, bad CRC", "long", "cut", "half a bit", "start pattern"]
PLACES = ["preamble", "start pattern", "address", "type", "data", "CRC"]

SETTINGS = sessions.Group("eth10.settings", {
    "thread": [0, 1, 2, 3], "buffers": {"1": 1, "2": 2, "3 to 5": (3, 5), "more": (6, 99)},
    "longest_send": {"64": 64, "65 to 1517": (65, 1517), "1518": 1518}, "longest_receive": {"64": 64, "65 to 1517": (65, 1517), "1518": 1518},
    "chip_ppm": PPM, "ppm": PPM, "jitter": [0, 4, 8], "neighbours": [0, 1, 2, 3], "turn": sessions.TURN, "part": sessions.PART},
    crosses=[("chip_ppm", "ppm"), ("jitter", "ppm"), ("thread", "neighbours")])
TAKEN = sessions.Group("eth10.good frame in", {
    "size": GOOD_SIZES, "rest": [0, 1, 2, 3], "dribble": list(range(8)), "preamble": PREAMBLES, "gap": GAPS, "before": BEFORE, "content": CONTENT,
    "address": ["own", "broadcast", "group", "other"], "length": ["type", "length", "wrong length"], "chip": PARTS, "jitter": [0, 4, 8], "ppm": PPM,
    "phase": list(range(16))},
    crosses=[("gap", "before"), ("rest", "dribble"), ("preamble", "jitter"), ("size", "ppm"), ("size", "jitter"), ("size", "gap")])
BAD = sessions.Group("eth10.bad frame in", {
    "fault": FAULTS, "place": PLACES, "size": SIZES, "dribble": list(range(8)), "before": BEFORE, "chip": PARTS, "phase": list(range(16))},
    crosses=[("fault", "size"), ("fault", "place"), ("fault", "dribble"), ("fault", "before")])
NOISE = sessions.Group("eth10.noise", {"what": ["pulse under 60 ns", "pulse of 60 to 200 ns", "pulse over 200 ns", "2 edges", "3 edges", "4 edges", "under 2 MHz"],
                                       "before": BEFORE}, crosses=[("what", "before")])
SENT = sessions.Group("eth10.frame out", {
    "given": {"0 to 13": (0, 13), "14 to 59": (14, 59), "60": 60, "61 to 1513": (61, 1513), "1514": 1514}, "rest": [0, 1, 2, 3],
    "pause": {"under 200 bits": (0, 200), "later": (200.01, 1e9)}, "line": PARTS, "content": CONTENT[:-1],
    "after": ["another", "the same", "a part of it is the same"]},
    crosses=[("given", "pause"), ("rest", "pause"), ("given", "after"), ("after", "pause")])
ROOM = sessions.Group("eth10.room", {"what": ["buffer free", "maybe", "no room, not given"]})
LINK = sessions.Group("eth10.link", {"what": ["no link at the start", "by a frame", "by pulses", "kept", "lost", "pulses too close", "pulse of ours"]})
HOST = sessions.Group("eth10.host", {"what": ["frame too long for send", "receive, nothing there", "receive", "status"]})


def ns():
    return device.now()


@dataclass
class Item:
    """One frame on the line, as it is sent."""
    frame: bytes                                # with its CRC, before the fault
    bits: list                                  # from the first bit of the preamble to the last extra one
    preamble: int
    gap: float
    dribble: int = 0
    fault: str = ""
    place: str = "data"
    wrong_half: int | None = None               # this half of a bit has the wrong level
    cut: int | None = None                      # silence after so many bits


class Line:
    """The other end of the cable. It has a clock of its own, and its edges move by the jitter."""

    def __init__(self, pair, rng, ppm, jitter):
        self.pair, self.rng, self.scale, self.jitter = pair, rng, 1 / (1 + ppm * 1e-6), jitter
        self.end = self.start = -1e9            # of the last frame or noise
        self.active = None                      # the Item that is being sent
        device.drive(pair, 0)

    def part(self):
        if not self.active:
            return "idle"
        bit, item = (ns() - self.start) / BIT, self.active
        return "preamble" if bit < item.preamble + 8 else "CRC" if len(item.bits) - 32 <= bit < len(item.bits) else "data" if bit < len(item.bits) else "end"

    async def until(self, time):
        if time - ns() > .001:
            await delay(time - ns())

    async def wait(self, gap):
        await self.until(self.end + gap * BIT * self.scale)

    async def levels(self, halves):
        """One level for each half of a bit. Every edge has an error of its own."""
        start, last, half, rng = self.start, 0, 50 * self.scale, self.rng
        for i, level in enumerate(halves):
            if level != last:
                shift = 0 if not self.jitter or not i else rng.choice((-1, 1)) * self.jitter if rng.random() < .5 else rng.uniform(-self.jitter, self.jitter)
                await self.until(start + i * half + shift)
                device.drive(self.pair, level)
                last = level
        await self.until(start + len(halves) * half)
        return last

    async def send(self, item):
        await self.wait(item.gap)
        halves = [level for bit in item.bits for level in ((-1, 1) if bit else (1, -1))]
        if item.wrong_half is not None:
            halves[item.wrong_half] *= -1
        if item.cut is not None:
            halves = halves[:2 * item.cut]
        self.start, self.active = ns(), item
        last = await self.levels(halves)
        self.end = ns()
        if item.cut is None:
            # TP_IDL: 250 ns from the last edge. After a 1 the line is already high for half a bit
            device.drive(self.pair, 1)
            await delay(self.rng.choice((250, 300, 350)) - (50 if last > 0 else 0))
        device.drive(self.pair, 0)
        self.active = None

    async def pulses(self, widths):
        """High and low in turn, for so many ns each."""
        level = 1
        for width in widths:
            device.drive(self.pair, level)
            await delay(width)
            level = -level if len(widths) > 1 else 0
        device.drive(self.pair, 0)
        self.end = ns()


def bits_of(data):
    return [v >> i & 1 for v in data for i in range(8)]


def body(rng, size, content, to=None):
    """A frame of `size` bytes without its CRC."""
    fill = {"random": lambda: rng.randbytes(size), "00": lambda: bytes(size), "FF": lambda: b"\xff" * size, "55": lambda: b"\x55" * size, "D5": lambda: b"\xd5" * size,
            "AA": lambda: b"\xaa" * size, "55 and D5": lambda: bytes(rng.choice((0x55, 0x55, 0x55, 0xD5)) for _ in range(size))}
    if content == "a frame inside":
        inner = b"\x55" * 7 + b"\xd5" + (w := rng.randbytes(60)) + device.fcs(w)
        data = rng.randbytes(14) + inner
        data = (data + rng.randbytes(size))[:size]
    else:
        data = fill[content]()
    return ((to or b"") + data)[:size]


class Rig:
    def __init__(self, dut, s, c):
        self.s, self.rng, self.c, self.cover = s, s.rng, c, s.cover
        self.chip = Chip(dut, {"ui3": 0, "ui4": 1, "uio0": 2, "uio1": 3}, ppm=c["chip_ppm"])      # ui4 is only a name for the negative wire
        self.board = Board()
        self.port = eth10.add(self.board, threads=(c["thread"],), pages=c["pages"], longest_send=c["longest_send"], longest_receive=c["longest_receive"])
        free = [n for n in range(4) if not c["thread"] <= n <= c["thread"] + c["pages"]]
        sessions.busy_neighbours(self.board, assemble, free[:c["neighbours"]])
        self.net = eth10.Ethernet(None, self.port)
        self.waiting = []                       # [frame, must it come] of the line, in their order
        self.freed = 0                          # when the host freed a buffer the last time
        self.out, self.last_out = [], -1e9      # frames that the chip has to send: (bytes with CRC, what the coverage wants)
        self.given = b"", None                  # the last one of them, without padding and CRC
        self.damaged = [0, 0]                   # how many the chip has to count: at least, at most
        self.before, self.linked = "nothing", False     # linked: None when both are right
        self.up = -1e9                          # when the link came
        self.sign = self.noise = -1e9           # the last thing that keeps the link for sure, and the last one that may keep it
        self.row = 0                            # link pulses in a row
        self.failed, self.failure = Event(), None

    async def __aenter__(self):
        for pin, wire in self.chip.routes.items():
            if wire < 4:
                self.chip.pull(pin, 0)
        await self.chip.__aenter__()
        pairs = [tuple(self.chip.wire(pin, 0) for pin in ("ui3", "ui4")), tuple(self.chip.wire(pin) for pin in ("uio0", "uio1"))]
        self.line = Line(pairs[0], self.rng, self.c["ppm"], self.c["jitter"])
        self.checker = device.Checker(pairs, self.chip.report)
        await self.chip.host(self.board.plan().apply)
        self.spawn(self.checker.watch(1))
        await delay(20_000)
        return self

    async def __aexit__(self, *error):
        return await self.chip.__aexit__(*error)

    def spawn(self, coro):
        async def guarded():
            try:
                return await coro
            except Exception as error:
                self.failure = self.failure or error
                self.failed.set()
        return self.chip.spawn(guarded())

    def fail(self, text):
        raise AssertionError(f"at {ns():.0f} ns: {text}")

    async def host(self, function):
        """function(net), in the computer of the user."""
        def call(link):
            self.net.link = link
            return function(self.net)
        return await self.chip.host(call)

    def chip_part(self):
        burst = self.checker.active[1]
        if not burst:
            return "idle"
        bit, size = (ns() - burst.start) / BIT, 64 + 8 * len(self.out[0][0]) if self.out else 0
        return "preamble" if bit < 64 else "data" if bit < size - 32 else "CRC" if bit < size else "end"

    # ---- line to chip
    async def send(self, item):
        c, line, size = self.c, self.line, len(item.frame)
        await line.wait(item.gap)
        full = len(self.waiting) + (ns() - self.freed < SETTLE)
        sure = full < len(self.port.buffers)
        chip, real = self.chip_part(), (ns() - line.end) / BIT / line.scale
        phase = int((ns() * 1000 - self.chip.start_ps) / self.chip.period % 4 * 4)
        self.s.note(f"{ns():.0f} {size} bytes, gap {real:.1f}, preamble {item.preamble}, {item.dribble} extra bits, "
                    f"{item.fault or 'good'}{' in ' + item.place if item.fault else ''}, {full} buffers in use" + (f", half {item.wrong_half}" if item.wrong_half else "") +
                    (f", cut {item.cut}" if item.cut else ""))
        if not item.fault:
            self.waiting.append([item.frame, sure])
            self.cover(ROOM, what="buffer free" if sure else "maybe")
        elif item.fault == "half a bit":
            # A receiver may find its clock again before the start pattern. And when it has read that bit right from the other half, all the
            # data and the CRC are right, so the frame is valid: 3.4 only knows its length, its octets and its CRC
            self.waiting.append([item.frame, False])
        await line.send(item)
        before, self.before = self.before, "bad" if item.fault else "good"
        maybe = item.fault == "half a bit"
        begun = not maybe and item.place not in ("preamble", "start pattern")     # the start pattern was there, so the chip knows that a frame began
        if not item.fault:
            if sure:
                self.up = self.up if self.linked else ns()
                self.linked, self.sign = True, ns()
                self.cover(LINK, what="by a frame")
            elif not self.linked:
                self.linked = None
            i = item.info
            self.cover(TAKEN, size=size, rest=size % 4, dribble=item.dribble, preamble=item.preamble, gap=min(real, 1e6) if real > 96.005 else item.gap, before=before,
                       content=i["content"], address=i["address"], length=i["length"], chip=chip, jitter=c["jitter"], ppm=c["ppm"], phase=phase)
        else:
            self.cover(BAD, fault=item.fault, place=item.place, size=size, dribble=item.dribble, before=before, chip=chip, phase=phase)
            if sure and begun:
                self.damaged[0] += 1
            if maybe and not self.linked:
                self.linked = None                              # it may be good all the same, and then it makes the link
        self.noise, self.row = ns(), 0
        # A receiver that goes on in the middle of a frame can find a start pattern in the data, so it may count more than one
        self.damaged[1] += 0 if not item.fault and sure else 1 if sure and item.fault not in ("half a bit", "start pattern") else 20

    async def noise_burst(self, rng):
        line, kind = self.line, rng.choice(("pulse", "pulse", "edges", "edges", "slow"))
        await line.wait(rng.choice((96, 150, 400)))
        if kind == "pulse":
            widths = [rng.choice((20, 40, 59, 60, 100, 150, 200, 201, 400, 1000))]
            what = "pulse under 60 ns" if widths[0] < 60 else "pulse of 60 to 200 ns" if widths[0] <= 200 else "pulse over 200 ns"
        elif kind == "edges":
            widths = [rng.choice((30, 50, 70, 100, 130)) for _ in range(rng.randrange(2, 5) - 1)]
            what = f"{len(widths) + 1} edges"
        else:
            widths, what = [rng.choice((260, 300, 500))] * rng.randrange(3, 12), "under 2 MHz"
        self.s.note(f"{ns():.0f} noise {widths}")
        await line.pulses(widths)
        self.cover(NOISE, what=what, before=self.before)
        self.before, self.noise, self.row = "pulse" if what == "pulse of 60 to 200 ns" else "noise", ns(), 0
        if not self.linked:
            self.linked = None

    async def link_pulses(self, count, distance):
        """count pulses, so many ms one from the other."""
        self.s.note(f"{ns():.0f} {count} link pulses, {distance} ms one from the other")
        for i in range(count):
            await delay(distance * 1e6 if i or ns() - self.noise < distance * 1e6 else 1e5)
            right = self.row and 7 <= (ns() - self.noise) / 1e6 <= 25
            await self.line.pulses([self.rng.choice((60, 100, 100, 200))])
            self.noise, self.before = ns(), "pulse"
            self.row = self.row + 1 if right or not self.row else 1
            if self.linked:
                if right:
                    self.sign = ns()                    # it keeps the link
            elif self.row >= 10:
                self.linked, self.sign, self.up = True, ns(), ns()
                self.cover(LINK, what="by pulses")
            elif self.row >= 2:
                self.linked = None                      # the link comes back after 2 to 10 of them: 14.2.1.7
            if distance < 2:
                self.cover(LINK, what="pulses too close")

    def check_link(self, link, begun):
        """begun: when the host began to ask."""
        if begun - self.noise > 150e6 and self.linked is not False:
            self.linked = False
            self.cover(LINK, what="lost")
        if self.linked is False and ns() - self.noise > 1e5:
            if link:
                self.fail("the chip says that there is a link")
            if self.noise < 0:
                self.cover(LINK, what="no link at the start")
        elif self.linked and ns() - self.sign < 50e6 and begun - self.up > SETTLE:
            if not link:
                self.fail("the chip says that there is no link")
            self.cover(LINK, what="kept")

    # ---- chip to host
    def came(self, frame):
        self.s.note(f"{ns():.0f} the host takes {len(frame) + 4} bytes {frame[:8].hex()}, waiting: {[(len(f), must) for f, must in self.waiting]}")
        while self.waiting:
            right, must = self.waiting.pop(0)
            if right[:-4] == frame:
                return
            if must:
                self.fail(f"lost a frame of {len(right)} bytes, {right[:20].hex()}... The next one is {frame[:20].hex()}..., {len(frame) + 4} bytes")
            self.cover(ROOM, what="no room, not given")
        self.fail(f"the driver gives a frame that was not good on the line: {len(frame) + 4} bytes, {frame[:20].hex()}...")

    async def receive(self):
        frame = await self.host(lambda net: net.receive())
        self.cover(HOST, what="receive" if frame is not None else "receive, nothing there")
        if frame is None:
            return False
        self.came(frame)
        self.freed = ns()
        return True

    # ---- host to chip to line
    async def give(self, rng, size=None):
        longest = self.c["longest_send"] - 4
        given = size
        size = min(longest, rng.choice((rng.randrange(14), rng.randrange(14, 60), 59, 60, 61, longest, longest, longest - 1, rng.randrange(min(61, longest), longest + 1), rng.randrange(60, 64))))
        if self.c["brief"]:
            size = min(size, rng.randrange(60, 200))
        if self.c["full"] and rng.random() < .5:
            size = longest
        size = size if given is None else min(given, longest)
        content = rng.choice(CONTENT[:-1])
        frame = body(rng, size, content, rng.randbytes(12) + b"\x88\xb5")       # a type that the checker does not look into
        # The driver only writes the words that are not in the chip yet, so a frame that is like the one before is a case of its own.
        # It is also the only one that follows quickly: the others have to come through SPI first.
        after, (old, old_content) = "another", self.given
        if given is None and old and rng.random() < .4:
            frame, size, content, after = old, len(old), old_content, "the same"
            if rng.random() < .5:
                at = rng.choice((0, rng.randrange(size), size - 1))
                frame, after = old[:at] + bytes([old[at] ^ 1 << rng.randrange(8)]) + old[at + 1:], "a part of it is the same"
        self.given = frame, content
        raw = frame.ljust(60, b"\0")
        self.out.append((raw + device.fcs(raw), dict(given=size, rest=len(raw) % 4, content=content, after=after)))
        self.s.note(f"{ns():.0f} the user sends {size} bytes")
        await self.host(lambda net: net.send(frame))

    async def outgoing(self):
        """What the decoder has seen against what the user gave. It also looks at the gap, the rate and the end of each frame."""
        done = 0
        while True:
            if len(self.checker.frames) == done:
                await delay(2_000)
                if self.chip.report.violations:
                    self.fail(f"on the wire of the chip: {self.chip.report.violations[0]}")
                continue
            (_, raw), start = self.checker.frames[done], self.checker.times[done]
            done += 1
            if not self.out:
                self.fail(f"the chip sends a frame that nobody gave it: {raw[:20].hex()}...")
            right, info = self.out.pop(0)
            if raw != right:
                self.fail(f"the chip sends {len(raw)} bytes {raw[:20].hex()}..., and the user gave {len(right)} bytes {right[:20].hex()}...")
            self.cover(SENT, **info, pause=max(0, min((start - self.last_out) / BIT, 1e6)), line=self.line.part())
            self.last_out = start + (64 + 8 * len(raw)) * BIT


def make(rng, c):
    """A frame for the chip with everything that can be wrong in it."""
    longest = c["longest_receive"]
    fault = rng.choice(FAULTS) if rng.random() < c["faults"] else ""
    top = min(longest, 300) if c["brief"] and rng.random() < .9 else longest
    size = min(longest, rng.choice((64, 64, rng.randrange(64, min(longest, 70) + 1), rng.randrange(64, top + 1), top, max(64, top - 1))))
    if c["full"] and rng.random() < .7:
        size = rng.choice((longest, max(64, longest - 1)))
    if fault.startswith("short"):
        size = rng.choice((rng.randrange(1, 5), rng.randrange(5, 14), rng.randrange(14, 60), rng.randrange(60, 64), 63))
    elif fault == "long":
        size = rng.choice((longest + 1, longest + 2, longest + rng.randrange(1, 40), rng.randrange(longest + 1, max(longest + 2, min(2001, longest * 2)))))
    content = rng.choice(CONTENT) if not fault and size >= 90 else rng.choice(CONTENT[:-1])
    address = rng.choice(("own", "broadcast", "group", "other"))
    to = {"own": bytes.fromhex("020000000001"), "broadcast": b"\xff" * 6, "group": bytes.fromhex("01005e") + rng.randbytes(3), "other": bytes.fromhex("0200") + rng.randbytes(4)}[address]
    length = rng.choice(("type", "length", "wrong length"))
    field = {"type": rng.choice((0x0800, 0x0806, 0x88B5, 0x86DD, 0xFFFF)), "length": max(0, size - 18), "wrong length": rng.randrange(1501)}[length]
    raw = body(rng, max(0, size - 4), content, to + rng.randbytes(6) + field.to_bytes(2, "big"))
    frame = (raw + device.fcs(raw))[-size:] if size < 4 else raw + device.fcs(raw)
    gaps = (47, 47, rng.uniform(47.1, 60), rng.uniform(61, 95)) if c["repeater"] else ()
    item = Item(frame, [], rng.choice((56, 56, 56, rng.randrange(51, 56), rng.randrange(40, 51), rng.randrange(16, 40), rng.randrange(57, 161))),
                rng.choice((*gaps, 96, 96, 96, rng.uniform(97, 200), rng.uniform(200, c["pause"]))), rng.choice((0, 0, rng.randrange(8))), fault)
    item.info = dict(content=content, address=address, length=length)
    # ETH-1: the receiver is ready so many bits after the end of a frame, and the start pattern has to come later. Measured in verif/random/limits/eth10.
    # Without this limit every session with short preambles loses frames, and the standard has no shortest preamble (4.2.9).
    item.gap = max(item.gap, (147 if c["sends"] else 82) - item.preamble)
    lead = [(item.preamble - 1 - i) % 2 for i in range(item.preamble)]
    data = bits_of(frame)
    start, n = item.preamble + 8, len(data)
    where = lambda bit: "preamble" if bit < item.preamble else "start pattern" if bit < start else "CRC" if bit >= start + n - 32 else \
        "address" if bit < start + 96 else "type" if bit < start + 112 else "data"
    if fault.startswith("CRC") or fault == "short, bad CRC":
        count = {"CRC: two bits": 2, "CRC: many bits": rng.randrange(3, 30)}.get(fault, 1)
        first = rng.randrange(rng.choice((96, 112, n, n))) if n > 112 else rng.randrange(n)
        if rng.random() < .3:
            first = rng.randrange(max(0, n - 32), n)
        for i in range(count):
            data[(first + i * rng.choice((1, 7))) % n if i else first] ^= 1
        if device.zlib.crc32(packed(data)[:-4]) == int.from_bytes(packed(data)[-4:], "little"):
            data[first] ^= 1                                    # two changes of the same bit
        item.place = where(start + first)
    item.bits = lead + bits_of(b"\xd5") + data + [rng.getrandbits(1) for _ in range(item.dribble)]
    if fault == "cut":
        item.cut = rng.choice((rng.randrange(1, item.preamble), rng.randrange(item.preamble, start), rng.randrange(start + 8, start + 112), rng.randrange(start + 8, start + n - 8),
                               start + n - rng.randrange(8, 33)))
        item.place, item.dribble = where(item.cut), 0
    elif fault == "half a bit":
        item.wrong_half = rng.choice((rng.randrange(2, 2 * item.preamble), rng.randrange(2 * item.preamble, 2 * start), rng.randrange(2 * start, 2 * start + 224), rng.randrange(2 * start, 2 * (start + n)), 2 * (start + n) - rng.randrange(1, 65)))
        item.place = where(item.wrong_half // 2)
    elif fault == "start pattern":
        item.bits[item.preamble + rng.randrange(8)] ^= 1
        item.place = "start pattern"
    return item


def packed(data):
    return bytes(sum(b << i for i, b in enumerate(data[j:j + 8])) for j in range(0, len(data), 8))


def plant():
    """One of PLANTS, which the sessions must find. The driver takes its program and its eFPGA from a copy."""
    if eth10.HERE == ROOT / "examples/eth10":
        name, old, new = PLANTS[PLANT]
        folder = Path(tempfile.mkdtemp())
        for file in ("eth10.s", "eth10.v"):
            text = (eth10.HERE / file).read_text()
            if file == name:
                assert text.count(old) == 1, f"{name} has changed, and this planted error does not fit any more"
                text = text.replace(old, new)
            (folder / file).write_text(text)
        eth10.HERE = folder


def settings(s):
    rng = s.rng
    while True:
        thread, pages = rng.randrange(4), rng.randrange(4)
        c = dict(thread=thread, pages=pages, longest_send=rng.choice((64, 128, 1518, 1518, rng.randrange(65, 1518))),
                 longest_receive=rng.choice((64, 128, 1516, 1517, 1518, 1518, 1518, rng.randrange(65, 1518))))
        try:
            eth10.add(Board(), threads=(thread,), **{k: c[k] for k in ("pages", "longest_send", "longest_receive")})
            break
        except (eth10.EthernetError, ValueError):
            pass                                                # it does not fit
    full = max(c["longest_send"], c["longest_receive"]) > 1500 and rng.random() < .2        # the longest frames, one way or the other: both do not fit. Rare by chance, because they take long
    repeater = rng.random() < .35                               # the gap is shorter behind one, and then nobody sends at the same time
    return dict(c, neighbours=rng.choice((0, 0, 1, 2, 3)), chip_ppm=rng.choice(PPM), ppm=rng.choice(PPM), jitter=rng.choice((0, 4, 8)), repeater=repeater,
                faults=rng.choice((0, .2, .5, .7 if full else .5)), noise=rng.choice((0, 0, .1, .3)), pause=rng.choice((300, 1000, 10_000)), brief=not full and rng.random() < .7, full=full,
                items=rng.randrange(5, 15 if full else 40), sends=0 if repeater else rng.choice((0, 5, 20)), slow=rng.choice((1_000, 30_000, 30_000, 400_000)),
                link=rng.choice(("", "", "", "", "pulses", "close", "lost")))


async def incoming(rig, rng):
    c = rig.c
    total = 0
    for _ in range(c["items"]):
        while rng.random() < c["noise"]:
            await rig.noise_burst(rng)
        item = make(rng, c)
        await rig.send(item)
        total += len(item.frame)
        if total > 12_000:                                      # enough for one session
            break


async def computer(rig, rng, done):
    """The user's program: one call after the other, with pauses."""
    c, sends = rig.c, rig.c["sends"]
    while sends or not done.is_set():
        what = rng.random()
        if sends and what < .5:
            await rig.give(rng)
            sends -= 1
            if sends and rng.random() < .4:                     # a long one, and a shorter one that is ready before the long one has ended
                await rig.give(rng, rng.choice((1514, 600)))
                await rig.give(rng, rng.choice((rng.randrange(14), rng.randrange(14, 60), 60, rng.randrange(61, 300))))
                sends -= 1
        elif what < .9:
            while await rig.receive() and rng.random() < .7:
                pass
        elif what < .95:
            begun = ns()
            status = await rig.host(lambda net: net.status())
            rig.cover(HOST, what="status")
            rig.check_link(status.link, begun)
        if rng.random() < .5:
            await delay(1 + rng.random() * c["slow"])


async def traffic(rig):
    c, rng = rig.c, rig.rng
    status = await rig.host(lambda net: net.status())
    rig.check_link(status.link, ns())
    if rng.random() < .2:
        try:
            await rig.host(lambda net: net.send(bytes(c["longest_send"] - 3)))
        except eth10.EthernetError:
            rig.cover(HOST, what="frame too long for send")
        else:
            rig.fail("the driver took a frame that is too long")
    if c["link"] == "pulses":
        await rig.link_pulses(rng.randrange(2, 13), rng.choice((8, 12, 16, 24)))
    elif c["link"] == "close":
        await rig.link_pulses(rng.randrange(3, 20), rng.choice((.3, 1, 1.9)))
    begun = ns()
    rig.check_link((await rig.host(lambda net: net.status())).link, begun)
    done = Event()
    user = rig.spawn(computer(rig, random.Random(rng.random()), done))
    await incoming(rig, random.Random(rng.random()))
    done.set()
    await user
    await quiet(rig)
    if c["link"] == "lost":
        pause = rng.choice((30, 160))
        rig.s.note(f"{ns():.0f} silence for {pause} ms")
        await delay(pause * 1e6)
        begun = ns()
        rig.check_link((await rig.host(lambda net: net.status())).link, begun)
        await rig.send(make(rng, dict(c, faults=0, pause=300)))
        await quiet(rig)


async def quiet(rig):
    """Both directions come to rest. Nothing is missing, and the chip has counted right."""
    await delay(200 * BIT)
    while await rig.receive():
        pass
    if left := [frame for frame, must in rig.waiting if must]:
        rig.fail(f"{len(left)} frames did not come, the first one has {len(left[0])} bytes: {left[0][:20].hex()}...")
    rig.waiting.clear()
    for _ in range(3000):
        if not rig.out:
            break
        await delay(1_000)
    else:
        rig.fail(f"the chip has not sent {len(rig.out)} frames")
    await delay(1_000)
    begun = ns()
    status = await rig.host(lambda net: net.status())
    rig.check_link(status.link, begun)
    low, high = rig.damaged
    if not low <= status.damaged <= high:
        rig.fail(f"the chip has counted {status.damaged} damaged frames, and there were {low}" + (f" to {high}" if high > low else ""))
    if (errors := await rig.chip.read(0, ERR, 2)) != [0, 0]:
        rig.fail(f"error flags of the chip {errors}")


async def session(dut, s):
    if PLANT:
        plant()
    c = settings(s)
    s.note(f"settings {c}")
    async with Rig(dut, s, c) as rig:
        rig.chip.spawn(s.watch(rig.chip))
        s.cover(SETTINGS, **{k: c[k] for k in ("thread", "longest_send", "longest_receive", "chip_ppm", "ppm", "jitter", "neighbours")}, buffers=len(rig.port.buffers),
                turn=int(s.phase), part=s.phase % 1)
        rig.spawn(rig.outgoing())
        body_ = rig.spawn(traffic(rig))
        await First(body_.complete, rig.failed.wait())
        if rig.failure:
            s.note(f"settings {c}")
            raise rig.failure
        if any(side == 1 for side, _ in rig.checker.pulses):
            s.cover(LINK, what="pulse of ours")
        rig.chip.report.clean()


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "eth10", session, limit_ms=600)
