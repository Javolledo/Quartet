"""Full-duplex I2S target and controller (UM11732): chip setup and host driver."""
from fractions import Fraction
import math
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"sck": "ui3", "ws": "ui4", "sd_in": "ui5", "sd_out": "uio0"}
DEFAULT_CTRL_PINS = {"sck": "uio0", "ws": "uio1", "sd_out": "uio2", "sd_in": "ui3"}

# Words of the thread's data page, matching i2s.s and i2s_controller.s.
TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, RX_LOST, TX_UNDER, TXC_L, TXC_R, CTRL_ON, RX_DROP = range(10)
FRAC_NUM, FRAC_DEN, FRAC_ACC = 10, 11, 12
TX_RING, TX_SIZE, RX_RING, RX_SIZE = 64, 64, 128, 128
NO_PIN = 15
CTRL_DIV_MIN, CTRL_DIV_MAX = 5, 4095        # half-period DIV: full period 10..8191 clocks
CTRL_FRAC_MAX_HZ = 5_714_285                # 10.5 clocks/SCK max for fractional Bresenham loop
MAX_RATE_ERROR = 0.005


class I2sError(Exception):
    pass


def _check_format(bits, slot):
    if slot not in (16, 32):
        raise ValueError(f"slot must be 16 or 32, got {slot}")
    if bits not in (16, 24, 32) or bits > slot:
        raise ValueError(f"bits must be 16, 24 or 32 and <= slot ({slot}), got {bits}")


def _check_pins(pins, defaults, read_keys, drive_keys):
    if pins is not None:
        if not isinstance(pins, dict):
            raise ValueError(f"pins must be a dict with keys {sorted(defaults)}, got {type(pins).__name__}")
        extra = set(pins) - set(defaults)
        if extra:
            raise ValueError(f"unknown pin key(s) {sorted(extra)}; allowed keys: {sorted(defaults)}")
    p = {**defaults, **(pins or {})}
    for key in read_keys:
        if p[key] not in isa.READ_PINS:
            raise ValueError(f"pin {key!r}={p[key]!r} is not readable; allowed: {isa.READ_PINS}")
    for key in drive_keys:
        if p[key] not in isa.DRIVE_PINS:
            raise ValueError(f"pin {key!r}={p[key]!r} is not drivable; allowed: {isa.DRIVE_PINS}")
    if len(set(p.values())) != len(p):
        raise ValueError(f"pins must be distinct, got {p}")
    return p


def _check_place(threads, unit, cluster, group):
    both = (threads,) if isinstance(threads, int) else tuple(threads)
    if len(both) != 1 or both[0] not in range(isa.N_THREAD):
        raise ValueError(f"threads must be one thread in 0..{isa.N_THREAD - 1}, got {threads}")
    thread = both[0]
    u = thread // 2 if unit is None else unit
    if u not in range(isa.N_LU):
        raise ValueError(f"unit must be 0 or 1, got {u}")
    if cluster not in range(isa.MAX_CLUSTER):
        raise ValueError(f"cluster must be 0 or 1, got {cluster}")
    if group not in range(isa.N_GROUP):
        raise ValueError(f"group must be 0..{isa.N_GROUP - 1}, got {group}")
    return thread, u


def _sign_extend(value, bits):
    sign = 1 << (bits - 1)
    return (value & (sign - 1)) - (value & sign)


def pack_frames(frames, bits=24, slot=32):
    """Turn [(left, right), ...] samples into 16-bit words for the line unit."""
    _check_format(bits, slot)
    words = []
    for left, right in frames:
        for sample in (left, right):
            if slot == 16:
                words.append(sample & 0xFFFF)
            elif bits == 16:
                words.extend((sample & 0xFFFF, 0))
            elif bits == 24:
                s = sample & 0xFFFFFF
                words.extend(((s >> 8) & 0xFFFF, (s & 0xFF) << 8))
            else:
                s = sample & 0xFFFFFFFF
                words.extend(((s >> 16) & 0xFFFF, s & 0xFFFF))
    return words


def unpack_frames(words, bits=24, slot=32):
    """Turn 16-bit words from the line unit into signed [(left, right), ...] samples."""
    _check_format(bits, slot)
    step = 4 if slot == 32 else 2
    if len(words) % step:
        raise ValueError(f"expected a multiple of {step} words, got {len(words)}")
    frames = []
    for i in range(0, len(words), step):
        if slot == 16:
            ch = (_sign_extend(words[i], 16), _sign_extend(words[i + 1], 16))
        elif bits == 16:
            ch = (_sign_extend(words[i], 16), _sign_extend(words[i + 2], 16))
        elif bits == 24:
            left = (words[i] << 8) | (words[i + 1] >> 8)
            right = (words[i + 2] << 8) | (words[i + 3] >> 8)
            ch = (_sign_extend(left, 24), _sign_extend(right, 24))
        else:
            left = (words[i] << 16) | words[i + 1]
            right = (words[i + 2] << 16) | words[i + 3]
            ch = (_sign_extend(left, 32), _sign_extend(right, 32))
        frames.append(ch)
    return frames


def controller_divider(sck_hz, hz=60_000_000, *, fractional=True, allow_rate_error=False):
    """Return (div_half, odd, lo_code, frac_num, frac_den) for `sck_hz` at chip clock `hz`.

    With `fractional=True` (default), uses fractional-N half-period stretching to hit any
    rate from hz/8191 to 5.714 MHz (and exact 6.0 MHz) within < 100 ppm (0 ppm for 32,
    44.1 and 48 kHz). With `fractional=False`, uses a plain integer full-period divider
    and refuses rates missed by more than 0.5 % unless `allow_rate_error=True`.
    """
    if not isinstance(hz, (int, float)) or hz <= 0:
        raise ValueError(f"hz must be positive, got {hz}")
    low_hz, high_hz = hz / (2 * CTRL_DIV_MAX + 1), hz / (2 * CTRL_DIV_MIN)
    if not isinstance(sck_hz, (int, float)) or sck_hz <= 0:
        raise ValueError(f"sck_hz must be positive (allowed: {low_hz:.1f}..{high_hz:.0f} Hz), got {sck_hz}")
    if not low_hz <= sck_hz <= high_hz:
        raise ValueError(f"sck_hz {sck_hz} out of range {low_hz:.1f}..{high_hz:.0f} Hz at {hz} Hz")

    exact = Fraction(hz) / Fraction(sck_hz).limit_denominator(1_000_000)
    if not fractional or exact.denominator == 1:
        full = round(float(exact))
        real = hz / full
        err = real / sck_hz - 1.0
        if not allow_rate_error and abs(err) > MAX_RATE_ERROR:
            f_lo = max(2 * CTRL_DIV_MIN, math.floor(float(exact)))
            f_hi = min(2 * CTRL_DIV_MAX + 1, math.ceil(float(exact)))
            r_hi, r_lo = hz / f_lo, hz / f_hi
            raise ValueError(
                f"sck_hz {sck_hz:g} Hz is missed by {err * 100:+.2f} % (period={full} gives {real:.1f} Hz); "
                f"nearest rates are {r_lo:.1f} Hz and {r_hi:.1f} Hz; "
                f"pass allow_rate_error=True to accept it"
            )
        return full // 2, full & 1, 0, 0, 1

    if sck_hz > CTRL_FRAC_MAX_HZ:
        raise ValueError(
            f"fractional sck_hz {sck_hz:g} Hz exceeds {CTRL_FRAC_MAX_HZ} Hz limit; "
            f"use exact integer rate {high_hz:.0f} Hz or pass fractional=False, allow_rate_error=True"
        )
    base = int(exact)
    extra = 16 * (exact - base)
    if extra < 4:
        lo_code, lo_val, span = 0, 0, 4
    elif extra < 8:
        lo_code, lo_val, span = 1, 4, 4
    else:
        lo_code, lo_val, span = 2, 8, 8
    ratio = ((extra - lo_val) / span).limit_denominator(32767)
    return base // 2, base & 1, lo_code, ratio.numerator, ratio.denominator


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=None, bits=24, slot=32,
        tx_preload=None, defines=None):
    """Place a full-duplex I2S target on one thread and one line unit. Returns {thread: program}."""
    _check_format(bits, slot)
    thread, u = _check_place(threads, unit, cluster, group)
    p = _check_pins(pins, DEFAULT_PINS, ("sck", "ws", "sd_in"), ("sd_out",))
    sck, ws, sd_in = (isa.READ_PINS.index(p[name]) for name in ("sck", "ws", "sd_in"))

    frame_words = 4 if slot == 32 else 2
    ws_bit = 2 if slot == 32 else 1
    source = (HERE / "i2s.s").read_text()
    if u != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "i2s.s"),
                       defines={"FRAME_WORDS": frame_words, "WS_BIT": ws_bit,
                                "SLOT16": int(slot == 16), **(defines or {})},
                       pins={"WS": p["ws"]})

    ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN
            | (15 << isa.CTRL_RXNB_SHIFT))
    # tag[0]=0 (left), tag[1]=1 for 32-bit slots (0 for 16-bit slots).
    txc_l = 15 | isa.TXC_MORE | ((1 if slot == 32 else 0) << (isa.TXC_TAG_SHIFT + 1))

    data = {k: 0 for k in (TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, RX_LOST, TX_UNDER, RX_DROP)}
    data[TXC_L], data[TXC_R], data[CTRL_ON] = txc_l, txc_l | (1 << isa.TXC_TAG_SHIFT), ctrl
    if tx_preload:
        words = pack_frames(tx_preload, bits, slot)
        if len(words) > TX_SIZE:
            raise ValueError(f"tx_preload holds at most {TX_SIZE // frame_words} frames")
        for i, word in enumerate(words):
            data[TX_RING + i] = word
        data[TX_HEAD] = len(words)

    psel = sck | (ws << 4) | (sd_in << 8) | (NO_PIN << 12)
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "i2s.v",
                    ctrl=ctrl, txc=txc_l, div=1, mid=0, psel=psel)
    board.pin(p["sd_out"], group=group, cluster=cluster, line=(u, 0), enable="always", idle=0)
    return {thread: program}


def add_controller(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=None, bits=24, slot=32,
                   sck_hz=3_072_000, hz=60_000_000, fractional=True, allow_rate_error=False,
                   tx_preload=None, defines=None):
    """Place a full-duplex I2S controller (master) on one thread and one line unit. Returns {thread: program}."""
    _check_format(bits, slot)
    thread, u = _check_place(threads, unit, cluster, group)
    div, odd, lo_code, frac_num, frac_den = controller_divider(
        sck_hz, hz, fractional=fractional, allow_rate_error=allow_rate_error
    )
    p = _check_pins(pins, DEFAULT_CTRL_PINS, ("sd_in",), ("sck", "ws", "sd_out"))
    sd_in = isa.READ_PINS.index(p["sd_in"])

    frame_words = 4 if slot == 32 else 2
    ws_bit = 2 if slot == 32 else 1
    source = (HERE / "i2s_controller.s").read_text()
    if u != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "i2s_controller.s"),
                       defines={"FRAME_WORDS": frame_words, "WS_BIT": ws_bit, **(defines or {})})

    ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN
            | isa.CTRL_TXSYNC | (15 << isa.CTRL_RXNB_SHIFT))
    tag_l = (odd << 1) | (lo_code << 2)
    txc_l = 15 | isa.TXC_MORE | (tag_l << isa.TXC_TAG_SHIFT)
    data = {k: 0 for k in (TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, RX_LOST, TX_UNDER, RX_DROP, FRAC_ACC)}
    data[TXC_L], data[TXC_R], data[CTRL_ON] = txc_l, txc_l | (1 << isa.TXC_TAG_SHIFT), ctrl
    data[FRAC_NUM], data[FRAC_DEN] = frac_num, frac_den
    if tx_preload:
        words = pack_frames(tx_preload, bits, slot)
        if len(words) > TX_SIZE:
            raise ValueError(f"tx_preload holds at most {TX_SIZE // frame_words} frames")
        for i, word in enumerate(words):
            data[TX_RING + i] = word
        data[TX_HEAD] = len(words)

    psel = sd_in | (NO_PIN << 4) | (NO_PIN << 8) | (NO_PIN << 12)
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(u, group=group, cluster=cluster, fabric=HERE / "i2s_controller.v",
                    ctrl=ctrl, txc=txc_l, div=div, mid=0, psel=psel)
    board.pin(p["sck"], group=group, cluster=cluster, line=(u, 0), enable="always", idle=0)
    board.pin(p["ws"], group=group, cluster=cluster, line=(u, 1), enable="always", idle=1)
    board.pin(p["sd_out"], group=group, cluster=cluster, line=(u, 2), enable="always", idle=0)
    return {thread: program}


class I2sTarget:
    """Host side for the full-duplex I2S target."""

    def __init__(self, link, *, thread=0, unit=None, cluster=0, bits=24, slot=32, patience=1000):
        _check_format(bits, slot)
        thread, u = _check_place(thread, unit, cluster, 0)
        self.link, self.cluster, self.patience = link, cluster, patience
        self.thread, self.unit = thread, u
        self.bits, self.slot = bits, slot
        self.frame_words = 4 if slot == 32 else 2
        self.page = isa.data_address(thread, 0)
        self.head = self._get(TX_HEAD)
        self.tail = self._get(RX_TAIL)

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def _waited(self, since):
        now = self.link.read_word(self.cluster, isa.sys_address("TIMEH"))
        if since is None:
            return now
        if (now - since) & 0xFFFF > self.patience:
            raise TimeoutError("I2S target does not advance: is SCK running?")
        return since

    def tx_free(self):
        """Free stereo frames in the transmit ring."""
        used = (self.head - self._get(TX_TAIL)) & 0xFFFF
        return max(0, TX_SIZE - used) // self.frame_words

    def send(self, frames):
        """Push stereo (left, right) frames into the transmit ring."""
        words = pack_frames(frames, self.bits, self.slot)
        fw = self.frame_words
        since = None
        while words:
            room_words = ((TX_SIZE - ((self.head - self._get(TX_TAIL)) & 0xFFFF)) // fw) * fw
            if room_words < fw:
                since = self._waited(since)
                continue
            since = None
            chunk = min(room_words, len(words))
            at = self.head % TX_SIZE
            first = min(chunk, TX_SIZE - at)
            self.link.write(self.cluster, self.page + TX_RING + at, words[:first])
            if chunk > first:
                self.link.write(self.cluster, self.page + TX_RING, words[first:chunk])
            del words[:chunk]
            self.head = (self.head + chunk) & 0xFFFF
            self._put(TX_HEAD, self.head)

    def rx_waiting(self):
        """Complete stereo frames waiting in the receive ring."""
        return ((self._get(RX_HEAD) - self.tail) & 0xFFFF) // self.frame_words

    def receive(self, count=None):
        """Read stereo (left, right) frames from the receive ring."""
        if count is None:
            count = self.rx_waiting()
        need_words = count * self.frame_words
        words = []
        since = None
        while len(words) < need_words:
            avail = (self._get(RX_HEAD) - self.tail) & 0xFFFF
            ready = min(avail, need_words - len(words))
            ready = (ready // self.frame_words) * self.frame_words
            if not ready:
                since = self._waited(since)
                continue
            since = None
            at = self.tail % RX_SIZE
            first = min(ready, RX_SIZE - at)
            words.extend(self.link.read(self.cluster, self.page + RX_RING + at, first))
            if ready > first:
                words.extend(self.link.read(self.cluster, self.page + RX_RING, ready - first))
            self.tail = (self.tail + ready) & 0xFFFF
            self._put(RX_TAIL, self.tail)
        return unpack_frames(words, self.bits, self.slot)

    def stats(self):
        """(rx_lost_frames, tx_underrun_frames) since load."""
        return self._get(RX_LOST), self._get(TX_UNDER)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        mine = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.unit
        if (err >> (4 * self.thread)) & 0xF or err2 & mine:
            raise I2sError(f"hardware error ERR=0x{err:04x} ERR2=0x{err2:04x}")


I2sController = I2sTarget
