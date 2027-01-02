"""Random sessions of the CAN controller. One seed gives a whole session: see PLAN.md for the requirements (C-xx) and README.md for how to run it.

The chip is compared in every bit with `reference.py`, which was written from the standard. So every session checks at once when it
drives the bus, each error flag and its length, the delimiters, the error counters, and the frames of both directions.
"""
import importlib.util
import os
import random
import sys
import tempfile
from ctypes import byref, c_uint
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First, Lock, Timer, ValueChange

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("sessions", HERE.parent / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)
PLANT = sessions.PLANT
sys.path.insert(0, str(ROOT / "examples/can"))

from bench import Chip
from common import Timebase, delay
from devices.can import device
from quartet import isa
from quartet.asm import assemble, assemble_file
from quartet.board import Board

import can
from reference import KNOWN, OPEN, Message, Parser, Reference, raw_bits, wire_of

ERR = isa.sys_address("ERR")
WAITING = can.SLOTS - 2                 # so many frames can wait in the ring. The chip loses one that comes then
UNSURE = .08                            # of a bit: an edge so near to the sample point can fall on both sides of it

FIVE_ONES = "        st    r0, LU.TXD            ; five ones. With the CRC in their place they are zeros, because C_LISTEN clears it\n"
SETTLED = "flagged: jal  r1, settle            ; the frame before an overload flag. And a node that is in bus-off now sends nothing more\n"
PROGRAM = (ROOT / "examples/can/can.s").read_text()
LATE_FLAG = PROGRAM[PROGRAM.index(FIVE_ONES):PROGRAM.index(SETTLED)] + SETTLED
LOOKS = PROGRAM[PROGRAM.index("        andi  isr, 0x3E\n        bz    six"):PROGRAM.index("        bnz   same\n")]

# Errors planted in the program or in the eFPGA: what is there, what is put in its place
PLANTS = {"short_suspend": ("can.s", "        ld    r4, [BITS8]\n", "        ld    r4, [BIT]\n"),
          "no_late_edge": ("can.v", "wire near  = tx_half | rx_hunt | rx_end;", "wire near  = rx_hunt | rx_end;"),
          "first_bit": ("can.s", "waitp LU.LINE3, 1, to ", "waitp LU.LINE3, 1     "),
          # CAN-6 and CAN-13 at every rate: the last 5 bits of a flag come late
          "late_flag": ("can.s", LATE_FLAG, LATE_FLAG.replace(FIVE_ONES, "", 1).replace(SETTLED, SETTLED + FIVE_ONES)),
          # CAN-3 at every rate: seven equal bits end a passive flag, so its delimiter is one bit late
          "late_delimiter": ("can.s", LOOKS, LOOKS.replace("0x3E", "0x7E"))}
# And what the host gets from the ring, only while the session has several references, where a frame is the hardest to judge
RING_PLANTS = "frame_lost", "frame_twice", "frame_invented"
BLIND = bool(os.environ.get("QUARTET_BLIND")) or PLANT in RING_PLANTS      # the model as the hardware: with more references, but in seconds


def ns():
    return get_sim_time("ps") / 1000


# ---- bins
ROLES, STATES = ["sender", "receiver"], ["active", "passive"]
KINDS = ["bit", "stuff", "crc", "form", "ack"]
STUFFED = ["id", "rtr/srr", "ide", "id ext", "rtr ext", "control", "data", "crc"]
EOF = [f"eof {i}" for i in range(1, 8)]


def errors():
    """Every error that the standard knows, as `kind, field, role` (CX-1)."""
    for name in STUFFED:
        yield from (f"stuff, {name}, receiver", f"bit, {name}, sender")
        if name in ("id", "rtr/srr", "ide", "id ext", "rtr ext"):
            yield f"stuff, {name}, sender"
    yield from ("bit, sof, sender", "bit, crc delimiter, sender", "form, crc delimiter, receiver", "ack, ack, sender", "bit, ack, receiver",
                "bit, ack delimiter, sender", "form, ack delimiter, receiver", "crc, ack delimiter, receiver")
    yield from (f"form, {name}, sender" for name in EOF)
    yield from (f"form, {name}, receiver" for name in EOF[:-1])
    yield from (f"form, delimiter, {role}" for role in ROLES)


PPM = {"-6250 to -3000": (-6250, -3000), "to -500": (-2999.999, -500), "small": (-499.999, 499.999), "500 to 3000": (500, 2999.999), "to 6250": (3000, 6250)}
SETTINGS = sessions.Group("can.settings", {
    "rate": [1_000_000, 800_000, 500_000, 250_000, 125_000], "pins": ["one", "two"], "thread": [0, 1, 2, 3], "nodes": [1, 2, 3],
    "neighbours": [0, 1, 2, 3], "chip_ppm": [-100, 0, 100], "node_ppm": PPM, "jitter": [0, .05],
    "delay": {"none": 0, "to 10 %": (.0001, .1), "to 20 %": (.1, .2)}, "turn": sessions.TURN, "part": sessions.PART},
    crosses=[("rate", "turn"), ("rate", "node_ppm"), ("rate", "neighbours"), ("nodes", "delay"), ("rate", "delay")])
ERROR = sessions.Group("can.error", {
    "what": list(errors()), "kind": KINDS, "role": ROLES, "state": STATES, "phase": list(range(16)), "fast": [False, True]},
    crosses=[("what", "state"), ("kind", "phase"), ("kind", "role", "state"), ("kind", "fast")])
EXEMPT = sessions.Group("can.stuff bit lost in the arbitration", {"state": STATES})
EXTRA = {"0": 0, "1": 1, "2 to 6": (2, 6), "7": 7, "8": 8, "9 to 15": (9, 15), "16 to 23": (16, 23), "24 or more": (24, 10 ** 6)}
FLAG = sessions.Group("can.flag", {"kind": ["active", "passive", "overload"], "role": ROLES, "others": EXTRA}, crosses=[("kind", "role", "others")])
SILENT = sessions.Group("can.passive flag", {
    "role": ROLES, "others": ["silent", "dominant", "mixed"], "bits": {"6": 6, "7 to 12": (7, 12), "13 or more": 13}},
    crosses=[("role", "others"), ("role", "bits")])
LATE = sessions.Group("can.overload flag that starts late", {"state": STATES, "tenths": [2, 3, 4, 5, 6, 7]})
LOST = {"standard": list(range(1, 13)), "extended": [n for n in range(1, 33)]}
ARBITRATION = sessions.Group("can.arbitration", {
    "lost": [f"{kind} {n}" for kind, bits in LOST.items() for n in bits], "ours": ["standard", "extended"], "then": ["standard", "extended", "error"]},
    crosses=[("ours", "then")])
START = sessions.Group("can.start", {
    "role": ROLES, "state": STATES, "after": {"at once": 1, "2 to 8": (2, 8), "9": 9, "10 or more": (10, 12), "third bit": 0}},
    crosses=[("role", "state", "after")])
THIRD = sessions.Group("can.third bit", {"waiting": [False, True]})
SUSPEND = sessions.Group("can.start of others while we leave 8 bits", {"bit": list(range(1, 9))})
OVERLOAD = sessions.Group("can.overload", {
    "why": ["last bit", "delimiter", "intermission 1", "intermission 2"], "role": ROLES, "state": STATES}, crosses=[("why", "role", "state")])
DLC = list(range(16))
RECEIVED = sessions.Group("can.received", {
    "format": ["standard", "extended"], "remote": [False, True], "dlc": DLC, "srr": [0, 1], "reserved": [0, 1, 2, 3], "counter": ["0", "1 to 127", "over 127"]},
    crosses=[("format", "remote", "dlc"), ("format", "srr"), ("format", "reserved")])
SENT = sessions.Group("can.sent", {"format": ["standard", "extended"], "remote": [False, True], "dlc": DLC, "counter": ["0", "1 to 127", "over 127"],
                                   "attempts": {"1": 1, "2": 2, "3 or more": (3, 10 ** 6)}},
                      crosses=[("format", "remote", "dlc")])
PLACES = ["sof", "id", "rtr/srr", "ide", "id ext", "rtr ext", "control", "data", "crc", "crc delimiter", "ack", "ack delimiter", "eof",
          "intermission", "flag", "passive_flag", "after", "delimiter", "suspend"]
DISTURBED = sessions.Group("can.disturbed", {"place": PLACES, "how": ["bus", "chip"], "role": ROLES}, crosses=[("place", "how", "role")])
STATE = sessions.Group("can.state", {"change": ["active to passive", "passive to active", "passive to bus-off", "active to bus-off",
                                                "bus-off to active, quiet", "bus-off to active, a frame waits", "bus-off to active, others talk"]})
USER = sessions.Group("can.user", {"what": ["frame taken back", "ring full, frames lost", "nothing lost", "short pulse on a free bus"]})
TOLERATED = sessions.Group("can.tolerated", {"fault": list(OPEN)})


# ---- the other nodes. The model of verif/devices/can only knows DLC up to 8 and the usual reserved bits. So a frame is a Message here.

def odd_encode(frame, fault=None, plain=device.encode):
    if not isinstance(frame, Message):
        return plain(frame, fault)
    wire = wire_of(frame)
    return wire, arbitration_end(wire)


def arbitration_end(wire):
    """Place in `wire` of the last bit of the arbitration, as the device counts it: with the IDE bit."""
    p = Parser()
    for i, bit in enumerate(wire):
        p.feed(bit)
        if not p.stuffed and len(p.raw) == (33 if len(p.raw) > 13 and p.raw[13] else 14):
            return i
    raise ValueError(wire)


device.encode = odd_encode


class Monitor:
    """Samples both sides of the chip once for each bit and asks the reference. Its clock is that of the chip.

    There can be several references at a time: when an edge is so near to the sample point that nobody knows what the chip saw, or where a
    fault is open. Each one that does not agree with the chip goes, and when none is left the session fails. What has happened is told when
    only one is left."""

    def __init__(self, rig, reference):
        self.rig, self.refs, self.bits = rig, [reference], 0
        self.trace, self.moved, self.start = [], -1e9, -1e9

    @property
    def ref(self):
        return self.refs[0]

    async def run(self):
        rig = self.rig
        bit, last, due = rig.chip_bit, 1, None
        if not rig.blind:
            self.ring()
        while True:
            ref = self.ref
            if ref.state == "idle" and due is None:
                if rig.rx.read() and rig.tx():
                    await First(rig.rx.falling(), *rig.tx_moves())
                    if rig.rx.read() and rig.tx():
                        continue
                due = ns() + .75 * bit
            timer = Timer(max(1, round((due - ns()) * 1000)), "ps")
            was_rx, was_tx = rig.rx.read(), rig.tx()
            if await First(timer, rig.rx.change(), *rig.tx_moves()) is not timer:
                await Timer(1, "ps")
                due = self.edge(was_rx, was_tx, last, due)
                continue
            rx, tx, seen = rig.rx.read(), rig.tx(), {rig.rx.read()}
            if ns() - self.moved < UNSURE * bit:
                seen.add(1 - rx)
            # An edge a moment later makes it unsure too. An early edge of the next bit can be there already
            after, start = due + bit, None
            timer = Timer(round(UNSURE * bit * 1000), "ps")
            while True:
                was_rx, was_tx = rig.rx.read(), rig.tx()
                if await First(timer, rig.rx.change(), *rig.tx_moves()) is timer:
                    break
                await Timer(1, "ps")
                if rig.rx.read() != was_rx:
                    seen.add(1 - rx)
                    if was_rx and tx and self.hunting():
                        start = ns()
                after = self.edge(was_rx, was_tx, rx, after)
            if start:                       # a start bit: the sample was before it, or the chip did not take this sample at all
                self.step([1], tx, self.refs)
                after = start + .75 * bit
            else:
                self.step(sorted(seen, key=lambda value: value != rx), tx)
            last, due, ref = rx, after, self.ref
            if all(r.state == "idle" for r in self.refs) and rig.rx.read() and rig.tx() and ref.quiet > (12 if len(self.refs) == 1 else 20):
                due = None
            # The next bit is known now. What somebody does to it starts at the beginning of that bit
            if rig.saboteur:
                rig.saboteur.plan(due if due else ns() + bit)

    def edge(self, was_rx, was_tx, last, due):
        """Something moved. Gives the next sample point."""
        rig, bit, ref = self.rig, self.rig.chip_bit, self.ref
        rx, tx = rig.rx.read(), rig.tx()
        if rx != was_rx:
            self.moved = ns()
        if not ((was_tx and not tx) or (was_rx and not rx and last and tx)):
            return due
        phase = ns() - (due - .75 * bit)                        # from the start of this bit
        if was_tx and not tx and ns() - self.start < .5 * bit:
            self.start = -1e9                                   # it was no start bit for the chip: its overload flag begins here
            return ns() + .75 * bit
        if was_rx and not rx and tx and 0 < .75 * bit - phase < UNSURE * bit and all(r.state == "intermission" and r.count == 1 for r in self.refs):
            # Just before the sample of the second bit of the intermission. If the chip has taken that sample already, this is a start bit, and
            # the chip follows this edge. If not, its own overload flag comes at once
            self.step([1, 0], tx)
            self.moved, self.start = -1e9, ns()
            return ns() + .75 * bit
        if was_rx and not rx and tx and self.hunting():
            if abs(phase - .75 * bit) < UNSURE * bit:
                self.step([1], tx, self.refs)                   # or the sample was already taken
            self.moved = -1e9                                   # the next one is far from this edge
            return ns() + .75 * bit
        if was_tx and not tx and all(r.state == "idle" for r in self.refs):
            return ns() + .75 * bit                                 # the chip starts a frame, and on a free bus that can be anywhere
        if was_tx and not tx and ref.state in ("flag", "frame"):
            # Our own edge. In the middle of a bit it is a flag that starts late
            late = (phase + .3 * bit) % bit - .3 * bit
            if ref.state == "flag" and late > .2 * bit:
                if ref.was == "overload":
                    if late > .65 * bit and ref.mode != "passive":      # the head of can.s says it for a passive node only
                        self.fail(f"an overload flag starts {late / bit:.2f} bits late")
                    rig.cover(LATE, state=ref.mode, tenths=round(late / bit * 10))
                return due
            return ns() + .75 * bit if late < .26 * bit else due
        if -.26 * bit < phase < .26 * bit or phase > .74 * bit:     # an early one belongs to the next bit
            if abs(phase - .75 * bit) < UNSURE * bit and was_rx and any(r.state == "passive_flag" and r.flag_bits[-5:] == [1] * 5 for r in self.refs):
                self.step([1], tx, self.refs)               # in the sample point itself. The chip knows by the time that the level lasted for this bit too
            return ns() + .75 * bit
        return due

    def hunting(self):
        """Between frames every edge is a start bit, wherever it is: hard synchronisation (13.9.3)."""
        return (any(ref.state in ("idle", "suspend") or ref.state == "intermission" and ref.count == 2 for ref in self.refs) and
                all(ref.state in ("idle", "suspend", "intermission", "delimiter", "unsure") for ref in self.refs))

    def step(self, seen, tx, besides=()):
        """One bit. besides: references that do not take it."""
        for ref in self.refs:
            if ref.state == "unsure" and self.rig.blind:
                ref.guessed = True                              # nobody can look into the chip: see `counted`
            elif ref.state == "unsure":
                self.near()
                if ref.was_free >= 9:
                    ref.tec, ref.rec, ref.errors = (self.rig.peek(word) for word in (can.TEC, can.REC, can.ERRORS))
                if ref.pending is not None and len(self.refs) > 1 and self.rig.peek(can.REQUEST) > 1:
                    ref.pending = "sent"                        # not in these bits: another reference knows better. 0: the host took it back
        self.refs = [ref for ref in self.refs if ref.pending != "sent"] or self.refs
        before = self.ref.place(), self.ref.count
        found = [(new, wrong) for ref in self.refs for rx in seen for new, wrong in ref.branches(rx, tx)]
        self.bits += 1
        self.trace.append((before, seen[0], tx))
        del self.trace[:-40]
        when = ns(), (get_sim_time("step") - self.rig.chip.start_ps) / self.rig.chip.period
        good = []
        for new, wrong in found:
            for event in new.events:
                event.when = event.when or when
            if not wrong:
                twin = next((i for i, old in enumerate(good) if old.same(new)), None)
                if twin is None:
                    good.append(new)
                    continue
                new.past = good[twin].past = tuple(map(min, new.past, good[twin].past))
                if len(new.tolerated) < len(good[twin].tolerated):
                    good[twin] = new
        if ns() > float(os.getenv("BITS", "inf")):              # every bit from that time on, to find a cause. Only on the model
            self.near()
            chip = [self.rig.peek(word) for word in (can.TEC, can.REC, can.ERRORS)]
            print(f"{ns():.0f} sees {seen} drives {tx} {chip}: " + " | ".join(
                f"{r.place()} {r.count} {r.tec},{r.rec},{r.errors} {'S' if r.sender else 'R'} next {r.out}{' ' + w if w else ''}" for r, w in found[:10]), flush=True)
        if not good:
            self.fail(found[0][1])
        if len(good) > 64:
            good = self.fewer(good)
        self.refs = good + list(besides)
        if len(good) > 1000:
            self.fail("too many ways to understand this")
        # The chip counts the frame before in the first bits of the next one, and later when it is passive. The model of the chip runs ahead
        # of the time until something changes, so it has to take small steps before somebody looks at its memory.
        if self.ref.state == "frame" and not self.rig.blind:
            if self.ref.at == 10:
                self.near()
            elif self.ref.at == 20:
                self.counted(*self.has())
                self.ring()
            elif self.ref.at > 20:
                self.rig.chip.transport.limit = 512
        if len(self.refs) > 1 and self.ref.state == "idle" and not self.rig.blind:
            self.near()
            if self.ref.quiet > 12:
                self.ring()
        # After a flag the counters are ready before its delimiter ends. That tells the references apart when one flag follows the other.
        if len(self.refs) > 1 and not self.rig.blind and self.ref.state in ("flag", "passive_flag", "after", "delimiter"):
            if self.near() and self.ref.state == "delimiter" and self.ref.count == 6:
                now = self.has()
                self.refs = [r for r in self.refs if r.state != "delimiter" or r.counters() == now] or self.refs
                if all(r.state == "delimiter" for r in self.refs):
                    self.counted(*now)
        # A passive flag can go on through the frames of others. What the chip counts meanwhile tells where it really is. In a frame TEC and REC
        # can come later, but not the number of errors. Without that the ways that saw no error stay for as long as the frame is right.
        flags = "passive_flag", "after", "delimiter"
        if any(r.state in flags and r.age > 6 for r in self.refs) and (len(self.refs) > 1 or self.bits % 8 == 0) and not self.rig.blind:
            if self.near():
                now = self.has()
                good = [r for r in self.refs if r.age <= 6 or (r.errors == now[2] if r.state == "frame" else r.state not in flags or r.counters() == now)]
                if not good:
                    self.counted(*now)
                self.refs = good
            self.near()
        # The chip counts an error within 6 bits. So who had more of them 7 bits ago than the chip has now is wrong, whatever came after.
        if len(self.refs) > 8 and not self.rig.blind and self.near():
            errors = self.has()[2]
            self.refs = [r for r in self.refs if r.state == "unsure" or (errors - r.past[0]) & 0xFFFF < 0x8000] or self.refs
        self.tell()

    slowed = None

    def near(self):
        """The model runs up to 512 clocks ahead of the bus. This keeps it close. Gives True when what it shows is already of this bit."""
        transport = self.rig.chip.transport
        if transport.limit != 4:
            transport.limit, self.slowed = 4, self.bits
        return self.bits - (self.slowed or 0) > 512 / self.rig.chip_bit * self.rig.chip.period / 1000 + 1

    def has(self):
        """TEC, REC and errors of the chip. Over 127 REC says nothing, and the program may take it to 128 later."""
        tec, rec, errors = (self.rig.peek(word) for word in (can.TEC, can.REC, can.ERRORS))
        return [tec, min(rec, 128), errors]

    base = None

    def ring(self):
        """Was a frame received? The references that say so are told apart by the place of the next one in the ring of the chip. When the ring
        was full that says nothing."""
        head, tail = self.rig.peek(can.HEAD), self.rig.peek(can.TAIL)
        full = (tail - head) // can.SLOT_WORDS % can.SLOTS < 2
        if self.base and len(self.refs) > 1 and not full:
            moved = (head - self.base[0]) // can.SLOT_WORDS
            self.refs = [r for r in self.refs if r.state == "unsure" or (r.received - self.base[1] - moved) % can.SLOTS == 0] or self.refs
        if full:
            self.base = None
        elif len(self.refs) == 1:
            self.base = (head, self.ref.received)

    def empty(self):
        """The host has read all frames. So a reference that still has one is wrong, or the ring was full when it came. From here on they all
        count the frames from the same number again."""
        if len(self.refs) < 2 or any(e.kind == "received" and e.when[0] > ns() - 30 * self.rig.bit for r in self.refs for e in r.events):
            return                                              # the chip needs some bits until a frame is in the ring
        left = lambda ref: any(e.kind == "received" and "taken" not in e.info and not self.rig.was_full(e, self.rig.taken) for e in ref.events)
        self.refs = [r for r in self.refs if not left(r)] or self.refs
        for ref in self.refs:
            ref.received = self.ref.received
        self.base = None
        self.tell()

    def fewer(self, refs):
        """Some samples can be read both ways, and then each one doubles the references of a frame. Only those with the bits of a frame that
        somebody gave can end well. Of the others one of each kind is enough: what their bits were no longer counts."""
        kept, lost = [], []
        for ref in refs:
            if ref.state != "frame" or any(raw[:len(ref.parser.raw)] == ref.parser.raw for raw in self.rig.raws):
                kept.append(ref)
            elif not any(ref.same(old, lost=True) for old in lost):
                lost.append(ref)
        return [ref for ref in refs if any(ref is one for one in kept + lost)]

    def counted(self, *chip):
        """These are TEC, REC and the errors of the chip. On the hardware they are the first news after the bits that nobody knows."""
        for ref in self.refs:
            if ref.guessed and ref.state != "unsure":
                ref.tec, ref.rec, ref.errors, ref.guessed = *chip, False
        good = [r for r in self.refs if r.counters() == list(chip) or r.state == "unsure"]
        if not good:
            self.fail(f"the chip has counted TEC, REC, errors = {list(chip)}, and it is {self.ref.counters()}")
        self.refs = good

    def tell(self):
        if len(self.refs) == 1:
            ref = self.ref
            for name in ref.tolerated:
                self.rig.cover(TOLERATED, fault=name)
                self.rig.late_flag |= name == "CAN-6"
                self.rig.s.note(f"{ns():.0f} tolerated: {name}")
            ref.tolerated = ()
            events = ref.events[:]
            ref.events.clear()
            for event in events:
                self.rig.event(event)

    def fail(self, text):
        for ref in self.refs[:6]:                               # what was not told yet
            self.rig.s.note(f"now {ref.state} {ref.role} {ref.tec} {ref.rec} {ref.tolerated} " + " / ".join(
                f"{e.when[0]:.0f} {e.kind} " + " ".join(f"{k}={v}" for k, v in e.info.items() if k != "message") for e in ref.events[-int(os.getenv("EVENTS", "4")):]))
        if len(self.refs) > 1:                                  # why they are two
            first, second = (vars(r) for r in self.refs[:2])
            self.rig.s.note("the first two differ in " + " ".join(f"{k}:{first[k]}/{second[k]}" for k in first if k not in ("events", "parser") and first[k] != second[k]))
        if not self.rig.blind:
            words = [self.rig.peek(word) for word in (can.TEC, can.REC, can.ERRORS, can.GROUPS, can.REQUEST)]
            self.rig.s.note(f"the chip has TEC, REC, errors, groups, request {words}")
        if self.ref.parser:
            self.rig.s.note("the last frame without its stuff bits: " + "".join(map(str, self.ref.parser.raw)))
        tail = " ".join(f"{p[0][:5]}{p[1]}:{rx}{tx}" for p, rx, tx in self.trace[-24:])
        self.rig.s.note(f"place:seen,driven  {tail}")
        raise AssertionError(f"at {ns():.0f} ns, bit {self.bits}: {text}")


class Saboteur:
    """Disturbs chosen bits: a dominant level for everybody, or the opposite level for the chip alone."""

    def __init__(self, rig):
        self.rig, self.orders, self.left, self.how, self.fired = rig, [], 0, None, 0
        self.driving = False
        # Nobody finds his place again while the bus is held, nor in the 11 bits after it. Then the next start bit would come more than a
        # quarter of a bit beside its place, which the chip ignores.
        c = rig.c
        clock = max(abs(ppm) for ppm in c["node_ppm"][:c["nodes"]]) + abs(c["chip_ppm"])
        self.longest = max(8, round((room(c) - c["jitter"] - c["delay"]) * 1e6 / clock) - 17) if clock else 40

    def order(self, place, skip, how, size, role=None):
        """After `skip` bits in that place of a frame or flag, `size` bits are disturbed."""
        size = min(size, self.longest)
        self.orders.append([place, skip, how, size, role])

    def plan(self, due):
        rig = self.rig
        ref = rig.ref
        if not self.left and self.orders:
            place, skip, how, size, role = self.orders[0]
            if ref.place() == place and role in (None, ref.role):
                if skip:
                    self.orders[0][1] -= 1
                else:
                    self.orders.pop(0)
                    self.left, self.how = size, how
                    self.fired += 1
                    rig.cover(DISTURBED, place=place, how=how, role=ref.role)
        now = self.how if self.left else None
        self.left = max(0, self.left - 1)
        if now or self.driving:
            self.driving = bool(now)
            rig.chip.spawn(self.act(due - .75 * rig.chip_bit, now))

    async def act(self, when, how):
        await delay(max(.001, when - ns()))
        self.rig.pull_down(how == "bus")
        self.rig.flip(how == "chip")


class Rig:
    """The chip, its transceiver or its one wire, and the other nodes."""

    def __init__(self, dut, s, c):
        self.s, self.rng, self.c, self.cover = s, s.rng, c, s.cover
        self.two = c["pins"] == "two"
        routes = {"ui3": 0, "uio5": 1, "uio6": 2} if self.two else {"uio0": 0}
        self.chip = Chip(dut, routes, ppm=c["chip_ppm"])
        self.blind = self.chip.hardware or BLIND            # nobody looks into the chip, and the session has only the wires and the host
        self.board = Board()
        self.port = can.add(self.board, threads=(c["thread"],), rate=c["rate"], pins=("ui3", "uio5") if self.two else ("uio0",))
        self.board.interrupts(events=3 << 2 * c["thread"])
        others = [n for n in range(4) if n != c["thread"]]
        sessions.busy_neighbours(self.board, assemble, others[:c["neighbours"]])
        self.bit = 1e9 / c["rate"]
        self.chip_bit = self.bit / (1 + c["chip_ppm"] * 1e-6)
        self.saboteur = None
        self.flipped = self.held = False
        self.expected, self.given, self.sent, self.known = [], None, 0, set()
        self.lost, self.taken, self.log = 0, [], []       # taken: when the host took each frame
        self.hold = self.off = self.late_flag = False
        self.one = Lock()                     # one call of `receive` at a time
        self.failure, self.failed, self.stop, self.using = None, Event(), False, 0
        self.all = set()                    # every message that anybody wanted to send
        self.raws = []                      # and its bits

    async def __aenter__(self):
        chip, c = self.chip, self.c
        for name in ("ui3", "uio5", "uio6") if self.two else ("uio0",):
            chip.pull(name, rise_ns=20)
        await chip.__aenter__()
        bus = "uio6" if self.two else "uio0"
        self.bus = chip.wire(bus)
        self.rx = chip.wire("ui3" if self.two else "uio0")
        self.hand = chip.wire(bus, 3)
        timing = device.Timing(rate=c["rate"])
        self.nodes = [device.Node(chip.wire(bus, i), Timebase(c["node_ppm"][i], c["jitter"], seed=i + 1), timing) for i in range(c["nodes"])]
        if self.two:
            self.out, self.near, self.view = chip.wire("uio5"), chip.wire(bus, 2), chip.wire("ui3", 0)
            chip.spawn(self.transceiver())
            chip.spawn(self.receiver())
        await chip.load(self.board, {c["thread"]: assemble_file(can.HERE / "can.s")})
        await delay(40 * self.bit)
        await chip.write(0, self.page + can.TEC, [c["tec"], c["rec"]])
        self.monitor = Monitor(self, self.reference(c["tec"], c["rec"]))
        self.saboteur = Saboteur(self)
        self.watch = self.spawn(self.monitor.run())
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    def reference(self, tec=0, rec=0):
        rate, above = self.c["rate"], {"CAN-3": 800_000, "CAN-6": 600_000, "CAN-11": 600_000, "CAN-13": 900_000}
        return Reference(KNOWN, tec, rec, allowed=[name for name in OPEN if rate > above.get(name, 0)], fast=rate if rate >= 800_000 else 0)

    @property
    def ref(self):
        return self.monitor.ref

    def want(self, message):
        for ref in self.monitor.refs:
            ref.pending = message

    @property
    def page(self):
        return isa.data_address(self.c["thread"])

    def peek(self, word):
        """A word of the page of the program without using the bus. Only on the model."""
        value, model = c_uint(), self.chip.transport
        assert model.lib.q_read(model.handle, f"c0.data{self.page + word}".encode(), byref(value))
        return value.value

    # ---- wires
    def tx(self):
        """What the chip sends, also when others drive the same wire."""
        return self.out.read() if self.two else int(not int(self.rx.used.value) >> 4)

    def tx_moves(self):
        return [self.out.change() if self.two else ValueChange(self.rx.used)]

    async def transceiver(self):
        last = self.out.read()
        while True:
            if last == self.out.read():
                await self.out.change()
            last = self.out.read()
            self.chip.spawn(self.later(self.c["delay"] * self.bit / 2, self.near.open_drain, last))

    async def receiver(self):
        while True:
            await self.bus.change()
            if not self.bus.read() and self.ref.state == "idle":
                self.hide_start()
            self.chip.spawn(self.later(self.c["delay"] * self.bit / 2, self.show))

    def hide_start(self):
        """The chip does not see the start bit, its own or that of another node. Nobody knows before when it comes, so this is not for `plan`."""
        orders = self.saboteur.orders
        if orders and orders[0][0] == "sof" and orders[0][2] == "chip" and not self.flipped:
            size = orders.pop(0)[3]
            self.flipped = True
            self.cover(DISTURBED, place="sof", how="chip", role="receiver" if self.out.read() else "sender")
            self.chip.spawn(self.later(size * self.bit + self.c["delay"] * self.bit / 2, self.flip, False))

    async def later(self, pause, function, *args):
        await delay(max(pause, .001))
        function(*args)

    def show(self):
        self.view.drive(self.bus.read() ^ self.flipped)

    def flip(self, on):
        if self.two and on != self.flipped:
            self.flipped = on
            self.show()

    def pull_down(self, on):
        self.hand.open_drain(0 if on else 1)

    # ---- what the reference tells
    def event(self, e):
        i, kind, (at, clocks), cover = e.info, e.kind, e.when, self.cover
        told = {k: v for k, v in i.items() if k not in ("message", "stuff")}
        if "message" in i:
            told["frame"] = f"{i['message'].identifier:x} {i['message'].data.hex()}"
        self.s.note(f"{at:.0f} {kind} {self.ref.tec} {self.ref.rec} " + " ".join(f"{k}={v}" for k, v in told.items()))
        shape = lambda m: "extended" if m.extended else "standard"
        count = lambda n: "0" if not n else "1 to 127" if n < 128 else "over 127"
        mode = i.get("mode")
        if mode and mode != self.mode:
            change = f"{self.mode} to {mode}"
            if self.mode != "bus-off":
                cover(STATE, change=change)
            self.mode = mode
        if kind == "start":
            cover(START, role=i["role"], state=mode, after=i["quiet"])
            self.attempts += i["role"] == "sender"
        elif kind == "error":
            name = i["name"] + (f" {i['eof']}" if i["name"] == "eof" else "")
            cover(ERROR, what=f"{i['kind']}, {name}, {i['role']}", kind=i["kind"], role=i["role"], state=mode, phase=int(clocks % 4 * 4),
                  fast=self.c["rate"] > 500_000)
            if i["exempt"]:
                cover(EXEMPT, state=mode)
            self.beaten("error")
        elif kind == "lost":
            self.lost_at = ("extended" if i["extended"] else "standard"), i["bit"]
        elif kind == "overload":
            cover(OVERLOAD, why=i["why"], role=i["role"], state=mode)
        elif kind == "flag over":
            cover(FLAG, kind=i["was"], role=i["role"], others=i["extra"])
        elif kind == "passive flag":
            cover(SILENT, role=i["role"], others=i["others"], bits=i["size"])
        elif kind == "third":
            cover(THIRD, waiting=i["waiting"])
        elif kind == "suspend cut":
            cover(SUSPEND, bit=i["bit"])
        elif kind == "received":
            m = i["message"]
            cover(RECEIVED, format=shape(m), remote=m.remote, dlc=m.dlc, srr=m.srr, reserved=m.reserved, counter=count(i["counter"]))
            self.beaten(shape(m))
            if m.plain() not in self.all:
                raise AssertionError(f"a frame that nobody sent: {m}")
            self.lost += i.get("taken") is False
            if "taken" not in i:
                # How many were in the chip then. This is told later when there were several references, and the host has taken some since.
                self.expected.append((m.plain(), len(self.expected) + sum(t > at for t in self.taken)))
        elif kind == "sent":
            m = i["message"]
            cover(SENT, format=shape(m), remote=m.remote, dlc=m.dlc, counter=count(i["counter"]), attempts=max(1, self.attempts))
            # This can be told late, and the user may have taken that frame back and given another one since
            self.sent, self.attempts = self.sent + (self.given is None or m.plain() == self.given.plain()), 0
        elif kind == "invented":
            raise AssertionError(f"at {at:.0f} ns the chip starts a frame that nobody gave it")
        elif kind == "bus-off":
            cover(STATE, change=f"{self.mode} to bus-off")
            self.mode, self.off = "bus-off", True

    def beaten(self, by):
        if self.lost_at:
            ours, bit = self.lost_at
            self.cover(ARBITRATION, lost=f"{ours} {bit}", ours=ours, then=by)
            self.lost_at = None

    mode, attempts, lost_at = "active", 0, None

    # ---- tasks. The first error of any of them ends the session, when the others have finished what they do with the port of the host
    def spawn(self, coro):
        async def guarded():
            try:
                return await coro
            except Exception as error:
                self.failure = self.failure or error
                self.failed.set()
        return self.chip.spawn(guarded())

    async def finish(self):
        self.stop = True
        for _ in range(1000):
            if not self.using:
                break
            await delay(5000)

    # ---- the computer of the user
    async def host(self, name, *args, **settings):
        if self.stop:
            await Event().wait()
        self.using += 1
        try:
            return await self.chip.host(lambda link: getattr(can.Can(link, self.port), name)(*args, **settings))
        finally:
            self.using -= 1

    def message(self, ours):
        rng = self.rng
        extended, remote = rng.random() < .5, rng.random() < .15
        width = 29 if extended else 11

        def piece(bits):
            runs = (1 << rng.randrange(bits + 1)) - 1
            return rng.choice((rng.getrandbits(bits), runs, runs ^ (1 << bits) - 1))
        if self.last is not None and rng.random() < .5:         # near to another one, so that the arbitration takes long
            base, ext = self.last
            base = base if ext == extended else base << 18 | piece(18) if extended else base >> 18
            ident = base ^ (1 << rng.randrange(width) if rng.random() < .8 else 0)
        else:
            ident = piece(width)
        if extended and rng.random() < .1:                      # then a stuff bit follows the RTR bit
            ident &= ~15
        same = self.last and rng.random() < .04                 # two senders with the same identifier
        if same:
            ident, extended = self.last
        self.last = ident, extended
        dlc = rng.choice((0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 8))
        if rng.random() < (.1 if ours else .2):
            dlc = rng.randrange(9, 16)
        data = b"" if remote else bytes(piece(8) for _ in range(min(dlc, 8)))
        odd = {} if ours or rng.random() < .7 else dict(srr=rng.getrandbits(1) if extended else 1, reserved=rng.getrandbits(2 if extended else 1))
        m = Message(ident, data, extended, remote, dlc, **odd)
        self.all.add(m.plain())
        self.raws.append(raw_bits(m))
        return m

    last = None

    async def sending(self, count):
        """The user gives frames to the chip, and takes some of them back."""
        rng = self.rng
        for _ in range(count):
            late, patience = rng.randrange(2, 11) if rng.random() < .15 else 0, 600      # half bits: others may never leave the bus free
            if not late:
                await delay(rng.choice((.01, rng.random() * 20, rng.random() * 200)) * self.bit)
            while self.hold and not self.off:
                await delay(10 * self.bit)
            if self.off:                                        # by dominant bits after an overload flag, and no frame was waiting
                break
            # A start that is some bits late, right after the last frame. By chance nearly all of them come in the first bits
            while late and patience and not (self.ref.state == "idle" and self.ref.quiet >= late) and not self.hold and not self.off:
                patience -= 1
                await delay(.5 * self.bit)
            m = self.message(True)
            before, self.given = self.sent, m
            self.want(m)
            await self.host("start", m.identifier, m.data, m.extended, m.remote, m.dlc)
            quiet, patience = 0, rng.randrange(300, 4000)
            while self.sent == before and not self.off:
                await delay(5 * self.bit)
                quiet = quiet + 5 if self.ref.state == "idle" and self.bus.read() else 0
                if quiet > 40 and all(ref.pending is not None for ref in self.monitor.refs):     # None: sent, and not told yet because there are several references
                    self.monitor.fail("a frame waits and the bus is free, but it does not start")
                patience -= 5
                if patience < 0:
                    self.cover(USER, what="frame taken back")
                    await self.host("cancel")
                    await delay(3 * self.bit)
                    while self.ref.state not in ("idle", "off") and self.ref.sender:
                        await delay(self.bit)
                    await delay(3 * self.bit)
                    if not (self.ref.sender and self.ref.state == "frame"):
                        self.want(None)
                        break
            if self.off:
                break
            if self.sent != before:
                await delay(15 * self.bit)
                if await self.host("waiting"):
                    self.monitor.fail("the frame went out and the driver says that it still waits")
            self.given = None
        self.given = None

    async def free(self, bits):
        """Waits until the bus has been recessive for so long."""
        start, run = ns(), 0
        while run < bits:
            await delay(self.bit)
            run = run + 1 if self.bus.read() else 0
            if ns() - start > 20000 * self.bit:
                raise AssertionError("the bus does not come to rest")

    async def reading(self):
        while True:
            await delay(self.rng.choice((1, 50, 300, self.c["slow_host"])) * self.rng.random() * self.bit)
            for _ in range(self.rng.randrange(1, 5)):
                if not await self.take():
                    break

    async def take(self):
        async with self.one:
            return await self.take_one()

    before = after = None

    async def spoiled(self):
        """`receive` with one of RING_PLANTS."""
        if self.after:
            got, self.after = self.after, None
            return got
        before, self.before = self.before, await self.host("receive")
        got = self.before
        if got is None or len(self.monitor.refs) < 2:
            return got
        if PLANT == "frame_lost":
            return await self.host("receive") or got
        if PLANT == "frame_twice" and before is None:
            return got
        self.after = got                                # one frame more than the chip gave, and then the right one
        return before if PLANT == "frame_twice" else got._replace(identifier=got.identifier ^ 1)

    def was_full(self, received, taken):
        """Was there no room in the ring for that frame? All that the host has taken since were waiting then. It works on the hardware too,
        where nobody can look at the ring."""
        return sum(t > received.when[0] for t in taken) >= WAITING

    async def take_one(self):
        got = await self.host("receive") if PLANT not in RING_PLANTS else await self.spoiled()
        if got is None:
            self.monitor.empty()
            return False
        got = (got.identifier, got.data, got.extended, got.remote, got.dlc)
        self.taken.append(ns())
        self.s.note(f"{ns():.0f} the host takes {got[0]:x} {got[1].hex()}, {len(self.expected)} expected")
        while self.expected:
            message, waiting = self.expected.pop(0)
            if message == got:
                return True
            if waiting < WAITING:
                self.monitor.fail(f"lost {message}, {waiting} waited. The next one is {got}")
            self.lost += 1
        # While there are several references nothing is told yet. Those stay where it is the next frame that was received. Only frames that
        # came when the ring was full can be missing before it.
        def next_ones(ref):
            new = [i for i, e in enumerate(ref.events) if e.kind == "received" and "taken" not in e.info]
            right = next((n for n, i in enumerate(new) if ref.events[i].info["message"].plain() == got), len(new))
            return new[:right + 1] if right < len(new) and all(self.was_full(ref.events[i], self.taken[:-1]) for i in new[:right]) else []
        good = [(ref, new) for ref in self.monitor.refs if (new := next_ones(ref))]
        if len(self.monitor.refs) > 1 and good:
            for ref, new in good:
                for i in new:
                    e = ref.events[i]
                    ref.events[i] = type(e)(e.kind, {**e.info, "taken": i == new[-1]}, e.when)     # the references share their events. False: lost
            self.monitor.refs = [ref for ref, _ in good]
            self.monitor.tell()                                 # now, because on a free bus the next bit can be far away
            return True
        self.monitor.fail(f"the driver gives a frame that was not received: {got}")

    async def node(self, n, count):
        """Another node. It repeats each frame until it is sent."""
        node, rng, mine = self.nodes[n], self.rng, None
        while True:
            if mine is None and count and not self.hold and rng.random() < self.c["load"]:
                mine, count = self.message(False), count - 1
            node.ack = self.acks
            if node.state == "bus-off":
                node.tec = node.rec = 0
            if rng.random() < .05:
                node.overloads = rng.randrange(1, 3)
            try:
                result = await node.attempt(mine if not self.hold else None, timeout_ns=rng.choice((3, 7, 8, 9, 30, 100)) * self.bit)
            except TimeoutError:
                continue
            if result == "sent":
                mine = None

    acks = True

    async def check(self):
        """Nobody starts anything new. The counters have to be those of the reference, and all frames are there."""
        self.hold, rng = True, self.rng
        for _ in range(3000):
            await delay(5 * self.bit)
            if self.given is None and self.ref.state == "idle" and self.bus.read():
                break
            if self.off:
                break
        else:
            self.monitor.fail("the bus does not come to rest")
        if self.off:
            return
        await delay(30 * self.bit)
        # A pulse that is over long before the sample point is not a start of frame
        for _ in range(rng.randrange(3)):
            self.hand.open_drain(0)
            await delay((.02 + .4 * rng.random()) * self.bit)
            self.hand.open_drain(1)
            self.cover(USER, what="short pulse on a free bus")
            await delay((2 + 10 * rng.random()) * self.bit)
        status = await self.host("status")
        self.monitor.counted(status.transmit_errors, status.receive_errors, status.errors)
        self.monitor.refs = [min(self.monitor.refs, key=lambda ref: len(ref.tolerated))]    # from here on they all say the same
        self.monitor.tell()
        mine = (self.ref.mode, self.ref.tec, min(self.ref.rec, 128), self.ref.errors & 0xFFFF)
        if status[:4] != mine:
            self.monitor.fail(f"the driver says {status}, and it is {mine}")
        while await self.take():
            pass
        if any(waiting < WAITING for _, waiting in self.expected):
            self.monitor.fail(f"lost: {self.expected}")
        self.lost += len(self.expected)
        self.expected.clear()
        if bool(self.lost) != status.dropped:
            self.monitor.fail(f"{self.lost} frames were lost, and the driver says {status.dropped}")
        self.cover(USER, what="ring full, frames lost" if self.lost else "nothing lost")
        errors = await self.chip.read(0, ERR, 2)
        if errors[0] or errors[1] & ~(4 << self.c["thread"] // 2 if self.late_flag else 0):      # CAN-6: the word of the flag came too late
            self.monitor.fail(f"error flags of the chip {errors}")
        self.hold = False


LONG = {"id": 11, "id ext": 18, "rtr/srr": 2, "rtr ext": 2, "control": 6, "data": 40, "crc": 15, "eof": 7, "intermission": 3, "flag": 6, "passive_flag": 8, "delimiter": 7,
        "suspend": 8}


def plant():
    """One of PLANTS, which the sessions must find. The driver takes its program and its eFPGA from a copy."""
    if can.HERE == ROOT / "examples/can":
        if PLANT in RING_PLANTS:
            return
        name, old, new = PLANTS[PLANT]
        folder = Path(tempfile.mkdtemp())
        for file in ("can.s", "can.v"):
            text = (can.HERE / file).read_text()
            if file == name:
                assert text.count(old) == 1, f"{name} has changed, and this planted error does not fit any more"
                text = text.replace(old, new)
            (folder / file).write_text(text)
        can.HERE = folder


def settings(s):
    rng = s.rng
    rate = rng.choice((1_000_000, 1_000_000, 800_000, 500_000, 250_000, 125_000))
    two = rng.random() < .6
    sign = rng.choice((-1, 1))          # one clock can be 6250 ppm away from the chip, not two in opposite ways
    return dict(rate=rate, pins="two" if two else "one", thread=rng.randrange(4), neighbours=rng.choice((0, 0, 1, 2, 3)),
                chip_ppm=rng.choice((0, 100, -100)), nodes=rng.choice((1, 2, 2) if two else (1, 2, 2, 3)),          # a wire has four drivers
                node_ppm=[sign * rng.choice((0, 0, 500, 6250, 6250 * rng.random())) for _ in range(3)], jitter=rng.choice((0, .05)),
                delay=rng.choice((0, rng.random() * .2, .2)) if two else 0,         # less when a clock is far away: see `within`
                tec=rng.choice((0, 0, rng.randrange(100, 128), 127)), rec=rng.choice((0, 0, rng.randrange(100, 128))),
                errors=rng.choice((0, .3, 1, 3)), load=rng.choice((.05, .3, 1)), slow_host=rng.choice((500, 500, 5000)),
                lonely=rng.random() < .1, frames=rng.randrange(4, 13), rounds=rng.randrange(1, 4))


def room(c):
    """The largest jump of the chip, a quarter of a bit, less the 5 clocks at most that an edge needs to get into it, in bits. An edge that
    comes later than that after a lost arbitration is ignored, and from then on the chip samples at a wrong place."""
    return min(.22, .25 - 5 * c["rate"] / 60e6)


def within(c):
    """The delay, the jitter and what a slow clock loses in 11 bits without an edge stay below that. See verif/random/limits/can."""
    slow = max(abs(ppm) for ppm in c["node_ppm"][:c["nodes"]]) + abs(c["chip_ppm"])
    jitter = min(c["jitter"], room(c) - 11e-6 * slow)
    return dict(c, jitter=jitter, delay=max(0, min(c["delay"], room(c) - jitter - 11e-6 * slow)))


async def session(dut, s):
    c = within(settings(s))
    s.note(f"settings {c}")
    if PLANT:
        plant()
    async with Rig(dut, s, c) as rig:
        rig.chip.spawn(s.watch(rig.chip))
        s.cover(SETTINGS, rate=c["rate"], pins=c["pins"], thread=c["thread"], nodes=c["nodes"], neighbours=c["neighbours"], chip_ppm=c["chip_ppm"],
                node_ppm=max(c["node_ppm"][:c["nodes"]], key=abs), jitter=c["jitter"], delay=c["delay"], turn=int(s.phase), part=s.phase % 1)
        body = rig.spawn(traffic(rig, c["frames"], c["rounds"]))
        await First(body.complete, rig.failed.wait())
        await rig.finish()
        if rig.failure:
            s.note(f"settings {c}")
            raise rig.failure


async def traffic(rig, frames, rounds):
    rng, c = rig.rng, rig.c
    for i in range(c["nodes"]):
        rig.spawn(rig.node(i, 10 ** 6))
    rig.spawn(rig.reading())
    for part in range(rounds):
        rig.acks = not (c["lonely"] and part == 1)
        sender = rig.spawn(rig.sending(frames))
        while not sender.done():
            await delay(rng.random() * 100 * rig.bit)
            orders = rig.saboteur.orders
            if c["errors"] and not orders and rng.random() < c["errors"] / 3:
                if rng.random() < .15:                              # others that hold the bus after an overload flag, which is rare by chance
                    for order in rng.choice(((("intermission", 0), ("after", 0)), (("intermission", 1), ("after", 0)), (("delimiter", 6), ("after", 0)))):
                        rig.saboteur.order(*order, "bus", 1 if order[0] != "after" else rng.randrange(1, 30), None)
                    continue
                for _ in range(rng.choice((1, 1, 2, 3))):
                    place = rng.choice(PLACES)
                    how = rng.choice(("bus", "chip")) if rig.two else "bus"
                    size = rng.choice((1, 1, 2, 3)) if how == "chip" else rng.choice((1, 1, 1, 2, 5, 6, 7, 8, rng.randrange(1, 40)))
                    rig.saboteur.order(place, rng.randrange(LONG.get(place, 1)), how, size, rng.choice(("sender", "receiver")))
            elif orders and rng.random() < .1:
                orders.clear()                                  # it waits for something that does not come
        rig.saboteur.orders.clear()
        await rig.check()
        if rig.off:
            await bus_off(rig)
        elif rig.ref.mode == "passive" and rig.ref.tec > 127 and rng.random() < .5:
            tec = rng.randrange(128, 252)                       # nearer to bus-off
            for ref in rig.monitor.refs:
                ref.tec = tec
            await rig.chip.write(0, rig.page + can.TEC, tec)


async def bus_off(rig):
    """The chip is silent while the others talk. Then the user asks it to come back, and it does after 128 times 11 free bits."""
    rng, bit = rig.rng, rig.bit
    talk, rig.hold = rig.c["load"] > .05 and rng.random() < .6, False
    await delay(rng.random() * 600 * bit)
    if (await rig.host("status")).state != "bus-off":
        rig.monitor.fail("the driver does not say bus-off")
    waiting = rig.ref.pending
    if waiting and (talk or rng.random() < .5):                 # with others on the bus nobody knows in which bit the chip is back
        await rig.host("cancel")
        waiting = None
    if talk:
        await rig.host("recover")
        await delay(rng.random() * 800 * bit)
        rig.hold = True
        await rig.free(129 * 11 + 30)
    else:
        rig.hold = True
        await rig.free(30)
        start, before = ns(), rig.sent
        await rig.host("recover")
    while await rig.take():
        pass
    rig.watch.cancel()
    errors, rig.monitor = rig.ref.errors, Monitor(rig, rig.reference())
    rig.ref.errors = errors
    rig.watch = rig.spawn(rig.monitor.run())
    rig.mode, rig.attempts, rig.acks, rig.off = "active", 0, True, False
    if not talk:
        rig.want(waiting)
        if waiting:                                             # it goes out alone when the chip is back
            await First(rig.rx.falling(), Timer(round(2000 * bit), "ns"))
            if not 128 * 11 - 2 < (ns() - start) / bit < 129 * 11 + 200:
                rig.monitor.fail(f"back {(ns() - start) / bit:.0f} bits after the user asked for it")
            while rig.sent == before and not rig.off:
                await delay(10 * bit)
        else:
            await delay((129 * 11 + 30) * bit)
    rig.hold = False
    rig.cover(STATE, change="bus-off to active, " + ("others talk" if talk else "a frame waits" if waiting else "quiet"))


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "can", session, limit_ms=600)
