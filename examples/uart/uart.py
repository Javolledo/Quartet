"""Full duplex UART: the set-up of the chip, and the code of the host computer."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).parent

# Words of the page of the thread, as in uart.s
TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, LOST, MARK = range(6)
TX_RING, TX_SIZE, RX_RING, RX_SIZE = 64, 64, 128, 128

TXEN, RXEN, FABEN = 1, 2, 0x80
RXNB_SHIFT, TAG_SHIFT = 8, 4
DIV_MAX = 4095
NO_PIN = 15                     # PSEL: constant 0
FASTEST_BIT = 12                # clocks of the shortest bit: 5 Mbaud at 60 MHz, which the thread keeps up with
MAX_MISS = 0.02                 # of the rate. It takes its part of the tolerance of the other end

AFTER_LOSS = 0x8000
PARITIES = ("none", "even", "odd")

Received = namedtuple("Received", "data framing parity lost")


class Frame:
    """How a byte looks in the line unit. Sent: start, data, parity, stop, bit 0 first. Received: the same from the
    first data bit to the first stop bit."""

    def __init__(self, data_bits=8, parity="none", stop_bits=1):
        if data_bits not in (7, 8) or parity not in PARITIES or stop_bits not in (1, 2):
            raise ValueError("7 or 8 data bits, parity none, even or odd, 1 or 2 stop bits")
        self.parity, self.stop_bits = parity, stop_bits
        self.mask = (1 << data_bits) - 1
        self.parity_bit = self.mask + 1 if parity != "none" else 0
        self.stop = (self.parity_bit or (self.mask + 1) >> 1) << 1
        self.received_bits = self.stop.bit_length()                     # data, parity, one stop

    def _ones(self, value):
        return bin(value).count("1") & 1

    def encode(self, byte):
        word = byte & self.mask
        if self.parity != "none" and self._ones(word) != (self.parity == "odd"):
            word |= self.parity_bit
        word |= 0xFFFF & -self.stop                                     # stop bits, as many as TXC sends
        return word << 1 & 0xFFFF                                       # the start bit

    def decode(self, word):
        wrong = False
        if self.parity != "none":
            wrong = self._ones(word & (self.mask | self.parity_bit)) != (self.parity == "odd")
        return Received(word & self.mask, not word & self.stop, wrong, bool(word & AFTER_LOSS))


def divider(baud, hz):
    """(DIV, slow) of the line unit for a rate, slow meaning that DIV is half a bit. ValueError if it cannot do it."""
    lowest, highest = -(-hz // (2 * DIV_MAX)), hz // FASTEST_BIT
    if not lowest <= baud <= highest:
        raise ValueError("baud is %d to %d at a clock of %d Hz, not %s" % (lowest, highest, hz, baud))
    clocks = hz / baud
    slow = clocks > DIV_MAX
    step = 2 if slow else 1                     # the clocks of a bit that one step of DIV adds
    div = round(clocks / step)
    if abs(clocks / (div * step) - 1) > MAX_MISS:
        raise ValueError("%d baud: the divider misses it by %+.1f %%. The nearest rates that it has are %.0f and %.0f"
                         % (baud, 100 * (clocks / (div * step) - 1),
                            hz / (step * -(-clocks // step)), hz / (step * (clocks // step))))
    return div, slow


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0", "ui3"), baud=115200, data_bits=8,
        parity="none", stop_bits=1, hz=60_000_000):
    """Puts a UART on one thread and one line unit. pins: (tx, rx). parity: "none", "even" or "odd".
    hz is the clock of the chip."""
    if len(threads) != 1 or threads[0] not in range(4):
        raise ValueError("threads is one thread, 0 to 3")
    thread, = threads
    unit = thread // 2 if unit is None else unit
    if unit not in (0, 1):
        raise ValueError("unit is 0 or 1")
    if len(pins) != 2 or pins[1] not in isa.READ_PINS:
        raise ValueError("pins is (tx, rx), and rx one of %s" % " ".join(isa.READ_PINS))
    tx, rx = pins
    frame = Frame(data_bits, parity, stop_bits)
    div, slow = divider(baud, hz)

    source = (HERE / "uart.s").read_text()
    if unit != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "uart.s"))
    data = {word: 0 for word in (TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, LOST, MARK)}
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "uart.v",
                    ctrl=TXEN | RXEN | FABEN | (frame.received_bits - 1) << RXNB_SHIFT,
                    txc=(frame.received_bits + stop_bits - 1) | slow << TAG_SHIFT,      # start to stop, minus one
                    div=div, mid=max(div // 2 - 1, 1),                  # seeing the start edge takes one clock
                    psel=isa.READ_PINS.index(rx) | NO_PIN << 4 | NO_PIN << 8 | NO_PIN << 12)
    board.pin(tx, line=(unit, 0), enable="always", group=group, cluster=cluster, idle=1)
    return program


class Uart:
    """The host side. thread, unit, cluster and the format as given to add()."""

    def __init__(self, link, *, thread=0, unit=None, cluster=0, data_bits=8, parity="none", stop_bits=1,
                 patience=1000):
        """patience: how long without progress before TimeoutError, in units of 65536 clocks of the chip
        (1.1 ms at 60 MHz). The chip's clock, because a count of polls depends on the speed of the host."""
        self.link, self.cluster, self.patience = link, cluster, patience
        self.frame = Frame(data_bits, parity, stop_bits)
        self.unit = thread // 2 if unit is None else unit
        self.page = isa.data_address(thread)
        self.head = self._get(TX_HEAD)
        self.tail = self._get(RX_TAIL)

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def send(self, data):
        """Returns when all the bytes are in the chip, not yet on the wire: see flush()."""
        data = [self.frame.encode(byte) for byte in data]
        since = None
        while data:
            room = TX_SIZE - ((self.head - self._get(TX_TAIL)) & 0xFFFF)
            if not room:
                since = self._waited(since)
                continue
            since = None
            at = self.head % TX_SIZE
            count = min(room, len(data), TX_SIZE - at)
            self.link.write(self.cluster, self.page + TX_RING + at, data[:count])
            del data[:count]
            self.head = (self.head + count) & 0xFFFF
            self._put(TX_HEAD, self.head)

    def flush(self):
        """Returns when the last stop bit has left."""
        since = tail = None
        while (self._get(TX_TAIL) != self.head
               or self.link.read_word(self.cluster, isa.lu_address(self.unit, "STAT")) & 3):
            now = self._get(TX_TAIL)
            since, tail = self._waited(since if now == tail else None), now

    def _waited(self, since):
        """Call each time there is nothing to do, with what the last call gave."""
        now = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
        if since is None:
            return now
        if (now - since) & 0xFFFF > self.patience:
            raise TimeoutError("the UART does not move: is the thread running?")
        return since

    def waiting(self):
        """Received bytes that receive() can give now."""
        return (self._get(RX_HEAD) - self.tail) & 0xFFFF

    def receive(self, count=None):
        """List of Received: data, and whether it had a framing or parity error, or follows lost bytes.

        Without count, what has arrived by now. With count, waits for that many."""
        if count is None:
            count = self.waiting()                  # once: while bytes keep coming there would be no end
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
            for word in self.link.read(self.cluster, self.page + RX_RING + at, ready):
                result.append(self.frame.decode(word))
            self.tail = (self.tail + ready) & 0xFFFF
            self._put(RX_TAIL, self.tail)
        return result

    def lost(self):
        """Bytes dropped since the load because nobody took them: in the ring, and in the line unit."""
        unit = self.link.read_word(self.cluster, isa.sys_address("ERR2")) >> self.unit & 1
        return self._get(LOST), bool(unit)
