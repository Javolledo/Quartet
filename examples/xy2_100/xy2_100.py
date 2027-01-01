"""XY2-100 (Newson, rev. 0703) and XY2-100-E (Raylase SS-III), two axes: chip setup and host driver for both ends."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
CONTROLLER_PINS = {"clk": "uo0", "sync": "uo1", "x": "uo4", "y": "uo5", "x_status": "ui3", "y_status": "ui4"}
HEAD_PINS = {"clk": "ui5", "sync": "ui6", "x": "ui7", "y": "uio0", "x_status": "uio1", "y_status": "uio2"}

# Words of the two data pages, as in send.s and receive.s.
HEAD, TAIL = 0, 1
REPEAT, TXC_LONG, TXC_SHORT, CTRL_ON = 2, 3, 4, 5
LOST, BAD = 2, 3
FIRST, SLOT, SLOTS = 64, 3, 64
BURST = 16                          # frames in one read: their room is free again only after it
NO_PIN = 15
DIV_MIN, DIV_MAX = 3, 4095          # clocks of the chip in half a period of CLK
CENTRE = 0x8000


class Xy2Error(Exception):
    pass


class Bits(int):
    """The 20 bits of one axis as they travel, the first one on top. A plain int is a position of 16 bits."""


def _field(value, bits, name):
    if not isinstance(value, int) or not 0 <= value < 1 << bits:
        raise ValueError(f"{name} takes 0 to {(1 << bits) - 1}, not {value!r}")
    return value


def _parity(value):
    return value.bit_count() & 1


def position(value):
    """16 bits without sign, 0x8000 is the centre: 001, the position, even parity."""
    word = 1 << 16 | _field(value, 16, "position")
    return Bits(word << 1 | _parity(word))


def position18(value):
    """18 bits without sign, 0x20000 is the centre: 1, the position, odd parity (XY2-100-E)."""
    word = 1 << 18 | _field(value, 18, "position18")
    return Bits(word << 1 | _parity(word) ^ 1)


def command(code, parameter=0):
    """111, 8 bits of command, 8 of parameter, even parity (XY2-100-E)."""
    word = 7 << 16 | _field(code, 8, "command") << 8 | _field(parameter, 8, "parameter")
    return Bits(word << 1 | _parity(word))


def decode(bits):
    """(kind, value) of the 20 bits for the head: "position", "position18", "command" with (code, parameter), or "error"."""
    if bits >> 19:
        if _parity(bits):
            return "position18", bits >> 1 & 0x3FFFF
        if bits >> 17 == 7:
            return "command", (bits >> 9 & 0xFF, bits >> 1 & 0xFF)
    elif bits >> 17 == 1 and not _parity(bits):
        return "position", bits >> 1 & 0xFFFF
    return "error", int(bits)


# Status frames: the bits before the value, how many, its bits, the zeros after it.
STATUS = {"16": (0b01, 2, 16, 2), "old16": (0b11, 2, 16, 2), "18": (1, 1, 18, 1)}


def status(value, kind="16"):
    """Status of one axis: "16" is 01, 16 bits, 00. "old16" is 11, 16 bits, 00. "18" is 1, 18 bits, 0."""
    if kind not in STATUS:
        raise ValueError(f"kind is one of {sorted(STATUS)}, not {kind!r}")
    mark, _, size, zeros = STATUS[kind]
    return Bits((mark << size | _field(value, size, "status")) << zeros)


def decode_status(bits, kind="16"):
    """Value of a status, or None if the fixed bits are not those of its kind. "raw" gives the 20 bits."""
    if kind == "raw":
        return int(bits)
    value = bits >> STATUS[kind][3] & (1 << STATUS[kind][2]) - 1
    return value if status(value, kind) == bits else None


def _pack(x, y):
    """Three words of the ring: the bits of both axes in turn, X first."""
    both = 0
    for bit in reversed(range(20)):
        both = both << 2 | (x >> bit & 1) << 1 | y >> bit & 1
    return [both >> 24, both >> 8 & 0xFFFF, both & 0xFF]


def _unpack(words):
    both = words[0] << 24 | words[1] << 8 | words[2]
    x = y = 0
    for bit in reversed(range(20)):
        x, y = x << 1 | both >> 2 * bit + 1 & 1, y << 1 | both >> 2 * bit & 1
    return Bits(x), Bits(y)


def half_period(clk_hz, hz=60_000_000):
    """Clocks of the chip in half a period of CLK. The clock on the wire is never faster than clk_hz."""
    if not clk_hz > 0:
        raise ValueError(f"clk_hz has to be positive, not {clk_hz}")
    div = -int(-hz // (2 * clk_hz))
    if not DIV_MIN <= div <= DIV_MAX:
        raise ValueError(f"clk_hz {clk_hz} is out of {hz / 2 / DIV_MAX:.0f} to {hz / 2 / DIV_MIN:.0f} Hz")
    return div


def _pins(pins, defaults, inputs):
    unknown = set(pins or {}) - set(defaults)
    if unknown:
        raise ValueError(f"unknown pins {sorted(unknown)}: the names are {sorted(defaults)}")
    found = {**defaults, **(pins or {})}
    for name, pin in found.items():
        if pin not in (isa.READ_PINS[:13] if name in inputs else isa.DRIVE_PINS):
            raise ValueError(f"{name} cannot be {pin!r}")
    if len(set(found.values())) != len(found):
        raise ValueError(f"two signals share a pin: {found}")
    return found


def _threads(threads):
    if tuple(threads) not in ((0, 1), (1, 0), (2, 3), (3, 2)):
        raise ValueError(f"threads are two partners, (0, 1) or (2, 3), not {threads}")
    return tuple(threads)


def _add(board, threads, cluster, group, preload, repeat, ctrl, more, receive):
    send, listen = threads
    data = {HEAD: FIRST + SLOT, TAIL: FIRST, REPEAT: int(repeat), CTRL_ON: ctrl,
            TXC_LONG: 15 | more, TXC_SHORT: 7 | 1 << isa.TXC_TAG_SHIFT}
    data.update({FIRST + k: word for k, word in enumerate(_pack(*preload))})
    programs = {send: assemble((HERE / "send.s").read_text(), str(HERE / "send.s"),
                               defines=None if receive else {"PARTNER": 0})}
    board.thread(send, programs[send], data=data, group=group, cluster=cluster)
    if receive:
        programs[listen] = assemble((HERE / "receive.s").read_text(), str(HERE / "receive.s"))
        board.thread(listen, programs[listen], data={HEAD: FIRST, TAIL: FIRST, LOST: 0, BAD: 0},
                     group=group, cluster=cluster)
    return programs


def add_controller(board, *, cluster=0, threads=(0, 1), group=0, pins=None, clk_hz=2_000_000, hz=60_000_000,
                   repeat=False, first=(CENTRE, CENTRE), status=True):
    """The chip sends positions and commands, and reads the status. Returns {thread: program}.

    repeat   False: each frame goes out once. CLK rests low before the first one and high after it, SYNC high.
             True: CLK never stops. Without a new frame the last one goes out again, from the load on, starting with `first`
    status   False: the second thread and the two inputs stay free
    """
    threads = _threads(threads)
    pins = _pins(pins, CONTROLLER_PINS, ("x_status", "y_status"))
    unit, div = threads[0] // 2, half_period(clk_hz, hz)
    ctrl = isa.CTRL_TXEN | isa.CTRL_MSB | isa.CTRL_FABEN | isa.CTRL_TXSYNC | 15 << isa.CTRL_RXNB_SHIFT
    if status:
        ctrl |= isa.CTRL_RXEN
    programs = _add(board, threads, cluster, group, map(_bits, first), repeat, ctrl, isa.TXC_MORE, status)
    x, y = (isa.READ_PINS.index(pins[n]) if status else NO_PIN for n in ("x_status", "y_status"))
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "controller.v", ctrl=ctrl, div=div, mid=div - 2,
                    psel=x | y << 4 | NO_PIN << 8 | NO_PIN << 12)
    for line, name in enumerate(("clk", "sync", "x", "y")):
        board.pin(pins[name], group=group, cluster=cluster, line=(unit, line), enable="always", idle=int(name == "sync"))
    return programs


def add_head(board, *, cluster=0, threads=(2, 3), group=0, pins=None, first=(0, 0), kind="16"):
    """The chip is the scan head: it keeps what the controller sends, and sends `first` as its status until
    Head.set_status() changes it. Returns {thread: program}."""
    threads = _threads(threads)
    pins = _pins(pins, HEAD_PINS, ("clk", "sync", "x", "y"))
    unit = threads[0] // 2
    ctrl = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
    programs = _add(board, threads, cluster, group, [status(v, kind) for v in first], True, ctrl, 0, True)
    psel = sum(isa.READ_PINS.index(pins[n]) << 4 * k for k, n in enumerate(("clk", "sync", "x", "y")))
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "head.v", ctrl=ctrl, div=1, mid=0, psel=psel)
    for line, name in enumerate(("x_status", "y_status")):
        board.pin(pins[name], group=group, cluster=cluster, line=(unit, line), enable="always", idle=0)
    return programs


def _bits(value):
    return value if isinstance(value, Bits) else position(value)


class _End:
    """What both ends share: a ring to send and a ring to receive. patience: ms without any progress before a TimeoutError."""

    def __init__(self, link, *, threads, cluster=0, patience=20, hz=60_000_000):
        self.link, self.cluster = link, cluster
        self.threads = _threads(threads)
        self.out, self.into = (isa.data_address(t, 0) for t in self.threads)
        self.patience = max(2, patience * hz // 65_536_000 + 1)
        self.head = self._get(self.out + HEAD) & 0xFF

    def _get(self, address):
        return self.link.read_word(self.cluster, address)

    def _wait(self, ready, what):
        """Value of ready() as soon as it is true. TIMEH counts 65,536 clocks."""
        since = None
        while not (value := ready()):
            now = self._get(isa.sys_address("TIMEH"))
            since = now if since is None else since
            if (now - since) & 0xFFFF > self.patience:
                raise TimeoutError(what)
        return value

    def _free(self):
        """Slots free in the ring to send. One has the last frame and one is always empty."""
        tail = self._get(self.out + TAIL) & 0xFF
        return SLOTS - 1 - (self.head - tail) // SLOT % SLOTS

    def _send(self, frames):
        words = [_pack(x, y) for x, y in frames]
        while words:
            room = self._wait(self._free, "no frame goes out")
            at = (self.head - FIRST) // SLOT
            now = words[:min(room, SLOTS - at)]
            self.link.write(self.cluster, self.out + self.head, [w for frame in now for w in frame])
            self.head = FIRST + (at + len(now)) % SLOTS * SLOT
            self.link.write(self.cluster, self.out + HEAD, self.head)
            del words[:len(now)]

    def waiting(self):
        """Frames received that receive() has not read yet."""
        head, tail = self.link.read(self.cluster, self.into + HEAD, 2)
        return ((head & 0xFF) - (tail & 0xFF)) // SLOT % SLOTS

    def _receive(self, count):
        found = []
        count = self.waiting() if count is None else count
        while len(found) < count:
            ready = self._wait(self.waiting, f"{len(found)} of {count} frames came")
            tail = self._get(self.into + TAIL) & 0xFF
            now = min(ready, BURST, count - len(found), SLOTS - (tail - FIRST) // SLOT)
            words = self.link.read(self.cluster, self.into + tail, now * SLOT)
            found += [_unpack(words[k:k + SLOT]) for k in range(0, len(words), SLOT)]
            tail = FIRST + ((tail - FIRST) // SLOT + now) % SLOTS * SLOT
            self.link.write(self.cluster, self.into + TAIL, tail)
        return found

    def clear(self):
        """Forgets what was received."""
        self.link.write(self.cluster, self.into + TAIL, self._get(self.into + HEAD) & 0xFF)

    def counts(self):
        """(frames lost because nobody read them, frames that did not have 20 bits), since the load, 16 bits each."""
        return tuple(self.link.read(self.cluster, self.into + LOST, 2))

    def check_errors(self):
        """Xy2Error if the chip was late with a word. It clears nothing."""
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        mine = sum(0xF << 4 * t for t in self.threads)
        unit = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << self.threads[0] // 2
        if err & mine or err2 & unit:
            raise Xy2Error(f"ERR=0x{err:04x} ERR2=0x{err2:04x}")


class Controller(_End):
    def __init__(self, link, *, threads=(0, 1), **options):
        super().__init__(link, threads=threads, **options)

    def send(self, frames):
        """Sends frames in order, without a pause between them: [(x, y), ...]. An int is a position of 16 bits, 0 to 65535.
        position18() and command() make the others. Returns when the last one is in the ring."""
        self._send([(_bits(x), _bits(y)) for x, y in frames])

    def flush(self):
        """Waits until the last word of the last frame is in the line unit: 24 periods of CLK later it is out."""
        self._wait(lambda: self._free() == SLOTS - 2, "no frame goes out")

    def receive(self, count=None, kind="16"):
        """Status of the next frames sent, one for each, in order: [(x, y), ...], a number or None (see decode_status)."""
        return [(decode_status(x, kind), decode_status(y, kind)) for x, y in self._receive(count)]


class Head(_End):
    def __init__(self, link, *, threads=(2, 3), **options):
        super().__init__(link, threads=threads, **options)

    def receive(self, count=None):
        """Next frames from the controller: [(x, y), ...], each one (kind, value) as decode() says."""
        return [(decode(x), decode(y)) for x, y in self._receive(count)]

    def send_status(self, values, kind="16"):
        """Queues [(x, y), ...]: each one goes with one frame of the controller, and the last one stays."""
        self._send([(status(x, kind), status(y, kind)) for x, y in values])

    def set_status(self, x, y, kind="16"):
        self.send_status([(x, y)], kind)
