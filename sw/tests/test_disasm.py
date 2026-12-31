"""All 65,536 words through the disassembler and back."""

import pytest

from quartet import disasm
from quartet.asm import assemble

# Words that have a mnemonic, counted by hand from the table of section 4. The rest come out as .word.
PARTS = (
    1 + 256 + 4 + 256,                  # op 0: nop, signal, notify, signalx
    8 * 2 * 256,                        # ldi, ldih
    8 * 2 * 256,                        # addi, andi
    14 * 64 + 2 * 8,                    # op 3: fourteen with d and s; now and nowh with d
    7 * 512 + 8,                        # seven jumps with a distance, jr
    8 * 512,                            # djnz
    14 * 2 * (1 + 2 * 15),              # out: 14 pins, msb, and timed, or x4 and a clock (none or one of 14)
    16 * 2 * 2 * 15,                    # in: 16 pins, msb, x4, clock
    14 * 3 * (1 + 15),                  # hi lo z: timed, or a pair (none or one of 14)
    16 * 2 * 2 + 16 * 2,                # waitp with and without to; tstp
    3 * 8,                              # waitt, sync, at
    8 * (7 * 64 + 16 + 16 + 14 + 16),   # ld: six bases and the page, then LU, LUX, SYS (0 to 13), PAIR
    8 * (7 * 64 + 16 + 16 + 14 + 16),   # st
    8 * 2 * 256,                        # cmpi, tsti
    8 * 512,                            # jal
    (2 * 2 + 2) * (255 + 4),            # waite (to, get) and teste (get): unit masks but 0, mailbox masks
)
CANONICAL = 37835


def test_the_count():
    assert sum(PARTS) == CANONICAL


def test_every_word_alone():
    mnemonics = 0
    for word in range(0x10000):
        line = disasm.disassemble_word(word)
        mnemonics += not line.startswith(".word")
        assert assemble(line + "\n").words == [word], (hex(word), line)
    assert mnemonics == CANONICAL


@pytest.mark.parametrize("step", [1, 40503])
def test_every_word_in_programs(step):
    """In whole programs, with labels. 40503 is odd: it visits every word, in another order."""
    words = [(i * step) & 0xFFFF for i in range(0x10000)]
    for start in range(0, 0x10000, 1024):
        chunk = words[start:start + 1024]
        assert assemble(disasm.disassemble(chunk)).words == chunk, start


def test_readable_output():
    words = assemble("a: hi uo0, t\n waitt r0\n djnz r1, a\n call b\n jmp 9\nb: ret\n").words
    assert disasm.disassemble(words).split("\n") == [
        "L000:", "        hi      uo0, t", "        waitt   r0", "        djnz    r1, L000",
        "        call    L005", "        jmp     9", "L005:", "        ret", ""]


def test_a_label_after_the_last_word():
    text = disasm.disassemble([0x4001])
    assert text == "        jmp     L001\nL001:\n"
    assert assemble(text).words == [0x4001]


def test_words_without_a_mnemonic_say_why():
    assert "level 0 and released" in disasm.disassemble_word(0x8000)
    assert "illegal" in disasm.disassemble_word(0x0400) and "illegal" in disasm.disassemble_word(0xA180)
    assert "nop with ignored bits" in disasm.disassemble_word(0x0001)


def test_offset_six_and_the_names_of_the_masks():
    assert disasm.disassemble_word(0xB3C6) == "ld      r1, LU.CAP"
    assert disasm.disassemble_word(0xC5C6) == "st      r2, LU.DIV"
    assert disasm.disassemble_word(0x0181) == "signal  SELF0 | FARPAIR1"
    assert disasm.disassemble_word(0xB1EE).startswith(".word")      # SYS offset 14: no register


def test_command_and_hex_files(tmp_path, capsys):
    path = tmp_path / "p.hex"
    path.write_text("// comment\n88C0 41FF  ; two words\n")
    assert disasm.main([str(path)]) == 0
    assert assemble(capsys.readouterr().out).words == [0x88C0, 0x41FF]
    for content in ("xyz\n", "10000\n"):
        path.write_text(content)
        assert disasm.main([str(path)]) == 1
        assert "line 1" in capsys.readouterr().err
    with pytest.raises(ValueError):
        disasm.disassemble([0x10000])
