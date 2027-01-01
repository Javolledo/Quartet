"""Receives a command and answers it without the host: one thread, and the two line units of a cluster.

The first unit receives as in receive.py. If the check is right, the program takes the block that the two low bits of the first byte choose, and
the second unit sends it as in send.py. The host prepares the four blocks. Its ring also gets every command, but nobody waits for the host.
"""
from dataclasses import dataclass, field
from functools import partial
from math import ceil
import random

from quartet import isa

import clockwire
import exchange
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
CLOCK_STOPS = receive.CLOCK_STOPS
STOPPED = 0.8                       # cycles after CLK fell, until the clock of the device has stopped
ASKED = 0.9                         # part of the longest answer time in which a device that has to begin asks for the answer
APART = 1.85                        # cycles without an edge between a command and its answer: with less, the checker takes both for one frame
AFTER_EDGE = 0.05                   # without a clock wire, bits between the moment when the checker sees the end of a command, and the answer
AFTER_BIT = 0.35                    # the same from the end of the last bit, and it needs a quarter of a bit
LATEST = 0.03                       # bits before the longest answer time: another command may take a bit more than the ones of the rehearsal
OVERHEAD = 50                       # clocks of the program from the end of a command to its answer, besides the wait: only to begin near
TIMES = (1.5, 2, 3, 4, 6, 9, 14, 20)  # longer answer times that it tries, to know if that is the limit
TRIALS = 8                          # of the wait before an answer
REACTION = 36                       # clocks of the program around the wait before an answer


def reply(s, restarts=None):
    """What follows a good check, and a bad one. r5: the block, r1: next word of it. r2: first word of the slot for the host, later.
    restarts: DIV, if the sender follows the receive timer: writing it starts that timer, and the answer always comes the same time later."""
    # the first bits of the byte may be at the top. order() turns the numbers of the blocks
    turn = "        shl r0, r0\n        shl r0, r0\n        swap r0, r0\n" if s.turned else ""
    own, follows = clockwire.makes_clock(s.spec), clockwire.follows_clock(s.spec)
    ctrl = f"""\
        ldi r0, {send.TXEN | send.FABEN}
        st r0, LUX.CTRL
"""
    if follows and clockwire.follow_bits(s.spec) or restarts is not None:
        ctrl = ctrl.replace("ldi r0, ", "li r0, ").replace(str(send.TXEN | send.FABEN), str(send.TXEN | send.FABEN | clockwire.TXSYNC))
    after = _after_clock(s) if follows else _after_time(s, own)
    return f"""\
good:   ld r0, [r4+1]
{turn}        andi r0, 3
        addi r0, {BLOCKS}
        own r0, r0
        ld r5, [r0]
        li r0, {send.MORE | send.WORD - 1}
        st r0, LUX.TXC
{"" if own else ctrl}\
        mov r1, r5
        addi r1, {send.FIRST}
        ld r3, [r5+{send.TAIL}]
        ld r2, [r5+{send.FULL}]
{"".join(line + chr(10) for line in s.waits)}\
        {"ldi r0, 0" if restarts is None else f"li r0, {restarts}"}
        waitt r0                ; the shortest silence before an answer
{"" if restarts is None else "        st r0, LUX.DIV" + chr(10)}\
{"        lo DATA                 ; the pin takes the level of the line" + chr(10) + ctrl if own else ""}\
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
""".splitlines() + after + f"""\
        teste {s.stale}
        ld r0, {s.unit}.RXD           ; bits after the end may have filled one more word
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


def _after_time(s, own):
    """The chip knows when its last word ends. own: it makes CLK, and the thread gives the wire of data back."""
    quiet = max(AFTER_BAD, CLOCK_STOPS * clockwire.cycle_bits(s.spec) if own else 0)
    return f"""\
        ld r0, [r5+{send.PAUSE}]
        sync r0
        ld r3, [r5+{send.TIMES}]
        li r2, 0x8000
        jmp rest
bad:    li r0, {round(quiet * s.bit)}
        sync r0
        ldi r3, 1
        ldi r2, 0
rest:   waitt r0
        djnz r3, rest
        ldi r5, {receive.OFF}
{"        z DATA" if own else "        st r5, LUX.CTRL"}
""".splitlines() + (s.back if own else s.on)


def _after_clock(s):
    """The device gives CLK. It may go on after the answer, to be sure of its end, and after a bad command, because it does not know that no answer
    comes. The receiver may not see those cycles."""
    spec, far = s.spec, receive.FAR
    asks, silence = not clockwire.shows_start(spec), ceil(STOPPED * clockwire.cycle_bits(spec) * s.bit + 12)
    limit = spec["conversation"]["response_max_ns"] * 1e-9 * spec["rate_bps"] * s.bit
    times = ceil(limit / far)
    # the last sample is over, and the level stays until CLK falls
    holds = "        waitp CLK, 0" + chr(10) if clockwire.rising(spec) and not clockwire.has_shape(spec) else ""
    text = f"""\
going:  ld r0, LUX.STAT         ; nobody knows when the last word ends
        andi r0, 3
        bnz going
{holds}        li r2, 0x8000
        jmp {"silent" if wire.quiet_cycles(spec) else "rest"}
"""
    if asks:
        # the cycles that follow the last word, or the chip that tells the end, are not the ones of the answer
        over = "".join(line + chr(10) for line in s.rest + ["        waitp CLK, 0"])
        text += f"""\
bad:    ldi r2, 0
{over}\
        li r0, {ceil(limit / times)}
        ldi r3, {times}
        sync r0
asked:  waitp CLK, 1, to        ; the device asks for the answer that does not come
        bnz asks
        waitt r0
        djnz r3, asked
        jmp rest
asks:   jmp silent
"""
    else:
        text += f"""\
bad:    li r0, {round(AFTER_BAD * s.bit)}
        sync r0
        ldi r2, 0
        waitt r0
"""
    if asks or wire.quiet_cycles(spec):
        text += f"""\
{"" if asks else "        jmp rest" + chr(10)}\
silent: li r0, {silence}
cycle:  sync r0
        waitp CLK, 1, to
        bz rest
        waitp CLK, 0
        jmp cycle
"""
    return (text + """\
rest:   ldi r5, {OFF}
        st r5, LUX.CTRL
""".replace("{OFF}", str(receive.OFF))).splitlines() + s.on


@dataclass
class Answerer:
    """What add() decided, and what the host needs."""
    spec: dict
    receiver: object
    units: list                     # Verilog of both
    div: int                        # of the second unit
    mid: int
    ticks: int                      # periods of the second unit in a bit
    period: float                   # clocks of one of them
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
            block = send.slot(self.spec, payload, self.hz, self.period, ROOM, 0, release=not linecode.clocked(self.spec))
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


def build(spec, way, units, clock, answers, turn, shape=None, thread=0, cluster=0, pins=("uio0", "uio1")):
    """clock: (hz, div, mid) of the receiver, and div and pattern of the sender, see timing.both_clocks(). turn: clocks
    from the last word of a command to the answer. shape: see
    clockwire.follow_shape()."""
    r = receive.build(spec, way, units, clock[:3], thread, cluster, pins,
                      partial(reply, restarts=timing.register(clock[3]) if clock[4] else None), turn)
    div, mid = clock[3], round(clock[3] * spec["line_code"].get("duty_pct", 50) / 100)
    if clockwire.makes_clock(spec):
        mid = div // 2
    elif clockwire.follows_clock(spec):
        div, mid, _ = clockwire.follow_timer(spec, clock[0], shape)
    a = Answerer(spec, r, list(units), div, mid, send.ticks_per_bit(spec), timing.period(div, clock[4]), [bytes(p) for p in answers],
                 blocks=isa.data_address((thread ^ 2) & 2))
    starts, _ = a.memory()
    r.data |= {BLOCKS + place: starts[number] for place, number in enumerate(order(r.turned))}
    return a


def clock_of(spec, pattern=()):
    """(hz, div, mid, div to send, pattern), the fastest that receives and sends this rate. None: no clock does."""
    if not clockwire.follows_clock(spec):
        return next(timing.both_clocks(spec, send.ticks_per_bit(spec), pattern), None)
    found = timing.receive_clock(spec)
    return found and (*found[:3], 1, ())            # the device gives the time to send


def slower(spec, clock):
    """Clocks for the rehearsal, the real one at the end. If a bit is long, two slower ones come before, with more commands. The program is
    made again for each."""
    if clock[0] / spec["rate_bps"] <= 2 * rehearse.BUSY:
        return [clock]
    if clockwire.follows_clock(spec):
        shape = clockwire.follow_shape(spec, clock[0]) if clockwire.has_shape(spec) else None
        return [(*trial[:3], 1, ()) for trial in rehearse.rehearsal_clocks(spec, clock[:3], shape) if trial[0] < clock[0]] + [clock]
    ticks = send.ticks_per_bit(spec)
    chips = max(linecode.chips_of(spec), ticks / 2)
    return timing.slower_clocks(spec, clock, ticks, (rehearse.BUSY, rehearse.RELAXED * chips)) + [clock]


def limits(spec, silence):
    """Bits that an answer has: (from the end of the command, from its last edge, and the most from the end). The second one depends on the bits
    between that edge and the end. If the device has to begin, they are for the moment in which the chip is ready."""
    bit = 1e9 / spec["rate_bps"]
    soonest, most = spec["conversation"].get("response_min_ns", 0) / bit, spec["conversation"]["response_max_ns"] / bit
    shake = 2 * spec["clock"]["jitter_ns"] / bit
    most -= shake / 2 + LATEST
    if not linecode.clocked(spec):
        known = soonest or (wire.min_gap_bits(spec) if linecode.ends_by_silence(spec) else 1)
        return max(silence or 0, known, AFTER_BIT), lambda still: wire.rest_bits(spec, still) + AFTER_EDGE + shake, most
    apart = (APART + clockwire.last_edge(spec)) * clockwire.cycle_bits(spec) + shake
    if clockwire.follows_clock(spec) and not clockwire.shows_start(spec):
        return 0.1, lambda still: 0.1, max(ASKED * most, soonest, apart) - 0.05
    return max(silence or 0, soonest), lambda still: apart, most


def rehearsed(spec, make, clock, silence, gap):
    """The clocks of the wait before an answer, after the rehearsal of make(spec, clock, answers, turn). gap: bits of silence between an answer
    and the next command. Raises NoFit."""
    trials, extremes, turn, start = slower(spec, clock), [], None, None
    for trial in trials:
        short = rehearse.shortened(spec, 2 if len(trials) > 1 else 4)
        rng = random.Random(spec["rate_bps"])
        if not extremes:
            commands = rehearse.payloads(short, rng, False) + rehearse.endings(short, rng)
        else:                                       # how soon the end shows depends on the last bits: the soonest and the latest of before
            commands = extremes + ([] if trial is clock else rehearse.payloads(short, rng, True))
        try:
            turn, extremes = one_clock(short, make, trial, silence, gap, commands, not extremes or trial is not clock, start)
            if not clockwire.makes_clock(spec):     # seconds: nearly the same with the next clock. CLK only stops after a whole cycle
                start = (turn + OVERHEAD) / trial[0]
        except NoFit as error:
            # with a slower clock the program has fewer instructions for the same answer time
            if trial is clock or error.key not in ("answer time", "rehearsal"):
                raise
            extremes = extremes or getattr(error, "extremes", [])
    return turn


def one_clock(spec, make, clock, silence, gap, commands, wrong, start):
    """(clocks of the wait, [commands with the soonest and the latest answers]). wrong: some commands have a wrong bit. start: seconds
    of the first wait that it tries, if they are known."""
    soonest, apart, most = limits(spec, silence)
    bit, fixed = clock[0] / spec["rate_bps"], spec["frame"]["fixed_length"]
    rng = random.Random(spec["rate_bps"])
    answers = [bytes(rng.randrange(256) for _ in range(fixed or n)) for n in (1, 3, 2, 5)]
    silent = {4, 7} & set(range(len(commands))) if wrong and spec["check"]["kind"] != "none" else set()
    asked = [payload for number, payload in enumerate(commands) if number not in silent]
    turn, before, extremes = round((max(soonest, apart(0)) + MARGIN) * bit) - REACTION, None, []
    if linecode.clocked(spec):                      # too late is better: up to two bits may follow the last word, and then CLK ends its cycle
        turn += round((1.5 * clockwire.cycle_bits(spec) + 2) * bit) + REACTION // 2
    if start:
        turn = round(start * clock[0]) - OVERHEAD
    asks = clockwire.follows_clock(spec) and not clockwire.shows_start(spec)
    talk = exchange.exchange if linecode.clocked(spec) else rehearse.exchange
    for phase, sign in enumerate((1, -1) * max(rehearse.phases(spec) // 2, 1)):
        kept = None                                 # a wait that is good, if a shorter one may be good too
        for _ in range(TRIALS):
            a = make(spec, clock, answers, max(turn, 0))
            try:
                found, problem = talk(spec, a, commands, silent, sign, gap, most, phase), None
            except NoFit as error:
                found, problem = getattr(error, "found", None), error
                if not found and start:             # too soon, perhaps
                    return one_clock(spec, make, clock, silence, gap, commands, wrong, None)
                if not found and asks and turn > most * bit / 2:       # too late: the device goes on with CLK before the chip is ready
                    turn = turn * 2 // 3
                    continue
                if not found:
                    raise
            spare = [min(end - soonest, pause - apart(pause - end)) for end, pause in found]     # bits after the soonest moment that is allowed
            first, last = min(spare), max(end for end, _ in found)
            ends = [end for end, _ in found]
            extremes = list(dict.fromkeys([asked[spare.index(first)], asked[ends.index(last)], asked[ends.index(min(ends))]]))
            room = most - last + first
            if room < 0 or turn <= 0 and last > most:
                best = last - first if turn > 0 or first < 0 else last
                error = NoFit("answer time", round(best, 2), round(most, 2), f"the answer can start {best:.2f} bits after the command, and it has "
                              f"{most:.2f}")
                error.extremes = extremes
                raise error
            goal = min(MARGIN, room / 2)
            if first >= 0 and last <= most:
                if problem:
                    raise problem
                if first < goal + MARGIN or turn <= 0 or first == before or turn == kept:
                    break                           # on time, and as soon as the program can
                kept = turn
            elif kept:                              # with a clock of the device the answers only move in whole steps
                before, turn = None, kept
                continue
            step = goal - first
            if first == before:                     # the program itself lasts longer than the wait
                step *= 8
            before, turn = first, round(turn + step * bit)
        else:
            error = NoFit("answer time", round(last, 2), round(most, 2), f"the answers start up to {last:.2f} bits after the command, and it has "
                          f"{most:.2f}")
            error.extremes = extremes
            raise error
    return max(turn, 0), extremes


def _with_time(spec, times):
    talk = spec["conversation"]
    return spec | {"conversation": talk | {"response_max_ns": talk["response_max_ns"] * times}}


def with_limit(spec, make, clock, silence):
    """rehearsed(), and if it fails, the gap, the answer time or the rate that the program can do."""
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

    def patient(times):
        """A device that begins by itself asks before the chip is ready, and then the command looks wrong."""
        try:
            return rehearsed(_with_time(spec, times), make, clock, silence, gap) is not None
        except NoFit:
            return False
    times = rehearse.smallest(TIMES, patient)
    if times:
        have = spec["conversation"]["response_max_ns"]
        raise NoFit("answer time", round(have * times), have, f"the answer is ready {have * times:.0f} ns after a command, and the device wants it "
                    f"before {have:.0f} ns")

    def at(part, times=1):
        slow = _with_time(spec | {"rate_bps": round(spec["rate_bps"] * part)}, times)
        found = clock_of(slow, clock[4])
        try:
            return found and rehearsed(slow, make, found, silence, gap) is not None
        except NoFit:
            return False
    part = rehearse.smallest(rehearse.RATES, at)
    if part:
        rate = round(spec["rate_bps"] * part)
        raise NoFit("rate", spec["rate_bps"], rate, f"the program keeps up to {rate} bit/s, and this is {spec['rate_bps']}: {problem}")
    part = rehearse.smallest(rehearse.RATES, lambda part: at(part, TIMES[-1]))       # both limits at once
    if part:
        rate = round(spec["rate_bps"] * part)
        raise NoFit("rate", spec["rate_bps"], rate, f"the program keeps up to {rate} bit/s, and only if the answer may take longer than "
                    f"{spec['conversation']['response_max_ns']:.0f} ns. This is {spec['rate_bps']}: {problem}")
    raise problem


def answerer(spec, silence=None):
    """(what build() needs, configuration words of both units), rehearsed, or NoFit with the limit."""
    if linecode.clocked(spec):
        receive.clear_end(spec)
    if clockwire.follows_clock(spec):
        send.in_time(spec, timing.FASTEST)
        clocks = [clock for clock in (clock_of(spec),) if clock]
    else:
        clocks = clockwire.starting_in_time(spec, lambda s: timing.choices(s, send.ticks_per_bit(s), *send.turns(s, True)))
    if not clocks and timing.receive_clock(spec):
        raise NoFit("clock, both", 0, 0, "no clock of the chip receives and sends this rate")
    return receive.first_that_fits(spec, clocks, lambda spec, clock: _answerer(spec, clock, silence))


def _answerer(spec, clock, silence):
    shape = None
    send.words_in_time(spec, clock[0])
    if clockwire.follows_clock(spec) and clockwire.has_shape(spec):
        shape = clockwire.follow_shape(spec, clock[0])
        if not shape:
            raise clockwire.no_shape(spec, clock[0])
    longest(spec)
    reasons = []
    try:
        for way, units, words in receive.ways(spec, clock, lambda d: send.drive(spec, d, shape, True, clock[4])):
            make = lambda s, c, answers, turn: build(s, way, units, c, answers, turn, shape)
            try:
                return (way, units, clock, with_limit(spec, make, clock, silence), shape), words
            except NoFit as error:
                reasons.append(error)
    except NoFit as error:
        reasons.append(error)
    raise receive.nearest(reasons)


def add(board, spec, answers, *, cluster=0, thread=0, group=0, pins=("uio0", "uio1"), silence=None, found=None):
    """Answers commands with one of four payloads. It takes a thread, both line units and the data memory of a cluster. Raises NoFit.
    silence: bits between command and answer, if the shortest one of the description is not enough."""
    choice, words = found or answerer(spec, silence)
    a = build(spec, *choice[:3], answers, *choice[3:], thread, cluster, pins)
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
    send.outputs(board, spec, pins, unit ^ 1, group, cluster, "thread" if clockwire.makes_clock(spec) else "neighbour")
    return a


class Port(receive.Port):
    """The host side: receive() gives the commands. Nobody has to call it."""

    def __init__(self, link, answerer):
        super().__init__(link, answerer.receiver)
        self.a = answerer

    def change(self, number, payload):
        """Another answer. It has to fit in the place of the old one, and no command may come meanwhile."""
        a, cluster = self.a, self.r.cluster
        start, old, loose = a.memory()[0][number], a.answers[number], not linecode.clocked(a.spec)
        room = len(send.slot(a.spec, old, a.hz, a.period, ROOM, 0, release=loose))
        self.link.write(cluster, start, send.slot(a.spec, bytes(payload), a.hz, a.period, room, 0, release=loose))
