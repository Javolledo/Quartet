"""Fast four-wire SPI target emulating a 64-register LIS3DH sensor (modes 0 and 3, up to 3 MHz)."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
COUNT_OFF = 128
TXC_OFF = 129
ODD_BASE_OFF = 130
CTRL_OFF = 131


class SpiTargetError(Exception):
    pass


def _thread_pair(threads):
    if not isinstance(threads, (tuple, list)) or len(threads) != 2:
        raise ValueError("spi_target uses a pair of threads sharing one line unit, e.g. (0, 1)")
    t0, t1 = threads
    if t0 == t1 or (t0 // 2) != (t1 // 2):
        raise ValueError(f"threads {threads} must be distinct and share one line unit")
    return t0, t1


def _mirror_data(regs, odd):
    data = {}
    for k in range(32):
        val = regs[2 * k + odd] & 0xFF
        for m in (0, 32, 64, 96):
            data[m + k] = val
    return data


def add(board, *, cluster=0, threads=(0, 1), unit=None, group=0, pins=None,
        mode=3, registers=None, defines=None):
    """Add a fast SPI register-sensor target to board. Returns {t0: main_prog, t1: odd_prog}."""
    t0, t1 = _thread_pair(threads)
    u = t0 // 2 if unit is None else unit
    if u != t0 // 2:
        raise ValueError(f"threads {threads} are paired with line unit {t0 // 2}, not {u}")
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

    regs = [0] * 64
    regs[0x0F] = 0x33
    regs[0x20] = 0x07
    if registers:
        for addr, val in registers.items():
            if not 0 <= addr < 64:
                raise ValueError(f"register address {addr} out of range 0..63")
            regs[addr] = val & 0xFF

    even_data = _mirror_data(regs, 0)
    even_data[COUNT_OFF] = 0
    even_data[TXC_OFF] = txc
    even_data[ODD_BASE_OFF] = isa.data_address(t1, 0)
    even_data[CTRL_OFF] = ctrl & ~isa.CTRL_TXEN
    even_data[CTRL_OFF + 1] = ctrl
    odd_data = _mirror_data(regs, 1)

    prog0 = assemble_file(HERE / "spi_target.s", defines=defines, pins={"MOSI": p["mosi"]})
    prog1 = assemble_file(HERE / "spi_target_odd.s")
    board.thread(t0, prog0, data=even_data, group=group, cluster=cluster)
    board.thread(t1, prog1, data=odd_data, group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "spi_target.v",
        ctrl=ctrl, txc=txc, div=1, mid=0, psel=psel,
    )
    board.pin(p["miso"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return {t0: prog0, t1: prog1}


class SpiSensor:
    """Host-side access to the emulated sensor registers over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, threads=(0, 1), unit=None):
        self.link = link
        self.cluster = cluster
        self.t0, self.t1 = _thread_pair(threads)
        self.unit = self.t0 // 2 if unit is None else unit
        self._even_page = isa.data_address(self.t0, 0)
        self._odd_page = isa.data_address(self.t1, 0)
        self._err_mask = (0xF << (4 * self.t0)) | (0xF << (4 * self.t1))
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit

    def read_reg(self, addr):
        addr &= 0x3F
        base = self._odd_page if (addr & 1) else self._even_page
        return self.link.read_word(self.cluster, base + (addr >> 1)) & 0xFF

    def write_reg(self, addr, value):
        addr &= 0x3F
        val = value & 0xFF
        base = self._odd_page if (addr & 1) else self._even_page
        k = addr >> 1
        for m in (0, 32, 64, 96):
            self.link.write(self.cluster, base + m + k, val)

    def read_regs(self, addr, count):
        return [self.read_reg(addr + i) for i in range(count)]

    def transactions(self):
        return self.link.read_word(self.cluster, self._even_page + COUNT_OFF)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            raise SpiTargetError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
