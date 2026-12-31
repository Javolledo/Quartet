"""The assembler against words computed by hand from the table of section 4 of the specification."""

import json
import os
import subprocess
import sys

import pytest

from conftest import SW
from quartet import isa
from quartet.asm import assemble

# Bits 15:12 op, then as the table says. d is bits 11:9 and s is bits 8:6.
# Pins to drive: uio0..7 = 0..7, uo0 8, uo1 9, uo4 10, uo5 11, uo6 12, uo7 13.
# Pins to read: uio0..7 = 0..7, ui3..ui7 = 8..12, LU.LINE3 13, LUX.LINE3 14, ZERO 15.
VECTORS = [
    # op 0
    ("nop", 0x0000),
    ("signal PAIR0", 0x0104),
    ("signal SELF0 | FARPAIR1", 0x0181),
    ("signal SELF1|PAIR1|FAR1|FARPAIR0", 0x016A),
    ("signal 0xFF", 0x01FF),
    ("signalx FAR0", 0x0310),
    ("notify 1", 0x0201),
    ("notify 3", 0x0203),
    # op 1 and 2
    ("ldi r0, 0", 0x1000),
    ("ldi r3, 0xAB", 0x16AB),
    ("ldi osr, 255", 0x1CFF),
    ("ldih r3, 0xCD", 0x17CD),
    ("ldih isr, 0b101", 0x1F05),
    ("addi r1, 5", 0x2205),
    ("addi r7, -1", 0x2EFF),
    ("addi r0, -128", 0x2080),
    ("addi r0, 127", 0x207F),
    ("andi r2, 0x0F", 0x250F),
    ("andi r7, 255", 0x2FFF),
    # op 3
    ("add r1, r2", 0x3280),
    ("sub r3, r4", 0x3701),
    ("and r5, r6", 0x3B82),
    ("or r7, r0", 0x3E03),
    ("xor r0, r1", 0x3044),
    ("not r2, r3", 0x34C5),
    ("shl r4, r5", 0x3946),
    ("shr r6, r7", 0x3DC7),
    ("mov r1, r7", 0x33C8),
    ("mov osr, isr", 0x3DC8),
    ("swap r2, r1", 0x3449),
    ("par r3, r2", 0x368A),
    ("now r4", 0x380B),
    ("nowh r5", 0x3A0C),
    ("cmp r6, r5", 0x3D4D),
    ("own r7, r1", 0x3E4E),
    ("ror4 r1, r2", 0x328F),
    ("li r3, 0xAB", 0x16AB),
    # op 4, 5 and E: distance from the instruction, here at address 0
    ("jmp 0", 0x4000),
    ("bz 1", 0x4201),
    ("bnz -1", 0x45FF),
    ("bn 2", 0x4602),
    ("bnn -2", 0x49FE),
    ("bdue 255", 0x4AFF),
    ("bndue -256", 0x4D00),
    ("jr r5", 0x4F40),
    ("jr r2", 0x4E80),
    ("ret", 0x4F40),
    ("djnz r1, -2", 0x53FE),
    ("djnz r7, 3", 0x5E03),
    ("jal r3, 4", 0xE604),
    ("jal r0, -1", 0xE1FF),
    ("call 1", 0xEA01),
    # op 6: pppp m t c q kkkk
    ("out uio3", 0x6300),
    ("out uo4", 0x6A00),
    ("out uo4, msb", 0x6A80),
    ("out uo4, t", 0x6A40),
    ("out uo4, msb, t", 0x6AC0),
    ("out uo4, t, msb", 0x6AC0),
    ("out uio0, x4", 0x6010),
    ("out uo0, clk=uo7", 0x682D),
    ("out uio4, msb, x4, clk=uio1", 0x64B1),
    ("out uo7, clk = uio0", 0x6D20),
    # op 7: pppp m - c q kkkk
    ("in uio2", 0x7200),
    ("in ui3", 0x7800),
    ("in ui7, msb", 0x7C80),
    ("in uio4, x4", 0x7410),
    ("in uio1, clk=uio0", 0x7120),
    ("in uio1, msb, x4, clk=uo0", 0x71B8),
    ("in LU.LINE3", 0x7D00),
    ("in LUX.LINE3", 0x7E00),
    ("in ZERO", 0x7F00),
    # op 8: pppp v e t x kkkk
    ("hi uio0", 0x80C0),
    ("lo uio0", 0x8040),
    ("z uio0", 0x8080),
    ("hi uo4, t", 0x8AE0),
    ("lo uo4, t", 0x8A60),
    ("z uio5, t", 0x85A0),
    ("hi uio0, pair=uio1", 0x80D1),
    ("lo uio6, pair=uio7", 0x8657),
    ("z uio2, pair=uio3", 0x8293),
    ("hi uo1, pair=uo1", 0x89D9),
    # op 9: pppp v w o
    ("waitp ui3, 1", 0x9880),
    ("waitp uio0, 0", 0x9000),
    ("waitp uio7, 1, to", 0x97C0),
    ("waitp LU.LINE3, 0, to", 0x9D40),
    ("tstp uio2, 1", 0x92A0),
    ("tstp ui4, 0", 0x9920),
    # op A
    ("waitt r0", 0xA000),
    ("waitt r2", 0xA400),
    ("sync r1", 0xA280),
    ("at r3", 0xA700),
    # op B and C: d, s, imm6
    ("ld r0, [r4+3]", 0xB103),
    ("ld r1, [r0]", 0xB200),
    ("ld r0, [ r5 + 60 + 3 ]", 0xB17F),
    ("st r2, [r5+63]", 0xC57F),
    ("ld r0, [0]", 0xB180),
    ("st r3, [5]", 0xC785),
    ("ld r1, LU.RXD", 0xB3C2),
    ("ld r1, LU.CAP", 0xB3C6),
    ("st r2, LU.DIV", 0xC5C6),
    ("st r2, LU.MID", 0xC5CF),
    ("st r2, LUX.MID", 0xC5DF),
    ("st r2, LU.TXD", 0xC5C0),
    ("st r2, LUX.CTRL", 0xC5D5),
    ("ld r4, SYS.PINS", 0xB9EB),
    ("st r0, SYS.PORT", 0xC1EC),
    ("st r0, SYS.PORTZ", 0xC1ED),
    ("ld r5, PAIR.3", 0xBBF3),
    ("st r7, PAIR.15", 0xCFFF),
    # op D
    ("cmpi r2, 7", 0xD407),
    ("cmpi r0, 255", 0xD0FF),
    ("tsti r2, 0x80", 0xD580),
    # op F: g o h w mask8
    ("waite MAIL0", 0xF001),
    ("waite MAIL1", 0xF002),
    ("waite MAIL0 | MAIL1, to", 0xF103),
    ("waite LU.TXE", 0xF201),
    ("waite LU.RXF, get", 0xFA02),
    ("waite LUX.TXE | LU.EV1, to, get", 0xFB18),
    ("waite LUX.RXF|LUX.EV0|LUX.EV1", 0xF2E0),
    ("waite 0, to", 0xF100),
    ("teste MAIL1", 0xF402),
    ("teste LU.EV0 | LUX.EV1, get", 0xFE84),
    # data in the program
    (".word 0xBEEF", 0xBEEF),
    (".word -1", 0xFFFF),
]


@pytest.mark.parametrize("source, word", VECTORS, ids=[source for source, _ in VECTORS])
def test_word(source, word):
    assert assemble(source + "\n").words == [word]


def test_vectors_use_every_instruction_and_option():
    used = {source.split()[0] for source, _ in VECTORS}
    assert set(isa.INSTRUCTIONS) | set(isa.PSEUDO) <= used
    for name, (_, _, _, options, _) in isa.INSTRUCTIONS.items():
        for option in options:
            assert any(source.split()[0] == name and option in source.split(" ", 1)[1] for source, _ in VECTORS), \
                (name, option)


SPEC_EXAMPLE = """
.equ  BAUD_DIV, 520          ; constant
.pin  TX, uo4                ; names of pins
.data 0, BAUD_DIV            ; initial content of word 0 of the page of the thread
start:
   ld    r0, [0]
   sync  r0
   lo    TX, t               ; options after the operands
   waitt r0
"""


def test_example_of_the_specification():
    result = assemble(SPEC_EXAMPLE)
    assert result.words == [0xB180, 0xA080, 0x8A60, 0xA000]
    assert result.data == {0: 520}
    assert result.pins == {"uo4": {"names": ["TX"], "drive": ["lo"], "read": []}}
    assert result.names["start"] == {"kind": "label", "value": 0, "line": 5, "outside": False}
    assert result.names["BAUD_DIV"]["value"] == 520
    assert result.names["TX"]["value"] == "uo4"
    assert result.lines == [6, 7, 8, 9]
    assert [w.key for w in result.warnings] == ["falls_off"]
    assert "000  B180          6     ld    r0, [0]" in result.listing


def test_definitions_from_outside_replace_those_of_the_source():
    result = assemble(SPEC_EXAMPLE, defines={"BAUD_DIV": "100*2"}, pins={"TX": "uio3"})
    assert result.data == {0: 200}
    assert result.words[2] == 0x8360
    assert result.names["BAUD_DIV"]["outside"] and result.names["TX"]["outside"]


def test_definitions_that_the_source_only_uses():
    result = assemble("ldi r0, N\n hi LED\n jmp 0\n", defines={"N": 7}, pins={"LED": "uo0"})
    assert result.words == [0x1007, 0x88C0, 0x41FE]
    assert not result.warnings


@pytest.mark.parametrize("expression, value", [
    ("1 + 2 * 3", 7), ("(1 + 2) * 3", 9), ("1 << 4 | 1", 17), ("0xF0 >> 4 & 0x7", 7), ("7 / 2", 3),
    ("100 - 10 - 1", 89), ("-(-5)", 5), ("+3", 3), ("0x1F & 0b11", 3), ("1 | 2 & 3 << 1", 3), ("(-7) / 2 + 10", 7),
])
def test_expressions(expression, value):
    assert assemble(".equ X, %s\nldi r0, X\njmp 0\n" % expression).words[0] == 0x1000 | value


def test_names_can_be_used_before_they_are_defined():
    result = assemble("ldi r0, END\n ldi r1, B\n jmp 0\nEND:\n nop\n jmp END\n.equ B, A + 1\n.equ A, END * 2\n")
    assert result.words == [0x1003, 0x1207, 0x41FE, 0x0000, 0x41FF]


def test_labels_forwards_backwards_and_on_their_own_line():
    result = assemble("a: b:\n bz c\n djnz r0, a\nc: jmp b\n")
    assert result.words == [0x4202, 0x51FF, 0x41FE]
    assert [w.key for w in result.warnings] == []


def test_data_words():
    result = assemble(".data 0, -1\n.data 255, 0xFFFF\n.data 1+1, -32768\njmp 0\n")
    assert result.data == {0: 0xFFFF, 255: 0xFFFF, 2: 0x8000}
    assert result.data_hex() == "@00 FFFF\n@02 8000\n@FF FFFF\n"
    assert result.words_hex() == "4000\n"


def test_pins_of_every_use():
    result = assemble(".pin CLK, uio1\n out uio0, clk=CLK\n waitp CLK, 1\n in uio4, x4\n lo uo0, pair=uo1\n jmp 0\n")
    assert result.pins["uio0"]["drive"] == ["out"]
    assert result.pins["uio1"] == {"names": ["CLK"], "drive": ["out"], "read": ["waitp"]}
    assert result.pins["uio7"]["read"] == ["in"]
    assert result.pins["uo1"]["drive"] == ["lo"]
    assert "uio1" in result.report() and "driven by out; read by waitp (CLK)" in result.report()


@pytest.mark.parametrize("value, words", [
    ("0", [0x1200]), ("255", [0x12FF]), ("256", [0x1200, 0x1301]), ("520", [0x1208, 0x1302]),
    ("0xFFFF", [0x12FF, 0x13FF]), ("-1", [0x12FF, 0x13FF]), ("-32768", [0x1200, 0x1380]),
])
def test_li_takes_one_word_or_two(value, words):
    assert assemble("li r1, %s\n" % value).words == words


def test_li_moves_the_labels_after_it():
    result = assemble("bz end\n li r0, 1000\n end: jmp end\n")
    assert result.words == [0x4203, 0x10E8, 0x1103, 0x4000]
    assert result.names["end"]["value"] == 3
    assert result.lines == [1, 2, 2, 3]
    assert "001  10E8 1103     2  " in result.listing and len(result.listing.splitlines()) == 3


def test_li_of_a_value_that_depends_on_its_own_size():
    # One word would put END at 3 and give 300, which needs two; then END is 4 and the value is 400 = 0x190.
    result = assemble("li r0, END * 100\n nop\n nop\n END: jmp END\n")
    assert result.words == [0x1090, 0x1101, 0x0000, 0x0000, 0x4000]
    # The second li grows first, which pushes the value of the first one over 255.
    result = assemble("li r0, E + 253\n li r1, E + 300\n E: jmp E\n")
    assert result.words == [0x1001, 0x1101, 0x1230, 0x1301, 0x4000]


def test_li_with_a_constant_from_outside():
    assert assemble("li r0, N\n", defines={"N": 300}).words == [0x102C, 0x1101]


def command(tmp_path, *arguments):
    environment = dict(os.environ, PYTHONPATH=SW, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", "quartet.asm", *arguments], cwd=tmp_path, env=environment,
                          capture_output=True, text=True)


def test_command(tmp_path):
    (tmp_path / "a.s").write_text(SPEC_EXAMPLE)
    plain = command(tmp_path, "a.s")
    assert plain.returncode == 0 and "Data page" in plain.stdout and "a.s:9: warning:" in plain.stderr
    written = command(tmp_path, "a.s", "-D", "BAUD_DIV=10", "--pin", "TX=uio0", "-o", "a.hex", "--data", "d.hex",
                      "--json", "a.json", "--list", "a.lst")
    assert written.returncode == 0 and written.stdout == ""
    assert (tmp_path / "a.hex").read_text() == "B180\nA080\n8060\nA000\n"
    assert (tmp_path / "d.hex").read_text() == "@00 000A\n"
    assert json.loads((tmp_path / "a.json").read_text())["data"] == {"0": 10}
    assert "Names" in (tmp_path / "a.lst").read_text()


def test_command_errors(tmp_path):
    (tmp_path / "bad.s").write_text("nop\n addi r0, 200\n")
    failed = command(tmp_path, "bad.s", "-o", "bad.hex")
    assert failed.returncode == 1 and "bad.s:2: error: `addi` takes -128 to 127, not 200" in failed.stderr
    assert not (tmp_path / "bad.hex").exists()
    assert command(tmp_path, "missing.s").returncode == 1
    assert command(tmp_path, "bad.s", "-D", "X").returncode == 2
