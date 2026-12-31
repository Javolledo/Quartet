"""One case at least for every error and warning of the assembler."""

import pytest

from quartet.asm import ERRORS, WARNINGS, AsmError, assemble

# key: [(source, line, text of the message)] or with a fourth element, the arguments of assemble()
ERROR_CASES = {
    "bad_character": [("nop\nldi r0, 1 $ 2", 2, "unexpected character `$`")],
    "bad_number": [("ldi r0, 0x", 1, "`0x` is not a number"), ("ldi r0, 12ab", 1, "`12ab`"),
                   ("ldi r0, 0b2", 1, "`0b2`")],
    "bad_expression": [("ldi r0, (1 + 2", 1, "cannot read `(1 + 2`"), ("ldi r0, 1 +", 1, "cannot read"),
                       ("ldi r0, 1 2", 1, "cannot read"), ("ldi r0, *2", 1, "cannot read"),
                       ("ldi r0, " + "(" * 500 + "1" + ")" * 500, 1, "cannot read")],
    "unknown_name": [("ldi r0, FOO", 1, "`FOO` is not defined"), ("jmp nowhere", 1, "`nowhere`"),
                     (".equ A, B\nnop", 1, "`B` is not defined")],
    "not_a_number": [(".pin TX, uo4\nldi r0, TX", 2, "`TX` is a pin, not a number"),
                     ("ldi r0, r1", 1, "`r1` is a register, not a number"),
                     ("ldi r0, uo4", 1, "is a pin")],
    "circular": [(".equ A, B\n.equ B, A\nldi r0, A", 2, "`A` is defined in terms of itself"),
                 (".equ A, A + 1\nnop", 1, "in terms of itself")],
    "division_by_zero": [("ldi r0, 1 / (2 - 2)", 1, "division by zero")],
    "shift_range": [("ldi r0, 1 << 40", 1, "shift by 40; a shift takes 0 to 31"), ("ldi r0, 1 >> -1", 1, "-1")],
    "unknown_instruction": [("HI uo0", 1, "did you mean `hi`?"), ("adc r0, r1", 1, "did you mean `"),
                            ("frobnicate", 1, "the manual has the table")],
    "unknown_directive": [(".org 4", 1, "the directives are .equ, .pin, .data and .word")],
    "operand_count": [("add r1", 1, "write: add d, s"), ("nop r0", 1, "write: nop"), ("ret r5", 1, "write: ret"),
                      ("call", 1, "write: call label"), ("out", 1, "write: out p"),
                      ("li r0", 1, "write: li d, value"), (".equ A", 1, "write: .equ NAME, value"), (".word 1, 2", 1, "write: .word value")],
    "empty_operand": [("ldi r0, ", 1, "empty operand"), ("out uio0,, msb", 1, "empty operand")],
    "bad_register": [("mov r8, r1", 1, "`r8` is not a register"), ("waitt 5", 1, "`5` is not a register")],
    "range": [("li r0, 65536", 1, "`li` takes -32768 to 65535, not 65536"),
              ("addi r0, 200", 1, "`addi` takes -128 to 127, not 200"), ("andi r0, -1", 1, "`andi` takes 0 to 255"),
              ("cmpi r0, 256", 1, "`cmpi` takes 0 to 255, not 256"), ("tsti r0, -1", 1, "`tsti`"),
              ("notify 4", 1, "`notify` takes 0 to 3"), ("signal 256", 1, "the mask of `signal` takes 0 to 255"),
              ("waitp uio0, 2", 1, "the level of `waitp` takes 0 to 1"),
              ("ld r0, [64]", 1, "a word of the page in `[n]` takes 0 to 63, not 64"),
              ("ld r0, [r1+64]", 1, "the offset in `[r+n]` takes 0 to 63"),
              ("ld r0, [r1-1]", 1, "not -1"),
              (".data 256, 0\nnop", 1, "the index of `.data` takes 0 to 255"),
              (".data 0, 65536\nnop", 1, "a word of `.data`"), (".word 70000", 1, "`.word` takes"),
              (".equ A, 1 << 31\n.equ B, A * A * A\nnop", 2, "an expression")],
    "range_ldi": [("ldi r0, 520", 1, "`ldi d, value & 0xFF` and `ldih d, value >> 8`"),
                  ("ldih r0, -1", 1, "`ldih` takes 0 to 255, not -1")],
    "jump_range": [("jmp 256", 1, "`256` is 256 words away; a jump reaches -256 to 255"),
                   ("a: nop\n" + "nop\n" * 256 + "djnz r0, a", 258, "`a` is -257 words away")],
    "bad_pin": [("hi uio8", 1, "`uio8` is not a pin"), (".pin X, nowhere\nnop", 1, "`nowhere` is not a pin"),
                ("out uio0, clk=CLK", 1, "`CLK` is not a pin")],
    "host_pin": [("hi uo2", 1, "`uo2` belongs to the host port (interrupt)"),
                 (".pin X, ui0\nnop", 1, "(select)")],
    "not_drivable": [("hi ui3", 1, "`ui3` is only an input"), (".pin RX, ui3\nlo RX", 2, "`RX` is only an input"),
                     ("out uio0, clk=ZERO", 1, "only an input")],
    "not_readable": [("in uo4", 1, "`uo4` is only an output"), ("waitp uo0, 1", 1, "only an output")],
    "unknown_option": [("in uio0, t", 1, "`in` has no option `t`; write: in p [, msb] [, x4] [, clk=PIN]"),
                       ("tstp uio0, 1, to", 1, "`tstp` has no option `to`"),
                       ("teste MAIL0, to", 1, "`teste` has no option `to`"),
                       ("hi uio0, msb", 1, "`hi` has no option `msb`")],
    "repeated_option": [("out uio0, msb, msb", 1, "option `msb` appears twice")],
    "option_needs_pin": [("out uio0, clk", 1, "clk=PIN"), ("hi uio0, pair=", 1, "pair=PIN")],
    "option_takes_no_value": [("out uio0, msb=1", 1, "option `msb` takes no value")],
    "timed_conflict": [("hi uio0, t, pair=uio1", 1, "`t` cannot go with `pair`"),
                       ("out uio0, x4, t", 1, "with `x4`"), ("out uio0, t, clk=uio1", 1, "with `clk`")],
    "bad_flag": [("waite MAIL2", 1, "`MAIL2` is not a flag of `waite`"), ("teste 1", 1, "not a flag of `teste`"),
                 ("waite SELF0", 1, "`SELF0` is not a flag"), ("waite MAIL0 |", 1, "is not a flag")],
    "flag_mix": [("waite MAIL0 | LU.RXF", 1, "cannot wait for mailbox flags and line unit flags")],
    "bad_address": [("ld r0, r1", 1, "`r1` is not an address"), ("ld r0, []", 1, "is not an address"),
                    ("ld r0, [r1", 1, "is not an address"), ("ld r0, [r1 2]", 1, "is not an address"),
                    ("st r0, FOO.1", 1, "is not an address")],
    "bad_base": [("ld r0, [r6]", 1, "use r0 to r5"), ("ld r0, [isr+1]", 1, "`isr` cannot be a base")],
    "bad_short": [("ld r0, SYS.NOPE", 1, "SYS has: RUN GROUP"), ("ld r0, LU.CFG", 1, "LU has: TXD"),
                  ("ld r0, PAIR.16", 1, "PAIR has: 0 to 15"), ("ld r0, PAIR.x", 1, "0 to 15")],
    "far_register": [("ld r0, SYS.PC0", 1, "`li r1, 0x610`"), ("st r0, SYS.PC3", 1, "0x613")],
    "capture_store": [("st r0, LU.CAP", 1, "use `LU.DIV`"), ("st r0, LUX.CAP", 1, "`LUX.DIV`")],
    "bad_name": [(".equ 1A, 2\nnop", 1, "`1A` is not a name"), ("9: nop", 1, "`9` is not a name")],
    "reserved_name": [("r0: nop", 1, "`r0` is reserved (a register)"), (".equ MAIL0, 1\nnop", 1, "(a flag)"),
                      (".pin uo4, uio0\nnop", 1, "(a pin)"), (".equ ui0, 1\nnop", 1, "host port")],
    "duplicate_name": [("a: nop\na: nop", 2, "`a` is already defined on line 1"),
                       (".equ X, 1\n.pin X, uo0\nnop", 2, "`X` is already defined on line 1")],
    "duplicate_data": [(".data 0, 1\n.data 0, 2\nnop", 2, "word 0 of the data page already has a value from line 1")],
    "program_too_long": [("nop\n" * 1025, 1025, "the program has 1025 words; the program memory has 1024")],
    "outside_value": [("nop", 0, "-D N: `abc` is not a number", {"defines": {"N": "abc"}})],
    "outside_pin": [("nop", 0, "--pin TX: `uo9` is not a pin", {"pins": {"TX": "uo9"}})],
    "outside_conflict": [("x: jmp x", 0, "-D x: in the source `x` is a label", {"defines": {"x": 1}}),
                         (".equ N, 1\nnop", 0, "--pin N: in the source `N` is a constant", {"pins": {"N": "uo0"}}),
                         (".pin P, uo0\nnop", 0, "-D P: in the source `P` is a pin name", {"defines": {"P": 1}})],
}

WARNING_CASES = {
    "long_program": ("nop\n" * 256 + "jmp 256\n", 257, "the program has 257 words and one page has 256"),
    "unused_label": ("nop\nhere: jmp 0\n", 2, "label `here` is never used"),
    "falls_off": ("a: nop\n bz a\n", 2, "can run past the end"),
    "empty_program": ("; nothing\n", 1, "no instructions"),
    "jump_outside": ("jmp 5\n", 1, "`5` is outside the program"),
    "unused_outside": ("jmp 0\n", 0, "--pin TXD: the source has no such name", {"pins": {"TXD": "uo0"}}),
    "no_such_pins": ("a: out uio0, x4\n out uo4, x4\n out uo6, x4\n jmp a\n", 2, None),
    "readonly_store": ("a: st r0, SYS.RUN\n jmp a\n", 1, "the error flag `deny` is set"),
    "reads_zero": ("a: ld r0, SYS.GROUP\n jmp a\n", 1, "`SYS.GROUP` cannot be read: it gives 0"),
    "cap_read": ("a: ld r0, LU.DIV\n jmp a\n", 1, "write `LU.CAP`"),
    "lost_action": ("sync r0\na: hi uio0, t\n lo uio0, t\n jmp a\n", 3, "the timed action of line 2"),
    "no_deadline": ("a: hi uio0, t\n jmp a\n", 1, "no `sync` or `at`"),
    "illegal_word": ("a: .word 0x0400\n jmp a\n", 1, "0x0400 is an illegal instruction"),
    "clock_on_data": ("a: out uio0, x4, clk=uio1\n jmp a\n", 1, "the clock wins"),
    "pair_same": ("a: hi uio0, pair=uio0\n jmp a\n", 1, "the opposite level"),
    "empty_mask": ("a: nop\n notify 0\n jmp a\n", 2, "the operand is a mask"),
}


def test_every_message_has_a_case():
    assert set(ERROR_CASES) == set(ERRORS)
    assert set(WARNING_CASES) == set(WARNINGS)


@pytest.mark.parametrize("key", sorted(ERROR_CASES))
def test_error(key):
    for case in ERROR_CASES[key]:
        source, line, text = case[:3]
        with pytest.raises(AsmError) as raised:
            assemble(source, "prog.s", **(case[3] if len(case) > 3 else {}))
        found = [d for d in raised.value.errors if d.key == key]
        assert found, (source, str(raised.value))
        assert found[0].line == line, (source, str(found[0]))
        assert text in str(found[0]), str(found[0])
        where = "prog.s:%d: error: " % line if line else "<command line>: error: "
        assert str(found[0]).startswith(where)
        assert len(raised.value.errors) == 1, (source, str(raised.value))


def test_all_errors_of_a_source_come_together():
    with pytest.raises(AsmError) as raised:
        assemble("addi r0, 200\n nop\n mov r9, r0\n.data 0, X\n", "p.s")
    assert [d.line for d in raised.value.errors] == [1, 3, 4]


def test_a_broken_constant_is_reported_once():
    with pytest.raises(AsmError) as raised:
        assemble(".equ A, 1/0\n ldi r0, A\n ldi r1, A\n", "p.s")
    assert [(d.key, d.line) for d in raised.value.errors] == [("division_by_zero", 1)]


@pytest.mark.parametrize("key", sorted(WARNING_CASES))
def test_warning(key):
    case = WARNING_CASES[key]
    source, line, text = case[:3]
    result = assemble(source, "prog.s", **(case[3] if len(case) > 3 else {}))
    found = [d for d in result.warnings if d.key == key]
    assert found, [str(d) for d in result.warnings]
    if key == "no_such_pins":
        assert [d.line for d in found] == [3]       # uio0 and uo4 groups are whole
    else:
        assert found[0].line == line, str(found[0])
        assert text in str(found[0])
    assert ": warning: " in str(found[0])


def test_what_does_not_warn():
    """The label of the entry, and programs that end with jmp, jr or ret."""
    for source in ("start: jmp start\n", "start: nop\n jr r0\n", "entry: ret\n", "jmp 0\n"):
        assert assemble(source).warnings == []


@pytest.mark.parametrize("source", [
    "sync r0\na: hi uio0, t\n waitt r0\n lo uio0, t\n waitt r0\n jmp a\n",   # waited for
    "sync r0\na: lo uio0, t\n waitp uio1, 1\n sync r0\n waitt r0\n jmp a\n",
    "a: out uio0, clk=uio1\n out uio0, x4, clk=uio4\n jmp a\n",              # the clock is not data
    "a: ld r0, LU.CAP\n ld r1, LU.CRCL\n ld r2, SYS.TIMEL\n st r0, LU.CRCL\n jmp a\n",
    "a: waite MAIL0\n jmp a\n",
])
def test_what_the_new_checks_leave_alone(source):
    assert assemble(source).warnings == []


def test_a_deadline_that_nothing_set():
    for source in ("a: waitt r0\n jmp a\n", "a: bdue a\n jmp a\n", "a: waitp uio0, 1, to\n jmp a\n"):
        assert [d.key for d in assemble(source).warnings] == ["no_deadline"], source
    assert assemble("a: at r1\n waitt r0\n jmp a\n").warnings == []
