"""UART messages: the set-up of the chip, and the code of the host computer.

The settings are one dictionary. Those of the line: baud, data_bits, parity, stop_bits. Those that cut a received
message, which ends with the first that happens:

    start     b"" or 1 to 4 bytes that come first. What comes before them is thrown away and counted.
    end       b"" or 1 to 4 bytes
    length    None, a number of bytes, or a field: dict(at=2, size=1, order="big", add=3). at counts from the first
              byte of the message, size is 1 or 2, and the length of the message is the field plus add.
    timeout   None, or bit times of silence after a stop bit. At high rates it has a smallest value, see bank()
    pause     None, or bit times of silence, less than timeout. A longer one before a byte of the message does not end
              it: the message says paused. At least one character and 10 us under timeout, see bank()
    maximum   bytes

and crc (the last two bytes are the CRC of Modbus) and gap (bit times of silence after a message that is sent).
"""
import math
import sys
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).parent
FABRIC = HERE.parent / "uart" / "uart.v"
sys.path.append(str(HERE.parent / "uart"))
from uart import divider                    # the same line unit, so the same rates

LINE = dict(baud=115_200, data_bits=8, parity="none", stop_bits=1)
RULES = dict(start=b"", end=b"", length=None, timeout=None, pause=None, maximum=256, crc=False, gap=0)

# Presets.
def modbus_rtu(baud=19_200, parity="even"):
    """Modbus RTU, serial line specification V1.02. A character has 11 bits. A frame ends after 3.5 characters of
    silence, and a silence of more than 1.5 characters inside makes it bad: the message says paused. A sender leaves
    3.5 characters between frames. Above 19,200 baud both are times: 750 us and 1.75 ms."""
    t15, t35 = (750e-6 * baud, 1.75e-3 * baud) if baud > 19_200 else (16.5, 38.5)       # bit times
    # The frame ends a little early: a sender that leaves exactly 3.5 characters, with a fast clock, still is cut.
    return dict(baud=baud, parity=parity, stop_bits=2 if parity == "none" else 1, pause=t15,
                timeout=t35 - max(1, 4e-6 * baud), gap=t35, crc=True, maximum=256)


TEXT_LINES = dict(end=b"\r\n", maximum=256)
FIXED_LENGTH = dict(length=8)
# AA 55, one byte with the count of the data, the data, CR LF. CR LF inside the data ends the message, too.
FRAMED = dict(start=b"\xAA\x55", length=dict(at=2, size=1, order="big", add=5), end=b"\r\n", maximum=256)

PARITIES = ("none", "even", "odd")
TXEN, RXEN, FABEN = 1, 2, 0x80
RXNB_SHIFT, TAG_SHIFT = 8, 4
NO_PIN = 15                     # PSEL: constant 0

# Words of the page of the thread and of a bank, as in uart_messages.s
WANT, USED, SWITCHED, MSG_HEAD, MSG_TAIL, DATA_TAIL, TX_PTR, TX_N, DROPPED, MISSED, DATA_HEAD = range(11)
RBASE, REND, RSIZE, UNITBIT, TICK_WORD = range(18, 23)
QUEUE, QUEUE_SIZE = 64, 32
BANKS, BANK_WORDS = (128, 192), 56
(B_STOP, B_DATA, B_PAR, B_ODD, B_NSTART, B_SBIT, B_SERR, B_EBIT, B_FIXED, B_FEND, B_HMASK, B_LITTLE, B_VMIN, B_VMAX,
 B_ADD, B_MAX, B_FIRST, B_TICKS, B_BUSY, B_PAUSE, B_ODD_PAUSED, B_ODD_PLAIN) = range(22)
B_LOW, B_HIGH = 24, 40

TICK = 512
# Clocks from a received byte to the look at the line, less FIRST and the ticks: the instructions in between.
OVERHEAD = 49
# Clocks over `pause` before a silence may mark: when the thread is busy, it starts to count late.
PAUSE_SLACK = 70
# Fewest clocks from a byte to the look: before that, the thread may still be working on the byte and look late.
QUIET_MIN = 300
REASONS = {1: "end", 2: "length", 3: "timeout", 4: "maximum"}
PARITY, FRAMING, LOST, BAD_LENGTH, PAUSED = 0x10, 0x20, 0x40, 0x80, 0x4000

Port = namedtuple("Port", "thread unit cluster hz rx tx settings")
Message = namedtuple("Message", "data reason framing parity lost bad_length bad_crc paused")


def crc16(data):
    """CRC of Modbus. Over a message with its CRC, low byte first, it is 0."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    return crc


def complete(settings):
    """The settings with every key, checked."""
    unknown = set(settings) - set(LINE) - set(RULES)
    if unknown:
        raise ValueError("no such setting: %s" % ", ".join(sorted(unknown)))
    s = dict(LINE, **RULES)
    s.update(settings)
    s["start"], s["end"] = bytes(s["start"] or b""), bytes(s["end"] or b"")
    if s["data_bits"] not in (7, 8) or s["parity"] not in PARITIES or s["stop_bits"] not in (1, 2):
        raise ValueError("7 or 8 data bits, parity none, even or odd, 1 or 2 stop bits")
    if s["crc"] and s["data_bits"] != 8:
        raise ValueError("a CRC needs 8 data bits")
    first, length, maximum = len(s["start"]), s["length"], s["maximum"]
    if first > 4 or len(s["end"]) > 4:
        raise ValueError("start and end have 4 bytes at most")
    if any(byte >> s["data_bits"] for byte in s["start"] + s["end"]):
        raise ValueError("a start or end byte does not fit in the data bits")
    if not first < maximum <= 0xFFFF:
        raise ValueError("maximum is more than the start bytes and 65535 at most")
    if isinstance(length, dict):
        if set(length) - {"at", "size", "order", "add"} or length.get("size", 1) not in (1, 2):
            raise ValueError("a length field has at, size 1 or 2, order and add")
        if length.get("order", "big") not in ("big", "little") or not -0x8000 <= length.get("add", 0) <= 0x7FFF:
            raise ValueError("order is big or little, add fits in 16 bits")
        if not first <= length["at"] <= maximum - length.get("size", 1):
            raise ValueError("the length field is after the start bytes and inside maximum")
    elif length is not None and not first < length <= maximum:
        raise ValueError("a fixed length is more than the start bytes and maximum at most")
    if s["timeout"] is not None and s["timeout"] <= 0:
        raise ValueError("timeout is more than 0, or None")
    if s["pause"] is not None and (s["timeout"] is None or not 0 < s["pause"] < s["timeout"]):
        raise ValueError("pause is more than 0 and less than timeout, or None")
    if s["gap"] < 0:
        raise ValueError("gap is not negative")
    return s


class Line:
    """The registers of the line unit for the settings of the line, and the frames of it."""

    def __init__(self, s, hz):
        self.div, self.slow = divider(s["baud"], hz)        # slow: DIV is half a bit, see uart.v
        self.bit = self.div << self.slow                    # clocks
        self.mid = max(self.div // 2 - 1, 1)                # seeing the start edge takes one clock
        self.data_bits, self.parity = s["data_bits"], s["parity"]
        self.received = s["data_bits"] + (s["parity"] != "none") + 1
        self.bits = self.received + s["stop_bits"]          # start to last stop
        self.txc = self.bits - 1 | self.slow << TAG_SHIFT
        self.ctrl = TXEN | RXEN | FABEN | (self.received - 1) << RXNB_SHIFT

    def frame(self, byte):
        """Start, data, parity and stop bits, bit 0 first, and ones above for the stop bits."""
        word = byte & ((1 << self.data_bits) - 1)
        if self.parity != "none" and (bin(word).count("1") & 1) != (self.parity == "odd"):
            word |= 1 << self.data_bits
        word |= 0xFFFF & -(1 << self.received - 1)
        return word << 1 & 0xFFFF


def bank(s, hz):
    """The words of a bank for the settings."""
    line = Line(s, hz)
    words = [0] * BANK_WORDS
    parity = s["parity"] != "none"
    words[B_STOP] = 1 << (line.received - 1)
    words[B_DATA] = (1 << s["data_bits"]) - 1
    words[B_PAR] = (1 << (s["data_bits"] + 1)) - 1 if parity else 0
    words[B_ODD] = words[B_ODD_PLAIN] = int(s["parity"] == "odd")
    words[B_ODD_PAUSED] = words[B_ODD] | 0x400
    first, last = s["start"], s["end"]
    words[B_NSTART] = len(first)
    words[B_SBIT] = 1 << len(first) >> 1
    words[B_SERR] = ((1 << 2 * len(first)) - 1) << 4
    words[B_EBIT] = 1 << len(last) >> 1
    length = s["length"]
    if isinstance(length, dict):
        size, add = length.get("size", 1), length.get("add", 0)
        end = length["at"] + size
        low, high = max(0, end - add), min((1 << 8 * size) - 1, s["maximum"] - add)
        if low > high:
            low, high = 1, 0                                # no value fits: every message says so
        words[B_FEND], words[B_HMASK] = end, 0xFF if size == 2 else 0
        words[B_LITTLE] = int(size == 2 and length.get("order") == "little")
        words[B_VMIN], words[B_VMAX], words[B_ADD] = low, high, add & 0xFFFF
    elif length is not None:
        words[B_FIXED] = length
    words[B_MAX] = s["maximum"]
    if s["timeout"] is None:
        words[B_BUSY] = 0xFF08                              # STAT has its top bits set after the first byte
    else:
        # The look has to come when a byte that started in time shows in STAT: 1.5 bits after its start edge.
        clocks = round(s["timeout"] * hz / s["baud"]) + (s["stop_bits"] + 1) * line.bit - OVERHEAD
        if clocks < QUIET_MIN:
            least = math.ceil(10 * (QUIET_MIN + OVERHEAD - (s["stop_bits"] + 1) * line.bit) / line.bit) / 10
            raise ValueError("at this rate the timeout is %.1f bit times or more" % least)
        ticks = (clocks - 1) // TICK
        if ticks >= 0xFFFF:
            raise ValueError("the timeout is too long")
        first_clocks = clocks - ticks * TICK
        words[B_FIRST], words[B_TICKS], words[B_BUSY] = first_clocks, ticks + 1, 0x0F08
        if s["pause"] is not None:
            # From byte to byte there is the silence and one character. The silence marks from the first deadline on
            # that is later than that: deadline i is at FIRST + i * TICK, and at it the count comes to ticks - i.
            longest = round(s["pause"] * hz / s["baud"]) + line.bits * line.bit + PAUSE_SLACK
            deadline = max(0, -(-(longest - first_clocks) // TICK))
            if deadline >= ticks:
                raise ValueError("pause is one character and %d us under timeout, or more"
                                 % math.ceil((TICK + PAUSE_SLACK) * 1e6 / hz))
            words[B_PAUSE] = ticks - deadline
    for nibble in range(16):
        for table, shift in ((B_LOW, 0), (B_HIGH, 4)):
            words[table + nibble] = (sum(1 << i for i, b in enumerate(first) if b >> shift & 15 == nibble)
                                     | sum(16 << i for i, b in enumerate(last) if b >> shift & 15 == nibble))
    return words


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0", "ui3"), hz=60_000_000, rx=None, tx=None,
        **settings):
    """Puts the UART on one thread and one line unit. pins: (tx, rx). settings: see the top of this file.
    rx: (address, words) of the ring of received bytes, words a power of two. tx: the same for the message to send.
    Without them the ring takes the two pages of the other two threads, and tx the page of the partner."""
    if len(threads) != 1 or threads[0] not in range(4):
        raise ValueError("threads is one thread, 0 to 3")
    thread, = threads
    unit = thread // 2 if unit is None else unit
    if unit not in (0, 1):
        raise ValueError("unit is 0 or 1")
    if len(pins) != 2 or pins[1] not in isa.READ_PINS:
        raise ValueError("pins is (tx, rx), and rx one of %s" % " ".join(isa.READ_PINS))
    rx = rx or (0x200 if thread < 2 else 0, 512)
    tx = tx or ((thread ^ 1) * isa.PAGE_WORDS, 256)
    s = complete(settings)
    line = Line(s, hz)
    address, size = rx
    if size & (size - 1) or not s["maximum"] - len(s["start"]) <= size:
        raise ValueError("the ring has a power of two of words, and room for the longest message")
    tx_pin, rx_pin = pins

    source = (HERE / "uart_messages.s").read_text()
    if unit != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "uart_messages.s"))
    base = isa.data_address(thread, BANKS[0])
    data = dict.fromkeys(range(TICK_WORD + 1), 0)          # no word may be read before it is written
    data.update({WANT: base, USED: base, RBASE: address, REND: address + size, RSIZE: size, UNITBIT: 1 << unit,
                 TICK_WORD: TICK})
    data.update({BANKS[0] + i: word for i, word in enumerate(bank(s, hz))})
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.memory(address, size=size, group=group, cluster=cluster)
    board.memory(tx[0], size=tx[1], group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=FABRIC, ctrl=line.ctrl, txc=line.txc, div=line.div,
                    mid=line.mid, psel=isa.READ_PINS.index(rx_pin) | NO_PIN << 4 | NO_PIN << 8 | NO_PIN << 12)
    board.pin(tx_pin, line=(unit, 0), enable="always", group=group, cluster=cluster, idle=1)
    return Port(thread, unit, cluster, hz, rx, tx, s)


class Messages:
    """The host side. port is what add() returned."""

    def __init__(self, link, port, patience=1000):
        """patience: how long without progress before TimeoutError, in units of 65536 clocks of the chip
        (1.1 ms at 60 MHz)."""
        self.link, self.port, self.patience = link, port, patience
        self.page = isa.data_address(port.thread)
        self.settings = port.settings                       # configure() changes them for every user of the port
        self.taken, self.words = self._get(MSG_TAIL, 2)
        self.pending = []                                   # taken by configure(), not yet given
        self.asked = None                                   # (bank, settings) that the thread has not taken yet

    def _get(self, index, count=None):
        values = self.link.read(self.port.cluster, self.page + index, count or 1)
        return values if count else values[0]

    def _put(self, index, values):
        self.link.write(self.port.cluster, self.page + index, values)

    def _lu(self, name):
        return isa.lu_address(self.port.unit, name)

    def _wait(self, done, what):
        """Calls done() until it is true, for `patience` of the chip's clock."""
        since = None
        while not done():
            now = self.link.read_word(self.port.cluster, isa.sys_address("TIMEH"))
            since = now if since is None else since
            if (now - since) & 0xFFFF > self.patience:
                raise TimeoutError(what)

    # -- send ---------------------------------------------------------------
    def send(self, message):
        """Sends the bytes of one message without a gap, and the silence of `gap` after it. Returns when the chip has
        them, not when they are on the wire: see flush()."""
        if self.asked:
            self.pending += self._take(self._get(MSG_HEAD))  # the thread may have taken the new rules
        s = self.settings
        data = bytes(message)
        if s["crc"]:
            crc = crc16(data)
            data += bytes((crc & 0xFF, crc >> 8))
        address, room = self.port.tx
        if not 0 < len(data) <= room:
            raise ValueError("a message has 1 to %d bytes" % (room - (2 if s["crc"] else 0)))
        line = Line(s, self.port.hz)
        words = [line.frame(byte) for byte in data]
        silence = [0xFFFF] * -int(-s["gap"] // line.bits)   # whole frames of ones: the line stays high
        if len(words) + len(silence) <= room:
            words, silence = words + silence, []
        for chunk in [words] + [silence[i:i + room] for i in range(0, len(silence), room)]:
            self._wait(lambda: not self._get(TX_N), "the message before does not leave: is the thread running?")
            self.link.write(self.port.cluster, address, chunk)
            self._put(TX_PTR, [address, len(chunk)])        # TX_N last: it starts the thread

    def flush(self):
        """Returns when the last message and its silence have left."""
        self._wait(lambda: not self._get(TX_N)
                   and not self.link.read_word(self.port.cluster, self._lu("STAT")) & 3,
                   "the message does not leave: is the thread running?")

    # -- receive ------------------------------------------------------------
    def waiting(self):
        """Messages that receive() can give now."""
        return len(self.pending) + ((self._get(MSG_HEAD) - self.taken) & 0xFFFF)

    def receive(self, count=None):
        """List of Message. Without count, what has arrived by now. With count, waits for that many.

        It first clears the host event of the thread, so that the next message raises it again."""
        self.link.write(self.port.cluster, isa.sys_address("HEV"), 1 << 2 * self.port.thread)
        result, self.pending = self.pending, []
        result += self._take(self._get(MSG_HEAD))
        if count is not None:
            def enough():
                result.extend(self._take(self._get(MSG_HEAD)))
                return len(result) >= count
            self._wait(enough, "no message")
            result, self.pending = result[:count], result[count:]
        return result

    def _take(self, head):
        """The messages from the queue of the chip up to number `head`, which was read before this call."""
        result = []
        if self.asked and self._get(USED) == self.asked[0]:
            result = self._cut(self._get(SWITCHED))          # what was cut by the old rules
            self._adopt()
            if (head - self.taken) & 0xFFFF >= 0x8000:
                head = self.taken
        return result + self._cut(head)

    def _cut(self, head):
        result = []
        address, size = self.port.rx
        while self.taken != head:
            length, flags = self._get(QUEUE + 2 * (self.taken % QUEUE_SIZE), 2)
            values, at = [], self.words % size
            if length:
                first = min(length, size - at)
                values = self.link.read(self.port.cluster, address + at, first)
                if length > first:
                    values += self.link.read(self.port.cluster, address, length - first)
            self.taken = (self.taken + 1) & 0xFFFF
            self.words = (self.words + length) & 0xFFFF
            self._put(MSG_TAIL, [self.taken, self.words])
            result.append(self._message(bytes(v & 0xFF for v in values), flags))
        return result

    def _message(self, body, flags):
        s = self.settings
        if flags & LOST:                                    # the overrun bit of the line unit stays until cleared
            self.link.write(self.port.cluster, isa.sys_address("ERR2"), isa.ERR2_OVERRUN << self.port.unit)
        bad_crc = s["crc"] and (len(body) < 2 or crc16(body) != 0)
        return Message(s["start"] + body, REASONS[flags & 7], bool(flags & FRAMING), bool(flags & PARITY),
                       bool(flags & LOST), bool(flags & BAD_LENGTH), bool(bad_crc), bool(flags & PAUSED))

    def dropped(self):
        """Bytes thrown away while looking for the start bytes, since the load. 16 bits."""
        return self._get(DROPPED)

    def missed(self):
        """Messages lost whole since the load, because 32 were waiting. 16 bits."""
        return self._get(MISSED)

    # -- settings -----------------------------------------------------------
    def configure(self, **settings):
        """New rules, all of them: a rule that is not given is off. The settings of the line stay unless given.

        The thread takes them between two messages: one that is open ends by the old ones. If it does not end in
        `patience`, TimeoutError: the change is still asked for, and receive(), send() or configure() finish it after
        the message has ended. A change of the line needs the other end quiet until it is done."""
        if self.asked:
            self._follow()
        new = complete(dict({k: self.settings[k] for k in LINE}, **settings))
        words = bank(new, self.port.hz)
        address, size = self.port.rx
        if not new["maximum"] - len(new["start"]) <= size:
            raise ValueError("the ring has no room for the longest message")
        if any(new[k] != self.settings[k] for k in LINE):
            self.flush()
        other = self.page * 2 + sum(BANKS) - self._get(USED)
        self.link.write(self.port.cluster, other, words)
        self._put(WANT, other)
        self.asked = other, new
        self._follow()

    def _follow(self):
        """Waits until the thread takes the bank asked for. There is no way back: the thread may be taking it."""
        def done():
            self.pending += self._take(self._get(MSG_HEAD))
            return not self.asked
        try:
            self._wait(done, "a message is open: the rules change when it ends")
        except TimeoutError:
            if not done():
                raise

    def _adopt(self):
        """The thread cuts by the new rules: the host does, too, and sets the line unit."""
        new, self.asked = self.asked[1], None
        line = any(new[k] != self.settings[k] for k in LINE)
        if line:
            self.flush()
        self.settings.update(new)
        if line:
            unit = Line(new, self.port.hz)
            for name, value in (("CTRL", FABEN), ("DIV", unit.div), ("MID", unit.mid), ("TXC", unit.txc),
                                ("CTRL", unit.ctrl)):
                self.link.write(self.port.cluster, self._lu(name), value)
