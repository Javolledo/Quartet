"""Four-wire SPI target: a sensor with 64 registers like the LIS3DH, modes 0 and 3."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
REGISTERS = 64
WHO_AM_I, CTRL_REG1 = 0x0F, 0x20
# Places in the page of the thread. The names are those of spi_target.s.
PAIRS, COPY = 32, 32
COUNT, EVEN_LANE, ODD_LANE, ODD, READ_ONLY, KEEP = range(96, 102)
REQUEST, MIRROR = 105, 106
ODD_HERE = 128                      # odd registers, if there is no second page for them
EVEN_BITS, ODD_BITS = 0xAAAA, 0x5555
PAGE_USED = ODD_HERE + 32
PATIENCE = 20_000                   # looks at REQUEST before write_reg gives up


class SpiTargetError(Exception):
    pass


def _pages(threads):
    """The thread, and the page with the odd registers for the host: that of its partner if `threads` has two numbers."""
    both = (threads,) if isinstance(threads, int) else tuple(threads)
    if len(both) not in (1, 2) or any(t not in range(isa.N_THREAD) for t in both):
        raise ValueError(f"threads must be one thread, or a thread and its partner, not {threads}")
    thread = both[0]
    if len(both) == 1:
        return thread, isa.data_address(thread, ODD_HERE)
    if both[1] != thread ^ 1:
        raise ValueError(f"threads {both} must share one line unit")
    return thread, isa.data_address(both[1], 0)


def spread(byte):
    """The bits of a byte at the even places of a word, zeros between them."""
    return sum((byte >> i & 1) << 2 * i for i in range(8))


def _lane(register, value):
    """Bits of the interleaved pair that belong to a register."""
    return spread(value) if register & 1 else spread(value) << 1


def _pair(address):
    """Where the pair of a register is. The address arrives inverted, so the pairs are in reverse order."""
    return PAIRS + 31 - (address >> 1)


def add(board, *, cluster=0, threads=(0, 1), unit=None, group=0, pins=None, mode=3, registers=None, defines=None):
    """Puts the sensor on the board. Returns {thread: program}.

    It runs in one thread. With a pair, no program runs in the second one: 32 words of its page hold the odd registers.
    Both modes sample at the rising edge, so the chip does the same for 0 and 3.
    """
    thread, odd_page = _pages(threads)
    u = thread // 2 if unit is None else unit
    if u != thread // 2:
        raise ValueError(f"thread {thread} is paired with line unit {thread // 2}, not {u}")
    if mode not in (0, 3):
        raise ValueError(f"mode must be 0 or 3, got {mode}")
    p = {**DEFAULT_PINS, **(pins or {})}
    sck, mosi, cs = (isa.READ_PINS.index(p[name]) for name in ("sck", "mosi", "cs"))
    ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT)

    regs = [0] * REGISTERS
    regs[WHO_AM_I], regs[CTRL_REG1] = 0x33, 0x07
    for address, value in (registers or {}).items():
        if address not in range(REGISTERS):
            raise ValueError(f"register address {address} out of range 0..63")
        regs[address] = value & 0xFF

    page = isa.data_address(thread, 0)
    # In a write, what the thread queues before it knows A0 comes from the words above the pairs: they need some value.
    unused = range(PAGE_USED if odd_page >> 8 != thread else ODD_HERE)
    data = dict.fromkeys(unused, 0) | {k: regs[2 * k] for k in range(32)}
    for even in range(0, REGISTERS, 2):
        data[_pair(even)] = data[_pair(even) + COPY] = _lane(0, regs[even]) | _lane(1, regs[even + 1])
    data.update({COUNT: 0, EVEN_LANE: EVEN_BITS, ODD_LANE: ODD_BITS, ODD: odd_page - page, READ_ONLY: page + WHO_AM_I // 2,
                 MIRROR: 2 * page + _pair(0),
                 REQUEST: 0})

    program = assemble_file(HERE / "spi_target.s", defines={"ANY_PAGE": int(thread != 0), **(defines or {})},
                            pins={"CS": p["cs"]})
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.memory(odd_page, regs[1::2], group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "spi_target.v", ctrl=ctrl, txc=15, div=1, mid=0,
                    psel=sck | mosi << 4 | cs << 8 | 15 << 12, poly=0x10000)
    board.pin(p["miso"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return {thread: program}


class SpiSensor:
    """The registers of the sensor, from the host."""

    def __init__(self, link, *, cluster=0, threads=(0, 1), unit=None):
        self.link, self.cluster = link, cluster
        self.thread, self._odd_page = _pages(threads)
        self.unit = self.thread // 2 if unit is None else unit
        self._page = isa.data_address(self.thread, 0)

    def _place(self, address):
        return (self._odd_page if address & 1 else self._page) + (address >> 1)

    def read_reg(self, addr):
        return self.link.read_word(self.cluster, self._place(addr & 0x3F)) & 0xFF

    def read_regs(self, addr, count):
        return [self.read_reg(addr + i) for i in range(count)]

    def _served(self):
        for _ in range(PATIENCE):
            if not self.link.read_word(self.cluster, self._page + REQUEST):
                return
        quiet = (COUNT + self._page) / 60       # as long as `sync r4` waits
        raise SpiTargetError(f"the change waits for {quiet:.0f} us without bits, outside a command and a write")

    def write_reg(self, addr, value):
        """Returns when the next read of the controller gives the new value."""
        addr, value = addr & 0x3F, value & 0xFF
        pair = self._page + _pair(addr)
        self._served()
        self.link.write(self.cluster, self._page + KEEP,
                        [EVEN_BITS if addr & 1 else ODD_BITS, _lane(addr, value), self._place(addr), value, pair])
        self._served()

    def transactions(self):
        return self.link.read_word(self.cluster, self._page + COUNT)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        mine = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit
        if err >> 4 * self.thread & 0xF or err2 & mine:
            raise SpiTargetError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
