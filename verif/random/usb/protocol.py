"""Random sessions of the USB low speed keyboard. One seed gives a whole session: see PLAN.md for the requirements (U-xx) and README.md for how
to run it.

The other end is a host that does what a good host does, and at times what no good host would do. It sends each packet from a list of bits,
so it can damage any of them. `reference.py` was written from the standard and says for each packet which answers are right: silence too.
The form of our packets (rate, jitter, end, turn-around) is measured against chapter 7.
"""
import importlib.util
import struct
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.task import resume
from cocotb.triggers import Event, First, Timer

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("sessions", HERE.parent / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)
PLANT = sessions.PLANT
sys.path.insert(0, str(ROOT / "examples/usb"))

from bench import Chip
from common import delay
from devices.usb import device as dev
from quartet.asm import assemble
from quartet.board import Board

import usb
from reference import ACK, DATA, DATA0, DATA1, IN, NAK, NAMES, OPEN, OUT, SETUP, STALL, Answers, Device, Packet, data_bits, octets, stuffed, token_bits, unspecified

BIT = 2000 / 3                          # ns
J, K, SE0 = (0, 1), (1, 0), (0, 0)      # D+, D-
SPI_BIT = 125                           # ns: 8 MHz

# ---- bins
STATES = ["default", "address", "configured"]
STAGES = ["none", "in", "out", "status in", "done", "over", "refused"]
KINDS = ["SETUP", "OUT", "IN", "DATA0", "DATA1", "ACK"]
GOOD = ["none", "one bit more before the end"]
DAMAGE = ["PID", "CRC", "stuffing", "byte missing", "byte more", "part of a byte", "cut, then idle", "cut, then end"]
ANSWERS = ["silence", "data", "empty data", "ACK", "NAK", "STALL"]
SETTINGS = sessions.Group("usb.settings", {
    "thread": [0, 1, 2, 3], "neighbours": [0, 1, 2, 3], "chip_ppm": {"-14900": -14900, "slower": (-14899, -1), "0": 0, "faster": (1, 14899), "14900": 14900}, "host_ppm": [-500, 0, 500],
    "jitter": ["none", "half", "full"], "hz": {"60 MHz": 60_000_000, "to 58.5 MHz": (58_400_000, 60_000_000), "to 51 MHz": (50_900_000, 58_400_000)}, "pins": ["next to each other", "apart"], "turn": sessions.TURN,
    "part": sessions.PART}, crosses=[("chip_ppm", "jitter"), ("neighbours", "thread"), ("jitter", "turn")])
PACKET = sessions.Group("usb.packet", {
    "kind": KINDS, "damage": GOOD + DAMAGE, "state": STATES, "stage": STAGES, "phase": list(range(16)),
    "pause": {"2 bits": (1.99, 2.01), "to 7": (2.01, 7.5), "to 17": (7.5, 17.5), "more": (17.5, 1e9)}},
    crosses=[("kind", "damage"), ("damage", "state"), ("damage", "stage"), ("kind", "phase"), ("kind", "pause")])
END = sessions.Group("usb.end of a packet", {"width": {"670 to 800 ns": (670, 800), "to 1250": (800, 1250), "to 1400": (1250, 1400), "to 1500": (1400, 1500)},
                                            "kind": KINDS}, crosses=[("kind", "width")])
EDGE = sessions.Group("usb.both lines low in an edge", {"width": {"0": 0, "to 100 ns": (.1, 100), "to 210 ns": (100, 210)}})
BITS = sessions.Group("usb.bit that is wrong", {"kind": ["PID", "token", "data"], "bit": list(range(8))}, crosses=[("kind", "bit")])
STUFF = sessions.Group("usb.stuff bits", {"where": ["token", "data", "CRC16", "last bit of all"], "from": ["host", "device"]}, crosses=[("where", "from")])
TOKEN = sessions.Group("usb.token", {"pid": ["SETUP", "OUT", "IN"], "address": ["ours", "0", "one bit different", "another"],
                                     "endpoint": {"0": 0, "1": 1, "2 to 15": (2, 15)}},
                       crosses=[("pid", "endpoint"), ("pid", "address")])
FOREIGN = sessions.Group("usb.PID that is not for us", {"pid": [pid for pid in range(16)], "when": ["idle", "in place of the data", "in place of the ACK"]},
                         crosses=[("pid", "when")])
ANSWER = sessions.Group("usb.answer", {"to": ["IN", "DATA0", "DATA1"], "answer": ANSWERS, "stage": STAGES, "state": STATES}, crosses=[("to", "answer"), ("stage", "answer"), ("state", "answer")])
TOLERATED = sessions.Group("usb.tolerated", {"fault": list(OPEN)})
LATENCY = sessions.Group("usb.turn-around", {"bits": {"2 to 4": (2, 4), "4 to 5": (4, 5), "5 to 6": (5, 6), "6 to 6.5": (6, 6.5), "over 6.5, fixed cable": (6.5, 7.7)}, "answer": ANSWERS[1:]},
                         crosses=[("bits", "answer")])
LOST = sessions.Group("usb.handshake that is lost", {
    "whose": ["device", "host"], "stage": ["setup", "in", "last in", "out", "status in", "status out", "interrupt"], "times": [1, 2, 3], "then": ["again", "goes on"]},
    crosses=[("whose", "stage")])
REQUESTS = ["device descriptor", "configuration descriptor", "string descriptor", "HID descriptor", "report descriptor", "other descriptor",
            "get status", "get status of the endpoint", "set address", "set configuration 0", "set configuration 1", "set configuration, other",
            "get configuration", "get interface", "set interface", "halt", "clear halt", "get report", "get lights", "set lights", "get idle", "set idle",
            "get protocol", "set protocol", "unknown"]
REQUEST = sessions.Group("usb.request", {"name": REQUESTS, "state": STATES, "answer": ["taken", "refused"]}, crosses=[("name", "state"), ("name", "answer")])
LENGTH = sessions.Group("usb.wLength", {"against": ["0", "less", "equal", "more"], "packets": {"1": 1, "2": 2, "3 or more": (3, 99)}, "full": [False, True]},
                        crosses=[("against", "full")])
CUT = sessions.Group("usb.transfer that is not finished", {"stage": ["setup", "in", "out", "status"], "then": ["another request", "reset", "suspend", "other packets"]},
                     crosses=[("stage", "then")])
RESET = sessions.Group("usb.both lines low", {"time": {"1.5 to 2.4 us": (1_500, 2_400), "2.6 to 10 us": (2_600, 10_000), "10 us to 10 ms": (10_000, 9_999_000),
                                                       "10 ms or more": (10_000_000, 20_000_000)},
                                              "state": STATES, "where": ["idle", "in our packet", "in a packet of the host", "before the data", "before the ACK"]},
                       crosses=[("time", "state"), ("where", "state")])
IDLE = sessions.Group("usb.idle", {"time": {"1 to 3 ms": (1e6, 3e6), "3 to 10 ms": (3e6, 1e7), "more than 10 ms": (1e7, 2e7)}, "state": STATES, "resume": [False, True]},
                      crosses=[("time", "state")])
REPORTS = sessions.Group("usb.report", {"what": ["new", "again after a lost ACK", "again after the idle time", "nothing new"], "toggle": [0, 1]},
                         crosses=[("what", "toggle")])


def ns():
    return dev.now()


def setup_bytes(kind, request, value, index, length):
    return struct.pack("<BBHHH", kind, request, value, index, length)


def name_of(kind, request, value, index):
    key = kind, request
    if request == 6 and kind in (0x80, 0x81):
        return {(0x80, 1): "device descriptor", (0x80, 2): "configuration descriptor", (0x80, 3): "string descriptor", (0x81, 0x21): "HID descriptor",
                (0x81, 0x22): "report descriptor"}.get((kind, value >> 8), "other descriptor")
    if key == (0, 9):
        return f"set configuration {value}" if value < 2 else "set configuration, other"
    if request == 0 and kind in (0x80, 0x81, 0x82):
        return "get status of the endpoint" if kind == 0x82 and index else "get status"
    if key == (0xA1, 1):
        return "get lights" if value == 0x200 else "get report"
    return {(0, 5): "set address", (0x80, 8): "get configuration", (0x81, 10): "get interface", (1, 11): "set interface", (2, 3): "halt", (2, 1): "clear halt",
            (0x21, 9): "set lights", (0xA1, 2): "get idle", (0x21, 10): "set idle", (0xA1, 3): "get protocol", (0x21, 11): "set protocol"}.get(key, "unknown")


class Wire:
    """What the host puts on D+ and D-, bit by bit, with every error that a wire can have."""

    def __init__(self, pair, rng, scale, jitter):
        self.pair, self.rng, self.scale, self.jitter = pair, rng, scale, jitter
        self.end = -1e9                             # when the last packet of anybody ended: SE0 to J

    def put(self, levels):
        for pin, level in zip(self.pair, levels):
            pin.drive(level)

    def release(self):
        for pin in self.pair:
            pin.release()

    def shifts(self, count):
        """A displacement for each edge. From one edge to the next 75 ns at most, and 45 ns for pairs (tables 7-5, 7-9), times `jitter`."""
        rng, one, two, limit = self.rng, 75 * self.jitter, 45 * self.jitter, 75 * self.jitter
        style, result = rng.choice(("ends", "ends", "even")), [0, 0]
        for i in range(count):
            low, high = max(result[-1] - one, result[-2] - two, -limit), min(result[-1] + one, result[-2] + two, limit)
            result.append(rng.choice((low, high)) if style == "ends" else rng.uniform(low, high))
        return [0] + result[3:] + [0]               # the first edge is where the time begins

    async def packet(self, bits, width=2 * BIT, gap=0, more=0, cut=None):
        """bits: after the stuffing, with SYNC. width: of SE0 at the end. gap: both lines low for so long in each edge. more: part of a bit
        that a hub adds before the end. cut: (bits that are sent, is there an end)."""
        bit, start, level = BIT * self.scale, ns(), J
        size, closed = cut or (len(bits), True)
        edges, shifts = [], self.shifts(len(bits))
        for i, value in enumerate(bits[:size]):
            if not value:
                level = K if level == J else J
                edges.append((start + i * bit + shifts.pop(0), level))
        for at, level in edges:
            if gap and at > start:
                await self.until(at - gap / 2)
                self.put(SE0)
                await self.until(at + gap / 2)
            else:
                await self.until(at)
            self.put(level)
        await self.until(start + (size + more) * bit)
        if closed:
            self.put(SE0)
            await delay(width)
        self.put(J)
        self.end = ns()
        await delay(bit)
        self.release()

    async def until(self, time):
        if time - ns() > .001:
            await delay(time - ns())

    async def low(self, time):
        self.put(SE0)
        await delay(time)
        self.put(J)
        self.end = ns()
        await delay(BIT)
        self.release()


SYNC = [0] * 7 + [1]


class Rig:
    def __init__(self, dut, s, c):
        self.s, self.rng, self.c, self.cover = s, s.rng, c, s.cover
        self.names = c["wires"]
        self.chip = Chip(dut, {name: i for i, name in enumerate(self.names)}, hz=c["hz"], ppm=c["chip_ppm"])
        for name, level in zip(self.names, J):
            self.chip.pull(name, level)
        board = self.board = Board()
        words = dict(vendor=c["vendor"], product=c["product"], release=c["release"], name=c["name"], interval=c["interval"], self_powered=c["self_powered"],
                     milliamps=c["milliamps"])
        self.device = usb.add(board, threads=(c["thread"],), pins=self.names, hz=c["hz"], **words)
        others = [n for n in range(4) if n != c["thread"]]
        sessions.busy_neighbours(board, assemble, others[:c["neighbours"]])
        self.refs = [Device(Answers(report=usb.REPORT_DESCRIPTOR, **words))]
        self.refs[0].slack = 1                                      # the program counts its own start
        self.address, self.due, self.listening = 0, 0, False
        self.given, self.driver, self.damaged, self.closing = 0, None, 0, False
        # A packet had no end: more bytes than the program has room for, so one can be lost. Or it ended 7 bits after a byte: the end itself makes
        # the last bit of one more, which nobody reads, and the unit counts it as lost when the next packet comes. No good data are lost.
        self.endless = False
        self.failure, self.failed, self.flights = None, Event(), 0

    async def __aenter__(self):
        chip = await self.chip.__aenter__()
        await chip.host(self.board.plan().apply)
        self.wire = Wire([chip.wire(name, 0) for name in self.names], self.rng, 1 / (1 + self.c["host_ppm"] * 1e-6), {"none": 0, "half": .5, "full": 1}[self.c["jitter"]])
        self.pair = [chip.wire(name) for name in self.names]
        self.checker = dev.Checker(self.pair, chip.report)          # only to measure our packets
        self.spawn(self.silence())
        await delay(20_000)
        return self

    async def __aexit__(self, *error):
        # A driver that waits for the host has to end first. cocotb does not take a test that ends in the middle of a transfer.
        self.closing = True
        if self.driver and not self.driver.done():
            await First(self.driver, Timer(5, "ms"))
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
        for ref in self.refs[:4]:
            self.s.note(f"reference: {ref.state} address {ref.address}, stage {ref.stage}, toggles {ref.toggle} {ref.ep1}, loose {ref.loose}, reports {ref.reports}, "
                        f"frames {ref.frames - ref.since}, idle {ref.idle}, open {ref.open}, token {ref.token}")
        raise AssertionError(f"at {ns():.0f} ns: {text}")

    def drives(self):
        """Does the chip drive one of the two lines?"""
        return any(set(str(pin.used.value)[:-4]) - {"0"} for pin in self.pair)

    async def silence(self):
        """The chip only drives the lines when the host listens to it."""
        while True:
            await First(*(pin.used.value_change for pin in self.pair))
            if self.drives() and not self.listening:
                self.fail("the chip sends, and nobody asked it")

    @property
    def ref(self):
        return self.refs[0]

    def keep(self, refs):
        """Different references only."""
        self.refs = []
        for ref in refs:
            if not any(ref.same(other) for other in self.refs):
                self.refs.append(ref)
        if len(self.refs) > 500:
            self.fail("too many ways to understand this")

    # ---- one packet
    async def say(self, pid, address=0, endpoint=0, payload=b"", damage="none", pause=None, raw_pid=None):
        """Sends it and takes what is right as an answer. Gives the answer: None, or the bytes from the PID to the CRC."""
        rng, wire, c = self.rng, self.wire, self.c
        name = NAMES.get(pid)
        token, data = pid in (SETUP, OUT, IN), pid in DATA
        bits = token_bits(pid, address, endpoint) if token else data_bits(pid, payload) if data else octets([pid])
        if damage == "PID":
            bit = rng.randrange(8)
            bits[bit] ^= 1
            self.cover(BITS, kind="PID", bit=bit)
        elif damage == "CRC":
            bit = rng.randrange(8, len(bits))
            bits[bit] ^= 1
            self.cover(BITS, kind="data" if data else "token", bit=bit % 8)
        elif damage == "byte missing":
            bits = bits[:8] + bits[16:]
        elif damage == "byte more":
            bits += octets([rng.choice((0, 255, rng.randrange(256)))])
        elif damage == "part of a byte":
            bits += [rng.getrandbits(1) for _ in range(rng.randrange(2, 8))]
        wired, places = stuffed(bits)
        nearly = False
        if damage == "stuffing":
            if places:
                spoilt = rng.choice(places)
                wired[spoilt] = 1
                nearly = data and spoilt == len(wired) - 2 and wired[-1]      # 8 ones at the end: USB-6
            else:
                bits, damage = [1, 1, 1, 1, 1, 1] + bits[6:], "PID"     # nothing to spoil here
                wired, places = stuffed(bits)
        if name and damage == "none":
            self.stuffs(places, len(wired), token, "host")
        wired = SYNC + wired
        how = {}
        if damage.startswith("cut"):
            how["cut"] = rng.randrange(1, len(wired) - 1), damage.endswith("end")
            # Where nothing is missing for the receiver it is not damaged
        elif damage == "one bit more before the end":
            how["more"] = rng.choice((.2, .5, .8, .95))
        width = rng.choice((670, 670, 800, 1250, 1333, 1500, rng.uniform(670, 1500))) if c["ends"] else 1333
        gap = min(rng.choice((0, 50, 100, 209, rng.uniform(1, 209))), widest(c)) if c["edges"] else 0
        if "more" in how:
            how["more"] = min(how["more"], .95 - gap / 2 / BIT)     # the end begins with an edge too
            if clock_error(c) < -5000:
                width = max(width, 680)                             # USB-4: an end of 670 ns can fall between two samples
        if pause is None:
            pause = rng.choice((2, 2, 3, rng.uniform(2, 7), 7.4, rng.uniform(8, 17), 18, 40, rng.uniform(18, 200)))
        await wire.until(wire.end + pause * BIT)
        pause = (ns() - wire.end) / BIT
        real = Packet(pid, address, endpoint, payload, late=pause > 15.9)
        broken = Packet(damaged=damage, endless=damage == "cut, then idle")
        self.endless |= damage in ("cut, then idle", "cut, then end", "part of a byte")
        if damage in GOOD:
            heard = [real]
        elif damage == "part of a byte":
            heard = [real, broken]                                  # 8.7.1 has no error for bits that are not a byte
        elif nearly and "USB-6" in OPEN:
            heard = [broken, real]
            self.cover(TOLERATED, fault="USB-6")
        else:
            heard = [broken]
            self.damaged += data
        found = [answer for ref in self.refs for p in heard for answer in ref.hear(p)]
        if damage.startswith("cut") or damage == "part of a byte":
            for _, ref in found:
                ref.slack += 1            # so short that it can count as a keep-alive
        ref = self.ref
        stage, state, had = ref.stage, ref.state, ref.token
        label = f"{name or hex(pid)}" + (f" {address}/{endpoint}" if token else f" {payload.hex()}" if data else "") + (f" [{damage}]" if damage != "none" else "")
        self.s.note(f"{ns():.0f} {label}, {pause:.1f} bits after the last one, end {width:.0f} ns, edges {gap:.0f} ns")
        phase = (ns() * 1000 - self.chip.start_ps) / self.chip.period % 4 * 4
        await wire.packet(wired, width, gap, **how)
        if name in KINDS:
            self.cover(PACKET, kind=name, damage=damage, state=state, stage=stage, phase=int(phase), pause=pause)
            if not damage.startswith("cut"):
                self.cover(END, width=width, kind=name)
                self.cover(EDGE, width=gap)
        # A good host does not wait where no answer can come. `silence` looks at it all the same
        answer = None
        if any(a is not None for a, _ in found) or data or pid == IN or rng.random() < .2:
            answer = await self.listen()
        good = [(a, r) for a, r in found if self.agree(a, answer)]
        if not good:
            right = {"anything" if a is ... else "silence" if a is None else a.hex() for a, _ in found}
            self.fail(f"{label} in the stage {stage}, {state}: the answer is {answer.hex() if answer else 'silence'}, and right is {' or '.join(sorted(right))}")
        self.keep(r for _, r in good)
        if len(self.refs) == 1:
            for fault in self.ref.tolerated:
                self.cover(TOLERATED, fault=fault)
                self.s.note(f"{ns():.0f} tolerated: {fault}")
            self.ref.tolerated = ()
        if name in KINDS and damage in GOOD and (pid == IN or data):
            self.cover(ANSWER, to=name, answer=self.kind(answer), stage=self.ref.stage, state=state)
        return answer

    @staticmethod
    def kind(answer):
        return "silence" if answer is None else NAMES[answer[0]] if answer[0] not in DATA else "data" if len(answer) > 3 else "empty data"

    @staticmethod
    def agree(right, answer):
        if right is ...:
            return answer is None or answer[0] in (ACK, NAK, STALL) or answer[0] in DATA and len(answer) <= 11
        return right == answer

    def stuffs(self, places, size, token, who):
        for place in places:
            where = "last bit of all" if place == size - 1 else "token" if token else "CRC16" if place > size - 18 else "data"
            self.cover(STUFF, where=where, **{"from": who})

    async def listen(self):
        """Our answer, measured. None after 18 bits without one (7.1.19.1)."""
        end = self.wire.end
        self.listening = True
        event = await dev.receive(self.pair, self.chip.report, timeout=end + 18 * BIT - ns(), dribble=False)
        if event is None:
            self.listening = False
            return None
        if not event.raw:
            self.fail(f"the chip sends something that is not a packet: {event}")
        await delay(1.2 * BIT)
        self.listening = False
        if self.drives():
            self.fail("the chip does not let the lines go")
        self.checker.timing(event, True)
        report, low = self.chip.report, event.end - event.se0
        turn = (event.start - end) / BIT
        report.at_least("EOP", round(low, 3), 1250)                 # 7.1.13.2.1
        report.at_most("EOP", round(low, 3), 1500)
        report.at_least("TURN", turn, 2)                            # 7.1.18.1
        limit, late = (6.5, .15) if self.c["hz"] >= 58_500_000 else (7.5, .2)       # below 58.5 MHz only with a fixed cable: README
        if limit < turn <= limit + late and self.c["hz"] < 59_500_000 and "USB-5" in OPEN:
            self.cover(TOLERATED, fault="USB-5")
        else:
            report.at_most("TURN", turn, limit)
        answer = self.kind(event.raw)
        self.cover(LATENCY, bits=turn, answer=answer)
        wired, places = stuffed(octets(event.raw))
        self.stuffs(places, len(wired), False, "device")
        self.wire.end = event.end
        self.s.note(f"{event.start:.0f}    answer {event.raw.hex()} after {turn:.2f} bits")
        return event.raw

    # ---- the frame and the states of the wire
    async def frame(self, always=False):
        """A keep-alive if it is time for one."""
        if ns() < self.due and not always:
            return
        self.due = max(self.due + self.c["frame"], ns())
        await self.wire.until(self.wire.end + self.rng.choice((2, 3, 20)) * BIT)
        await self.wire.low(self.rng.uniform(1250, 1500))
        self.keep([ref.copy().keep_alive() for ref in self.refs])

    async def both_low(self, time, where):
        """SE0 that is too long for an end: a reset from 2.5 us on if the device wants, and from 10 ms on in any case (7.1.7.5)."""
        await self.wire.until(self.wire.end + 2 * BIT)              # as before any packet: 7.1.18.1
        self.s.note(f"{ns():.0f} both lines low for {time:.0f} ns, {where}")
        self.cover(RESET, time=time, state=self.ref.state, where=where)
        await self.wire.low(time)
        refs = []
        for ref in self.refs:
            if time < 1e7:
                other = ref.copy().keep_alive()
                other.slack += 1
                refs.append(other)
            if time > 2500:
                other = ref.copy()
                other.reset()
                other.slack += 2        # the reset, and the end of it. That is not too early: more time has passed
                refs.append(other)
        self.keep(refs)
        if time > 2500:
            await delay(self.rng.choice((20_000, 100_000, 1e6, 1e7)))

    async def reset(self, where="idle"):
        await self.both_low(self.rng.choice((1e7, 1.5e7)), where)
        self.address, self.due = 0, ns()

    async def idle(self):
        time, resume_ = self.rng.choice((self.rng.uniform(1e6, 3e6), self.rng.uniform(3e6, 1e7), 1.2e7)), self.rng.random() < .5
        self.cover(IDLE, time=time, state=self.ref.state, resume=resume_)
        self.s.note(f"{ns():.0f} idle for {time:.0f} ns, resume {resume_}")
        await delay(time)
        for ref in self.refs:
            ref.open = ref.token = None
        if resume_:
            self.wire.put(K)
            await delay(self.rng.uniform(2e7, 2.1e7))
            await self.wire.low(1333)
            for ref in self.refs:
                ref.slack += 1
        self.due = ns()

    # ---- what a host does
    def trouble(self, kind):
        """An error for this packet, or none."""
        rng = self.rng
        if rng.random() < self.c["errors"]:
            return rng.choice([d for d in DAMAGE if kind != "ACK" or d not in ("CRC", "byte missing")])
        return "one bit more before the end" if rng.random() < .1 else "none"

    def near(self):
        """A pause that a host leaves between the packets of a transaction: 2 to 7.5 bits (7.1.18.1)."""
        return self.rng.choice((2, 2, 7.4, self.rng.uniform(2, 7.4)))

    def room(self):
        """Before a token. After something that had no answer, or a wrong one, a host waits 18 bits (7.1.19.1)."""
        return self.rng.choice((18, 19, self.rng.uniform(18, 60)))

    async def transaction(self, pid, endpoint=0, toggle=0, payload=b"", stage="out"):
        """One transaction, again and again until it is good. Gives the answer, or None when the host gives up."""
        rng, lost = self.rng, {"device": 0, "host": 0}
        for _ in range(12):
            await self.frame()
            damage = self.trouble(NAMES[pid])
            answer = await self.say(pid, self.address, endpoint, damage=damage, pause=self.room())
            if pid != IN:
                damage = self.trouble("DATA0")
                answer = await self.say(DATA[toggle], payload=payload, damage=damage, pause=self.near())
            if answer is None:
                if self.ref.state == "default" and self.address or self.address != self.ref.address:
                    return None                                     # it is not there any more
                continue
            if pid != IN:
                if answer[0] == ACK and rng.random() < self.c["errors"] and lost["device"] < 3:
                    lost["device"] += 1
                    self.s.note("   the host does not hear this ACK")
                    self.cover(LOST, whose="device", stage=stage, times=lost["device"], then="again")
                    continue
                return answer
            if answer[0] not in DATA:
                return answer
            if endpoint:                                            # the reference has looked at it. After a request that was left open there are two
                toggle = DATA.index(answer[0])
            if rng.random() < self.c["errors"] and lost["host"] < 3:
                lost["host"] += 1
                last = stage == "in" and self.ref.ended
                how = rng.choice(("none", "damaged", "foreign"))
                if how == "damaged":
                    await self.say(ACK, damage=rng.choice(("PID", "byte more")), pause=self.near())
                elif how == "foreign":
                    await self.foreign("in place of the ACK")
                # On the last data the host may go on with the status all the same (8.5.3.3)
                done = stage == "in" and len(answer) < 11 and rng.random() < .5
                self.cover(LOST, whose="host", stage="last in" if stage == "in" and len(answer) < 11 else stage, times=lost["host"],
                           then="goes on" if done else "again")
                if done:
                    return answer
                if answer[0] == DATA[toggle] and rng.random() < .5:
                    self.s.note("   the host has these data and says so later")
                continue
            await self.say(ACK, damage="one bit more before the end" if rng.random() < .1 else "none", pause=self.near())
            if answer[0] != DATA[toggle]:
                self.fail(f"toggle {answer.hex()}, and the host waits for DATA{toggle}")
            return answer
        return None

    async def control(self, kind, request, value, index, length, payload=b"", cut=None):
        """A control transfer. cut: the stage where the host leaves it. Gives the data, "refused", or None."""
        name, before = name_of(kind, request, value, index), self.ref.state
        self.s.note(f"{ns():.0f} request {name}: {kind:02x} {request:02x} {value:04x} {index:04x} {length}")
        answer = await self.transaction(SETUP, 0, 0, setup_bytes(kind, request, value, index, length), "setup")
        if answer is None or cut == "setup":
            return None
        every = [ref.look_up(kind, request, value, index, length) or b"" for ref in self.refs]    # more than one after a request that was left open
        refused = lambda: self.cover(REQUEST, name=name, state=before, answer="refused") or "refused"
        result, toggle = b"", 1
        if kind & 0x80 and length:
            while len(result) < length:
                answer = await self.transaction(IN, 0, toggle, stage="in")
                if answer is None:
                    return None
                if answer[0] == STALL:
                    return refused()
                chunk = answer[1:-2]
                result, toggle = result + chunk, toggle ^ 1
                if len(chunk) < 8 or cut == "in":
                    break
            answer = None if cut == "status" else await self.transaction(OUT, 0, 1, stage="status out")
        else:
            if length:
                answer = await self.transaction(OUT, 0, 1, payload, "out")
                if answer is None or cut == "out":
                    return None
                if answer[0] == STALL:
                    return refused()
            answer = None if cut == "status" else await self.transaction(IN, 0, 1, stage="status in")
            if answer and answer[0] == STALL:
                return refused()
        if answer is None:
            return None
        if kind & 0x80 and length and cut is None:
            right = next((data for data in every if data[:length] == result), None)
            if "report" in name:
                right = every[0]
            elif right is None:
                self.fail(f"the host has read {result.hex()}, and it is {' or '.join(data.hex() for data in every)}")
            size = len(right)
            self.cover(LENGTH, against="less" if length < size else "equal" if length == size else "more", packets=len(result) // 8 + 1,
                       full=len(result) % 8 == 0)
        elif kind & 0x80:
            self.cover(LENGTH, against="0" if not length else "less", packets=len(result) // 8 + 1, full=len(result) % 8 == 0)
        self.cover(REQUEST, name=name, state=before, answer="taken")
        if (kind, request) == (0, 5) and self.ref.address == value:
            self.address = value
            await delay(2e6)                                        # 9.2.6.3
        return result

    def request(self):
        """Any request, good or not: kind, request, value, index, length, payload."""
        rng = self.rng
        length = rng.choice((0, 1, 2, 7, 8, 9, 16, 18, 34, 64, 255, 255, 65535))
        reads = [(0x80, 6, 0x0100, 0), (0x80, 6, 0x0200, 0), (0x80, 6, 0x0300, 0), (0x80, 6, 0x0301, 0x0409), (0x81, 6, 0x2100, 0), (0x81, 6, 0x2200, 0),
                 (0x80, 8, 0, 0), (0x80, 0, 0, 0), (0x81, 0, 0, 0), (0x82, 0, 0, 0x81), (0x82, 0, 0, 0), (0x81, 10, 0, 0),
                 (0xA1, 1, 0x0100, 0), (0xA1, 1, 0x0200, 0), (0xA1, 2, 0, 0), (0xA1, 3, 0, 0)]
        orders = [(0, 9, 1, 0), (0, 9, 1, 0), (0, 9, 0, 0), (0, 9, rng.choice((2, 255)), 0), (1, 11, 0, 0), (2, 3, 0, 0x81), (2, 1, 0, 0x81),
                  (0, 5, rng.choice((0, 1, 127, rng.randrange(128))), 0), (0x21, 10, rng.choice((0, 1, 2, 125)) << 8, 0), (0x21, 11, rng.getrandbits(1), 0),
                  (2, 3, 0, 1), (2, 1, 0, 0x82), (1, 11, 1, 0), (0x21, 10, 1, 1)]
        odd = [(0x80, 6, 0x0600, 0), (0x80, 6, 0x0101, 0), (0x80, 6, 0x0302, 0x0409), (0x80, 6, 0x0301, 0x0407), (0x81, 6, 0x2200, 1), (0x80, 0, 0, 1),
               (0x82, 0, 0, 0x80), (0x82, 0, 0, 0x82), (0x81, 10, 0, 1), (0xC0, rng.randrange(256), 0, 0), (0xA1, 1, 0x0300, 0)]
        style = rng.random()
        if style < .4:
            return *rng.choice(reads), length, b""
        if style < .7:
            return *rng.choice(orders), 0, b""
        if style < .8:
            return 0x21, 9, 0x0200, 0, 1, bytes([rng.randrange(32)])
        if style < .92:
            return *rng.choice(odd), max(1, length), b""
        if style < .98:                                             # the device does not have them, and the host has data for it: STALL after the data
            payload = rng.choice((bytes([rng.randrange(1, 32)]), setup_bytes(*rng.choice(reads), 18)))
            return *rng.choice(((0, 7, 0x0100, 0), (0x21, 9, 0x0300, 0), (0x21, 9, 0x0200, 1), (0x40, rng.randrange(256), 0, 0))), len(payload), payload
        return rng.choice((0x40, 0x41, 0x43, 0x60, 0x23)), rng.randrange(256), rng.randrange(65536), rng.randrange(65536), 0, b""

    async def foreign(self, when):
        """A PID that a low speed device has nothing to do with."""
        known = (SETUP, OUT, IN, DATA0, DATA1, ACK)
        low = self.rng.choice([n for n in range(16) if n | (n ^ 15) << 4 not in known])
        pid = low | (low ^ 15) << 4
        self.cover(FOREIGN, pid=low, when=when)
        await self.say(pid, pause=self.near() if when != "idle" else self.room())

    async def poll(self):
        toggle, had = self.ref.ep1, self.refs
        again = self.ref.sending is not None
        answer = await self.transaction(IN, 1, toggle, stage="interrupt")
        if self.ref.config and not self.ref.halted and answer:
            what = "nothing new" if answer[0] == NAK else "again after a lost ACK" if again else "new" if answer[1:-2] in self.offered else "again after the idle time"
            self.cover(REPORTS, what=what, toggle=toggle)
        return answer

    # ---- the computer next to the chip
    async def user(self, function):
        """function(keyboard) as in that computer. In the model a transfer takes no time, so it is added."""
        def run(link):
            transfer = link.transfer

            def timed(frame):
                if self.closing:
                    raise TimeoutError("the session is over")
                resume(self.spi)(len(frame))
                return transfer(frame)
            if not self.chip.hardware:
                link.transfer = timed
            return function(usb.Keyboard(link, self.device))
        return await self.chip.host(run)

    async def spi(self, size):
        await delay(size * 8 * SPI_BIT)

    offered, odd = (), True                     # odd: PIDs that are not for us count as damaged data too

    async def offer(self):
        """The program gives a report. Until it is surely in the chip both are right: that it is there, and that it is not."""
        if self.driver and not self.driver.done():
            return
        report = bytes(self.rng.choice((0, 4, 255, self.rng.randrange(256))) for _ in range(8))
        if self.offered and report == self.offered[-1]:
            return
        self.offered = (*self.offered, report)
        self.s.note(f"{ns():.0f} the program gives {report.hex()}")
        for ref in self.refs:
            ref.arriving = report
        self.driver = self.spawn(self.user(lambda keyboard: keyboard.send(report, timeout=10)))
        self.spawn(self.arrived(report))

    async def arrived(self, report):
        await delay(200_000)
        for ref in self.refs:
            ref.arrived()


async def alone(rig):
    """Packets in an order that no good host uses."""
    rng = rig.rng
    for _ in range(rng.randrange(1, 8)):
        await rig.frame()
        pid = rng.choice((SETUP, OUT, IN, IN, DATA0, DATA1, ACK, None))
        if pid is None:
            await rig.foreign("idle")
            continue
        address = rig.ref.address
        where = rng.choice(("ours", "ours", "ours", "0", "one bit different", "another"))
        address = {"ours": address, "0": 0, "one bit different": address ^ 1 << rng.randrange(7), "another": rng.randrange(128)}[where]
        endpoint = rng.choice((0, 0, 1, rng.randrange(2, 16)))
        if pid in (SETUP, OUT, IN):
            where = "ours" if address == rig.ref.address else "0" if not address else where if where != "ours" else "another"
            rig.cover(TOKEN, pid=NAMES[pid], address=where, endpoint=endpoint)
        payload = b""
        if pid in DATA:
            while not payload or unspecified(payload):
                payload = rng.choice((b"", setup_bytes(*rig.request()[:5]), rng.randbytes(rng.randrange(8)), rng.randbytes(8)))
                if not payload:
                    break
        answer = await rig.say(pid, address, endpoint, payload, rig.trouble(NAMES[pid]))
        if answer and answer[0] in DATA and rng.random() < .6:
            await rig.say(ACK, pause=rng.choice((rig.near(), rig.near(), rng.uniform(8, 15), rng.uniform(16, 30))))
        elif pid in (SETUP, OUT) and rng.random() < .3:
            await rig.foreign("in place of the data")


def clock_error(c):
    """The bit of the chip against the one of the host, in ppm: the crystal and what the division of the clock leaves."""
    return c["chip_ppm"] + (c["hz"] / round(c["hz"] / 1.5e6) / 1.5e6 - 1) * 1e6 - c["host_ppm"]


def widest(c):
    """How long both lines can be low in an edge, in ns. Table 7-10 has 210 ns. The chip takes its bits from D- alone, so this moves its edges, and
    beside the largest jitter and a clock at its limit there is less room for it. Measured in verif/random/limits/usb."""
    if abs(clock_error(c)) < 5000:
        return 209
    return {"none": 209, "half": 180, "full": 150}[c["jitter"]]


def settings(s):
    rng = s.rng
    hz = rng.choice((60_000_000, 60_000_000, 58_500_000, rng.randrange(58_500_000, 60_000_000, 100_000), 51_000_000, rng.randrange(51_000_000, 58_500_000, 100_000)))
    pins = rng.choice((("uio0", "uio1"), ("uio2", "uio3"), ("uio1", "uio6"), ("uio7", "uio4")))
    off = (hz / round(hz / 1.5e6) / 1.5e6 - 1) * 1e6        # what the division leaves. The rest of 1.49 % is for the oscillator
    ppm = rng.choice((-14900, -100, 0, 100, 14900))
    return dict(thread=rng.randrange(4), neighbours=rng.choice((0, 0, 1, 2, 3)), hz=hz, wires=pins, chip_ppm=round(max(-14900, -14900 - off, min(14900, 14900 - off, ppm))),
                host_ppm=rng.choice((-500, 0, 500)), jitter=rng.choice(("none", "half", "full")), ends=rng.random() < .7, edges=rng.random() < .5,
                errors=rng.choice((0, .05, .2, .4)), frame=rng.choice((100_000, 200_000, 1_000_000)), vendor=rng.randrange(65536), product=rng.randrange(65536),
                release=rng.randrange(65536), name="".join(rng.choice("abcXYZ 0é√") for _ in range(rng.choice((0, 1, 3, 4, 7)))), interval=rng.choice((10, 255, rng.randrange(10, 256))),
                self_powered=rng.random() < .5, milliamps=rng.choice((0, 100, 500)), steps=rng.randrange(15, 60))


async def session(dut, s):
    if PLANT:
        plant()
    c = settings(s)
    s.note(f"settings {c}")
    async with Rig(dut, s, c) as rig:
        rig.chip.spawn(s.watch(rig.chip))
        s.cover(SETTINGS, thread=c["thread"], neighbours=c["neighbours"], chip_ppm=c["chip_ppm"], host_ppm=c["host_ppm"], jitter=c["jitter"], hz=c["hz"],
                pins="next to each other" if int(c["wires"][1][-1]) == int(c["wires"][0][-1]) + 1 else "apart", turn=int(s.phase), part=s.phase % 1)
        body = rig.spawn(traffic(rig, c["steps"]))
        await First(body.complete, rig.failed.wait())
        if rig.failure:
            s.note(f"settings {c}")
            raise rig.failure
        rig.chip.report.clean()


async def traffic(rig, steps):
    rng = rig.rng
    await rig.reset()
    for _ in range(steps):
        await rig.frame()
        what = rng.random()
        if rig.ref.state == "default" and rng.random() < .5:
            address = rng.choice((1, 127, rng.randrange(1, 128)))
            await rig.control(0, 5, address, 0, 0)
        elif rig.ref.state == "address" and rng.random() < .4:
            await rig.control(0, 9, 1, 0, 0)
        elif what < .55:
            await rig.control(*rig.request())
        elif what < .7:
            await rig.offer()
            await rig.poll()
        elif what < .8:
            await rig.poll()
        elif what < .9:
            await alone(rig)
        else:
            await leave(rig)
        if rig.address != rig.ref.address and rng.random() < .7:    # the host does not find it any more
            await rig.reset()
    await ending(rig)


async def leave(rig):
    """A transfer that ends in the middle, and what comes instead."""
    rng, c = rig.rng, rig.c
    stage = rng.choice(("setup", "in", "out", "status"))
    request = (0x21, 9, 0x0200, 0, 1, bytes([rng.randrange(32)])) if stage == "out" else (0x80, 6, 0x0200, 0, 34, b"") if stage == "in" else rig.request()
    await rig.control(*request, cut=stage)
    then = rng.choice(("another request", "reset", "suspend", "other packets"))
    rig.cover(CUT, stage=stage, then=then)
    if then == "another request":
        await rig.control(*rig.request())
    elif then == "other packets":
        await alone(rig)
    elif then == "suspend":
        await rig.idle()
    else:
        time = rng.choice((rng.uniform(1_500, 2_400), rng.uniform(1_500, 2_400), rng.uniform(2_600, 10_000), rng.uniform(10_000, 200_000), 1e7))
        where = rng.choice(("idle", "in a packet of the host", "before the data", "before the ACK"))
        if where == "before the data":
            await rig.say(rng.choice((SETUP, OUT)), rig.ref.address)
        elif where == "before the ACK":
            await rig.say(IN, rig.ref.address, rng.randrange(2))
        elif where == "in a packet of the host":
            await rig.say(SETUP, rig.ref.address, damage="cut, then idle")
        await delay(3 * BIT)
        await rig.both_low(time, where)
        if rig.ref.address != rig.address and rng.random() < .8:
            rig.address = rig.ref.address
        rig.due = ns()


async def ending(rig):
    """A good host at last: the device has to be as good as new, and to have all that it was given."""
    c, driver = rig.c, rig.driver
    c["errors"] = 0
    await rig.reset()
    await rig.control(0x80, 6, 0x0100, 0, 64)
    await rig.control(0, 5, 5, 0, 0)
    await rig.control(0, 9, 1, 0, 0)
    for _ in range(6):
        await rig.poll()
        await delay(150_000)
    if driver and not driver.done():
        rig.fail("the report was taken, and the driver still waits")
    if driver and rig.ref.reports:
        rig.fail("a report was not sent")
    for _ in range(2):
        await rig.offer()
        await delay(250_000)
        answer = await rig.poll()
        if not answer or answer[1:-2] != rig.offered[-1]:
            rig.fail("the new report does not come")
        await delay(150_000)
    lights, errors, ready = await rig.user(lambda keyboard: (keyboard.lights(), keyboard.errors(), keyboard.ready()))
    if lights != rig.ref.leds or not ready or errors["thread"] or errors["line unit"] and not rig.endless or errors["bad packets"] and not rig.damaged and not rig.odd:
        rig.fail(f"lights {lights}, ready {ready}, errors {errors}")


# Errors planted in the program or in the eFPGA: what is there, what is put in its place
PLANTS = {
    "no_crc": ("usb.s", "        cmp   r3, r7\n        bnz   bad\n", "        cmp   r3, r7\n"),                                    # data with a wrong CRC are taken
    "early_address": ("usb.s", "        bnz   bit\n        st    r3, [NEXT_TOK]\n", "        bnz   bit\n        st    r3, [TOK0]\n"),     # before the status stage
    "same_toggle": ("usb.s", "        notify 1\nflip:", "        notify 1\n        jmp   listen\nflip:"),                            # the report has always the same PID
}


def plant():
    """One of PLANTS, which the sessions must find. The driver takes its program and its eFPGA from a copy."""
    if usb.HERE == ROOT / "examples/usb":
        name, old, new = PLANTS[PLANT]
        folder = Path(tempfile.mkdtemp())
        for file in ("usb.s", "usb.v"):
            text = (usb.HERE / file).read_text()
            if file == name:
                assert text.count(old) == 1, f"{name} has changed, and this planted error does not fit any more"
                text = text.replace(old, new)
            (folder / file).write_text(text)
        usb.HERE = folder


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "usb", session, limit_ms=2000)
