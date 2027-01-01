"""W25Q-compatible SPI boot-flash target (modes 0 and 3, up to 1024-byte power-of-two RAM image)."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
CTRL_WORDS = 32
MAX_IMAGE_WORDS = 512  # largest power of two in 1024-word cluster SRAM = 1024 bytes


class SpiFlashError(Exception):
    pass


def _thread_id(threads):
    if isinstance(threads, (tuple, list)):
        if len(threads) != 1:
            raise ValueError("spi_flash uses 1 thread")
        return threads[0]
    return threads


def _pack_image(data, n_words):
    max_bytes = n_words * 2
    if len(data) > max_bytes:
        raise ValueError(f"image is {len(data)} bytes, exceeds {max_bytes}-byte RAM capacity")
    buf = bytearray([0xFF]) * max_bytes
    buf[:len(data)] = data
    return [(buf[2 * i] << 8) | buf[2 * i + 1] for i in range(n_words)]


def _max_pow2(n):
    p = 1
    while (p << 1) <= n:
        p <<= 1
    return p


def add(board, *, cluster=0, threads=0, unit=None, group=0, pins=None,
        mode=0, image=b"", image_words=None, busy_clocks=1200, defines=None):
    """Add an SPI boot-flash target to board. Returns the assembled program."""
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

    img_base = isa.data_address(t, CTRL_WORDS)
    max_words = _max_pow2(isa.MEM_WORDS - img_base)
    if image_words is None:
        image_words = max_words
    if image_words < 16 or image_words > max_words or (image_words & (image_words - 1)):
        raise ValueError(
            f"image_words must be a power of two in 16..{max_words} for thread {t}, got {image_words}"
        )
    # Reject if another thread already on board has its data page inside the image region
    img_end = img_base + image_words
    for (c, other_t) in getattr(board, "_threads", {}):
        if c == cluster and other_t != t:
            page_lo = isa.data_address(other_t, 0)
            page_hi = page_lo + isa.PAGE_WORDS
            if page_lo < img_end and page_hi > img_base:
                raise ValueError(
                    f"thread {other_t} page [0x{page_lo:03X}..0x{page_hi - 1:03X}] "
                    f"overlaps image [0x{img_base:03X}..0x{img_end - 1:03X}]"
                )
    if not 0 <= busy_clocks <= 32767:
        raise ValueError(f"busy_clocks must be 0..32767, got {busy_clocks}")

    txc_8 = 7 | (mode << isa.TXC_TAG_SHIFT)
    txc_16 = 15 | (mode << isa.TXC_TAG_SHIFT)
    txc_8_arm = 7 | ((mode | 4) << isa.TXC_TAG_SHIFT)
    txc_16_arm = 15 | ((mode | 4) << isa.TXC_TAG_SHIFT)
    ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN
            | isa.CTRL_FABEN | (7 << isa.CTRL_RXNB_SHIFT))

    ctrl_data = {i: 0 for i in range(CTRL_WORDS)}
    ctrl_data[1] = busy_clocks
    ctrl_data[2] = img_base
    ctrl_data[3] = image_words
    ctrl_data[4] = img_end
    ctrl_data[5] = txc_8
    ctrl_data[6] = txc_16
    ctrl_data[7] = txc_8_arm
    ctrl_data[8] = txc_16_arm
    ctrl_data[12] = 0x4017
    ctrl_data[13] = image_words - 1
    ctrl_data[14] = 0xFFFF
    ctrl_data[15] = 0xFF00

    program = assemble_file(HERE / "spi_flash.s", defines=defines, pins={"SCK": p["sck"], "MOSI": p["mosi"]})
    board.thread(t, program, data=ctrl_data, group=group, cluster=cluster)
    board.memory(img_base, _pack_image(image, image_words), group=group, cluster=cluster)
    board.line_unit(
        u, group=group, cluster=cluster, fabric=HERE / "spi_flash.v",
        ctrl=ctrl, txc=txc_8_arm, div=1, mid=0, psel=psel,
    )
    board.pin(p["miso"], group=group, cluster=cluster, line=(u, 0), enable="neighbour", idle="z")
    return program


class SpiFlash:
    """Host-side image loader, live patcher, and read-address monitor over quartet.link.Link."""

    def __init__(self, link, *, cluster=0, thread=0, unit=None):
        self.link = link
        self.cluster = cluster
        self.thread = thread
        self.unit = thread // 2 if unit is None else unit
        self._page = isa.data_address(thread, 0)
        self._img_base = self.link.read_word(cluster, self._page + 2)
        self._img_words = self.link.read_word(cluster, self._page + 3)
        self.size_bytes = self._img_words * 2
        self._err_mask = 0xF << (4 * thread)
        self._err2_mask = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit

    def load_image(self, data):
        """Replace the entire RAM image (padded with 0xFF)."""
        words = _pack_image(data, self._img_words)
        for i in range(0, len(words), 128):
            self.link.write(self.cluster, self._img_base + i, words[i:i + 128])

    def write_bytes(self, offset, data):
        """Patch bytes at offset (safe to call while the controller is reading)."""
        data = bytes(data)
        if not data:
            return
        start_w = (offset // 2) % self._img_words
        end_byte = offset + len(data)
        n_words = ((end_byte + 1) // 2) - (offset // 2)
        # Read-modify-write only the touched words
        for i in range(n_words):
            w_idx = (start_w + i) % self._img_words
            word = self.link.read_word(self.cluster, self._img_base + w_idx)
            hi, lo = word >> 8, word & 0xFF
            b_even = (offset // 2 + i) * 2
            b_odd = b_even + 1
            if offset <= b_even < end_byte:
                hi = data[b_even - offset]
            if offset <= b_odd < end_byte:
                lo = data[b_odd - offset]
            self.link.write(self.cluster, self._img_base + w_idx, (hi << 8) | lo)

    def read_bytes(self, offset, length):
        """Read bytes back from the RAM image."""
        out = bytearray()
        w_start = offset // 2
        w_end = (offset + length + 1) // 2
        for w in range(w_start, w_end):
            word = self.link.read_word(self.cluster, self._img_base + (w % self._img_words))
            b0, b1 = word >> 8, word & 0xFF
            if offset <= 2 * w < offset + length:
                out.append(b0)
            if offset <= 2 * w + 1 < offset + length:
                out.append(b1)
        return bytes(out)

    def set_busy_clocks(self, clocks):
        if not 0 <= clocks <= 32767:
            raise ValueError(f"busy_clocks must be 0..32767, got {clocks}")
        self.link.write(self.cluster, self._page + 1, clocks)

    def read_log(self):
        """Return (total_read_count, list_of_recent_start_addresses)."""
        log_idx = self.link.read_word(self.cluster, self._page + 11)
        ring = self.link.read(self.cluster, self._page + 16, 16)
        n = min(log_idx, 16)
        start = (log_idx - n) & 15
        recent = [ring[(start + i) & 15] for i in range(n)]
        return log_idx, recent

    def write_count(self):
        return self.link.read_word(self.cluster, self._page + 10)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            raise SpiFlashError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
