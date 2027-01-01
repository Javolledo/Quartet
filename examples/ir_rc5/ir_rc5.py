"""RC-5 infrared remote control, sender and receiver: the set-up of the chip, and the code of the host computer."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).parent

# Words of the page of the thread, as in ir_rc5.s
TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, LOST, REJECTED, STEP, WORDS, TXC = range(9)
VARIABLES = 13
TX_RING, TX_SIZE, RX_RING, RX_SIZE = 64, 32, 128, 64

CARRIER = 36_000                # Hz. Half a bit is 32 cycles of it, and everything else follows
PERIOD = 64                     # bit times from the start of a frame to the next one
HALVES_PER_WORD = 16
DUTIES = (1 / 4, 1 / 3)
MAX_MISS = 0.005                # of the carrier: a quarter of what ST AN4834 gives it
LOWEST_HZ = 3_600_000           # the thread has 16 cycles of the carrier for the samples of 16 cycles
DIV_MAX = 4095

TXEN, RXEN, FABEN = 1, 2, 0x80
RXNB_SHIFT, TAG_SHIFT = 8, 4
NO_PIN = 15                     # PSEL: constant 0

Received = namedtuple("Received", "address command toggle")


def encode(address, command, toggle=0):
    """The 14 bits of a frame, the first one highest: start, command bit 6 inverted, toggle, address, command."""
    if not (0 <= address <= 31 and 0 <= command <= 127 and toggle in (0, 1)):
        raise ValueError("address 0 to 31, command 0 to 127, toggle 0 or 1, not %s" % ((address, command, toggle),))
    return 1 << 13 | (command < 64) << 12 | toggle << 11 | address << 6 | command & 63


def decode(code):
    return Received(code >> 6 & 31, code & 63 | (~code >> 12 & 1) << 6, code >> 11 & 1)


def halves(code):
    """The two words that the line unit sends, one bit for each half bit, the first one lowest."""
    word = 0
    for i in range(14):
        word |= (2 if code >> (13 - i) & 1 else 1) << 2 * i         # a 1 has its burst in the second half
    return [word & 0xFFFF, word >> 16]


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uo0", "uio0", "ui3"), active="low", duty=1 / 4,
        period=PERIOD, hz=60_000_000):
    """Puts RC-5 on one thread and one line unit. pins: (led, data, rx), None for one that is not used.
    led: bursts of 36 kHz, high for light. data: the same frames without carrier. rx: from an infrared receiver, or the
    bursts themselves. active: level of data and rx during a burst, "low" as the infrared receivers give it, or "high".
    duty: part of each cycle of the carrier with light, 1/4 or 1/3. period: bit times from a frame to the next, a
    multiple of 8 from 40 on. The standard says 64. hz is the clock of the chip."""
    if len(threads) != 1 or threads[0] not in range(4):
        raise ValueError("threads is one thread, 0 to 3")
    thread, = threads
    unit = thread // 2 if unit is None else unit
    if unit not in (0, 1):
        raise ValueError("unit is 0 or 1")
    if len(pins) != 3 or pins[2] is not None and pins[2] not in isa.READ_PINS[:13]:
        raise ValueError("pins is (led, data, rx), and rx one of %s" % " ".join(isa.READ_PINS[:13]))
    if active not in ("low", "high"):
        raise ValueError('active is "low" or "high"')
    if duty not in DUTIES:
        raise ValueError("duty is 1/4 or 1/3")
    if period % 8 or not 40 <= period <= 2040:
        raise ValueError("period is a multiple of 8 from 40 to 2040 bit times")
    led, data, rx = pins
    div = round(hz / CARRIER)
    if hz < LOWEST_HZ or div > DIV_MAX or abs(hz / div / CARRIER - 1) > MAX_MISS:
        raise ValueError("%s Hz: the clock is %d to %d Hz, and a multiple of 36 kHz to %.1f %%"
                         % (hz, LOWEST_HZ, DIV_MAX * CARRIER, 100 * MAX_MISS))

    source = (HERE / "ir_rc5.s").read_text()
    if unit != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "ir_rc5.s"))
    page = {word: 0 for word in range(VARIABLES)}
    page[WORDS] = 2 * period // HALVES_PER_WORD
    # an input that does not exist reads 0, which then has to be silence
    page[TXC] = HALVES_PER_WORD - 1 | (active == "high" or rx is None) << TAG_SHIFT
    board.thread(thread, program, data=page, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "ir_rc5.v",
                    ctrl=TXEN | RXEN | FABEN | (HALVES_PER_WORD - 1) << RXNB_SHIFT, txc=page[TXC],
                    div=div, mid=round(div * duty),
                    psel=(NO_PIN if rx is None else isa.READ_PINS.index(rx)) | NO_PIN << 4 | NO_PIN << 8 | NO_PIN << 12)
    if led is not None:
        board.pin(led, line=(unit, 0), enable="always", group=group, cluster=cluster, idle=0)
    if data is not None:
        board.pin(data, line=(unit, 1), enable="always", group=group, cluster=cluster, invert=active == "low",
                  idle=int(active == "low"))
    return program


class Rc5:
    """The host side. thread, unit and cluster as given to add()."""

    def __init__(self, link, *, thread=0, unit=None, cluster=0, patience=1000):
        """patience: how long without progress before TimeoutError, in units of 65536 clocks of the chip
        (1.1 ms at 60 MHz). A frame takes 104 of them."""
        self.link, self.cluster, self.patience = link, cluster, patience
        self.unit = thread // 2 if unit is None else unit
        self.page = isa.data_address(thread)
        self.head = self._get(TX_HEAD)
        self.tail = self._get(RX_TAIL)
        self.toggle = 0

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def _waited(self, since):
        """Call each time there is nothing to do, with what the last call gave."""
        now = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
        if since is None:
            return now
        if (now - since) & 0xFFFF > self.patience:
            raise TimeoutError("RC-5: nothing arrives, or the thread is not running")
        return since

    def send(self, frames):
        """Frames in order: a list of (address, command, toggle). Address 0 to 31, command 0 to 127, toggle 0 or 1.
        Returns when all of them are in the chip, not yet on the wire: see flush()."""
        frames = [halves(encode(*frame)) for frame in frames]
        since = None
        for frame in frames:
            while (self.head - self._get(TX_TAIL)) & 0xFFFF >= TX_SIZE:
                since = self._waited(since)
            since = None
            self.link.write(self.cluster, self.page + TX_RING + 2 * (self.head % TX_SIZE), frame)
            self.head = (self.head + 1) & 0xFFFF
            self._put(TX_HEAD, self.head)

    def press(self, address, command, frames=1):
        """A key that is held for so many frames. The toggle bit changes from one press to the next."""
        self.send([(address, command, self.toggle)] * frames)
        self.toggle ^= 1

    def flush(self):
        """Returns when the last frame has left, up to 16 bit times after its end."""
        since = tail = None
        while tail != self.head:
            now = self._get(TX_TAIL)
            since, tail = self._waited(since if now == tail else None), now

    def waiting(self):
        """Received frames that receive() can give now."""
        return (self._get(RX_HEAD) - self.tail) & 0xFFFF

    def receive(self, count=None):
        """List of Received: address, command, toggle, in order. Only whole frames without an error are there.
        A key that is held gives one for each repetition, all with the same toggle.

        Without count, what has arrived by now. With count, waits for that many."""
        if count is None:
            count = self.waiting()
        result = []
        since = None
        while len(result) < count:
            ready = min(self.waiting(), count - len(result))
            if not ready:
                since = self._waited(since)
                continue
            since = None
            at = self.tail % RX_SIZE
            ready = min(ready, RX_SIZE - at)
            result += map(decode, self.link.read(self.cluster, self.page + RX_RING + at, ready))
            self.tail = (self.tail + ready) & 0xFFFF
            self._put(RX_TAIL, self.tail)
        return result

    def lost(self):
        """(good frames dropped since the load because nobody took them, signals refused because they were no frame)"""
        return self._get(LOST), self._get(REJECTED)
