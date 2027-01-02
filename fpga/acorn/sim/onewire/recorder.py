"""The judge of T8a: pi/w1_record.py and pi/w1_log.py without a Pi: a recorder that looks at drawn orders of Linux, with breaks. Whatever it misses, a
good order never counts as spoiled only, nor a spoiled one as good: the first would excuse a chip that is deaf.

    .venv/bin/python -B fpga/acorn/sim/onewire/recorder.py [ORDERS] [SEED]        2000 orders without them, in 25 s"""
import collections
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / folder) for folder in ("fpga/acorn/pi", "examples/linux_board", "sw")]

import board as lb  # noqa: E402 - the path above
import w1_log  # noqa: E402
import w1_record  # noqa: E402

ROM = lb.ds18b20_rom()
BREAKS = ((0, 6_000), (0.0003, 20_000), (0.0006, 40_000), (0.002, 60_000), (0.0006, 1_000_000))     # (how many of the looks, the longest in ns)


def looks(edges, rng, often=0.0006, longest=40_000):
    """(edges, blind) as the recorder of the Pi would have them: one look each 1 to 1.7 us, and breaks of 5 us up to `longest`. The time
    of a look on the Pi is a guess: the log of the run says how many moments were blind."""
    time, later = [edges[0][0] - 20_000], sorted(edges)
    end = later[-1][0] + 20_000

    class Levels:
        level, next = 1, 0

        def __getitem__(self, _):
            time[0] += rng.randrange(900, 1_500)
            while self.next < len(later) and later[self.next][0] <= time[0]:
                self.level, self.next = later[self.next][2], self.next + 1
            return self.level

    def now():
        time[0] += 150 if rng.random() >= often else rng.randrange(5_000, longest)
        return time[0]

    return w1_record.record(Levels(), 0, 1, now, [], end)


class Wire:
    """Draws what Linux and a thermometer do."""

    def __init__(self, rng):
        self.rng, self.time, self.edges = rng, 1_000_000, []

    def pulse(self, low, high):
        for level, us in ((0, low), (1, high)):
            self.edges.append((self.time, self.time, level))
            self.time += round(1000 * us)

    def order(self, command, late=None, more=0):
        """Reset, presence, Match ROM, the command and, after it, the scratchpad. The bit `late` is low for `more` us too long."""
        self.time += 1_000_000
        self.pulse(500, 30)
        self.pulse(144, 900)
        for n, one in enumerate(w1_log.order(ROM, command)):
            self.pulse((6.2 if one == "1" else 60.2) + more * (n == late), 64.2 if one == "1" else 10.2)
        for _ in range(w1_log.SCRATCHPAD * (command == w1_log.READ)):
            self.pulse(self.rng.choice((6, 30)), 64)

    def search(self):
        self.time += 1_000_000
        self.pulse(500, 30)
        self.pulse(144, 900)
        for one in w1_log.SEARCH:
            self.pulse(6.2 if one == "1" else 60.2, 64.2 if one == "1" else 10.2)
        for n in range(64):
            one = ROM[n // 8] >> n % 8 & 1
            for low in (6 if one else 30, 30 if one else 6, 6 if one else 60):
                self.pulse(low, 64 if low < 60 else 10)


def check(orders, seed, believe_all=False):
    """How often each kind of recorder said what. believe_all, the planted error: the blind moments are forgotten."""
    table, wrong = collections.Counter(), []
    for number in range(orders):
        rng = random.Random(seed * 1_000_000 + number)
        wire, late = Wire(rng), rng.choice((None, rng.randrange(80)))
        wire.order(w1_log.CONVERT, late, rng.choice((12, 20, 30, 60, 80, 150, 400, 700)))
        truth = {what for what, _ in w1_log.converts(wire.edges, [], ROM)}
        assert truth == {w1_log.GOOD} or late is not None and w1_log.GOOD not in truth, (number, late, truth)
        if rng.random() < 0.3:
            wire.search()
        wire.order(w1_log.READ)
        assert {what for what, _ in w1_log.converts(wire.edges, [], ROM)} == truth, number
        kind = rng.choice(BREAKS)
        edges, blind = looks(wire.edges, rng, *kind)
        seen = {what for what, _ in w1_log.converts(edges, [] if believe_all else blind, ROM)}
        table[kind, w1_log.GOOD if w1_log.GOOD in truth else w1_log.SPOILED, "+".join(sorted(seen)) or "nothing"] += 1
        if seen == {w1_log.SPOILED} and w1_log.GOOD in truth or w1_log.GOOD in seen and w1_log.GOOD not in truth:
            wrong.append((number, late, seen))
    return table, wrong


if __name__ == "__main__":
    COUNT, SEED = (int(word) for word in (*sys.argv[1:], "2000", "1")[:2]) if len(sys.argv) != 2 else (int(sys.argv[1]), 1)
    TABLE, WRONG = check(COUNT, SEED)
    for (breaks, is_, says), n in sorted(TABLE.items()):
        print("breaks in %.4f of the looks, up to %4d us | the order is %-7s | the recorder says %-20s | %d" % (breaks[0], breaks[1] // 1000, is_, says, n))
    assert not WRONG, WRONG[:5]
    assert check(COUNT // 4, SEED, believe_all=True)[1], "the planted error is not noticed"
    print("%d orders, none taken for the other kind; without the blind moments some are: noticed" % COUNT)
