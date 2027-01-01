"""T3: examples/uart against the Pi's pl011 at four rates. Negative control: the Pi at half the rate."""
import random

from quartet.board import Board
from rig import Failed
from uart import Uart, add

LIMIT = 200
RATES = (9600, 115200, 460800, 921600)
BLOCK = 96                                      # the chip holds 128 received bytes while JTAG is busy


def write_all(rig, tty, data, limit=5.0):
    end = rig.pi.now() + limit
    while data:
        data = data[tty.write(data):]
        if rig.pi.now() > end:
            raise Failed("ttyAMA0 does not take bytes")
        if data:
            rig.pi.sleep(0.005)


def read_exactly(rig, tty, count, limit=3.0):
    """count bytes, or fewer if they stop coming."""
    got, end = b"", rig.pi.now() + limit
    while len(got) < count and rig.pi.now() < end:
        got += tty.read(0.05)
    return got


def load(rig, baud):
    rig.release_all()
    board = Board()
    add(board, baud=baud, pins=("uio0", "ui3"), hz=rig.card.hz)
    rig.load(("uart:%d" % baud,), board)
    rig.connect("J2", "ui3")                    # GPIO14, the Pi transmits: an input of the chip
    rig.connect("K2", "uio0")                   # GPIO15, the Pi receives
    return Uart(rig.card.link)


def open_tty(rig, baud):
    tty = rig.pi.tty(baud)
    rig.undo(tty.close)
    rig.pi.sleep(0.05)
    tty.flush_input()
    return tty


def test(rig):
    total = rig.size(4096, 192)
    rig.card.clear()
    for number, baud in enumerate(RATES):
        seed = 3001 + number
        port = load(rig, baud)
        tty = open_tty(rig, baud)
        before = tty.counters()
        rng = random.Random(seed)
        to_chip = bytes(rng.randrange(256) for _ in range(total))
        to_pi = bytes(rng.randrange(256) for _ in range(total))
        at_pi, at_chip, flags = bytearray(), [], 0
        start = rig.pi.now()
        try:
            for i in range(0, total, BLOCK):
                out = to_chip[i:i + BLOCK]
                write_all(rig, tty, out)
                port.send(to_pi[i:i + BLOCK])
                at_pi += read_exactly(rig, tty, len(to_pi[i:i + BLOCK]))
                got = port.receive(len(out))
                at_chip += [frame.data for frame in got]
                flags += sum(frame.framing or frame.parity or frame.lost for frame in got)
        except TimeoutError as error:           # a byte that never arrives
            rig.info("%d baud stopped: %s" % (baud, error))
        after = tty.counters()
        moved = {name: after[name] - before[name] for name in after if after[name] != before[name]}
        rig.check(bytes(at_chip) == to_chip, "%d baud, seed %d: %d bytes Pi to chip equal" % (baud, seed, total),
                  "%d arrived" % len(at_chip))
        rig.check(bytes(at_pi) == to_pi, "%d baud, seed %d: %d bytes chip to Pi equal" % (baud, seed, total),
                  "%d arrived" % len(at_pi))
        rig.check(flags == 0 and port.lost() == (0, False), "%d baud: no framing, parity or lost in the chip" % baud,
                  "%d flags, lost %s" % (flags, port.lost()))
        rig.check(not moved, "%d baud: the error counters of the Pi's port do not move" % baud, moved)
        rig.info("%d baud, time in s" % baud, round(rig.pi.now() - start, 1))
        tty.close()
        rig.undos.remove((tty.close, ()))

    port = load(rig, 115200)
    tty = open_tty(rig, 57600)
    data = bytes(random.Random(3005).randrange(256) for _ in range(32))
    write_all(rig, tty, data)
    port.send(data)
    rig.pi.sleep(0.5)
    at_pi = read_exactly(rig, tty, 4096, 0.2)
    at_chip = bytes(frame.data for frame in port.receive())
    rig.control(at_pi != data and at_chip != data, "the Pi at 57600 and the chip at 115200 do not get the bytes",
                "%d and %d bytes came" % (len(at_pi), len(at_chip)))
