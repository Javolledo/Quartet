"""SD bus (SD mode, 3.3 V, Default Speed): the chip as the host of one card, with 1 or 4 data lines, or a card with 1."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
HZ = 60_000_000
DAT = ("uio0", "uio1", "uio2", "uio3")
CMD, CLK = "uio4", "uio5"
CTRL = isa.CTRL_TXSYNC | isa.CTRL_FABEN | isa.CTRL_HUNT | isa.CTRL_MSB | isa.CTRL_TXEN
TXC_RUN, TXC_STOP = 0x1F, 0x0F          # 16 bits, and the tag that lets CLK run
SLOW, FAST = 152, 8                     # 395 kHz for the identification, 7.5 MHz for the rest

# Words of the page of the first thread. host_cmd.s and host_dat.s explain them.
DAT_JOB, CMD_JOB, CAME, DIV = 0, 16, 23, 33
BUFFER, BUFFER_WORDS = 64, 448          # from this word on, and the whole page of the second thread

R1_ERRORS = 0xFDF98008                  # the error bits of the card status (table 4-42 of the standard)
ANSWER_BITS = {None: 0, "R1": 48, "R1b": 48, "R2": 136, "R3": 48, "R6": 48, "R7": 48}

Response = namedtuple("Response", "kind index value frame")
Card = namedtuple("Card", "rca cid csd ocr high_capacity version2")


class SdError(Exception):
    pass


def crc7(data):
    crc = 0
    for byte in data:
        for bit in range(7, -1, -1):
            crc = (crc << 1 ^ (0x09 if (crc >> 6 ^ byte >> bit) & 1 else 0)) & 0x7F
    return crc


def crc16(data, lanes=1):
    """The CRC words of a block, one for each data line, as they travel: list of `lanes` words."""
    crc = 0
    if lanes == 1:
        for byte in data:
            crc = (crc >> 8 | crc << 8) & 0xFFFF ^ byte
            crc ^= (crc & 0xFF) >> 4
            crc ^= crc << 12 & 0xFFFF
            crc ^= (crc & 0xFF) << 5
        return [crc]
    for i in range(0, len(data), 2):            # four CRC at once, one bit of each in every nibble
        back = crc >> 48 ^ (data[i] << 8 | data[i + 1])
        crc = (crc << 16 & 0xFFFF_FFFF_FFFF_FFFF) ^ back ^ back << 20 ^ back << 48
    return [crc >> shift & 0xFFFF for shift in (48, 32, 16, 0)]


def frame(index, arg=0, from_host=True):
    """The six bytes of a command, or of a response with a CRC."""
    head = bytes([from_host << 6 | index]) + arg.to_bytes(4, "big")
    return head + bytes([crc7(head) << 1 | 1])


def _mid(div):
    return max((div - 1) // 2, 1)


def add(board, *, cluster=0, thread=0, group=0, div=SLOW, defines=None, dat_defines=None):
    """Adds the host: threads `thread` (0 or 2) and the next one, and their line unit. Returns the two programs."""
    if thread not in (0, 2):
        raise ValueError("thread is 0 or 2: the program takes this one and the next")
    _check_div(div)
    programs = [assemble_file(HERE / "host_cmd.s", defines=defines), assemble_file(HERE / "host_dat.s", defines=dat_defines)]
    board.thread(thread, programs[0], data={DAT_JOB: 0, CMD_JOB: 0, DIV: div, DIV + 1: _mid(div)}, group=group, cluster=cluster)
    board.thread(thread + 1, programs[1], group=group, cluster=cluster, drives=DAT)
    board.memory(isa.data_address(thread, BUFFER), size=BUFFER_WORDS, group=group, cluster=cluster)
    psel = 0xFF00 | isa.READ_PINS.index(DAT[0]) << 4 | isa.READ_PINS.index(CMD)
    unit = thread // 2
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "sd_host.v", ctrl=CTRL, txc=TXC_STOP, div=div,
                    mid=_mid(div), psel=psel)
    board.pin(CLK, group=group, cluster=cluster, line=(unit, 0), enable="always", idle=0)
    board.pin(CMD, group=group, cluster=cluster, line=(unit, 2), enable="neighbour", idle="z")
    for name in DAT:
        board.pin(name, group=group, cluster=cluster, idle="z")
    return programs


def _check_div(div):
    if not 4 <= div <= 390:
        raise ValueError(f"div is 4 (15 MHz) to 390 (154 kHz), not {div}")


class SdHost:
    """Calls that wait for their end. The clock of SD runs all the time, except after clock_off()."""

    def __init__(self, link, *, cluster=0, thread=0, div=SLOW):
        self.link, self.cluster, self.thread, self.div = link, cluster, thread, div
        self.unit = thread // 2
        self.width = 1
        self.card = None

    # -- the two threads ----------------------------------------------------
    def _page(self, word):
        return isa.data_address(self.thread, word)

    def _write(self, word, words):
        self.link.write(self.cluster, self._page(word), words)

    def _mail(self, *threads):
        self.link.write(self.cluster, isa.sys_address("MAIL"), sum(1 << 2 * (self.thread + t) for t in threads))

    def _restart(self, number):
        """Stops one of the two threads and starts it again. It lets go of its wires."""
        run, bit = isa.sys_address("RUN"), 1 << self.thread + number
        now = self.link.read_word(self.cluster, run)
        self.link.write(self.cluster, run, now & ~bit)
        self.link.write(self.cluster, run, now | bit)

    def _wait(self, condition, seconds):
        end = self.link.time(self.cluster) + int(seconds * HZ)
        while not condition():
            if (self.link.time(self.cluster) - end) & 0xFFFF_FFFF < 1 << 31:
                return condition()
        return True

    def _done(self, job):
        return lambda: not self.link.read_word(self.cluster, self._page(job))

    def _errors(self):
        errors = isa.sys_address("ERR")
        masks = [0xFF << 4 * self.thread, (isa.ERR2_OVERRUN | isa.ERR2_REFUSED) << self.unit]
        found = [value & mask for value, mask in zip(self.link.read(self.cluster, errors, 2), masks)]
        if any(found):
            self.link.write(self.cluster, errors, masks)
            raise SdError(f"error flags of the chip: ERR 0x{found[0]:04x}, ERR2 0x{found[1]:04x}")

    # -- clock ----------------------------------------------------------------
    def clock(self, div):
        """New rate: 60 MHz / div. Blocks of data need div = 8, or a multiple of 4 from 32 on."""
        _check_div(div)
        self._write(DIV, [div, _mid(div)])
        self._write(CMD_JOB, [2])
        self._mail(0)
        if not self._wait(self._done(CMD_JOB), 0.001):
            raise SdError("the thread does not answer")
        self.div = div

    def clock_off(self):
        """Stops CLK, low. clock_on() starts it again."""
        self.link.write(self.cluster, isa.lu_address(self.unit, "TXC"), TXC_STOP)

    def clock_on(self):
        self.link.write(self.cluster, isa.lu_address(self.unit, "TXC"), TXC_RUN)
        self._pause(8)

    def _pause(self, clocks):
        self._wait(lambda: False, clocks * self.div / HZ)

    # -- commands ---------------------------------------------------------------
    def _start(self, data, answer_bits, *also):
        words = [1, {0: 0, 48: 3, 136: 9}[answer_bits], *(data[i] << 8 | data[i + 1] for i in (0, 2, 4)),
                 84 * self.div, 8 * self.div, 0]
        self._write(CMD_JOB, words)
        self._mail(0, *also)

    def _answer(self, answer_bits):
        if not self._wait(self._done(CMD_JOB), 0.0005 + 400 * self.div / HZ):
            self._restart(0)
            raise SdError("the command did not end: does the line unit run?")
        self._errors()
        if not answer_bits:
            return None
        came, *words = self.link.read(self.cluster, self._page(CAME), 4 if answer_bits == 48 else 10)
        if not came:
            return None
        value = 0
        for word in words:
            value = value << 16 | word
        bits = 16 * len(words)                      # the first word has the start bit, a 0, at the top
        return (value >> bits - answer_bits).to_bytes(answer_bits // 8, "big")

    def transfer(self, data, answer_bits=48):
        """Sends these six bytes on CMD as they are. Returns the 6 or 17 bytes of the response as they came, or None.

        answer_bits: 48, 136, or 0 if no response is expected."""
        if len(data) != 6 or answer_bits not in (0, 48, 136):
            raise ValueError("a command has 6 bytes, a response 0, 48 or 136 bits")
        self._start(data, answer_bits)
        return self._answer(answer_bits)

    def command(self, index, arg=0, kind="R1", *, _also=()):
        """Sends CMD<index>. kind: "R1", "R1b", "R2", "R3", "R6", "R7" or None. Checks the response and returns it."""
        bits = ANSWER_BITS[kind]
        self._start(frame(index, arg), bits, *_also)
        got = self._answer(bits)
        if not bits:
            return None
        if got is None:
            raise SdError(f"CMD{index}: no response")
        response = self.check(kind, index, got)
        if kind == "R1b":
            self.wait_ready()
        return response

    @staticmethod
    def check(kind, index, got):
        """Takes a response apart. SdError if a bit that is fixed, the index or the CRC is wrong."""
        value = int.from_bytes(got[1:-1] if kind != "R2" else got[1:], "big")
        head = 0x3F if kind in ("R2", "R3") else index
        if got[0] != head or not got[-1] & 1:
            raise SdError(f"CMD{index}: the response is not {kind}: {got.hex()}")
        good = got[-1] >> 1 == (0x7F if kind == "R3" else crc7(got[1:-1] if kind == "R2" else got[:-1]))
        if not good:
            raise SdError(f"CMD{index}: the CRC of the response is wrong: {got.hex()}")
        if kind in ("R1", "R1b") and value & R1_ERRORS:
            raise SdError(f"CMD{index}: error bits in the card status 0x{value:08x}")
        return Response(kind, index, value, got)

    def app_command(self, index, arg=0, kind="R1", **more):
        self.command(55, (self.card.rca if self.card else 0) << 16)
        return self.command(index, arg, kind, **more)

    def wait_ready(self, seconds=0.5):
        """Waits while the card holds DAT0 low."""
        self._pause(3)
        pins = isa.sys_address("PINS")
        if not self._wait(lambda: self.link.read_word(self.cluster, pins) & 1, seconds):
            raise SdError("the card is busy for too long")

    # -- blocks -------------------------------------------------------------------
    def _data_job(self, send, words):
        if self.div != FAST and (self.div < 32 or self.div % 4):
            raise ValueError("blocks need div = 8, or a multiple of 4 from 32 on")
        job = 1 + send + (0 if self.div == FAST else 2) + (4 if self.width == 4 else 0)
        self._write(DAT_JOB, [job, words, self._page(BUFFER), self.div, max(self.div // 2 - 9, 0), 0, 16 * self.div, 0])

    def receive(self, start, size, seconds=0.1):
        """Waits for a block of `size` bytes, after the function start(also) has sent the command that asks for it."""
        if size % 2 or not 2 <= size <= 512:
            raise ValueError("a block has 2 to 512 bytes, an even number")
        words = size // 2 + self.width
        self._data_job(0, words)
        try:
            start((1,))
            if not self._wait(self._done(DAT_JOB), seconds + 0.0005 + 8 * size * self.div / HZ):
                raise SdError("no block came")
        except SdError:
            self._restart(1)
            raise
        self._errors()
        got = self.link.read(self.cluster, self._page(BUFFER), words)
        data = b"".join(word.to_bytes(2, "big") for word in got[:size // 2])
        mask = 15 if self.width == 4 else 1
        if self.link.read_word(self.cluster, self._page(5)) & mask != mask:
            raise SdError("the block has no end bit")
        if got[size // 2:] != crc16(data, self.width):
            raise SdError("the CRC of the block is wrong")
        return data

    def send(self, data, *, crc=None):
        """Sends one block and waits until the card is no longer busy. SdError if it does not accept the block."""
        if len(data) % 2 or not 2 <= len(data) <= 512:
            raise ValueError("a block has 2 to 512 bytes, an even number")
        words = [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)] + (crc or crc16(data, self.width))
        self._write(BUFFER, words + [0xFFFF])
        self._data_job(1, len(words))
        self._mail(1)
        if not self._wait(self._done(DAT_JOB), 0.0005 + (8 * len(data) + 100) * self.div / HZ):
            self._restart(1)
            raise SdError("the block did not end: does CLK run?")
        self._errors()
        last, _, missing = self.link.read(self.cluster, self._page(5), 3)
        if missing:
            raise SdError("no CRC status after the block")
        self.wait_ready()
        if last & 15 != 5:
            raise SdError({11: "the card found a CRC error in the block"}.get(last & 15, f"CRC status {last & 15:04b}"))

    def _address(self, block):
        return block if self.card.high_capacity else 512 * block

    def read_block(self, block):
        """The 512 bytes of a block of the selected card."""
        return self.receive(lambda also: self.command(17, self._address(block), _also=also), 512)

    def write_block(self, block, data):
        if len(data) != 512:
            raise ValueError("a block of a card has 512 bytes")
        self.command(24, self._address(block))
        self.send(data)
        self.command(13, self.card.rca << 16)           # the errors of the programming

    # -- start of a card --------------------------------------------------------------
    def start(self, *, width=4, div=FAST, seconds=1.0):
        """Takes a card from power-up to the transfer state. Returns what it says of itself."""
        if width not in (1, 4):
            raise ValueError("width is 1 or 4")
        self.card, self.width = None, 1
        self.clock(SLOW)
        self._wait(lambda: False, 0.001 + 74 * SLOW / HZ)
        self.command(0, 0, None)
        try:
            version2 = self.command(8, 0x1AA, "R7").value & 0xFFF == 0x1AA
            if not version2:
                raise SdError("the card does not take 3.3 V")
        except SdError as error:
            if "no response" not in str(error):
                raise
            version2 = False
            self.command(0, 0, None)            # an old card would complain of CMD8 in its next answer
        ready = []

        def ask():
            ready[:] = [self.app_command(41, 0x40FF8000 if version2 else 0x00FF8000, "R3").value]
            return ready[0] >> 31
        if not self._wait(ask, seconds):
            raise SdError("the card does not become ready")
        cid = self.command(2, 0, "R2").value
        rca = self.command(3, 0, "R6").value >> 16
        csd = self.command(9, rca << 16, "R2").value
        self.card = Card(rca, cid, csd, ready[0], bool(ready[0] >> 30 & 1), version2)
        self.command(7, rca << 16, "R1b")
        self.clock(div)
        if not self.card.high_capacity:
            self.command(16, 512)
        if width == 4:
            self.app_command(6, 2)
        self.width = width
        return self.card


# ---- the chip is the card ------------------------------------------------------------------------------------------
IDLE, READY, IDENT, STANDBY, TRANSFER, SENDING, RECEIVING = range(7)
STAYS = 7
NONE, R1, R2_CID, R2_CSD, R3, R6, R7 = range(7)
BLOCK, RING, DAT_PAGE = 0x100, 0x300, 0x200
CID = 0x01_5154_5155415254_10_00000001_0_1B1        # maker 1, "QT", "QUART", 1.0, number 1, January 2027


def make_csd(blocks):
    """The 15 bytes of a CSD 1.0 for a card of `blocks` blocks of 512 bytes, without the CRC. 2.5 MHz, commands of classes 0, 2, 4 and 8."""
    shift = 9
    while shift > 2 and blocks % (1 << shift):
        shift -= 1
    size = blocks >> shift
    if blocks % (1 << shift) or not 1 <= size <= 4096:
        raise ValueError("the card has a multiple of 4 blocks, and its size is 1 to 4096 times 4, 8, ... or 512 blocks")
    fields = ((0, 2), (0, 6), (0x7F, 8), (0, 8), (0x31, 8), (0x115, 12), (9, 4), (1, 1), (0, 1), (0, 1), (0, 1), (0, 2), (size - 1, 12),
              (7, 3), (7, 3), (7, 3), (7, 3), (shift - 2, 3), (1, 1), (127, 7), (0, 7), (0, 1), (0, 2), (2, 3), (9, 4), (0, 1), (0, 5),
              (0, 1), (0, 1), (0, 1), (0, 1), (0, 2), (0, 2))
    value = 0
    for field, bits in fields:
        value = value << bits | field
    return value


def _entry(kind, states, after=STAYS, rca=False, data=False):
    return kind | rca << 3 | after << 4 | data << 7 | sum(1 << s for s in states) << 8


ACTIVE = (STANDBY, TRANSFER, SENDING, RECEIVING)
COMMANDS = {
    0: _entry(NONE, range(7), IDLE), 2: _entry(R2_CID, [READY], IDENT), 3: _entry(R6, [IDENT, STANDBY], STANDBY),
    7: _entry(R1, [STANDBY], TRANSFER, rca=True), 8: _entry(R7, [IDLE]), 9: _entry(R2_CSD, [STANDBY], rca=True),
    10: _entry(R2_CID, [STANDBY], rca=True), 13: _entry(R1, ACTIVE, rca=True), 16: _entry(R1, [TRANSFER]),
    17: _entry(R1, [TRANSFER], SENDING, data=True), 24: _entry(R1, [TRANSFER], RECEIVING, data=True),
    55: _entry(R1, (IDLE, *ACTIVE), rca=True)}
APP_COMMANDS = {
    6: _entry(R1, [TRANSFER]), 13: _entry(R1, [TRANSFER], SENDING, data=True), 41: _entry(R3, [IDLE]),
    42: _entry(R1, [TRANSFER]), 51: _entry(R1, [TRANSFER], SENDING, data=True)}


def _register(index, value):
    """CID or CSD, 120 bits: the 17 bytes of R2, as 9 words. The last one has 8 bits."""
    body = value.to_bytes(15, "big")
    data = bytes([index]) + body + bytes([crc7(body) << 1 | 1])
    return [data[i] << 8 | data[i + 1] for i in range(0, 16, 2)] + [data[16]]


def add_card(board, *, cluster=0, group=0, blocks=65536, cid=CID, csd=None, rca=0x5154, ocr=0x80FF8000, defines=None, dat_defines=None):
    """Adds a card of `blocks` blocks: threads 0 and 2, both line units and the data memory of a cluster. Returns the programs."""
    programs = {0: assemble_file(HERE / "card_cmd.s", defines=defines), 2: assemble_file(HERE / "card_dat.s", defines=dat_defines)}
    page = dict.fromkeys(range(17), 0)
    page.update({9: rca, 10: ocr >> 16, 11: ocr & 0xFFFF})
    for index in range(64):
        page[64 + index] = COMMANDS.get(index, 0)
        page[128 + index] = APP_COMMANDS.get(index, COMMANDS.get(index, 0))     # what is not an ACMD is the normal command
    page.update(enumerate(_register(0x3F, cid), 192))
    page.update(enumerate(_register(0x3F, make_csd(blocks) if csd is None else csd), 201))
    board.thread(0, programs[0], data=page, group=group, cluster=cluster)
    board.thread(2, programs[2], data=dict.fromkeys(range(6), 0), group=group, cluster=cluster)
    board.memory(BLOCK, size=256, group=group, cluster=cluster)
    board.memory(RING, size=128, group=group, cluster=cluster)
    clock = isa.READ_PINS.index(CLK)
    for unit, name, poly in ((0, CMD, 0x12000000), (1, DAT[0], 0x10210000)):
        board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "sd_card.v", div=1,
                        ctrl=isa.CTRL_FABEN | isa.CTRL_HUNT | isa.CTRL_MSB | isa.CTRL_TXEN,
                        mid=0, psel=0xFF00 | isa.READ_PINS.index(name) << 4 | clock, poly=poly)
        board.pin(name, group=group, cluster=cluster, line=(unit, 2), enable="neighbour", idle="z")
    return programs


class SdCard:
    """The computer behind the card: it has the blocks. Call serve() often, or commands() to see what came."""

    def __init__(self, link, *, cluster=0, read=None, write=None):
        """read(block) gives 512 bytes, write(block, data) takes them. Without them the blocks are in the dictionary .blocks"""
        self.link, self.cluster = link, cluster
        self.blocks = {}
        self.read = read or (lambda block: self.blocks.get(block, bytes(512)))
        self.write = write or self.blocks.__setitem__
        self._seen = self._asked = self._received = 0
        self.sd_status = bytes(64)
        self.scr = bytes.fromhex("0201000000000000")        # version 2.00, data after an erase 0, no security, 1 line

    def _count(self, word):
        return self.link.read_word(self.cluster, word)

    def _ring(self, number):
        index, high, low = self.link.read(self.cluster, RING + 4 * (number & 31), 3)
        return index, high << 16 | low

    def commands(self):
        """The good commands that came since the last call: list of (index, argument). Up to 32 wait here, then the oldest are lost."""
        seen = self._count(8)
        first = max(self._seen, seen - 32) if seen >= self._seen else seen - 32
        found = [self._ring(number) for number in range(first, seen)]
        self._seen = seen
        return found

    def state(self):
        return self._count(0)

    def bad_commands(self):
        """How many commands came with a wrong CRC. The card did not answer them."""
        return self._count(12)

    def send_block(self, data):
        """Sends these bytes, an even number up to 512, as a block on DAT0. The card has to be in the state SENDING."""
        words = [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)]
        self.link.write(self.cluster, BLOCK, words)
        if self._count(4) != self._asked:
            return                                          # CMD0 and a newer question came meanwhile
        self.link.write(self.cluster, DAT_PAGE, [1, 0, len(words)])
        self.link.write(self.cluster, isa.sys_address("MAIL"), 1 << 4)

    def serve(self):
        """Does what the host asks for now, if anything: gives a block, or takes one. True if there was something."""
        received = self._count(DAT_PAGE + 3)
        if received != self._received:
            self._received = received
            words = self.link.read(self.cluster, BLOCK, 256)
            self.write(self._block, b"".join(word.to_bytes(2, "big") for word in words))
            self.link.write(self.cluster, isa.sys_address("MAIL"), 1 << 5)      # no longer busy
            return True
        asked = self._count(4)
        if asked == self._asked:
            return False
        self._asked = asked
        index, arg = self._ring(asked - 1)
        if index == 24:
            self._block = arg // 512
        else:
            self.send_block({17: lambda: self.read(arg // 512), 51: lambda: self.scr, 13: lambda: self.sd_status}[index]())
        return True
