"""cJTAG (IEEE 1149.7, class T4, OScan1): the chip as the controller, or as a device with the TAP of ../jtag_target."""
import importlib.util
from pathlib import Path

from quartet import isa
from quartet.asm import assemble, assemble_file

HERE = Path(__file__).resolve().parent


def _example(name):
    spec = importlib.util.spec_from_file_location(name, HERE.parent / name / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


jtag_target = _example("jtag_target")
JtagTargetError, Mailbox, Register, Tap, Update = (
    getattr(jtag_target, name) for name in ("JtagTargetError", "Mailbox", "Register", "Tap", "Update"))

OAC, EC, CP = 0b1100, 0b1000, 0b0000        # activation of OScan1. Bit 0 goes first
RESET_EDGES, SELECT_EDGES = 10, 6           # of TMSC while TCKC is high

# -- Controller -------------------------------------------------------------------------------------------------------
DEFAULT_PINS = {"tckc": "uio0", "tmsc": "uio1"}
BUF_OFF = 4
MAX_PAIRS = (isa.PAGE_WORDS - BUF_OFF) // 2
CTRL = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN   # LSB first
TDI, PLAIN, TMS, ESCAPE = range(4)                      # tag[1:0], see cjtag.v
EXIT, LATE = 4, 8                                       # tag[2]: TMS of a word of TDI. tag[3]
FLAG_SET_DIV, FLAG_INSIDE = 1, 2
MIN_DIV, MAX_DIV = 4, 4096
MIN_LOW, MIN_HIGH = 2, 2                                # clocks. TMSC has one clock less than TCKC low before the edge
LATE_LOW = 4                                            # from here on the chip can wait longer before it drives again


class CjtagError(Exception):
    pass


def _rate(div, mid):
    if not MIN_DIV <= div <= MAX_DIV:
        raise ValueError(f"div must be {MIN_DIV}..{MAX_DIV}, got {div}")
    mid = div // 2 if mid is None else mid
    if not MIN_LOW <= mid <= div - MIN_HIGH:
        raise ValueError(f"mid must be {MIN_LOW}..{div - MIN_HIGH} with div={div}, got {mid}")
    return div & 0xFFF, mid


def add(board, *, cluster=0, thread=0, group=0, pins=None, div=12, mid=None, defines=None):
    """Puts a controller on the board. div: clocks of the chip in one of TCKC. mid: how many of them TCKC is low."""
    unit, p = thread // 2, {**DEFAULT_PINS, **(pins or {})}
    div_word, mid = _rate(div, mid)
    program = assemble_file(HERE / "cjtag.s", defines=defines)
    board.thread(thread, program, data={0: 0, 1: 0}, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "cjtag.v", ctrl=CTRL,
                    txc=PLAIN << isa.TXC_TAG_SHIFT, div=div_word, mid=mid, psel=0xFFF0 | isa.READ_PINS.index(p["tmsc"]))
    board.pin(p["tckc"], group=group, cluster=cluster, line=(unit, 2), enable="always", idle=0)
    board.pin(p["tmsc"], group=group, cluster=cluster, line=(unit, 0), enable="neighbour", idle="z")
    return program


class Cjtag:
    """The controller, from the host. div and mid: those of add(), or what rate() sets."""

    def __init__(self, link, *, cluster=0, thread=0, div=12, mid=None):
        self.link, self.cluster, self.thread = link, cluster, thread
        self._page, self._mail = isa.data_address(thread, 0), 1 << 2 * thread
        self._err = 0xF << 4 * thread
        self._err2 = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << thread // 2
        self._new_rate = False
        self.div, self.mid = _rate(div, mid)

    def rate(self, div, mid=None):
        """From the next call on."""
        self.div, self.mid = _rate(div, mid)
        self._new_rate = True

    def _wait(self, clocks):
        """Until the thread has no list. It may take the double of clocks, and 4 units of TIMEH (4.4 ms) more."""
        if not self.link.read_word(self.cluster, self._page):
            return
        timeh = isa.sys_address("TIMEH")
        since = self.link.read_word(self.cluster, timeh)
        while True:
            waited = (self.link.read_word(self.cluster, timeh) - since) & 0xFFFF
            if not self.link.read_word(self.cluster, self._page):
                return
            if waited > 2 * clocks // 65536 + 4:
                raise CjtagError("the thread does not answer: is it running (RUN), and is its line unit on (CTRL)?")

    def _run(self, words, scan=True):
        """words: [(tag, bits, value)]. Returns what each one brought. scan: it starts from Run-Test/Idle."""
        mail, errors = isa.sys_address("MAIL"), isa.sys_address("ERR")
        late = LATE if self.mid >= LATE_LOW else 0
        pairs = [(bits - 1 | (tag | late) << isa.TXC_TAG_SHIFT, value) for tag, bits, value in words]
        # A call that was interrupted may have left a list. It ends first. Without one the thread ignores the mail.
        self.link.write(self.cluster, mail, self._mail)
        self._wait(MAX_PAIRS * 48 * MAX_DIV)
        if scan and self.link.read_word(self.cluster, self._page + 1) & FLAG_INSIDE:
            raise CjtagError("the last scan was cut and the TAP is not in Run-Test/Idle: call reset() or activate()")
        out = []
        for i in range(0, len(pairs), MAX_PAIRS):
            chunk = pairs[i:i + MAX_PAIRS]
            flags = FLAG_SET_DIV if self._new_rate else 0
            if i + MAX_PAIRS < len(pairs):
                flags |= FLAG_INSIDE
            page = [len(chunk), flags, self.div, self.mid]
            for pair in chunk:
                page.extend(pair)
            self.link.write(self.cluster, errors, [self._err, self._err2])
            self.link.write(self.cluster, self._page, page)
            self.link.write(self.cluster, mail, self._mail)
            self._new_rate = False
            self._wait(len(chunk) * 48 * (self.div or 4096))
            err, err2 = self.link.read(self.cluster, errors, 2)
            if err & self._err or err2 & self._err2:
                raise CjtagError(f"ERR=0x{err:04x} ERR2=0x{err2:04x}")
            page = self.link.read(self.cluster, self._page, len(page))
            if page[1] != flags:
                raise CjtagError("the thread was stopped in the middle: call activate()")
            out += page[BUF_OFF + 1::2]
        return out

    @staticmethod
    def _escape(edges):
        """Words for an escape: TMSC goes low in a plain clock, and then it has so many edges while TCKC is high."""
        if edges not in range(2, 15, 2):
            raise ValueError(f"edges must be even, 2 to 14, got {edges}")
        return [(PLAIN, 1, 0), (ESCAPE, edges + 1, 0xAAAA & (1 << edges + 1) - 1)]

    def activate(self, *, reset=True, code=OAC | EC << 4 | CP << 8):
        """Escape of reset, TMS = 1 for 24 plain clocks, selection, the code, and then reset() in packets."""
        words = self._escape(RESET_EDGES) + [(PLAIN, 16, 0xFFFF), (PLAIN, 8, 0xFF)] if reset else []
        self._run(words + self._escape(SELECT_EDGES) + [(PLAIN, 12, code)] + [(TMS, 7, 0b0111111)], scan=False)

    def offline(self):
        """Escape of reset: the device leaves the two wires."""
        self._run(self._escape(RESET_EDGES), scan=False)

    def tms(self, bits, count):
        """count packets (1 to 16) with these levels of TMS, bit 0 first. The TAP has to end in Run-Test/Idle."""
        if not 1 <= count <= 16:
            raise ValueError(f"count must be 1..16, got {count}")
        self._run([(TMS, count, bits & 0xFFFF)], scan=False)

    def reset(self):
        """Six packets with TMS = 1, and one with 0: Run-Test/Idle."""
        self.tms(0b0111111, 7)

    def scan(self, value, width, *, ir=False):
        """Idle to Idle, 1 bit or more, bit 0 first. Returns the bits of TDO."""
        if width < 1:
            raise ValueError(f"width must be 1 or more, got {width}")
        words = [(TMS, 4, 0b0011) if ir else (TMS, 3, 0b001)]
        sizes = [16] * ((width - 1) // 16) + [(width - 1) % 16] * bool((width - 1) % 16)
        at = 0
        for size in sizes:
            words.append((TDI, size, value >> at & (1 << size) - 1))
            at += size
        words += [(TDI | EXIT, 1, value >> width - 1 & 1), (TMS, 2, 0b01)]
        got, out, at = self._run(words), 0, 0
        for size, word in zip(sizes + [1], got[1:]):
            out |= word << at
            at += size
        return out

    def scan_ir(self, value, width):
        out = self.scan(value, width, ir=True)
        if width > 1 and out & 3 != 1:
            raise CjtagError(f"Capture-IR gave 0b{out & 3:02b} and not 01: no device, or not in OScan1")
        return out

    def scan_dr(self, value, width):
        return self.scan(value, width)

    def exchange(self, data):
        """One DR scan with these bytes, the first one first and its bit 0 first. Returns as many bytes of TDO."""
        data = bytes(data)
        return self.scan_dr(int.from_bytes(data, "little"), 8 * len(data)).to_bytes(len(data), "little")

    def read_idcode(self):
        """Resets the TAP and reads 32 bits."""
        self.reset()
        code = self.scan_dr(0, 32)
        if code in (0, 0xFFFFFFFF) or not code & 1:
            raise CjtagError(f"0x{code:08X} is not an IDCODE")
        return code


# -- Device -----------------------------------------------------------------------------------------------------------
TARGET_PINS = {"tckc": "ui3", "tmsc": "uio0"}
FRONT_CTRL = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_ALIGN | 11 << isa.CTRL_RXNB_SHIFT    # the thread turns it on
LINE2, LINE3, NOTHING = 13, 14, 15                      # PSEL: the lines of the other unit
ONLINE, REFUSED = 0, 1                                  # words of the page of front.s


def add_target(board, tap, *, cluster=0, group=0, pins=None, defines=None, tap_defines=None):
    """Puts a device on the board: thread 0 with line unit 0 has the wires, thread 2 with unit 1 the TAP. A long register
    or a mailbox takes 128 words of the page of thread 3. Returns {thread: program}."""
    jt, p = jtag_target, {**TARGET_PINS, **(pins or {})}
    thread, partner = 2, 3
    base, far = isa.data_address(thread), isa.data_address(partner)
    parts = ["jtag_target.s"] + ["mailbox.s"] * (tap.mailbox is not None) + ["long.s"] * (tap.long is not None)
    poly = jt._top(1 << (tap.ir_width - 1), 32)
    first = tap.rows["BYPASS" if tap.idcode is None else "IDCODE"]
    program = assemble("".join((jt.HERE / part).read_text() for part in parts), "+".join(parts), defines={
        "PARTNER": partner, "ID_ROW": jt.ROW * first, "LONG_IR": int(tap.ir_width > 16), "IR_POLY": poly[0] or poly[1],
        **(tap_defines or {})})

    def address(label):
        return isa.PAGE_WORDS * thread + program.names[label]["value"]

    board.thread(thread, program, data=dict(enumerate(jt._table(tap, base, far, address))), group=group, cluster=cluster)
    if tap.long or tap.mailbox:
        words = [0] * 128
        if tap.long:
            register = tap.registers[tap.long]
            words[jt.BUFFERS:jt.BUFFERS + 2] = jt._split(register.value, register.width)[1]
        board.memory(far, words, group=group, cluster=cluster)
    front = assemble_file(HERE / "front.s", defines={"SEEN": base + jt.TRST, **(defines or {})})
    board.thread(0, front, data={ONLINE: 0, REFUSED: 0}, group=group, cluster=cluster)
    board.line_unit(0, group=group, cluster=cluster, fabric=HERE / "front.v", ctrl=FRONT_CTRL, div=1, mid=0,
                    psel=isa.READ_PINS.index(p["tckc"]) | isa.READ_PINS.index(p["tmsc"]) << 4 | LINE2 << 8 | NOTHING << 12)
    board.line_unit(1, group=group, cluster=cluster, fabric=HERE / "tap.v", ctrl=jt.CTRL, txc=jt.TXC, div=1, mid=0,
                    psel=LINE2 | LINE3 << 4 | LINE3 << 8 | NOTHING << 12)
    board.pin(p["tmsc"], group=group, cluster=cluster, line=(0, 0), enable="neighbour", idle="z")
    return {0: front, thread: program}


class CjtagTarget(jtag_target.JtagTarget):
    """The registers of the device, from the host: write, read, send, receive and check_errors of JtagTarget."""

    def __init__(self, link, tap, *, cluster=0):
        super().__init__(link, tap, cluster=cluster, thread=2)

    def activations(self):
        """(with the right code, refused) since the start."""
        return tuple(self.link.read(self.cluster, isa.data_address(0, ONLINE), 2))
