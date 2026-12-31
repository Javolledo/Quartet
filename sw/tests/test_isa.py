"""isa.py against the package of the hardware, and the MicroPython part of the library."""

import ast
import os
import re

import pytest

from conftest import SW
from quartet import isa

PACKAGE = os.path.join(SW, "..", "src", "quartet_pkg.sv")


def package_values():
    with open(PACKAGE, encoding="utf-8") as handle:
        text = handle.read()
    values = {}
    for name, value in re.findall(r"localparam[^;=]*?\b(\w+)\s*=\s*([^;]+);", text):
        number = re.fullmatch(r"\s*(?:\d+)?'([hdb])([0-9A-Fa-f_]+)\s*|\s*(\d+)\s*", value)
        if number:
            base = {"h": 16, "d": 10, "b": 2, None: 10}[number.group(1)]
            values[name] = int(number.group(2) or number.group(3), base)
    return values


def test_same_numbers_as_the_hardware():
    pkg = package_values()
    op = {name: match >> 12 for name, (match, *_) in isa.INSTRUCTIONS.items()}
    for constant, name in (("OP_LDI", "ldi"), ("OP_ADDI", "addi"), ("OP_ALU", "add"), ("OP_JUMP", "jmp"),
                           ("OP_DJNZ", "djnz"), ("OP_OUT", "out"), ("OP_IN", "in"), ("OP_PIN", "hi"),
                           ("OP_WAITP", "waitp"), ("OP_TIME", "waitt"), ("OP_LD", "ld"), ("OP_ST", "st"),
                           ("OP_CMPI", "cmpi"), ("OP_JAL", "jal"), ("OP_WAITE", "waite"), ("OP_CTRL", "nop")):
        assert op[name] == pkg[constant], constant
    for name in ("nop", "signal", "notify", "signalx"):
        assert isa.INSTRUCTIONS[name][0] >> 8 & 0xF == pkg["CTRL_" + name.upper()]
    for name in ("add", "sub", "and", "or", "xor", "not", "shl", "shr", "mov", "swap", "par", "now", "nowh", "cmp",
                 "own", "ror4"):
        assert isa.INSTRUCTIONS[name][0] & 0xF == pkg["FN_" + name.upper()]
    for name, constant in (("jmp", "ALWAYS"), ("bz", "Z"), ("bnz", "NOT_Z"), ("bn", "N"), ("bnn", "NOT_N"),
                           ("bdue", "DUE"), ("bndue", "NOT_DUE"), ("jr", "REG")):
        assert isa.INSTRUCTIONS[name][0] >> 9 & 7 == pkg["JUMP_" + constant]
    for name in ("waitt", "sync", "at"):
        assert isa.INSTRUCTIONS[name][0] >> 7 & 3 == pkg["TIME_" + name.upper()]
    for name in isa.SYS_REGS:
        if "SYS_" + name in pkg:                    # the package names only PC0 of the four, and no empty offset
            assert isa.SYS_REGS.index(name) == pkg["SYS_" + name]
    assert [isa.SYS_REGS.index("PC%d" % t) - pkg["SYS_PC0"] for t in range(4)] == [0, 1, 2, 3]
    assert set(n[4:] for n in pkg if n.startswith("SYS_")) <= set(isa.SYS_REGS)
    assert set(n[3:] for n in pkg if n.startswith("LU_")) == set(isa.LU_REGS) | {"CAP", "CFG"}
    assert isa.LU_CAP == pkg["LU_CAP"]
    assert (isa.PIN_LEVEL, isa.PIN_ENABLE) == (1 << pkg["PIN_LEVEL"], 1 << pkg["PIN_ENABLE"])
    for name in isa.LU_REGS:
        assert isa.LU_REGS.index(name) == pkg["LU_" + name]
    assert isa.LU_CFG == pkg["LU_CFG"]
    for name in ("ID", "SIZE", "SUM", "HERR", "PIN0"):
        assert getattr(isa, "CHIP_" + name) == pkg["CHIP_" + name]
    assert (isa.CHIP, isa.ID_VALUE) == (pkg["CHIP"], pkg["ID_VALUE"])
    assert (isa.ADDR_LU[0] >> 8, isa.ADDR_LU[1] >> 8, isa.ADDR_SYS >> 8) == (pkg["PAGE_LU0"], pkg["PAGE_LU1"],
                                                                              pkg["PAGE_SYS"])
    assert isa.ADDR_PROG >> 10 == pkg["SPACE_PROG"] and isa.ADDR_DATA >> 10 == pkg["SPACE_DATA"]
    assert (isa.BASE_PAGE, isa.BASE_SHORT) == (pkg["REG_OSR"], pkg["REG_ISR"])
    assert (isa.N_THREAD, isa.N_LU, isa.N_BLOCK, isa.N_OUT) == (pkg["N_THREAD"], pkg["N_LU"], pkg["N_BLOCK"],
                                                                pkg["N_OUT"])
    for name, (h, bit) in isa.WAIT_FLAGS.items():
        if name.startswith("LU."):
            assert bit == pkg["FLAG_" + name[3:]]
    for bit, name in enumerate(isa.ERR_NAMES):
        assert bit == pkg["ERR_" + name.upper()]


def test_no_two_instructions_share_a_word():
    for word in range(0x10000):
        matches = [name for name, (match, select, *_) in isa.INSTRUCTIONS.items() if word & select == match]
        assert len(matches) <= 1, (hex(word), matches)


def test_encode_rejects_values_that_do_not_fit():
    with pytest.raises(ValueError):
        isa.encode("ldi", (0, 256))
    with pytest.raises(ValueError):
        isa.encode("add", (0,))
    with pytest.raises(ValueError):
        isa.encode("add", (0, 1), {"msb": True})


def test_usage_of_a_program():
    from quartet.asm import assemble
    result = assemble("out uio4, x4, clk=uo0\n in LUX.LINE3\n st r0, LU.TXD\n waite LUX.RXF\n signal PAIR1\n"
                      " signalx FARPAIR0\n st r1, SYS.PORTZ\n hi uio1, t\n ld r0, LU.RXD\n jmp 0\n")
    use = isa.usage(result.words)
    assert sorted(use["drive"]) == [1, 4, 5, 6, 7, 8]
    assert sorted(use["read"]) == [14]
    assert use["lu_own"] and use["lu_other"] and use["lu_read"] and use["lux_read"] and use["port"] and use["stores"]
    assert (use["signal"], use["signalx"]) == (0x08, 0x40)
    assert not use["pair_store"]
    assert isa.usage(assemble("st r0, PAIR.2\n").words)["pair_store"]
    assert not isa.usage(assemble("ld r0, PAIR.2\n").words)["pair_store"]


def test_pin_words_without_a_mnemonic_still_drive():
    """v = 0 and e = 0 is legal: pin 3 released at level 0; with x, pin k = 2 too; with t only the one pin."""
    assert sorted(isa.usage([0x8300])["drive"]) == [3]
    assert sorted(isa.usage([0x8312])["drive"]) == [2, 3]
    assert sorted(isa.usage([0x8332])["drive"]) == [3]


def test_the_two_illegal_encodings():
    """Op 0 with bits 11:8 above 3, and op A with bits 8:7 = 11."""
    assert sum(isa.illegal(word) for word in range(0x10000)) == 12 * 256 + 8 * 128
    assert all(isa.decode(word) is None for word in range(0x10000) if isa.illegal(word))


@pytest.mark.parametrize("module", ["__init__", "isa", "link", "board"])
def test_microcontroller_modules_stay_small_python(module):
    """No MicroPython here: at least no import that it does not have, no f-string and no match."""
    with open(os.path.join(SW, "quartet", module + ".py"), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    on_demand = {node for function in functions for node in ast.walk(function)
                 if isinstance(node, ast.ImportFrom) and node.module == "quartet.fabric"}     # only runs for fabric=
    for node in ast.walk(tree):
        if node in on_demand:
            continue
        assert not isinstance(node, (ast.JoinedStr, ast.Match))
        if isinstance(node, ast.Import):
            raise AssertionError("import " + node.names[0].name)
        if isinstance(node, ast.ImportFrom):
            assert node.module == "quartet" and all(alias.name in ("isa", "link") for alias in node.names)
