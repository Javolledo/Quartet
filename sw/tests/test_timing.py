"""The proof that a program is never late: one small program for each rule, with the times counted by hand from
docs/spec.md. verif/timing compares the analysis with the model of the chip."""

import random

import pytest

from quartet import timing
from quartet.timing import ACCEPTED, ASSUME, LATE, NEVER, OPEN, PROVED


def run(text, **defines):
    return timing.analyse(text, defines=defines)


def only(text, kind, **defines):
    """The last check of a kind."""
    return [check for check in run(text, **defines).checks.values() if check.kind == kind][-1]


UART = """
        li r0, BIT
next:   waite MAIL0
        ld osr, [1]
        sync r0
        lo uo4, t
        li r1, 8
bit:    waitt r0
        out uo4, t
        djnz r1, bit
        waitt r0
        hi uo4, t
        waitt r0
        waitt r0
        jmp next
"""


def test_uart_to_the_clock():
    assert run(UART, BIT=12).good()             # the loop has three instructions
    assert not run(UART, BIT=11).good()
    late = [check for check in run(UART, BIT=11).checks.values() if check.status == LATE and check.kind == "action"]
    assert late and all(check.example for check in late)


@pytest.mark.parametrize("between", [0, 1, 5])
def test_action_to_the_clock(between):
    text = "li r0, D\nsync r0\n" + "nop\n" * between + "hi uo4, t\nend: waitt r0\njmp end"
    time = 4 * (between + 1)
    assert only(text, "action", D=time).slack == 0
    assert only(text, "action", D=time + 7).slack == 7
    check = only(text, "action", D=time - 1)
    assert (check.status, check.slack, check.example.value) == (LATE, -1, 1)


def test_wait_ends_in_the_same_turn():
    # D = 3 at the first look: a thread that waited since long before would end in this turn, too.
    text = "li r0, D\nsync r0\nnop\nwaitt r0\nend: jmp end"
    assert only(text, "wait", D=5).slack == 0
    assert only(text, "wait", D=4).slack == -1


def test_deadline_moves_from_itself():
    # Each turn of the loop has 5 instructions, 20 clocks. The phase between turns and deadlines must not hide that.
    text = "li r0, D\nsync r0\nl: waitt r0\nnop\nnop\nnop\njmp l"
    assert only(text, "wait", D=20).status == PROVED
    assert only(text, "wait", D=19).status != PROVED


def test_numbers_of_16_bits():
    text = "li r0, D\nsync r0\nhi uo4, t\nend: jmp end"
    assert only(text, "action", D=32767).slack == 32763
    assert only(text, "action", D=32772).slack == 32768
    assert only(text, "action", D=32773).status == LATE             # already passed, says section 4
    text = "li r0, 100\nli r1, D\nsync r0\nwaitt r1\nhi uo4, t\nend: jmp end"
    assert only(text, "action", D=32767).status == PROVED
    assert only(text, "action", D=40000).status == LATE


def test_stale_deadline():
    text = "li r0, 100\nsync r0\nwaitp uio0, 1 ;@ wait ..T\nwaitt r0\nhi uo4, t\nend: jmp end"
    assert only(text, "action", T=90).status == PROVED
    worst = only(text, "action", T=40000)
    assert worst.status != PROVED and worst.worst >= NEVER
    # `sync` is the way out of it
    text = "li r0, 100\nwaitp uio0, 1\nsync r0\nhi uo4, t\nend: jmp end"
    assert only(text, "action").slack == 96


def test_no_deadline():
    check = only("hi uo4, t\nend: jmp end", "action")
    assert check.status == ASSUME and "sync" in check.reasons[0]


def test_lost():
    text = "li r0, 100\nsync r0\nhi uo4, t\n%s\nlo uo4, t\nend: waitt r0\njmp end"
    assert only(text % "nop", "lost").status == LATE
    assert only(text % "waitt r0", "lost").status == PROVED
    assert only(text % "sync r0", "lost").status == PROVED          # the last one: `sync` is the one that loses it
    assert [check.status for check in run(text % "sync r0").checks.values() if check.kind == "lost"].count(LATE) == 1
    assert only(text % "waitp uio0, 1", "lost").status == LATE
    assert only(text % "waitp uio0, 1 ;@ wait 88..200", "lost").status == PROVED    # then `lo` is at D = 0
    assert only(text % "waitp uio0, 1 ;@ wait 84..200", "lost").status == LATE


def test_wait_with_a_limit():
    # `to` ends at the deadline: 50 is not a multiple of 4, so in the turn 2 clocks after it, and then one turn more
    text = "li r0, 50\nsync r0\nwaitp uio0, 1, to\nwaitt r0\nhi uo4, t\nend: jmp end"
    assert only(text, "wait").worst == 6
    assert only(text, "action").worst == 6 + 4 - 50
    text = "li r0, 50\nsync r0\nwaitp uio0, 1\nwaitt r0\nend: jmp end"
    check = only(text, "wait")
    assert check.status == ASSUME and "line 3" in check.reasons[0]


def test_poll_until_due():
    text = "li r0, 50\nsync r0\nl: tstp uio0, 1\nbnz out\nbndue l\nout: sync r0\nhi uo4, t\nend: jmp end"
    assert only(text, "action").status == PROVED
    text = "li r0, 50\nsync r0\nl: tstp uio0, 1\nbnz out\nbndue l\nout: hi uo4, t\nend: jmp end"
    assert only(text, "action").status != PROVED


def test_branch_on_a_value():
    # the long way is only for values of 10 and more
    text = ("ld r1, [0] ;@ r1 = 0..MOST\nli r0, 20\nsync r0\ncmpi r1, 10\nbn short\nnop\nnop\nnop\nnop\nnop\n"
            "short: hi uo4, t\nend: jmp end")
    assert only(text, "action", MOST=9).slack == 8
    assert only(text, "action", MOST=10).slack == -12


def test_unknown_value():
    text = "ld r0, [3]\nsync r0\nhi uo4, t\nend: jmp end"
    check = only(text, "action")
    assert check.status == ASSUME and "ld r0, [3]" in check.reasons[0]
    assert only(text.replace("[3]", "[3] ;@ r0 = 4..900"), "action").slack == 0
    assert only(text.replace("[3]", "[3] ;@ r0 = 3..900"), "action").status == LATE


def test_out_of_a_range():
    # the length of a step is below its level, and `out` moves it up by one bit
    text = "ld r6, [0] ;@ r6 = %s\nli r0, 900\nsync r0\n%s\nsync r6\nhi uo4, t\nend: jmp end"
    for low in (0, 0x8000):
        assert only(text % ("%d..%d" % (low + 10, low + 16000), "out uo4, msb"), "action").slack == 20 - 4
    assert only(text % ("10..40000", "out uo4, msb"), "action").status != PROVED       # the level is not known, nor the rest
    assert only(text % ("40..60", "out uo4"), "action").slack == 20 - 4
    assert only(text % ("0x3010..0x3800", "out uo4, msb, x4"), "action").slack == 0x100 - 4


KEPT = ("li r0, D\ncall s\nsync r0\ncall s\nhi uo4, t\nend: jmp end\n"
        "s: st r5, [3]\n%sld r5, [3] ;@ r5 = kept\nret")


def test_kept_return_address():
    # the second call stores another address: from there call, st, ldi, ld, ret and the action itself
    text = KEPT % "ldi r5, 1\n"
    assert only(text, "action", D=24).slack == 0
    assert only(text, "action", D=23).status == LATE
    assert run(text.replace(" ;@ r5 = kept", ""), D=24).broken                 # without the note, any other thread can write there
    assert run(text.replace("s: st", "s: nop\nst").replace("[3] ;@", "[4] ;@"), D=90).broken      # nobody stored it
    assert run(KEPT % "ldi r1, 7\nst r1, [3]\n", D=90).broken                  # no address any more


def test_kept_number():
    # the count of the loop comes back from the page as it was, if it was one number: 5 turns, and sync, st, ldi, ld before
    text = "%s\nsync r0\nst r1, [3]\nldi r1, 0\nld r1, [3] ;@ r1 = kept\nw: djnz r1, w\nhi uo4, t\nend: jmp end"
    assert only(text % "li r0, 36\nldi r1, 5", "action").slack == 0
    assert only(text % "li r0, 35\nldi r1, 5", "action").status == LATE
    assert only(text % "li r0, 900\nld r1, [0] ;@ r1 = 2..5", "action").status != PROVED             # not one number: any


def test_a_number_or_a_range():
    # the range behind a number counts to its end
    text = ("li r0, %d\nld r1, [0] ;@ r1 = 1 or 2..5\nsync r0\nw: djnz r1, w\nhi uo4, t\nend: jmp end")
    assert only(text % 24, "action").slack == 0
    assert only(text % 23, "action").status == LATE


def test_one_range_or_another():
    text = "ld r6, [0] ;@ r6 = %s\nor r6, r6\nbz end\nsync r6\nhi uo4, t\nend: jmp end"
    assert only(text % "0 or 40..60", "action").slack == 36
    assert only(text % "0..60", "action").status == LATE
    assert only(text % "100 or 40", "action").slack == 36
    assert only(text % "0 or 3 or 40", "action").status == LATE
    clock = "now r3\nnop ;@ r3 = %s\nadd r3, r3"
    assert run(clock % "now - 4 or 90").checks == {}
    with pytest.raises(timing.NoteError, match="not true"):
        run(clock % "now - 90 or 95")


def test_subroutine_and_count():
    text = "li r0, D\nl: sync r0\ncall s\nhi uo4, t\nwaitt r0\njmp l\ns: ldi r1, 5\nw: djnz r1, w\nret"
    assert only(text, "action", D=36).slack == 0                    # call, ldi, 5 djnz, ret: 8, and the action itself
    assert only(text, "action", D=35).status == LATE


def test_turns():
    text = "li r0, 50\nsync r0\nl: tstp uio0, 1\nbz l%s\nhi uo4, t\nend: jmp end"
    check = only(text % "", "action")
    assert check.status == LATE and "turns" in check.reasons[0]
    assert only(text % " ;@ turns 4", "action").worst == 4 + 8 * 5 - 50


def test_turns_of_each_visit():
    # Each visit to the loop takes 3 turns: 6 in all, and never more than 4 in a row. So the last line is reached, late.
    text = ("li r0, 30\nldi r2, 2\nagain: sync r0\nl: bdue out\nnop\njmp l ;@ turns 4\nout: djnz r2, again\nhi uo4, t\n"
            "end: jmp end")
    assert only(text, "action").status == LATE
    assert only(text.replace("turns 4", "turns 2"), "action").status == timing.UNREACHED


def test_flag_with_a_period():
    text = "teste LU.TXE\nl: waite LU.TXE ;@ LU.TXE every 24\n%sst r1, LU.TXD ;@ within 23 of LU.TXE\njmp l"
    check = only(text % "", "within")
    assert (check.status, check.worst) == (PROVED, 8)               # raised in the clock after a look: 4, and one turn
    assert only(text % ("nop\n" * 3), "within").status == PROVED
    assert only(text % ("nop\n" * 4), "within").status == LATE
    # 7 instructions in each turn and a flag every 24 clocks: it falls behind, a little more each time
    assert only(text.replace("jmp l", "nop\nnop\nnop\nnop\njmp l") % "", "within").status != PROVED


def test_first_flag_is_old():
    text = "waite LU.TXE\nst r1, LU.TXD ;@ within 23 of LU.TXE\nend: jmp end"
    check = only(text, "within")
    assert check.status == ASSUME and "LU.TXE" in check.reasons[0]


def test_words_of_different_length():
    # A word of 40 clocks, then one of 20: what is found first is the start of the long one.
    text = ("st r1, LU.TXD ;@ LU.TXE is 0\nl: waite LU.TXE ;@ LU.TXE every 40\n%sst r1, LU.TXD ;@ within 39 of LU.TXE\n"
            "waite LU.TXE ;@ LU.TXE every 20\n%sst r1, LU.TXD ;@ within 19 of LU.TXE\njmp l")
    assert run(text % ("nop\n" * 7, "nop\n" * 2)).good()
    assert not run(text % ("nop\n" * 2, "nop\n" * 4)).good()
    assert not run(text % ("nop\n" * 9, "nop\n" * 2)).good()


def test_time_that_stays_in_a_register():
    # r3 and the deadline are the same clock, and the tool has to know it after any number of turns.
    text = ("li r0, 40\nnow r3\nadd r3, r0\nat r3\nloop: waitt r0\nadd r3, r0\n%sat r3\njmp loop")
    assert run(text % ("nop\n" * 6)).good()
    assert not run(text % ("nop\n" * 7)).good()
    # The turn of the loop has 16 clocks, and r3 gives it r1.
    drift = "li r0, 40\nli r1, 16\nnow r3\nadd r3, r0\nat r3\nloop: waitt r0\nadd r3, r1\nat r3\njmp loop"
    assert run(drift).good()
    assert not run(drift.replace("16", "12")).good()


def test_sum_on_a_time_that_is_the_deadline():
    # 200 clocks old at most when it comes, 16 more at `sub`, 20 that `sub` adds, and 8 until the last `waitt`.
    text = "li r0, 40\nli r1, 20\nld r3, [0] ;@ r3 = now - 0..200\nat r3\nwaitt r0\nsub r3, r1\nat r3\nwaitt r0"
    analysis = run(text + "\nwaitp uio0, 1\njmp 0")
    assert max(check.worst for check in analysis.checks.values() if check.kind == "wait") == 200 + 4 * 5 + 20


def test_flag_that_is_found_late():
    # A word of 40 clocks and a look 60 after the first one, which was 4 late at most: 24 clocks old.
    text = ("teste LU.TXE\nwaite LU.TXE ;@ LU.TXE every 40\n" + "nop\n" * 14 + "waite LU.TXE\n"
            "st r1, LU.TXD ;@ within 100 of LU.TXE\nl: jmp l")
    assert only(text, "within").worst == 4 + 60 - 40 + 4


def test_one_way_with_a_pending_action():
    text = "li r0, 400\nsync r0\ntstp uio1, 1\nbz %s\nhi uo4, t\njmp %s\na: nop\nnop\nb: sync r0\nl: jmp l"
    for first, second in (("a", "b"), ("b", "a")):
        assert any(check.kind == "lost" and check.status != timing.PROVED and check.line == 9
                   for check in run(text % (first, second)).checks.values())


def test_count_after_a_branch():
    # 1 to 10 turns of 4 clocks: what is not 0 can still be 10.
    text = ("li r0, 400\nld r1, [0] ;@ r1 = 0..10\nsync r0\ncmpi r1, 0\nbz out\nloop: djnz r1, loop\nout: waitt r0\n"
            "l: jmp l")
    assert only(text, "wait").worst == -400 + 4 * (3 + 10)


def test_time_since_a_label():
    text = "l: hi uio0\nnop\nlo uio0 ;@ within %d of l\njmp l"
    assert only(text % 8, "within").slack == 0
    assert only(text % 7, "within").status == LATE


def test_time_stamps():
    text = "li r0, 200\nnow r1\nnop\nadd r1, r0\nat r1\nhi uo4, t\nend: jmp end"
    assert only(text, "action").worst == 16 - 200
    text = "li r0, D\ntop: teste LU.EV0\nwaite LU.EV0\nld r5, LU.CAP\nadd r5, r0\nat r5\nhi uo4, t\nwaitt r0\njmp top"
    assert only(text, "action", D=100).worst == 4 + 4 * 4 - 100     # raised up to 4 clocks before `waite` ends
    check = only("li r0, 9\nat r0\nhi uo4, t\nend: jmp end", "action")
    assert check.status == ASSUME and "at r0" in check.reasons[0]
    text = "ld r1, [0] ;@ r1 = now - 0..40\nat r1\nhi uo4, t\nend: jmp end"
    assert only(text, "action").worst == 48


@pytest.mark.parametrize("text, reason", [
    ("li r0, 100\nsync r0\nhi uo4, t\nwaitt r0", "past its end"),
    ("li r0, 100\nsync r0\nhi uo4, t\nld r1, [0]\njr r1", "nothing says where"),
])
def test_nothing_is_proved_if_the_way_is_lost(text, reason):
    analysis = run(text)
    assert reason in analysis.broken and not analysis.good()
    assert all(check.status == OPEN for check in analysis.checks.values())
    assert "proved," not in analysis.report()


def test_targets():
    text = "li r0, 100\nsync r0\nld r1, [0]\njr r1 ;@ to a, b\na: nop\nnop\nb: hi uo4, t\nend: jmp end"
    assert only(text, "action").slack == 100 - 20


def test_accepted_up_to_a_limit():
    # two instructions and the wait itself: 12 clocks after `sync`, for 4. And 3 are free: it is the same turn
    text = "li r0, 4\nsync r0\nnop\nnop\nwaitt r0 ;@ may be %s late\nend: jmp end"
    assert only(text % 5, "wait").status == ACCEPTED
    assert only(text % 4, "wait").status == LATE
    assert only("li r0, 4\nsync r0\nwaitp uio0, 1\nwaitt r0 ;@ may be 900 late\nend: jmp end", "wait").status == ASSUME


def test_accepted_is_repeated():
    text = "li r0, 4\nsync r0\nnop\nnop\nwaitt r0 ;@ may be late\nend: jmp end"
    analysis = run(text)
    assert analysis.good() and [check.status for check in analysis.checks.values() if check.kind == "wait"] == [ACCEPTED]
    assert "may be late" in analysis.report().split("It assumes:")[1]


@pytest.mark.parametrize("text", [
    "nop ;@ something else",
    "nop ;@ wait ..40",
    "nop ;@ turns 3",
    ";@ r0 = 3\nnop",
    "ld r0, [0] ;@ r0 = 9..3",
    "ld r0, [0] ;@ r0 = 0..70000",
    "ld r0, [0] ;@ r0 = 0..X",
    "ldi r0, 5 ;@ r0 = 6..9",                       # never true: it would prove anything
    "waitp uio0, 1 ;@ wait 5..7",                   # no turn in it
    "nop ;@ within 9 of nowhere",
    "mov r5, r4 ;@ r5 = kept",
    "ld r5, [r1] ;@ r5 = kept",
    "ld r5, [3] ;@ r4 = kept",
    "ld r0, [0] ;@ r0 = 3 or 9..5",
    "waite LU.RXF ;@ LU.RXF every 0",
    "waite LU.TXE ;@ LU.RXF every 9",
])
def test_bad_comment(text):
    with pytest.raises(timing.NoteError, match="line "):
        run(text + "\nend: jmp end")


# The operations, written again from section 4.
CONCRETE = {0: lambda d, s: d + s, 1: lambda d, s: d - s, 2: lambda d, s: d & s, 3: lambda d, s: d | s,
            4: lambda d, s: d ^ s, 5: lambda d, s: 65535 - s, 6: lambda d, s: s * 2, 7: lambda d, s: s // 2,
            8: lambda d, s: s, 9: lambda d, s: s % 256 * 256 + s // 256, 10: lambda d, s: sum(map(int, bin(s)[2:])) % 2,
            15: lambda d, s: s // 16 + s % 16 * 4096}


@pytest.mark.parametrize("fn", sorted(CONCRETE))
def test_ranges_hold_every_result(fn):
    rng = random.Random(fn)

    def limits():
        a, b = (rng.choice((0, 1, 255, 256, 0x7FFF, 0x8000, 65535, rng.randrange(65536))) for _ in range(2))
        return rng.choice(((min(a, b), max(a, b)), (a, a)))
    for _ in range(3000):
        d, s = limits(), limits()
        result = timing.alu(fn, timing.number(*d), timing.number(*s), False)
        for _ in range(6):
            x, y = rng.choice((d[0], d[1], rng.randint(*d))), rng.choice((s[0], s[1], rng.randint(*s)))
            value = CONCRETE[fn](x, y) % 65536
            assert result[1] <= value <= result[2], (fn, d, s, x, y)
            z, n = timing.flags_of(result)
            assert z in (None, int(value == 0)) and n in (None, value >> 15)
            z, n = timing.flags_of_compare(timing.number(*d), timing.number(*s))
            assert z in (None, int(x == y)) and n in (None, int(x < y))


def test_command(tmp_path, capsys):
    source = tmp_path / "a.s"
    source.write_text(UART.replace("ld osr, [1]", "ld osr, [1] ;@ osr = 0..255"))
    assert timing.main([str(source), "-D", "BIT=520"]) == 0
    out = capsys.readouterr().out
    assert "proved, 516 clocks left" in out and "osr = 0..255" in out.split("It assumes:")[1]
    assert timing.main([str(source), "-D", "BIT=8"]) == 1
    assert "CAN BE LATE" in capsys.readouterr().out
    source.write_text("nop ;@ hello\nend: jmp end")
    assert timing.main([str(source)]) == 2
    assert "not understood" in capsys.readouterr().err
