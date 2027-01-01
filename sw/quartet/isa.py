"""Everything of the chip that has a number: encodings, registers, addresses and names.

The contract is docs/spec.md, and src/quartet_pkg.sv has the same numbers for the logic (sw/tests/test_isa.py
compares them). No other module of this package has an encoding or an address: change them here.

Runs in CPython 3.11 or later and in MicroPython.
"""

# ---------------------------------------------------------------------------
# Sizes
# ---------------------------------------------------------------------------
WORD_MASK = 0xFFFF
N_THREAD = 4                        # threads of a cluster
N_LU = 2                            # line units of a cluster
N_GROUP = 4
MAX_CLUSTER = 2
MEM_WORDS = 1024                    # program memory, and also data memory
PAGE_WORDS = 256                    # page of a thread, in both memories
BLOCK_WORDS = 128                   # block of data memory with its own group
N_BLOCK = 8
N_OUT = 14                          # outputs of the pin matrix
CLOCKS_PER_INSTRUCTION = 4
SPI_CLOCKS_MIN = 6                  # chip clocks in one SPI clock, at least: 3 low and 3 high

# ---------------------------------------------------------------------------
# Registers
# ---------------------------------------------------------------------------
REGISTERS = {"r0": 0, "r1": 1, "r2": 2, "r3": 3, "r4": 4, "r5": 5, "r6": 6, "r7": 7, "osr": 6, "isr": 7}
REG_LINK = 5                        # call and ret use it
BASE_PAGE = 6                       # as a base of ld and st: page of the thread
BASE_SHORT = 7                      # as a base of ld and st: short addresses

# ---------------------------------------------------------------------------
# Pins. The position in the tuple is the number in the instruction.
# ---------------------------------------------------------------------------
DRIVE_PINS = ("uio0", "uio1", "uio2", "uio3", "uio4", "uio5", "uio6", "uio7",
              "uo0", "uo1", "uo4", "uo5", "uo6", "uo7")
READ_PINS = ("uio0", "uio1", "uio2", "uio3", "uio4", "uio5", "uio6", "uio7",
             "ui3", "ui4", "ui5", "ui6", "ui7", "LU.LINE3", "LUX.LINE3", "ZERO")
PIN_LINE3 = 13                      # read numbers of line 3 of the own and of the other line unit
PIN_LINE3X = 14
HOST_PINS = {"ui0": "select", "ui1": "clock", "ui2": "data in", "uo2": "interrupt", "uo3": "data out"}

# ---------------------------------------------------------------------------
# Flags
# ---------------------------------------------------------------------------
# Names of waite and teste: name -> (h, bit of the mask)
WAIT_FLAGS = {
    "MAIL0": (0, 0), "MAIL1": (0, 1),
    "LU.TXE": (1, 0), "LU.RXF": (1, 1), "LU.EV0": (1, 2), "LU.EV1": (1, 3),
    "LUX.TXE": (1, 4), "LUX.RXF": (1, 5), "LUX.EV0": (1, 6), "LUX.EV1": (1, 7),
}
# Names of signal and signalx: the position is the bit of the mask
SIGNAL_NAMES = ("SELF0", "SELF1", "PAIR0", "PAIR1", "FAR0", "FAR1", "FARPAIR0", "FARPAIR1")
# Flags of a thread in the FLAGS register: mailbox 2t and 2t + 1, then four for each line unit
FLAGS_LU_SHIFT = 8

# ---------------------------------------------------------------------------
# Addresses inside a cluster (12 bits)
# ---------------------------------------------------------------------------
ADDR_DATA = 0x000
ADDR_LU = (0x400, 0x500)
ADDR_SYS = 0x600
ADDR_PROG = 0x800
ADDR_END = 0x1000

# System registers: the position is the offset from ADDR_SYS; "" is an offset without a register
SYS_REGS = ("RUN", "GROUP", "MEMGRP", "IRQEN", "FLAGS", "MAIL", "HEV", "ERR", "ERR2",
            "TIMEL", "TIMEH", "PINS", "PORT", "PORTZ", "", "", "PC0", "PC1", "PC2", "PC3")
SYS_THREAD_WRITABLE = ("PORT", "PORTZ")
SYS_READABLE = ("RUN", "FLAGS", "HEV", "ERR", "ERR2", "TIMEL", "TIMEH", "PINS", "PC0", "PC1", "PC2", "PC3")

# Registers of a line unit: the position is the offset from its base
LU_REGS = ("TXD", "TXC", "RXD", "RXS", "STAT", "CTRL", "DIV", "SYNC", "PSEL",
           "CRCL", "CRCH", "POLYL", "POLYH", "SEEDL", "SEEDH", "MID")
LU_CAP = 6                          # offset 6 is DIV to write and CAP to read
LU_READ_ONLY = ("RXD", "RXS", "STAT", "CRCH")
LU_READABLE = ("RXD", "RXS", "STAT", "CAP", "CRCL", "CRCH")
LU_CFG = 0x40                       # first configuration word of the eFPGA
LU_CFG_MAX = 0x100 - LU_CFG

# Short addresses of ld and st (s = 7): name -> bits 5:4 of imm6, and the names of bits 3:0
SHORT_SPACES = {"LU": (0, LU_REGS), "LUX": (1, LU_REGS), "SYS": (2, SYS_REGS), "PAIR": (3, None)}

# Registers of the whole chip, at cluster CHIP
CHIP = 7
CHIP_ID = 0x000
CHIP_SIZE = 0x001
CHIP_SUM = 0x002
CHIP_HERR = 0x003
CHIP_PIN0 = 0x010
ID_VALUE = 0x5112                   # the low byte is the version of the specification

# ---------------------------------------------------------------------------
# Fields of configuration words
# ---------------------------------------------------------------------------
# Word of the pin matrix
PIN_GROUP_SHIFT = 0
PIN_CLUSTER_SHIFT = 2
PIN_SOURCE_SHIFT = 3
PIN_LINE_SHIFT = 4
PIN_UNIT_SHIFT = 6
PIN_ENABLE_SHIFT = 7
PIN_INVERT_SHIFT = 9
# Not stored: level and enable of the pin at the end of the clock of the write
PIN_LEVEL = 0x400
PIN_ENABLE = 0x800
ENABLE_MODES = ("thread", "always", "neighbour", "opendrain")

# GROUP register
GROUP_THREAD_SHIFT = 0              # two bits per thread
GROUP_LU_SHIFT = 8                  # two bits per line unit
GROUP_OPEN_SHIFT = 12               # one bit per thread

IRQEN_ERRORS = 0x100
ERR_NAMES = ("late", "lost", "deny", "illegal")     # four bits per thread in ERR
# ERR2: shift left by the number of the line unit
ERR2_OVERRUN = 0x01                 # a word arrived before RXD was read
ERR2_REFUSED = 0x04                 # a word was given while the buffer was full or the unit off
ERR2_GAP = 0x10                     # no next word after one with MORE

# CTRL of a line unit
CTRL_TXEN = 0x001
CTRL_RXEN = 0x002
CTRL_MSB = 0x004
CTRL_HUNT = 0x008
CTRL_CRCSYNC = 0x010
CTRL_CRCINV = 0x020
CTRL_ALIGN = 0x040
CTRL_FABEN = 0x080
CTRL_RXNB_SHIFT = 8                 # bits per received word minus one
CTRL_TXSYNC = 0x1000

# TXC of a line unit
TXC_BITS_SHIFT = 0                  # bits of the word minus one
TXC_TAG_SHIFT = 4
TXC_CRC = 0x100
TXC_CRCHALF = 0x200
TXC_MORE = 0x400

# STAT of a line unit
STAT_SENDING = 0x0001
STAT_FULL = 0x0002
STAT_HUNTING = 0x0004
STAT_UNREAD = 0x0008
STAT_EV_SHIFT = 4
STAT_COUNT_SHIFT = 8                # bits received of the next word
STAT_BITS_SHIFT = 12                # bits of the word in RXD minus one

# ---------------------------------------------------------------------------
# Instructions (docs/spec.md, section 4)
# ---------------------------------------------------------------------------
# name: (match, select, operands, options, syntax)
#   match and select: a word is this instruction if (word & select) == match.
#   operands: (kind, low bit, width), in the order in which they are written.
#   options:  name -> ("flag", bit) or ("pin", enable bit, low bit of the pin number).
# Bits that are in neither are ignored by the chip and written as 0.
_D = ("d", 9, 3)
_S = ("s", 6, 3)
_IMM8 = ("imm", 0, 8)
_SIMM8 = ("simm", 0, 8)
_OFF = ("label", 0, 9)
_ADDRESS = ("address", 0, 9)        # s in bits 8:6, imm6 in bits 5:0
_POUT = ("pin_out", 8, 4)
_PIN_IN = ("pin_in", 8, 4)
_LEVEL = ("level", 7, 1)
_WMASK = ("wmask", 0, 9)            # h << 8 | mask; h is bit 9 of the word
_NONE = {}

_OUT_OPTS = {"msb": ("flag", 7), "t": ("flag", 6), "x4": ("flag", 4), "clk": ("pin", 5, 0)}
_IN_OPTS = {"msb": ("flag", 7), "x4": ("flag", 4), "clk": ("pin", 5, 0)}
_PIN_OPTS = {"t": ("flag", 5), "pair": ("pin", 4, 0)}
_WAITP_OPTS = {"to": ("flag", 6)}
_WAITE_OPTS = {"to": ("flag", 8), "get": ("flag", 11)}
_TESTE_OPTS = {"get": ("flag", 11)}

# A timed pin action moves one pin: these options do not count with "t", and the assembler rejects them.
TIMED_OPTION = "t"
NOT_WITH_TIMED = ("x4", "clk", "pair")
# Options in the order in which they are written
OPTION_ORDER = ("msb", "t", "x4", "to", "get", "clk", "pair")


def _alu(fn, operands, syntax):
    return (0x3000 | fn, 0xF00F, operands, _NONE, syntax)


INSTRUCTIONS = {
    "nop":     (0x0000, 0xFF00, (), _NONE, "nop"),
    "signal":  (0x0100, 0xFF00, (("flags", 0, 8),), _NONE, "signal mask"),
    "notify":  (0x0200, 0xFF00, (("imm", 0, 2),), _NONE, "notify mask"),
    "signalx": (0x0300, 0xFF00, (("flags", 0, 8),), _NONE, "signalx mask"),
    "ldi":     (0x1000, 0xF100, (_D, _IMM8), _NONE, "ldi d, imm"),
    "ldih":    (0x1100, 0xF100, (_D, _IMM8), _NONE, "ldih d, imm"),
    "addi":    (0x2000, 0xF100, (_D, _SIMM8), _NONE, "addi d, imm"),
    "andi":    (0x2100, 0xF100, (_D, _IMM8), _NONE, "andi d, imm"),
    "add":     _alu(0x0, (_D, _S), "add d, s"),
    "sub":     _alu(0x1, (_D, _S), "sub d, s"),
    "and":     _alu(0x2, (_D, _S), "and d, s"),
    "or":      _alu(0x3, (_D, _S), "or d, s"),
    "xor":     _alu(0x4, (_D, _S), "xor d, s"),
    "not":     _alu(0x5, (_D, _S), "not d, s"),
    "shl":     _alu(0x6, (_D, _S), "shl d, s"),
    "shr":     _alu(0x7, (_D, _S), "shr d, s"),
    "mov":     _alu(0x8, (_D, _S), "mov d, s"),
    "swap":    _alu(0x9, (_D, _S), "swap d, s"),
    "par":     _alu(0xA, (_D, _S), "par d, s"),
    "now":     _alu(0xB, (_D,), "now d"),
    "nowh":    _alu(0xC, (_D,), "nowh d"),
    "cmp":     _alu(0xD, (_D, _S), "cmp d, s"),
    "own":     _alu(0xE, (_D, _S), "own d, s"),
    "ror4":    _alu(0xF, (_D, _S), "ror4 d, s"),
    "jmp":     (0x4000, 0xFE00, (_OFF,), _NONE, "jmp label"),
    "bz":      (0x4200, 0xFE00, (_OFF,), _NONE, "bz label"),
    "bnz":     (0x4400, 0xFE00, (_OFF,), _NONE, "bnz label"),
    "bn":      (0x4600, 0xFE00, (_OFF,), _NONE, "bn label"),
    "bnn":     (0x4800, 0xFE00, (_OFF,), _NONE, "bnn label"),
    "bdue":    (0x4A00, 0xFE00, (_OFF,), _NONE, "bdue label"),
    "bndue":   (0x4C00, 0xFE00, (_OFF,), _NONE, "bndue label"),
    "jr":      (0x4E00, 0xFE00, (_S,), _NONE, "jr s"),
    "djnz":    (0x5000, 0xF000, (_D, _OFF), _NONE, "djnz d, label"),
    "out":     (0x6000, 0xF000, (_POUT,), _OUT_OPTS, "out p [, msb] [, t] [, x4] [, clk=PIN]"),
    "in":      (0x7000, 0xF000, (_PIN_IN,), _IN_OPTS, "in p [, msb] [, x4] [, clk=PIN]"),
    "hi":      (0x80C0, 0xF0C0, (_POUT,), _PIN_OPTS, "hi p [, t] [, pair=PIN]"),
    "lo":      (0x8040, 0xF0C0, (_POUT,), _PIN_OPTS, "lo p [, t] [, pair=PIN]"),
    "z":       (0x8080, 0xF0C0, (_POUT,), _PIN_OPTS, "z p [, t] [, pair=PIN]"),
    "waitp":   (0x9000, 0xF020, (_PIN_IN, _LEVEL), _WAITP_OPTS, "waitp p, v [, to]"),
    "tstp":    (0x9020, 0xF020, (_PIN_IN, _LEVEL), _NONE, "tstp p, v"),
    "waitt":   (0xA000, 0xF180, (_D,), _NONE, "waitt d"),
    "sync":    (0xA080, 0xF180, (_D,), _NONE, "sync d"),
    "at":      (0xA100, 0xF180, (_D,), _NONE, "at d"),
    "ld":      (0xB000, 0xF000, (_D, _ADDRESS), _NONE, "ld d, address"),
    "st":      (0xC000, 0xF000, (_D, _ADDRESS), _NONE, "st d, address"),
    "cmpi":    (0xD000, 0xF100, (_D, _IMM8), _NONE, "cmpi d, imm"),
    "tsti":    (0xD100, 0xF100, (_D, _IMM8), _NONE, "tsti d, imm"),
    "jal":     (0xE000, 0xF000, (_D, _OFF), _NONE, "jal d, label"),
    "waite":   (0xF000, 0xF400, (_WMASK,), _WAITE_OPTS, "waite mask [, to] [, get]"),
    "teste":   (0xF400, 0xF400, (_WMASK,), _TESTE_OPTS, "teste mask [, get]"),
}

# Short forms: name -> (first instruction, syntax). li is ldi, and ldih if the value does not fit in 8 bits.
PSEUDO = {"li": ("ldi", "li d, value"), "call": ("jal", "call label"), "ret": ("jr", "ret")}


def limits(kind, width):
    """Lowest and highest value of an operand."""
    if kind in ("simm", "label"):
        return -(1 << (width - 1)), (1 << (width - 1)) - 1
    return 0, (1 << width) - 1


def encode(name, values=(), options=None):
    """The word of an instruction. values in the order of its operands; options: name -> True or pin number."""
    match, _, operands, known, syntax = INSTRUCTIONS[name]
    if len(values) != len(operands):
        raise ValueError("wrong number of operands: " + syntax)
    word = match
    for (kind, low, width), value in zip(operands, values):
        lowest, highest = limits(kind, width)
        if not lowest <= value <= highest:
            raise ValueError("%s: %d is not between %d and %d" % (name, value, lowest, highest))
        value &= (1 << width) - 1
        if kind == "wmask":
            word |= (value & 0xFF) | ((value >> 8) << 9)
        else:
            word |= value << low
    for option in (options or ()):
        if option not in known:
            raise ValueError("%s has no option %s" % (name, option))
        spec = known[option]
        word |= 1 << spec[1]
        if spec[0] == "pin":
            word |= options[option] << spec[2]
    return word


def decode(word):
    """(name, values, options) of a word, or None if no instruction has this encoding.

    Bits that the chip ignores are not reported: encode(*decode(word)) can differ from word.
    """
    for name in sorted(INSTRUCTIONS):
        match, select, operands, known, _ = INSTRUCTIONS[name]
        if word & select != match:
            continue
        values = []
        for kind, low, width in operands:
            if kind == "wmask":
                value = (word & 0xFF) | (((word >> 9) & 1) << 8)
            else:
                value = (word >> low) & ((1 << width) - 1)
            if kind in ("simm", "label") and value >= (1 << (width - 1)):
                value -= 1 << width
            values.append(value)
        options = {}
        for option in known:
            spec = known[option]
            if (word >> spec[1]) & 1:
                options[option] = True if spec[0] == "flag" else (word >> spec[2]) & 0xF
        return name, values, options
    return None


def illegal(word):
    """True for the two encodings that are not in the table: they set the error flag `illegal`."""
    op = word >> 12
    return (op == 0x0 and word >> 8 & 0xF > 3) or (op == 0xA and word >> 7 & 3 == 3)


def usage(words):
    """What a program touches, as far as the words alone tell.

    drive, read: pin number -> set of instruction names     no_pin: set of pin numbers that cannot be driven
    lu_own, lu_other: True if it writes that line unit or waits for its flags (that needs the rights of the group)
    lu_read, lux_read: True if it reads that line unit
    signal, signalx: OR of the masks      port: True if it writes SYS.PORT or SYS.PORTZ
    stores: True if it has any st         pair_store: True if it writes PAIR.n
    """
    result = {"drive": {}, "read": {}, "no_pin": set(), "lu_own": False, "lu_other": False, "lu_read": False,
              "lux_read": False, "signal": 0, "signalx": 0, "port": False, "stores": False, "pair_store": False}

    def drives(pin, name):
        if pin < N_OUT:
            result["drive"].setdefault(pin, set()).add(name)
        else:
            result["no_pin"].add(pin)

    for word in words:
        decoded = decode(word)
        if decoded is None:
            if word >> 12 == 0x8:               # level 0 and released: legal, without a mnemonic
                drives(word >> 8 & 0xF, "z")
                if word & 0x30 == 0x10:
                    drives(word & 0xF, "z")
            continue
        name, values, options = decoded
        timed = TIMED_OPTION in options
        if name in ("out", "hi", "lo", "z"):
            pin = values[0]
            if name == "out" and "x4" in options and not timed:
                for number in range(pin & 0xC, (pin & 0xC) + 4):
                    drives(number, name)
            else:
                drives(pin, name)
            for option in ("clk", "pair"):
                if option in options and not timed:
                    drives(options[option], name)
        elif name in ("in", "waitp", "tstp"):
            pin = values[0]
            pins = range(pin & 0xC, (pin & 0xC) + 4) if "x4" in options else (pin,)
            for number in pins:
                result["read"].setdefault(number, set()).add(name)
                if number == PIN_LINE3:
                    result["lu_read"] = True
                elif number == PIN_LINE3X:
                    result["lux_read"] = True
            if "clk" in options:
                drives(options["clk"], name)
        elif name in ("signal", "signalx"):
            result[name] |= values[0]
        elif name in ("waite", "teste"):
            if values[0] >> 8:
                if values[0] & 0x0F:
                    result["lu_own"] = True
                if values[0] & 0xF0:
                    result["lu_other"] = True
        elif name in ("ld", "st"):
            base, offset = values[1] >> 6, values[1] & 0x3F
            store = name == "st"
            if store:
                result["stores"] = True
            if base != BASE_SHORT:
                continue
            space, register = offset >> 4, offset & 0xF
            if space == SHORT_SPACES["LU"][0]:
                result["lu_own" if store else "lu_read"] = True
            elif space == SHORT_SPACES["LUX"][0]:
                result["lu_other" if store else "lux_read"] = True
            elif space == SHORT_SPACES["PAIR"][0]:
                result["pair_store"] = result["pair_store"] or store
            elif space == SHORT_SPACES["SYS"][0] and store:
                if register < len(SYS_REGS) and SYS_REGS[register] in SYS_THREAD_WRITABLE:
                    result["port"] = True
    return result


# ---------------------------------------------------------------------------
# Addresses as the host sees them
# ---------------------------------------------------------------------------
def sys_address(name):
    return ADDR_SYS + SYS_REGS.index(name)


def lu_offset(name):
    return LU_CAP if name == "CAP" else LU_REGS.index(name)


def lu_address(unit, name):
    return ADDR_LU[unit] + lu_offset(name)


def data_address(thread, index=0):
    """Word index of the page of a thread in the data memory."""
    return ADDR_DATA + thread * PAGE_WORDS + index


def program_address(thread, index=0):
    return ADDR_PROG + thread * PAGE_WORDS + index
