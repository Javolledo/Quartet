"""Protocols in which the length of a pulse, or of the space behind it, is the bit: Sony SIRC and RC-6 remote controls,
WS2812 and SK6812 LED strips, HDMI CEC, Wiegand, EM4100 tags, digital calipers, AM2302 (DHT22) sensors.

Two programs do all of them but CEC: pulse_out.s sends and pulse_in.s receives, with the lengths in a table. For each
protocol there is a table, in microseconds, and what its bits mean. Bits are strings of "0" and "1" in the order of the
wire. Each add_ function puts one end of a protocol on the board; the class of the same name is its computer's side."""
import math
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).parent
HZ = 60_000_000
LONGEST = 32_766                        # clocks of one wait

SenderPort = namedtuple("SenderPort", "cluster thread hz times buffer size second")   # size: words. second: see add_sender
ReceiverPort = namedtuple("ReceiverPort", "cluster thread hz slots buffer size")     # size: words of a slot


def _clocks(us, hz):
    return round(us * hz / 1e6)


def _program(name, **pins):
    return assemble((HERE / name).read_text(), str(HERE / name), pins=pins)


class _Page:
    """The words that a program and its computer share: the page of the thread."""

    def __init__(self, link, port):
        """port: what an add_ function returned: a port, or a port and settings of the protocol."""
        self.port, *self.settings = port if isinstance(port[0], tuple) else (port,)
        self.link, self.page = link, isa.data_address(self.port.thread)

    def _get(self, word, count=None):
        words = self.link.read(self.port.cluster, self.page + word, count or 1)
        return words if count else words[0]

    def _put(self, word, value):
        self.link.write(self.port.cluster, self.page + word, value)

    def _order(self, threads, flag=0):
        """Raises a mailbox flag of these threads, all in one clock."""
        self.link.write(self.port.cluster, isa.sys_address("MAIL"), sum(1 << 2 * t + flag for t in threads))

    def _now(self):
        return self.link.read_word(self.port.cluster, isa.sys_address("TIMEH"))


# -- pulse_out.s -----------------------------------------------------------------------------------------------------
DATA, REPEAT, DONE, HEAD_STEPS, TAIL_STEPS, BITS = 5, 12, 13, 16, 40, 64


def _steps(steps, times, hz):
    """[(level, us)] as the words of pulse_out.s. A long one becomes several."""
    words = []
    for level, us in steps:
        units = round(_clocks(us, hz) / (2 * times))
        pieces = max(1, -(-units // (LONGEST // 2)))
        words += [level << 15 | (units + i) // pieces for i in range(pieces)]
    return words


def _wait(word):
    """Clocks of one of the TIMES waits of a step."""
    return 2 * (word & 0x7FFF)


def add_sender(board, pin, zero, one, *, idle=1, thread=0, cluster=0, group=0, hz=HZ, open_drain=False, buffer=None):
    """zero, one: the two steps of each bit, [(level, us), (level, us)]. buffer: (address, words) for the bits of long
    messages; without it the page has room for 3,072."""
    times = max(1, -(-max(_clocks(us, hz) for _, us in [*zero, *one]) // LONGEST))
    words = _steps(zero, times, hz) + _steps(one, times, hz)
    lengths = [_wait(word) for word in words]
    if min(lengths[0] + 8, *lengths[1:]) < 24 or min(sum(lengths[:2]), sum(lengths[2:])) < 76:
        raise ValueError("too fast: a step has 24 clocks at least, the first one of a 0 has 16, and a bit has 76. In a "
                         "table with a step over %d clocks, %d times as many" % (LONGEST, times))
    address, size = buffer or (isa.data_address(thread, BITS), 256 - BITS)
    data = dict(enumerate(words + [times, address]))
    data.update({word: 0 for word in range(DATA + 1, DONE + 1)})    # an early order sends nothing
    data[REPEAT] = 1
    board.thread(thread, _program("pulse_out.s", LINE=pin), data=data, group=group, cluster=cluster)
    board.pin(pin, enable="opendrain" if open_drain else "thread", idle=idle, group=group, cluster=cluster)
    return SenderPort(cluster, thread, hz, times, address, size, min(lengths[1], lengths[3]))


class Sender(_Page):
    def __init__(self, link, port):
        super().__init__(link, port)
        self.done = self._get(DONE)

    def prepare(self, bits, head=(), tail=(), gap=0, repeat=1, store=True):
        """One message: head, bits, tail, and then gap microseconds without a change. repeat 0: until stop().
        store=False: the bits are there already, because another thread sends the same ones."""
        first = (len(bits) - 1) % 16 + 1
        words = [int(bits[:first].ljust(16, "0"), 2)] if bits else []
        words += [int(bits[i:i + 16], 2) for i in range(first, len(bits), 16)]
        head, tail = (_steps(steps, self.port.times, self.port.hz) for steps in (head, tail))
        if len(words) > self.port.size or max(len(head), len(tail)) > 24:
            raise ValueError("the message is too long: %d bits, room for %d" % (len(bits), 16 * self.port.size))
        gap = _clocks(gap, self.port.hz)
        waits = -(-gap // LONGEST)
        gap = gap // max(waits, 1)
        # What the program does between two edges takes longest around the bits, and from one message to the next
        again = repeat != 1 and not waits
        needs = 184 if again else 72 if words or head and tail else 28
        steps = [_wait(word) for word in head + tail] + [self.port.second] * bool(words and (tail or again))
        if min(steps, default=0 if again else needs) < needs or repeat != 1 and waits and gap < 140:
            raise ValueError("too fast: here a step of head and tail, and the second one of a bit, has %d clocks at least, "
                             "and a gap between two messages has 140" % needs)
        if words and store:
            self.link.write(self.port.cluster, self.port.buffer, words)
        for where, steps in ((HEAD_STEPS, head), (TAIL_STEPS, tail)):
            if steps:
                self._put(where, steps)
        self._put(DATA, [self.port.buffer, len(words), first, len(head), len(tail), gap, waits, repeat])

    def start(self, *others):
        """Sends what prepare() left. others: senders that start in the same moment."""
        for sender in (self, *others):
            sender.done = (sender.done + 1) & 0xFFFF
        self._order([sender.port.thread for sender in (self, *others)])

    def busy(self):
        return self._get(DONE) != self.done

    def wait(self, seconds=2):
        since = self._now()
        while self.busy():
            if (self._now() - since & 0xFFFF) * 65536 > seconds * self.port.hz:
                raise TimeoutError("the message does not end: is the thread running?")

    def stop(self):
        """Ends a message that repeats, after its last bit."""
        self._order([self.port.thread], flag=1)
        self.wait()


# -- pulse_in.s ------------------------------------------------------------------------------------------------------
HEAD, TAIL, LOST, TABLES, SLOT_WORDS = 0, 1, 2, 24, 16
SPOILT, OVER, SPOILT_MARK, CUT_MARK = 0x10, 0x20, 0x8000, 0x4000
LATENCY = 20                            # clocks from an edge to the start of the time of the next level
# Clocks that pulse_in.s needs before the first border of a time, if the time before it was none, 1, 2, 3 or more bits
# (up to 15), in the worst case: the slot is full then. Each one is proved by quartet.timing.
FIRST = (280, 516, 540, 564, 1_072)


def _classes(known, end, idle, hz):
    """Table for one level. known: [(from us, to us, bits)]. Any other length spoils the message. end: us after which
    the message is over, which is good if the line is idle with this level."""
    borders, at = [], LATENCY
    for low, high, bits in [*known, (end, end, "")]:
        borders += [(_clocks(low, hz), SPOILT), (_clocks(high, hz), len(bits) | ("1" in bits) << 15)]
    words = []
    for border, meaning in borders:
        while border > at:
            width = min(border - at, LONGEST)
            words += [width, meaning]
            at += width
    return words + [0, OVER | (0 if idle else SPOILT)]


def _tables(low, high, hz):
    """The words of both tables, if the program is in time with them."""
    for what, table, before in (("low", low, high), ("high", high, low)):
        first = FIRST[min(max(meaning & 15 for meaning in before[1::2]), len(FIRST) - 1)]
        if table[0] < first:
            raise ValueError("too fast: the shortest time %s is %.1f us at least"
                             % (what, (first + LATENCY) * 1e6 / hz))
        if min(table[2:-2:2], default=60) < 60:
            raise ValueError("two limits of the time %s are nearer than 60 clocks" % what)
    return dict(enumerate(low + high, TABLES))


def _add_receiver(board, pins, data, thread, cluster, group, hz, buffer, slot):
    address, size = buffer or (isa.data_address(thread, 128), 128)
    slots = 1 << (size // slot).bit_length() >> 1           # a power of two, because HEAD wraps
    if slots < 2:
        raise ValueError("room for two messages at least")
    data = {HEAD: 0, TAIL: 0, LOST: 0, **data}
    data.update({9: address, 10: address + slots * slot, 11: slot, 12: slots, 13: address})
    board.thread(thread, _program("pulse_in.s", **pins), data=data, group=group, cluster=cluster)
    return ReceiverPort(cluster, thread, hz, slots, address, slot)


def add_length_receiver(board, pin, low, high, end, *, idle=1, thread=0, cluster=0, group=0, hz=HZ, buffer=None,
                        slot=SLOT_WORDS):
    """low, high: the lengths that each level can have and the bits that they are, [(from us, to us, bits)]."""
    low, high = (_classes(known, end, idle == level, hz) for level, known in ((0, low), (1, high)))
    page = isa.data_address(thread)
    data = {3: 0, 4: page + TABLES, 5: page + TABLES + len(low), **_tables(low, high, hz)}
    if max(data) >= 128:
        raise ValueError("the table of lengths is too long")
    return _add_receiver(board, {"LINE": pin}, data, thread, cluster, group, hz, buffer, slot)


def add_sampling_receiver(board, clock, data, sample, end, *, thread=0, cluster=0, group=0, hz=HZ, buffer=None,
                          slot=SLOT_WORDS):
    """A bit is the level of `data`, `sample` us after `clock` rises. `end` us without an edge end the message."""
    waits = max(1, -(-_clocks(end, hz) // LONGEST))
    if _clocks(end, hz) // waits < 96:
        raise ValueError("end is 1.6 us at least, with a clock of 60 MHz")
    words = {3: 1, 6: max(4, _clocks(sample, hz) - 14), 7: _clocks(end, hz) // waits, 8: waits}
    return _add_receiver(board, {"LINE": clock, "DATA": data}, words, thread, cluster, group, hz, buffer, slot)


class Receiver(_Page):
    def __init__(self, link, port):
        super().__init__(link, port)
        self.tail, self.bad, self.part = self._get(TAIL), 0, None

    def slots(self):
        """[(mark, bits)] of the slots that are full."""
        found = []
        while self.tail != self._get(HEAD):
            at = self.port.buffer + self.tail % self.port.slots * self.port.size
            first = self.link.read_word(self.port.cluster, at)
            count = first & 0x3FFF
            words = self.link.read(self.port.cluster, at + 1, -(-count // 16)) if count else []
            bits = "".join("{:016b}".format(word) for word in words)
            if count % 16:                                  # the last word has its bits in the low places
                bits = bits[:-16] + bits[-(count % 16):]
            found.append((first & 0xC000, bits))
            self.tail = self.tail + 1 & 0xFFFF
            self._put(TAIL, self.tail)
        return found

    def messages(self):
        """The bits of each message whose lengths were all good. self.bad counts the others."""
        found = []
        for mark, bits in self.slots():
            good, before = self.part or (True, "")
            good, bits = good and not mark & SPOILT_MARK, before + bits
            self.part = (good, bits) if mark & CUT_MARK else None
            if self.part is None:
                if good:
                    found.append(bits)
                else:
                    self.bad += 1
        return found

    def _keep(self, parsed):
        """Leaves out the None of messages that are not of the protocol, and counts them as bad."""
        self.bad += parsed.count(None)
        return [item for item in parsed if item is not None]

    def lost(self):
        return self._get(LOST)


def _msb(value, count):
    if not 0 <= value < 1 << count:
        raise ValueError("%s does not fit in %d bits" % (value, count))
    return "{:0{}b}".format(value, count)


def _lsb(value, count):
    return _msb(value, count)[::-1]


def _number(bits):
    return int(bits, 2)


def _light(us, bits, off):
    """What the output of an infrared receiver makes of `us` of light or dark: the remote may be off by `off`, and the
    receiver by 5 periods of the carrier (Vishay TSOP382), 125 us at 40 kHz and 139 at 36. We allow 170."""
    return us * (1 - off) - IR_RECEIVER, us * (1 + off) + IR_RECEIVER, bits


# -- Sony SIRC: 12, 15 or 20 bits at 40 kHz --------------------------------------------------------------------------
IR_RECEIVER = 170                       # us
SIRC = 600                              # us. A mark of 1 unit is a 0, of 2 a 1, of 4 the start. Spaces have 1 unit
SIRC_FIELDS = {12: (7, 5), 15: (7, 8), 20: (7, 5, 8)}
SircKey = namedtuple("SircKey", "command address extended bits")


def add_sony_remote(board, pin="uio0", *, mark=0, **where):
    """mark: the level while the LED sends. 0 is what the output of an infrared receiver does."""
    return add_sender(board, pin, [(mark, SIRC), (1 - mark, SIRC)], [(mark, 2 * SIRC), (1 - mark, SIRC)],
                      idle=1 - mark, **where), mark


class SonyRemote(Sender):
    def press(self, command, address, extended=0, bits=12, times=3):
        """Sends a key `times` times, one every 45 ms. bits: 12, 15 or 20. Only 20 have an extended address."""
        mark, = self.settings
        code = "".join(map(_lsb, (command, address, extended), SIRC_FIELDS[bits]))
        length = SIRC * (5 + 2 * bits + code.count("1"))
        self.prepare(code, head=[(mark, 4 * SIRC), (1 - mark, SIRC)], gap=45_000 - length, repeat=times)
        self.start()


def add_sony_receiver(board, pin="uio1", **where):
    """pin: the output of an infrared receiver, low while there is light."""
    marks = [_light(SIRC * n, bits, 0.08) for n, bits in ((1, "0"), (2, "1"), (4, "1" * 6))]
    return add_length_receiver(board, pin, marks, [_light(SIRC, "", 0.08)], 1_500, **where)


class SonyReceiver(Receiver):
    def read(self):
        """The keys that have arrived, each as often as it was sent."""
        return self._keep([self._key(bits) for bits in self.messages()])

    @staticmethod
    def _key(bits):
        start, code = bits[:6], bits[6:]
        if start != "1" * 6 or len(code) not in SIRC_FIELDS:
            return None
        fields = [_number(part[::-1]) for part in (code[:7], code[7:12] if len(code) != 15 else code[7:], code[12:])
                  if part]
        return SircKey(fields[0], fields[1], fields[2] if len(code) == 20 else 0, len(code))


# -- RC-6, mode 0 (Philips) and mode 6 (Media Center), 36 kHz ---------------------------------------------------------
RC6 = 16 / 0.036                        # us of half a bit
Rc6Key = namedtuple("Rc6Key", "address command toggle mode")


def add_rc6_remote(board, pin="uio0", *, mark=0, **where):
    halves = (mark, RC6), (1 - mark, RC6)
    return add_sender(board, pin, halves[::-1], halves, idle=1 - mark, **where), mark


class Rc6Remote(Sender):
    def press(self, address, command, toggle=0, mode=0, command_bits=8):
        """mode 0: 8 bits of address and 8 of command. mode 6: an address of 0 to 127 (8 bits), or from 32,768 (16)."""
        wide = 16 if mode == 6 and address > 0xFF else 8
        if mode not in (0, 6) or mode == 6 and address >> wide - 1 != wide // 16:
            raise ValueError("mode 0 or 6. An address of mode 6 is 0 to 127 or 32,768 to 65,535")
        mark, = self.settings
        on, off = (mark, RC6), (1 - mark, RC6)
        head = [on] * 6 + [off] * 2
        for bit in "1" + _msb(mode, 3):
            head += [on, off] if bit == "1" else [off, on]
        head += [on] * 2 + [off] * 2 if toggle else [off] * 2 + [on] * 2
        self.prepare(_msb(address, wide) + _msb(command, command_bits), head=head, tail=[off] * 6)
        self.start()


def add_rc6_receiver(board, pin="uio1", **where):
    """pin: the output of an infrared receiver, low while there is light."""
    def runs(level, lengths):
        return [_light(n * RC6, level * n, 0.03) for n in lengths]
    return add_length_receiver(board, pin, runs("1", (1, 2, 3, 6)), runs("0", (1, 2, 3)), 2_000, **where)


class Rc6Receiver(Receiver):
    def read(self):
        return self._keep([self._key(halves) for halves in self.messages()])

    @staticmethod
    def _key(halves):
        halves += "0" * (len(halves) % 2)                   # the last space has no end
        pairs = [halves[i:i + 2] for i in range(8, len(halves), 2)]
        if halves[:8] != "11111100" or len(pairs) < 6 + 9 or pairs[0] != "10" or pairs[4:6] not in (["11", "00"],
                                                                                                    ["00", "11"]):
            return None
        bits = pairs[1:4] + pairs[6:]
        if not set(bits) <= {"10", "01"}:
            return None
        bits = "".join(pair[0] for pair in bits)
        mode, rest = _number(bits[:3]), bits[3:]
        wide = 16 if mode == 6 and rest[0] == "1" else 8
        if mode not in (0, 6) or mode == 0 and len(rest) != 16 or len(rest) <= wide:
            return None
        return Rc6Key(_number(rest[:wide]), _number(rest[wide:]), _number(pairs[4][0]), mode)


def add_carrier(board, envelope, led, khz, *, unit=1, group=0, cluster=0, hz=HZ):
    """The light of a remote control: `led` has pulses of `khz`, a third of the time high, while the pin `envelope` is
    high. envelope: the pin of a remote with mark=1, one of uio0 to uio7."""
    div = round(hz / khz / 1000)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "carrier.v", ctrl=0x80, div=div, mid=div // 3,
                    psel=isa.READ_PINS.index(envelope) | 0xFFF0)
    board.pin(led, line=(unit, 0), enable="always", group=group, cluster=cluster, idle=0)


# -- LED strips ------------------------------------------------------------------------------------------------------
# What the data sheet of each part lets a 0 and a 1 last, high and low, (from us, to us), and its reset in us. zero and
# one: what the chip sends, inside of that, with 76 clocks a bit at least. No sending suits all with room to spare: a 1
# of the WS2812B is low for 0.6 us at most, and one of the V5 for 0.58 at least.
LedKind = namedtuple("LedKind", "high0 low0 high1 low1 reset order zero one")
WS2812 = LedKind((0.20, 0.50), (0.65, 0.95), (0.55, 0.85), (0.45, 0.75), 50, "GRB", (0.367, 0.9), (0.7, 0.6))
WS2812B = LedKind((0.25, 0.55), (0.70, 1.00), (0.65, 0.95), (0.30, 0.60), 50, "GRB", (0.4, 0.867), (0.8, 0.467))
WS2812B_V5 = LedKind((0.22, 0.38), (0.58, 1.00), (0.58, 1.00), (0.58, 1.00), 280, "GRB", (0.3, 0.967), (0.8, 0.633))
SK6812 = LedKind((0.15, 0.45), (0.75, 1.05), (0.45, 0.75), (0.45, 0.75), 80, "GRBW", (0.3, 0.967), (0.667, 0.6))
LED_PAUSE = 300                         # us that the chip sends, a reset for all of them


def add_led_strip(board, pin="uio0", *, kind=WS2812B_V5, **where):
    """128 LEDs of 24 bits or 96 of 32. More with buffer=(address, words). kind: the part, from the table above, with
    _replace(order="GRB") for a SK6812 without white."""
    zero, one = ([(1, high), (0, low)] for high, low in (kind.zero, kind.one))
    return add_sender(board, pin, zero, one, idle=0, **where), kind


class LedStrip(Sender):
    def show(self, colours):
        """colours: one (red, green, blue) for each LED, or (red, green, blue, white)."""
        kind, = self.settings
        self.wait()
        order = ["RGBW".index(name) for name in kind.order]
        self.prepare("".join(_msb(colour[i], 8) for colour in colours for i in order), gap=LED_PAUSE)
        self.start()


def add_led_lamps(board, count, pin="uio1", *, kind=WS2812B_V5, thread=0, cluster=0, group=0, hz=HZ, buffer=None):
    """The chip in place of `count` LEDs. Without a buffer=(address, words) the page has room for 41 of 24 bits. Takes
    the line unit of its thread, which reads a bit in the middle between the longest 0 and the shortest 1."""
    unit, quarter = thread // 2, _clocks(0.9 * kind.reset / 4, hz)
    if quarter > 4095:
        raise ValueError("the clock is too fast to measure the reset of this part")
    middle = (kind.high0[1] + kind.high1[0]) / 2 * hz / 1e6
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "led.v", div=quarter, mid=int(middle - 1.5),
                    psel=isa.READ_PINS.index(pin) | 0xFFF0)
    return _add_receiver(board, {"LINE": pin, "DATA": pin}, {3: 2}, thread, cluster, group, hz, buffer,
                         count * len(kind.order) // 2 + 3), kind, count


class LedLamps(Receiver):
    def read(self):
        """A list with the colours of the lamps for each picture. Colours for more lamps than there are do not count."""
        kind, count = self.settings
        size = 8 * len(kind.order)
        place = [kind.order.index(name) for name in "RGBW"[:len(kind.order)]]
        found = []
        for _, bits in self.slots():
            lamps = [[_number(bits[at + 8 * i:at + 8 * i + 8]) for i in place]
                     for at in range(0, min(len(bits) // size, count) * size, size)]
            found.append([tuple(lamp) for lamp in lamps])
        return found


# -- Wiegand ---------------------------------------------------------------------------------------------------------
WIEGAND_PULSE, WIEGAND_PERIOD = 50, 1_000                               # us
Card = namedtuple("Card", "facility number")


def add_card_reader(board, pins=("uio0", "uio1"), *, threads=(0, 1), **where):
    """pins: D0 and D1. Two threads send the same bits, one the zeros and the other the ones."""
    pulse, rest, quiet = (0, WIEGAND_PULSE), (1, WIEGAND_PERIOD - WIEGAND_PULSE), (1, WIEGAND_PULSE)
    bits = [pulse, rest], [quiet, rest]
    d0 = add_sender(board, pins[0], *bits, thread=threads[0], **where)
    return d0, add_sender(board, pins[1], *bits[::-1], thread=threads[1], buffer=(d0.buffer, d0.size), **where)


class _Pair:
    """Two senders with the same bits."""

    def __init__(self, link, ports):
        self.first, self.second = (Sender(link, port) for port in ports)
        self.wait = self.second.wait

    def send(self, bits, head=(), gap=0, repeat=1):
        self.first.prepare(bits, head, gap=gap, repeat=repeat)
        self.second.prepare(bits, gap=gap + sum(us for _, us in head), repeat=repeat, store=False)
        self.first.start(self.second)


class CardReader(_Pair):
    def present(self, facility, number):
        """A card in the format of 26 bits (H10301)."""
        bits = _msb(facility, 8) + _msb(number, 16)
        self.send("%d%s%d" % (bits[:12].count("1") % 2, bits, 1 - bits[12:].count("1") % 2), gap=30_000)


def add_door_panel(board, pins=("uio0", "uio1"), *, thread=0, group=0, cluster=0, **where):
    """pins: D0 and D1, as the panel reads them. Takes the line unit of its thread."""
    unit = thread // 2
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "wiegand.v", ctrl=0x80,
                    psel=isa.READ_PINS.index(pins[0]) | isa.READ_PINS.index(pins[1]) << 4 | 0xFF00)
    return add_sampling_receiver(board, "LU.LINE3", pins[0], 5, 25_000, thread=thread, group=group, cluster=cluster,
                                 **where)


class DoorPanel(Receiver):
    def read(self):
        """The cards whose 26 bits have good parity."""
        return self._keep([self._card(bits) for bits in self.messages()])

    @staticmethod
    def _card(bits):
        if len(bits) != 26 or bits[:13].count("1") % 2 or not bits[13:].count("1") % 2:
            return None
        return Card(_number(bits[1:9]), _number(bits[9:25]))


# -- EM4100: a tag of 40 bits at 125 kHz -----------------------------------------------------------------------------
def em4100_bits(number):
    """Nine ones, ten rows of four bits and their parity, the parity of the columns, a zero."""
    rows = [_msb(number, 40)[i:i + 4] for i in range(0, 40, 4)]
    columns = "".join(str("".join(column).count("1") % 2) for column in zip(*rows))
    return "1" * 9 + "".join(row + str(row.count("1") % 2) for row in rows) + columns + "0"


def add_rfid_tag(board, pin="uio0", *, coding="manchester", cycles=64, **where):
    """pin drives the transistor that loads the coil. coding: "manchester" or "biphase". cycles of 125 kHz in a bit:
    64, 32 or 16."""
    half = cycles * 4
    if coding == "manchester":
        bits = [(0, half), (1, half)], [(1, half), (0, half)]
    else:                                                   # the computer makes the halves: a "bit" is one of them
        bits = [(0, half / 2)] * 2, [(1, half / 2)] * 2
    return add_sender(board, pin, *bits, idle=0, **where), coding


class RfidTag(Sender):
    def show(self, number, times=0):
        """Sends the 40-bit number again and again, until stop(), or `times` times, up to 48."""
        bits = em4100_bits(number)
        if self.settings == ["biphase"]:
            halves, level = "", "0"
            for bit in bits * 2:                            # twice: after one the level may be the other one
                level = "10"[int(level)]
                halves += level
                level = level if bit == "1" else "10"[int(level)]
                halves += level
            bits = halves
        self.prepare(bits * (times or 1), tail=[(0, 256)] if times else [], repeat=1 if times else 0)
        self.start()

    def stop(self):
        super().stop()
        self.prepare("", tail=[(0, 256)])                   # leaves the coil alone
        self.start()
        self.wait()


def add_rfid_reader(board, pin="uio1", *, coding="manchester", cycles=64, idle=0, **where):
    """pin: the output of the demodulator of a reader, which moves the edges. One or two halves are told apart in the
    middle, at 48 cycles of 64 (EM Microelectronic, AN604010), so each level may be half of a half longer or shorter.
    idle: its level without a card."""
    half = cycles * 8 / 2
    low, high = ([(0.5 * half, 1.5 * half, bit), (1.5 * half, 2.5 * half, 2 * bit)] for bit in "01")
    return add_length_receiver(board, pin, low, high, 3 * half, idle=idle, **where), coding, idle


class RfidReader(Receiver):
    def __init__(self, link, port):
        super().__init__(link, port)
        self.halves = ""

    def read(self):
        """The 40-bit numbers that have arrived whole, with all their parities good."""
        found = []
        for mark, halves in self.slots():
            self.halves += halves
            if not mark and self.halves[-1:] != str(self.settings[1]):
                self.halves += str(self.settings[1])            # the last half of the card had the level of the silence
            at = 0
            while len(self.halves) - at >= 128:
                number = self._tag(self.halves[at:at + 128])
                if number is not None:
                    found.append(number)
                at += 1 if number is None else 128
            self.halves = "" if mark & SPOILT_MARK or not mark & CUT_MARK else self.halves[at:]
        return found

    def _tag(self, halves):
        pairs = [halves[i:i + 2] for i in range(0, 128, 2)]
        if self.settings[0] == "manchester":
            if not set(pairs) <= {"01", "10"}:
                return None
            bits = "".join(pair[0] for pair in pairs)
        else:
            if any(a[1] == b[0] for a, b in zip(pairs, pairs[1:])):
                return None
            bits = "".join(str(int(pair[0] == pair[1])) for pair in pairs)
        number = _number("".join(bits[9 + 5 * row:13 + 5 * row] for row in range(10)))
        return number if em4100_bits(number) == bits else None


# -- digital calipers ------------------------------------------------------------------------------------------------
CALIPER_QUARTER = 90                    # us, a quarter of a bit
Reading = namedtuple("Reading", "value unit")


def add_caliper(board, pins=("uio0", "uio1"), *, threads=(0, 1), **where):
    """pins: clock and data."""
    half = 2 * CALIPER_QUARTER
    low, high = [(0, half)] * 2, [(1, half)] * 2
    data = add_sender(board, pins[1], low, high, thread=threads[1], **where)
    clock = add_sender(board, pins[0], *[[(0, half), (1, half)]] * 2, thread=threads[0],
                       buffer=(data.buffer, data.size), **where)
    return clock, data


class Caliper(_Pair):
    def measure(self, value, unit="mm", times=1):
        """Sends a reading, `times` times, one every 110 ms. unit: "mm" (steps of 0.01) or "in" (steps of 0.0005)."""
        count = round(abs(value) * (100 if unit == "mm" else 2000))
        self.send(_lsb(count, 16) + "0000" + "%d00%d" % (value < 0, unit == "in"),
                  head=[(1, CALIPER_QUARTER)], gap=110_000 - 97 * CALIPER_QUARTER, repeat=times)


def add_caliper_reader(board, pins=("uio0", "uio1"), **where):
    """pins: clock and data, at the levels of the chip."""
    return add_sampling_receiver(board, *pins, 20, 5_000, **where)


class CaliperReader(Receiver):
    def read(self):
        return self._keep([self._reading(bits) for bits in self.messages()])

    @staticmethod
    def _reading(bits):
        if len(bits) != 24:
            return None
        count = _number(bits[:16][::-1]) * (-1 if bits[20] == "1" else 1)
        return Reading(count / 2000, "in") if bits[23] == "1" else Reading(count / 100, "mm")


# -- AM2302 (DHT22) and its relatives --------------------------------------------------------------------------------
Climate = namedtuple("Climate", "humidity temperature")                 # per cent, degrees Celsius


def add_climate_sensor(board, pin="uio0", *, threads=(0, 1), **where):
    """The chip as the sensor. pin: the data wire, with a pull-up. The second thread waits for the controller."""
    where = {"group": 0, "cluster": 0, **where}
    port = add_sender(board, pin, [(0, 50), (1, 26)], [(0, 50), (1, 70)], idle="z", open_drain=True,
                      thread=threads[0], **where)
    if threads[0] ^ threads[1] != 1:
        raise ValueError("the two threads are 0 and 1, or 2 and 3")
    hz = where.get("hz", HZ)
    wake = assemble((HERE / "am230x_wake.s").read_text(), "am230x_wake.s", pins={"LINE": pin})
    board.thread(threads[1], wake, data={0: _clocks(750, hz) // 2}, group=where["group"], cluster=where["cluster"])
    return port


class ClimateSensor(Sender):
    def set(self, humidity, temperature):
        """What the sensor answers from now on. The first time it also starts to answer."""
        raw = round(abs(temperature) * 10) | (temperature < 0) << 15
        data = _msb(round(humidity * 10), 16) + _msb(raw, 16)
        check = sum(_number(data[i:i + 8]) for i in range(0, 32, 8)) & 0xFF
        # into the three words that are not being sent
        self.port = self.port._replace(buffer=self.port.buffer ^ 4)
        self.prepare(data + _msb(check, 8), head=[(1, 23), (0, 80), (1, 80)], tail=[(0, 50), (1, 10)])


def add_climate_controller(board, pin="uio0", *, threads=(0, 1), **where):
    """The chip as the one that asks. pin: the data wire, with a pull-up."""
    ask = add_sender(board, pin, [(0, 50), (1, 26)], [(0, 50), (1, 70)], idle="z", open_drain=True,
                     thread=threads[0], **where)
    low = [(40, 90, ""), (900, 1_300, "")]                  # before a bit or the answer, and the order itself
    high = [(5, 40, "0"), (40, 62, "00"), (62, 100, "1"), (100, 210, "00")]     # 00: no bit, and it moves the others
    return ask, add_length_receiver(board, pin, low, high, 300, thread=threads[1], **where)


class ClimateController:
    def __init__(self, link, ports):
        self.ask, self.answer = Sender(link, ports[0]), Receiver(link, ports[1])

    def read(self):
        """Humidity and temperature, or None without a good answer. The sensor wants 2 s between two questions."""
        self.answer.messages()
        self.ask.prepare("", head=[(0, 1_100), (1, 1)], gap=9_000)          # the longest answer, of 64 bits, takes 8 ms
        self.ask.start()
        self.ask.wait()
        for bits in self.answer.messages():
            # the data sheets say 40 bits. The AM2301 of the recordings sends 24 zeros more
            if len(bits) > 64 and bits.endswith(24 * "0"):
                bits = bits[:-24]
            data = bits[-40:]
            octets = [_number(data[i:i + 8]) for i in range(0, len(data), 8)]
            # before the 40 bits: the wait of 10 to 200 us, which is 0, 00 or 1, and the answer, which looks like a 1
            if bits[:-40] in ("01", "001", "11") and sum(octets[:4]) & 0xFF == octets[4]:
                humidity, raw = _number(data[:16]), _number(data[16:32])
                return Climate(humidity / 10, (raw & 0x7FFF) / (-10 if raw >> 15 else 10))
        return None


# -- HDMI CEC, with the programs cec_out.s and cec_in.s --------------------------------------------------------------
CEC_UNIT = 150                          # us
CEC_BROADCAST = 15
CecMessage = namedtuple("CecMessage", "source destination data")
CecPort = namedtuple("CecPort", "cluster thread listener hz address")


def add_cec(board, pin="uio0", *, address=4, threads=(0, 1), cluster=0, group=0, hz=HZ):
    """A device of the line, initiator and follower. pin has the pull-up of CEC. address: the logical one, 0 to 14."""
    (out, listener), unit = threads, _clocks(CEC_UNIT, hz)
    board.thread(out, _program("cec_out.s", LINE=pin), data={0: unit, 5: 0, 6: unit - 64}, group=group, cluster=cluster)
    times = [_clocks(us, hz) for us in (3_450 / 8, 540, 1_050 / 2, 1_750 / 4, 260, 500)]
    board.thread(listener, _program("cec_in.s", LINE=pin), data=dict(enumerate([0, 1 << address, *times])),
                 group=group, cluster=cluster)
    board.pin(pin, enable="opendrain", idle="z", shared=True, group=group, cluster=cluster)
    return CecPort(cluster, out, listener, hz, address)


class Cec:
    def __init__(self, link, port):
        self.address, self.out = port.address, _Page(link, port)
        self.ear = _Page(link, port._replace(thread=port.listener))
        self.tail, self.message, self.lost = self.ear._get(0), None, 0

    def send(self, destination, data=b"", retries=5):
        """True if every byte was taken. Without data it asks whether that address is there. Tries again if nobody takes
        it or if another device wins the line."""
        words = [self.address << 4 | destination, *data]
        if len(words) > 16:
            raise ValueError("a message has 16 bytes at most")
        words = [byte << 8 | (number == len(words)) << 7 for number, byte in enumerate(words, 1)]
        for attempt in range(retries + 1):
            done = self.out._get(5)
            self.out._put(8, words)
            # the line is free for 7 bits, or 3 before another attempt, of 16 units each
            self.out._put(1, [len(words), 16 * (3 if attempt else 7), int(destination == CEC_BROADCAST)])
            self.out._order([self.out.port.thread])
            since = self.out._now()
            while self.out._get(5) == done:
                if (self.out._now() - since & 0xFFFF) * 65536 > 2 * self.out.port.hz:
                    raise TimeoutError("the line is never free")
            if self.out._get(4) == len(words):
                return True
        return False

    def read(self):
        """The messages for this address and the broadcasts that have arrived whole."""
        found, head = [], self.ear._get(0)
        if head - self.tail & 0xFFFF > 128:
            self.tail, self.message, self.lost = head, None, self.lost + 1
        while self.tail != head:
            word = self.ear._get(128 + self.tail % 128)
            self.tail = self.tail + 1 & 0xFFFF
            if word & 0x8000:
                self.message = bytearray()
            if self.message is None:
                continue
            self.message.append(word >> 1 & 0xFF)
            if word & 1:
                source, destination = self.message[0] >> 4, self.message[0] & 15
                if source != self.address and destination in (self.address, CEC_BROADCAST):
                    found.append(CecMessage(source, destination, bytes(self.message[1:])))
                self.message = None
        return found
