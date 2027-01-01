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
FLAG_CONTINUE = 4
FLAG_FAST_DUAL = 8
FLAG_STARTED = 16
MIN_DIV, MAX_DIV = 2, 4096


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


def _rate(div, mid):
    """div and mid, checked. The first part of a clock period has mid clocks of the chip, the second the rest of div."""
    if not MIN_DIV <= div <= MAX_DIV:
        raise ValueError(f"div must be {MIN_DIV}..{MAX_DIV}, got {div}")
    mid = div // 2 if mid is None else mid
    if not 1 <= mid <= div - 1:
        raise ValueError(f"mid must be 1..{div - 1} with div={div}, got {mid}")
    return div, mid


def _check_mode(mode):
    if mode not in range(4):
        raise ValueError(f"mode must be 0..3, got {mode}")


def add(board, *, cluster=0, threads=0, unit=None, group=0, pins=None,
        mode=0, width=8, lsb=False, div=4, mid=None, defines=None):
    """Add an SPI controller to board. Returns the assembled program."""
    t = _thread_id(threads)
    u = t // 2 if unit is None else unit
    if u != t // 2:
        raise ValueError(f"thread {t} is paired with line unit {t // 2}, not {u}")
    _check_mode(mode)
    p = {**DEFAULT_PINS, **(pins or {})}
    miso_idx = isa.READ_PINS.index(p["miso"])
    psel = 0xFFF0 | miso_idx
    w1, _ = _split_width(width)
    div, mid = _rate(div, mid)
    div_reg = div & 0xFFF

    program = assemble_file(HERE / "spi.s", defines=defines, pins={"CS": p["cs"]})
    # Spi() reads div and mid from the page.
    board.thread(t, program, data={0: 0, 4: div_reg, 5: mid}, group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "spi.v",
        ctrl=_ctrl_word(w1, lsb), txc=_txc_word(w1, mode),
        div=div_reg, mid=mid, psel=psel,
    )
    board.pin(p["cs"], group=group, cluster=cluster, idle=1)
    board.pin(p["sck"], group=group, cluster=cluster, line=(u, 0), enable="always", idle=(mode >> 1) & 1)
    board.pin(p["mosi"], group=group, cluster=cluster, line=(u, 1), enable="always", idle=0)
    return program


class Spi:
    """Host-side blocking controller over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, thread=0, unit=None, mode=0, width=8, lsb=False, div=None):
        _check_mode(mode)
        _split_width(width)
        self.link = link
        self.cluster = cluster
        self.thread = thread
        self.unit = thread // 2 if unit is None else unit
        self.mode = mode
        self.width = width
        self.lsb = lsb
        self._page = isa.data_address(thread, 0)
        self._mail_bit = 1 << (2 * thread)
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit
        self._held = False          # the last transfer has left CS low for the next one
        if div is None:
            div, mid = self.link.read(cluster, self._page + 4, 2)
            self._div, self._mid = div or 4096, mid
        else:
            self._div, self._mid = _rate(div, None)

    def _wait(self, clocks, poll_addr=None):
        """Until the thread has no transfer: word 0 of the page is 0. clocks: what the transfer takes at most on the wire.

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
                raise SpiError("the thread does not answer: is it running (RUN), and is its line unit on (CTRL)?")
            if poll_addr is not None:
                self.link.read_word(self.cluster, poll_addr)

    def _run_chunk(self, raw_words, ctrl1, txc1, count, flags, ctrl2=0, txc2=0, poll_addr=None):
        """Runs a part of a transfer. The thread has none when this is called."""
        mail, errors = isa.sys_address("MAIL"), isa.sys_address("ERR")
        self.link.write(self.cluster, errors, [self._err_mask, self._err2_mask])    # of a transfer that was cut
        header = [ctrl1, txc1, count, flags, self._div & 0xFFF, self._mid, ctrl2, txc2]
        self.link.write(self.cluster, self._page, header + raw_words)
        self.link.write(self.cluster, mail, self._mail_bit)
        self._wait(len(raw_words) * 16 * self._div, poll_addr)
        err, err2 = self.link.read(self.cluster, errors, 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            raise SpiError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
        page = self.link.read(self.cluster, self._page, len(header) + len(raw_words))
        if page[3] & FLAG_STARTED:
            raise SpiError("the thread was stopped in the middle of the transfer")
        return page[BUF_OFF:]

    def transfer(self, words, *, mode=None, width=None, lsb=None, div=None, mid=None,
                 hold_cs=False, poll_addr=None):
        """Full-duplex SPI transfer for one CS selection. div and mid also count for the next ones.

        hold_cs leaves CS low, and the next transfer of this object goes on in the same selection."""
        mode = self.mode if mode is None else mode
        width = self.width if width is None else width
        lsb = self.lsb if lsb is None else lsb
        _check_mode(mode)
        w1, w2 = _split_width(width)
        dual = w2 > 0 and w1 != w2

        if div is not None or mid is not None:
            div, mid = _rate(self._div if div is None else div, mid)
        else:
            div, mid = self._div, self._mid
        if dual and div < 4:
            raise ValueError(f"div must be 4..{MAX_DIV} with the odd width {width}, got {div}")
        self._div, self._mid = div, mid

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
        # A call that was interrupted may have left a transfer. It ends first. Without one the thread ignores the mail.
        self.link.write(self.cluster, isa.sys_address("MAIL"), self._mail_bit)
        self._wait(MAX_WORDS * 16 * MAX_DIV)
        held, self._held = self._held, False
        if held and self.link.read_word(self.cluster, self._page + 3) & FLAG_STARTED:
            raise SpiError("the thread was stopped after a transfer with hold_cs, and CS is high again")
        for i in range(0, max(1, len(raw)), max_raw):
            chunk = raw[i:i + max_raw]
            last = (i + max_raw) >= len(raw)
            flags = FLAG_HOLD_CS if (hold_cs or not last) else 0
            if held or i > 0:
                flags |= FLAG_CONTINUE
            if dual:
                flags |= FLAG_DUAL
                if div <= 12:
                    flags |= FLAG_FAST_DUAL
            count = len(chunk) // 2 if dual else len(chunk)
            rx_raw.extend(self._run_chunk(
                chunk, ctrl1, txc1, count, flags, ctrl2, txc2, poll_addr=poll_addr
            ))
        self._held = hold_cs

        if not w2:
            return rx_raw
        out = []
        for i in range(0, len(rx_raw), 2):
            a, b = rx_raw[i], rx_raw[i + 1]
            out.append((a | (b << w1)) if lsb else ((a << w2) | b))
        return out


class W25Q64:
    """Blocking W25Q64 flash helper on top of Spi."""
    SIZE = 1 << 23

    def __init__(self, spi, *, hz=60_000_000):
        self.spi = spi
        self.hz = hz

    def _command(self, opcode, addr, count=0):
        if not 0 <= addr <= self.SIZE - max(count, 1):
            raise ValueError(f"addr must be 0..0x{self.SIZE - max(count, 1):06X} for {count} bytes, got {addr}")
        return [opcode, addr >> 16, (addr >> 8) & 0xFF, addr & 0xFF]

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
        """Poll BUSY until ready or timeout_s of chip time elapses (default 0.5 s >= 400 ms max erase; under 71 s)."""
        link, cluster = self.spi.link, self.spi.cluster
        start = link.time(cluster)
        limit = int(timeout_s * self.hz)
        while True:
            elapsed = (link.time(cluster) - start) & 0xFFFFFFFF      # before the status: that one is later than the limit
            if not (self.status() & 1):
                return
            if elapsed >= limit:
                raise SpiError("flash busy timeout")

    def read(self, addr, length):
        rx = self.spi.transfer(self._command(0x03, addr, length) + [0] * length)
        return bytes(rx[4:])

    def page_program(self, addr, data, *, timeout_s=0.5):
        """Program data starting at addr, automatically splitting across 256-byte page boundaries."""
        data = bytes(data)
        self._command(0x02, addr, len(data))        # checks the whole range before the first page
        pos = 0
        while pos < len(data):
            cur = addr + pos
            room = 256 - (cur & 0xFF)
            chunk = data[pos:pos + room]
            self.write_enable()
            self.spi.transfer(self._command(0x02, cur) + list(chunk))
            self.wait_ready(timeout_s=timeout_s)
            pos += len(chunk)

    def sector_erase(self, addr, *, timeout_s=0.5):
        command = self._command(0x20, addr)
        self.write_enable()
        self.spi.transfer(command)
        self.wait_ready(timeout_s=timeout_s)
