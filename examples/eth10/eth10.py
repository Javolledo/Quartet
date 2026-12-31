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
TICK = 40 * BIT                                 # clocks between two looks at a request to send, or at the end of a frame
WORK = 76                                       # and clocks of each look, about
PULSES = 16 * HZ // 1000 // (TICK + WORK)       # 16 ms. The standard asks for 8 to 24

# Page of the thread, as in eth10.s. After it comes the list to send, and then the buffers to receive.
REQUEST, HEAD, TAIL, DAMAGED, LINK = range(5)
CONSTANTS, LISTS = 5, 13
NEXT, END, LAST, WORDS = range(4)

PREAMBLE = b"\x55" * 7 + b"\xd5"
RAW_WORDS = [0b111, 0, 0, 0, 0, 0]              # 3 positive bits end a frame. With the silence after them it is the gap of 96 bits
MANCHESTER, MANCHESTER_BYTE = 15, 7             # TXC
SHORTEST, LONGEST = 64, 1518                    # bytes, with the CRC

Port = namedtuple("Port", "cluster page list longest")
Status = namedtuple("Status", "link damaged waiting")


class EthernetError(Exception):
    pass


def _list_words(size):
    return 1 + (len(PREAMBLE) + size + 1) // 2 + len(RAW_WORDS)


def _room(size):
    return (size + 1) // 2 + 1                  # one more, to notice the frames that are too long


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
    first = page + LISTS + _list_words(longest_send)
    size = WORDS + _room(longest_receive)
    buffers = list(range(first, end - size + 1, size))
    if not buffers or end > isa.MEM_WORDS:
        raise EthernetError("frames of %d and %d bytes do not fit into %d pages from thread %d on"
                            % (longest_send, longest_receive, 1 + pages, thread))
    on = isa.CTRL_TXEN | isa.CTRL_FABEN | isa.CTRL_HUNT | 15 << isa.CTRL_RXNB_SHIFT
    memory = [0] * (end - page)                 # all of it, because the host may read a word that nobody wrote
    memory[HEAD] = memory[TAIL] = buffers[0]
    memory[CONSTANTS:LISTS] = [page + LISTS, _room(longest_receive), TICK, PULSES, 0xDD7B, 0xC704,
                               on | isa.CTRL_RXEN, on]
    for buffer, following in zip(buffers, buffers[1:] + buffers[:1]):
        memory[buffer - page + NEXT] = following

    board.thread(thread, assemble_file(HERE / "eth10.s"), data=dict(enumerate(memory[:isa.PAGE_WORDS])), group=group,
                 cluster=cluster)
    if pages:
        board.memory(page + isa.PAGE_WORDS, memory[isa.PAGE_WORDS:], group=group, cluster=cluster)
    board.line_unit(own, group=group, cluster=cluster, fabric=HERE / "eth10.v", ctrl=on, div=BIT, mid=BIT // 2,
                    sync=PREAMBLE[-1], psel=0xFFF0 | isa.READ_PINS.index(receive), poly=0x04C11DB7, seed=0xFFFFFFFF)
    for line, pin in enumerate((plus, minus)):
        board.pin(pin, line=(own, line), cluster=cluster, enable="always", idle=0)
    return Port(cluster, page, page + LISTS, longest_send)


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
    """Host side. Every wait is a number of reads, so nothing blocks for ever."""

    def __init__(self, link, port):
        self.link, self.port = link, port

    def _read(self, index, count=1):
        return self.link.read(self.port.cluster, self.port.page + index, count)

    def _write(self, index, words):
        self.link.write(self.port.cluster, self.port.page + index, words)

    def start(self, frame):
        """Gives a frame to the chip, from the destination to the end of the data. The CRC is added here."""
        frame = with_crc(frame)
        if len(frame) > self.port.longest:
            raise EthernetError("%d bytes, but the longest frame has %d" % (len(frame), self.port.longest))
        if self.sending():
            raise EthernetError("the last frame is still waiting")
        words = encode(frame)
        self.link.write(self.port.cluster, self.port.list, words)
        self._write(REQUEST, len(words) - 2)    # the program sends the first word without counting

    def sending(self):
        return bool(self._read(REQUEST)[0])

    def send(self, frame, reads=1000):
        """Sends a frame and waits until it is out."""
        self.start(frame)
        for _ in range(reads):
            if not self.sending():
                return
        raise EthernetError("the chip does not send")

    def receive(self, reads=1):
        """Oldest frame that was not read yet, without its CRC, or None. The chip has already checked the CRC."""
        for _ in range(reads):
            buffer = self._read(TAIL)[0]
            following, end, last = self.link.read(self.port.cluster, buffer, WORDS)
            if end:
                odd = (last >> 8 & 15) == 8     # bits that came after the last whole word
                count = end - buffer - WORDS + odd
                words = self.link.read(self.port.cluster, buffer + WORDS, count) if count else []
                self.link.write(self.port.cluster, buffer + END, 0)
                self._write(TAIL, following)
                data = b"".join(word.to_bytes(2, "little") for word in words)
                if odd:
                    data = data[:-1]
                if len(data) >= SHORTEST:
                    return data[:-4]
        return None

    def status(self):
        """link: the other end sends pulses or frames. damaged: frames that were dropped, modulo 65536."""
        damaged, link = self._read(DAMAGED, 2)
        return Status(bool(link), damaged, self.sending())
