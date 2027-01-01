"""DCF77, as the side that gives the time or the one that takes it: the set-up of the chip, and the code of the host."""
import datetime
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).parent

# Words of the page of the thread, as in send.s and receive.s
HEAD, TAIL, TICK = 0, 1, 2
TICKS, FIRST, TX_ZERO, TX_ONE, QUIET = 3, 4, 5, 6, 7
FILTER, SHORTEST, ZERO, ONE, LONGEST, SECOND_MIN, SECOND_MAX, GAP_MIN, GAP_MAX, SILENCE = range(3, 13)
LOST, BITS = 15, 24
RING, SEND_SIZE, RECEIVE_SIZE, LONG = 128, 32, 16, 1 << 60

# What the receiver accepts, in milliseconds. The pulses of receiver modules have 60 to 130 ms for a 0 and 160 to 235
# for a 1 (data sheets of the Meinberg RU226 and the Atmel T4227). What lies between 0 and 1 could be either.
RECEIVE_MS = {FILTER: 10, SHORTEST: 40, ZERO: 140, ONE: 150, LONGEST: 260, SECOND_MIN: 850, SECOND_MAX: 1150,
              GAP_MIN: 1800, GAP_MAX: 2200, SILENCE: 1500}
SLOWEST_TICKS, FASTEST_TICKS = 200, 2000        # of a second, if the clock of the chip allows it
TICK_CLOCKS = 300                               # the programs need less, in each tick
NOISE, WIDTH, EXTRA = 1, 2, 4


class Dcf77Error(Exception):
    pass


class Minute(namedtuple("Minute", "year month day hour minute cest info call change leap weekday",
                        defaults=(False, 0, False, False, False, None))):
    """What the pulses of one minute say: the time of the next one. year: 0 to 99. cest: summer time. info: bits 1 to
    14, bit 1 in bit 0. call: bit 15. change: the time zone changes at the end of this hour. leap: a leap second comes
    at the end of this hour. weekday: 1 is Monday, and None takes it from the date, in 2000 to 2099."""


Received = namedtuple("Received", "minute errors bits begins_in")
Received.__doc__ = """minute: a Minute, or None if the pulses are not all there. errors: empty if everything is right.
bits: 0 and 1, as they came. begins_in: seconds from now to the start of the minute that it tells, below 0 if that has
passed. It is right up to 60 s after that, at 60 MHz."""


def _bcd(value, width):
    return [(value // 10 << 4 | value % 10) >> i & 1 for i in range(width)]


def _number(bits):
    """(value, whether both digits are below 10) of bits in BCD, the lowest first."""
    value = sum(bit << i for i, bit in enumerate(bits))
    return (value >> 4) * 10 + (value & 15), value & 15 < 10 and value >> 4 < 10


def encode(minute):
    """The 59 bits of a Minute, or 60 if a leap second comes at its end."""
    m = minute
    try:
        date = datetime.date(2000 + m.year, m.month, m.day)
        datetime.time(m.hour, m.minute)
    except ValueError as error:
        raise Dcf77Error("%s: %r" % (error, m)) from None
    if not 0 <= m.year <= 99 or not 0 <= m.info < 1 << 14 or m.weekday not in (None, *range(1, 8)):
        raise Dcf77Error("year, info or weekday out of range: %r" % (m,))
    cest = bool(m.cest)
    bits = [0] + [m.info >> i & 1 for i in range(14)]
    bits += [int(bool(flag)) for flag in (m.call, m.change, cest, not cest, m.leap)] + [1]
    for part in (_bcd(m.minute, 7), _bcd(m.hour, 6),
                 _bcd(m.day, 6) + _bcd(m.weekday or date.isoweekday(), 3) + _bcd(m.month, 5) + _bcd(m.year, 8)):
        bits += part + [sum(part) & 1]
    return bits + [0] * (m.leap and m.minute == 0)


def decode(bits):
    """(Minute or None, tuple of errors) of the bits of a minute. It does not compare the day of the week with the date,
    because the century is not sent."""
    if len(bits) not in (59, 60):
        return None, ("%d pulses" % len(bits),)
    errors = []

    def rule(good, name):
        if not good:
            errors.append(name)
    rule(bits[0] == 0, "start of the minute")
    rule(bits[17] != bits[18], "time zone")
    rule(bits[20] == 1, "start of the time")
    for name, first, last in (("minute", 21, 28), ("hour", 29, 35), ("date", 36, 58)):
        rule(sum(bits[first:last + 1]) % 2 == 0, name + " parity")
    (minute, a), (hour, b), (day, c), (month, d), (year, e) = [
        _number(bits[first:end]) for first, end in ((21, 28), (29, 35), (36, 42), (45, 50), (50, 58))]
    weekday = _number(bits[42:45])[0]
    rule(a and minute < 60, "minute")
    rule(b and hour < 24, "hour")
    try:
        datetime.date(2000 + year, month, day)
        rule(c and d and e, "date")
    except ValueError:
        rule(False, "date")
    rule(weekday, "weekday")
    leap = bool(bits[19])
    rule(len(bits) == 59 + (leap and minute == 0) and not any(bits[59:]), "leap second")
    info = sum(bit << i for i, bit in enumerate(bits[1:15]))
    return Minute(year, month, day, hour, minute, bool(bits[17]), info, bool(bits[15]), bool(bits[16]), leap,
                  weekday), tuple(errors)


def _ticks(hz):
    """How many ticks a second is divided into: 0.5 ms each if the clock allows it."""
    most = min(FASTEST_TICKS, hz // TICK_CLOCKS) // 100 * 100
    if most < SLOWEST_TICKS:
        raise ValueError("%d Hz: at least %d" % (hz, SLOWEST_TICKS * TICK_CLOCKS))
    while hz // most > 30_000:                      # a deadline has 15 bits
        most += 100
    return most


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=None, role="receive", hz=60_000_000, invert=False):
    """Puts one side of DCF77 on one thread. No line unit, unit is not used. role: "send" drives the pin, "receive"
    reads it. pins: one, uio0 to send and ui3 to receive if not given. invert: a pulse is low.
    hz: clocks of the chip in one second of DCF77. Give what you have measured, and the seconds are as exact. A smaller
    number makes everything faster in proportion, for a test."""
    thread, = threads
    if role not in ("send", "receive"):
        raise ValueError("role is send or receive")
    hz, sends = int(hz), role == "send"
    pin, = pins or (("uio0",) if sends else ("ui3",))
    ticks = _ticks(hz)
    data = {HEAD: 0, TAIL: 0, TICK: hz // ticks}
    if sends:
        program = assemble_file(str(HERE / "send.s"), pins={"DATA": pin})
        data.update({TICKS: ticks, FIRST: hz // ticks + hz % ticks, TX_ZERO: ticks // 10, TX_ONE: ticks // 5, QUIET: 0})
        board.pin(pin, group=group, cluster=cluster, invert=invert, idle=int(invert))
    else:
        program = assemble_file(str(HERE / "receive.s"), defines={"MARK": int(not invert)}, pins={"DATA": pin})
        data.update({word: round(ms * ticks / 1000) for word, ms in RECEIVE_MS.items()})
        data[FILTER] += 1                           # so that nothing below 10 ms is enough, also with long ticks
        data.update({word: 0 for word in (LOST, *range(BITS, BITS + 8))})   # a short minute does not fill them
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.interrupts(events=1 << 2 * thread, cluster=cluster)
    return program


class _Page:
    def __init__(self, link, *, thread=0, cluster=0, hz=60_000_000):
        self.link, self.cluster, self.hz = link, cluster, hz
        self.page, self.event = isa.data_address(thread), 1 << 2 * thread

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def _time(self):
        high = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
        while True:
            low = self.link.read_word(self.cluster, isa.sys_address("TIMEL"))
            again = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
            if again == high:
                return high << 16 | low
            high = again

    def _wait(self, ready, seconds, what):
        """seconds: of DCF77, since the last time that something moved."""
        before, passed = self._time(), 0
        while not ready():
            now = self._time()
            passed += (now - before) & 0xFFFFFFFF
            before = now
            if passed > seconds * self.hz:
                raise Dcf77Error(what)

    def _clear_event(self):
        self.link.write(self.cluster, isa.sys_address("HEV"), self.event)


class Dcf77Sender(_Page):
    """Role "send". thread, cluster and hz as given to add()."""

    def __init__(self, link, **place):
        super().__init__(link, **place)
        self.head = self._get(HEAD)

    def send(self, minutes):
        """Queues a list of Minute, one for each minute to send. If nothing was being sent, the lead mark goes at once
        and the first minute starts two seconds later; if something was, the new ones follow it without a gap.
        Waits only while 32 minutes are already queued."""
        self.send_bits([encode(minute) for minute in minutes])

    def send_bits(self, minutes):
        """The same with a list of lists of 59 or 60 bits, 0 or 1, that go as they are, also if they are no time."""
        minutes = [list(bits) for bits in minutes]
        if any(len(bits) not in (59, 60) or any(bit not in (0, 1) for bit in bits) for bits in minutes):
            raise Dcf77Error("a minute has 59 bits, or 60, each 0 or 1")
        for bits in minutes:
            value = sum(bit << i for i, bit in enumerate(bits)) | (LONG if len(bits) == 60 else 0)
            self._wait(lambda: self.waiting() < SEND_SIZE, 70, "nothing is being sent")
            self._clear_event()
            for i in range(4):
                self._put(RING + self.head % SEND_SIZE * 4 + i, value >> 16 * i & 0xFFFF)
            self.head = (self.head + 1) & 0xFFFF
            self._put(HEAD, self.head)

    def waiting(self):
        """How many minutes are queued, with the one that is being sent."""
        return (self.head - self._get(TAIL)) & 0xFFFF

    def flush(self):
        """Waits until all have been sent."""
        while self.waiting():
            left = self.waiting()
            self._wait(lambda: self.waiting() != left, 70, "nothing is being sent")


class Dcf77Receiver(_Page):
    """Role "receive". thread, cluster and hz as given to add()."""

    def __init__(self, link, **place):
        super().__init__(link, **place)
        self.delay = (self._get(FILTER) + 0.5) * self._get(TICK)       # of the filter

    def receive(self, count=None, timeout=130):
        """List of Received: what is there, or `count` of them. A minute is there 1.5 s after the start of its last
        pulse. timeout: seconds from one to the next before it gives up."""
        result = []
        while True:
            self._clear_event()
            head, tail = self._get(HEAD), self._get(TAIL)
            while tail != head:
                place = RING + tail % RECEIVE_SIZE * 8
                result.append(self._received([self._get(place + i) for i in range(8)]))
                tail = (tail + 1) & 0xFFFF
                self._put(TAIL, tail)
                if len(result) == count:
                    return result
            if count is None or len(result) >= count:
                return result
            self._wait(lambda: self._get(HEAD) != tail, timeout, "no minute comes")

    def _received(self, words):
        count, flags = words[4:6]
        bits = []
        for i in range(0, count, 16):
            size = min(16, count - i)
            bits += [words[i // 16] >> 16 - size + k & 1 for k in range(size)]
        minute, errors = decode(bits)
        errors += tuple(text for bit, text in ((NOISE, "disturbance"), (WIDTH, "width of a pulse"),
                                               (EXTRA, "too many pulses")) if flags & bit)
        since = (self._time() - (words[7] << 16 | words[6])) & 0xFFFFFFFF
        return Received(minute, errors, bits, 2 - (since + self.delay) / self.hz)

    def lost(self):
        """How many minutes found no room, because 16 waited to be taken."""
        return self._get(LOST)
