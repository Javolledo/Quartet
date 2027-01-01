"""IEEE 1149.1 JTAG controller supporting arbitrary IR/DR scan lengths and multi-TAP chains."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"tck": "uio0", "tms": "uio1", "tdi": "uio2", "tdo": "ui3"}
BUF_OFF = 4
MAX_PAIRS = (isa.PAGE_WORDS - BUF_OFF) // 2  # 126 command pairs per host call
CTRL_BASE = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN  # LSB first
TAG_TDI = 0
TAG_TMS = 1
TAG_TDI_EXIT = 2
FLAG_SET_DIV = 1


class JtagError(Exception):
    pass


def _thread_id(threads):
    if isinstance(threads, (tuple, list)):
        if len(threads) != 1:
            raise ValueError("jtag controller uses 1 thread")
        return threads[0]
    return threads


def add(board, *, cluster=0, threads=0, unit=None, group=0, pins=None,
        div=4, mid=None, defines=None):
    """Add a JTAG controller to board. Returns the assembled program."""
    t = _thread_id(threads)
    u = t // 2 if unit is None else unit
    if u != t // 2:
        raise ValueError(f"thread {t} is paired with line unit {t // 2}, not {u}")
    p = {**DEFAULT_PINS, **(pins or {})}
    tdo_idx = isa.READ_PINS.index(p["tdo"])
    psel = 0xFFF0 | tdo_idx
    div_reg = (div - (defines or {}).get("DIV_SUB", 0)) & 0xFFF
    mid_val = ((div if div else 4096) // 2) if mid is None else mid

    program = assemble_file(HERE / "jtag.s", defines=defines)
    board.thread(t, program, group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "jtag.v",
        ctrl=CTRL_BASE, txc=(TAG_TMS << isa.TXC_TAG_SHIFT),
        div=div_reg, mid=mid_val, psel=psel,
    )
    board.pin(p["tck"], group=group, cluster=cluster, line=(u, 0), enable="always", idle=0)
    board.pin(p["tms"], group=group, cluster=cluster, line=(u, 1), enable="always", idle=1)
    board.pin(p["tdi"], group=group, cluster=cluster, line=(u, 2), enable="always", idle=0)
    return program


class Jtag:
    """Host-side blocking JTAG controller over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, thread=0, unit=None):
        self.link = link
        self.cluster = cluster
        self.thread = thread
        self.unit = thread // 2 if unit is None else unit
        self._page = isa.data_address(thread, 0)
        self._mail_bit = 1 << (2 * thread)
        self._hev_bit = 1 << (2 * thread)
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit

    def _run_pairs(self, pairs, *, div=None, mid=None, poll_addr=None):
        out = []
        set_div = div is not None
        div_reg = (div & 0xFFF) if set_div else 0
        mid_val = (((div if div else 4096) // 2) if mid is None else mid) if set_div else 0
        hev_addr = isa.sys_address("HEV")
        for i in range(0, len(pairs), MAX_PAIRS):
            chunk = pairs[i:i + MAX_PAIRS]
            flags = FLAG_SET_DIV if (set_div and i == 0) else 0
            header = [len(chunk), flags, div_reg, mid_val]
            payload = []
            for txc, data in chunk:
                payload.extend((txc, data & 0xFFFF))
            self.link.write(self.cluster, self._page, header + payload)
            self.link.write(self.cluster, hev_addr, self._hev_bit)
            self.link.write(self.cluster, isa.sys_address("MAIL"), self._mail_bit)
            while not (self.link.read_word(self.cluster, hev_addr) & self._hev_bit):
                if poll_addr is not None:
                    self.link.read_word(self.cluster, poll_addr)
            self.link.write(self.cluster, hev_addr, self._hev_bit)
            err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
            if (err & self._err_mask) or (err2 & self._err2_mask):
                self.link.write(self.cluster, isa.sys_address("ERR"), [err & self._err_mask, err2 & self._err2_mask])
                raise JtagError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
            words = self.link.read(self.cluster, self._page + BUF_OFF, 2 * len(chunk))
            for k in range(len(chunk)):
                out.append(words[2 * k + 1])
        return out

    def tms(self, bits, count, *, div=None, mid=None, poll_addr=None):
        """Clock count TMS bits (1..16, LSB first)."""
        if not 1 <= count <= 16:
            raise ValueError(f"TMS count must be 1..16, got {count}")
        txc = (count - 1) | (TAG_TMS << isa.TXC_TAG_SHIFT)
        self._run_pairs([(txc, bits)], div=div, mid=mid, poll_addr=poll_addr)

    def reset(self, *, div=None, mid=None, poll_addr=None):
        """Five TMS=1 clocks (Test-Logic-Reset) then one TMS=0 clock (Run-Test/Idle)."""
        self.tms(0b011111, 6, div=div, mid=mid, poll_addr=poll_addr)

    def scan(self, value, width, *, ir=False, check_ir_capture=False, div=None, mid=None, poll_addr=None):
        """Idle-to-Idle IR or DR scan of any bit length (>= 0). LSB shifts first."""
        if width < 0:
            raise ValueError(width)
        if width == 0:
            # Enter Capture -> Exit1 -> Update -> Idle without visiting Shift
            self.tms(0b011011 if ir else 0b01101, 6 if ir else 5, div=div, mid=mid, poll_addr=poll_addr)
            return 0
        pairs = []
        # Enter Shift-IR (TMS 1,1,0,0 -> 0b0011) or Shift-DR (TMS 1,0,0 -> 0b001)
        enter_bits, enter_len = (0b0011, 4) if ir else (0b001, 3)
        pairs.append(((enter_len - 1) | (TAG_TMS << isa.TXC_TAG_SHIFT), enter_bits))

        # Shift first (width - 1) bits in chunks of up to 16 bits with TMS=0
        tdi_indices = []
        pos = 0
        rem = width - 1
        while rem > 0:
            n = min(16, rem)
            chunk_val = (value >> pos) & ((1 << n) - 1)
            tdi_indices.append((len(pairs), pos, n))
            pairs.append(((n - 1) | (TAG_TDI << isa.TXC_TAG_SHIFT), chunk_val))
            pos += n
            rem -= n

        # Final bit with TMS=1 (Shift -> Exit1)
        last_bit = (value >> (width - 1)) & 1
        tdi_indices.append((len(pairs), width - 1, 1))
        pairs.append((0 | (TAG_TDI_EXIT << isa.TXC_TAG_SHIFT), last_bit))

        # Exit1 -> Update -> Idle (TMS 1,0 -> 0b01)
        pairs.append((1 | (TAG_TMS << isa.TXC_TAG_SHIFT), 0b01))

        res = self._run_pairs(pairs, div=div, mid=mid, poll_addr=poll_addr)
        out = 0
        for idx, bit_pos, n in tdi_indices:
            out |= (res[idx] & ((1 << n) - 1)) << bit_pos
        if ir and check_ir_capture:
            if (width >= 2 and (out & 3) != 1) or (width == 1 and (out & 1) != 1):
                raise JtagError(f"invalid Capture-IR bits: 0b{out & 3:02b} (expected 01)")
        return out

    def scan_ir(self, value, width, *, check_capture=True, **kw):
        return self.scan(value, width, ir=True, check_ir_capture=check_capture, **kw)

    def scan_dr(self, value, width, **kw):
        return self.scan(value, width, ir=False, **kw)

    def read_idcodes(self, count=1, **kw):
        """Reset TAP chain and read count 32-bit IDCODEs (index 0 is TAP nearest TDO)."""
        self.reset(**kw)
        raw = self.scan_dr(0, 32 * count, **kw)
        codes = [(raw >> (32 * i)) & 0xFFFFFFFF for i in range(count)]
        for code in codes:
            if code in (0x00000000, 0xFFFFFFFF) or not (code & 1):
                raise JtagError(f"invalid IDCODE: 0x{code:08X}")
        return codes
