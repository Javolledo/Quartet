"""The other end of DCF77, written from the description of the time code by PTB and from data sheets of receiver
modules, and not from dcf77.py. It knows nothing of the chip: it sees a wire and time in nanoseconds.

https://www.ptb.de/cms/en/ptb/fachabteilungen/abt4/fb-44/ag-442/dissemination-of-legal-time/dcf77/dcf77-time-code.html
"""
import datetime

from cocotb.simtime import get_sim_time

from common import Timebase

MS = 1_000_000

# second marks: (first, weights). The mark after the last one of a group is its parity.
MINUTE, HOUR = (21, (1, 2, 4, 8, 10, 20, 40)), (29, (1, 2, 4, 8, 10, 20))
DAY, WEEKDAY = (36, (1, 2, 4, 8, 10, 20)), (42, (1, 2, 4))
MONTH, YEAR = (45, (1, 2, 4, 8, 10)), (50, (1, 2, 4, 8, 10, 20, 40, 80))


def marks(when, cest=False, call=0, a1=0, a2=0, public=0, leap=False):
    """The second marks of the minute before `when`, a datetime, as 0 and 1. leap: with mark 59."""
    row = [0] * 59
    for i in range(14):
        row[1 + i] = public >> i & 1
    row[15], row[16], row[17], row[18], row[19], row[20] = call, a1, int(cest), int(not cest), a2, 1
    for (first, weights), value in ((MINUTE, when.minute), (HOUR, when.hour), (DAY, when.day),
                                    (WEEKDAY, when.isoweekday()), (MONTH, when.month), (YEAR, when.year % 100)):
        for i, weight in reversed(list(enumerate(weights))):
            if value >= weight:
                row[first + i], value = 1, value - weight
        assert value == 0
    row[28], row[35], row[58] = sum(row[21:28]) % 2, sum(row[29:35]) % 2, sum(row[36:58]) % 2
    return row + [0] * leap


def read(row):
    """What marks() was given: (datetime, cest, call, a1, a2, public). Raises AssertionError if a rule is broken."""
    assert len(row) in (59, 60) and row[0] == 0 and row[20] == 1 and row[17] != row[18] and not any(row[59:]), row
    assert not sum(row[21:29]) % 2 and not sum(row[29:36]) % 2 and not sum(row[36:59]) % 2, row
    minute, hour, day, weekday, month, year = [
        sum(weight for i, weight in enumerate(weights) if row[first + i])
        for first, weights in (MINUTE, HOUR, DAY, WEEKDAY, MONTH, YEAR)]
    when = datetime.datetime(2000 + year, month, day, hour, minute)
    assert when.isoweekday() == weekday, row
    return when, bool(row[17]), row[15], row[16], row[19], sum(bit << i for i, bit in enumerate(row[1:15]))


class Station:
    """The output of a receiver module: high while the carrier is low, and low when nothing comes."""

    def __init__(self, wire, *, ppm=0, jitter_ms=0, zero_ms=100, one_ms=200, second_ms=1000, invert=False, swing_ms=0):
        """jitter_ms: each edge at random. swing_ms: the pulses start late and early in turn."""
        self.wire, self.high = wire, int(not invert)
        self.clock = Timebase(ppm=ppm, jitter_ns=jitter_ms * MS)
        self.width, self.second_ms, self.swing_ms = (zero_ms, one_ms), second_ms, swing_ms
        self.turn, self.started = 1, 0
        wire.drive(1 - self.high)

    async def wait(self, ms):
        if ms:
            await self.clock.wait(ms * MS)

    async def pulse(self, ms, second=None):
        """One pulse, and the rest of its second."""
        self.turn = -self.turn
        late = self.swing_ms * (self.turn + 1) / 2
        await self.wait(late)
        self.started = get_sim_time("ns")
        self.wire.drive(self.high)
        await self.wait(ms)
        self.wire.drive(1 - self.high)
        await self.wait((second or self.second_ms) - ms - late)

    async def lead(self):
        """Seconds 58 and 59 of the minute before."""
        await self.pulse(self.width[0])
        await self.wait(self.second_ms)

    async def again(self):
        """After a pause of any length: more silence, so that the pause is no gap between two minutes, and the lead."""
        await self.wait(1000)
        await self.lead()

    async def minute(self, row, change=None):
        """change: {second: function that replaces that second}"""
        for i, bit in enumerate(row):
            if change and i in change:
                await change[i](self, self.width[bit])
            else:
                await self.pulse(self.width[bit])
        await self.wait(self.second_ms)


class Listener:
    """Checks each pulse on the wire and collects the minutes. Rules: DCF-WIDTH, 0.1 s or 0.2 s; DCF-SECOND, a pulse
    each second. A module or sigrok allows tens of milliseconds, and this 1 ms."""

    def __init__(self, wire, report, *, second_ns=1e9, invert=False):
        self.wire, self.report, self.second, self.high = wire, report, second_ns, int(not invert)
        self.slack = second_ns / 1000
        self.minutes, self.current, self.starts, self.edges = [], None, [], []

    async def run(self):
        last = None
        await self.wire.wait_level(1 - self.high)
        while True:
            await self.wire.wait_level(self.high)
            start = get_sim_time("ns")
            await self.wire.wait_level(1 - self.high)
            width = get_sim_time("ns") - start
            self.edges += [start, start + width]
            bit = int(width > 0.15 * self.second)
            if abs(width - (0.1 + 0.1 * bit) * self.second) > self.slack:
                self.report.add("DCF-WIDTH", f"{width / self.second * 1000:.2f} ms")
            gap = None if last is None else (start - last) / self.second
            if gap is not None and abs(gap - 2) < 0.4:          # as sigrok does
                if self.current is not None:
                    self.minutes.append(self.current)
                self.current = []
                self.starts.append(start)
            if gap is not None and gap < 2.9 and min(abs(gap - 1), abs(gap - 2)) * self.second > self.slack:
                self.report.add("DCF-SECOND", f"{gap * 1000:.2f} ms")
            if self.current is not None:
                if gap is not None and gap >= 2.5:
                    self.minutes.append(self.current)
                    self.current = None
                else:
                    self.current.append(bit)
            last = start

    def all(self):
        """The minutes so far, with the one that no pulse has ended."""
        return self.minutes + ([self.current] if self.current else [])
