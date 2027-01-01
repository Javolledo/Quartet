"""W25Q-compatible SPI boot-flash target (modes 0 and 3, up to 1024-byte power-of-two RAM image)."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
IMAGE = 63                          # where the image starts in the page. What is before it are the variables of spi_flash.s
LOG_ENTRIES = 16
LOG_WORDS = 3 * LOG_ENTRIES         # after the image: heads of the addresses, offsets, and A0
OFFSET_BITS = 8                     # of an address without A0, at least: no received word may be shorter than a byte
# Places in the page that the host needs, with the names of spi_flash.s
STATUS, FIRST, MASK, LOG, READS, WRITES, BUSY_CLOCKS = 1, 10, 12, 13, 14, 15, 18
JEDEC_ID = (0xEF, 0x40, 0x17)
TAG_ARM, TAG_SPREAD = 1, 2


class SpiFlashError(Exception):
    pass


def _thread_id(threads):
    if isinstance(threads, (tuple, list)):
        if len(threads) != 1:
            raise ValueError("spi_flash uses 1 thread")
        return threads[0]
    return threads


def spread(byte):
    """The bits of a byte at the even places of a word, zeros between them."""
    return sum((byte >> i & 1) << 2 * i for i in range(8))


def pair(even, odd):
    """A word of the image: both bytes with their bits interleaved, the one of the even address first."""
    return spread(even) << 1 | spread(odd)


def unpair(word):
    return tuple(sum((word >> 2 * i + lane & 1) << i for i in range(8)) for lane in (1, 0))


def _pack_image(data, n_words):
    size = 2 * n_words
    if len(data) > size:
        raise ValueError(f"image is {len(data)} bytes, exceeds {size}-byte RAM capacity")
    full = bytes(data).ljust(size, b"\xFF")
    return [pair(*full[i:i + 2]) for i in range(0, size, 2)]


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

    img_base = isa.data_address(t, IMAGE)
    max_words = _max_pow2(isa.MEM_WORDS - img_base - LOG_WORDS)
    if image_words is None:
        image_words = max_words
    if image_words < 16 or image_words > max_words or (image_words & (image_words - 1)):
        raise ValueError(
            f"image_words must be a power of two in 16..{max_words} for thread {t}, got {image_words}"
        )
    # Reject if another thread already on board has its data page inside the image region
    img_end = img_base + image_words
    used_end = img_end + LOG_WORDS
    for (c, other_t) in getattr(board, "_threads", {}):
        if c == cluster and other_t != t:
            page_lo = isa.data_address(other_t, 0)
            page_hi = page_lo + isa.PAGE_WORDS
            if page_lo < used_end and page_hi > img_base:
                raise ValueError(
                    f"thread {other_t} page [0x{page_lo:03X}..0x{page_hi - 1:03X}] "
                    f"overlaps image [0x{img_base:03X}..0x{used_end - 1:03X}]"
                )
    if not 0 <= busy_clocks <= 32767:
        raise ValueError(f"busy_clocks must be 0..32767, got {busy_clocks}")

    bits = max(OFFSET_BITS, image_words.bit_length() - 1)

    def ctrl(size):
        return (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN
                | size - 1 << isa.CTRL_RXNB_SHIFT)

    def txc(tag):
        return 15 | tag << isa.TXC_TAG_SHIFT

    in_page = min(128, image_words) - 1
    names = {
        "HEAD": ctrl(23 - bits), "OFFSET": ctrl(bits), "OFFSET_A0": ctrl(bits + 1), "WIDE": ctrl(16),
        "ARM": txc(TAG_ARM), "OFF": txc(0), "SPREAD": txc(TAG_ARM | TAG_SPREAD),
        "FIRST": img_base, "LAST": img_end - 1, "BEFORE": img_base - 1, "MASK": image_words - 1, "LOG": img_end,
        "PAGE": image_words - 1 - in_page, "IN_PAGE": 2 * in_page + 1, "NOT_SECTOR0": 0xFFFF & -1 << 11 - bits,
        "BUSY_CLOCKS": busy_clocks, "ID1": spread(JEDEC_ID[1]), "ID2": spread(JEDEC_ID[2]), "ODD_LANE": 0x5555, "SIZE": image_words}
    places = {"HEAD": 2, "OFFSET": 3, "OFFSET_A0": 6, "ARM": 7, "OFF": 8, "SPREAD": 9, "FIRST": FIRST, "LAST": 11, "MASK": MASK,
              "LOG": LOG, "BUSY_CLOCKS": BUSY_CLOCKS, "ID1": 22, "ID2": 23, "ODD_LANE": 24, "BEFORE": 25, "NOT_SECTOR0": 26,
              "PAGE": 27, "IN_PAGE": 28, "WIDE": 29, "SIZE": 30}
    data = dict.fromkeys(range(IMAGE), 0) | {places[name]: value for name, value in names.items()}
    data[0x9F >> 2 & 0b110101] = spread(JEDEC_ID[0])

    fast = t == 0 and image_words >= 1 << OFFSET_BITS
    source = HERE / "spi_flash.s"
    text = source.read_text()
    if t == 0:                      # its page starts at address 0
        text = text.replace("own   r1, r1", ";")
    program = assemble(text, str(source), defines={"FAST": int(fast), **(defines or {})}, pins={"CS": p["cs"]})
    if t * isa.PAGE_WORDS + len(program.words) > isa.MEM_WORDS:
        raise ValueError(f"the program has {len(program.words)} words, and thread {t} has one page to the end of the memory")
    board.thread(t, program, data=data, group=group, cluster=cluster)
    board.memory(img_base, _pack_image(image, image_words) + [0] * LOG_WORDS, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "spi_flash.v", ctrl=ctrl(16), txc=txc(TAG_ARM),
                    div=1, mid=0, psel=psel)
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
        self._img_base = self.link.read_word(cluster, self._page + FIRST)
        self._img_words = self.link.read_word(cluster, self._page + MASK) + 1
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
            even, odd = unpair(word)
            b_even = (offset // 2 + i) * 2
            b_odd = b_even + 1
            if offset <= b_even < end_byte:
                even = data[b_even - offset]
            if offset <= b_odd < end_byte:
                odd = data[b_odd - offset]
            self.link.write(self.cluster, self._img_base + w_idx, pair(even, odd))

    def read_bytes(self, offset, length):
        """Read bytes back from the RAM image."""
        out = bytearray()
        w_start = offset // 2
        w_end = (offset + length + 1) // 2
        for w in range(w_start, w_end):
            word = self.link.read_word(self.cluster, self._img_base + (w % self._img_words))
            b0, b1 = unpair(word)
            if offset <= 2 * w < offset + length:
                out.append(b0)
            if offset <= 2 * w + 1 < offset + length:
                out.append(b1)
        return bytes(out)

    def set_busy_clocks(self, clocks):
        if not 0 <= clocks <= 32767:
            raise ValueError(f"busy_clocks must be 0..32767, got {clocks}")
        self.link.write(self.cluster, self._page + BUSY_CLOCKS, clocks)

    def read_log(self):
        """Return (total_read_count, list_of_recent_start_addresses). A read counts with its first byte."""
        count = self.link.read_word(self.cluster, self._page + READS)
        log = self.link.read(self.cluster, self.link.read_word(self.cluster, self._page + LOG), LOG_WORDS)
        rest_bits = max(OFFSET_BITS, self._img_words.bit_length() - 1) + 1
        heads, offsets, lasts = (log[i:i + LOG_ENTRIES] for i in range(0, LOG_WORDS, LOG_ENTRIES))
        recent = [heads[i % LOG_ENTRIES] << rest_bits | offsets[i % LOG_ENTRIES] << 1 | lasts[i % LOG_ENTRIES]
                  for i in range(max(0, count - LOG_ENTRIES + 1), count)]      # a read on its way may be writing the other one
        return count, recent

    def write_count(self):
        return self.link.read_word(self.cluster, self._page + WRITES)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        if (err & self._err_mask) or (err2 & self._err2_mask):
            raise SpiFlashError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")
