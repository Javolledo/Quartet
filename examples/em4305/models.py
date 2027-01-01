"""The other ends, written from the data sheet EM4205/4305 (4205-4305-DS-01, version 6.0) and not from the programs.

They see only wires: `coil`, the field as a square wave that stands still while the reader stops the field, and `mod`, 1
while the modulator of the tag is on."""
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First
from common import delay

GOOD, ERROR = "00001010", "00000001"
CODES = {"001": "login", "010": "write", "100": "read", "110": "protect", "101": "disable"}


def now():
    return get_sim_time("ns")


def parity(text):
    return str(text.count("1") % 2)


def text_of(value, count=32):
    return "".join(str(value >> i & 1) for i in range(count))


def value_of(text):
    return int(text[::-1], 2)


def table12(value):
    """The data field of 45 bits, as text, first bit on the wire first."""
    rows = [text_of(value)[i:i + 8] for i in range(0, 32, 8)]
    return "".join(row + parity(row) for row in rows) + "".join(parity(column) for column in zip(*rows)) + "0"


def untable12(text):
    rows = [text[i:i + 8] for i in range(0, 36, 9)]
    value = value_of("".join(rows))
    return value, text == table12(value)


class FieldStop(Exception):
    pass


class PowerOff(Exception):
    pass


class TagModel:
    """An EM4305 with its memory. config in words[4].

    tmono_ns: 20 to 60 us. ring: periods in which the coil still swings after a field stop (quality factor).
    lag_ns, jitter: what the demodulator of the front end adds. invert: its output is low for modulator on.
    report: gets AFTER-ANSWER if the reader stops the field before the last bit of an answer has ended, because only
    then the tag is in default read again (pages 8 and 10)."""

    def __init__(self, coil, demod, words, tmono_ns=40_000, ring=0, lag_ns=(0, 0), jitter=None, invert=False, spoil=None,
                 report=None):
        self.coil, self.demod, self.words = coil, demod, dict(words)
        self.tmono_ns, self.ring, self.lag_ns, self.jitter = tmono_ns, ring, lag_ns, jitter
        self.invert, self.spoil = invert, spoil
        self.commands, self.garbage = [], 0
        self.report, self.end = report, None            # when the last bit of an answer ends, infinite until it is known
        self.pauses = []                                # periods from there to the next field stop
        self.level, self.login, self.last = 0, False, None
        self.period = 8000.0
        self.tasks = []
        demod.drive(int(invert))

    def modulate(self, level):
        if level == self.level:
            return
        self.level = level
        lag = self.lag_ns[level] + (self.jitter.uniform(0, 2000) if self.jitter else 0)
        self.tasks = [t for t in self.tasks if not t.done()] + [cocotb.start_soon(self._move(lag, level))]

    async def _move(self, lag, level):
        await delay(lag + 1)
        self.demod.drive(level ^ self.invert)

    async def clock(self):
        """The next period of the field, or FieldStop after tMONO without one."""
        edge = self.coil.rising()
        if await First(edge, delay(1.6 * self.period)) is edge:
            self.period = min(now() - self.last, 11_000)
            self.last = now()
            self.rung = 0
            return
        if self.rung < self.ring:                       # the coil still swings
            self.rung += 1
            await delay(1)
            return
        edge = self.coil.rising()
        left = self.last + (self.ring + 0.5) * self.period + self.tmono_ns - now()
        if left > 0 and await First(edge, delay(left)) is edge:
            self.last = now()
            self.rung = 0
            return
        raise FieldStop

    async def clocks(self, count):
        for _ in range(count):
            await self.clock()

    async def back(self):
        edge = self.coil.rising()
        if await First(edge, delay(2_500_000)) is not edge:
            raise PowerOff
        self.last, self.rung = now(), 0

    async def run(self):
        while True:
            await self.coil.rising()
            self.last, self.rung, self.login = now(), 0, False
            try:
                await self.powered()
            except PowerOff:
                self.modulate(0)

    async def powered(self):
        stopped = False
        try:
            await self.clocks(412)                      # tPU
        except FieldStop:
            stopped = True
        self.half = 0
        while True:
            try:
                if not stopped:
                    await self.default_read()
                stopped = False
                await self.back()
                if await self.bit() == "0":
                    await self.command()
                else:
                    self.garbage += 1
            except FieldStop:
                stopped = True
                if self.end is not None:
                    self.pauses.append((self.last + self.period - self.end) / self.period)
                    if self.report:
                        self.report.at_least("AFTER-ANSWER", self.pauses[-1], 0)
                    self.end = None

    # -- forward link: 16 periods MOD_OFF, 16 MOD_ON
    async def bit(self):
        self.modulate(0)
        try:
            await self.clocks(16)
            self.modulate(1)
            await self.clocks(16)
            self.modulate(0)
            return "1"
        except FieldStop:
            self.modulate(0)
            await self.back()
            return "0"

    async def bits(self, count):
        return "".join([await self.bit() for _ in range(count)])

    async def command(self):
        code = await self.bits(4)
        name = CODES.get(code[:3])
        if name is None or parity(code) != "0":
            self.garbage += 1
            return
        address, value, right = None, None, True
        if name in ("read", "write"):
            field = await self.bits(7)
            address = value_of(field[:4])
            right = parity(field) == "0" and field[4:6] == "00"
        if name != "read":
            value, good = untable12(await self.bits(45))
            right &= good
        self.half = 0
        verdict, wait = self.judge(name, address, value) if right else (False, 73)
        if self.spoil == "verdict":
            verdict = not verdict
        self.commands.append((name, address, value, verdict))
        if name == "disable" and verdict:
            while True:
                try:
                    await self.clocks(1000)
                except FieldStop:
                    await self.back()
        self.end = float("inf")
        await self.clocks(wait - 32)
        if verdict and name == "write":
            self.words[address] = value
        if verdict and name == "protect":
            self.words[14] |= value & 0x7FFF
        await self.clocks(32 - (self.words[4] & 0x3F) - 1)
        await self.encode(GOOD if verdict else ERROR)
        if verdict and name == "read":
            answer = table12(self.words[address])
            if self.spoil == "parity":
                answer = answer[:20] + str(1 - int(answer[20])) + answer[21:]
            if self.spoil == "short":
                await self.encode(answer[:20])
                self.modulate(0)
                await self.clocks(1000)
            await self.encode(answer)
        self.end = self.last + ((self.words[4] & 0x3F) + 1) * self.period       # its last half bit begins now

    def judge(self, name, address, value):
        config = self.words[4]
        if name == "login":
            self.login = self.login or value == self.words[2]
            return value == self.words[2], 73                           # tPP
        if name == "read":
            return address != 2 and (address < 2 or self.login or not config >> 18 & 1), 73
        if name == "disable":
            return bool(config >> 23 & 1) and value == 0xFFFFFFFF, 73
        free = self.login or not config >> 20 & 1
        protection = self.words.get(14, 0)
        if name == "protect":
            return free and not protection >> 14 & 1, 1705              # tPC + tPR
        free &= address not in (1, 14, 15) and not protection >> address & 1 and (self.login or address != 2)
        return free, 1352 if free else 73                               # tPC + tWEE

    # -- return link
    async def encode(self, text):
        """Each half bit first waits for the end of the one before."""
        config = self.words[4]
        half = (config & 0x3F) + 1
        early = {0: 0, 1: half // 2, 2: half // 4, 3: 0}[config >> 12 & 3]
        if half == 20 and early:
            early = {10: 16, 5: 8}[early]
        for bit in text:
            if config >> 6 & 1:
                levels = [int(bit), 1 - int(bit)]
            else:
                levels = [1 - self.half, self.half if bit == "0" else 1 - self.half]
            for level in levels:
                # a rise comes `early` before the start of its half bit, so the half bit before ends with it
                await self.clocks(half - early)
                if level:
                    self.modulate(1)
                await self.clocks(early)
                self.modulate(level)
                self.half = level

    def message(self):
        config = self.words[4]
        if config >> 26 & 1:
            return text_of(self.words[5]) + text_of(self.words[6], 16) + text_of(self.words[7], 16)
        return "".join(text_of(self.words[n]) for n in range(5, (config >> 14 & 15) + 1))

    async def default_read(self):
        if self.words[4] >> 24 & 1:                                     # reader talks first
            await self.clocks((self.words[4] & 0x3F) + 1)
            self.modulate(0)
            while True:
                await self.clocks(1000)
        while True:
            await self.encode(self.message())


class FieldWatch:
    """Reads the field like a second tag or a logic analyser, and checks the recommended times of the reader.

    frames: the bits of each command, without the ones at its end: no stop follows them."""

    def __init__(self, coil, report, carrier=125_000, ppm=200):
        self.coil, self.report, self.period, self.ppm = coil, report, 1e9 / carrier, ppm
        self.frames = []

    async def run(self):
        last, on, first = None, 0, True                 # periods of field since the last stop
        while True:
            await self.coil.rising()
            time = now()
            if last is None or time - last > 300 * self.period:         # the field was off
                on, first = 0, True
            elif time - last < 1.5 * self.period:
                if on == 1 and first:                                   # the field may come on inside a period
                    first = False
                    last, on = time, 2
                    continue
                error = abs(time - last - self.period) - 17             # the clock of the chip is inside the measure
                self.report.at_most("PERIOD", error, self.period * self.ppm * 1e-6)
            else:
                off = (time - last) / self.period - 1
                if off > 40:
                    self.report.at_least("FIRST-STOP", off, 54.9)
                    self.frames.append("")
                else:
                    self.report.at_least("STOP", off, 13.9)
                    self.report.at_most("STOP", off, 30)
                    self.report.at_least("ON", on % 32, 17)
                    self.report.at_most("ON", on % 32, 19)
                    if self.frames:
                        self.frames[-1] += "1" * (on // 32) + "0"
                on = 0
            on += 1
            last = time


class ReaderModel:
    """A reader: a field with an oscillator of its own, its stops, and a decoder that samples the line of the tag."""

    def __init__(self, coil, mod, carrier=125_000, zero=(18, 23), stop=55, rest=0, jitter=None):
        self.coil, self.mod, self.period = coil, mod, 1e9 / carrier
        self.zero, self.stop, self.rest, self.jitter = zero, stop, rest, jitter
        self.orders, self.on, self.count, self.edges = [], False, 0, []
        coil.drive(rest)

    async def run(self):
        """One period after another: field while on, and the stops that are in the list."""
        while True:
            field = self.on
            if self.orders:
                field = self.orders[0][0]
                self.orders[0][1] -= 1
                if not self.orders[0][1]:
                    self.orders.pop(0)
            half = self.period / 2 + (self.jitter.uniform(-300, 300) if self.jitter else 0)
            if field:
                self.coil.drive(1)
            await delay(half)
            self.coil.drive(0 if field else self.rest)
            await delay(self.period - half)
            self.count += 1

    async def watch(self):
        while True:
            await self.mod.change()
            self.edges.append((now(), self.mod.read()))

    async def power(self, on, periods=430):
        self.on = on
        await delay(periods * self.period)

    async def send(self, text):
        self.orders.append([False, self.stop])
        for bit in text:
            self.orders += [[True, 32]] if bit == "1" else [[True, self.zero[0]], [False, self.zero[1]]]
        while self.orders:
            await delay(self.period / 2)
        while self.edges and self.mod.read():           # a last 1 ends with the modulator on
            await delay(self.period / 2)
        await delay(8 * self.period)
        self.edges.clear()
        self.sent = now() - 8 * self.period

    def level(self, time):
        before = [level for when, level in self.edges if when <= time]
        return before[-1] if before else 0

    async def answer(self, count, rate=32, code="biphase", early=0, timeout_ns=20_000_000):
        """The preamble and `count` bits more, or None if nothing comes. Samples both halves of each bit."""
        end = now() + timeout_ns
        while not self.edges:
            if now() > end:
                return None
            await delay(self.period)
        bit = rate * self.period
        start = self.edges[0][0] + early * self.period - (bit / 2 if code == "manchester" else 0)
        self.pause = start - self.sent
        await delay(max(start + (8 + count) * bit - bit / 8 - now(), 1))
        text, before = "", 0
        for i in range(8 + count):
            # soon in each half, because the rise after it may come up to 16 of 20 periods early
            first, second = self.level(start + (i + 0.06) * bit), self.level(start + (i + 0.56) * bit)
            if code == "manchester":
                text += str(first) if first != second else "?"
            else:
                text += "?" if first == before else "0" if first != second else "1"
            before = second
        return text

    async def ask(self, name, address=None, value=None, count=0, spoil=None, **code):
        digits = next(k for k, v in CODES.items() if v == name)
        text = "0" + digits + parity(digits)
        if address is not None:
            field = text_of(address, 4) + "00"
            text += field + parity(field)
        if value is not None:
            text += table12(value)
        if spoil is not None:
            text = text[:spoil] + str(1 - int(text[spoil])) + text[spoil + 1:]
        await self.send(text)
        return await self.answer(count, **code)
