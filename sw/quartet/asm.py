"""Assembler of docs/spec.md section 14. Library (assemble, assemble_file) and command:

    python -m quartet.asm program.s [-D NAME=value] [--pin NAME=PIN] [-o words.hex] [--data data.hex]
                                    [--json program.json] [--list program.lst]
"""

import argparse
import difflib
import json
import re
import sys

from quartet import isa

COMMAND_LINE = "<command line>"

# Every message of the assembler. The tests have one case for each.
ERRORS = {
    "bad_character": "unexpected character `{char}` in `{text}`",
    "bad_number": "`{text}` is not a number; numbers are decimal (12), hexadecimal (0x1F) or binary (0b101)",
    "bad_expression": "cannot read `{text}`; an expression has numbers, names, + - * / << >> & | and parentheses",
    "unknown_name": "`{name}` is not defined; define it with a label, `.equ`, `.pin`, -D or --pin",
    "not_a_number": "`{name}` is {what}, not a number",
    "circular": "`{name}` is defined in terms of itself",
    "division_by_zero": "division by zero",
    "shift_range": "shift by {value}; a shift takes 0 to 31",
    "unknown_instruction": "`{name}` is not an instruction{hint}",
    "unknown_directive": "`{name}` is not a directive; the directives are .equ, .pin, .data and .word",
    "operand_count": "wrong number of operands; write: {syntax}",
    "empty_operand": "empty operand (two commas, or a comma at the end); write: {syntax}",
    "bad_register": "`{text}` is not a register; the registers are r0 to r7, osr (r6) and isr (r7)",
    "range": "{what} takes {low} to {high}, not {value}",
    "range_ldi": "`{name}` takes 0 to 255, not {value}; a 16-bit value needs `ldi d, value & 0xFF` and "
                 "`ldih d, value >> 8`",
    "jump_range": "`{target}` is {distance} words away; a jump reaches -256 to 255",
    "bad_pin": "`{text}` is not a pin; pins are uio0 to uio7, ui3 to ui7, uo0, uo1, uo4 to uo7, LU.LINE3, "
               "LUX.LINE3, ZERO, or a name given with `.pin` or --pin",
    "host_pin": "`{text}` belongs to the host port ({use}); a program cannot use it",
    "not_drivable": "`{text}` is only an input; pins that can be driven: uio0 to uio7, uo0, uo1, uo4 to uo7",
    "not_readable": "`{text}` is only an output; pins that can be read: uio0 to uio7, ui3 to ui7, LU.LINE3, "
                    "LUX.LINE3, ZERO",
    "unknown_option": "`{name}` has no option `{option}`; write: {syntax}",
    "repeated_option": "option `{option}` appears twice",
    "option_needs_pin": "option `{option}` needs a pin: {option}=PIN",
    "option_takes_no_value": "option `{option}` takes no value",
    "timed_conflict": "`t` cannot go with `{option}`: a timed action moves one pin",
    "bad_flag": "`{text}` is not a flag of `{name}`; it takes MAIL0 and MAIL1, or LU.TXE LU.RXF LU.EV0 LU.EV1 and "
                "the same with LUX., joined with |; or 0 for no flag",
    "flag_mix": "one `{name}` cannot wait for mailbox flags and line unit flags; use two instructions",
    "bad_address": "`{text}` is not an address; write [r0] to [r5] with an offset ([r2+3]), a word of the page "
                   "([5]), LU.name, LUX.name, SYS.name or PAIR.n",
    "bad_base": "`{text}` cannot be a base: r6 and r7 select the page and the short addresses; use r0 to r5",
    "bad_short": "`{text}` does not exist; {space} has: {names}",
    "far_register": "`{text}` is beyond the short addresses (offsets 0 to 15); load 0x{address:03X} in a register "
                    "and use it as base: `li r1, 0x{address:03X}` then `ld r0, [r1]`",
    "capture_store": "`{text}` is what offset 6 reads; to write the divider use `{space}.DIV`",
    "bad_name": "`{name}` is not a name; a name has letters, digits and _, and does not start with a digit",
    "reserved_name": "`{name}` is reserved ({what})",
    "duplicate_name": "`{name}` is already defined on line {first}",
    "duplicate_data": "word {index} of the data page already has a value from line {first}",
    "program_too_long": "the program has {length} words; the program memory has {limit}",
    "outside_value": "-D {name}: `{text}` is not a number",
    "outside_pin": "--pin {name}: `{text}` is not a pin",
    "outside_conflict": "{option} {name}: in the source `{name}` is {what}",
}
WARNINGS = {
    "long_program": "the program has {length} words and one page has {page}: it also takes the page of the "
                    "next thread",
    "unused_label": "label `{name}` is never used",
    "falls_off": "the thread can run past the end: the last instruction is not `jmp`, `jr` or `ret`",
    "empty_program": "the program has no instructions",
    "empty_mask": "`{name} 0` does nothing: the operand is a mask, where 1 is the first {what} and 2 the second",
    "jump_outside": "`{target}` is outside the program",
    "unused_outside": "{option} {name}: the source has no such name",
    "no_such_pins": "`x4` on pins 12 to 15 moves uo6 and uo7 only; the other two do not exist and set the `deny` "
                    "error flag",
    "readonly_store": "a program cannot write `{text}`: nothing happens and the error flag `deny` is set; "
                      "remove the `st`, or let the host write it",
    "reads_zero": "`{text}` cannot be read: it gives 0; keep your own copy in a register or in data memory",
    "cap_read": "`{text}` cannot be read: offset 6 reads CAP, the capture time; write `{space}.CAP` if you mean it",
    "lost_action": "the timed action of line {first} may still be waiting: this drops it (error `lost`) or comes "
                   "too late (`late`); put `waitt` between them",
    "no_deadline": "no `sync` or `at` in the program: the deadline is what was left before, perhaps stale "
                   "(`late`); set it with `sync d` first",
    "illegal_word": "0x{word:04X} is an illegal instruction: it does nothing and sets the error flag `illegal`",
    "clock_on_data": "the clock pin of `clk=` is also a data pin: the clock wins and that bit is lost; use another pin",
    "pair_same": "`pair=` is the pin itself: it gets the opposite level; give the other pin of the pair",
}

_TOKEN = re.compile(r"\s*(?:(?P<number>[0-9][0-9A-Za-z_]*)"
                    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)?)"
                    r"|(?P<op><<|>>|[-+*/&|()])|(?P<bad>\S))")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_LABEL = re.compile(r"([^\s:;,\[\]]+)\s*:\s*(.*)\Z")
_DIRECTIVES = {".equ": ".equ NAME, value", ".pin": ".pin NAME, PIN", ".data": ".data index, value",
               ".word": ".word value"}


def _reserved():
    names = {}
    for name in isa.REGISTERS:
        names[name] = "a register"
    for name in isa.DRIVE_PINS + isa.READ_PINS:
        names[name] = "a pin"
    for name in isa.HOST_PINS:
        names[name] = "a pin of the host port"
    for name in isa.WAIT_FLAGS:
        names[name] = "a flag"
    for name in isa.SIGNAL_NAMES:
        names[name] = "a flag"
    return names


RESERVED = _reserved()


class Diagnostic:
    def __init__(self, file, line, key, message, warning=False):
        self.file, self.line, self.key, self.message, self.warning = file, line, key, message, warning

    def __str__(self):
        where = "%s:%d" % (self.file, self.line) if self.line else self.file
        return "%s: %s: %s" % (where, "warning" if self.warning else "error", self.message)

    __repr__ = __str__


class AsmError(Exception):
    """All the errors of a source. .errors and .warnings are lists of Diagnostic."""

    def __init__(self, errors, warnings=()):
        super().__init__("\n".join(str(error) for error in errors))
        self.errors = list(errors)
        self.warnings = list(warnings)


class Assembly:
    """Result of the assembler.

    words      program, from the start of the page
    data       {index in the data page: initial word}
    pins       {pin: {"names": [...], "drive": [instructions], "read": [instructions]}}
    names      {name: {"kind": "label" | "constant" | "pin", "value": ..., "line": ..., "outside": bool}}
    lines      source line of each word
    listing    one line for each source line: address, its word or two, and the source
    warnings   list of Diagnostic
    """

    def __init__(self, filename, words, data, pins, names, lines, listing, warnings):
        self.filename, self.words, self.data, self.pins = filename, words, data, pins
        self.names, self.lines, self.listing, self.warnings = names, lines, listing, warnings

    def report(self):
        """Listing, data page, pins and names, as text."""
        out = [self.listing.rstrip("\n"), "", "Data page"]
        out += ["  %3d  %04X" % (index, self.data[index]) for index in sorted(self.data)] or ["  (none)"]
        out += ["", "Pins"]
        for pin, use in self.pins.items():
            parts = []
            if use["drive"]:
                parts.append("driven by " + " ".join(use["drive"]))
            if use["read"]:
                parts.append("read by " + " ".join(use["read"]))
            named = " (%s)" % ", ".join(use["names"]) if use["names"] else ""
            out.append("  %-9s %s%s" % (pin, "; ".join(parts), named))
        if not self.pins:
            out.append("  (none)")
        out += ["", "Names"]
        for name in sorted(self.names):
            entry = self.names[name]
            value = entry["value"]
            if entry["kind"] == "label":
                value = "%03X" % value
            origin = "from outside" if entry["outside"] else "line %d" % entry["line"]
            out.append("  %-20s %-8s %-8s %s" % (name, entry["kind"], value, origin))
        if not self.names:
            out.append("  (none)")
        return "\n".join(out) + "\n"

    def words_hex(self):
        return "".join("%04X\n" % word for word in self.words)

    def data_hex(self):
        """For $readmemh: an address line before each word."""
        return "".join("@%02X %04X\n" % (index, self.data[index]) for index in sorted(self.data))

    def to_dict(self):
        return {"words": self.words, "data": {str(index): self.data[index] for index in sorted(self.data)},
                "pins": self.pins, "names": self.names}


class _Stop(Exception):
    """Ends the work on one line. key None: the error is already reported."""

    def __init__(self, key=None, **args):
        super().__init__(key)
        self.key, self.args_ = key, args


def _number(text):
    lower = text.lower()
    if re.match(r"0x[0-9a-f]+\Z", lower):
        return int(lower[2:], 16)
    if re.match(r"0b[01]+\Z", lower):
        return int(lower[2:], 2)
    if re.match(r"[0-9]+\Z", lower):
        return int(lower, 10)
    raise _Stop("bad_number", text=text)


def evaluate(text, resolve):
    """Value of an expression. resolve(name) gives the value of a name or raises."""
    tokens = []
    for match in _TOKEN.finditer(text):
        kind = match.lastgroup
        if kind == "bad":
            raise _Stop("bad_character", char=match.group(kind), text=text)
        tokens.append((kind, match.group(kind)))
    position = 0
    depth = 0

    def peek():
        return tokens[position][1] if position < len(tokens) and tokens[position][0] == "op" else None

    def take():
        nonlocal position
        if position >= len(tokens):
            raise _Stop("bad_expression", text=text)
        position += 1
        return tokens[position - 1]

    levels = (("|",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/"))

    def binary(level):
        if level == len(levels):
            return unary()
        value = binary(level + 1)
        while peek() in levels[level]:
            operator = take()[1]
            other = binary(level + 1)
            if operator == "|":
                value |= other
            elif operator == "&":
                value &= other
            elif operator in ("<<", ">>"):
                if not 0 <= other <= 31:
                    raise _Stop("shift_range", value=other)
                value = value << other if operator == "<<" else value >> other
            elif operator == "+":
                value += other
            elif operator == "-":
                value -= other
            elif operator == "*":
                value *= other
            else:
                if other == 0:
                    raise _Stop("division_by_zero")
                quotient = abs(value) // abs(other)          # towards zero
                value = quotient if (value < 0) == (other < 0) else -quotient
            if abs(value) >= 1 << 64:
                raise _Stop("range", what="an expression", low="-(1 << 64)", high="1 << 64", value=value)
        return value

    def unary():
        nonlocal depth
        kind, token = take()
        depth += 1
        if depth > 100:
            raise _Stop("bad_expression", text=text)
        if kind == "number":
            value = _number(token)
        elif kind == "name":
            value = resolve(token)
        elif token == "-":
            value = -unary()
        elif token == "+":
            value = unary()
        elif token == "(":
            value = binary(0)
            if peek() != ")":
                raise _Stop("bad_expression", text=text)
            take()
        else:
            raise _Stop("bad_expression", text=text)
        depth -= 1
        return value

    value = binary(0)
    if position != len(tokens):
        raise _Stop("bad_expression", text=text)
    return value


class _Statement:
    def __init__(self, line, name, operands):
        self.line, self.name, self.operands = line, name, operands


class _Assembler:
    def __init__(self, source, filename, defines, pins):
        self.filename = filename
        self.source = source.splitlines()
        self.errors = []
        self.warnings = []
        self.names = {}             # name -> {kind, value or text, line, outside}
        self.statements = []
        self.data_statements = []
        self.values = {}            # evaluated constants
        self.evaluating = []
        self.used = set()
        self.defines = dict(defines or {})
        self.outside_pins = dict(pins or {})

    # -- diagnostics ----------------------------------------------------
    def error(self, line, key, **args):
        file = self.filename if line else COMMAND_LINE
        self.errors.append(Diagnostic(file, line, key, ERRORS[key].format(**args)))

    def warn(self, line, key, **args):
        file = self.filename if line else COMMAND_LINE
        self.warnings.append(Diagnostic(file, line, key, WARNINGS[key].format(**args), warning=True))

    # -- pass 1: names and statements -----------------------------------
    def define(self, line, name, kind, value):
        if not _NAME.match(name):
            raise _Stop("bad_name", name=name)
        if name in RESERVED:
            raise _Stop("reserved_name", name=name, what=RESERVED[name])
        if name in self.names:
            raise _Stop("duplicate_name", name=name, first=self.names[name]["line"])
        self.names[name] = {"kind": kind, "value": value, "line": line, "outside": False}

    def first_pass(self):
        for number, raw in enumerate(self.source, 1):
            text = raw.split(";", 1)[0].strip()
            try:
                while True:
                    match = _LABEL.match(text)
                    if not match:
                        break
                    label, text = match.group(1), match.group(2)
                    self.define(number, label, "label", len(self.statements))
                if not text:
                    continue
                parts = text.split(None, 1)
                name = parts[0]
                operands = [operand.strip() for operand in parts[1].split(",")] if len(parts) > 1 else []
                if name in _DIRECTIVES and name != ".word":
                    self.directive(number, name, operands)
                else:
                    self.statements.append(_Statement(number, name, operands))
            except _Stop as stop:
                self.error(number, stop.key, **stop.args_)

    def directive(self, line, name, operands):
        if len(operands) != 2 or not all(operands):
            raise _Stop("operand_count", syntax=_DIRECTIVES[name])
        if name == ".equ":
            self.define(line, operands[0], "constant", operands[1])
        elif name == ".pin":
            self.define(line, operands[0], "pin", self.physical_pin(operands[1]))
        else:
            self.data_statements.append(_Statement(line, name, operands))

    def apply_outside(self):
        for name in sorted(self.defines):
            text = self.defines[name]
            try:
                try:
                    value = text if isinstance(text, int) else evaluate(str(text), self.no_names)
                except _Stop:
                    raise _Stop("outside_value", name=name, text=text)
                self.outside(name, "constant", value, "-D")
                self.values[name] = value
            except _Stop as stop:
                self.error(0, stop.key, **stop.args_)
        for name in sorted(self.outside_pins):
            text = self.outside_pins[name]
            try:
                if text not in isa.DRIVE_PINS and text not in isa.READ_PINS:
                    raise _Stop("outside_pin", name=name, text=text)
                self.outside(name, "pin", text, "--pin")
            except _Stop as stop:
                self.error(0, stop.key, **stop.args_)

    @staticmethod
    def no_names(name):
        raise _Stop("unknown_name", name=name)

    def outside(self, name, kind, value, option):
        """A definition from outside replaces the .equ or .pin of the same name."""
        known = self.names.get(name)
        if known is None:
            self.define(0, name, kind, value)
        elif known["kind"] != kind:
            what = {"label": "a label", "constant": "a constant", "pin": "a pin name"}[known["kind"]]
            raise _Stop("outside_conflict", option=option, name=name, what=what)
        else:
            known["value"] = value
        self.names[name]["outside"] = True

    # -- names and pins -------------------------------------------------
    def resolve(self, name, extra=None):
        if extra and name in extra:
            return extra[name]
        entry = self.names.get(name)
        if entry is None:
            if name in RESERVED or name in isa.DRIVE_PINS + isa.READ_PINS:
                raise _Stop("not_a_number", name=name, what=RESERVED.get(name, "a pin"))
            raise _Stop("unknown_name", name=name)
        self.used.add(name)
        if entry["kind"] == "label":
            return self.addresses[entry["value"]]
        if entry["kind"] == "pin":
            raise _Stop("not_a_number", name=name, what="a pin")
        if name in self.values:
            if self.values[name] is None:
                raise _Stop()
            return self.values[name]
        if name in self.evaluating:
            raise _Stop("circular", name=name)
        self.evaluating.append(name)
        try:
            self.values[name] = evaluate(entry["value"], self.resolve)
        except _Stop as stop:
            # Reported here, on the line of the .equ, and only once.
            self.values[name] = None
            if stop.key:
                self.error(entry["line"], stop.key, **stop.args_)
            raise _Stop()
        finally:
            self.evaluating.pop()
        return self.values[name]

    def number(self, text, extra=None):
        return evaluate(text, lambda name: self.resolve(name, extra))

    def ranged(self, text, low, high, what):
        value = self.number(text)
        if not low <= value <= high:
            raise _Stop("range", what=what, low=low, high=high, value=value)
        return value

    def physical_pin(self, text):
        if text in isa.DRIVE_PINS or text in isa.READ_PINS:
            return text
        if text in isa.HOST_PINS:
            raise _Stop("host_pin", text=text, use=isa.HOST_PINS[text])
        raise _Stop("bad_pin", text=text)

    def pin(self, text, drive):
        entry = self.names.get(text)
        if entry is not None and entry["kind"] == "pin":
            self.used.add(text)
            physical = entry["value"]
        else:
            physical = self.physical_pin(text)
        table = isa.DRIVE_PINS if drive else isa.READ_PINS
        if physical not in table:
            raise _Stop("not_drivable" if drive else "not_readable", text=text)
        return table.index(physical), text

    # -- operands -------------------------------------------------------
    @staticmethod
    def register(text):
        if text not in isa.REGISTERS:
            raise _Stop("bad_register", text=text)
        return isa.REGISTERS[text]

    def wait_mask(self, text, name):
        kinds = set()
        mask = 0
        for part in text.split("|"):
            part = part.strip()
            if part in isa.WAIT_FLAGS:
                h, bit = isa.WAIT_FLAGS[part]
                kinds.add(h)
                mask |= 1 << bit
                continue
            try:
                zero = self.number(part) == 0
            except _Stop as stop:
                if stop.key is None:
                    raise
                zero = False
            if not zero:
                raise _Stop("bad_flag", text=part, name=name)
        if len(kinds) > 1:
            raise _Stop("flag_mix", name=name)
        return (max(kinds) if kinds else 0) << 8 | mask

    def address(self, text):
        """The nine bits s, imm6."""
        if text.startswith("["):
            if not text.endswith("]") or not text[1:-1].strip():
                raise _Stop("bad_address", text=text)
            inner = text[1:-1].strip()
            match = re.match(r"(r[0-7]|osr|isr)(?![A-Za-z0-9_])\s*(.*)\Z", inner)
            if not match:
                return isa.BASE_PAGE << 6 | self.ranged(inner, 0, 63, "a word of the page in `[n]`")
            base, rest = match.group(1), match.group(2)
            number = isa.REGISTERS[base]
            if number >= isa.BASE_PAGE:
                raise _Stop("bad_base", text=base)
            if rest and rest[0] not in "+-":
                raise _Stop("bad_address", text=text)
            offset = self.ranged("0" + rest, 0, 63, "the offset in `[r+n]`") if rest else 0
            return number << 6 | offset
        space, dot, register = text.partition(".")
        if not dot or space not in isa.SHORT_SPACES:
            raise _Stop("bad_address", text=text)
        code, names = isa.SHORT_SPACES[space]
        if names is None:
            if not register.isdigit() or int(register) > 15:
                raise _Stop("bad_short", text=text, space=space, names="0 to 15")
            index = int(register)
        elif register == "CAP" and names == isa.LU_REGS:
            index = isa.LU_CAP
        else:
            if not register or register not in names:
                raise _Stop("bad_short", text=text, space=space, names=" ".join(name for name in names[:16] if name))
            index = names.index(register)
            if index > 15:
                raise _Stop("far_register", text=text, address=isa.sys_address(register))
        return isa.BASE_SHORT << 6 | code << 4 | index

    def check_access(self, line, store, text):
        """What the chip does not do with a register that is written by name."""
        space, dot, register = text.partition(".")
        if not dot or space not in ("LU", "LUX", "SYS"):
            return
        if space == "SYS":
            if store and register not in isa.SYS_THREAD_WRITABLE:
                self.warn(line, "readonly_store", text=text)
            elif not store and register not in isa.SYS_READABLE:
                self.warn(line, "reads_zero", text=text)
        elif store:
            if register == "CAP":
                raise _Stop("capture_store", text=text, space=space)
            if register in isa.LU_READ_ONLY:
                self.warn(line, "readonly_store", text=text)
        elif register not in isa.LU_READABLE:
            self.warn(line, "cap_read" if register == "DIV" else "reads_zero", text=text, space=space)

    def options(self, name, texts, known, syntax):
        result = {}
        for text in texts:
            key, equals, value = text.partition("=")
            key, value = key.strip(), value.strip()
            if key not in known:
                raise _Stop("unknown_option", name=name, option=text, syntax=syntax)
            if key in result:
                raise _Stop("repeated_option", option=key)
            if known[key][0] == "pin":
                if not value:
                    raise _Stop("option_needs_pin", option=key)
                result[key] = self.pin(value, drive=True)[0]
            else:
                if equals:
                    raise _Stop("option_takes_no_value", option=key)
                result[key] = True
        if isa.TIMED_OPTION in result:
            for other in isa.NOT_WITH_TIMED:
                if other in result:
                    raise _Stop("timed_conflict", option=other)
        return result

    # -- pass 2: words ---------------------------------------------------
    def encode(self, statement, address, pin_names):
        line, name, operands = statement.line, statement.name, statement.operands
        if name == ".word":
            if len(operands) != 1 or not operands[0]:
                raise _Stop("operand_count", syntax=_DIRECTIVES[name])
            return self.ranged(operands[0], -32768, 65535, "`.word`") & isa.WORD_MASK
        if name.startswith("."):
            raise _Stop("unknown_directive", name=name)
        if name in isa.PSEUDO:
            real, syntax = isa.PSEUDO[name]
            if len(operands) != (1 if real == "jal" else 0) or not all(operands):
                raise _Stop("operand_count", syntax=syntax)
            link = "r%d" % isa.REG_LINK
            operands = [link] + operands
            name = real
        if name not in isa.INSTRUCTIONS:
            every = sorted(isa.INSTRUCTIONS) + sorted(isa.PSEUDO)
            close = [name.lower()] if name.lower() in every else difflib.get_close_matches(name.lower(), every, 1)
            hint = "; did you mean `%s`?" % close[0] if close else "; the manual has the table of instructions"
            raise _Stop("unknown_instruction", name=name, hint=hint)

        _, _, kinds, known, syntax = isa.INSTRUCTIONS[name]
        if not all(operands):
            raise _Stop("empty_operand", syntax=syntax)
        # tstp has no options, and `to` there is reported as an option that it does not have.
        if len(operands) < len(kinds) or (len(operands) > len(kinds) and not known and name != "tstp"):
            raise _Stop("operand_count", syntax=syntax)

        values = []
        for (kind, _, width), text in zip(kinds, operands):
            if kind in ("d", "s"):
                values.append(self.register(text))
            elif kind in ("imm", "simm"):
                value = self.number(text)
                low, high = isa.limits(kind, width)
                if not low <= value <= high:
                    if name in ("ldi", "ldih"):
                        raise _Stop("range_ldi", name=name, value=value)
                    raise _Stop("range", what="`%s`" % name, low=low, high=high, value=value)
                values.append(value)
            elif kind == "flags":
                extra = {flag: 1 << bit for bit, flag in enumerate(isa.SIGNAL_NAMES)}
                value = self.number(text, extra)
                if not 0 <= value <= 0xFF:
                    raise _Stop("range", what="the mask of `%s`" % name, low=0, high=255, value=value)
                values.append(value)
            elif kind == "label":
                distance = self.number(text) - address
                low, high = isa.limits(kind, width)
                if not low <= distance <= high:
                    raise _Stop("jump_range", target=text, distance=distance)
                if not 0 <= address + distance < self.addresses[-1]:
                    self.warn(line, "jump_outside", target=text)
                values.append(distance)
            elif kind in ("pin_in", "pin_out"):
                number, written = self.pin(text, drive=kind == "pin_out")
                pin_names.append((kind == "pin_out", number, written))
                values.append(number)
            elif kind == "level":
                values.append(self.ranged(text, 0, 1, "the level of `%s`" % name))
            elif kind == "wmask":
                values.append(self.wait_mask(text, name))
            else:
                values.append(self.address(text))

        options = self.options(name, operands[len(kinds):], known, syntax)
        for text in operands[len(kinds):]:
            key, _, value = text.partition("=")
            if known.get(key.strip(), ("",))[0] == "pin":
                value = value.strip()
                pin_names.append((True, options[key.strip()], value))
        if name == "out" and "x4" in options and values[0] >= 12:
            self.warn(line, "no_such_pins")
        if name in ("ld", "st"):
            self.check_access(line, name == "st", operands[1])
        return isa.encode(name, values, options)

    def li_value(self, statement):
        if len(statement.operands) != 2 or not all(statement.operands):
            raise _Stop("operand_count", syntax=isa.PSEUDO["li"][1])
        return self.ranged(statement.operands[1], -32768, 65535, "`li`") & isa.WORD_MASK

    def layout(self):
        """Address of every statement. A `li` takes one word, or two if its value needs them; the value may depend
        on the addresses, so this goes on until no `li` grows."""
        outside = dict(self.values)
        sizes = [1] * len(self.statements)
        while True:
            self.addresses = [0]
            for size in sizes:
                self.addresses.append(self.addresses[-1] + size)
            self.values = dict(outside)
            reported = len(self.errors)
            grown = False
            for index, statement in enumerate(self.statements):
                if statement.name == "li" and sizes[index] == 1:
                    try:
                        if self.li_value(statement) > 0xFF:
                            sizes[index], grown = 2, True
                    except _Stop:
                        pass
            del self.errors[reported:]          # the next pass reports them
            if not grown:
                break
        self.values = dict(outside)

    def run(self):
        self.first_pass()
        self.apply_outside()
        self.layout()

        words, lines, pin_names = [], [], []
        for index, statement in enumerate(self.statements):
            address = self.addresses[index]
            size = self.addresses[index + 1] - address
            new = [0] * size
            try:
                if statement.name == "li":
                    value = self.li_value(statement)
                    register = self.register(statement.operands[0])
                    new = [isa.encode("ldi", (register, value & 0xFF))]
                    if size == 2:
                        new.append(isa.encode("ldih", (register, value >> 8)))
                else:
                    new = [self.encode(statement, address, pin_names)]
            except _Stop as stop:
                if stop.key:
                    self.error(statement.line, stop.key, **stop.args_)
            words += new
            lines += [statement.line] * len(new)

        data, data_lines = {}, {}
        for statement in self.data_statements:
            try:
                index = self.ranged(statement.operands[0], 0, isa.PAGE_WORDS - 1, "the index of `.data`")
                value = self.ranged(statement.operands[1], -32768, 65535, "a word of `.data`")
                if index in data:
                    raise _Stop("duplicate_data", index=index, first=data_lines[index])
                data[index], data_lines[index] = value & isa.WORD_MASK, statement.line
            except _Stop as stop:
                if stop.key:
                    self.error(statement.line, stop.key, **stop.args_)

        for name, entry in list(self.names.items()):
            if entry["kind"] == "constant" and name not in self.values:
                was_used = name in self.used
                try:
                    self.resolve(name)          # reports the errors of constants that nothing uses
                except _Stop:
                    pass
                if not was_used:
                    self.used.discard(name)

        if len(words) > isa.MEM_WORDS:
            self.error(lines[isa.MEM_WORDS], "program_too_long", length=len(words), limit=isa.MEM_WORDS)
        self.check_warnings(words, lines)
        if self.errors:
            self.errors.sort(key=lambda diagnostic: diagnostic.line)
            raise AsmError(self.errors, self.warnings)

        self.warnings.sort(key=lambda diagnostic: diagnostic.line)
        names = {}
        for name, entry in self.names.items():
            value = self.values[name] if entry["kind"] == "constant" else entry["value"]
            if entry["kind"] == "label":
                value = self.addresses[value]
            names[name] = {"kind": entry["kind"], "value": value, "line": entry["line"], "outside": entry["outside"]}
        return Assembly(self.filename, words, data, self.pin_report(words, pin_names), names, lines,
                        self.listing(words, lines), self.warnings)

    def check_warnings(self, words, lines):
        if len(words) > isa.PAGE_WORDS:
            self.warn(lines[isa.PAGE_WORDS], "long_program", length=len(words), page=isa.PAGE_WORDS)
        for name, entry in self.names.items():
            if entry["outside"] and entry["line"] == 0 and name not in self.used:
                self.warn(0, "unused_outside", option="--pin" if entry["kind"] == "pin" else "-D", name=name)
            # The label at address 0 is the entry of the program.
            elif entry["kind"] == "label" and name not in self.used and self.addresses[entry["value"]] != 0:
                self.warn(entry["line"], "unused_label", name=name)
        if not words:
            self.warn(0 if not self.source else len(self.source), "empty_program")
            return
        self.check_behaviour(words, lines)
        last = isa.decode(words[-1])
        if last is None or last[0] not in ("jmp", "jr"):
            self.warn(lines[-1], "falls_off")

    def check_behaviour(self, words, lines):
        """What the chip accepts and then loses, or answers with an error flag. It reads the words in order, so it
        only sees straight code."""
        pending = None                  # line of a timed action that nothing has waited for
        needs_deadline, sets_deadline = None, False
        for word, line in zip(words, lines):
            if isa.illegal(word):
                self.warn(line, "illegal_word", word=word)
            decoded = isa.decode(word)
            if decoded is None:
                continue
            name, values, options = decoded
            timed = isa.TIMED_OPTION in options
            if needs_deadline is None and (timed or name in ("waitt", "bdue", "bndue") or "to" in options):
                needs_deadline = line
            sets_deadline = sets_deadline or name in ("sync", "at")
            if timed or name in ("sync", "at"):
                if pending is not None:
                    self.warn(line, "lost_action", first=pending)
                pending = line if timed else None
            elif name in ("waitt", "waitp", "waite", "jmp", "jr", "jal", "djnz", "bdue", "bndue"):
                pending = None
            if name == "out" and "clk" in options and not timed:
                pin, clock = values[0], options["clk"]
                if clock == pin or ("x4" in options and clock >> 2 == pin >> 2):
                    self.warn(line, "clock_on_data")
            if name in ("notify", "signal", "signalx") and values[0] == 0:
                self.warn(line, "empty_mask", name=name, what="event" if name == "notify" else "flag")
            if name in ("hi", "lo", "z") and not timed and options.get("pair") == values[0]:
                self.warn(line, "pair_same")
        if needs_deadline is not None and not sets_deadline:
            self.warn(needs_deadline, "no_deadline")

    def pin_report(self, words, pin_names):
        use = isa.usage(words)
        report = {}
        for key, table, drive in (("drive", isa.DRIVE_PINS, True), ("read", isa.READ_PINS, False)):
            for number in sorted(use[key]):
                entry = report.setdefault(table[number], {"names": [], "drive": [], "read": []})
                entry[key] = sorted(use[key][number])
                for was_drive, pin, written in pin_names:
                    if was_drive == drive and pin == number and written != table[number] \
                            and written not in entry["names"]:
                        entry["names"].append(written)
        return report

    def listing(self, words, lines):
        where = {}
        for address, line in enumerate(lines):
            where.setdefault(line, []).append(address)
        out = []
        for number, text in enumerate(self.source, 1):
            code = ""
            if number in where:
                code = "%03X  %s" % (where[number][0], " ".join("%04X" % words[a] for a in where[number]))
            out.append(("%-14s  %4d  %s" % (code, number, text)).rstrip())
        return "\n".join(out) + "\n"


def assemble(source, filename="<source>", defines=None, pins=None):
    """Assembles a source text. defines: {name: number or expression}, pins: {name: pin}. Raises AsmError."""
    return _Assembler(source, filename, defines, pins).run()


def assemble_file(path, defines=None, pins=None):
    with open(path, encoding="utf-8") as handle:
        return assemble(handle.read(), str(path), defines, pins)


def _pairs(parser, texts, option):
    result = {}
    for text in texts:
        name, equals, value = text.partition("=")
        if not equals or not name.strip() or not value.strip():
            parser.error("%s takes NAME=value, not `%s`" % (option, text))
        result[name.strip()] = value.strip()
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m quartet.asm", description="Assembler of the quartet chip.")
    parser.add_argument("source", help="source file")
    parser.add_argument("-D", dest="defines", action="append", default=[], metavar="NAME=value",
                        help="define a constant, or replace the .equ of that name")
    parser.add_argument("--pin", dest="pins", action="append", default=[], metavar="NAME=PIN",
                        help="name a pin, or replace the .pin of that name")
    parser.add_argument("-o", "--output", help="write the program words, one hexadecimal word per line")
    parser.add_argument("--data", help="write the data page for $readmemh")
    parser.add_argument("--json", help="write words, data, pins and names")
    parser.add_argument("--list", help="write the listing with data, pins and names")
    args = parser.parse_args(argv)
    defines = _pairs(parser, args.defines, "-D")
    pins = _pairs(parser, args.pins, "--pin")
    try:
        result = assemble_file(args.source, defines, pins)
        for warning in result.warnings:
            print(warning, file=sys.stderr)
        outputs = ((args.output, result.words_hex), (args.data, result.data_hex), (args.list, result.report),
                   (args.json, lambda: json.dumps(result.to_dict(), indent=1) + "\n"))
        for path, content in outputs:
            if path:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content())
    except AsmError as problem:
        for diagnostic in problem.errors + problem.warnings:
            print(diagnostic, file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as problem:
        print("error: %s" % problem, file=sys.stderr)
        return 1
    if not any(path for path, _ in outputs):
        print(result.report(), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
