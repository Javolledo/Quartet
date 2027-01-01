"""T8b: a UART stream both ways while the I2C sensor beside it is replaced 20 times.
Negative control (not in PLAN.md): the wire to the Pi released for 100 ms of a stream.

One program does both, because only one can hold JTAG. So every JTAG command of a replacement is preceded by a pump()
that moves the UART bytes. The chip keeps 128 received bytes, 11 ms at 115200 baud, and a byte
costs 32 bits of JTAG in the two directions: rate() takes the baud rate that JTAG can feed."""
import random
import threading

from i2c import add as add_i2c
from quartet import isa
from quartet.board import Board
from quartet.link import Link
from rig import Failed
from t3_uart import open_tty
from uart import RX_RING, RX_SIZE, RX_TAIL, TX_HEAD, TX_RING, TX_SIZE, TX_TAIL, Uart
from uart import add as add_uart

LIMIT = 400
RATES = (115200, 57600, 38400, 19200, 9600)
JTAG_BITS = 5                                   # of TCK for each baud, by PLAN.md
REGISTERS = {0x2B: b"\x2b\x12\x34\x56", 0x2C: b"\x2c\xc0\xde\x99"}
AHEAD = 256                                     # bytes that the Pi has sent and the host has not seen yet
PIECE = 32


class Stream:
    """Random bytes in both directions, moved a piece at a time by pump()."""

    def __init__(self, rig, port, tty, seed=8002):
        self.rig, self.port, self.tty = rig, port, tty
        self.rng = [random.Random(seed), random.Random(seed + 10000)]
        self.to_chip, self.to_pi = bytearray(), bytearray()     # what was sent
        self.at_chip, self.at_pi = bytearray(), bytearray()     # what arrived
        self.waiting, self.flags = b"", 0

    def pump(self, feed=True):
        """One turn costs as few JTAG scans as it can: the time of a scan decides whether the stream keeps up."""
        port = self.port
        if feed:
            if not self.waiting and len(self.to_chip) - len(self.at_chip) < AHEAD:
                self.waiting = self.rng[0].randbytes(AHEAD // 2)
            taken = self.tty.write(self.waiting) if self.waiting else 0
            self.to_chip += self.waiting[:taken]
            self.waiting = self.waiting[taken:]
        tx_tail, rx_head = port.link.read(port.cluster, port.page + TX_TAIL, 2)     # two neighbours, one scan
        ready = rx_head - port.tail & 0xFFFF
        if ready:
            words = []
            for at, count in spans(port.tail, ready, RX_SIZE):
                words += port.link.read(port.cluster, port.page + RX_RING + at, count)
            port.tail = port.tail + ready & 0xFFFF
            port._put(RX_TAIL, port.tail)
            for frame in map(port.frame.decode, words):
                self.at_chip.append(frame.data)
                self.flags += frame.framing or frame.parity or frame.lost
        room = TX_SIZE - (port.head - tx_tail & 0xFFFF) & ~3        # randbytes in fours: one stream at any pace
        if feed and room >= PIECE:
            data = self.rng[1].randbytes(room)
            sent = 0
            for at, count in spans(port.head, room, TX_SIZE):
                port.link.write(port.cluster, port.page + TX_RING + at,
                                [port.frame.encode(byte) for byte in data[sent:sent + count]])
                sent += count
            port.head = port.head + room & 0xFFFF
            port._put(TX_HEAD, port.head)
            self.to_pi += data
        self.at_pi += self.tty.read(0)

    def during(self, function, *args):
        """function(*args), with the stream moving meanwhile: a read on I2C would leave it alone for milliseconds."""
        result = []
        other = threading.Thread(target=lambda: result.append(function(*args)), daemon=True)
        other.start()
        while other.is_alive():
            self.pump()
        if not result:
            raise Failed("%s did not return" % function.__name__)
        return result[0]

    def moved(self):
        return len(self.at_chip), len(self.at_pi)

    def drain(self, limit=3.0):
        """Until everything sent has arrived, or nothing arrives any more."""
        end = self.rig.pi.now() + limit
        last = None
        while self.rig.pi.now() < end:
            self.pump(feed=False)
            if len(self.at_chip) >= len(self.to_chip) and len(self.at_pi) >= len(self.to_pi):
                return
            if self.moved() != last:
                last, end = self.moved(), self.rig.pi.now() + limit


def spans(counter, count, size):
    """count words of a ring from counter: one piece, or two where it wraps."""
    first = min(count, size - counter % size)
    return [(counter % size, first)] + ([(0, count - first)] if count > first else [])


def missing(sent, got):
    at = next((i for i, (a, b) in enumerate(zip(sent, got)) if a != b), None)
    return "%d sent, %d arrived%s" % (len(sent), len(got), "" if at is None else ", first difference at %d" % at)


def rate(rig):
    """The fastest of RATES that the measured TCK can feed."""
    start = rig.pi.now()
    rig.card.link.read(0, isa.data_address(0), isa.MEM_WORDS)
    tck = 16 * (isa.MEM_WORDS + 2) / (rig.pi.now() - start)
    baud = next((baud for baud in RATES if JTAG_BITS * baud <= tck), None)
    rig.info("TCK is about %d kHz, so the stream runs at baud" % (tck / 1000), baud)
    if baud is None:
        raise Failed("JTAG is too slow for a stream of 9600 baud")
    return baud


def boards(rig, baud):
    """The same board with the sensor at 0x2B and at 0x2C."""
    hz = rig.card.hz
    made = {}
    for address, registers in REGISTERS.items():
        board = made[0x2B].copy() if made else Board()
        if made:
            board.drop_thread(2)
            board.drop_pin("uio2")
            board.drop_pin("uio3")
        else:
            add_uart(board, threads=(0,), baud=baud, pins=("uio0", "ui3"), hz=hz)
        add_i2c(board, role="target", threads=(2,), address=address, pins=("uio2", "uio3"), registers=registers, hz=hz)
        made[address] = board
    return made


def read_sensor(rig, address):
    """The four registers, or None if nobody answers at the address."""
    try:
        return rig.pi.i2c_read(3, address, b"\x00", 4)
    except OSError:
        return None


def test(rig):
    rig.inputs(3, 4)
    rig.fresh()
    baud = rate(rig)
    made = boards(rig, baud)
    rig.load(("uart:%d" % baud, "target:43"), made[0x2B])
    rig.connect("J2", "ui3")                    # GPIO14 stays with the serial port, which drives it
    rig.connect("K2", "uio0")
    rig.connect("H5", "uio2")
    rig.connect("J5", "uio3")
    rig.i2c_bus(sda=4, scl=3)
    tty = open_tty(rig, baud)
    before = tty.counters()
    link = rig.card.link
    stream = Stream(rig, Uart(link), tty)
    start = rig.pi.now()

    def transfer(data):
        stream.pump()
        return link.transfer(data)

    between = Link(transfer, sent=link.sent)    # every command of a load goes after a pump()
    swaps, good, flowed, current = rig.size(20, 3), 0, 0, 0x2B
    try:
        if read_sensor(rig, current) != REGISTERS[current]:
            raise Failed("the sensor does not answer before the first replacement")
        for _ in range(swaps):
            new = 0x2C if current == 0x2B else 0x2B
            for _ in range(4):
                stream.pump()
            seen = stream.moved()
            kinds = ("uart:%d" % baud, "target:%d" % new)
            rig.load(kinds, made[new], previous=made[current], longest=16, link=between)
            flowed += all(a > b for a, b in zip(stream.moved(), seen))
            good += (stream.during(read_sensor, rig, new) == REGISTERS[new]
                     and stream.during(read_sensor, rig, current) is None)   # the old address: no answer at all
            current = new
        stream.drain()
    except TimeoutError as error:
        rig.info("the stream stopped: %s" % error)
    seconds = rig.pi.now() - start
    after = tty.counters()
    moved = {name: after[name] - before[name] for name in after if after[name] != before[name]}
    rig.check(good == swaps, "after each of %d replacements the new address answers and the old one does not" % swaps,
              "%d of %d" % (good, swaps))
    rig.check(flowed == swaps, "bytes moved in both directions during every replacement", "%d of %d" % (flowed, swaps))
    rig.check(bytes(stream.at_chip) == bytes(stream.to_chip) and stream.flags == 0 and stream.port.lost() == (0, False),
              "seed 8002: not one UART byte from the Pi lost or wrong", missing(stream.to_chip, stream.at_chip))
    rig.check(bytes(stream.at_pi) == bytes(stream.to_pi) and not moved,
              "seed 8002: not one UART byte to the Pi lost or wrong",
              "%s %s" % (missing(stream.to_pi, stream.at_pi), moved))
    rig.info("Pi to chip, bytes per second of %d" % (baud // 10), round(len(stream.at_chip) / seconds))
    rig.info("chip to Pi, bytes per second of %d" % (baud // 10), round(len(stream.at_pi) / seconds))

    tty.flush_input()
    stream.at_pi, stream.to_pi = bytearray(), bytearray()
    data = random.Random(8003).randbytes(48)
    rig.release("K2")
    stream.port.send(data)
    rig.pi.sleep(0.1)
    got = tty.read(0.1)
    rig.control(got != data, "with K2 released the bytes to the Pi are missed", "%d of 48 arrived" % len(got))
