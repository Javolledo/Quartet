"""Sends the frames of a drawn protocol: one thread and one line unit.

The host prepares the frame: check, scrambling, stuffing and line code. What the chip gets are ticks, the shortest pieces of the signal, or the
plain bits for the codes with one pulse in each bit. The thread hands them to the line unit without a gap, and keeps the silence after a frame.
"""
from dataclasses import dataclass, field, replace
from math import ceil

from quartet import isa
from quartet.asm import assemble
from quartet.fabric import FabricError

import frame as wire
import clockwire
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
LOOP = 28                           # clocks of k_tail from one word to the next, and one instruction of patience
FAR = 32767
FEW_TICKS = 16
SOONEST, USUAL = 28, 44             # clocks of a follower around the wait before a frame: the end is seen, and the first word is in the unit
RELAXED_CYCLE = 100                 # the same, in a cycle of CLK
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
    if linecode.clocked(spec) and kind in clockwire.PULSES:
        return pulses(spec)[0]
    return {"rz": 1, "pdm": 3, "ppm4": 2}.get(kind) or (pwm_ticks(spec)[0] if kind == "pwm" else linecode.chips_of(spec))


def pulses(spec):
    found = clockwire.pulse_ticks(spec)
    if not found:
        raise NoFit("pulse", 20, FEW_TICKS, "the widths of the pulses need more than 16 steps")
    return found


def given_per_bit(spec):
    """Bits that the program hands over for each bit of the frame, at most."""
    kind = spec["line_code"]["kind"]
    return {"rz": 1, "pwm": 1, "pdm": 4, "ppm4": 2}.get(kind, linecode.chips_of(spec))


def pieces(spec, payload, release=False):
    """[(bits, raw)]: first what the eFPGA turns into the signal, then ticks of the line itself.
    release: the wire is free after the frame, so its last tick takes it to the idle level."""
    kind, bits = spec["line_code"]["kind"], wire.frame_bits(spec, payload)
    illegal, high = spec["frame"]["length_mode"] == "illegal_symbol", 1 - spec["wires"]["idle"]
    if linecode.clocked(spec) and kind in clockwire.PULSES:
        return [(bits, 0)] + [([1], 1)] * illegal       # a pulse as long as a bit
    if kind == "rz":
        return [(bits + [1] * linecode.marks_end(spec), 0)] + [([1] + [0] * release, 1)] * illegal
    if kind == "pwm":
        return [(bits, 0)] + [([1] * round(1.25 * pwm_ticks(spec)[0]) + [0] * release, 1)] * illegal
    ticks, size = [], ticks_per_bit(spec)
    for symbol in wire.symbols(spec, bits):
        for length, level in symbol:
            ticks += [int(level == high)] * round(length * size)
    return [(ticks + [0] * release, 0)]


def shortest_word(spec, hz):
    """Clocks of the shortest word that another one follows: see words_of(). The program has to bring the next one meanwhile."""
    raw = pieces(spec, bytes(spec["frame"]["fixed_length"] or 1))[1:]
    tick = hz / spec["rate_bps"] / ticks_per_bit(spec)
    bit = tick * max(ticks_per_bit(spec) // given_per_bit(spec), 1)
    half = (WORD // 2 + (not raw)) * bit
    return min([half] + [WORD * tick for ticks, _ in raw if len(ticks) > WORD])


def words_in_time(spec, hz):
    """Raises NoFit if the program is too slow for that."""
    word = round(shortest_word(spec, hz), 1)
    if word < LOOP:
        raise NoFit("rate", LOOP, word, f"the shortest word of a frame lasts {word:g} clocks, and the program needs {LOOP} to bring the next one")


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


def slot(spec, payload, hz, period, size, gap=None, release=False):
    """The words of a slot. period: clocks of a tick. gap: bits of silence after the frame."""
    whole, tail = words_of(spec, payload, release)
    quiet = wire.min_gap_bits(spec) if gap is None else gap
    if clockwire.follows_clock(spec):               # the program sees the end. If the device begins each cycle, it also keeps the silence
        pause = ceil(_rest(spec, hz)) + 1
    else:
        pause = ceil(_last_ticks(spec, tail) * period + quiet * hz / spec["rate_bps"]) + 8
    times = max(ceil(pause / FAR), 1)
    out = [len(whole), len(tail), ceil(pause / times), times, *whole] + [word for pair in tail for word in pair]
    if len(out) > size:
        raise ValueError(f"the frame needs {len(out)} words and there are {size}")
    return out


def _rest(spec, hz):
    """Clocks from the end that the program sees, on the clock of the device, until it may give the next frame. 0: at once."""
    bit, cycle = hz / spec["rate_bps"], clockwire.cycle_bits(spec) * hz / spec["rate_bps"]
    if clockwire.shows_start(spec):                 # the chip begins
        return cycle / 2 + wire.gap_bits(spec) * bit
    quiet = wire.quiet_cycles(spec)
    if not quiet:
        return 0
    # the device begins. After its last sample of the silence, and before it asks for the next frame
    seen = 0 if clockwire.has_shape(spec) else cycle * (0.5 if clockwire.rising(spec) else 0.5 - clockwire.FOLLOW_HOLD)
    first, last = (quiet - 0.5) * cycle + 6, wire.gap_bits(spec) * bit
    return max(first + seen - SOONEST, (first + last) / 2 + seen - USUAL, 1)


def _last_ticks(spec, tail):
    """Ticks that the last word lasts."""
    bits, kind = (tail[-1][0] & 15) + 1, spec["line_code"]["kind"]
    if linecode.clocked(spec):
        return bits * (pulses(spec)[0] if kind in clockwire.PULSES else 1)
    return bits * (1 if tail[-1][0] & RAW or kind != "pwm" else pwm_ticks(spec)[0])


def slot_words(spec, longest=LONGEST):
    """Most words of a slot, for payloads of up to so many bytes."""
    frame, n = spec["frame"], spec["stuffing"]["n"]
    check = {"none": 0, "parity": 1}.get(spec["check"]["kind"], spec["check"].get("width", 0))
    body = 8 * ((frame["fixed_length"] or longest) + (frame["length_mode"] == "in_frame")) + check
    body += body // {"none": 1 << 30, "ones": n, "equal": max(n - 1, 1)}[spec["stuffing"]["mode"]]
    bits = len(frame["preamble_bits"] + frame["start_bits"]) + body + 4
    return ceil(bits * given_per_bit(spec) / WORD) + FIRST + 8


# ---------------------------------------------------------------- what runs in the chip
def turns(spec, answers=False):
    """What timing.uneven() may do for a unit that sends with drive(): see clockwire.turns()."""
    if clockwire.makes_clock(spec):
        return clockwire.turns(spec, answers)
    return (pwm_ticks(spec)[0],) if spec["line_code"]["kind"] == "pwm" else range(2, FEW_TICKS + 1), "load"


def drive(spec, d, shape=None, answers=False, pattern=()):
    """Adds the sending to a design. line[0]: 1 while the wire is not at its idle level. line[1]: 1 while a frame leaves, or CLK if the chip
    makes it. tag[0]: the bits are ticks of the line. shape: see clockwire.follow_shape(). answers: the other unit receives. pattern: see
    timing.period(). Then TXSYNC has to be 1."""
    if clockwire.makes_clock(spec):
        return clockwire.own_clock(spec, d, answers, pattern=pattern)
    if clockwire.follows_clock(spec):
        return clockwire.follow(spec, d, shape, 3 if answers else 1)
    kind = spec["line_code"]["kind"]
    if answers:                                     # only then the pin of data is free at other times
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
        d.assigns["line[0]"] = "going & pulse"
        if answers:
            d.assigns["line[1]"] = "going"
    else:
        d.assigns["line[0]"] = "tx_act & tx_bit"
    d.stretch(pattern, "tx_act")


def fabric(spec, shape=None, pattern=()):
    d = linecode.Design()
    drive(spec, d, shape, pattern=pattern)
    return d.text("Sends")


SILENCE = """\
        ld r0, [r4+{PAUSE}]     ; {text}
        sync r0
        ld r7, [r4+{TIMES}]
pause:  waitt r0
        djnz r7, pause
"""
OVER = """\
over:   ld r0, LU.STAT          ; the device gives the clock, so nobody knows when the last word ends
        andi r0, 3
        bnz over
"""


def silence(text):
    return SILENCE.format(PAUSE=PAUSE, TIMES=TIMES, text=text)


def ring_program(slots, size, first, frame):
    """A program that waits for the frames of the host. first: what it does once. frame: what it does for each one, with its slot in r4. r5 and r6
    are the ends of the ring, and the other registers are free."""
    return f""".equ HEAD, {HEAD}
.equ SENT, {SENT}
.equ SLOT, {size}
.equ WHOLE, {MORE | WORD - 1}
{first}\
start:  ldi r4, {RING}
        own r4, r4
        mov r5, r4
        li r6, {size * slots}
        add r6, r5
next:   ld r0, [HEAD]
        ld r1, [SENT]
        cmp r0, r1
        bz next
{frame}\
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


def program(slots, size, before="", after=""):
    """before: what the thread does when the next frame is ready to leave. after: what it does when the last word of a frame is in the unit."""
    return ring_program(slots, size, "", f"""\
        li r0, WHOLE
        st r0, LU.TXC
        mov r1, r4              ; the next word of the slot
        addi r1, {FIRST}
        ld r3, [r4+{TAIL}]
        ld r2, [r4+{FULL}]
{before}\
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
{after}""")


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
    ctrl: int = TXEN | FABEN
    pattern: tuple = ()             # see timing.period()
    units: list = field(default_factory=list)
    cluster: int = 0
    thread: int = 0

    @property
    def ring(self):
        return isa.data_address(self.thread) + RING

    @property
    def before(self):
        """Clocks that the program may need before a frame, besides the silence."""
        return 0

    @property
    def period(self):
        return timing.period(self.div, self.pattern)

    def words(self, payload, gap=None):
        """A slot of the ring for this payload. gap: bits of silence after it."""
        return slot(self.spec, payload, self.hz, self.period, self.size, gap)


def sender(spec):
    """Sender, or NoFit with the limit."""
    if clockwire.follows_clock(spec):
        return _follower(spec)
    from receive import compiled
    error = NoFit("clock, send", 0, 0, "no clock of the chip makes this rate")
    for clock in timing.send_clocks(spec, ticks_per_bit(spec), turns(spec)[0]):
        try:
            found = build(spec, clock)
            # with longer periods the thread only waits more, so the rehearsal takes a slower clock of the chip
            div = min(found.div, RELAXED)
            slow = round(timing.period(div, found.pattern) * spec["rate_bps"] * ticks_per_bit(spec))
            trial = found if div == found.div else build(spec, (slow, div, found.pattern))
            rehearse.sending(spec, trial, trial.words)
            too_big(compiled, found.units[0])
            return found
        except NoFit as reason:
            error = reason
    raise error


def too_big(compiled, text):
    """Raises NoFit if the eFPGA does not take this Verilog."""
    try:
        compiled(text)
    except FabricError as error:
        raise NoFit("eFPGA", 17, 16, f"the eFPGA is too small: {error}") from None


def _follower(spec):
    from receive import clear_end
    clear_end(spec)
    in_time(spec, timing.FASTEST)
    found = build(spec, (timing.FASTEST, None, ()))
    cycle = clockwire.cycle_bits(spec) / spec["rate_bps"]
    slow = min(timing.FASTEST, round(RELAXED_CYCLE / cycle))
    for hz in {timing.FASTEST if cycle * timing.FASTEST < 2 * RELAXED_CYCLE else slow, slow}:
        _asked(spec, hz)
    return found


def _asked(spec, hz):
    """Rehearses a sender that follows a clock. Raises NoFit, with the shortest silence that the program can do."""
    def problem(gap):
        slower = spec | {"frame": spec["frame"] | {"min_gap_bits": gap}}
        trial = build(slower, (hz, None, ()))
        try:
            rehearse.following(slower, trial, trial.words)
        except NoFit as error:
            return error
    gap = wire.min_gap_bits(spec)
    error = problem(gap)
    if error:
        longer = rehearse.smallest([g for g in rehearse.GAPS if g > gap] or [gap], lambda g: not problem(g))
        raise error if not longer else NoFit("gap", longer, gap, f"the next frame is ready {longer} bits after the last one, and the device may "
                                             f"ask for it after {gap:.3g}")


def in_time(spec, hz):
    """Raises NoFit if data changes too late after an edge of CLK."""
    if clockwire.has_shape(spec):
        return _pulses_in_time(spec, hz)
    setup = spec["wires"].get("setup_ns", clockwire.SETUP * 1e9 / spec["rate_bps"] * clockwire.cycle_bits(spec))
    bits, clock = clockwire.cycle_bits(spec), spec["clock"]
    need = clockwire.REACTION * 1e9 / hz + setup
    half = lambda rate: bits * 5e8 / rate / (1 + clock["ppm"] * 1e-6) - 2 * clock["jitter_ns"]
    if clockwire.spare(spec, hz) < 0 and not clockwire.steps(spec, hz):
        per_bit = setup * spec["rate_bps"]          # the setup time is a part of the bit
        rate = round((bits * 5e8 / (1 + clock["ppm"] * 1e-6) - per_bit) / (need - setup + 2 * clock["jitter_ns"]))
        raise NoFit("rate", spec["rate_bps"], rate, f"data has to be ready {setup:.0f} ns before the edge that takes it and changes up to "
                    f"{need - setup:.0f} ns after the other edge, of {half(spec['rate_bps']):.0f} ns between them: it keeps about {rate} bit/s")


def _pulses_in_time(spec, hz):
    late, shake, drift = (clockwire.REACTION + 2) * 1e9 / hz, 2 * spec["clock"]["jitter_ns"], 1 + spec["clock"]["ppm"] * 1e-6
    room = clockwire.pulse_room(spec) / drift
    if clockwire.spare(spec, hz) < 0:
        rate = round(spec["rate_bps"] * room / (late + shake))      # the room is a part of the bit
        raise NoFit("rate", spec["rate_bps"], rate, f"a pulse comes up to {late:.0f} ns after its edge of CLK, which moves {shake:.0f} ns, and "
                    f"{room:.0f} ns too late it is in the place of another one: it keeps about {rate} bit/s")


def build(spec, clock):
    """clock: (hz, DIV, pattern). With the clock of the device only hz counts."""
    hz, div, pattern = clock
    shape, ctrl, follows = None, TXEN | FABEN, clockwire.follows_clock(spec)
    if follows:
        shape = clockwire.follow_shape(spec, hz) if clockwire.has_shape(spec) else None
        if clockwire.has_shape(spec) and not shape:
            raise clockwire.no_shape(spec, hz)
        div, mid, more = clockwire.follow_timer(spec, hz, shape)
        ctrl |= more
    size = slot_words(spec)
    slots = min(SPACE // size, 16)
    if not slots:
        raise NoFit("memory", size, SPACE, f"a frame needs {size} words of data")
    words_in_time(spec, hz)
    if not follows:
        ctrl |= clockwire.TXSYNC if pattern else 0
        mid = div // 2 if linecode.clocked(spec) else round(div * spec["line_code"].get("duty_pct", 50) / 100)
    if follows:                     # the next frame is ready as soon as the wire is free, because the device may ask for it at once
        order = dict(before=OVER + (silence("the silence after the last frame") if _rest(spec, hz) else ""))
    else:
        order = dict(after=silence("the last word, and the silence after the frame"))
    code = assemble(program(slots, size, **order), "send.s")
    return Sender(spec, code, hz, div, mid, size, slots, ctrl, pattern, [fabric(spec, shape, pattern)])


def add(board, spec, *, cluster=0, thread=0, unit=0, group=0, pins=("uio0", "uio1"), found=None):
    """Puts a sender of the protocol on a thread and the line unit of its half. pins: (data, second wire). Raises NoFit."""
    from receive import compiled
    if thread != 2 * unit:
        raise ValueError("the thread has to be the first one of the half of the line unit")
    found = found or sender(spec)
    s = replace(found, thread=thread, cluster=cluster)
    board.thread(thread, s.program, data={HEAD: 0, SENT: 0}, group=group, cluster=cluster)
    board.memory(s.ring + isa.PAGE_WORDS - RING, size=isa.PAGE_WORDS, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, cfg=compiled(s.units[0]), ctrl=s.ctrl, div=timing.register(s.div), mid=s.mid,
                    psel=NO_PIN * 0x1101 | isa.READ_PINS.index(pins[1]) << 4 if clockwire.follows_clock(spec) else NO_PIN * 0x1111)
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
    if kind == "clk_chip":
        board.pin(pins[1], enable="always", idle=0, **where | dict(line=(unit, 1)))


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
        self.link.write(s.cluster, s.ring + self.head % s.slots * s.size, s.words(bytes(payload), self.gap))
        self.head = self.head + 1 & 0xFFFF
        self.link.write(s.cluster, self.page + HEAD, self.head)

    def flush(self):
        """Returns when the last frame has left."""
        self._until(lambda: self._sent() == self.head)
        if clockwire.follows_clock(self.s.spec):
            status = isa.lu_address(self.s.thread // 2, "STAT")
            self._until(lambda: not self.link.read_word(self.s.cluster, status) & 3)

    def _until(self, done):
        high = isa.sys_address("TIMEH")
        start = self.link.read_word(self.s.cluster, high)
        while not done():
            if (self.link.read_word(self.s.cluster, high) - start) & 0xFFFF > self.patience:
                raise TimeoutError("the sender does not move: is the thread running?")

    def late(self):
        """The thread did not bring a word in time."""
        return bool(self.link.read_word(self.s.cluster, isa.sys_address("ERR2")) >> 4 + self.s.thread // 2 & 1)
