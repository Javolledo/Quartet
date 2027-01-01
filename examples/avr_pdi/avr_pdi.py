"""PDI of the AVR XMEGA: the chip as the programmer (Pdi), or as the device that is programmed (PdiDevice).

A frame is a start bit, eight bits (the lowest first), even parity and two stop bits. The programmer gives the clock."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
ROLES = ("programmer", "device")
DEFAULT_PINS = ("uio0", "uio1")         # PDI_CLK, PDI_DATA
NO_PIN = 15                             # PSEL: constant 0

# The programmer. Words of the page, as in avr_pdi.s
TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, LOST, CUT = range(6)
TX_RING, TX_SIZE, RX_RING, RX_SIZE = 64, 64, 128, 128
CTRL = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN | isa.CTRL_TXSYNC | 9 << 8    # received: data, parity, one stop
MIN_DIV, MAX_DIV = 8, 4095
FRAME_BITS = 12
ORDER, CLOCK, UNTIL_END, DRIVE = 0x8000, 0x4000, 0x2000, 0x1000     # bits of a word of the ring
ONES, ZEROS = 0xFFF, 0x000
STOP_BIT = 0x200
RESET_PULSE = 90                        # units of 8 clocks: 12 us. The data sheets ask for 1 us at most
SILENCE = 3750                          # 500 us without a clock. The device turns off after about 100 us

# The device. Words of the page, as in target.s
HEAD, ERRORS, BREAKS, STOPS, STATUS, RESET, CTRL_REG, BASE_HI, BASE_LO, MEMORY, OPEN_HI, LOCKED_HI = range(12)
FRAME_TXC, KEY, RING, RING_SIZE = 21, 24, 128, 128
WINDOW = 256
DEVICE_TXC = 11 | 0x10                  # 12 bits, driven
KEEPER = 0x20

REG_STATUS, REG_RESET, REG_CTRL = 0, 1, 2
NVMEN = 2
RESET_SIGNATURE = 0x59
NVM_KEY = bytes.fromhex("1289AB45CDD888FF")[::-1]       # on the wire the lowest byte goes first
GUARDS = (128, 64, 32, 16, 8, 4, 2)     # idle bits before an answer, for each value of the register CTRL
IO_BASE = 0x0100_0000                   # data memory of the device in the address space of PDI


class PdiError(Exception):
    """A wrong frame, or no answer. resync() brings both ends to a known state."""


def frame(byte):
    """The 12 bits of a byte, bit 0 first on the wire."""
    if not 0 <= byte <= 255:
        raise ValueError(f"{byte} is not a byte")
    return 0xC00 | (byte.bit_count() & 1) << 9 | byte << 1


def add(board, *, role="programmer", cluster=0, threads=None, group=0, pins=DEFAULT_PINS, div=8, mid=None,
        memory=(), base=IO_BASE, locked=True, keeper=False, defines=None):
    """Puts one end of PDI on a board. pins: (PDI_CLK, PDI_DATA). Returns the program.

    role="programmer": one thread and its line unit. div: clocks of the chip in a period of PDI_CLK. mid: how many of
    them it is low.
    role="device": threads (0, 1) or (2, 3) and their line unit. memory: first bytes of the window of 256 that starts
    at the address base. locked: as in the real device, the window opens with the NVM key. keeper: drive only the
    first of several equal bits, as the real device, which needs a bus keeper on the wire."""
    if role not in ROLES:
        raise ValueError(f"role is one of {ROLES}")
    clk, data = pins
    if data not in isa.DRIVE_PINS[:8] or clk not in (isa.DRIVE_PINS if role == "programmer" else isa.READ_PINS[:13]):
        raise ValueError("PDI_DATA is a uio pin, and PDI_CLK one that the chip can drive, or read as a device")
    threads = ((0,) if role == "programmer" else (0, 1)) if threads is None else tuple(threads)
    unit = threads[0] // 2
    if role == "programmer":
        if len(threads) != 1:
            raise ValueError("the programmer uses one thread")
        mid = div // 2 if mid is None else mid
        if not MIN_DIV <= div <= MAX_DIV or not 3 <= mid <= div - 3:
            raise ValueError(f"div is {MIN_DIV} to {MAX_DIV}, and mid 3 to div - 3")
        program = assemble((HERE / "avr_pdi.s").read_text(), str(HERE / "avr_pdi.s"), defines=defines)
        board.thread(threads[0], program, data={word: 0 for word in range(6)}, group=group, cluster=cluster)
        board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "avr_pdi.v", ctrl=CTRL, div=div, mid=mid,
                        psel=isa.READ_PINS.index(data) | NO_PIN << 4 | NO_PIN << 8 | NO_PIN << 12)
        board.pin(clk, line=(unit, 2), enable="always", group=group, cluster=cluster, idle=1)
    else:
        if threads not in ((0, 1), (2, 3)):
            raise ValueError("the device uses the threads (0, 1) or (2, 3)")
        if base % WINDOW or not 0 <= base < 1 << 32 or len(memory) > WINDOW:
            raise ValueError(f"base is a multiple of {WINDOW}, and memory has {WINDOW} bytes at most")
        program = assemble((HERE / "target.s").read_text(), str(HERE / "target.s"), defines=defines, pins={"CLK": clk})
        opened = base >> 16
        shut = opened ^ 0xFFFF if locked else opened
        page = {word: 0 for word in range(KEY)}
        page.update({BASE_HI: shut, OPEN_HI: opened, LOCKED_HI: shut, BASE_LO: base & 0xFFFF,
                     MEMORY: isa.data_address(threads[1]), FRAME_TXC: DEVICE_TXC | (KEEPER if keeper else 0)})
        page.update({KEY + i: byte for i, byte in enumerate(NVM_KEY)})
        first, second = program.words[:isa.PAGE_WORDS], program.words[isa.PAGE_WORDS:]
        board.thread(threads[0], first, data=page, group=group, cluster=cluster)
        board.thread(threads[1], second, data=dict(enumerate(bytes(memory).ljust(WINDOW, b"\0"))), group=group,
                     cluster=cluster)
        board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "target.v", div=1, mid=0,
                        psel=isa.READ_PINS.index(data) | isa.READ_PINS.index(clk) << 4 | NO_PIN << 8 | NO_PIN << 12)
    board.pin(data, line=(unit, 0), enable="neighbour", group=group, cluster=cluster, idle="z")
    return program


class _End:
    def __init__(self, link, cluster, thread):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    def _get(self, word, count=None):
        words = self.link.read(self.cluster, self.page + word, count or 1)
        return words if count else words[0]

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def _now(self):
        return self.link.read_word(self.cluster, isa.sys_address("TIMEH"))

    def _wait(self, progress, clocks):
        """Until progress() is true. False after twice the clocks and four units of 65536 more."""
        since = self._now()
        while not progress():
            late = (self._now() - since) & 0xFFFF > 2 * clocks // 65536 + 4
            if late and not progress():
                return False
        return True


class Pdi(_End):
    """The programmer. cluster, thread and div as given to add()."""

    def __init__(self, link, *, cluster=0, thread=0, div=8):
        super().__init__(link, cluster, thread)
        self.div, self.unit = div, thread // 2
        self.head = self._get(TX_HEAD)
        self.listening = True               # nobody knows who had the line before

    # -- bytes ------------------------------------------------------------
    def _check_cut(self):
        if self._get(CUT):
            raise PdiError("the thread was stopped in the middle of a transfer: call resync()")

    def _queue(self, words):
        words = list(words)
        self.head = self._get(TX_HEAD)
        while words:
            room = []

            def free():
                room[:] = [TX_SIZE - ((self.head - self._get(TX_TAIL)) & 0xFFFF)]
                self._check_cut()
                return room[0]

            if not self._wait(free, FRAME_BITS * self.div + 8 * SILENCE):
                raise PdiError("the programmer does not move: is its thread running?")
            at = self.head % TX_SIZE
            count = min(room[0], len(words), TX_SIZE - at)
            self._put(TX_RING + at, words[:count])
            del words[:count]
            self.head = (self.head + count) & 0xFFFF
            self._put(TX_HEAD, self.head)

    def _characters(self, characters, listen):
        words = [CLOCK | DRIVE | bits for bits in characters]
        if self.listening:                  # one idle bit at least before we send again
            words.insert(0, CLOCK | DRIVE | ONES)
        if listen:
            words[-1] |= UNTIL_END
        self._put(RX_TAIL, [self._get(RX_HEAD), 0])     # what nobody asked for, and LOST
        self.listening = listen
        self._queue(words)

    def send(self, data, *, listen=False):
        """Sends bytes. listen: lets go of PDI_DATA after the last one, for the answer: then call receive()."""
        data = [frame(byte) for byte in data]
        if data:
            self._characters(data, listen)

    def receive(self, count):
        """Bytes of the device, after send(..., listen=True). PdiError if one is wrong or does not come."""
        result = []
        while len(result) < count:
            tail = self._get(RX_TAIL)
            ready = []

            def some():
                ready[:] = [(self._get(RX_HEAD) - tail) & 0xFFFF]
                self._check_cut()
                return ready[0]

            # Before the first byte there can be a full ring of words to send and 128 bits of guard time.
            if not self._wait(some, (TX_SIZE * FRAME_BITS + 2 * 128) * self.div):
                raise PdiError(f"no answer: {len(result)} bytes of {count}")
            at = tail % RX_SIZE
            ready = min(ready[0], count - len(result), RX_SIZE - at)
            for word in self._get(RX_RING + at, ready):
                if not word & STOP_BIT or (word & 0x1FF).bit_count() & 1:
                    raise PdiError(f"byte {len(result)} of the answer is wrong: {word:03x}")
                result.append(word & 0xFF)
            self._put(RX_TAIL, (tail + ready) & 0xFFFF)
        if self._get(LOST):
            self._put(LOST, 0)
            raise PdiError("bytes were lost: the computer was too slow")
        return bytes(result)

    def transfer(self, data, count=0):
        """Sends an instruction and returns the count bytes of its answer, 128 at most."""
        if not 0 <= count <= RX_SIZE:
            raise ValueError(f"count is 0 to {RX_SIZE}")
        self.send(data, listen=count > 0)
        return self.receive(count)

    def flush(self):
        """Returns when everything is on the wire."""
        def done():
            empty = self._get(TX_TAIL) == self.head
            self._check_cut()                   # after the tail: the thread also empties the ring when it drops it
            return empty and not self.link.read_word(self.cluster, isa.lu_address(self.unit, "STAT")) & 3

        if not self._wait(done, TX_SIZE * FRAME_BITS * self.div + 8 * SILENCE):
            raise PdiError("the programmer does not move: is its thread running?")

    # -- the connection ---------------------------------------------------
    def enable(self):
        """With the clock off, PDI_DATA low for 12 bits and high for 12 us. Then 23 clocks with it high.

        The low time gives the device a rising edge to count from, also on a wire with a pull-up."""
        self.listening = False
        self._queue([ORDER | DRIVE, DRIVE | ONES, DRIVE | ZEROS, ORDER | DRIVE | RESET_PULSE, ORDER | CLOCK | DRIVE,
                     CLOCK | DRIVE | ONES, CLOCK | DRIVE | ONES])

    def disable(self):
        """Stops the clock for 500 us, which turns the interface of the device off, and lets go of PDI_DATA."""
        self.listening = False
        self._queue([CLOCK | DRIVE | ONES, ORDER | DRIVE | SILENCE, ORDER])
        self.flush()

    def resync(self):
        """Two BREAK characters. After them the device waits for an instruction, whatever it was doing."""
        self._put(CUT, 0)
        self._characters([ZEROS, ONES, ZEROS, ONES], False)

    # -- instructions -----------------------------------------------------
    @staticmethod
    def _size(size):
        if size not in (1, 2, 3, 4):
            raise ValueError("a size is 1 to 4 bytes")
        return size - 1

    def ldcs(self, register):
        return self.transfer([0x80 | register & 0x0F], 1)[0]

    def stcs(self, register, value):
        self.send([0xC0 | register & 0x0F, value])

    def lds(self, address, size=1, address_size=4):
        code = 0x00 | self._size(address_size) << 2 | self._size(size)
        return int.from_bytes(self.transfer(bytes([code]) + address.to_bytes(address_size, "little"), size), "little")

    def sts(self, address, value, size=1, address_size=4):
        code = 0x40 | self._size(address_size) << 2 | self._size(size)
        self.send(bytes([code]) + address.to_bytes(address_size, "little") + value.to_bytes(size, "little"))

    def key(self, key=NVM_KEY):
        self.send(b"\xe0" + bytes(key))

    def read(self, address, count):
        """Bytes from consecutive addresses: ST ptr, REPEAT, LD *(ptr++)."""
        result = b""
        pointer = b"\x6b" + address.to_bytes(4, "little")
        while len(result) < count:
            part = min(count - len(result), RX_SIZE)
            result += self.transfer(pointer + bytes([0xA0, part - 1, 0x24]), part)
            pointer = b""
        return result

    def write(self, address, data):
        """Bytes to consecutive addresses: ST ptr, REPEAT, ST *(ptr++)."""
        data = bytes(data)
        self.send(b"\x6b" + address.to_bytes(4, "little"))
        for at in range(0, len(data), WINDOW):
            part = data[at:at + WINDOW]
            self.send(bytes([0xA0, len(part) - 1, 0x64]) + part)

    def enter(self, *, guard=8, tries=1000):
        """Enables the interface, holds the device in reset, gives the NVM key and waits for NVMEN. guard: idle bits
        before an answer, one of GUARDS."""
        setting = GUARDS.index(guard)
        self.enable()
        self.stcs(REG_CTRL, setting)
        self.stcs(REG_RESET, RESET_SIGNATURE)
        self.key()
        for _ in range(tries):
            if self.ldcs(REG_STATUS) & NVMEN:
                return
        raise PdiError("NVMEN does not come")

    def leave(self):
        """Lets the program of the device run."""
        self.stcs(REG_RESET, 0)
        self.disable()


class PdiDevice(_End):
    """The device. cluster and the first thread as given to add()."""

    def __init__(self, link, *, cluster=0, thread=0):
        super().__init__(link, cluster, thread)
        self.memory = isa.data_address(thread + 1)
        self.tail = self._get(HEAD)

    def received(self):
        """The good bytes of the programmer since the last call, instructions too. It has to come every 128 bytes."""
        count = (self._get(HEAD) - self.tail) & 0xFFFF
        result = []
        while len(result) < count:
            at = self.tail % RING_SIZE
            part = min(count - len(result), RING_SIZE - at)
            result += self._get(RING + at, part)
            self.tail = (self.tail + part) & 0xFFFF
        if count + ((self._get(HEAD) - self.tail) & 0xFFFF) > RING_SIZE:
            raise PdiError("bytes were lost: the computer was too slow")
        return bytes(result)

    def read(self, offset, count):
        """Bytes of the window."""
        return bytes(self.link.read(self.cluster, self.memory + offset, count))

    def write(self, offset, data):
        self.link.write(self.cluster, self.memory + offset, list(data))

    def registers(self):
        """(STATUS, RESET, CTRL). RESET is 1 while the programmer holds the device in reset."""
        return tuple(self._get(STATUS, 3))

    def counters(self):
        """(wrong frames and collisions, BREAKs, times that the clock stopped) since the load."""
        return tuple(self._get(ERRORS, 3))
