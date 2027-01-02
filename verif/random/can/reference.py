"""What a CAN controller has to do in each bit, from CAN 2.0 (Bosch) alone. It knows nothing about the chip.

`step(rx, tx)` is called once for each bit: what the node saw in its sample point, and what it drove in that bit. The reference says
if that was right, counts its errors, and knows what has to come in the next bit. Numbers C-xx are rows of PLAN.md.

`known` are the differences that the chip declares in the head of examples/can/can.s. Without them the reference is the standard.
"""
import copy
from dataclasses import dataclass, field

KNOWN = {"third": "a start bit in the third bit of the intermission makes us a receiver",
         "suspend": "error passive: 8 bits also after a frame that it received",
         "passive flag": "the 6 equal bits of a passive flag are only looked for from a later one on, at the high rates",
         "passive overload": "error passive: the first bit of the overload flag is recessive",
         "own flag": "a recessive bit in our own dominant flag is not counted. The flag may begin again there or not",
         "long delimiter": "over 800 kbit/s, up to 2 bits more of delimiter when others hold the bus for 8 bits more than our flag"}

# Faults of the program that are open: see verif/random/faults. Each one is allowed beside what is right, and nothing else is. When one is
# corrected, take out its line here: every place that asks for it then only takes what is right.
OPEN = {"CAN-3": "over 800 kbit/s and error passive: the delimiter is one bit longer after a flag in which others were dominant",
        "CAN-6": "over 600 kbit/s, when the chip does not see its own start bit, 5 of the 6 bits of its flag come one or two bits late. Error passive the delimiter is one bit late",
        "CAN-11": "over 600 kbit/s and error active: the start bit of another node in the late part of the intermission gets an overload flag of one bit",
        "CAN-13": "over 900 kbit/s and error active: when somebody else is dominant in bit 1 of the flag after a wrong CRC, the rest of it comes one bit late, or only its last bit"}


@dataclass(frozen=True)
class Message:
    identifier: int
    data: bytes = b""
    extended: bool = False
    remote: bool = False
    dlc: int = 0
    srr: int = 1                # what is sent in place of these bits. A receiver takes both values
    reserved: int = 0

    def plain(self):
        """What the user gets of it."""
        return self.identifier, self.data, self.extended, self.remote, self.dlc


def crc15(bits):
    reg = 0
    for bit in bits:
        top = reg >> 14 ^ bit
        reg = (reg << 1 & 0x7FFF) ^ (0x4599 if top else 0)
    return reg


def binary(value, width):
    return [value >> i & 1 for i in range(width - 1, -1, -1)]


def raw_bits(m):
    """From the start of frame to the end of the CRC, without stuff bits."""
    if m.extended:
        bits = [0, *binary(m.identifier >> 18, 11), m.srr, 1, *binary(m.identifier & 0x3FFFF, 18), int(m.remote), *binary(m.reserved, 2)]
    else:
        bits = [0, *binary(m.identifier, 11), int(m.remote), 0, m.reserved & 1]
    bits += binary(m.dlc, 4)
    for byte in m.data:
        bits += binary(byte, 8)
    return bits + binary(crc15(bits), 15)


def stuff(bits):
    """The bits of the wire, and for each one its place in `bits`. A stuff bit has the place of the bit before it, and is marked."""
    wire, place, run, last = [], [], 0, None
    for i, bit in enumerate(bits):
        wire.append(bit)
        place.append((i, False))
        run = run + 1 if bit == last else 1
        last = bit
        if run == 5:
            wire.append(1 - bit)
            place.append((i, True))
            last, run = 1 - bit, 1
    return wire, place


def wire_of(m):
    return stuff(raw_bits(m))[0] + [1] * 10


class Parser:
    """A frame as a receiver sees it, bit by bit."""

    def __init__(self):
        self.raw, self.run, self.last = [], 0, None
        self.part, self.size, self.count, self.message, self.crc_good = "body", None, 0, None, None
        self.stuffed = False

    def name(self):
        """The field of the bit that comes next."""
        if self.part != "body":
            return self.part
        n, ext = len(self.raw), len(self.raw) > 13 and self.raw[13]
        if n == 0:
            return "sof"
        if n < 12:
            return "id"
        if n == 12:
            return "rtr/srr"
        if n == 13:
            return "ide"
        if ext and n < 32:
            return "id ext"
        if ext and n == 32:
            return "rtr ext"
        control = 39 if ext else 19
        if n < control:
            return "control"
        return "data" if n < self.size - 15 else "crc"

    def due_stuff(self):
        return self.part == "body" and self.run == 5

    def arbitration(self):
        """Is the next bit in the arbitration field? Of a stuff bit: is it before the RTR bit?"""
        n = len(self.raw)
        ext = n > 13 and self.raw[13]
        if self.run == 5:
            return n <= 12 or bool(ext) and n <= 32     # after bit 13 a recessive one means that RTR was dominant, so it is over
        return n <= 12 or n == 13 or bool(ext) and n <= 32

    def feed(self, bit):
        """The kind of an error of the receiver, or None."""
        if self.part == "body":
            self.stuffed = self.run == 5
            if self.stuffed and bit == self.last:
                return "stuff"
            self.run = self.run + 1 if bit == self.last else 1
            self.last = bit
            if not self.stuffed:
                self.raw.append(bit)
                self.grown()
            if self.size == len(self.raw) and self.run != 5:
                self.part = "crc delimiter"
                self.finish()
            return None
        if self.part == "crc delimiter":
            self.part = "ack"
            return None if bit else "form"
        if self.part == "ack":
            self.part = "ack delimiter"
            return None
        if self.part == "ack delimiter":
            self.part = "eof"
            return "crc" if not self.crc_good else None if bit else "form"
        self.count += 1
        if self.count == 7:
            self.part = "done"
            return None                     # a dominant one is for the overload frame: 10.6.2
        return None if bit else "form"

    def grown(self):
        r = self.raw
        if self.size is None and len(r) > 13 and len(r) == (39 if r[13] else 19):
            value = int("".join(map(str, r[-4:])), 2)
            remote = r[32] if r[13] else r[12]
            self.size = len(r) + (0 if remote else 8 * min(value, 8)) + 15

    def finish(self):
        r = self.raw
        number = lambda a, b: int("".join(map(str, r[a:b])) or "0", 2)
        ext = bool(r[13])
        head = 39 if ext else 19
        data = bytes(number(i, i + 8) for i in range(head, self.size - 15, 8))
        self.crc_good = crc15(r[:-15]) == number(self.size - 15, self.size)
        self.message = Message(number(1, 12) << 18 | number(14, 32) if ext else number(1, 12), data, ext, bool(r[32] if ext else r[12]),
                               number(head - 4, head), r[12] if ext else 1, number(33, 35) if ext else r[14])


@dataclass
class Event:
    """Something that the coverage and the scoreboard want to know."""
    kind: str
    info: dict = field(default_factory=dict)
    when: tuple = None          # time and clock, from the one who calls `step`


class Reference:
    def __init__(self, known=(), tec=0, rec=0, allowed=(), fast=False):
        self.known, self.tec, self.rec = set(known), tec, rec
        self.state, self.sender = "idle", False
        self.out = None                     # of the next bit. None: it may start a frame
        self.pending = None                 # the Message that it wants to send
        self.events, self.parser, self.wire, self.at = [], None, None, 0
        self.count = self.extra = 0
        self.quiet = 99                     # bits since the last frame, without the intermission
        self.flag_bits = []

        self.errors = self.received = 0
        self.doubt, self.blamed, self.guessed = False, 0, False
        self.before, self.age = None, 0     # the counters, and for how many bits they have been the same
        self.past = (0,) * 7                # the errors of the last bits, the oldest first
        self.holes = self.skip = 0          # bits that are missing in our flag, and bits before a passive one begins
        self.allowed, self.fast = allowed, fast     # names of OPEN, and the rate if it is 800 kbit/s or more
        self.script, self.asked, self.tolerated = (), [], ()
        self.lost_at, self.alone, self.late_blame, self.longer, self.grace, self.again, self.tardy, self.was_free = None, False, False, 0, 0, False, False, 0

    # Two ways are right at times: what the standard says, and a fault that is open or a difference that depends on clocks. Then the one who calls follows both, until one is wrong.
    def maybe(self, name):
        if name not in self.allowed and name not in self.known:
            return False
        answer = self.script[len(self.asked)] if len(self.asked) < len(self.script) else False
        self.asked.append(name)
        if answer and name in OPEN:
            self.tolerated += (name,)
        return answer

    def counters(self):
        return [self.tec, min(self.rec, 128), self.errors & 0xFFFF]

    def copy(self):
        new = copy.copy(self)
        new.events, new.flag_bits = list(self.events), list(self.flag_bits)
        if self.parser:
            new.parser = copy.copy(self.parser)
            new.parser.raw = list(self.parser.raw)
        return new

    def branches(self, rx, tx):
        """[(reference after this bit, what the chip did wrong or None)], the right way first."""
        found, scripts = [], [()]
        while scripts:
            script = scripts.pop()
            new = self.copy()
            new.script, new.asked = script, []
            found.append((new, new.step(rx, tx)))
            scripts += [script + (False,) * (i - len(script)) + (True,) for i in range(len(script), len(new.asked))]
        return found

    def same(self, other, lost=False):
        """Will both say the same from here on? lost: nobody sends the frame that either has read, so both can only end in a wrong CRC."""
        skip = ("events", "script", "asked", "tolerated", "parser", "quiet", "before", "age", "past")
        if self.state not in ("delimiter", "intermission"):
            skip += ("tardy",)
        if self.state != "unsure":
            skip += ("doubt", "was_free", "blamed")
        if self.state not in ("flag", "passive_flag", "after"):         # what only the flags need
            skip += ("kind", "exempt", "was", "first", "flag_bits", "late_blame", "lost_at", "again", "longer")
            if self.state != "delimiter" or self.count > 1:
                skip += ("extra",)
        a, b = ({k: v for k, v in vars(r).items() if k not in skip} for r in (self, other))
        for r in (a, b):                                                # the end of a passive flag only looks at its last bits
            if "flag_bits" in r:
                bits = r["flag_bits"]
                r["flag_bits"] = (min(len(bits), 6), bits[-5:]) if self.state == "passive_flag" else None
        a["rec"], b["rec"] = min(self.rec, 128), min(other.rec, 128)    # over 127 the next good frame makes it 127, whatever it is: rule 8
        if a != b or self.state != "frame":
            return a == b
        a, b = vars(self.parser).copy(), vars(other.parser).copy()
        if lost:
            for r in (a, b):
                r["raw"], r["message"] = len(r["raw"]), None
        return a == b

    # What the others can see
    @property
    def mode(self):
        return "bus-off" if self.tec > 255 else "passive" if max(self.tec, self.rec) > 127 else "active"

    @property
    def role(self):
        return "sender" if self.sender else "receiver"

    def place(self):
        """Where the next bit is, for the one who wants to disturb it."""
        return self.parser.name() if self.state == "frame" else self.state

    def tell(self, what, **info):
        self.errors += what == "error"
        self.events.append(Event(what, info))

    def step(self, rx, tx):
        """None, or what the chip did wrong in this bit."""
        wrong = None
        if self.out is not None and tx != self.out:
            wrong = f"drove {tx} and not {self.out} in {self.place()} {self.count}, {self.role}, {self.mode}"
        getattr(self, "_" + self.state)(rx, tx)
        self.past = self.past[1:] + (self.errors,)
        self.before, self.age = self.counters(), self.age + 1 if self.counters() == self.before else 0
        return wrong

    # ---- between frames
    def beside(self):
        """A start bit at the late end of the delimiter. CAN-9: our frame goes out a bit after it, or some bits later. CAN-3: error passive
        the chip reads that frame wrong and counts an error. CAN-11: nothing to send, and an overload flag of one bit goes into that frame."""
        if self.mode == "passive" and not self.tardy:
            return False
        if not self.maybe("CAN-3" if self.mode == "passive" else "CAN-11" if self.pending is None else "CAN-9"):
            return False
        self.state, self.count, self.was_free, self.out, self.tardy = "unsure", 0, 0, None if self.tardy else 0, False
        self.doubt = True
        return True

    def _idle(self, rx, tx):
        self.quiet += 1
        if tx and not rx and self.quiet == 1 and self.beside():
            return
        if not tx:
            if self.pending is None:
                self.tell("invented")
            self.begin(rx, True)
        elif not rx:
            self.begin(rx, False)

    def begin(self, rx, sender):
        self.sender, self.state, self.parser, self.at = sender and self.pending is not None, "frame", Parser(), 0
        if self.sender:
            self.message = self.pending
            self.wire = wire_of(self.message)
        self.lost_at, self.alone, self.longer, self.tardy = None, False, 0, False
        self.tell("start", role=self.role, quiet=min(self.quiet, 12), mode=self.mode)
        self.quiet = 0
        self.out = 0
        self._frame(rx, 0)

    def _intermission(self, rx, tx):
        self.count += 1
        if not rx and (self.tardy or self.count == 3) and self.beside():
            return
        if not rx and self.count < 3 and self.tardy and self.mode == "passive" and self.maybe("CAN-3"):
            self.tell("error", kind="form", name="delimiter", role=self.role, mode=self.mode, stuff=False, exempt=False, bit=8, eof=0, level=0)
            return self.error("form")
        if not rx and self.count < 3:
            self.tell("overload", why=f"intermission {self.count}", role=self.role, mode=self.mode)
            return self.overload()
        if not rx:
            self.tell("third", waiting=self.pending is not None)
            self.quiet = 0
            if self.pending is not None and "third" not in self.known and self.mode == "active":
                return self.begin(rx, True)
            return self.begin(rx, False)
        if self.count == 3:
            self.quiet = 0
            if self.mode == "passive" and (self.sender or "suspend" in self.known):
                self.state, self.count, self.out = "suspend", 0, 1
            else:
                self.state, self.out = "idle", None

    def _suspend(self, rx, tx):
        self.count += 1
        self.quiet += 1
        if not rx:
            self.tell("suspend cut", bit=self.count)
            return self.begin(rx, False)
        if self.count == 8:
            self.state, self.out = "idle", None

    def _off(self, rx, tx):
        self.grace = max(0, self.grace - 1)
        self.out = None if self.grace else 1

    # ---- a frame
    def _frame(self, rx, tx):
        p, out = self.parser, self.out
        name, due, arbitration = p.name(), p.due_stuff(), p.arbitration()
        error = None
        if self.sender and out != rx:
            if arbitration and out and p.part == "body":
                if due:
                    error = "stuff"                 # exception 2 of rule 3
                else:
                    self.sender, self.lost_at = False, self.at
                    self.tell("lost", bit=len(p.raw), extended=self.message.extended, name=name)
            elif name != "ack":
                error = "bit"
        elif not self.sender and out == 0 and rx and name == "ack":
            error = "bit"                           # our acknowledge is not on the bus
        if self.sender and name == "ack" and rx:
            error = "ack"
        seen = p.feed(rx)
        if self.sender and name == "ack delimiter" and seen == "crc":
            seen = None                             # cannot be: a sender has seen its own CRC
        error = error or seen
        if self.sender and name == "eof" and not rx:
            error = "form"                          # also in the last bit: 10.6.1
        if error:
            exempt = self.sender and due and arbitration and error == "stuff" and out == 1 and not rx
            self.tell("error", kind=error, name=name, role=self.role, mode=self.mode, stuff=due, exempt=exempt, bit=len(p.raw), eof=p.count,
                      level=rx)
            return self.error(error, exempt, rx, arbitration)
        self.at += 1
        if p.part == "done":
            self.done(rx)
        elif self.sender:
            self.out = self.wire[self.at]
        else:
            self.out = 0 if p.part == "ack" and p.crc_good else 1

    def done(self, rx):
        if self.sender:
            self.tell("sent", message=self.message, counter=self.tec)
            self.tec = max(0, self.tec - 1)
            self.pending = None
        else:
            self.received += 1
            self.tell("received", message=self.parser.message, counter=self.rec)
            self.rec = 127 if self.rec > 127 else max(0, self.rec - 1)
        self.state, self.count, self.out = "intermission", 0, 1
        if not rx:
            self.tell("overload", why="last bit", role=self.role, mode=self.mode)
            self.overload()

    # ---- flags
    def blame(self, amount):
        if self.sender:
            self.tec += amount
        else:
            self.rec += amount

    def error(self, kind, exempt=False, level=0, arbitration=False):
        if self.state == "delimiter" and self.alone and self.sender and self.maybe("CAN-10"):
            kind = "ack"                            # the chip still thinks of the acknowledge
        self.kind, self.exempt = kind, exempt
        self.was = self.mode
        self.again = self.state == "delimiter" and self.count <= 2 and self.extra > 0
        self.first = not self.sender                # rule 2 is for a receiver after an error flag
        self.count, self.extra, self.flag_bits, self.longer, self.alone = 0, 0, [], 0, False
        self.tardy = False
        if self.was == "active":
            self.state, self.out = "flag", 0
        else:
            self.state, self.out = "passive_flag", 1
        if self.sender and kind == "bit" and level and not self.at and self.was == "active" and self.maybe("CAN-6"):
            self.state, self.out, self.was_free = "unsure", None, 0
            self.doubt = True
        self.skip = 0
        if self.sender and kind == "bit" and level and not self.at and self.was == "passive" and self.maybe("CAN-6"):
            self.skip = 1                                   # nobody sees that the flag begins late, but the delimiter is late too
        if not self.sender:
            self.blame(1)
        elif not exempt and not (kind == "ack" and self.was == "passive"):
            self.blame(8)
        self.late_blame = self.sender and kind == "ack" and self.was == "passive"
        self.off()

    def off(self):
        if self.tec > 255 and self.state != "off":
            self.tell("bus-off")
            self.state, self.out, self.skip = "off", 1, 0
            if self.maybe("CAN-5"):
                self.out, self.grace = None, 2

    def overload(self):
        self.was, self.first, self.late_blame = "overload", False, False
        self.state, self.count, self.extra, self.out, self.longer = "flag", 0, 0, 0, 0
        self.tardy = False
        if self.mode == "passive" and "passive overload" in self.known:
            self.out = None                         # any level

    def _flag(self, rx, tx):
        self.count += 1
        if self.count == 1 and not rx and not tx and self.was == "active" and self.kind == "crc" and self.maybe("CAN-13"):
            self.holes, self.out = 5, 1
            return
        if self.holes:                                  # bit 2 does not come. The other 5 follow if the bus is free there, or else only the last one
            self.holes = 0 if rx else self.holes - 1
            self.count, self.out = 1 if rx else 5, int(self.holes > 0)
            return
        if rx and not tx and "own flag" not in self.known:
            self.tell("bit error in flag", bit=self.count, role=self.role)
            self.blame(8)
        if rx and not tx and self.count < 6 and self.maybe("own flag"):
            self.count = 0                              # a bit error starts a flag of its own: 6 bits from here on
        if rx and not tx and self.count == 6:
            self.longer += 1                            # the flag goes on: one bit more in the chip
            if self.maybe("CAN-4"):
                if self.longer == 1 or self.maybe("CAN-4"):
                    self.tell("error", kind="form", name="delimiter", role=self.role, mode=self.mode, stuff=False, exempt=False, bit=0, eof=0, level=1)
                    return self.error("form")
            else:
                self.count = 5
        self.out = 0
        if self.count == 6:
            self.state, self.count, self.out = "after", 0, 1
            if self.longer and not self.maybe("CAN-4"):
                self.longer = 0

    def _unsure(self, rx, tx):
        """CAN-6 and CAN-9. Nobody knows what the chip makes of its own flag: it can have a hole, be longer, or come twice. From 11 free bits
        on all is clear again, or 18 when it is error passive: the 6 of a flag that nobody sees come first. Until then the one who calls gives
        us the counters of the chip."""
        self.count, self.out = self.count + 1 if rx else 0, None
        free, self.was_free = self.was_free, self.count
        if free >= 10 and not rx and not (self.mode == "passive" and free < 18 and tx and (self.doubt or self.errors > self.blamed) and self.maybe("CAN-6")):
            self.was_free, self.quiet = 0, max(free - 10, 0 if tx else 1)
            return self.begin(rx, not tx)
        if free >= 10 and not rx:
            self.doubt, self.blamed = False, self.errors    # again only if the chip has counted one more error, or this one would go on for ever
        if self.mode == "passive":                      # and the 8 bits that it leaves before its next frame, which begin 7 bits earlier after a flag that we saw
            if self.count >= 26:
                self.state, self.count, self.out, self.quiet, self.was_free = "idle", 3, None, self.count - 11, 0
        elif self.count >= 11:
            self.state, self.count, self.out, self.quiet, self.was_free = "intermission", 2, None, 0, 0
            self._intermission(rx, tx)

    def _passive_flag(self, rx, tx):
        b = self.flag_bits
        if self.skip:
            self.skip = 0
            return
        b.append(rx)
        if not rx and self.late_blame:
            self.late_blame = False
            self.blame(8)
            self.off()
            if self.state == "off":
                return
        ended = len(b) >= 6 and len(set(b[-6:])) == 1
        if len(b) == 6 and not ended and len(set(b[2:])) == 1:
            ended = self.maybe("passive flag")      # how many of the first two bits it misses depends on the rate
        need = 4 if self.again else 5                   # five also after other errors, at the highest rates
        if (self.again or self.fast) and not ended and len(b) >= need and len(set(b[-need:])) == 1:
            ended = self.maybe("CAN-7")
        if ended:
            self.tell("passive flag", others="silent" if all(b) else "dominant" if not any(b) else "mixed", size=max(6, min(len(b), 13)), role=self.role)
            self.state, self.count, self.out = "after", 0, 1
            self.alone, self.late_blame = self.late_blame, False

    def _after(self, rx, tx):
        """After the flag, until the bus is recessive. That bit is the first one of the delimiter."""
        if rx:
            self.tell("flag over", extra=self.extra, role=self.role, was=self.was)
            self.state, self.count, self.longer = "delimiter", 1 + self.longer, 0
            if self.fast > 800_000 and self.extra >= 8 and self.maybe("long delimiter"):
                self.count -= 2 if self.maybe("long delimiter") else 1
                self.tardy = True
            elif self.fast and self.mode == "passive" and not all(self.flag_bits) and self.maybe("CAN-3"):
                self.count -= 1
                self.tardy = True
            return
        if self.longer and self.maybe("CAN-4"):             # it has seen a recessive bit already, so this one is an error in its delimiter
            self.tell("error", kind="form", name="delimiter", role=self.role, mode=self.mode, stuff=False, exempt=False, bit=self.longer, eof=0, level=0)
            return self.error("form")
        self.extra += 1
        if self.extra == 1 and self.first:
            self.blame(8)
        if self.extra % 8 == 0:
            self.blame(8)
        self.off()

    def _delimiter(self, rx, tx):
        self.count += 1
        if self.count <= 1:                 # CAN-3: the delimiter of the chip has not begun, and it does not look at these bits
            if not rx and self.maybe("CAN-3"):      # or it has not seen the recessive bit at all, and still counts the bits after the flag
                self.state, self.count, self.tardy = "after", 0, False
                self._after(rx, tx)
            return
        if not rx:
            if self.count == 8:
                self.tell("overload", why="delimiter", role=self.role, mode=self.mode)
                return self.overload()
            self.tell("error", kind="form", name="delimiter", role=self.role, mode=self.mode, stuff=False, exempt=False, bit=self.count, eof=0,
                      level=0)
            return self.error("form")
        if self.count == 8:
            self.state, self.count, self.out = "intermission", 0, 1

