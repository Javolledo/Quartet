"""ADIv5.2 SWD host: line reset, JTAG-to-SWD switch, DPIDR, DP/AP reads & writes."""
from dataclasses import dataclass
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"swclk": "uio0", "swdio": "uio1"}
CTRL_BASE = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN  # LSB first
TAG_TX = 0x10
FLAG_SET_DIV = 1
FLAG_OVERRUN = 2
FLAG_READ = 4

ACK_OK = 1
ACK_WAIT = 2
ACK_FAULT = 4


class SwdError(Exception):
    pass


@dataclass(frozen=True)
class Result:
    ack: int
    data: int | None
    parity_ok: bool


def _thread_id(threads):
    if isinstance(threads, (tuple, list)):
        if len(threads) != 1:
            raise ValueError("swd host uses 1 thread")
        return threads[0]
    return threads


def add(board, *, cluster=0, threads=0, unit=None, group=0, pins=None,
        div=4, mid=None, defines=None):
    """Add an SWD host to board. Returns the assembled program."""
    t = _thread_id(threads)
    u = t // 2 if unit is None else unit
    if u != t // 2:
        raise ValueError(f"thread {t} is paired with line unit {t // 2}, not {u}")
    p = {**DEFAULT_PINS, **(pins or {})}
    swdio_idx = isa.READ_PINS.index(p["swdio"])
    psel = 0xFFF0 | swdio_idx
    div_reg = div & 0xFFF
    mid_val = ((div if div else 4096) // 2) if mid is None else mid

    program = assemble_file(HERE / "swd.s", defines=defines)
    board.thread(t, program, group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "swd.v",
        ctrl=CTRL_BASE, txc=TAG_TX, div=div_reg, mid=mid_val, psel=psel,
    )
    board.pin(p["swclk"], group=group, cluster=cluster, line=(u, 2), enable="always", idle=0)
    board.pin(p["swdio"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return program


class Swd:
    """Host-side blocking SWD controller over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, thread=0, unit=None):
        self.link = link
        self.cluster = cluster
        self.thread = thread
        self.unit = thread // 2 if unit is None else unit
        self.turn = 1
        self.bank = 0
        self.overrun = False
        self._page = isa.data_address(thread, 0)
        self._mail_bit = 1 << (2 * thread)
        self._hev_bit = 1 << (2 * thread)
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit

    def _exec(self, words, *, poll_addr=None):
        hev_addr = isa.sys_address("HEV")
        self.link.write(self.cluster, self._page, words)
        self.link.write(self.cluster, hev_addr, self._hev_bit)
        self.link.write(self.cluster, isa.sys_address("MAIL"), self._mail_bit)
        while not (self.link.read_word(self.cluster, hev_addr) & self._hev_bit):
            if poll_addr is not None:
                self.link.read_word(self.cluster, poll_addr)
        self.link.write(self.cluster, hev_addr, self._hev_bit)
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            self.link.write(self.cluster, isa.sys_address("ERR"), [err & self._err_mask, err2 & self._err2_mask])
            raise SwdError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")

    def _raw(self, pairs, *, div=None, mid=None, poll_addr=None):
        set_div = div is not None
        div_reg = (div & 0xFFF) if set_div else 0
        mid_val = (((div if div else 4096) // 2) if mid is None else mid) if set_div else 0
        flags = FLAG_SET_DIV if set_div else 0
        header = [0, flags, div_reg, mid_val, len(pairs), 0, 0, 0]
        payload = []
        for nbits, data in pairs:
            payload.extend(((nbits - 1) | TAG_TX, data & 0xFFFF))
        self._exec(header + payload, poll_addr=poll_addr)

    def reset(self, *, switch=False, div=None, mid=None, poll_addr=None):
        """Line reset (>=50 highs + 8 lows), optionally preceded by JTAG-to-SWD switch (0xE79E)."""
        pairs = []
        if switch:
            pairs += [(16, 0xFFFF), (16, 0xFFFF), (16, 0xFFFF), (8, 0xFF), (16, 0xE79E)]
        pairs += [(16, 0xFFFF), (16, 0xFFFF), (16, 0xFFFF), (8, 0xFF), (8, 0x00)]
        self._raw(pairs, div=div, mid=mid, poll_addr=poll_addr)
        self.turn = 1

    def transfer(self, ap, read, addr, data=0, *, bad_parity=False, div=None, mid=None, poll_addr=None):
        """Execute one SWD DP or AP transaction. Returns Result(ack, data, parity_ok)."""
        a2 = (addr >> 2) & 1
        a3 = (addr >> 3) & 1
        ap_b = int(bool(ap))
        rd_b = int(bool(read))
        par = (ap_b ^ rd_b ^ a2 ^ a3) & 1
        req = 1 | (ap_b << 1) | (rd_b << 2) | (a2 << 3) | (a3 << 4) | (par << 5) | (1 << 7)

        set_div = div is not None
        div_reg = (div & 0xFFF) if set_div else 0
        mid_val = (((div if div else 4096) // 2) if mid is None else mid) if set_div else 0
        flags = ((self.turn - 1) << 4)
        if set_div:
            flags |= FLAG_SET_DIV
        if self.overrun:
            flags |= FLAG_OVERRUN
        if rd_b:
            flags |= FLAG_READ

        val = data & 0xFFFFFFFF
        wpar = (val.bit_count() & 1) ^ int(bool(bad_parity))
        header = [1, flags, div_reg, mid_val, req, val & 0xFFFF, (val >> 16) & 0xFFFF, wpar]
        self._exec(header, poll_addr=poll_addr)

        ack, rlo, rhi, par_ok = self.link.read(self.cluster, self._page + 8, 4)
        if not rd_b and ack == ACK_OK and not bad_parity and not ap_b:
            if addr == 8:
                self.bank = val & 0xF
            elif addr == 4 and self.bank == 1:
                self.turn = 1 + ((val >> 8) & 3)
            elif addr == 4 and self.bank == 0:
                self.overrun = bool(val & 1)
        payload = (rlo | (rhi << 16)) if (rd_b and ack == ACK_OK) else (val if not rd_b else None)
        return Result(ack, payload, bool(par_ok))

    def read_dp(self, addr, **kw):
        return self.transfer(False, True, addr, **kw)

    def write_dp(self, addr, data, **kw):
        return self.transfer(False, False, addr, data, **kw)

    def read_ap(self, addr, **kw):
        return self.transfer(True, True, addr, **kw)

    def write_ap(self, addr, data, **kw):
        return self.transfer(True, False, addr, data, **kw)

    def connect(self, *, switch=True, **kw):
        """Reset, read DPIDR, clear sticky errors, select DP bank 0, and clear ORUNDETECT."""
        self.reset(switch=switch, **kw)
        res = self.read_dp(0, **kw)
        if res.ack != ACK_OK or not res.parity_ok:
            raise SwdError(f"DPIDR failed: ack={res.ack} parity_ok={res.parity_ok}")
        self.write_dp(0, 0x1E, **kw)  # ABORT: clear sticky error flags
        self.write_dp(8, 0, **kw)     # SELECT = 0: DPBANKSEL = 0 (CTRL/STAT)
        stat = self.read_dp(4, **kw)
        if stat.ack == ACK_OK and stat.parity_ok and (stat.data & 1):
            self.write_dp(4, stat.data & ~1, **kw)  # clear ORUNDETECT
        self.bank = 0
        self.overrun = False
        return res.data
