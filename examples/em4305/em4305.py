"""EM4205 and EM4305 tags (125 kHz): the set-up of the chip as reader or as tag, and the code of the host computer.

A word has 32 bits and travels with its lowest bit first. Everything is a number, as in the tables of the data sheet."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).parent
PINS = {"reader": ("uo0", "uio1"), "tag": ("uio2", "uo0")}

# Command codes with their parity bit, the first bit on the wire lowest
LOGIN, WRITE, READ, PROTECT, DISABLE = 0xC, 0xA, 0x9, 0x3, 0x5
NAMES = {LOGIN: "login", WRITE: "write", READ: "read", PROTECT: "protect", DISABLE: "disable"}
PASSWORD_WORD, CONFIG_WORD, FIRST_WORD = 2, 4, 5
RATES = (8, 16, 32, 40, 64)             # periods of the field in a bit of the tag
CODES = ("manchester", "biphase")
ANSWER_BITS = 45                        # 4 rows of 8 bits and parity, the column parity and a 0
ACCEPTED = 0x50                         # 00001010
DELIVERED = {0: 0x200 << 9 | 2 << 5 | 9 << 1, CONFIG_WORD: 0x0002008F, 14: 0x8000}

# Words of the page of the reader, as in reader.s
GO, DONE, BITS, WANTED, STATUS, GOT, SHORT = range(7)
EARLY, BIPHASE, INVERT, PATIENCE, DEAF, STOP, PERIOD = 9, 10, 11, 12, 13, 14, 18
FRAME, RESULT = 24, 32
MAX_LISTEN = 1024
# Periods of the field: first field stop, a 1, and the two parts of a 0 (data sheet, page 9)
TIMES = (55, 32, 18, 23)
DEAF_PERIODS = 16
TXEN, FABEN, TXSYNC, FIELD_ON = 1, 0x80, 0x1000, 0x10

# Words of the page of the tag, as in tag.s
COUNT, EEPROM, RECORDS, N_RECORDS = 6, 32, 128, 16
TAIL = 80
TMONO_US, OFF_US = 40, 2_000
# Periods: power-up 3.3 ms, pause 586 us, write 1.48 + 9.34 ms, protect 1.48 + 12.16 ms, all at 125 kHz
TAG_TIMES = (412, 73, 1352, 1705)

Command = namedtuple("Command", "name address data accepted")


class Em4305Error(Exception):
    pass


class NoAnswer(Em4305Error):
    """Silence: no tag, or one that took the command for noise."""


class Refused(Em4305Error):
    """The tag sent its error pattern: protected, login needed, or wrong parity."""


class BadAnswer(Em4305Error):
    """An answer with a wrong parity or a wrong interval."""


def configuration(code="biphase", rate=32, last=8, delayed=0, read_login=False, write_login=False, disable=False,
                  reader_first=False, pigeon=False):
    """Word 4. last: last word of the default read, 5 to 13. delayed: 0, 4 or 8, the part of a bit (Delayed ON)."""
    if code not in CODES or rate not in RATES or not FIRST_WORD <= last <= 13 or delayed not in (0, 4, 8):
        raise ValueError("the tag does not have this configuration")
    return (rate // 2 - 1 | 1 << 6 + CODES.index(code) | {0: 0, 4: 1, 8: 2}[delayed] << 12 | last << 14
            | bool(read_login) << 18 | bool(write_login) << 20 | bool(disable) << 23 | bool(reader_first) << 24
            | bool(pigeon) << 26)


def add(board, *, role="reader", cluster=0, threads=(0,), unit=None, group=0, pins=None, hz=60_000_000,
        carrier=125_000, times=TIMES, words=None):
    """Puts a reader or a tag on one thread.

    reader   pins: (coil driver, demodulated signal) and perhaps (MOD), for a front end with its own oscillator. The
             first may then be None. carrier: the field in Hz. times: first field stop, a 1, a 0 on and off, in periods.
             Uses a line unit, by default the one of the thread. The field is on from the load
    tag      pins: (field as a clock, load modulator). words: {number: 32 bits} of the memory, above a new EM4305"""
    thread, = threads
    pins = PINS[role] if pins is None else pins
    if role == "tag":
        return _add_tag(board, cluster, thread, group, pins, hz, words or {})
    unit = thread // 2 if unit is None else unit
    period = round(hz / carrier)
    if not 99_900 <= carrier <= 150_100 or period > 4095:
        raise ValueError("a field of 100 to 150 kHz")
    if min(times) < 1:
        raise ValueError("every time has at least one period")
    source = (HERE / "reader.s").read_text()
    if unit != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "reader.s"), pins={"DEMOD": pins[1]})
    data = {word: 0 for word in range(FRAME)}
    data.update({STOP + i: value for i, value in enumerate(times)})
    data.update({DEAF: DEAF_PERIODS * period, PERIOD: period})
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "reader.v", ctrl=TXEN | FABEN | TXSYNC,
                    txc=FIELD_ON, div=period)
    for line, pin in enumerate((pins[0], *pins[2:])):
        if pin is not None:
            board.pin(pin, line=(unit, line), enable="always", group=group, cluster=cluster)
    return program


def _add_tag(board, cluster, thread, group, pins, hz, words):
    memory = {**DELIVERED, **words}
    if not set(memory) <= set(range(16)):
        raise ValueError("words 0 to 15")
    coil, mod = pins
    program = assemble((HERE / "tag.s").read_text(), str(HERE / "tag.s"), pins={"COIL": coil, "MOD": mod})
    if thread == 3:
        raise ValueError("the program of the tag needs two pages: threads 0 to 2, with the next one free")
    up, pause, write, protect = TAG_TIMES
    data = {word: 0 for word in range(RECORDS + 4 * N_RECORDS)}
    data.update(enumerate((round(TMONO_US * hz / 1e6), OFF_US // TMONO_US, up, pause, write - TAIL, protect - TAIL)))
    for number, value in memory.items():
        data[EEPROM + 2 * number], data[EEPROM + 2 * number + 1] = value & 0xFFFF, value >> 16
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.pin(mod, enable="always", idle=0, group=group, cluster=cluster)
    return program


def rows(value):
    """The 45 bits of a 32-bit word: four rows with even parity, the parity of the columns, and a 0."""
    data = [value >> 8 * i & 0xFF for i in range(4)]
    bits = []
    for byte in data:
        bits += _bits(byte, 8) + [byte.bit_count() & 1]
    return bits + _bits(data[0] ^ data[1] ^ data[2] ^ data[3], 8) + [0]


def frame(command, address=None, data=None):
    """The bits of a command: a 0, the code, and the arguments that it has."""
    bits = [0] + _bits(command, 4)
    if address is not None:
        bits += _bits(address, 6) + [address.bit_count() & 1]
    return bits if data is None else bits + rows(data)


def _bits(value, count):
    return [value >> i & 1 for i in range(count)]


def _number(bits):
    return sum(bit << i for i, bit in enumerate(bits))


class Reader:
    """The host side of the reader. thread, unit and cluster as given to add(). Waits until a tag in the field is ready."""

    def __init__(self, link, *, thread=0, unit=None, cluster=0, hz=60_000_000, code="biphase", rate=32, delayed=0,
                 invert=False, power_up_ms=4):
        """code, rate, delayed: what the tag has in its configuration word. invert: the demodulated signal is low while
        the modulator is on. That matters only for delayed and for listen() with Manchester."""
        self.link, self.cluster, self.hz, self.power_up_ms = link, cluster, hz, power_up_ms
        self.page = isa.data_address(thread)
        self.unit = isa.lu_address(thread // 2 if unit is None else unit, "TXC")
        self.period = self._get(PERIOD)
        self.number = self._get(DONE)
        self.link.write(cluster, self.page + INVERT, int(invert))
        self.decode(code, rate, delayed)
        self.field(True)

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _units(self, ms):
        return -(-round(ms * self.hz) // (1000 * 65536)) + 1

    def _time(self):
        return self.link.read_word(self.cluster, isa.sys_address("TIMEH"))

    def _rest(self, ms):
        units, since = self._units(ms), self._time()
        while (self._time() - since) & 0xFFFF < units:
            pass

    def decode(self, code, rate, delayed=0):
        """What the tag sends from now on."""
        configuration(code, rate, delayed=delayed)                      # checks them
        self.using = code, rate, delayed
        self.rate, half = rate, rate * self.period // 2
        early = 0 if not delayed else {4: 16, 8: 8}[delayed] * self.period if rate == 40 else 2 * half // delayed
        self.link.write(self.cluster, self.page + SHORT, [half // 2, half * 3 // 2, half * 3, early, CODES.index(code)])

    def field(self, on):
        """Off: the tag forgets its login. On: waits for its power-up."""
        self.link.write(self.cluster, self.unit, FIELD_ON if on else 0)
        self.on = on
        self._rest(self.power_up_ms)

    def _run(self, bits, wanted, ms):
        """Sends the bits, if any, and returns (status, the bits that came back)."""
        if not self.on:
            self.field(True)
        words = [_number(bits[i:i + 16]) for i in range(0, len(bits), 16)]
        ms += 6 * 1000 * self.rate * self.period / self.hz              # the preamble, up to its first 1
        self.link.write(self.cluster, self.page + PATIENCE, self._units(ms))
        if words:
            self.link.write(self.cluster, self.page + FRAME, words)
        self.link.write(self.cluster, self.page + BITS, [len(bits), wanted])
        self.number = (self.number + 1) & 0xFFFF
        self.link.write(self.cluster, self.page + GO, self.number)
        longest = ms + 1000 * self.period / self.hz * (60 * len(bits) + 150 + self.rate * (wanted + 8)) + 5
        since, units = self._time(), self._units(longest)
        while self._get(DONE) != self.number:
            if (self._time() - since) & 0xFFFF > units:
                raise Em4305Error("no answer of the thread: is it running?")
        status, got = self.link.read(self.cluster, self.page + STATUS, 2)
        if status == 3 and bits:                                        # the tag may go on: the longest answer at RF/64
            self._rest(1000 * (8 + wanted) * RATES[-1] * self.period / self.hz)
        words = self.link.read(self.cluster, self.page + RESULT, (got + 15) // 16) if got else []
        if got % 16:
            words[-1] >>= 16 - got % 16
        return status, [words[i // 16] >> i % 16 & 1 for i in range(got)]

    def send(self, command, address=None, data=None, *, ms=3):
        """Sends one command and returns the bits after the preamble of the answer: 45 for READ, none for the others."""
        status, bits = self._run(frame(command, address, data), ANSWER_BITS if command == READ else 0, ms)
        name = NAMES.get(command, str(command))
        if status == 1:
            raise Refused("the tag refuses `%s`" % name)
        if status == 2:
            raise NoAnswer("no answer to `%s`" % name)
        if status:
            raise BadAnswer("the answer to `%s` breaks off after %d bits" % (name, len(bits)))
        return bits

    def read(self, address):
        """The 32 bits of a word."""
        bits = self.send(READ, address)
        value = sum(_number(bits[9 * i:9 * i + 8]) << 8 * i for i in range(4))
        if bits != rows(value):
            raise BadAnswer("parity of word %d: %s" % (address, "".join(map(str, bits))))
        return value

    def write(self, address, value):
        """A new configuration word counts at once: the tag already answers with it, and decode() follows here. If the
        tag refuses it, the error pattern has the old code: that is NoAnswer, and the old code goes on."""
        before = self.using
        if address == CONFIG_WORD:
            code = CODES[1] if value & 0x80 else CODES[0]
            self.decode(code, 2 * (value & 0x3F) + 2, {0: 0, 1: 4, 2: 8, 3: 0}[value >> 12 & 3])
        try:
            self.send(WRITE, address, value, ms=20)
        except Em4305Error:
            if self.using != before:
                self.decode(*before)
            raise

    def write_bytes(self, address, data):
        """Whole words from `address` on, four bytes each. They travel in this order, the lowest bit of each first."""
        if len(data) % 4:
            raise ValueError("a word has 4 bytes")
        for i in range(0, len(data), 4):
            self.write(address + i // 4, int.from_bytes(bytes(data[i:i + 4]), "little"))

    def read_bytes(self, address, count):
        """`count` bytes of the words from `address` on."""
        words = [self.read(address + i) for i in range((count + 3) // 4)]
        return b"".join(word.to_bytes(4, "little") for word in words)[:count]

    def login(self, password):
        """Lasts until the field goes off."""
        self.send(LOGIN, data=password)

    def protect(self, bits):
        """Bit n protects word n for ever, bit 14 the protection itself. What is protected stays so."""
        self.send(PROTECT, data=bits, ms=25)

    def disable(self):
        """Silences the tag until the field goes off. Its silence is the answer, so check it with read()."""
        try:
            self.send(DISABLE, data=0xFFFFFFFF)
        except NoAnswer:
            pass

    def listen(self, count):
        """`count` bits of the default read, which has no mark: the message repeats and begins anywhere."""
        if not 0 < count <= MAX_LISTEN:
            raise ValueError("1 to %d bits" % MAX_LISTEN)
        status, bits = self._run([], count, 40)
        if status == 2:
            raise NoAnswer("no default read: no tag, or it waits for commands")
        if status:
            raise BadAnswer("the default read breaks off after %d bits" % len(bits))
        return bits


class Tag:
    """The host side of the tag. thread and cluster as given to add()."""

    def __init__(self, link, *, thread=0, cluster=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)
        self.seen = 0

    def word(self, number):
        """A word of the memory, as the reader left it."""
        low, high = self.link.read(self.cluster, self.page + EEPROM + 2 * number, 2)
        return high << 16 | low

    def set_word(self, number, value):
        """Changes the memory while the tag runs. The default read may send one half old and one new. A new
        configuration counts from the next power-up or write command."""
        self.link.write(self.cluster, self.page + EEPROM + 2 * number, [value & 0xFFFF, value >> 16])

    def received(self):
        """The commands since the last call, oldest first, at most the last 16: Command(name, address, data, accepted).
        address and data are None if the command has none. One with a wrong code is not a command."""
        count = self.link.read_word(self.cluster, self.page + COUNT)
        new = min((count - self.seen) & 0xFFFF, N_RECORDS)
        self.seen, result = count, []
        for index in range(count - new, count):
            what, address, low, high = self.link.read(self.cluster, self.page + RECORDS + 4 * (index % N_RECORDS), 4)
            code = what >> 4 & 0xF
            result.append(Command(NAMES[code], address if code in (READ, WRITE) else None,
                                  high << 16 | low if code != READ else None, what >> 8 != 0x80))
        return result
