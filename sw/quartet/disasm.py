"""Words to source that assembles to the same words. Library and command:

    python -m quartet.disasm program.hex

A word that no instruction writes (an illegal encoding, ignored bits that are not 0, a pin or a register without a
name) comes out as `.word`.
"""

import argparse
import sys

from quartet import isa

_PSEUDO_BACK = {"jal": "call", "jr": "ret"}


def _address(value, store):
    base, offset = value >> 6, value & 0x3F
    if base < isa.BASE_PAGE:
        return "[r%d+%d]" % (base, offset) if offset else "[r%d]" % base
    if base == isa.BASE_PAGE:
        return "[%d]" % offset
    for space, (code, names) in isa.SHORT_SPACES.items():
        if code == offset >> 4:
            index = offset & 0xF
            if names is None:
                return "%s.%d" % (space, index)
            if names == isa.LU_REGS and index == isa.LU_CAP and not store:
                return "%s.CAP" % space
            return "%s.%s" % (space, names[index]) if index < len(names) and names[index] else None
    return None


def _wait_mask(value):
    h, mask = value >> 8, value & 0xFF
    if not mask:
        return None if h else "0"
    names = {bit: name for name, (space, bit) in isa.WAIT_FLAGS.items() if space == h}
    bits = [bit for bit in range(8) if mask >> bit & 1]
    if any(bit not in names for bit in bits):
        return None
    return " | ".join(names[bit] for bit in bits)


def _operand(name, kind, value, address, labels):
    """Source text of one operand, or None if the source cannot express it."""
    if kind in ("d", "s"):
        return "r%d" % value
    if kind in ("imm", "simm", "level"):
        return str(value)
    if kind == "flags":
        names = [name for bit, name in enumerate(isa.SIGNAL_NAMES) if value >> bit & 1]
        return " | ".join(names) if names else "0"
    if kind == "label":
        target = address + value
        return labels.get(target, str(target))
    if kind == "pin_out":
        return isa.DRIVE_PINS[value] if value < len(isa.DRIVE_PINS) else None
    if kind == "pin_in":
        return isa.READ_PINS[value]
    if kind == "wmask":
        return _wait_mask(value)
    return _address(value, name == "st")


def _text(word, address, labels):
    """The instruction that the assembler turns into exactly this word, or None."""
    decoded = isa.decode(word)
    if decoded is None:
        return None
    name, values, options = decoded
    _, _, kinds, _, _ = isa.INSTRUCTIONS[name]
    if isa.TIMED_OPTION in options and any(option in options for option in isa.NOT_WITH_TIMED):
        return None
    if isa.encode(name, values, options) != word:       # ignored bits are not 0
        return None
    operands = [_operand(name, kind, value, address, labels) for (kind, _, _), value in zip(kinds, values)]
    for option in isa.OPTION_ORDER:
        if option not in options:
            continue
        if options[option] is True:
            operands.append(option)
        else:
            pin = options[option]
            operands.append("%s=%s" % (option, isa.DRIVE_PINS[pin]) if pin < len(isa.DRIVE_PINS) else None)
    if None in operands:
        return None
    if name in _PSEUDO_BACK:
        register = isa.REG_LINK
        if values[0] == register:
            name, operands = _PSEUDO_BACK[name], operands[1:]
    return ("%-7s %s" % (name, ", ".join(operands))).rstrip()


def _why(word):
    decoded = isa.decode(word)
    if decoded is None:
        if isa.illegal(word):
            return "illegal instruction: it sets the error flag `illegal`"
        return "`hi lo z` with level 0 and released: no mnemonic"
    return "%s with ignored bits, or with an operand that has no name" % decoded[0]


def disassemble_word(word, address=0, labels=None):
    """One line of source for the word at an address of the page."""
    text = _text(word, address, labels or {})
    return text if text is not None else "%-7s 0x%04X    ; %s" % (".word", word, _why(word))


def disassemble(words):
    """Source that assembles to the same words. Jump targets inside the program get labels."""
    for word in words:
        if not 0 <= word <= isa.WORD_MASK:
            raise ValueError("%d is not a 16-bit word" % word)
    labels = {}
    for address, word in enumerate(words):
        if _text(word, address, {}) is None:
            continue
        name, values, _ = isa.decode(word)
        for (kind, _, _), value in zip(isa.INSTRUCTIONS[name][2], values):
            if kind == "label" and 0 <= address + value <= len(words):
                labels[address + value] = "L%03X" % (address + value)
    lines = []
    for address, word in enumerate(words):
        if address in labels:
            lines.append("%s:" % labels[address])
        lines.append("        " + disassemble_word(word, address, labels))
    if len(words) in labels:
        lines.append("%s:" % labels[len(words)])
    return "".join(line + "\n" for line in lines)


def read_hex(text):
    """Words of a file with hexadecimal words separated by space; // ; # start a comment."""
    words = []
    for number, line in enumerate(text.splitlines(), 1):
        for mark in ("//", ";", "#"):
            line = line.split(mark, 1)[0]
        for token in line.split():
            try:
                word = int(token, 16)
            except ValueError:
                raise ValueError("line %d: `%s` is not a hexadecimal word" % (number, token)) from None
            if not 0 <= word <= isa.WORD_MASK:
                raise ValueError("line %d: `%s` has more than 16 bits" % (number, token))
            words.append(word)
    return words


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m quartet.disasm", description="Disassembler of the quartet chip.")
    parser.add_argument("file", help="hexadecimal words, as the assembler writes them with -o")
    args = parser.parse_args(argv)
    try:
        with open(args.file, encoding="utf-8") as handle:
            words = read_hex(handle.read())
    except (OSError, UnicodeError, ValueError) as problem:
        print("error: %s: %s" % (args.file, problem), file=sys.stderr)
        return 1
    print(disassemble(words), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
