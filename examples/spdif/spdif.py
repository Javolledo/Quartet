"""S/PDIF (IEC 60958-3, consumer digital audio): chip set-up and host driver, transmitter and receiver.

    board = Board()
    spdif.add_transmitter(board, rate=48000)            # thread 0, line unit 0, pin uo0
    spdif.add_receiver(board)                           # thread 2, line unit 1, pin ui3
    board.plan().apply(link)
    spdif.Transmitter(link).send([(left, right), ...])  # 24-bit signed samples
    frames = spdif.Receiver(link).receive(16)           # [(left, right), ...]
"""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent

# Transmitter, rate: DIV and the tag that chooses the pattern in spdif_tx.v
TX_RATES = {44100: (10, 0b0100), 48000: (9, 0b0000), 96000: (4, 0b1000)}
# Receiver: DIV and MID of the bit timer, and the sampling rates that they take. It tries them in this order.
RX_SETTINGS = ((25, 14, (44100, 48000)), (12, 6, (96000,)), (37, 21, (32000,)))

FS_CODES = {0x0: 44100, 0x2: 48000, 0x3: 32000, 0x8: 88200, 0xA: 96000}
WORD_24 = 0x0B                                  # channel status byte 4: words of 24 bits

# Pages of data memory, as in the programs
TX_HEAD, TX_TAIL, TX_UNDER, TX_CTRL, TXC_P, TXC_1, TXC_2, PRE_B, PRE_M, PRE_W, TXC_0 = range(11)
CS = 16
RX_HEAD, RX_TAIL, RX_LOST, RX_BAD, RX_LOCK, RX_CTRL = range(6)
SETTINGS = 8
RING, RING_SIZE, FRAME_WORDS = 128, 128, 4
RING_FRAMES = RING_SIZE // FRAME_WORDS

Frame = namedtuple("Frame", "left right valid block status user")
Status = namedtuple("Status", "rate copy pcm category accuracy raw")


class SpdifError(Exception):
    pass


def channel_status(rate, *, copy=True, category=0, accuracy=0):
    """The 24 bytes of consumer channel status for PCM of 24 bits. accuracy: 0 = level II (1000 ppm)."""
    code = {v: k for k, v in FS_CODES.items()}
    if rate not in code:
        raise ValueError("rate %s has no code; one of %s" % (rate, sorted(code)))
    if not 0 <= category <= 255 or accuracy not in (0, 1, 2):
        raise ValueError("category is a byte and accuracy 0, 1 or 2")
    return bytes([0x04 if copy else 0, category, 0, code[rate] | accuracy << 4, WORD_24]) + bytes(19)


def decode_status(raw):
    """raw: 24 bytes of consumer channel status."""
    if raw[0] & 1:
        raise SpdifError("professional channel status (AES3), which this driver does not read")
    return Status(FS_CODES.get(raw[3] & 15), bool(raw[0] & 4), not raw[0] & 2, raw[1], raw[3] >> 4 & 3, bytes(raw))


def pack(frames, valid=True, user=0):
    """[(left, right), ...] of 24-bit signed samples to the words of the transmit ring."""
    words = []
    flags = (0 if valid else 0x1000) | (user & 1) << 13
    for pair in frames:
        for sample in pair:
            if not -0x800000 <= sample <= 0xFFFFFF:
                raise ValueError("a sample has 24 bits, not %s" % sample)
            words += [sample & 0xFFF, sample >> 12 & 0xFFF | flags]
    return words


def unpack(words):
    """Words of the receive ring to frames. valid, user and status are those of the left channel, and both channels
    have to be valid."""
    frames = []
    for i in range(0, len(words), FRAME_WORDS):
        samples = []
        for first, second in (words[i:i + 2], words[i + 2:i + 4]):
            value = first >> 4 | (second & 0xFFF) << 12
            samples.append(value - (value >> 23 << 24))
        left = words[i + 1]
        frames.append(Frame(samples[0], samples[1], not (left | words[i + 3]) & 0x1000, words[i] & 15 == 9,
                            left >> 14 & 1, left >> 13 & 1))
    return frames


def _program(name, thread, unit, defines):
    own = thread // 2                           # a thread waits without a mask for the flags of its own unit
    if thread not in range(isa.N_THREAD):
        raise ValueError("threads are 0 to %d, not %s" % (isa.N_THREAD - 1, thread))
    if unit not in (None, own):
        raise ValueError("thread %d works with line unit %d" % (thread, own))
    return assemble_file(HERE / name, defines=defines), own


def add_transmitter(board, *, cluster=0, threads=(0,), unit=None, group=0, pin="uo0", rate=48000, status=None,
                    tx_preload=None, defines=None):
    """One thread and one line unit. status: 24 bytes of channel status, sent in both channels.
    tx_preload: up to 32 frames that are in the ring at the start. Returns {thread: program}."""
    if rate not in TX_RATES:
        raise ValueError("the transmitter does %s Hz, not %s" % (sorted(TX_RATES), rate))
    if pin not in isa.DRIVE_PINS:
        raise ValueError("pin %s cannot be driven" % pin)
    status = channel_status(rate) if status is None else bytes(status)
    if len(status) != 24:
        raise ValueError("channel status has 24 bytes")
    thread, = threads
    program, u = _program("spdif_tx.s", thread, unit, defines)
    div, tag = TX_RATES[rate]
    ctrl = isa.CTRL_TXEN | isa.CTRL_FABEN | isa.CTRL_TXSYNC | 15 << isa.CTRL_RXNB_SHIFT

    def txc(bits, tag, more=isa.TXC_MORE):
        return bits - 1 | tag << isa.TXC_TAG_SHIFT | more

    data = {TX_HEAD: 0, TX_TAIL: 0, TX_UNDER: 0, TX_CTRL: ctrl, TXC_P: txc(8, tag | 1), TXC_1: txc(12, tag),
            TXC_2: txc(16, tag), PRE_B: 0x39, PRE_M: 0xC9, PRE_W: 0x69, TXC_0: txc(8, tag | 1, 0)}
    for i in range(12):
        data[CS + i] = status[2 * i] | status[2 * i + 1] << 8
    if tx_preload:
        words = pack(tx_preload)
        if len(words) > RING_SIZE:
            raise ValueError("tx_preload holds at most %d frames" % RING_FRAMES)
        data.update({RING + i: word for i, word in enumerate(words)})
        data[TX_HEAD] = len(words)
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "spdif_tx.v", ctrl=ctrl, txc=data[TXC_0], div=div,
                    mid=0)
    board.pin(pin, group=group, cluster=cluster, line=(u, 0), enable="always", idle=0)
    return {thread: program}


def add_receiver(board, *, cluster=0, threads=(2,), unit=None, group=0, pin="ui3", defines=None):
    """One thread and one line unit. pin: the line after the comparator or the optical receiver. Returns
    {thread: program}."""
    if pin not in isa.READ_PINS[:13]:
        raise ValueError("pin %s cannot be read" % pin)
    thread, = threads
    program, u = _program("spdif_rx.s", thread, unit, defines)
    ctrl = isa.CTRL_RXEN | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
    data = {RX_HEAD: 0, RX_TAIL: 0, RX_LOST: 0, RX_BAD: 0, RX_LOCK: 0, RX_CTRL: ctrl}
    for i, (div, mid, _) in enumerate(RX_SETTINGS):
        data[SETTINGS + 2 * i], data[SETTINGS + 2 * i + 1] = div, mid
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "spdif_rx.v", ctrl=ctrl, div=RX_SETTINGS[0][0],
                    mid=RX_SETTINGS[0][1], psel=0xFFF0 | isa.READ_PINS.index(pin))
    return {thread: program}


class _Ring:
    def __init__(self, link, thread, cluster, patience):
        self.link, self.cluster, self.patience = link, cluster, patience
        self.page = isa.data_address(thread, 0)

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def _waited(self, since, what):
        """patience: units of 2^16 clocks, 1.09 ms each."""
        now = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
        if since is None:
            return now
        if (now - since) & 0xFFFF > self.patience:
            raise SpdifError(what)
        return since


class Transmitter(_Ring):
    def __init__(self, link, *, thread=0, cluster=0, patience=100):
        super().__init__(link, thread, cluster, patience)
        self.head = self._get(TX_HEAD)

    def free(self):
        """Frames that the ring can take now."""
        return (RING_SIZE - (self.head - self._get(TX_TAIL) & 0xFFFF)) // FRAME_WORDS

    def send(self, frames, *, valid=True, user=0):
        """Puts frames (left, right) into the ring, and waits while it is full."""
        words = pack(frames, valid, user)
        since = None
        while words:
            room = self.free() * FRAME_WORDS
            if not room:
                since = self._waited(since, "the transmitter does not take samples")
                continue
            since = None
            at = self.head % RING_SIZE
            count = min(room, len(words), RING_SIZE - at)
            self.link.write(self.cluster, self.page + RING + at, words[:count])
            del words[:count]
            self.head = self.head + count & 0xFFFF
            self._put(TX_HEAD, self.head)

    def underruns(self):
        """Frames of silence sent because the ring was empty, modulo 65536."""
        return self._get(TX_UNDER)


class Receiver(_Ring):
    def __init__(self, link, *, thread=2, cluster=0, patience=100):
        super().__init__(link, thread, cluster, patience)
        self.tail = self._get(RX_TAIL)

    def waiting(self):
        """Frames in the ring."""
        return (self._get(RX_HEAD) - self.tail & 0xFFFF) // FRAME_WORDS

    def flush(self):
        """Drops what is in the ring, which is the oldest audio: the chip keeps the first frames, not the last."""
        self.tail = self._get(RX_HEAD) & 0xFFFC
        self._put(RX_TAIL, self.tail)

    def frames(self, count=None):
        """The next `count` frames, or all that wait, as Frame(left, right, valid, block, status, user)."""
        if count is None:
            count = self.waiting()
        words, since = [], None
        while len(words) < count * FRAME_WORDS:
            ready = min((self._get(RX_HEAD) - self.tail & 0xFFFF), count * FRAME_WORDS - len(words))
            if not ready:
                since = self._waited(since, "no frames: is there a signal?")
                continue
            since = None
            at = self.tail % RING_SIZE
            ready = min(ready, RING_SIZE - at)
            words += self.link.read(self.cluster, self.page + RING + at, ready)
            self.tail = self.tail + ready & 0xFFFF
            self._put(RX_TAIL, self.tail)
        return unpack(words)

    def receive(self, count=None):
        """The next frames as [(left, right), ...]."""
        return [(f.left, f.right) for f in self.frames(count)]

    def lock(self):
        """The sampling rates of the setting that has the signal, or None."""
        value = self._get(RX_LOCK)
        return RX_SETTINGS[value >> 1][2] if value else None

    def stats(self):
        """(frames lost because the ring was full, subframes dropped as bad), modulo 65536."""
        return tuple(self.link.read(self.cluster, self.page + RX_LOST, 2))

    def status(self):
        """Channel status of the left channel, from a block that has all its 192 frames: from a B to the next B, so a
        lost frame cannot put two blocks together. Takes the frames with it."""
        bits, since = [], None
        while True:
            for frame in self.frames(max(1, min(self.waiting(), RING_FRAMES))):
                if frame.block:
                    if len(bits) == 192:
                        return decode_status(bytes(sum(b << k for k, b in enumerate(bits[i:i + 8]))
                                                   for i in range(0, 192, 8)))
                    bits = [frame.status]
                elif bits:
                    bits.append(frame.status)
            since = self._waited(since, "no whole block of channel status")
