"""10BASE-T interface, full duplex: one thread and its line unit.

    port = eth10.add(board)                         # before board.plan().apply(link)
    net = eth10.Ethernet(link, port)
    net.send(destination + source + kind + payload)
    frame = net.receive()
"""
from binascii import crc32
from collections import namedtuple
from pathlib import Path

from quartet import isa

HERE = Path(__file__).parent

BIT = 6                                         # clocks: eth10.v counts them
HZ = 10_000_000 * BIT
LOOK = 26 * 4                                   # clocks between two looks at a request to send, when nothing happens
PULSES = 11 * HZ // 1000 // LOOK                # 11 ms. Up to twice as long with frames coming in or without a link. The standard asks for 8 to 24

# Page of the thread, as in eth10.s. After TABLE, with a word for each buffer, come the request, the list to send and the buffers.
HEAD, CONSTANTS, PULSE_LOOKS, STATE, HEARD, DAMAGED, TABLE = 0, 1, 3, 11, 12, 13, 15
NEXT, FULL, WORDS = range(3)

PREAMBLE = b"\x55" * 7 + b"\xd5"
RAW_WORDS = [0b111, 0, 0, 0, 0, 0]              # 3 positive bits end a frame. The rest is the gap, see `start` in eth10.s
MANCHESTER, MANCHESTER_BYTE = 15, 7             # TXC
SHORTEST, LONGEST = 64, 1518                    # bytes, with the CRC
SEED = 0x65224FA9                               # of the CRC: all ones after the last 7 bits of the start pattern, see eth10.v

Port = namedtuple("Port", "cluster page list longest buffers")
Status = namedtuple("Status", "link damaged")


class EthernetError(Exception):
    pass


def _list_words(size):
    return 1 + (len(PREAMBLE) + size + 1) // 2 + len(RAW_WORDS)


def _room(size):
    return size // 2 + 1                        # the last one has the byte of an odd length, or shows that a frame is too long


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("ui3", "uio0", "uio1"), hz=HZ, pages=0,
        longest_send=128, longest_receive=128):
    """pins: receive (positive wire), transmit positive, transmit negative. The levels are those of a digital line receiver
    and driver: both wires low is silence.

    pages: how many pages of data memory after the one of the thread belong to it too, so their threads cannot have data.
    The longest frames are in bytes with their CRC. The list to send takes what it needs, and the rest is for received frames."""
    from quartet.asm import assemble_file
    thread, = threads
    own = thread // 2                           # a thread waits without a mask for the flags of its own unit
    if unit not in (None, own):
        raise EthernetError("thread %d works with line unit %d" % (thread, own))
    if hz != HZ:
        raise EthernetError("the clock has to be %d Hz" % HZ)
    if not (SHORTEST <= longest_send <= LONGEST and SHORTEST <= longest_receive <= LONGEST):
        raise EthernetError("a frame has %d to %d bytes" % (SHORTEST, LONGEST))
    receive, plus, minus = pins
    page = isa.data_address(thread)
    end = page + isa.PAGE_WORDS * (1 + pages)
    room = _room(longest_receive)
    count = max(0, end - page - TABLE - 1 - _list_words(longest_send)) // (1 + WORDS + room)
    if not count or end > isa.MEM_WORDS:
        raise EthernetError("frames of %d and %d bytes do not fit into %d pages from thread %d on"
                            % (longest_send, longest_receive, 1 + pages, thread))
    request = page + TABLE + count
    to_send = request + 1
    buffers = [to_send + _list_words(longest_send) + i * (WORDS + room) for i in range(count)]
    on = isa.CTRL_TXEN | isa.CTRL_FABEN | isa.CTRL_HUNT | 15 << isa.CTRL_RXNB_SHIFT
    memory = [0] * (end - page)                 # all of it, because the host may read a word that nobody wrote
    memory[HEAD] = buffers[0]
    memory[CONSTANTS:STATE] = [to_send, room, PULSES, 0xDD7B, 0xC704, on | isa.CTRL_RXEN, on, on & ~isa.CTRL_HUNT,
                                longest_receive - SHORTEST + 1, request]
    for i, buffer in enumerate(buffers):
        memory[buffer - page + NEXT] = buffers[(i + 1) % count]
        memory[buffer - page + FULL] = page + TABLE + i

    board.thread(thread, assemble_file(HERE / "eth10.s"), data=dict(enumerate(memory[:isa.PAGE_WORDS])), group=group,
                 cluster=cluster)
    if pages:
        board.memory(page + isa.PAGE_WORDS, memory[isa.PAGE_WORDS:], group=group, cluster=cluster)
    board.line_unit(own, group=group, cluster=cluster, fabric=HERE / "eth10.v", ctrl=on, div=BIT, mid=BIT // 2,
                    sync=PREAMBLE[-1], psel=0xFFF0 | isa.READ_PINS.index(receive), poly=0x04C11DB7, seed=SEED)
    for line, pin in enumerate((plus, minus)):
        board.pin(pin, line=(own, line), cluster=cluster, enable="always", idle=0)
    return Port(cluster, page, to_send, longest_send, buffers)


def with_crc(frame):
    """Fills a frame up to the shortest one and adds its CRC."""
    frame = bytes(frame) + bytes(max(0, SHORTEST - 4 - len(frame)))
    return frame + crc32(frame).to_bytes(4, "little")


def encode(frame):
    """List of the program for a frame that has its CRC: TXC of the first word, and the words, low byte first."""
    data = PREAMBLE + frame
    odd = len(data) % 2
    words = [data[0]] if odd else []
    words += [data[i] | data[i + 1] << 8 for i in range(odd, len(data), 2)]
    return [MANCHESTER_BYTE if odd else MANCHESTER] + words + RAW_WORDS


class Ethernet:
    """Host side, one object from each load of the chip on. Every wait is a number of reads, so nothing blocks for ever.

    What limits the rate is the SPI port, so a look at the state is one short burst, and what it told is not read again."""

    def __init__(self, link, port):
        self.link, self.port = link, port
        self.idle = True                        # the chip can take a list
        self.full = [0] * len(port.buffers)     # the table of the program
        self.next = 0                           # buffer of the next frame
        self.list = [0] * _list_words(port.longest)

    def _read(self, address, count):
        return self.link.read(self.port.cluster, address, count)

    def _write(self, address, words):
        self.link.write(self.port.cluster, address, words)

    def _look(self):
        *self.full, request = self._read(self.port.page + TABLE, len(self.full) + 1)
        self.idle = not request

    def ready(self):
        """The last frame has started, so the chip can take the next one."""
        if not self.idle:
            self._look()
        return self.idle

    def send(self, frame, reads=1000):
        """Gives a frame to the chip, from the destination to the end of the data. The CRC is added here.

        It returns when the chip has the frame, not when it is out, so the next one can follow without a pause."""
        frame = with_crc(frame)
        if len(frame) > self.port.longest:
            raise EthernetError("%d bytes, but the longest frame has %d" % (len(frame), self.port.longest))
        if not any(self.ready() for _ in range(reads)):
            raise EthernetError("the chip does not send")
        words = encode(frame)
        # From the first word on, because the chip may still be reading the old list, but without the end that stays the same.
        new = max((i for i, word in enumerate(words) if word != self.list[i]), default=-1) + 1
        if new:
            self._write(self.port.list, words[:new])
        self.list[:len(words)] = words
        self._write(self.port.list - 1, len(words) - 2)       # the program sends the first word without counting
        self.idle = False

    def receive(self, reads=1):
        """Oldest frame that was not read yet, without its CRC, or None. The chip has already checked the CRC."""
        for _ in range(reads):
            if not self.full[self.next]:
                self._look()
                # The chip fills the buffers in order. If this one is free and another is not, a stop of the thread came
                # between the end of a frame and the step to the next buffer.
                count = len(self.full)
                self.next = next((i % count for i in range(self.next, self.next + count) if self.full[i % count]), self.next)
            if self.full[self.next]:
                frame = self._take()
                if frame:
                    return frame
        return None

    def _take(self):
        start = self.port.buffers[self.next] + WORDS
        size = self.full[self.next] - 2 * start - 4
        words = self._read(start, (size + 1) // 2)
        self._write(self.port.page + TABLE + self.next, 0)
        self.full[self.next] = 0
        self.next = (self.next + 1) % len(self.full)
        return b"".join(word.to_bytes(2, "little") for word in words)[:size]

    def status(self):
        """link: the other end sends pulses or frames. damaged: frames that were dropped, modulo 65536."""
        damaged, link = self._read(self.port.page + DAMAGED, 2)
        return Status(bool(link), damaged)
