"""Rehearses commands and answers with a clock wire: the device of the description, a little worse than it allows, against the simulation.

With clk_dev the device gives CLK for the answer too. If data is sampled at the rising edge it waits for the first level of the answer. If not,
nothing tells it that the answer is ready, and it asks late in the time that the chip has. With clk_chip it waits for the cycles of the chip.
"""
from math import ceil, floor
import random

import clockwire
import frame as wire
import rehearse
import timing
from timing import NoFit

QUIET = 256                         # a change that waits until CLK has not moved for a while
STILL = 1.15                        # cycles: the one of the command has ended, and the answer has not begun
LOOKS = 0.3                         # bits after a command, when the device begins to look for the answer


def exchange(spec, a, commands, silent, sign, gap, limit):
    """Runs commands against an Answerer. Gives [(bits from the end of the command to the answer, bits from its last cycle)]: CLK may go on
    for some cycles after a command. Raises NoFit if a command or an answer is wrong. silent: commands with a wrong bit, which get no answer."""
    talk = _Asked if clockwire.makes_clock(spec) else _Asks
    talk = talk(spec, a, commands, silent, sign, gap, limit)
    lines = _run(spec, a, talk)
    rehearse.bring_in_time(lines, a.receiver)
    frames = [line for line in lines if line.startswith("frame")]
    for number, line in enumerate(frames[:len(commands)]):
        if (int(line.split()[3][:4], 16) >> 15 == 1) != (number not in silent):
            raise NoFit("rehearsal", 1, 0, f"command {number} of {len(commands[number])} bytes arrives wrong")
    if len(frames) != len(commands):
        raise NoFit("rehearsal", 1, 0, f"{len(frames)} commands of {len(commands)}")
    return talk.judge(lines)


def _run(spec, a, talk):
    r = a.receiver
    curves = r.curves + [(0, 0)] * (2 - len(r.curves))
    settings = dict(LAST=talk.last, DIV=timing.register(r.div), MID=r.mid, SYNC=r.sync, POLY0=curves[0][0], SEED0=curves[0][1], POLY1=curves[1][0],
                    SEED1=curves[1][1], DIV1=timing.register(a.div), MID1=a.mid, ANSWER=1, IDLE=spec["wires"]["idle"],
                    PATIENCE=ceil((3 * talk.limit + 1400) * talk.bit) + 3000)
    if clockwire.makes_clock(spec):
        settings |= dict(ASKED=1, EDGE=int(not clockwire.rising(spec)), STILL=ceil(STILL * talk.cycle))
    return rehearse.run(r.program, a.page, a.units, talk.changes, settings)


class _Talk:
    """What both directions of CLK have in common. Times are in clocks."""

    def __init__(self, spec, a, commands, silent, sign, gap, limit):
        self.spec, self.a, self.hz, self.limit, self.gap = spec, a, a.hz, limit, max(gap, wire.gap_bits(spec))
        self.nominal = a.hz / spec["rate_bps"]
        self.bit = self.nominal / (1 + sign * spec["clock"]["ppm"] * 1e-6)
        self.cycle, self.jitter = clockwire.cycle_bits(spec) * self.nominal, spec["clock"]["jitter_ns"] * a.hz * 1e-9
        self.rng, self.changes, self.asked = random.Random(spec["rate_bps"] + sign), [(0, spec["wires"]["idle"])], []
        now = rehearse.START + 6 * self.bit
        for number, payload in enumerate(commands):
            answer = None if number in silent else a.answers[payload[0] & 3]
            now = self.one(payload, number in silent, answer, now) + self.gap * self.bit - rehearse.HARSH + self.rng.random()
        self.last = ceil(now + 20 * self.bit) + 800

    def shake(self):
        return self.rng.choice((-self.jitter, self.jitter))


class _Asks(_Talk):
    """The device gives CLK."""

    def one(self, payload, wrong, answer, now):
        spec, bit, idle = self.spec, self.bit, self.spec["wires"]["idle"]
        edges, length = wire.edges(spec, payload, bad=wrong)
        data = [(0, idle)] + [(now + time * bit + self.shake(), level) for time, level in edges]
        clock = [(now + time * bit + self.shake(), level) for time, level in wire.clock_edges(spec, payload, bad=wrong)]
        self.changes += [(ceil(at), levels) for at, levels in rehearse.with_clock(data, [(0, 0)] + clock)[2:]]
        end, shows = now + length * bit, clockwire.shows_start(spec)
        if answer is None:
            if shows:
                return end + self.limit * bit
            begin = end + self.limit * bit          # it gets only silence
            return self.give(begin, [(time, level) for time, level in wire.clock_edges(spec, payload) if time < self.gap])
        begin = end + (LOOKS if shows else self.limit) * bit
        if shows:
            self.changes.append((floor(begin), rehearse.SHOWN | idle))
            begin = floor(begin) + 2
        edges = wire.clock_edges(spec, answer, wire.quiet_cycles(spec))
        times = [begin + time * bit + self.shake() for time, _ in edges]
        self.asked.append((answer, end, begin, list(zip(times, edges))))
        self.changes += [(floor(at) - 1, idle | level << 1) for at, (_, level) in zip(times, edges)]     # seen as in rehearse.given_clock()
        return begin + wire.edges(spec, answer)[1] * bit

    def give(self, begin, edges):
        self.changes += [(floor(begin + time * self.bit), self.spec["wires"]["idle"] | level << 1) for time, level in edges]
        return self.changes[-1][0]

    def judge(self, lines):
        spec, shows, found = self.spec, clockwire.shows_start(self.spec), []
        levels = [(at + 1, level) for at, level in rehearse.line_edges(lines, spec["wires"]["idle"])]
        ready = [at for at, level in rehearse.line_edges(lines, 0, 1) if level]
        resumed = [int(line.split()[1]) for line in lines if line.startswith("resume")]
        if len(ready) != len(self.asked) or shows and len(resumed) != len(self.asked):
            raise NoFit("rehearsal", 1, 0, f"{len(ready)} answers of {len(self.asked)}")
        offset, problem = 0, None
        for number, (answer, end, begin, edges) in enumerate(self.asked):
            found.append(((ready[number] - end - offset) / self.nominal,) * 2)
            if shows:
                offset = resumed[number] - begin + 2
            rises = clockwire.rising(spec)
            samples = [at + offset for at, (_, level) in edges if level == rises]
            begins = [begin + offset] + [at + offset for at, (_, level) in edges if not level] if rises else [at + offset for at, (_, level) in edges if level]
            cycles = list(zip(begins, samples))[:wire.cycles(spec, answer)]
            try:
                rehearse.taken_in_time(spec, self.hz, answer, cycles, levels, f"answer {number}")
            except NoFit as error:
                problem = problem or error
        if problem:                                 # the times tell if the program was only too soon or too late
            problem.found = found
            raise problem
        return found


class _Asked(_Talk):
    """The chip gives CLK. Each change that waits for an edge tells when it came, so the times of the plan can be found again."""

    def one(self, payload, wrong, answer, now):
        spec, count = self.spec, lambda: sum(1 for _, level in self.changes if level & rehearse.ASKS)
        symbols = rehearse.symbol_changes(spec, payload, bad=wrong)
        now = rehearse.asked_frame(spec, symbols, now, self.hz, self.bit, self.rng, self.changes)
        if answer is None:
            return now + self.limit * self.bit
        last, idle = count(), spec["wires"]["idle"]
        now = max(now, self.changes[-1][0]) + 1
        self.changes.append((ceil(now), idle | QUIET | rehearse.FORGET))
        cycles = wire.cycles(spec, answer)
        self.changes += [(ceil(now) + 1 + n, idle | rehearse.ASKS) for n in range(cycles)]
        self.asked.append((answer, last, count()))
        return ceil(now) + cycles + (0 if clockwire.rising(spec) else self.cycle)

    def judge(self, lines):
        spec, rises, found = self.spec, clockwire.rising(self.spec), []
        begins = [int(line.split()[1]) for line in lines if line.startswith("cycle")]
        quiet = [int(line.split()[1]) for line in lines if line.startswith("resume")]
        clock = rehearse.line_edges(lines, 0, 1)
        data = rehearse.line_edges(lines, spec["wires"]["idle"])
        if len(quiet) != len(self.asked) or len(begins) < self.asked[-1][2]:
            raise NoFit("rehearsal", 1, 0, f"{len(quiet)} answers of {len(self.asked)}")
        for number, (answer, last, after) in enumerate(self.asked):
            end = begins[last - 1] + (0 if rises else self.cycle)
            over = begins[after - 1] + 4 + (0 if rises else 1.05 * self.cycle)      # its period may be a little longer than the nominal one
            inside = lambda changes: [change for change in changes if quiet[number] - 2 <= change[0] <= over]
            name = f"answer {number}"
            rehearse.same_edges(spec, self.nominal, answer, inside(data), name)
            # a chip that always gives CLK while it listens may go on at once
            rehearse.same_clock(spec, self.nominal, answer, inside(clock)[:2 * wire.cycles(spec, answer)], "CLK of " + name)
            start = begins[last] - (self.cycle if rises else 0)
            stopped = max(at for at, _ in clock if at < quiet[number]) + (0 if rises else self.cycle / 2)
            found.append(((start - end) / self.nominal, (start - stopped) / self.nominal))
        return found
