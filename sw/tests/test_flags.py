"""Tests for quartet.flags: one small program for each rule (good and bad side), plus target_unit.s and CLI."""

from pathlib import Path
import pytest

from quartet import asm, flags, isa

ROOT = Path(__file__).resolve().parents[2]


def check(source, **kwargs):
    return flags.analyse(source, **kwargs)


# ---------------------------------------------------------------------------
# Rule 1: every tracked flag is old at start; TXE is not tracked
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("flag", flags.FLAGS)
def test_rule1_all_tracked_flags_old_at_start(flag):
    res = check("waite %s\nend: jmp end\n" % flag)
    assert not res.good()
    assert len(res.findings) == 1
    assert res.findings[0].flags == (flag,)
    assert res.findings[0].line == 1
    assert res.findings[0].path == (1,)
    assert "throw it away first: `teste %s`" % flag in res.report()


def test_rule1_txe_and_empty_and_unreachable_clean():
    assert check("waite LU.TXE\nwaite LUX.TXE\nwaite 0\nend: jmp end\n").good()
    assert check("; nothing here\n").good()
    assert check("end: jmp end\ndead: waite LU.EV0\n").good()


# ---------------------------------------------------------------------------
# Rule 2: waite and teste clear every flag in their mask
# ---------------------------------------------------------------------------
def test_rule2_teste_and_waite_clear_mask():
    good = """
        teste LU.EV0 | LU.EV1
        waite LU.EV0 | LU.EV1, get
        tsti r7, 4
    end: jmp end
    """
    assert check(good).good()

    # Partial clear: LU.EV1 remains old; second waite is clean because first waite cleared LU.EV1.
    bad = """
        teste LU.EV0
        waite LU.EV0 | LU.EV1
        waite LU.EV0 | LU.EV1
    end: jmp end
    """
    res = check(bad)
    assert not res.good()
    assert len(res.findings) == 1
    assert res.findings[0].line == 3
    assert res.findings[0].flags == ("LU.EV1",)
    assert res.findings[0].path == (2, 3)

    # Clearing LU does not clear LUX.
    cross = """
        teste LU.EV0
        waite LUX.EV0
    end: jmp end
    """
    res = check(cross)
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LUX.EV0",)


# ---------------------------------------------------------------------------
# Rule 3: reading LU.RXD / LUX.RXD clears RXF of that unit only
# ---------------------------------------------------------------------------
def test_rule3_rxd_read_clears_rxf_good():
    good = """
        ld r0, LU.RXD
        waite LU.RXF
        ld r0, LUX.RXD
        waite LUX.RXF
    end: jmp end
    """
    assert check(good).good()


def test_rule3_rxd_wrong_unit_or_other_access_bad():
    # Reading LU.RXD does not clear LUX.RXF or LU.EV0.
    res = check("ld r0, LU.RXD\nwaite LUX.RXF | LU.EV0\nend: jmp end\n")
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LU.EV0", "LUX.RXF")

    # Reading RXS/STAT or storing to CTRL/RXD does not clear LU.RXF.
    res = check("""
        ld r0, LU.RXS
        ld r0, LU.STAT
        st r0, LU.CTRL
        st r0, LU.RXD
        waite LU.RXF
    end: jmp end
    """)
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LU.RXF",)


# ---------------------------------------------------------------------------
# Rule 4: branches, join, call, ret, known and unknown jr
# ---------------------------------------------------------------------------
def test_rule4_branch_join_good_and_bad():
    good = """
        tsti r0, 1
        bz other
        teste LU.EV0
        jmp join
    other:
        teste LU.EV0
    join:
        waite LU.EV0
    end: jmp end
    """
    assert check(good).good()

    bad = """
        tsti r0, 1
        bz other
        teste LU.EV0
        jmp join
    other:
        nop
    join:
        waite LU.EV0
    end: jmp end
    """
    res = check(bad)
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LU.EV0",)
    # Shortest path keeping LU.EV0 old goes through `other` (lines 2, 3, 7, 9).
    assert res.findings[0].path == (2, 3, 7, 9)


def test_rule4_branch_split_different_flags():
    # One branch clears EV0, the other clears EV1: no single path keeps both old.
    src = """
        tsti r0, 1
        bz other
        teste LU.EV0
        jmp join
    other:
        teste LU.EV1
    join:
        waite LU.EV0 | LU.EV1
    end: jmp end
    """
    res = check(src)
    assert len(res.findings) == 1
    finding = res.findings[0]
    assert finding.flags == ("LU.EV0", "LU.EV1")
    assert finding.path is None
    assert finding.flag_paths["LU.EV0"] == (2, 3, 7, 9)
    assert finding.flag_paths["LU.EV1"] == (2, 3, 4, 5, 9)


def test_rule4_call_ret_context_sensitive():
    # Helper called before and after clearing EV0: call 1 must not leak old EV0 to call 2.
    good = """
        call helper
        teste LU.EV0
        call helper
        waite LU.EV0
    end: jmp end
    helper:
        nop
        ret
    """
    assert check(good).good()

    # Helper itself clears EV0.
    good_clear = """
        call clear_ev
        waite LU.EV0
    end: jmp end
    clear_ev:
        teste LU.EV0
        ret
    """
    assert check(good_clear).good()

    # Helper waits on EV0 before it was cleared.
    bad = """
        call wait_ev
    end: jmp end
    wait_ev:
        waite LU.EV0
        ret
    """
    res = check(bad)
    assert len(res.findings) == 1
    assert res.findings[0].line == 5
    assert res.findings[0].path == (2, 5)


def test_rule4_jr_known_and_unknown():
    # Known jr target via `li`.
    good = """
        teste LU.EV0
        li r1, target
        jr r1
    target:
        waite LU.EV0
    end: jmp end
    """
    res = check(good)
    assert res.good()
    assert not res.unknown_jumps

    # Unknown jr target: falls back to every place after a `call` and reports the unknown jump.
    bad = """
        call sub
        waite LU.EV0
    end: jmp end
    sub:
        ld r5, [0]
        ret
    """
    res = check(bad)
    assert not res.good()
    assert len(res.findings) == 1
    assert res.findings[0].line == 3
    assert len(res.unknown_jumps) == 1
    assert res.unknown_jumps[0].line == 7
    assert "not known" in res.report()


def test_rule4_djnz_loop_back_edge():
    # First turn reads z from teste on the back-edge of djnz.
    src = """
        ldi r1, 2
    loop:
        bz done
        teste LU.EV0
        djnz r1, loop
    done:
        jmp done
    """
    res = check(src)
    assert len(res.findings) == 1
    assert res.findings[0].line == 5
    assert res.findings[0].flags == ("LU.EV0",)


# ---------------------------------------------------------------------------
# SYS.FLAGS direct and indirect reads
# ---------------------------------------------------------------------------
def test_sys_flags_direct_good_and_bad():
    # Direct read when value is used: reports all remaining old flags, clears nothing.
    bad = """
        teste MAIL0 | MAIL1
        ld r0, SYS.FLAGS
        mov r1, r0
        ld r2, SYS.FLAGS
        mov r3, r2
    end: jmp end
    """
    res = check(bad)
    assert len(res.findings) == 2
    assert res.findings[0].line == 3
    assert res.findings[1].line == 5
    expected = ("LU.RXF", "LU.EV0", "LU.EV1", "LUX.RXF", "LUX.EV0", "LUX.EV1")
    assert res.findings[0].flags == expected
    assert res.findings[1].flags == expected

    # Unused read of SYS.FLAGS is clean.
    unused = """
        ld r0, SYS.FLAGS
        ldi r0, 0
        mov r1, r0
    end: jmp end
    """
    assert check(unused).good()

    # All tracked flags cleared before read: clean.
    cleared = """
        teste MAIL0 | MAIL1
        teste LU.RXF | LU.EV0 | LU.EV1 | LUX.RXF | LUX.EV0 | LUX.EV1
        ld r0, SYS.FLAGS
        mov r1, r0
    end: jmp end
    """
    assert check(cleared).good()

    # Both mailbox and LU flags old: suggestion splits into two valid `teste` instructions.
    both = "ld r0, SYS.FLAGS\nmov r1, r0\nend: jmp end\n"
    rep = check(both).report()
    assert "`teste MAIL0 | MAIL1` and `teste LU.RXF" in rep


def test_sys_flags_indirect_known_and_unknown_and_data_page():
    # Known indirect hit: li r1, 1536; ld r0, [r1+4].
    hit = """
        li r1, 1536
        ld r0, [r1+4]
        mov r2, r0
    end: jmp end
    """
    res = check(hit)
    assert len(res.findings) == 1
    assert res.findings[0].line == 3
    assert res.findings[0].flags == flags.FLAGS
    assert not res.unknown_loads

    # Known indirect hit after addi.
    hit_add = """
        li r1, 0x600
        addi r1, 4
        ld r0, [r1]
        mov r2, r0
    end: jmp end
    """
    assert len(check(hit_add).findings) == 1

    # Known indirect non-SYS.FLAGS read (SYS.TIMEL = 0x609, LU0.RXD = 0x402): clean, no note.
    clean = """
        li r1, 0x600
        ld r0, [r1+9]
        li r2, 0x400
        ld r3, [r2+2]
        add r0, r3
    end: jmp end
    """
    res_clean = check(clean)
    assert res_clean.good()
    assert not res_clean.unknown_loads

    # Data-page indirect loads (`own`, `ld r1, [0]`): clean, no note noise.
    data_page = """
        own r1, r2
        ld r0, [r1]
        ld r3, [0]
        ld r4, [r3+4]
        add r0, r4
    end: jmp end
    """
    res_data = check(data_page)
    assert res_data.good()
    assert not res_data.unknown_loads

    # Unknown SYS-space base: emits a note without failing exit code.
    unk_sys = """
        ld r1, [0]
        ldih r1, 6
        ld r0, [r1]
        mov r2, r0
    end: jmp end
    """
    res_unk = check(unk_sys)
    assert res_unk.good()
    assert len(res_unk.unknown_loads) == 1
    assert res_unk.unknown_loads[0].line == 4
    assert "SYS.FLAGS" in res_unk.report()


# ---------------------------------------------------------------------------
# Rule 5: result used on teste vs throwaway teste; waite always counts
# ---------------------------------------------------------------------------
def test_rule5_teste_unused_good():
    # z and n overwritten before read; r7 not written without `get`.
    good_no_get = """
        teste LU.EV0
        mov r1, r7
        cmpi r0, 0
        bz end
    end: jmp end
    """
    assert check(good_no_get).good()

    # With `get`, z, n and r7 are all overwritten before any read.
    good_with_get = """
        teste LU.EV0, get
        ldi r7, 0
        addi r0, 1
        mov r1, r7
        bz end
    end: jmp end
    """
    assert check(good_with_get).good()


@pytest.mark.parametrize("tail", [
    "bz end",
    "bnz end",
    "bn end",
    "bnn end",
    "mov r0, r1\ndjnz r2, end\nbz end",
])
def test_rule5_teste_zn_used_bad(tail):
    res = check("teste LU.EV0\n%s\nend: jmp end\n" % tail)
    assert len(res.findings) == 1
    assert res.findings[0].line == 1
    assert res.findings[0].flags == ("LU.EV0",)


@pytest.mark.parametrize("tail", [
    "cmpi r0, 0\nmov r1, r7",
    "cmpi r0, 0\ntsti r7, 4",
    "cmpi r0, 0\nldih r7, 1",
    "cmpi r0, 0\nst r7, [0]",
    "cmpi r0, 0\nin uio0",
])
def test_rule5_teste_get_r7_used_bad(tail):
    res = check("teste LU.EV0, get\n%s\nend: jmp end\n" % tail)
    assert len(res.findings) == 1
    assert res.findings[0].line == 1
    assert res.findings[0].flags == ("LU.EV0",)


def test_rule5_waite_without_used_result_still_bad():
    res = check("waite LU.EV0\ncmpi r0, 0\nend: jmp end\n")
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LU.EV0",)

    res_to = check("ldi r0, 10\nsync r0\nwaite LU.EV0, to\ncmpi r0, 0\nend: jmp end\n")
    assert len(res_to.findings) == 1
    assert res_to.findings[0].flags == ("LU.EV0",)


# ---------------------------------------------------------------------------
# Rule 6: acceptances `;! old FLAGS: reason`
# ---------------------------------------------------------------------------
def test_rule6_acceptance_good():
    src = """
        waite LU.EV0 ;! old LU.EV0: the host clears it before the start
    end: jmp end
    """
    res = check(src)
    assert res.good()
    assert len(res.accepted) == 1
    assert "accepted old LU.EV0: the host clears it before the start" in res.report()


def test_rule6_acceptance_partial_leaves_other_flag_open():
    src = """
        waite LU.EV0 | LU.EV1 ;! old LU.EV0: host clears EV0
    end: jmp end
    """
    res = check(src)
    assert not res.good()
    assert not res.errors
    assert len(res.accepted) == 1
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LU.EV1",)


@pytest.mark.parametrize("src", [
    "waite LU.EV0 ;! old LU.EV0\nend: jmp end\n",
    "waite LU.EV0 ;! old LU.EV0:   \nend: jmp end\n",
    "waite LU.EV0 ;! LU.EV0: missing old\nend: jmp end\n",
    "waite LU.EV0 ;! old LU.TXE: untracked\nend: jmp end\n",
    "teste LU.EV0\nwaite LU.EV0 ;! old LU.EV0: already cleared\nend: jmp end\n",
    "waite LU.EV0 ;! old LU.EV1: wrong flag\nend: jmp end\n",
    "teste LU.EV0 ;! old LU.EV0: throwaway test\nend: jmp end\n",
    "nop ;! old LU.EV0: not a wait\nend: jmp end\n",
    "end: jmp end\ndead: waite LU.EV0 ;! old LU.EV0: unreachable\n",
])
def test_rule6_acceptance_errors(src):
    res = check(src)
    assert not res.good()
    assert res.errors


# ---------------------------------------------------------------------------
# Works on assembled words (.word) and target_unit.s and CLI
# ---------------------------------------------------------------------------
def test_works_on_assembled_words():
    word_waite_ev0 = isa.encode("waite", (1 << 8 | 1 << 2,))
    res = check(".word 0x%04X\nend: jmp end\n" % word_waite_ev0)
    assert len(res.findings) == 1
    assert res.findings[0].flags == ("LU.EV0",)

    # Direct analyse_words without source text.
    a = asm.assemble("teste MAIL0\nwaite MAIL0\nend: jmp end\n")
    assert flags.analyse_words(a.words, a.lines).good()


def test_target_unit_and_its_old_copy():
    """This program had the fault: a START from the time when its thread was stopped. Without the line that corrects it, it is found."""
    path = ROOT / "examples/i2c/target_unit.s"
    assert flags.analyse_file(path).good()

    old = path.read_text(encoding="utf-8").splitlines(keepends=True)
    sleep = next(i for i, text in enumerate(old) if text.startswith("sleep:"))
    assert old.pop(sleep - 1).startswith("        teste LU.EV0 | LU.EV1")
    res = flags.analyse("".join(old), "target_unit_old.s")
    assert len(res.findings) == 1
    finding = res.findings[0]
    assert old[finding.line - 1].startswith("sleep:")
    assert finding.flags == ("LU.EV0", "LU.EV1")
    assert "throw it away first: `teste LU.EV0 | LU.EV1`" in res.report()


def test_cli_exit_codes_and_options(tmp_path, capsys):
    prog = tmp_path / "prog.s"
    prog.write_text("ldi r0, VAL\nwaitp P, 1\nwaite LU.EV0\nend: jmp end\n", encoding="utf-8")
    rc = flags.main([str(prog), "-D", "VAL=3", "--pin", "P=uio0"])
    assert rc == 1
    assert "LU.EV0" in capsys.readouterr().out

    prog.write_text("ldi r0, VAL\nwaitp P, 1\nteste LU.EV0\nwaite LU.EV0\nend: jmp end\n", encoding="utf-8")
    rc = flags.main([str(prog), "-D", "VAL=3", "--pin", "P=uio0"])
    assert rc == 0
    assert capsys.readouterr().out == ""
