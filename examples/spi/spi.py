"""Four-wire SPI controller (modes 0-3, 8-32 bit words, zero-gap bursts) and W25Q64 flash driver."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "ui3"}
BUF_OFF = 8
MAX_WORDS = isa.PAGE_WORDS - BUF_OFF  # 248 line-unit words per chunk
FLAG_HOLD_CS = 1
FLAG_DUAL = 2
FLAG_SET_DIV = 4
FLAG_FAST_DUAL = 8


class SpiError(Exception):
    pass


def _thread_id(threads):
    if isinstance(threads, (tuple, list)):
        if len(threads) != 1:
            raise ValueError("spi controller uses 1 thread")
        return threads[0]
    return threads


def _ctrl_word(bits, lsb):
    return (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN
            | (0 if lsb else isa.CTRL_MSB) | ((bits - 1) << isa.CTRL_RXNB_SHIFT))


def _txc_word(bits, mode):
    return (bits - 1) | (mode << isa.TXC_TAG_SHIFT)


def _split_width(width):
    if not 8 <= width <= 32:
        raise ValueError(f"word width must be 8..32, got {width}")
    if width <= 16:
        return width, 0
    w1 = width // 2
    return w1, width - w1


def add(board, *, cluster=0, threads=0, unit=None, group=0, pins=None,
        mode=0, width=8, lsb=False, div=4, mid=None, defines=None):
    """Add an SPI controller to board. Returns the assembled program."""
    t = _thread_id(threads)
    u = t // 2 if unit is None else unit
    if u != t // 2:
        raise ValueError(f"thread {t} is paired with line unit {t // 2}, not {u}")
    if mode not in range(4):
        raise ValueError(f"mode must be 0..3, got {mode}")
    p = {**DEFAULT_PINS, **(pins or {})}
    miso_idx = isa.READ_PINS.index(p["miso"])
    psel = 0xFFF0 | miso_idx
    w1, _ = _split_width(width)
    div_eff = div if div else 4096
    div_reg = div & 0xFFF
    mid_val = (div_eff // 2) if mid is None else mid

    program = assemble_file(HERE / "spi.s", defines=defines, pins={"CS": p["cs"]})
    # Store initial effective divider in [4] so Spi() knows whether div <= 12.
    board.thread(t, program, data={4: div_reg}, group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "spi.v",
        ctrl=_ctrl_word(w1, lsb), txc=_txc_word(w1, mode),
        div=div_reg, mid=mid_val, psel=psel,
    )
    board.pin(p["cs"], group=group, cluster=cluster, idle=1)
    board.pin(p["sck"], group=group, cluster=cluster, line=(u, 0), enable="always", idle=(mode >> 1) & 1)
    board.pin(p["mosi"], group=group, cluster=cluster, line=(u, 1), enable="always", idle=0)
    return program


class Spi:
    """Host-side blocking controller over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, thread=0, unit=None, mode=0, width=8, lsb=False, div=None):
        self.link = link
        self.cluster = cluster
        self.thread = thread
        self.unit = thread // 2 if unit is None else unit
        self.mode = mode
        self.width = width
        self.lsb = lsb
        self._page = isa.data_address(thread, 0)
        self._mail_bit = 1 << (2 * thread)
        self._hev_bit = 1 << (2 * thread)
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit
        if div is None:
            raw_div = self.link.read_word(cluster, self._page + 4)
            self._div = raw_div if raw_div else 4096
        else:
            self._div = div if div else 4096

    def _run_chunk(self, raw_words, ctrl1, txc1, count, flags, div_reg=0, mid_val=0,
                   ctrl2=0, txc2=0, poll_addr=None):
        hev_addr = isa.sys_address("HEV")
        # Clear any stale HEV from an interrupted prior call before raising MAIL.
        self.link.write(self.cluster, hev_addr, self._hev_bit)
        header = [ctrl1, txc1, count, flags, div_reg, mid_val, ctrl2, txc2]
        self.link.write(self.cluster, self._page, header + raw_words)
        self.link.write(self.cluster, isa.sys_address("MAIL"), self._mail_bit)
        while not (self.link.read_word(self.cluster, hev_addr) & self._hev_bit):
            if poll_addr is not None:
                self.link.read_word(self.cluster, poll_addr)
        self.link.write(self.cluster, hev_addr, self._hev_bit)
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            self.link.write(self.cluster, isa.sys_address("ERR"), [err & self._err_mask, err2 & self._err2_mask])
            raise SpiError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
        return self.link.read(self.cluster, self._page + BUF_OFF, len(raw_words)) if raw_words else []

    def transfer(self, words, *, mode=None, width=None, lsb=None, div=None, mid=None,
                 hold_cs=False, poll_addr=None):
        """Full-duplex SPI transfer for one CS selection."""
        mode = self.mode if mode is None else mode
        width = self.width if width is None else width
        lsb = self.lsb if lsb is None else lsb
        w1, w2 = _split_width(width)
        dual = w2 > 0 and w1 != w2

        set_div = div is not None
        if set_div:
            self._div = div if div else 4096
        eff_div = self._div
        if dual and eff_div < 4:
            raise SpiError(f"odd width {width} requires div >= 4 (got {eff_div})")

        ctrl1 = _ctrl_word(w1, lsb)
        txc1 = _txc_word(w1, mode)
        ctrl2 = _ctrl_word(w2, lsb) if dual else 0
        txc2 = (_txc_word(w2, mode) | isa.TXC_MORE) if dual else 0

        mask1 = (1 << w1) - 1
        mask2 = (1 << w2) - 1 if w2 else 0
        if w2:
            raw = []
            for w in words:
                if lsb:
                    raw.append(w & mask1)
                    raw.append((w >> w1) & mask2)
                else:
                    raw.append((w >> w2) & mask1)
                    raw.append(w & mask2)
            step = 2
        else:
            raw = [w & mask1 for w in words]
            step = 1

        max_raw = MAX_WORDS - (MAX_WORDS % step)
        rx_raw = []
        div_reg = (eff_div & 0xFFF)
        mid_val = ((eff_div // 2) if mid is None else mid) if set_div else 0

        for i in range(0, max(1, len(raw)), max_raw):
            chunk = raw[i:i + max_raw]
            last = (i + max_raw) >= len(raw)
            flags = FLAG_HOLD_CS if (hold_cs or not last) else 0
            if dual:
                flags |= FLAG_DUAL
                if eff_div <= 12:
                    flags |= FLAG_FAST_DUAL
            if set_div and i == 0:
                flags |= FLAG_SET_DIV
            count = len(chunk) // 2 if dual else len(chunk)
            rx_raw.extend(self._run_chunk(
                chunk, ctrl1, txc1, count, flags, div_reg, mid_val, ctrl2, txc2, poll_addr=poll_addr
            ))

        if not w2:
            return rx_raw
        out = []
        for i in range(0, len(rx_raw), 2):
            a, b = rx_raw[i], rx_raw[i + 1]
            out.append((a | (b << w1)) if lsb else ((a << w2) | b))
        return out


class W25Q64:
    """Blocking W25Q64 flash helper on top of Spi."""

    def __init__(self, spi, *, hz=60_000_000):
        self.spi = spi
        self.hz = hz

    def _chip_time(self):
        lo, hi = self.spi.link.read(self.spi.cluster, isa.sys_address("TIMEL"), 2)
        return lo | (hi << 16)

    def jedec_id(self):
        rx = self.spi.transfer([0x9F, 0, 0, 0])
        ident = tuple(rx[1:4])
        if ident in ((0xFF, 0xFF, 0xFF), (0x00, 0x00, 0x00)):
            raise SpiError(f"invalid JEDEC ID: {ident}")
        return ident

    def status(self):
        return self.spi.transfer([0x05, 0])[1]

    def write_enable(self):
        self.spi.transfer([0x06])

    def wait_ready(self, timeout_s=0.5):
        """Poll BUSY until ready or timeout_s of chip time elapses (default 0.5 s >= 400 ms max erase)."""
        start = self._chip_time()
        limit = int(timeout_s * self.hz)
        while True:
            if not (self.status() & 1):
                return
            elapsed = (self._chip_time() - start) & 0xFFFFFFFF
            if elapsed >= limit:
                raise SpiError("flash busy timeout")

    def read(self, addr, length):
        cmd = [0x03, (addr >> 16) & 0xFF, (addr >> 8) & 0xFF, addr & 0xFF]
        rx = self.spi.transfer(cmd + [0] * length)
        return bytes(rx[4:])

    def page_program(self, addr, data, *, timeout_s=0.5):
        """Program data starting at addr, automatically splitting across 256-byte page boundaries."""
        data = bytes(data)
        pos = 0
        while pos < len(data):
            cur = addr + pos
            room = 256 - (cur & 0xFF)
            chunk = data[pos:pos + room]
            self.write_enable()
            cmd = [0x02, (cur >> 16) & 0xFF, (cur >> 8) & 0xFF, cur & 0xFF]
            self.spi.transfer(cmd + list(chunk))
            self.wait_ready(timeout_s=timeout_s)
            pos += len(chunk)

    def sector_erase(self, addr, *, timeout_s=0.5):
        self.write_enable()
        self.spi.transfer([0x20, (addr >> 16) & 0xFF, (addr >> 8) & 0xFF, addr & 0xFF])
        self.wait_ready(timeout_s=timeout_s)
