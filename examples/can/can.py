"""CAN 2.0A and 2.0B controller: one thread and its line unit.

    port = can.add(board, rate=500_000)             # before board.plan().apply(link)
    bus = can.Can(link, port)
    bus.send(0x123, b"hello")
    frame = bus.receive()
"""
from collections import namedtuple
from pathlib import Path

from quartet import isa

HERE = Path(__file__).parent

# Page of the thread. The first part has the same names in can.s
REQUEST, GROUPS, FLAG, HEAD, TAIL, DROPPED, ERRORS, TEC, REC, LAST_ERROR = range(10)
CONSTANTS, P_LIST, KIND, BODY, ARBITRATION, P_LISTS, P_RING = 10, 32, 61, 62, 63, 64, 76
SLOTS, SLOT_WORDS, NEXT_SLOT = 15, 12, 11
JOIN, RECOVER = 2, 128              # GROUPS

STRICT, NEED_ACK, K_RECEIVER = 0x10, 0x40, 0x38
ONES = 0xFFFF
ZEROS = isa.TXC_CRC | 5 - 1          # TXC of five dominant bits: the CRC register, which is 0 outside of a frame
MAX_WAIT = 32767                    # clocks, for `sync`
START = 39                          # clocks from the deadline of the intermission to the shifter, at most

BASE = isa.CTRL_FABEN | isa.CTRL_MSB | isa.CTRL_CRCSYNC | isa.CTRL_TXSYNC
OFF = BASE & ~isa.CTRL_CRCSYNC | isa.CTRL_HUNT      # also goes to TXC, where bit 7 is PASSIVE and bit 4 would be STRICT
TRAILER = BASE | isa.CTRL_HUNT | isa.CTRL_TXEN
SEND = BASE | isa.CTRL_TXEN

Frame = namedtuple("Frame", "identifier data extended remote dlc")
Port = namedtuple("Port", "cluster thread bit")
Status = namedtuple("Status", "state transmit_errors receive_errors errors last_error dropped")


class CanError(Exception):
    pass


def _listen(bits):
    return TRAILER | isa.CTRL_RXEN | (bits - 1) << isa.CTRL_RXNB_SHIFT


def _word(bits, tags=0, data=ONES):
    """Size and tags, data: a pair for the shifter."""
    return [bits - 1 | tags, data]


def _intermission(bits, bit, sync):
    """Clocks from that `sync` to the deadline after the second bit of the intermission, so many bits later. As late as a frame that
    waits allows, because the clock of who pulls that bit down may be slow, and a late edge in it moves the sample point by up to 3/4 of a
    bit. The next look of the program comes some 12 clocks after the deadline, so it can be 8 clocks before that."""
    return bits * bit - sync + min(bit - START, 3 * bit // 4 - 8)


def bit_time(hz, rate):
    """Clocks of a bit, of its part before the sample point and of the rest. The rest is also the largest jump of the
    resynchronisation, in both directions."""
    bit = round(hz / rate)
    rest = bit // 4
    if bit < 60 or 11 * bit + bit // 2 > MAX_WAIT:
        raise CanError("a bit needs 60 to %d clocks, not %d" % (MAX_WAIT * 2 // 23, bit))
    if abs(bit * rate / hz - 1) > 500e-6:
        raise CanError("%d bit/s is not a whole number of clocks" % rate)
    return bit, bit - rest, rest


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0",), hz=60_000_000, rate=500_000):
    """pins: one pin for a wire that everybody pulls down, or (receive, transmit) for a transceiver. Its transmit input needs a
    pull-up and a `uio` pin: the `uo` pins are low until the configuration arrives, and that would block the bus."""
    from quartet.asm import assemble_file
    thread, = threads
    own = thread // 2                   # a thread waits without a mask for the flags of its own unit
    if unit not in (None, own):
        raise CanError("thread %d works with line unit %d" % (thread, own))
    receive, transmit = pins[0], pins[-1]
    bit, before, rest = bit_time(hz, rate)
    page = isa.data_address(thread)

    # Two words, and the clocks from the start of the second one to the second bit of the intermission
    good = _word(7, STRICT) + _word(3, STRICT) + [_intermission(3, bit, 49)]
    damaged = _word(2, STRICT | NEED_ACK)                           # its first bit is an error in any case
    delimiter = _word(5, STRICT) + _word(3, STRICT) + [_intermission(3, bit, 49)]
    lists = page + P_LISTS
    ring = [page + P_RING + SLOT_WORDS * i for i in range(SLOTS)]
    # The program sees the end of a flag 5 to 20 clocks late, and starts its times 8 clocks after that. With bit - 12 it looks 5 to
    # 21 clocks after the next sample point. In a longer bit it looks later, because an edge can move that point by `rest`. The deadline
    # after 8 more bits has to come behind a look at the last one, which is up to 16 clocks old: at 1 Mbit/s 8 to 16 clocks are right there.
    # BIT: in a passive flag the program looks every 20 clocks, and each look sets the deadline again. Measured at 1 Mbit/s with
    # `break_after_a_passive_flag` and the grid of verif/random/grid, for nodes up to 6250 ppm away: bit + 1 to bit + 4 are right in every
    # phase. With less the deadline can come before the next sample point, and with more the flag after the next error one bit late.
    # 12 - bit: for a receiver that deadline is due at once, and the next ones are 8 bits apart.
    constants = [OFF, _listen(13), SEND, TRAILER, _listen(5), _listen(8), _listen(9), _listen(15), _listen(16), ZEROS,
                 bit + 2 + min(rest + 2, (bit - 60) // 2), 8 * bit, 12 - bit & 0xFFFF, 10 * bit + bit // 2 - 12, 11 * bit,
                 page + P_LIST, lists, lists + len(good + damaged), ONES, 7 * bit + 12, bit - 12 + min(rest + 2, bit - 60), ZEROS | 0x20]
    data = dict.fromkeys(range(256), 0)         # the whole page, because the host reads slots that were not filled up
    data.update({GROUPS: JOIN, HEAD: ring[0], TAIL: ring[-1]})
    data.update(enumerate(constants, CONSTANTS))
    data.update(enumerate(good + damaged + delimiter, P_LISTS))
    data[KIND] = K_RECEIVER
    data.update({slot - page + NEXT_SLOT: following for slot, following in zip(ring, ring[1:] + ring[:1])})

    board.thread(thread, assemble_file(HERE / "can.s"), data=data, group=group, cluster=cluster)
    board.line_unit(own, group=group, cluster=cluster, fabric=HERE / "can.v", ctrl=_listen(13), div=before, mid=rest - 1,
                    sync=0b11111110, psel=0xFFF0 | isa.READ_PINS.index(receive), poly=0x8B320000)
    if receive == transmit:
        board.pin(transmit, line=(own, 0), cluster=cluster, enable="opendrain", idle=1)
    else:
        board.pin(transmit, line=(own, 0), cluster=cluster, enable="always", idle=1)
    return Port(cluster, thread, bit)


def encode(frame, bit):
    """BODY, ARBITRATION and the list of words of a frame."""
    ident, data, extended, remote, dlc = frame
    if not (0 <= ident < 1 << (29 if extended else 11) and 0 <= dlc <= 15 and len(data) == (0 if remote else min(dlc, 8))):
        raise CanError("not a frame: %r" % (frame,))
    if extended:                        # start 0, 11 bits, SRR 1, IDE 1, 18 bits, RTR
        arbitration = [_word(16, 0, (ident >> 18) << 4 | 0b1100 | ident >> 16 & 3), _word(15, 0, ident >> 1 & 0x7FFF),
                       _word(2, 0, (ident & 1) << 1 | remote)]         # the program has no time for a word of one bit here
    else:
        arbitration = [_word(13, 0, ident << 1 | remote)]
    body = [_word(4, STRICT, dlc)]
    for i in range(0, len(data), 2):
        pair = data[i:i + 2]
        body.append(_word(8 * len(pair), STRICT, int.from_bytes(pair, "big")))
    body += [[14 | STRICT | isa.TXC_CRC, 0], _word(1, STRICT)]      # and the CRC delimiter
    # Two dominant bits between both parts give the program the time to see whether it lost the last bit of the arbitration.
    words = arbitration + [_word(2, 0, 0)] + body
    # Acknowledge, its delimiter and end of frame, intermission. The program looks at bit 7 of the last two: see `alone`.
    words += [_word(1, NEED_ACK), _word(8, STRICT), _word(2, STRICT, 0b11)]
    return len(body) - 1, len(arbitration) + 1, sum(words, []) + [_intermission(2, bit, 53)]


def decode(slot):
    """Frame from the words of a slot of the ring."""
    first, control = slot[0], slot[2]
    ident, extended = first >> 2, bool(first & 1)
    remote = bool(control & 0x40 if extended else first & 2)
    if extended:
        ident = ident << 18 | slot[1] << 2 | control >> 7
    dlc = control & 15
    return Frame(ident, bytes(slot[3:3 + (0 if remote else min(dlc, 8))]), extended, remote, dlc)


class Can:
    """Host side. Every wait is a number of reads, so nothing blocks for ever."""

    def __init__(self, link, port):
        self.link, self.cluster, self.thread, self.bit = link, port.cluster, port.thread, port.bit
        self.page = isa.data_address(port.thread)

    def _read(self, index, count=1):
        return self.link.read(self.cluster, self.page + index, count)

    def _write(self, index, words):
        self.link.write(self.cluster, self.page + index, words)

    def start(self, identifier, data=b"", extended=False, remote=False, dlc=None):
        """Gives a frame to the chip, which repeats it until somebody acknowledges it."""
        if self._read(REQUEST)[0] == 1:
            raise CanError("the last frame is still waiting")
        body, arbitration, words = encode(Frame(identifier, bytes(data), extended, remote, len(data) if dlc is None else dlc), self.bit)
        self._write(P_LIST, words)
        self._write(BODY, [body, arbitration])
        self._write(REQUEST, 1)

    def waiting(self):
        return self._read(REQUEST)[0] == 1

    def cancel(self):
        """No more attempts. One that has already started goes on, so leave it the time of a frame before the next `start`."""
        self._write(REQUEST, 0)

    def send(self, identifier, data=b"", extended=False, remote=False, dlc=None, reads=1000):
        """Sends a frame and waits for the acknowledge."""
        self.start(identifier, data, extended, remote, dlc)
        for _ in range(reads):
            if not self.waiting():
                return
        self.cancel()
        raise CanError("not sent: %s" % (self.status(),))

    def receive(self, reads=1):
        """Oldest frame that was not read yet, or None."""
        for _ in range(reads):
            head, tail = self._read(HEAD, 2)
            slot = self.link.read_word(self.cluster, tail + NEXT_SLOT)
            if slot != head:
                frame = decode(self.link.read(self.cluster, slot, NEXT_SLOT))
                self._write(TAIL, slot)
                return frame
        return None

    def status(self):
        """`last_error` is what the chip was doing at the last error: "acknowledge" means from the acknowledge slot of its frame on."""
        transmit, receive = self._read(TEC, 2)
        dropped, errors = self._read(DROPPED, 2)
        last, = self._read(LAST_ERROR)
        state = "bus-off" if transmit > 255 else "passive" if max(transmit, receive) > 127 else "active"
        return Status(state, transmit, receive, errors, _kind(last) if errors else None, bool(dropped))

    def recover(self):
        """After bus-off: take part again when the bus was free 128 times for 11 bits."""
        run = isa.sys_address("RUN")
        running = self.link.read_word(self.cluster, run)
        self.link.write(self.cluster, run, running & ~(1 << self.thread))
        self._write(TEC, [0, 0])
        self._write(GROUPS, RECOVER)
        self.link.write(self.cluster, run, running | 1 << self.thread)
        self._write(GROUPS, JOIN)       # for the next start: the thread has read it with its first instruction


def _kind(last):
    last &= 0x3F
    if 0 < last < 7:                    # the words that were left
        return "arbitration"
    return {0: "sending", 7: "sending", 0x37: "acknowledge", K_RECEIVER: "receiving", 0x18: "CRC"}.get(last, "delimiter")
