"""LIN 2.x commander or responder: the set-up of the chip, and the code of the host computer."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).parent

# Words of the page of the commander, as in commander.s
GO, DONE, PID, NSEND, NRECV, WINDOW, STATUS, GOT, HALF, BUFFER = 0, 1, 2, 3, 4, 5, 6, 7, 8, 64
OK, STUCK, CLASH = 0, 1, 2
# and of the responder, as in responder.s
R_HALF, HEADERS, LAST, CLASHES, FREE, EXTRA = 0, 1, 2, 3, 5, 16
SLOTS, N_SLOTS, SLOT_SIZE = 96, 10, 16
S_PID, S_CONTROL, S_DONE, S_WORDS, S_BUF = 0, 1, 2, 4, 13
PUBLISH = 0x80
BUFFER_WORDS = 9

DIAGNOSTIC_IDS = (0x3C, 0x3D)               # their checksum is always the classic one
SLOT_BITS = 200                             # what a commander waits for a response: 8 bytes take 90, and may take 126
LOWEST_BAUD = 1_000                         # of the standard, which goes to 20,000
# clocks of the shortest bit of each program, above the standard: 312.5 and 200 kbit/s at 60 MHz. With less, a commander comes late to the
# start edge of a byte that follows another one, and nothing says it
SHORTEST_BIT = {"commander": 192, "responder": 300}
MAX_MISS = 0.005                            # of the rate: what LIN 2.2A allows a commander


class LinError(Exception):
    pass


class NoResponse(LinError):
    pass


class BadResponse(LinError):
    """Too short, a low stop bit, or a wrong checksum."""


class BusError(LinError):
    """The bus stays low, or does not carry what is sent."""


def protected_id(frame_id):
    bit = [frame_id >> i & 1 for i in range(6)]
    return frame_id | (bit[0] ^ bit[1] ^ bit[2] ^ bit[4]) << 6 | (1 ^ bit[1] ^ bit[3] ^ bit[4] ^ bit[5]) << 7


def is_enhanced(frame_id, enhanced=None):
    """Whether the checksum of this identifier covers it. ValueError for a diagnostic frame with enhanced=True."""
    if frame_id not in DIAGNOSTIC_IDS:
        return True if enhanced is None else enhanced
    if enhanced:
        raise ValueError("identifiers 0x3C and 0x3D always have the classic checksum")
    return False


def checksum(frame_id, data, enhanced=None):
    """enhanced: over the protected identifier too. LIN 1.x nodes and the diagnostic frames use the classic one."""
    total = protected_id(frame_id) if is_enhanced(frame_id, enhanced) else 0
    for byte in data:
        total += byte
        if total > 255:
            total -= 255
    return ~total & 0xFF


def word(byte):
    """A byte as the thread sends it: start bit, data from bit 0, stop bit."""
    return byte << 1 | 0x200


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0",), role="commander", baud=19_200,
        hz=60_000_000):
    """Puts a LIN node on one thread. No line unit, unit is not used. pins: (bus,), one of uio0 to uio7, which goes to
    a LIN transceiver or to a wire with a pull-up. role: "commander" or "responder". LIN is 1,000 to 20,000 baud."""
    if role not in SHORTEST_BIT:
        raise ValueError("role is commander or responder")
    if len(threads) != 1 or threads[0] not in range(4):
        raise ValueError("threads is one thread, 0 to 3")
    if len(pins) != 1 or pins[0] not in ["uio%d" % i for i in range(8)]:
        raise ValueError("pins is (bus,), one of uio0 to uio7")
    thread, = threads
    bus, = pins
    # half a bit is a number of clocks in 15 bits
    lowest, highest = max(LOWEST_BAUD, -(-hz // (2 * 32767))), hz // SHORTEST_BIT[role]
    if not lowest <= baud <= highest:
        raise ValueError("baud is %d to %d for a %s at a clock of %d Hz, not %s" % (lowest, highest, role, hz, baud))
    half = round(hz / baud / 2)
    miss = hz / (2 * half * baud) - 1
    if abs(miss) > MAX_MISS:
        exact = hz / baud / 2
        raise ValueError("%d baud: the clock misses it by %+.1f %%. The nearest rates that it has are %.0f and %.0f"
                         % (baud, 100 * miss, hz / (2 * -int(-exact // 1)), hz / (2 * int(exact))))
    program = assemble_file(str(HERE / (role + ".s")), pins={"BUS": bus})
    if role == "commander":
        data = {index: 0 for index in (GO, DONE, PID, NSEND, NRECV, WINDOW, STATUS, GOT)}
        data[HALF] = half
    else:
        data = {index: 0 for index in (HEADERS, LAST, CLASHES)}
        data[R_HALF] = half
        data[FREE] = EXTRA
        data.update({EXTRA + i: 0 for i in range(BUFFER_WORDS)})
        data.update({SLOTS + i: 0 for i in range(N_SLOTS * SLOT_SIZE)})
        data.update({slot + S_BUF: slot + S_WORDS for slot in range(SLOTS, SLOTS + N_SLOTS * SLOT_SIZE, SLOT_SIZE)})
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.pin(bus, group=group, cluster=cluster, enable="opendrain")
    return program


class _Page:
    def __init__(self, link, thread, cluster, patience):
        """patience: the longest wait, in units of 65536 clocks of the chip (1.1 ms at 60 MHz)."""
        self.link, self.cluster, self.patience = link, cluster, patience
        self.page = isa.data_address(thread)

    def _get(self, index, count=None):
        values = self.link.read(self.cluster, self.page + index, count or 1)
        return values if count else values[0]

    def _put(self, index, values):
        self.link.write(self.cluster, self.page + index, values)


class LinCommander(_Page):
    """The computer's side of role "commander". thread and cluster as given to add()."""

    def __init__(self, link, *, thread=0, cluster=0, patience=500):
        super().__init__(link, thread, cluster, patience)
        self.number = self._get(DONE)
        self.half = self._get(HALF)                 # clocks of half a bit

    def _run(self, frame_id, send, receive, slot=SLOT_BITS):
        if send:
            self._put(BUFFER, send)
        # the thread counts from the middle of the stop bit of the identifier, half a bit before the header ends
        window = 2 * slot + 1
        self._put(PID, [word(protected_id(frame_id)), len(send), receive, window])
        self.number = (self.number + 1) & 0xFFFF
        self._put(GO, self.number)
        since = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
        while self._get(DONE) != self.number:
            waited = (self.link.read_word(self.cluster, isa.sys_address("TIMEH")) - since) & 0xFFFF
            if waited > self.patience + (window * self.half >> 16):
                raise LinError("no answer of the thread: is it running?")
        status, got = self._get(STATUS, 2)
        if status != OK:
            raise BusError("the bus stays low" if status == STUCK else "the bus did not carry what was sent")
        return self._get(BUFFER, got) if receive and got else []

    def publish(self, frame_id, data, enhanced=None):
        """Header and response: the commander gives the data, 1 to 8 bytes."""
        if not 1 <= len(data) <= 8:
            raise ValueError("a frame has 1 to 8 bytes of data")
        self._run(frame_id, [word(b) for b in bytes(data) + bytes((checksum(frame_id, data, enhanced),))], 0)

    def request(self, frame_id, length, enhanced=None, slot=SLOT_BITS):
        """Header, and the response of a responder: `length` bytes of data. slot: the bit times after the header in
        which it has to be complete, as the schedule of the network gives them to this frame. Send nothing before."""
        if not 1 <= length <= 8:
            raise ValueError("a frame has 1 to 8 bytes of data")
        if not 1 <= slot <= 16_000:
            raise ValueError("a slot of 1 to 16000 bit times")
        is_enhanced(frame_id, enhanced)             # before anything goes on the bus
        words = self._run(frame_id, [], length + 1, slot)
        if not words:
            raise NoResponse("nobody answers identifier 0x%02X" % frame_id)
        if any(not w & 0x8000 for w in words):
            raise BadResponse("a byte without stop bit")
        got = bytes(w >> 7 & 0xFF for w in words)
        if len(got) != length + 1:
            raise BadResponse("%d bytes of %d" % (len(got), length + 1))
        if got[-1] != checksum(frame_id, got[:-1], enhanced):
            raise BadResponse("checksum of %s" % got.hex())
        return got[:-1]


class LinResponder(_Page):
    """The computer's side of role "responder": says what to answer and what to take. The thread does it on its own."""

    def __init__(self, link, *, thread=0, cluster=0, patience=500):
        super().__init__(link, thread, cluster, patience)
        self.slots = {}                             # identifier -> [address, length, enhanced, count seen]

    def _slot(self, frame_id, length, enhanced, control, words):
        if not 1 <= length <= 8:
            raise ValueError("a frame has 1 to 8 bytes of data")
        is_enhanced(frame_id, enhanced)
        if frame_id in self.slots:
            index = self.slots[frame_id][0]
        else:
            taken = [slot[0] for slot in self.slots.values()]
            free = [SLOTS + i * SLOT_SIZE for i in range(N_SLOTS) if SLOTS + i * SLOT_SIZE not in taken]
            if not free:
                raise LinError("all %d slots are taken" % N_SLOTS)
            index = free[0]
        self._put(index + S_PID, 0)                 # off while it changes
        self._put(index + S_CONTROL, [control, 0])
        if words:
            self._put(self._get(index + S_BUF), words)
        self._put(index + S_PID, protected_id(frame_id) << 7 | 0x8000)
        self.slots[frame_id] = [index, length, enhanced, 0]

    def publish(self, frame_id, data, enhanced=None):
        """From now on the response to this identifier is `data`. Call it again to change the data, between frames."""
        words = [word(b) for b in bytes(data) + bytes((checksum(frame_id, data, enhanced),))]
        self._slot(frame_id, len(data), enhanced, len(words) | PUBLISH, words)

    def subscribe(self, frame_id, length, enhanced=None):
        """Takes the data of the frames with this identifier: see received()."""
        self._slot(frame_id, length, enhanced, length + 1, [])

    def remove(self, frame_id):
        self._put(self.slots.pop(frame_id)[0] + S_PID, 0)

    def count(self, frame_id):
        """Responses completed, sent or received, since the last call."""
        slot = self.slots[frame_id]
        done = self._get(slot[0] + S_DONE)
        new, slot[3] = (done - slot[3]) & 0xFFFF, done
        return new

    def received(self, frame_id):
        """Data of the last response since the last call, or None. BadResponse if it is wrong. A response that stops
        half way shows when the next frame begins."""
        index, length, enhanced, seen = self.slots[frame_id]
        for _ in range(3):
            done = self._get(index + S_DONE)
            if done == seen:
                return None
            words = self._get(self._get(index + S_BUF), length + 1)
            if self._get(index + S_DONE) == done:   # the thread writes the buffer again only after the next response
                break
        else:
            raise LinError("the frames come faster than the computer reads them")
        self.slots[frame_id][3] = done
        if any(not w & 0x8000 for w in words):
            raise BadResponse("a byte without stop bit, or bytes missing")
        got = bytes(w >> 7 & 0xFF for w in words)
        if got[-1] != checksum(frame_id, got[:-1], enhanced):
            raise BadResponse("checksum of %s" % got.hex())
        return got[:-1]

    def status(self):
        """(headers seen, last protected identifier or None, responses stopped by a clash)"""
        headers, last, clashes = self._get(HEADERS, 3)
        return headers, last >> 7 & 0xFF if headers else None, clashes
