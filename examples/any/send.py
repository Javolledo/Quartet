"""Sends the frames of a drawn protocol: one thread and one line unit.

The host prepares the frame: check, scrambling, stuffing and line code. What the chip gets are ticks, the shortest pieces of the signal, or the
plain bits for the codes with one pulse in each bit. The thread hands them to the line unit without a gap, and keeps the silence after a frame.
"""
from dataclasses import dataclass, field
from math import ceil

from quartet import isa
from quartet.asm import assemble

import frame as wire
import linecode
import rehearse
import timing
from timing import NoFit

HEAD, SENT, RING = 0, 1, 8          # words of the page
FULL, TAIL, PAUSE, TIMES, FIRST = range(5)      # words of a slot
SPACE = 512 - RING                  # words for the slots: two pages
LONGEST = 64
WORD = 16
TXEN, FABEN = 1, 0x80
MORE, RAW = 1 << 10, 1 << 4         # TXC: a word follows without a gap. Tag 0: ticks of the line itself, and not bits
NO_PIN = 15
FAR = 32767
FEW_TICKS = 16
RELAXED = 25                        # clocks in a tick, for the rehearsal of slow protocols
EDGE_ERROR = 0.025                  # of a bit: a pulse may be this much longer or shorter than the description says


# ---------------------------------------------------------------- what the host prepares
def pwm_ticks(spec):
    """(ticks in a bit, ends of the pulses of a 0 and of a 1)."""
    widths = [spec["line_code"]["w0_pct"] / 100, spec["line_code"]["w1_pct"] / 100]
    for ticks in range(4, FEW_TICKS + 1, 1):
        if all(abs(w * ticks - round(w * ticks)) / ticks <= EDGE_ERROR for w in widths):
            return ticks, tuple(round(w * ticks) for w in widths)
    raise NoFit("pulse", 20, FEW_TICKS, "the widths of the pulses need more than 16 steps")


def ticks_per_bit(spec):
    """Periods of the line unit in each bit."""
    kind = spec["line_code"]["kind"]
    return {"rz": 1, "pdm": 3, "ppm4": 2}.get(kind) or (pwm_ticks(spec)[0] if kind == "pwm" else linecode.chips_of(spec))


def pieces(spec, payload, release=False):
    """[(bits, raw)]: first what the eFPGA turns into the signal, then ticks of the line itself.
    release: the wire is free after the frame, so its last tick takes it to the idle level."""
    kind, bits = spec["line_code"]["kind"], wire.frame_bits(spec, payload)
    illegal, high = spec["frame"]["length_mode"] == "illegal_symbol", 1 - spec["wires"]["idle"]
    if kind == "rz":
        return [(bits + [1] * linecode.ends_by_silence(spec), 0)] + [([1] + [0] * release, 1)] * illegal
    if kind == "pwm":
        return [(bits, 0)] + [([1] * round(1.25 * pwm_ticks(spec)[0]) + [0] * release, 1)] * illegal
    ticks, size = [], ticks_per_bit(spec)
    for symbol in wire.symbols(spec, bits):
        for length, level in symbol:
            ticks += [int(level == high)] * round(length * size)
    return [(ticks + [0] * release, 0)]


def words_of(spec, payload, release=False):
    """(whole words, [(TXC, word)] of the rest). No short word before the last one: the thread needs the time to bring the next."""
    parts = pieces(spec, payload, release)
    bits, _ = parts[0]
    whole = max((len(bits) - 1) // WORD - 1, 0)
    tail, rest = [], bits[whole * WORD:]
    sizes = [ceil(len(rest) / 2), len(rest) // 2] if len(rest) > WORD else [len(rest)]
    for size in sizes:
        tail.append((0, rest[:size]))
        rest = rest[size:]
    for more, raw in parts[1:]:
        while more:
            tail.append((RAW * raw, more[:WORD]))
            more = more[WORD:]
    value = lambda chunk: sum(bit << i for i, bit in enumerate(chunk))
    last = len(tail) - 1
    return ([value(bits[i * WORD:(i + 1) * WORD]) for i in range(whole)],
            [(tag | len(chunk) - 1 | (MORE if i < last else 0), value(chunk)) for i, (tag, chunk) in enumerate(tail)])


def slot(spec, payload, hz, div, size, gap=None, release=False):
    """The words of a slot. gap: bits of silence after the frame."""
    whole, tail = words_of(spec, payload, release)
    bits = (tail[-1][0] & 15) + 1
    ticks = 1 if tail[-1][0] & RAW or spec["line_code"]["kind"] != "pwm" else pwm_ticks(spec)[0]
    silence = wire.min_gap_bits(spec) if gap is None else gap
    pause = ceil(bits * ticks * div + silence * hz / spec["rate_bps"]) + 8
    times = ceil(pause / FAR)
    out = [len(whole), len(tail), ceil(pause / times), times, *whole] + [word for pair in tail for word in pair]
    if len(out) > size:
        raise ValueError(f"the frame needs {len(out)} words and there are {size}")
    return out


def slot_words(spec, longest=LONGEST):
    """Most words of a slot, for payloads of up to so many bytes."""
    frame, n = spec["frame"], spec["stuffing"]["n"]
    check = {"none": 0, "parity": 1}.get(spec["check"]["kind"], spec["check"].get("width", 0))
    body = 8 * ((frame["fixed_length"] or longest) + (frame["length_mode"] == "in_frame")) + check
    body += body // {"none": 1 << 30, "ones": n, "equal": max(n - 1, 1)}[spec["stuffing"]["mode"]]
    bits = len(frame["preamble_bits"] + frame["start_bits"]) + body + 4
    kind = spec["line_code"]["kind"]
    return ceil(bits * {"pwm": 1, "pdm": 4}.get(kind, ticks_per_bit(spec)) / WORD) + FIRST + 8


# ---------------------------------------------------------------- what runs in the chip
def drive(spec, d):
    """Adds the sending to a design. line[0]: 1 while the wire is not at its idle level. line[1]: 1 while a frame leaves.
    tag[0]: the bits are ticks of the line."""
    kind = spec["line_code"]["kind"]
    d.assigns["line[1]"] = "tx_act"
    if kind == "rz":
        d.assigns["line[0]"] = "tx_act & tx_bit & (tx_half | tag[0])"
    elif kind == "pwm":
        if d.counter:
            raise NoFit("eFPGA", 2, 1, "the stuffing and the pulses to send both need the counter of an eFPGA")
        ticks, places = pwm_ticks(spec)
        d.counter = ("tx_end & tx_act", "~tx_act | tag[0]", ticks - 1, "tick")
        d.assigns["tx_stall"] = "~tick_end & ~tag[0]"
        d.regs["pulse"] = (1, f"pulse <= (tx_bit ? tick_q < {places[1]} : tick_q < {places[0]} & ~tag[0]);")
        d.regs["going"] = (1, "going <= tx_act;")
        d.assigns["line[0]"], d.assigns["line[1]"] = "going & pulse", "going"
    else:
        d.assigns["line[0]"] = "tx_act & tx_bit"


def fabric(spec):
    d = linecode.Design()
    drive(spec, d)
    return d.text("Sends")


def program(slots, size):
    return f""".equ HEAD, {HEAD}
.equ SENT, {SENT}
.equ SLOT, {size}
.equ WHOLE, {MORE | WORD - 1}
; r4: slot, r5: address of the first slot, r1: next word of it
start:  ldi r4, {RING}
        own r4, r4
        mov r5, r4
        li r6, {size * slots}
        add r6, r5
next:   ld r0, [HEAD]
        ld r1, [SENT]
        cmp r0, r1
        bz next
        li r0, WHOLE
        st r0, LU.TXC
        mov r1, r4
        addi r1, {FIRST}
        ld r3, [r4+{TAIL}]
        ld r2, [r4+{FULL}]
        cmpi r2, 0
        bz k_tail
k_send: ld r0, [r1]
        st r0, LU.TXD
        addi r1, 1
        waite LU.TXE
        djnz r2, k_send
k_tail: ld r0, [r1]
        st r0, LU.TXC
        ld r0, [r1+1]
        st r0, LU.TXD
        addi r1, 2
        waite LU.TXE
        djnz r3, k_tail
        ld r0, [r4+{PAUSE}]     ; the last word, and the silence after the frame
        sync r0
        ld r2, [r4+{TIMES}]
pause:  waitt r0
        djnz r2, pause
        ld r0, [SENT]
        addi r0, 1
        st r0, [SENT]
        notify 1
        li r0, SLOT
        add r4, r0
        cmp r4, r6
        bnz next
        mov r4, r5
        jmp next
"""


@dataclass
class Sender:
    """What add() decided, and what the host needs to send."""
    spec: dict
    program: object
    hz: int
    div: int
    mid: int
    size: int                       # words of a slot
    slots: int
    units: list = field(default_factory=list)
    cluster: int = 0
    thread: int = 0

    @property
    def ring(self):
        return isa.data_address(self.thread) + RING


def sender(spec):
    """Sender, or NoFit with the limit."""
    if linecode.clocked(spec):
        raise NoFit("not written", 0, 0, "a clock wire: not written yet")
    clock = timing.send_clock(spec, ticks_per_bit(spec))
    if not clock:
        raise NoFit("clock, send", 0, 0, "no clock of the chip makes this rate")
    found = build(spec, clock)
    # with longer periods the thread only waits more, so the rehearsal takes a slower clock of the chip
    div = min(found.div, RELAXED)
    trial = found if div == found.div else build(spec, (div * spec["rate_bps"] * ticks_per_bit(spec), div, True))
    rehearse.sending(spec, trial, lambda payload: slot(spec, payload, trial.hz, div, trial.size))
    return found


def build(spec, clock, thread=0, cluster=0):
    hz, div, _ = clock
    size = slot_words(spec)
    slots = min(SPACE // size, 16)
    if not slots:
        raise NoFit("memory", size, SPACE, f"a frame needs {size} words of data")
    if WORD * div < 28:             # k_send, and one instruction of patience
        raise NoFit("rate", 28, WORD * div, f"a word lasts {WORD * div} clocks and the loop needs 28")
    mid = round(div * spec["line_code"].get("duty_pct", 50) / 100)
    return Sender(spec, assemble(program(slots, size), "send.s"), hz, div, mid, size, slots, [fabric(spec)], cluster, thread)


def add(board, spec, *, cluster=0, thread=0, unit=0, group=0, pins=("uio0", "uio1"), found=None):
    """Puts a sender of the protocol on a thread and the line unit of its half. pins: (data, second wire). Raises NoFit."""
    from receive import compiled
    if thread != 2 * unit:
        raise ValueError("the thread has to be the first one of the half of the line unit")
    found = found or sender(spec)
    s = build(spec, (found.hz, found.div, None), thread, cluster)
    board.thread(thread, s.program, data={HEAD: 0, SENT: 0}, group=group, cluster=cluster)
    board.memory(s.ring + isa.PAGE_WORDS - RING, size=isa.PAGE_WORDS, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, cfg=compiled(s.units[0]), ctrl=TXEN | FABEN, div=timing.register(s.div), mid=s.mid,
                    psel=NO_PIN * 0x1111)
    outputs(board, spec, pins, unit, group, cluster, "always")
    return s


def outputs(board, spec, pins, unit, group, cluster, enable):
    """The pins of a unit that sends with drive()."""
    kind, idle, where = spec["wires"]["kind"], spec["wires"]["idle"], dict(line=(unit, 0), group=group, cluster=cluster)
    rest = lambda level: level if enable == "always" else "z"
    if kind == "open_drain":
        board.pin(pins[0], enable="opendrain", invert=True, idle="z", **where)
        return
    board.pin(pins[0], enable=enable, idle=rest(idle), invert=bool(idle), **where)
    if kind == "diff":
        board.pin(pins[1], enable=enable, idle=rest(1 - idle), invert=not idle, **where)


class Port:
    """The host side."""

    def __init__(self, link, sender, gap=None, patience=1000):
        """gap: bits of silence after each frame, if the shortest one of the description is not enough."""
        self.gap, self.link, self.s, self.page, self.patience = gap, link, sender, isa.data_address(sender.thread), patience
        self.head = link.read_word(sender.cluster, self.page + HEAD)

    def _sent(self):
        return self.link.read_word(self.s.cluster, self.page + SENT)

    def send(self, payload):
        """Returns when the frame is in the chip."""
        s = self.s
        self._until(lambda: (self.head - self._sent()) & 0xFFFF < s.slots)
        self.link.write(s.cluster, s.ring + self.head % s.slots * s.size, slot(s.spec, bytes(payload), s.hz, s.div, s.size, self.gap))
        self.head = self.head + 1 & 0xFFFF
        self.link.write(s.cluster, self.page + HEAD, self.head)

    def flush(self):
        """Returns when the last frame has left."""
        self._until(lambda: self._sent() == self.head)

    def _until(self, done):
        high = isa.sys_address("TIMEH")
        start = self.link.read_word(self.s.cluster, high)
        while not done():
            if (self.link.read_word(self.s.cluster, high) - start) & 0xFFFF > self.patience:
                raise TimeoutError("the sender does not move: is the thread running?")

    def late(self):
        """The thread did not bring a word in time."""
        return bool(self.link.read_word(self.s.cluster, isa.sys_address("ERR2")) >> 4 + self.s.thread // 2 & 1)
