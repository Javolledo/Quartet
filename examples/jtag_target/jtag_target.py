"""JTAG target (IEEE 1149.1): a TAP with the registers that you choose, and the host sees and sets them."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble, assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"tck": "ui3", "tdi": "ui4", "tms": "ui5", "tdo": "uio0"}
ROWS, ROW = 16, 16                  # the page of the thread: a table, see jtag_target.s
SEEDH, SEEDL, POLYH, POLYL, CODE, CODEL, OTHER, KIND, AFTER = range(9)
NEWH, NEWPTR, REQUEST, BYPASS, LATE, PTR, LIVE, SHOWN, TRST, MUTE, HEAR = 12, 14, 15, 28, 29, 30, 31, 44, 45, 46, 47
IN_HEAD, IN_TAIL, OUT_HEAD, OUT_TAIL = range(60, 64)
VARIABLES = (*range(12, 16), *range(28, 32), *range(44, 48), *range(60, 64))
LONG_VALUE, BUFFERS, RINGS = 8, 16, 64          # the page of the partner, from word 0
RING = 32
MAILBOX_WIDTH = 18
CTRL = isa.CTRL_TXEN | isa.CTRL_ALIGN | isa.CTRL_FABEN
LISTEN = CTRL | isa.CTRL_RXEN | 15 << isa.CTRL_RXNB_SHIFT
TXC = 15                                        # 16 bits
PATIENCE = 20_000                               # looks at the chip before a call gives up,
READINGS = 200                                  # and readings of a value that changes


Update = namedtuple("Update", "number value")   # the number goes up with each Update of any register. 0: none yet


class JtagTargetError(Exception):
    pass


class Register:
    """A data register of the user, 1 to 64 bits. Capture gives the value of the host, and the host reads what Update brings.

    keep: Capture also gives what the last Update brought, as a register that the controller writes and reads back."""

    def __init__(self, code, width, value=0, keep=False):
        self.code, self.width, self.value, self.keep = code, width, value, keep


class Mailbox:
    """A data register of 18 bits with two rings of 32 words behind it."""
    width, value, keep = MAILBOX_WIDTH, 0, False

    def __init__(self, code):
        self.code = code


class Tap:
    """ir_width 2 to 32 bits. idcode None: the TAP has no IDCODE, and BYPASS is what a reset selects."""

    def __init__(self, ir_width=4, idcode=0x1000_0001, idcode_code=1, registers=None):
        self.ir_width, self.idcode, self.registers = ir_width, idcode, dict(registers or {})
        if not 2 <= ir_width <= 32:
            raise ValueError(f"ir_width must be 2 to 32, got {ir_width}")
        ones = (1 << ir_width) - 1
        codes = {"BYPASS": ones}
        if idcode is not None:
            if not 0 <= idcode < 1 << 32 or not idcode & 1:
                raise ValueError("bit 0 of a 32-bit IDCODE is 1")
            codes["IDCODE"] = idcode_code
        for name, register in self.registers.items():
            if name in ("BYPASS", "IDCODE"):
                raise ValueError(f"{name} is not a name for a register of the user")
            if not 1 <= register.width <= 64:
                raise ValueError(f"{name}: a register has 1 to 64 bits, not {register.width}")
            if not 0 <= register.value < 1 << register.width:
                raise ValueError(f"{name}: the value has more than {register.width} bits")
            if register.keep and register.width > 32:
                raise ValueError(f"{name}: keep is for registers of up to 32 bits")
            codes[name] = register.code
        for name, code in codes.items():
            if not 0 <= code <= ones:
                raise ValueError(f"{name}: the instruction 0x{code:x} has more than {ir_width} bits")
        if len(set(codes.values())) != len(codes):
            raise ValueError("two registers have the same instruction (all ones is BYPASS)")
        self.long = self._only("more than 32 bits", lambda r: r.width > 32)
        self.mailbox = self._only("a mailbox", lambda r: isinstance(r, Mailbox))
        self.codes, (self.rows, self.others) = codes, self._rows(codes)

    def _only(self, what, test):
        names = [name for name, register in self.registers.items() if test(register)]
        if len(names) > 1:
            raise ValueError(f"only one register can have {what}: {', '.join(names)}")
        return names[0] if names else None

    def _rows(self, codes):
        """{name: row}, and {name: the other one with the same low four bits}, which are the row, mirrored. That one goes
        to a free row."""
        groups = {}
        for name, code in codes.items():
            groups.setdefault(mirror(code & 15, 4), []).append(name)
        if len(codes) > ROWS:
            raise ValueError(f"{len(codes)} instructions, and there is room for {ROWS}, with BYPASS and IDCODE")
        most = 1 if self.ir_width > 16 else 2
        rows, others = {}, {}
        for row, names in groups.items():
            if len(names) > most:
                raise ValueError(f"{', '.join(names)}: at most {most} instruction(s) with the same low four bits")
            # BYPASS last: who asks for it has no hurry
            names.sort(key=lambda name: name == "BYPASS")
            rows[names[0]] = row
            if len(names) > 1:
                others[names[0]] = names[1]
        free = [row for row in range(ROWS) if row not in groups]
        rows.update({name: free.pop() for name in others.values()})
        return rows, others


def mirror(value, width):
    """The bits in the opposite order. The CRC register has the first bit on top."""
    return int(f"{value:0{width}b}"[::-1], 2)


def _top(value, width):
    """Two words, high and low, with bit 0 of the value in bit 31."""
    word = mirror(value & ((1 << min(width, 32)) - 1), 32)
    return word >> 16, word & 0xFFFF


def _split(value, width):
    """A value as the chip keeps it: the two words of the CRC register, and the last 32 bits of a long register."""
    if width <= 32:
        return _top(value, width), (0, 0)
    rest = value >> (width - 32)
    return _top(value & ((1 << (width - 32)) - 1), width - 32), (rest & 0xFFFF, rest >> 16)


def _table(tap, base, partner, address):
    """The 256 words of the page of the thread. address: that of a label of the program."""
    def row(code, seed, width, kind, other):
        size = width - 32 if width > 32 else width
        return [*seed, *_top(1 << (size - 1), 32), *_top(code, tap.ir_width), other, address(kind), 0, 0, 0, 0, 0, 0, 0, 0]

    bypass = base + ROW * tap.rows["BYPASS"]
    words = row(0, (0, 0), 1, "constant", bypass) * ROWS        # without an instruction a row is another BYPASS
    for name, number in tap.rows.items():
        seed, width, kind = (0, 0), 1, "constant"
        if name == "IDCODE":
            seed, width = _top(tap.idcode, 32), 32
        elif name != "BYPASS":
            register = tap.registers[name]
            seed, width = _split(register.value, register.width)[0], register.width
            kind = "mailbox" if name == tap.mailbox else "long" if name == tap.long else "keep" if register.keep else "plain"
        other = base + ROW * tap.rows[tap.others[name]] if name in tap.others else bypass
        words[ROW * number:ROW * (number + 1)] = row(tap.codes[name], seed, width, kind, other)
    variables = {BYPASS: bypass, PTR: partner + BUFFERS, LIVE: partner + BUFFERS, MUTE: LISTEN & ~isa.CTRL_TXEN, HEAR: LISTEN}
    for index, value in variables.items():
        words[index] = value
    return words


def add(board, tap, *, cluster=0, thread=0, group=0, pins=None, defines=None):
    """Puts the TAP on the board. Returns {thread: program}.

    With pins={"trst": "ui6"} the partner of the thread watches TRST. A long register or a mailbox takes 128 words of the
    page of the partner."""
    p = {**DEFAULT_PINS, **(pins or {})}
    tck, tdi, tms = (isa.READ_PINS.index(p[name]) for name in ("tck", "tdi", "tms"))
    partner, unit = thread ^ 1, thread // 2
    base, far = isa.data_address(thread), isa.data_address(partner)
    parts = ["jtag_target.s"] + ["mailbox.s"] * (tap.mailbox is not None) + ["long.s"] * (tap.long is not None)
    poly = _top(1 << (tap.ir_width - 1), 32)
    start = tap.rows["BYPASS" if tap.idcode is None else "IDCODE"]
    program = assemble("".join((HERE / part).read_text() for part in parts), "+".join(parts), defines={
        "PARTNER": partner, "ID_ROW": ROW * start, "LONG_IR": int(tap.ir_width > 16), "IR_POLY": poly[0] or poly[1],
        **(defines or {})})

    def address(label):
        return isa.PAGE_WORDS * thread + program.names[label]["value"]

    board.thread(thread, program, data=dict(enumerate(_table(tap, base, far, address))), group=group, cluster=cluster)
    programs = {thread: program}
    if tap.long or tap.mailbox:
        words = [0] * 128
        if tap.long:
            register = tap.registers[tap.long]
            words[BUFFERS:BUFFERS + 2] = _split(register.value, register.width)[1]
        board.memory(far, words, group=group, cluster=cluster)
    if "trst" in p:
        programs[partner] = assemble_file(HERE / "trst.s", defines={"TRST_SEEN": base + TRST}, pins={"TRST": p["trst"]})
        board.thread(partner, programs[partner], group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "jtag_target.v", ctrl=CTRL, txc=TXC, div=1, mid=0,
                    psel=tck | tdi << 4 | tms << 8 | 15 << 12)
    board.pin(p["tdo"], group=group, cluster=cluster, line=(unit, 0), enable="neighbour", idle="z")
    return programs


class JtagTarget:
    """The registers of the TAP, from the host. tap is the same as in add()."""

    def __init__(self, link, tap, *, cluster=0, thread=0):
        self.link, self.tap, self.cluster, self.thread = link, tap, cluster, thread
        self._base, self._far = isa.data_address(thread), isa.data_address(thread ^ 1)
        self._errors = (isa.ERR2_OVERRUN | isa.ERR2_REFUSED) << thread // 2

    def _register(self, name, mailbox=False):
        if name not in self.tap.registers or (name == self.tap.mailbox) != mailbox:
            raise ValueError(f"{name} is not a register with a value")
        return self.tap.registers[name], self._base + ROW * self.tap.rows[name]

    def _get(self, index):
        return self.link.read_word(self.cluster, self._base + index)

    def _served(self):
        for _ in range(PATIENCE):
            if not self._get(REQUEST):
                return
        raise JtagTargetError("the new value waits: TCK stands still in the middle of a scan, or the thread is stopped")

    def write(self, name, value, *, wait=True):
        """A new value for Capture. When it returns the next Capture gives it, unless wait is False: then it does not wait
        for a scan that is going on, and that scan may still be the next one too."""
        register, row = self._register(name)
        if not 0 <= value < 1 << register.width:
            raise ValueError(f"{name} has {register.width} bits, and 0x{value:x} needs more")
        self._served()
        seed, rest = _split(value, register.width)
        buffer = self._get(PTR)
        if name == self.tap.long:
            buffer = self._far + BUFFERS + (2 if buffer == self._far + BUFFERS else 0)      # the one that is not in use
            self.link.write(self.cluster, buffer, rest)
        self.link.write(self.cluster, self._base + NEWH, [*seed, buffer, row + 1])
        if wait:
            self._served()

    def read(self, name):
        """Update(number, value) of the last Update-DR. The value is whole: it never has bits of two of them.

        It reads again if an Update came meanwhile, so two of them have to be further apart than one reading."""
        register, row = self._register(name)
        rest = None
        for _ in range(READINGS):
            if name == self.tap.long:
                after = self.link.read_word(self.cluster, row + AFTER)
                rest = self.link.read(self.cluster, self._far + LONG_VALUE, 5)
                high, low, before = self.link.read(self.cluster, row + AFTER + 1, 3)
            else:
                after, high, low, before = self.link.read(self.cluster, row + AFTER, 4)
            if before == after:
                break
        else:
            raise JtagTargetError(f"{name} does not stand still: the controller writes it all the time")
        bits = mirror(high << 16 | low, 32)
        if rest is None:
            return Update(after, bits & ((1 << register.width) - 1))
        flags, older, newer, last, stat = rest
        count = (stat >> 12) + 1 if flags & 2 else 0            # bits of the last word, which is not whole
        passing = (older | newer << 16 | last << 32) >> count & 0xFFFFFFFF
        return Update(after, bits & ((1 << (register.width - 32)) - 1) | passing << (register.width - 32))

    def receive(self):
        """The words that the controller has put in the mailbox."""
        head, tail = self.link.read(self.cluster, self._base + IN_HEAD, 2)
        count, words = (head - tail) & 0xFFFF, []
        while len(words) < count:
            at = (tail + len(words)) % RING
            words += self.link.read(self.cluster, self._far + RINGS + at, min(RING - at, count - len(words)))
        if count:
            self.link.write(self.cluster, self._base + IN_TAIL, (tail + count) & 0xFFFF)
        return [mirror(word, 16) for word in words]

    def send(self, words):
        """Puts words in the mailbox, as many as fit. Returns how many."""
        head, tail = self.link.read(self.cluster, self._base + OUT_HEAD, 2)
        words = list(words)[:RING - ((head - tail) & 0xFFFF)]
        for k, word in enumerate(words):
            self.link.write(self.cluster, self._far + RINGS + RING + (head + k) % RING, mirror(word & 0xFFFF, 16))
        if words:
            self.link.write(self.cluster, self._base + OUT_HEAD, (head + len(words)) & 0xFFFF)
        return len(words)

    def clear_errors(self):
        """Forgets them. After the thread was stopped there may be some: nobody took what the line unit received."""
        self.link.write(self.cluster, isa.sys_address("ERR"), [0xF << 4 * self.thread, self._errors])
        self.link.write(self.cluster, self._base + LATE, 0)

    def check_errors(self):
        err, err2 = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        late = self._get(LATE)
        if late or err >> 4 * self.thread & 0xF or err2 & self._errors:
            raise JtagTargetError(f"TCK is too fast, or there is another error: late={late} ERR=0x{err:04x} ERR2=0x{err2:04x}")
