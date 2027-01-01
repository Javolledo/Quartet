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
        self.start = None

    def _set(self, levels, changed):
        for i, wire in enumerate(self.wires):
            if changed >> i & 1:
                value = levels >> i & 1
                wire.open_drain(value) if self.open_drain else wire.drive(value)

    def idle(self):
        """The levels before the capture starts. Set before the chip is loaded."""
        self._set(self.first, -1)

    async def run(self):
        self.start = round(get_sim_time("ps"))
        levels = self.first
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


def level(data, channel, sample):
    """Level of a wire of the capture at a sample."""
    i = bisect_right(data["edges"], [sample, 1 << 30]) - 1
    return (data["edges"][i][1] if i >= 0 else data["first"]) >> channel & 1
