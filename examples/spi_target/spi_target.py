"""Four-wire SPI target emulating a 64-register LIS3DH sensor (modes 0 and 3)."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
COUNT_OFF = 64
TXC_OFF = 65


class SpiTargetError(Exception):
    pass


def _thread_id(threads):
    if isinstance(threads, (tuple, list)):
        if len(threads) != 1:
            raise ValueError("spi_target uses 1 thread")
        return threads[0]
    return threads


def add(board, *, cluster=0, threads=0, unit=None, group=0, pins=None,
        mode=3, registers=None, defines=None):
    """Add an SPI register-sensor target to board. Returns the assembled program."""
    t = _thread_id(threads)
    u = t // 2 if unit is None else unit
    if u != t // 2:
        raise ValueError(f"thread {t} is paired with line unit {t // 2}, not {u}")
    if mode not in (0, 3):
        raise ValueError(f"mode must be 0 or 3, got {mode}")
    p = {**DEFAULT_PINS, **(pins or {})}
    sck_idx = isa.READ_PINS.index(p["sck"])
    mosi_idx = isa.READ_PINS.index(p["mosi"])
    cs_idx = isa.READ_PINS.index(p["cs"])
    psel = sck_idx | (mosi_idx << 4) | (cs_idx << 8) | (15 << 12)

    txc = 7 | (mode << isa.TXC_TAG_SHIFT)
    ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN
            | isa.CTRL_FABEN | (7 << isa.CTRL_RXNB_SHIFT))
    data = {i: 0 for i in range(64)}
    data[0x0F] = 0x33
    data[0x20] = 0x07
    data[COUNT_OFF] = 0
    data[TXC_OFF] = txc
    if registers:
        for addr, val in registers.items():
            if not 0 <= addr < 64:
                raise ValueError(f"register address {addr} out of range 0..63")
            data[addr] = val & 0xFF

    program = assemble_file(HERE / "spi_target.s", defines=defines)
    board.thread(t, program, data=data, group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "spi_target.v",
        ctrl=ctrl, txc=txc, div=1, mid=0, psel=psel,
    )
    board.pin(p["miso"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return program


class SpiSensor:
    """Host-side access to the emulated sensor registers over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, thread=0, unit=None):
        self.link = link
        self.cluster = cluster
        self.thread = thread
        self.unit = thread // 2 if unit is None else unit
        self._page = isa.data_address(thread, 0)
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit

    def read_reg(self, addr):
        return self.link.read_word(self.cluster, self._page + (addr & 0x3F)) & 0xFF

    def write_reg(self, addr, value):
        self.link.write(self.cluster, self._page + (addr & 0x3F), value & 0xFF)

    def read_regs(self, addr, count):
        return [w & 0xFF for w in self.link.read(self.cluster, self._page + (addr & 0x3F), count)]

    def transactions(self):
        return self.link.read_word(self.cluster, self._page + COUNT_OFF)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            raise SpiTargetError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
