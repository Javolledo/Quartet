"""Receives a command and answers it without the host: one thread, and the two line units of a cluster.

The first unit receives as in receive.py. If the check is right, the program takes the block that the two low bits of the first byte choose, and
the second unit sends it as in send.py. The host prepares the four blocks. Its ring also gets every command, but nobody waits for the host.
"""
from dataclasses import dataclass, field
import random

from quartet import isa

import frame as wire
import linecode
import receive
import rehearse
import send
import timing
from timing import NoFit

BLOCKS = 8                          # words of the page: where each of the four answers begins
ROOM = 2 * isa.PAGE_WORDS           # words for the four answers: the pages of the other two threads
MARGIN = 0.15                       # bits that an answer comes after the shortest silence
AFTER_BAD = 2                       # bits until the receiver looks again, after a frame that it does not answer
REACTION = 36                       # clocks of the program around the wait before an answer


def reply(s):
    """What follows a good check. r5: the block, r1: next word of it. r0 and r3: the time until the wire is free again."""
    # the first bits of the byte may be at the top. order() turns the numbers of the blocks
    turn = "        shl r0, r0\n        shl r0, r0\n        swap r0, r0\n" if s.turned else ""
    return f"""\
good:   ld r0, [r4+1]
{turn}        andi r0, 3
        addi r0, {BLOCKS}
        own r0, r0
        ld r5, [r0]
        li r0, {send.MORE | send.WORD - 1}
        st r0, LUX.TXC
        ldi r0, {send.TXEN | send.FABEN}
        st r0, LUX.CTRL
        mov r1, r5
        addi r1, {send.FIRST}
        ld r3, [r5+{send.TAIL}]
        ld r2, [r5+{send.FULL}]
        ldi r0, 0
        waitt r0                ; the shortest silence before an answer
        cmpi r2, 0
        bz k_tail
k_send: ld r0, [r1]
        st r0, LUX.TXD
        addi r1, 1
        waite LUX.TXE
        djnz r2, k_send
k_tail: ld r0, [r1]
        st r0, LUX.TXC
        ld r0, [r1+1]
        st r0, LUX.TXD
        addi r1, 2
        waite LUX.TXE
        djnz r3, k_tail
        ld r0, [r5+{send.PAUSE}]
        sync r0
        ld r3, [r5+{send.TIMES}]
        li r2, 0x8000
        jmp rest
bad:    li r0, {round(AFTER_BAD * s.bit)}
        sync r0
        ldi r3, 1
        ldi r2, 0
rest:   waitt r0
        djnz r3, rest
        ldi r5, 0
        st r5, LUX.CTRL
""".splitlines() + s.on + f"""\
        teste {s.stale}
        ld r0, [r4]             ; the host gets the command while the header of the next one passes
        or r0, r2
        st r0, [r4]
        ld r0, [HEAD]
        ld r2, [TAIL]
        sub r2, r0
        addi r2, {receive.SLOTS - 1}
        bz full
        addi r0, 1
        st r0, [HEAD]
        notify 1
        addi r4, SLOT
        li r0, RING_END
        cmp r4, r0
        bnz frame
        li r4, RING
        jmp frame
full:   ld r0, [LOST]
        addi r0, 1
        st r0, [LOST]
        jmp frame""".splitlines()


@dataclass
class Answerer:
    """What add() decided, and what the host needs."""
    spec: dict
    receiver: object
    units: list                     # Verilog of both
    div: int                        # of the second unit
    mid: int
    ticks: int                      # periods of the second unit in a bit
    answers: list = field(default_factory=list)
    words: list = field(default_factory=list)       # configuration of both eFPGA
    blocks: int = 0                 # address of the answers

    @property
    def hz(self):
        return self.receiver.hz

    @property
    def page(self):
        """Data memory of the thread and of the answers, for the rehearsal."""
        return self.receiver.data | {self.blocks + i: word for i, word in enumerate(self.memory()[1])}

    def memory(self):
        """(address of each answer, words of all of them)."""
        starts, words = [], []
        for payload in self.answers:
            block = send.slot(self.spec, payload, self.hz, self.div, ROOM, 0, release=True)
            starts.append(self.blocks + len(words))
            words += block
        if len(words) > ROOM:
            raise NoFit("memory", len(words), ROOM, f"the four answers need {len(words)} words and there are {ROOM}")
        return starts, words


def longest(spec):
    """Most bytes that all four answers can have."""
    fixed = spec["frame"]["fixed_length"]
    found = max((n for n in range(1, send.LONGEST + 1) if 4 * send.slot_words(spec, n) <= ROOM), default=0)
    if not found or fixed and not 4 * send.slot_words(spec) <= ROOM:
        raise NoFit("memory", 4 * send.slot_words(spec), ROOM, f"four answers need {4 * send.slot_words(spec)} words and there are {ROOM}")
    return fixed or found


def order(turned):
    """The answer in each place of the table: the program may see the two bits the other way round."""
    return (0, 2, 1, 3) if turned else (0, 1, 2, 3)


def build(spec, way, units, clock, answers, turn, thread=0, cluster=0, pin="uio0"):
    """clock: (hz, div, mid) of the receiver and div of the sender. turn: clocks from the last word of a command to the answer."""
    r = receive.build(spec, way, units, clock[:3], thread, cluster, pin, reply, turn)
    both = list(units) if len(units) > 1 else [units[0], send.fabric(spec)]
    mid = round(clock[3] * spec["line_code"].get("duty_pct", 50) / 100)
    a = Answerer(spec, r, both, clock[3], mid, send.ticks_per_bit(spec), [bytes(p) for p in answers],
                 blocks=isa.data_address((thread ^ 2) & 2))
    starts, _ = a.memory()
    r.data |= {BLOCKS + place: starts[number] for place, number in enumerate(order(r.turned))}
    return a


def clocks(spec, most=timing.FASTEST):
    """(hz, div, mid, div to send): clocks of the chip that receive and send this rate, the fastest first."""
    run, ticks = timing.longest_run(spec), send.ticks_per_bit(spec)
    rate, error = spec["rate_bps"] * ticks, spec["clock"]["ppm"] * 1e-6
    div = round(most / rate)
    if most == timing.FASTEST and 1 <= div <= timing.DIV_MOST and abs(most / div / rate - 1) <= error:
        window = timing.receive_window(spec, most, run)
        if window:
            yield most, *window, div
    for div in range(min(most // rate, timing.DIV_MOST), 0, -1):
        if div * rate < timing.SLOWEST:
            return
        window = timing.receive_window(spec, div * rate, run)
        if window:
            yield div * rate, *window, div


def slower(spec, clock):
    """Clocks for the rehearsal, the real one at the end. If a bit is long, two slower ones come before, with more commands. The program is
    made again for each."""
    if clock[0] / spec["rate_bps"] <= 2 * rehearse.BUSY:
        return [clock]
    ticks, run = send.ticks_per_bit(spec), timing.longest_run(spec)
    chips, found = max(linecode.chips_of(spec), ticks / 2), []
    for wanted in (rehearse.BUSY, rehearse.RELAXED * chips):
        for more in (1, 1.3, 1.6, 2, 3, 5):
            div = round(wanted * more / ticks)
            hz = div * ticks * spec["rate_bps"]
            window = div and hz < clock[0] and timing.receive_window(spec, hz, run)
            if window:
                found.append((hz, *window, div))
                break
    return found + [clock]


def limits(spec, silence):
    """(least, most) bits of silence between a command and its answer."""
    most = spec["conversation"]["response_max_ns"] * spec["rate_bps"] * 1e-9
    return min(max(silence or 0, wire.min_gap_bits(spec)), most - 0.4), most


def rehearsed(spec, make, clock, silence, gap):
    """The clocks of the wait before an answer, after the rehearsal of make(spec, clock, answers, turn). gap: bits of silence between an answer
    and the next command. Raises NoFit."""
    trials, extremes, turn = slower(spec, clock), [], None
    for number, trial in enumerate(trials):
        short = rehearse.shortened(spec, 2 if len(trials) > 1 else 4)
        rng = random.Random(spec["rate_bps"])
        if number == 0:
            commands = rehearse.payloads(short, rng, False) + rehearse.endings(short, rng)
        else:                                       # how soon the end shows depends on the last bits: the soonest and the latest of before
            commands = extremes + ([] if trial is clock else rehearse.payloads(short, rng, True))
        try:
            turn, extremes = one_clock(short, make, trial, silence, gap, commands, number == 0)
        except NoFit as error:
            # with a slower clock the program has fewer instructions for the same answer time
            if trial is clock or error.key != "answer time":
                raise
            extremes = extremes or error.extremes
    return turn


def one_clock(spec, make, clock, silence, gap, commands, wrong):
    """(clocks of the wait, [the command with the soonest answer, the one with the latest]). wrong: some commands have a wrong bit."""
    least, most = limits(spec, silence)
    goal, bit, fixed = least + MARGIN, clock[0] / spec["rate_bps"], spec["frame"]["fixed_length"]
    rng = random.Random(spec["rate_bps"])
    answers = [bytes(rng.randrange(256) for _ in range(fixed or n)) for n in (1, 3, 2, 5)]
    silent = {4, 7} & set(range(len(commands))) if wrong and spec["check"]["kind"] != "none" else set()
    asked = [payload for number, payload in enumerate(commands) if number not in silent]
    turn, before, extremes = round(goal * bit) - REACTION, None, []

    def refusal(need, have, text):
        error = NoFit("answer time", round(need, 2), round(have, 2), text)
        error.extremes = extremes
        return error
    for sign in (1, -1):
        for _ in range(4):
            a = make(spec, clock, answers, max(turn, 0))
            found = [f for f, _ in rehearse.exchange(spec, a, commands, silent, sign, gap, most)]
            first, last = min(found), max(found)
            extremes = [asked[found.index(first)], asked[found.index(last)]]
            room = most - least - (last - first)
            if room < 0:
                raise refusal(last - first, most - least, f"the answers start within {last - first:.2f} bits, as the last bits of the command "
                              f"decide, and they have {least:.2f} to {most:.2f}")
            goal = least + min(MARGIN, room / 2)
            if first >= least and last <= most and (first < goal + MARGIN or turn <= 0 or first == before):
                break                               # on time, and as soon as the program can
            if turn <= 0 and last > most:
                raise refusal(last, most, f"the answer starts {last:.2f} bits after the command, and it has {most:.2f}")
            before, turn = first, round(turn - (first - goal) * bit)
        else:
            raise refusal(last - first, most - least, f"the answers start {first:.2f} to {last:.2f} bits after the command, and it has to be "
                          f"{least:.2f} to {most:.2f}")
    return max(turn, 0), extremes


def with_limit(spec, make, clock, silence):
    """rehearsed(), and if it fails, the gap or the rate that the program can do."""
    gap = wire.min_gap_bits(spec)
    try:
        return rehearsed(spec, make, clock, silence, gap)
    except NoFit as error:
        if error.key != "rehearsal":
            raise
        problem = error

    def good(longer):
        nonlocal problem
        try:
            return rehearsed(spec, make, clock, silence, longer) is not None
        except NoFit as error:
            if error.key == "answer time":              # with time between the frames the reason shows, with its numbers
                problem = error
            return False
    longer = rehearse.smallest([g for g in rehearse.GAPS if g > gap] or [gap], good)
    if longer:
        raise NoFit("gap", longer, gap, f"the receiver is ready again {longer} bits after an answer, and the next command may come after {gap:.3g}")

    def at(part):
        slow = spec | {"rate_bps": round(spec["rate_bps"] * part)}
        found = next(clocks(slow), None)
        try:
            return found and rehearsed(slow, make, found, silence, gap) is not None
        except NoFit:
            return False
    part = rehearse.smallest(rehearse.RATES, at)
    if part:
        rate = round(spec["rate_bps"] * part)
        raise NoFit("rate", spec["rate_bps"], rate, f"the program keeps up to {rate} bit/s, and this is {spec['rate_bps']}: {problem}")
    raise problem


def answerer(spec, silence=None):
    """(what build() needs, configuration words of both units), rehearsed, or NoFit with the limit."""
    if linecode.clocked(spec):
        raise NoFit("not written", 0, 0, "a clock wire: not written yet")
    clock = next(clocks(spec), None)
    if not clock:
        if not timing.receive_clock(spec):
            raise timing.why_no_clock(spec)
        raise NoFit("clock, both", 0, 0, "no clock of the chip receives and sends this rate")
    if send.WORD * clock[3] < 28:
        raise NoFit("rate", 28, send.WORD * clock[3], f"a word lasts {send.WORD * clock[3]} clocks and the loop needs 28")
    longest(spec)
    reasons = []
    try:
        for way, units, words in receive.ways(spec, lambda d: send.drive(spec, d)):
            make = lambda s, c, answers, turn: build(s, way, units, c, answers, turn)
            try:
                words = words if len(words) > 1 else words + [receive.compiled(send.fabric(spec))]
                return (way, units, clock, with_limit(spec, make, clock, silence)), words
            except NoFit as error:
                reasons.append(error)
    except NoFit as error:
        reasons.append(error)
    raise min(reasons, key=lambda r: (r.key == "eFPGA", r.need / max(r.have, 1e-9)))


def add(board, spec, answers, *, cluster=0, thread=0, group=0, pins=("uio0", "uio1"), silence=None, found=None):
    """Answers commands with one of four payloads. It takes a thread, both line units and the data memory of a cluster. Raises NoFit.
    silence: bits between command and answer, if the shortest one of the description is not enough."""
    choice, words = found or answerer(spec, silence)
    a = build(spec, *choice[:3], answers, choice[3], thread, cluster, pins[0])
    r, unit = a.receiver, thread // 2
    where = dict(group=group, cluster=cluster)
    board.thread(thread, r.program, data=r.data, **where)
    board.memory(r.ring, size=receive.SLOTS * receive.SLOT_WORDS, **where)
    board.memory(a.blocks, a.memory()[1], size=ROOM, **where)
    for number, cfg in enumerate(words):
        poly, seed = (r.curves + [(0, 0)])[number]
        div, mid = (a.div, a.mid) if number else (r.div, r.mid)
        board.line_unit(unit ^ number, cfg=cfg, ctrl=0, div=timing.register(div), mid=mid, sync=r.sync, psel=receive.selects(pins)[number],
                        poly=poly, seed=seed, **where)
    send.outputs(board, spec, pins, unit ^ 1, group, cluster, "neighbour")
    return a


class Port(receive.Port):
    """The host side: receive() gives the commands. Nobody has to call it."""

    def __init__(self, link, answerer):
        super().__init__(link, answerer.receiver)
        self.a = answerer

    def change(self, number, payload):
        """Another answer. It has to fit in the place of the old one, and no command may come meanwhile."""
        a, cluster = self.a, self.r.cluster
        start, old = a.memory()[0][number], a.answers[number]
        room = len(send.slot(a.spec, old, a.hz, a.div, ROOM, 0, release=True))
        self.link.write(cluster, start, send.slot(a.spec, bytes(payload), a.hz, a.div, room, 0, release=True))
