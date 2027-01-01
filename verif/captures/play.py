"""Plays the wires of a prepared capture into the pins of the chip, edge by edge, with the times of the capture.

Only long silences are cut to `gap_ns`, because the model pays for every clock. CAPTURE_GAPS=keep plays them as they are.
"""
from bisect import bisect_right
import os

from cocotb.simtime import get_sim_time
from cocotb.triggers import Timer


class Playback:
    def __init__(self, chip, data, pins, open_drain=False, gap_ns=5_000_000):
        """data: a case of fetch.py. pins: physical name per bit of a sample. open_drain: a 1 releases the wire, so that
        the chip can pull it down too."""
        self.chip, self.open_drain = chip, open_drain
        self.first, self.edges = data["first"], data["edges"]
        self.period = 1e12 / data["rate"]                               # ps of a sample
        self.samples = data["samples"]
        self.gap = None if os.getenv("CAPTURE_GAPS") == "keep" else round(gap_ns * 1000)
        self.wires = [chip.wire(pin, 0) for pin in pins]
        self.marks, when, at = [(0, 0)], 0, 0                          # (sample, ps after the start) of each edge
        for sample in [*(s for s, _ in self.edges), self.samples]:
            length = round((sample - at) * self.period)
            at, when = sample, when + (length if self.gap is None else min(length, self.gap))
            self.marks.append((at, when))
        self.start, self.before = None, self.first

    def _set(self, levels, changed):
        for i, wire in enumerate(self.wires):
            if changed >> i & 1:
                value = levels >> i & 1
                wire.open_drain(value) if self.open_drain else wire.drive(value)

    def idle(self, rest=None):
        """The levels before the capture starts. Set before the chip is loaded. rest: others than the first ones."""
        self.before = self.first if rest is None else rest
        self._set(self.before, -1)

    async def run(self):
        self.start = round(get_sim_time("ps"))
        levels = self.first
        self._set(levels, levels ^ self.before)
        for (_, when), edge in zip(self.marks[1:], [*self.edges, None]):
            left = self.start + when - round(get_sim_time("ps"))
            if left > 0:
                await Timer(left, "ps")
            if edge is not None:
                self._set(edge[1], edge[1] ^ levels)
                levels = edge[1]

    def when(self, sample):
        """Simulated ps at which this sample of the capture was played."""
        i = bisect_right(self.marks, (sample, float("inf"))) - 1
        at, when = self.marks[i]
        return self.start + when + round((sample - at) * self.period)

    def seconds(self, ps):
        """Time in the capture of a simulated ps: what to look for in PulseView."""
        i = bisect_right([w for _, w in self.marks], ps - self.start) - 1
        at, when = self.marks[max(i, 0)]
        return (at * self.period + (ps - self.start - when)) * 1e-12


def invert(data, channel, begin, end):
    """The same capture with one wire inverted from sample `begin` to sample `end`: the negative control."""
    begin, end = round(begin), round(end)
    mask = 1 << channel
    levels, changes = data["first"], dict(data["edges"])
    points = sorted({*changes, begin, end})
    edges, last = [], data["first"]
    for point in points:
        levels = changes.get(point, levels)
        value = levels ^ mask if begin <= point < end else levels
        if value != last:
            edges.append([point, value])
            last = value
    return dict(data, edges=edges)


def hold(data, channel, begin, end):
    """The same capture with one wire that stays as it is from sample `begin` to sample `end`."""
    mask, edges, last = 1 << channel, [], data["first"]
    kept = level(data, channel, begin) << channel
    for at, value in sorted([*map(tuple, data["edges"]), (end, None)], key=lambda edge: edge[0]):
        now = value if value is not None else now if at > data["edges"][0][0] else data["first"]
        value = now & ~mask | kept if begin <= at < end else now
        if value != last:
            edges.append([at, value])
            last = value
    return dict(data, edges=edges)


def without_pulse(data, channel, sample):
    """The same capture without the first pulse of a wire that begins after this sample: the other negative control."""
    moves = [at for (at, new), (_, old) in zip(data["edges"], [(0, data["first"]), *data["edges"]])
             if (new ^ old) >> channel & 1 and at > sample]
    return hold(data, channel, moves[0] - 1, moves[1])


def release(data, channel, spans):
    """The same capture with one wire high in these spans [first sample, end): the chip answers there, in the place of the
    recorded device."""
    mask, points = 1 << channel, {at: None for span in spans for at in span}
    points |= {at: value for at, value in data["edges"]}
    begins, ends = {begin for begin, _ in spans}, {end for _, end in spans}
    levels = last = data["first"]
    edges, inside = [], False
    for at in sorted(points):
        levels = levels if points[at] is None else points[at]
        inside = at in begins or inside and at not in ends
        value = levels | mask if inside else levels
        if value != last:
            edges.append([at, value])
            last = value
    return dict(data, edges=edges)


def join(one, other):
    """Two captures of the same wires, one after the other."""
    end = one["samples"]
    edges = [*one["edges"], [end, other["first"]], *([end + at, level] for at, level in other["edges"])]
    return dict(other, first=one["first"], edges=edges, samples=end + other["samples"])


def rises(data, channel):
    """The samples where a wire goes up."""
    return [at for (at, new), (_, old) in zip(data["edges"], [(0, data["first"]), *data["edges"]])
            if new >> channel & 1 and not old >> channel & 1]


def level(data, channel, sample):
    """Level of a wire of the capture at a sample."""
    i = bisect_right(data["edges"], [sample, 1 << 30]) - 1
    return (data["edges"][i][1] if i >= 0 else data["first"]) >> channel & 1
