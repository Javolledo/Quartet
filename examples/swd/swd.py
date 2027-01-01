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
FLAG_CUT = 8
OP_TRANSFER, OP_RAW = 1, 2
ACK = 8             # word of the page
MIN_DIV, MAX_DIV = 2, 4096
MAX_BITS = 160      # clocks of SWCLK of the longest job: reset() with the switch from JTAG has 136

CONNECT_TRIES = 100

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


def _rate(div, mid):
    """Words for DIV and MID: SWCLK is low for mid clocks and high for the rest of div."""
    if not MIN_DIV <= div <= MAX_DIV:
        raise ValueError(f"div must be {MIN_DIV}..{MAX_DIV}, got {div}")
    mid = div // 2 if mid is None else mid
    if not 1 <= mid <= div - 1:
        raise ValueError(f"mid must be 1..{div - 1} with div={div}, got {mid}")
    return [div & 0xFFF, mid]


def _rate_or_keep(div, mid):
    """Flag and words of a job. Without div the rate stays as it is."""
    if div is None:
        if mid is not None:
            raise ValueError("mid needs div")
        return 0, [0, 0]
    return FLAG_SET_DIV, _rate(div, mid)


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
    div_reg, mid_val = _rate(div, mid)

    program = assemble_file(HERE / "swd.s", defines=defines)
    board.thread(t, program, data={0: 0, 1: 0}, group=group, cluster=cluster)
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
        self._written = None        # a DP write whose answer we have not seen yet: (address, data)
        self._page = isa.data_address(thread, 0)
        self._mail_bit = 1 << (2 * thread)
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit

    def _wait(self, clocks, poll_addr=None):
        """Until the thread has no job: word 0 of the page is 0. clocks: what the job takes at most on the wire.

        It may take the double and 4 units of TIMEH more (65536 clocks, 1.1 ms at 60 MHz)."""
        if not self.link.read_word(self.cluster, self._page):
            return
        timeh = isa.sys_address("TIMEH")
        since = self.link.read_word(self.cluster, timeh)
        while True:
            # The time before the page: if this computer was busy with something else, the page is the newer one.
            waited = (self.link.read_word(self.cluster, timeh) - since) & 0xFFFF
            if not self.link.read_word(self.cluster, self._page):
                return
            if waited > 2 * clocks // 65536 + 4:
                raise SwdError("the thread does not answer: is it running (RUN), and is its line unit on (CTRL)?")
            if poll_addr is not None:
                self.link.read_word(self.cluster, poll_addr)

    def _follow(self):
        """What the last write has changed, when its job has ended."""
        if self._written and self.link.read_word(self.cluster, self._page + ACK) == ACK_OK:
            addr, data = self._written
            if addr == 8:
                self.bank = data & 0xF
            elif addr == 4 and self.bank == 1:
                self.turn = 1 + ((data >> 8) & 3)
            elif addr == 4 and self.bank == 0:
                self.overrun = bool(data & 1)
        self._written = None

    def _finish(self):
        """A call that was interrupted may have left a job. It ends first. Without one the thread ignores the mail."""
        self.link.write(self.cluster, isa.sys_address("MAIL"), self._mail_bit)
        self._wait(MAX_BITS * MAX_DIV)
        self._follow()

    def _exec(self, words, *, written=None, div=None, poll_addr=None):
        """Runs a job. The thread has none when this is called."""
        errors = isa.sys_address("ERR")
        self.link.write(self.cluster, errors, [self._err_mask, self._err2_mask])        # of a job that was cut
        self.link.write(self.cluster, self._page, words)
        self._written = written
        self.link.write(self.cluster, isa.sys_address("MAIL"), self._mail_bit)
        self._wait(MAX_BITS * (MAX_DIV if div is None else div), poll_addr)     # without div, the slowest rate
        self._follow()
        err, err2 = self.link.read(self.cluster, errors, 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            raise SwdError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
        self._check_cut()

    def _check_cut(self):
        if self.link.read_word(self.cluster, self._page + 1) & FLAG_CUT:
            raise SwdError("the thread was stopped in the middle of a transfer: call connect()")

    def _raw(self, pairs, *, div=None, mid=None, poll_addr=None):
        flags, rate = _rate_or_keep(div, mid)
        self._finish()
        words = [OP_RAW, flags, *rate, len(pairs), 0, 0, 0]
        for nbits, data in pairs:
            words.extend(((nbits - 1) | TAG_TX, data & 0xFFFF))
        self._exec(words, div=div, poll_addr=poll_addr)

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
        if addr not in (0, 4, 8, 12):
            raise ValueError(f"addr must be 0, 4, 8 or 12, got {addr}")
        flags, rate = _rate_or_keep(div, mid)
        a2 = (addr >> 2) & 1
        a3 = (addr >> 3) & 1
        ap_b = int(bool(ap))
        rd_b = int(bool(read))
        par = (ap_b ^ rd_b ^ a2 ^ a3) & 1
        req = 1 | (ap_b << 1) | (rd_b << 2) | (a2 << 3) | (a3 << 4) | (par << 5) | (1 << 7)

        self._finish()              # before we look at turn and overrun, which it can change
        self._check_cut()
        flags |= (self.turn - 1) << 4
        if self.overrun:
            flags |= FLAG_OVERRUN
        if rd_b:
            flags |= FLAG_READ

        val = data & 0xFFFFFFFF
        wpar = (val.bit_count() & 1) ^ int(bool(bad_parity))
        words = [OP_TRANSFER, flags, *rate, req, val & 0xFFFF, (val >> 16) & 0xFFFF, wpar, 0]
        written = None if ap_b or rd_b or bad_parity else (addr, val)
        self._exec(words, written=written, div=div, poll_addr=poll_addr)

        ack, rlo, rhi, par_ok = self.link.read(self.cluster, self._page + ACK, 4)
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
        # The target may have ORUNDETECT set, and then every WAIT and FAULT has a data phase. We do not know it yet, so
        # we send one. The data of SELECT = 0 is 33 zeros: a target without ORUNDETECT takes them for idle clocks.
        self.overrun = True
        for _ in range(CONNECT_TRIES):
            self.write_dp(0, 0x1E, **kw)            # ABORT: clear the sticky errors, also the one of the last WAIT
            if self.write_dp(8, 0, **kw).ack != ACK_OK:     # SELECT = 0: address 4 is CTRL/STAT
                continue
            stat = self.read_dp(4, **kw)
            if stat.ack != ACK_OK or not stat.parity_ok:
                continue
            if stat.data & 1 and self.write_dp(4, stat.data & ~1, **kw).ack != ACK_OK:      # clear ORUNDETECT
                continue
            self.overrun = False
            return res.data
        raise SwdError(f"the target did not accept SELECT or CTRL/STAT in {CONNECT_TRIES} tries")
