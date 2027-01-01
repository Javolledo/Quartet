"""MDIO (IEEE 802.3, clauses 22 and 45): the station that asks, and the PHY that answers."""
from dataclasses import dataclass
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
STATION_PINS = {"mdc": "uio0", "mdio": "uio1"}
PHY_PINS = {"mdc": "ui3", "mdio": "uio2"}
MIN_DIV, MIN_MID, MAX_DIV = 6, 3, 4096    # MDIO needs three clocks to come back from the pin
MAX_FRAMES = 124                    # of one call of transfer
BITS = 64                           # of a frame
# Places in the page of the thread. The names are those of station.s and phy.s.
COUNT, CUT, FRAMES = 0, 1, 8
PHY, EN22, DEVAD, ADDR, BASE, SIZE, OFFSET, HEAD, TAIL, LOST, NOTHING = range(32, 43)
WINDOW, WINDOW_WORDS, RING, RING_ENTRIES = 64, 128, 192, 16
NO_DEVICE = 0xFFFF
IS_22, IS_READ = 0x80, 0x2000       # in the code of an entry of the ring, in the first word of a frame


class MdioError(Exception):
    pass


class NoAnswer(MdioError):
    """Nobody drove the 0 of the turnaround."""


@dataclass(frozen=True)
class Frame:
    head: int                       # ST, OP, two addresses, TA
    data: int

    @property
    def is_read(self):
        return bool(self.head & IS_READ)


@dataclass(frozen=True)
class Write:
    """A write that the PHY received. device is None in clause 22."""
    device: int | None
    register: int
    value: int


def _frame(start, op, phy, register, data):
    for name, value, top in (("phy", phy, 31), ("register or device", register, 31), ("data", data, 0xFFFF)):
        if not isinstance(value, int) or not 0 <= value <= top:
            raise ValueError(f"{name} must be 0..{top}, got {value}")
    return Frame(start << 14 | op << 12 | phy << 7 | register << 2 | (3 if op & 2 else 2), data)


def read22(phy, register):
    return _frame(1, 2, phy, register, 0xFFFF)


def write22(phy, register, value):
    return _frame(1, 1, phy, register, value)


def address45(phy, device, address):
    return _frame(0, 0, phy, device, address)


def write45(phy, device, value):
    return _frame(0, 1, phy, device, value)


def read45(phy, device):
    return _frame(0, 3, phy, device, 0xFFFF)


def read45_next(phy, device):
    """Post-read-increment-address: the next read or write uses the next register."""
    return _frame(0, 2, phy, device, 0xFFFF)


def _unit(thread, unit):
    if thread not in range(isa.N_THREAD):
        raise ValueError(f"thread must be 0..3, got {thread}")
    if unit not in (None, thread // 2):
        raise ValueError(f"thread {thread} is paired with line unit {thread // 2}, not {unit}")
    return thread // 2


def add(board, *, div=25, mid=None, cluster=0, thread=0, unit=None, group=0, pins=None, defines=None):
    """Puts the station on the board. MDC has div clocks of the chip, the first mid of them low. Returns the program."""
    u = _unit(thread, unit)
    mid = div // 2 if mid is None else mid
    if not MIN_DIV <= div <= MAX_DIV or not MIN_MID <= mid <= div - 2:
        raise ValueError(f"div must be {MIN_DIV}..{MAX_DIV} and mid {MIN_MID}..div - 2, got {div} and {mid}")
    p = {**STATION_PINS, **(pins or {})}
    program = assemble_file(HERE / "station.s", defines=defines)
    board.thread(thread, program, data={COUNT: 0, CUT: 0}, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "station.v", ctrl=0x0F87, txc=0, div=div & 0xFFF,
                    mid=mid, psel=0xFFF0 | isa.READ_PINS.index(p["mdio"]))
    board.pin(p["mdc"], group=group, cluster=cluster, line=(u, 2), enable="always", idle=0)
    board.pin(p["mdio"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return program


def add_phy(board, *, phy=0, clause22=True, device=None, base=0, registers=None, registers45=None, cluster=0, thread=2,
            unit=None, group=0, pins=None, defines=None):
    """Puts a PHY on the board at address phy. Returns the program.

    registers: {number: value} of clause 22. device: the MMD of clause 45 that answers too, or None. It has 128 registers
    from address base on, registers45 gives their values. All the others read 0."""
    u = _unit(thread, unit)
    for name, value, top in (("phy", phy, 31), ("device", device or 0, 31), ("base", base, 0x10000 - WINDOW_WORDS)):
        if not isinstance(value, int) or not 0 <= value <= top:
            raise ValueError(f"{name} must be 0..{top}, got {value}")
    p = {**PHY_PINS, **(pins or {})}
    page = isa.data_address(thread, 0)
    data = dict.fromkeys([*range(32), *range(WINDOW, WINDOW + WINDOW_WORDS)], 0)
    data |= {PHY: phy, EN22: int(clause22), DEVAD: NO_DEVICE if device is None else device, ADDR: 0, BASE: base,
             SIZE: WINDOW_WORDS, OFFSET: page + WINDOW - base & 0xFFFF, HEAD: 0, TAIL: 0, LOST: 0, NOTHING: 0}
    for register, value in (registers or {}).items():
        data[_place22(register)] = value
    for address, value in (registers45 or {}).items():
        data[_place45(address, base)] = value
    program = assemble_file(HERE / "phy.s", defines=defines)
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "phy.v", ctrl=0xC4, txc=0x1F, div=1, mid=0, sync=1,
                    psel=0xFF00 | isa.READ_PINS.index(p["mdio"]) << 4 | isa.READ_PINS.index(p["mdc"]))
    board.pin(p["mdio"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return program


def _place22(register):
    if register not in range(32):
        raise ValueError(f"register must be 0..31, got {register}")
    return register


def _place45(address, base):
    if address not in range(base, base + WINDOW_WORDS):
        raise ValueError(f"address must be {base}..{base + WINDOW_WORDS - 1}, got {address}")
    return WINDOW + address - base


class _Side:
    def __init__(self, link, cluster, thread):
        self.link, self.cluster, self.thread = link, cluster, thread
        self._page = isa.data_address(thread, 0)

    def _read(self, place, count=None):
        words = self.link.read(self.cluster, self._page + place, count or 1)
        return words if count else words[0]

    def _write(self, place, words):
        self.link.write(self.cluster, self._page + place, words)

    def check_errors(self):
        """Raises if the chip has noticed an error of this thread or its line unit, and clears it."""
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        mine = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.thread // 2
        err, err2 = err & 0xF << 4 * self.thread, err2 & mine
        if err or err2:
            self.link.write(self.cluster, isa.sys_address("ERR"), [err, err2])
            raise MdioError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")


class Station(_Side):
    """The station, from the host. Every call returns when its frames have ended."""

    def __init__(self, link, *, cluster=0, thread=0):
        super().__init__(link, cluster, thread)

    def _wait(self, frames):
        """Until the thread has no work. It may take the double of the slowest rate, and 4 units of TIMEH more."""
        if not self._read(COUNT):
            return
        timeh = isa.sys_address("TIMEH")
        since = self.link.read_word(self.cluster, timeh)
        while True:
            waited = (self.link.read_word(self.cluster, timeh) - since) & 0xFFFF    # before the page: see SWD
            if not self._read(COUNT):
                return
            if waited > 2 * frames * BITS * MAX_DIV // 65536 + 4:
                raise MdioError("the thread does not answer: is it running (RUN), and is its line unit on (CTRL)?")

    def transfer(self, frames):
        """Sends up to 124 frames without a pause for the host. Returns one item for each: the value of a read, None if
        nobody answered it, and the value that was sent for the other frames."""
        frames = list(frames)
        if len(frames) > MAX_FRAMES:
            raise ValueError(f"{len(frames)} frames, and {MAX_FRAMES} fit")
        if not frames:
            return []
        self._wait(MAX_FRAMES)                  # a call that was interrupted ends first
        self._write(CUT, 0)
        self._write(FRAMES, [word for f in frames for word in (f.head, f.data)])
        self._write(COUNT, len(frames))
        self.link.write(self.cluster, isa.sys_address("MAIL"), 1 << 2 * self.thread)
        self._wait(len(frames))
        if self._read(CUT):
            raise MdioError("the thread was stopped in the middle of a frame: repeat it")
        words = self._read(FRAMES, 2 * len(frames))
        self.check_errors()
        answers = []
        for f, head, data in zip(frames, words[::2], words[1::2]):
            sent, heard = ((f.head >> 2, head >> 2) if f.is_read else ((f.head, f.data), (head, data)))
            if sent != heard:
                raise MdioError(f"somebody else drives MDIO: sent {f.head:04x} {f.data:04x}, on the wire {head:04x} {data:04x}")
            answers.append(None if f.is_read and head & 1 else data)
        return answers

    def _ask(self, *frames):
        value = self.transfer(frames)[-1]
        if value is None:
            raise NoAnswer(f"no PHY answers at address {frames[-1].head >> 7 & 31}")
        return value

    def read(self, phy, register):
        return self._ask(read22(phy, register))

    def write(self, phy, register, value):
        """Nobody confirms a write. Read the register if you need to know."""
        self._ask(write22(phy, register, value))

    def read_mmd(self, phy, device, address):
        return self._ask(address45(phy, device, address), read45(phy, device))

    def write_mmd(self, phy, device, address, value):
        self._ask(address45(phy, device, address), write45(phy, device, value))

    def scan(self):
        """Addresses that answer to clause 22."""
        return [phy for phy, value in enumerate(self.transfer(read22(phy, 1) for phy in range(32))) if value is not None]


class Phy(_Side):
    """The registers of the PHY and the writes of the station, from the host."""

    def __init__(self, link, *, cluster=0, thread=2):
        super().__init__(link, cluster, thread)
        self._base = self._read(BASE)
        self.lost = 0                           # writes that found the ring full. They are in the registers

    def get(self, register):
        return self._read(_place22(register))

    def set(self, register, value):
        """The next read of the station gives it. A write of the station changes it again."""
        self._write(_place22(register), value)

    def get_mmd(self, address):
        return self._read(_place45(address, self._base))

    def set_mmd(self, address, value):
        self._write(_place45(address, self._base), value)

    def received(self):
        """List of Write since the last call, the oldest first. The ring has 16: look at `lost`."""
        head, tail = self._read(HEAD, 2)
        entries = []
        while tail != head:
            code, register, value = self._read(RING + 4 * (tail % RING_ENTRIES), 3)
            entries.append(Write(None if code & IS_22 else self._read(DEVAD), register, value))
            tail = tail + 1 & 0xFFFF
        if entries:
            self._write(TAIL, tail)
        self.lost = self._read(LOST)
        return entries
