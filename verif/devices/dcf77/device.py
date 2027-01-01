"""DCF77 on the output wire of a receiver: a transmitter, a receiver and a checker that only listens.

A second starts with a pulse of 100 ms (0) or 200 ms (1). The second 59 has no pulse, which marks the minute.
README.md has the source of every limit. `second_ns` shortens every second, pulses and limits with it.
"""
import datetime as dt
from dataclasses import dataclass

from cocotb.simtime import get_sim_time

from common import Timebase

ZERO_MS = (50, 110)                      # what the checker accepts for a 0
ONE_MS = (150, 230)                      # and for a 1
PERIOD_TOLERANCE_MS = 1.0                # of one second; twice that over the missing pulse
BITS = 59                                # pulses of a minute


def now_ns():
    return get_sim_time("ns")


def _bcd(value, width):
    code = (value // 10) << 4 | value % 10
    return [(code >> i) & 1 for i in range(width)]


def _number(bits):
    return sum(bit << i for i, bit in enumerate(bits))


def bytes_to_bits(data):
    """Least significant bit first. DCF77 has no bytes: this is a choice of this model."""
    return tuple((byte >> i) & 1 for byte in data for i in range(8))


def bits_to_bytes(bits):
    """The whole bytes in bits, least significant bit first."""
    return bytes(_number(bits[i:i + 8]) for i in range(0, len(bits) - 7, 8))


@dataclass(frozen=True)
class Time:
    """The fields of one minute. It is the time of the marker that ends the minute in which it is sent."""

    minute: int
    hour: int
    day: int
    weekday: int                         # 1 Monday to 7 Sunday
    month: int
    year: int                            # two digits
    cest: bool = False                   # Z1 and not Z2
    change: bool = False                 # A1: CET and CEST change at the end of this hour
    leap: bool = False                   # A2: a leap second at the end of this hour
    call: bool = False                   # bit 15
    civil: int = 0                       # bits 1 to 14, bit 1 is the least significant

    @classmethod
    def of(cls, when, **flags):
        return cls(when.minute, when.hour, when.day, when.isoweekday(), when.month, when.year % 100, **flags)

    def bits(self):
        """The 59 bits, from second 0 to second 58."""
        minute, hour = _bcd(self.minute, 7), _bcd(self.hour, 6)
        date = _bcd(self.day, 6) + _bcd(self.weekday, 3) + _bcd(self.month, 5) + _bcd(self.year, 8)
        head = [0] + [(self.civil >> i) & 1 for i in range(14)]
        head += [int(self.call), int(self.change), int(self.cest), int(not self.cest), int(self.leap), 1]
        return tuple(head + minute + [sum(minute) % 2] + hour + [sum(hour) % 2] + date + [sum(date) % 2])

    @classmethod
    def from_bits(cls, b):
        """The fields of 59 or 60 bits, as they are: no parity and no range is checked."""
        if None in b[:BITS]:
            raise ValueError("a pulse of no known length")

        def two(first, end):
            return _number(b[first:first + 4]) + 10 * _number(b[first + 4:end])

        return cls(two(21, 28), two(29, 35), two(36, 42), _number(b[42:45]), two(45, 50), two(50, 58),
                   bool(b[17]), bool(b[16]), bool(b[19]), bool(b[15]), _number(b[1:15]))


class Dcf77Transmitter:
    """Drives the wire as the output of a receiver module does: `active` while the carrier is reduced.

    timebase: its ppm and jitter move every edge. widths_ms: pulse of a 0 and of a 1.
    """

    def __init__(self, line, timebase=None, second_ns=1e9, widths_ms=(100, 200), active=1):
        self.line, self.time, self.active = line, timebase or Timebase(), active
        self.second_ns, self.widths_ms = second_ns, widths_ms
        line.drive(not active)

    async def pulse(self, width_ms, period_ms=1000):
        """One pulse, and the wire idle up to period_ms after its start."""
        scale = self.second_ns / 1000
        self.line.drive(self.active)
        await self.time.wait(width_ms * scale)
        self.line.drive(not self.active)
        await self.time.wait((period_ms - width_ms) * scale)

    async def silence(self, seconds=1):
        await self.time.wait(seconds * self.second_ns)

    async def sync(self):
        """The last pulse of the minute before and the second 59, so that a receiver knows where the next one starts."""
        await self.send_bits((0,))

    async def send_bits(self, bits):
        """One minute of any bits: a pulse for each, then one second without pulse."""
        for bit in bits:
            await self.pulse(self.widths_ms[bit])
        await self.silence()

    async def send_minute(self, time, leap_second=False):
        """time: a Time or its bits. leap_second: a 0 in second 59 and no pulse in second 60."""
        bits = time.bits() if isinstance(time, Time) else tuple(time)
        await self.send_bits(bits + (0,) * leap_second)

    async def send_bytes(self, data):
        """Raw bits of `data` in as many minutes as they need, the last one filled with 0. No parity, no fields."""
        bits = bytes_to_bits(data)
        for first in range(0, len(bits), BITS):
            part = bits[first:first + BITS]
            await self.send_bits(part + (0,) * (BITS - len(part)))


class Dcf77Receiver:
    """Reads the wire as a clock does. A bit is None when its pulse has neither of the two lengths.

    The limits are wider than those of the checker: those that MAS recommends to the software of a receiver.
    """

    def __init__(self, line, second_ns=1e9, timebase=None, active=1, zero_ms=(40, 130), one_ms=(140, 250)):
        self.line, self.time, self.active = line, timebase or Timebase(), active
        self.second_ns, self.zero_ms, self.one_ms = second_ns, zero_ms, one_ms
        self._last = None                # start of the last pulse
        self._marker = None              # bit of a second 0 that was already read

    async def _pulse(self, end_ns):
        """(start, seconds since the pulse before, bit) of the next pulse, or None if none starts before end_ns."""
        left = None if end_ns is None else end_ns - now_ns()
        if not await self.line.wait_level(1 - self.active, left):
            return None
        left = None if end_ns is None else end_ns - now_ns()
        if not await self.line.wait_level(self.active, left):
            return None
        start, bit = now_ns(), None
        if await self.line.wait_level(1 - self.active, self.second_ns):
            ms = (now_ns() - start) / self.time.scale * 1000 / self.second_ns
            if self.zero_ms[0] <= ms <= self.zero_ms[1]:
                bit = 0
            elif self.one_ms[0] <= ms <= self.one_ms[1]:
                bit = 1
        gap = None if self._last is None else (start - self._last) / self.time.scale / self.second_ns
        self._last = start
        return start, gap, bit

    async def receive_bits(self, count, timeout_ns=None):
        """The next `count` pulses, wherever the minute starts. Shorter if timeout_ns passes first."""
        end = None if timeout_ns is None else now_ns() + timeout_ns
        bits = []
        while len(bits) < count and (pulse := await self._pulse(end)) is not None:
            bits.append(pulse[2])
        return tuple(bits)

    async def receive_minute(self, timeout_ns=None):
        """The bits from the next second 0 to the next silence, or None if no second 0 comes in timeout_ns.

        A second 0 is a pulse 1.5 to 2.5 s after the one before. The minute ends with the next second 0, which is kept
        for the next call, or after 2.5 s without a pulse.
        """
        end = None if timeout_ns is None else now_ns() + timeout_ns
        marker, self._marker = self._marker, None
        while marker is None:
            pulse = await self._pulse(end)
            if pulse is None:
                return None
            if pulse[1] is not None and 1.5 < pulse[1] < 2.5:
                marker = (pulse[2],)
        bits = list(marker)
        while (pulse := await self._pulse(self._last + 2.5 * self.second_ns * self.time.scale)) is not None:
            if pulse[1] > 1.5:
                self._marker = (pulse[2],)
                break
            bits.append(pulse[2])
        return tuple(bits)


class Dcf77Checker:
    """Checks the rules of README.md. Start run() with the wire idle, and leave it idle 3 s before the end.

    `bits` has every pulse, `minutes` the bits of every whole minute that started after a missing pulse.
    ignore: names of rules not to report, for a program that sends free bits in the place of a date.
    """

    def __init__(self, line, report, second_ns=1e9, active=1, zero_ms=ZERO_MS, one_ms=ONE_MS,
                 period_tolerance_ms=PERIOD_TOLERANCE_MS, ignore=()):
        self.line, self.report, self.active, self.ignore = line, report, active, set(ignore)
        self.second_ns, self.zero_ms, self.one_ms = second_ns, zero_ms, one_ms
        self.period_tolerance_ms = period_tolerance_ms
        self.bits, self.minutes = [], []
        self._minute, self._synced = [], False
        self._before = None              # (Time, UTC) of the minute before, if it was right

    def _add(self, rule, text):
        if rule not in self.ignore:
            self.report.add(rule, text)

    def _ms(self, ns):
        return ns * 1000 / self.second_ns

    async def run(self):
        await self.line.wait_level(1 - self.active)
        last = None
        while True:
            if self._minute:             # 2 s without a pulse end the transmission, or break it
                end = last + (2 * self.second_ns) * (1 + self.period_tolerance_ms / 1000)
                if not await self.line.wait_level(self.active, end - now_ns()):
                    self._end(marker=False)
            await self.line.wait_level(self.active)
            start = now_ns()
            if last is not None:
                self._period(self._ms(start - last))
            last = start
            self._width(await self._length(start))
            if len(self._minute) == BITS + 2:
                self._add("DCF-LENGTH", "61 pulses without a missing one")

    async def _length(self, start):
        if not await self.line.wait_level(1 - self.active, self.second_ns):
            self._add("DCF-WIDTH", "the pulse lasts more than 1 s")
            await self.line.wait_level(1 - self.active)
            return None
        return self._ms(now_ns() - start)

    def _period(self, ms):
        if abs(ms - 2000) <= 2 * self.period_tolerance_ms:
            self._end(marker=True)
            self._synced = True
        elif abs(ms - 1000) > self.period_tolerance_ms:
            self._add("DCF-PERIOD", f"{ms:.3f} ms from the start of one pulse to the next")
            self._minute, self._synced, self._before = [], False, None

    def _width(self, ms):
        bit = None
        if ms is not None:
            if self.zero_ms[0] <= ms <= self.zero_ms[1]:
                bit = 0
            elif self.one_ms[0] <= ms <= self.one_ms[1]:
                bit = 1
            else:
                self._add("DCF-WIDTH", f"pulse of {ms:.3f} ms")
        self.bits.append(bit)
        self._minute.append(bit)

    def _end(self, marker):
        """The minute is over: marker says that the next one follows it, else the wire stays idle."""
        bits, self._minute = tuple(self._minute), []
        if not self._synced or not bits:
            return
        if len(bits) < BITS:
            if marker:
                self._add("DCF-LENGTH", f"minute of {len(bits)} pulses")
                self._before = None
            return
        if len(bits) > BITS + 1:
            self._before = None
            return
        self.minutes.append(bits)
        before, self._before = self._before, None
        if None not in bits:
            self._judge(bits, before)

    def _judge(self, b, before):
        if len(b) == BITS + 1 and (not b[19] or b[59] or Time.from_bits(b).minute):
            self._add("DCF-LEAP", f"60 pulses with A2={b[19]}, second 59 = {b[59]}, minute {Time.from_bits(b).minute}")
        if b[0]:
            self._add("DCF-M", "bit 0 is 1")
        if not b[20]:
            self._add("DCF-S", "bit 20 is 0")
        if b[17] == b[18]:
            self._add("DCF-ZONE", f"Z1 = Z2 = {b[17]}")
        good = True
        for rule, first, end in (("DCF-P1", 21, 29), ("DCF-P2", 29, 36), ("DCF-P3", 36, 59)):
            if sum(b[first:end]) % 2:
                self._add(rule, f"odd number of ones in bits {first} to {end - 1}")
                good = False
        time = Time.from_bits(b)
        digits = [_number(b[i:i + 4]) for i in (21, 29, 36, 45, 50, 54)]
        ranges = ((time.minute, 0, 59), (time.hour, 0, 23), (time.day, 1, 31), (time.weekday, 1, 7),
                  (time.month, 1, 12))
        if max(digits) > 9 or not all(low <= value <= high for value, low, high in ranges):
            self._add("DCF-RANGE", f"{time}, BCD digits {digits}")
            return
        try:
            when = dt.datetime(2000 + time.year, time.month, time.day, time.hour, time.minute)
        except ValueError:
            self._add("DCF-DATE", f"no day {time.day} in month {time.month} of year {time.year}")
            return
        if when.isoweekday() != time.weekday:
            self._add("DCF-DATE", f"{when.date()} is weekday {when.isoweekday()}, not {time.weekday}")
            good = False
        if not good or b[17] == b[18]:
            return
        utc = when - dt.timedelta(hours=2 if time.cest else 1)
        if before is not None:
            old, old_utc = before
            if utc - old_utc != dt.timedelta(minutes=1):
                self._add("DCF-NEXT", f"{when} after UTC {old_utc}")
            elif time.cest != old.cest and (not old.change or time.minute):
                self._add("DCF-NEXT", f"change of zone at minute {time.minute}, A1 before = {int(old.change)}")
        self._before = time, utc
