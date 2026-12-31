"""board.py: the order and content of the writes, the checks, and apply() against a fake chip."""

import pytest

from conftest import FakeChip
from quartet import board as board_module
from quartet.asm import assemble
from quartet.board import ERRORS, WARNINGS, Board, BoardError, Write
from quartet.link import Link

PING = assemble(".pin A, uo0\na: hi A\n signal PAIR0\n waite MAIL0\n lo A\n jmp a\n")
PONG = assemble(".pin B, uo1\na: waite MAIL0\n hi B\n signal PAIR0\n jmp a\n")
BLINK = assemble(".data 0, 100\n.data 1, 2\n.data 5, 9\na: hi uo5\n lo uo5\n jmp a\n")
LOOP = assemble("a: jmp a\n")


def pair():
    board = Board()
    board.thread(0, PING)
    board.thread(1, PONG)
    return board


def test_full_load():
    plan = pair().plan()
    assert plan.writes() == [
        Write(7, 0x003, [1], ""),                   # clear HERR
        Write(7, 0x002, [0], ""),                   # SUM = 0
        Write(0, 0x600, [0], ""),                   # every thread stops
        Write(0, 0x405, [0], ""),                   # line units off
        Write(0, 0x505, [0], ""),
        Write(0, 0x607, [0xFFFF], ""),              # old errors
        Write(0, 0x606, [0x00FF], ""),              # old host events
        Write(0, 0x800, PING.words, ""),
        Write(0, 0x900, PONG.words, ""),
        Write(0, 0x601, [0], ""),                   # GROUP
        Write(0, 0x602, [0], ""),                   # MEMGRP
        Write(7, 0x010, [0] * 14, ""),              # pin matrix
        Write(0, 0x603, [0], ""),                   # IRQEN
        Write(0, 0x608, [0xF], ""),                 # ERR2
        Write(0, 0x600, [0x3], ""),                 # start
    ]
    assert plan.replaced == [(0, 0), (0, 1), (0, 2), (0, 3)]
    assert plan.started == [(0, 0), (0, 1)]
    assert plan.warnings == []


def test_sum():
    plan = pair().plan()
    loaded = (0xFFFF + 0xFF + sum(PING.words) + sum(PONG.words) + 0xF) & 0xFFFF
    assert plan.sum_loaded() == loaded
    assert plan.sum() == (loaded + 3) & 0xFFFF


def test_one_protocol_is_replaced_while_the_others_run():
    old = pair()
    old.thread(2, LOOP)
    new = old.copy()
    new.drop_thread(2)
    new.thread(2, BLINK)
    plan = new.plan(previous=old)
    assert plan.replaced == [(0, 2)]
    assert plan.writes() == [
        Write(7, 0x003, [1], ""),
        Write(7, 0x002, [0], ""),
        Write(0, 0x600, [0b0011], ""),              # only thread 2 stops
        Write(0, 0x607, [0x0F00], ""),
        Write(0, 0x606, [0x0030], ""),
        Write(0, 0xA00, BLINK.words, ""),
        Write(0, 0x200, [100, 2], ""),              # data page of thread 2, in two bursts
        Write(0, 0x205, [9], ""),
        Write(0, 0x600, [0b0111], ""),
    ]
    assert plan.sum() == (0b0011 + 0x0F00 + 0x0030 + sum(BLINK.words) + 111 + 0b0111) & 0xFFFF
    # A thread that the host had stopped by hand stays stopped.
    assert plan.writes(running=[0b0101])[2] == Write(0, 0x600, [0b0001], "")
    assert plan.writes(running=[0b0101])[-1] == Write(0, 0x600, [0b0101], "")


def test_a_removed_protocol_leaves_its_pin():
    old = pair()
    old.thread(2, BLINK)
    new = old.copy()
    new.drop_thread(2)
    plan = new.plan(previous=old)
    assert plan.replaced == [(0, 2)] and plan.started == []
    assert plan.warnings == [WARNINGS["pin_kept"] % "uo5"]
    assert plan.writes()[-1].address == 0x606                   # nothing to start: no second RUN


def test_restart_and_stopped_threads():
    old = pair()
    plan = old.plan(previous=old)
    assert plan.writes() == old.plan(previous=old).writes() and len(plan.writes()) == 2
    plan = old.plan(previous=old, restart=[1])
    assert plan.replaced == [(0, 1)] and plan.started == [(0, 1)]
    assert Write(0, 0x900, PONG.words, "") in plan.writes()
    new = old.copy()
    new.drop_thread(1)
    new.thread(1, PONG, start=False)
    assert new.plan(previous=old).started == []


def everything():
    """Every feature of a set-up, with values computed by hand."""
    board = Board()
    board.thread(0, LOOP, open_mailbox=True)
    board.thread(2, assemble("a: waite LU.RXF\n out uio0\n jmp a\n"), group=1)
    board.thread(3, LOOP, group=1)
    board.line_unit(1, group=1, ctrl=0x0F83, txc=7, div=520, sync=0xD5, psel=0xFFF0, poly=0x04C11DB7,
                    seed=0x12345678, cfg=[1, 2, 3])
    board.memory(0x080, [10, -1], group=2)
    board.pin("uo4", line=(1, 2), enable="opendrain", invert=True)
    board.pin("uio3", line=(1, 0), source="threads", enable="neighbour", group=1)
    board.interrupts(0x30, errors=True)
    return board


def test_every_register():
    plan = everything().plan()
    writes = {(w.cluster, w.address): w.words for w in plan.load()[3:]}
    assert writes[0, 0x506] == [520, 0xD5, 0xFFF0]              # DIV SYNC PSEL
    assert writes[0, 0x501] == [7]                              # TXC
    assert writes[0, 0x50B] == [0x1DB7, 0x04C1, 0x5678, 0x1234]     # POLY, SEED
    assert writes[0, 0x509] == [0]                              # load the seed
    assert writes[0, 0x540] == [1, 2, 3]
    assert writes[0, 0x601] == [0x1000 | 0x400 | 0x40 | 0x10]   # open mailbox 0, unit 1, threads 3 and 2
    # blocks 4..7: the pages of threads 2 and 3, group 1; block 1: the region of group 2
    assert writes[0, 0x602] == [0x5500 | 0x8]
    assert writes[0, 0x080] == [10, 0xFFFF]
    matrix = writes[7, 0x010]
    assert matrix[0] == 1                                       # uio0: group 1, driven by thread 2
    assert matrix[10] == 0x3E9                                  # uo4: group 1, line 2 of unit 1, open drain, inverted
    assert matrix[3] == 1 | 1 << 6 | 2 << 7                     # uio3: group 1, enabled by line 1 of unit 1
    assert [matrix[n] for n in (1, 2, 4)] == [0, 0, 0]
    assert writes[0, 0x603] == [0x130]


def test_order_of_a_load():
    """Stop before writing programs; line units off before their configuration, on after the pins; start last."""
    plan = everything().plan()
    writes = plan.writes()
    at = [(w.cluster, w.address, w.words) for w in writes]

    def index(cluster, address, last=False):
        found = [i for i, (c, a, _) in enumerate(at) if (c, a) == (cluster, address)]
        return found[-1] if last else found[0]

    stop = index(0, 0x600)
    off = index(0, 0x505)
    configure = index(0, 0x540)
    pins = index(7, 0x010)
    enable = index(0, 0x505, last=True)
    assert at[off][2] == [0] and at[enable][2] == [0x0F83]
    assert stop < off < index(0, 0x800) < configure < index(0, 0x601) < pins < enable < index(0, 0x603)
    assert index(0, 0x600, last=True) == len(writes) - 1
    assert index(0, 0x509) > index(0, 0x50B)                    # the seed is loaded after it is written


def test_old_configuration_words_of_the_efpga_are_cleared():
    old = everything()
    new = old.copy()
    new.drop_line_unit(1)
    new.line_unit(1, group=1, cfg=[7])
    new.drop_thread(2)                              # it used the unit, and it is taken out with it
    plan = new.plan(previous=old, restart=[])
    writes = plan.writes()
    assert Write(0, 0x540, [7, 0, 0], "") in writes
    assert Write(0, 0x505, [0], "") in writes and Write(0, 0x505, [0x0F83], "") not in writes
    assert Write(0, 0x608, [0b1010], "") in writes


def test_a_line_unit_that_is_taken_out_is_disabled_and_cleared():
    old = everything()
    new = old.copy()
    new.drop_line_unit(1)
    new.drop_thread(2)
    new.drop_pin("uo4")
    new.drop_pin("uio3")
    writes = new.plan(previous=old).writes()
    assert Write(0, 0x505, [0], "") in writes and Write(0, 0x540, [0, 0, 0], "") in writes


def test_long_program_takes_the_next_page():
    board = Board()
    board.thread(2, [0x4000] * 300)
    old = Board()
    plan = board.plan(previous=old)
    assert plan.replaced == [(0, 2), (0, 3)] and plan.started == [(0, 2)]
    assert plan.writes()[2] == Write(0, 0x600, [0], "")
    assert Write(0, 0xA00, [0x4000] * 300, "") in plan.writes()


def test_two_clusters():
    board = Board(n_cluster=2)
    board.thread(0, assemble("a: signalx SELF0\n jmp a\n"))
    board.thread(0, assemble("a: hi uio0\n jmp a\n"), cluster=1, open_mailbox=True)
    writes = board.plan().writes()
    assert Write(1, 0x800, [0x80C0, 0x41FF], "") in writes
    assert Write(1, 0x600, [1], "") in writes and Write(0, 0x600, [1], "") in writes
    pins = [w for w in writes if w.address == 0x010][0]
    assert pins.words[0] == 0x4                         # cluster 1, group 0
    chip = FakeChip(n_cluster=2)
    board.plan().apply(Link(chip))
    assert chip.run(0) == 1 and chip.run(1) == 1


def test_programs_in_other_forms():
    board = Board()
    board.thread(0, [0x4000])
    board.thread(1, {"words": [0x4000], "data": {"3": 4}}, data={3: 5, 4: 6})
    writes = board.plan().writes()
    assert Write(0, 0x103, [5, 6], "") in writes


def test_shared_pin_and_declared_drives():
    board = Board()
    board.thread(0, assemble("a: hi uio0\n st r0, SYS.PORT\n jmp a\n"), drives=["uio5"])
    board.thread(1, assemble("a: z uio0\n jmp a\n"))
    board.pin("uio0", shared=True)
    assert board.check() == []


def test_apply(chip):
    board = pair()
    board.thread(2, BLINK)
    board.plan().apply(Link(chip))
    assert chip.run() == 0b111
    assert chip.memory[0, 0x800] == PING.words[0] and chip.memory[0, 0x200] == 100
    new = board.copy()
    new.drop_thread(2)
    new.thread(2, LOOP)
    chip.log.clear()
    new.plan(previous=board).apply(Link(chip))
    assert chip.run() == 0b111 and chip.memory[0, 0xA00] == 0x4000
    assert [w[1] for w in chip.log if 0x800 <= w[1] < 0xC00] == [0xA00]


def test_a_full_load_over_a_running_chip(chip):
    """FakeChip fails if a program is written while its thread runs."""
    pair().plan().apply(Link(chip))
    pair().plan().apply(Link(chip))
    assert chip.run() == 0b11


def raised(function, *args, **kwargs):
    with pytest.raises(BoardError) as problem:
        function(*args, **kwargs)
    return problem.value


def build(*threads, **options):
    board = Board(**options)
    for item in threads:
        board.thread(*item[:2], **(item[2] if len(item) > 2 else {}))
    return board


def asm(source):
    return assemble(source + "\n jmp 0\n")


def with_calls(*calls, **options):
    board = Board(**options)
    for name, args, kwargs in calls:
        getattr(board, name)(*args, **kwargs)
    return board


def call(name, *args, **kwargs):
    return name, args, kwargs


def apply_with(**faults):
    chip = FakeChip()
    for name, value in faults.items():
        setattr(chip, name, value)
    pair().plan().apply(Link(chip))


def changed(change, *first, restart=()):
    """Plan of a change of everything()-like boards: threads keep running."""
    old = with_calls(*first)
    new = old.copy()
    change(new)
    return new.plan(previous=old, restart=restart)


HI = asm("hi uio0")
USES_LU = asm("waite LU.RXF")

ERROR_CASES = {
    "bad_cluster": lambda: Board().thread(0, LOOP, cluster=1),
    "bad_number": lambda: Board().thread(4, LOOP),
    "bad_words": lambda: Board().thread(0, [70000]),
    "bad_program": lambda: Board().thread(0, "a.s"),
    "thread_twice": lambda: build((0, LOOP), (0, LOOP)),
    "unit_twice": lambda: with_calls(call("line_unit", 0), call("line_unit", 0)),
    "region_twice": lambda: with_calls(call("memory", 0, size=1), call("memory", 0, size=1)),
    "region_range": lambda: Board().memory(1023, [1, 2]),
    "cfg_too_long": lambda: Board().line_unit(0, cfg=[0] * 193),
    "bad_pin": lambda: Board().pin("ui3"),
    "pin_twice": lambda: with_calls(call("pin", "uio0"), call("pin", "uio0")),
    "bad_enable": lambda: Board().pin("uio0", enable="open"),
    "bad_source": lambda: Board().pin("uio0", source="pin"),
    "needs_line": lambda: Board().pin("uio0", enable="neighbour"),
    "pin_two_programs": lambda: build((0, HI), (1, HI)).check(),
    "pin_shared_groups": lambda: with_calls(call("thread", 0, HI), call("thread", 1, HI, group=1),
                                            call("pin", "uio0", shared=True)).check(),
    "pin_unit_group": lambda: with_calls(call("line_unit", 0, group=1),
                                         call("pin", "uio0", line=(0, 0), group=2)).check(),
    "pin_not_yours": lambda: with_calls(call("thread", 0, HI), call("pin", "uio0", group=1)).check(),
    "pin_line_ignored": lambda: with_calls(call("thread", 0, HI), call("line_unit", 0),
                                           call("pin", "uio0", line=(0, 0), enable="always")).check(),
    "lu_rights": lambda: build((0, USES_LU, {"group": 1})).check(),
    "signal_denied": lambda: build((0, asm("signal PAIR0")), (1, LOOP, {"group": 1})).check(),
    "no_other_cluster": lambda: build((0, asm("signalx SELF0"))).check(),
    "signalx_closed": lambda: build((0, asm("signalx SELF0")), n_cluster=2).check(),
    "program_too_big": lambda: build((3, [0] * 257)).check(),
    "program_overlap": lambda: build((0, [0] * 257), (1, LOOP)).check(),
    "region_overlap": lambda: with_calls(call("memory", 0x200, size=8), call("memory", 0x207, size=1)).check(),
    "region_over_data": lambda: with_calls(call("thread", 2, BLINK), call("memory", 0x205, size=1)).check(),
    "block_two_groups": lambda: with_calls(call("memory", 0x300, size=1),
                                           call("memory", 0x340, size=1, group=1)).check(),
    "region_in_page": lambda: with_calls(call("thread", 2, LOOP), call("memory", 0x240, size=1, group=1)).check(),
    "other_chip": lambda: Board(n_cluster=2).plan(previous=Board()),
    "restart_unknown": lambda: pair().plan(previous=pair(), restart=[3]),
    "affects": lambda: changed(lambda b: (b.drop_line_unit(0), b.line_unit(0, div=2)),
                               call("thread", 0, USES_LU), call("line_unit", 0, div=1)),
    "no_chip": lambda: apply_with(id=0xFFFF),
    "too_few_clusters": lambda: apply_with(n_cluster=0),
    "load_failed": lambda: apply_with(drop=(0, 0x801)),
    "start_failed": lambda: apply_with(stuck_run=True),
}


def test_every_message_has_a_case():
    assert set(ERROR_CASES) == set(ERRORS)


@pytest.mark.parametrize("key", sorted(ERROR_CASES))
def test_error(key):
    problem = raised(ERROR_CASES[key])
    assert problem.keys == [key], str(problem)
    assert str(problem) == "\n".join(problem.errors) and "%" not in str(problem)


def test_every_error_of_a_setup_comes_together():
    board = build((0, HI), (1, HI), (2, USES_LU, {"group": 1}))
    assert raised(board.check).keys == ["pin_two_programs", "lu_rights"]


def test_a_failed_load_leaves_the_threads_stopped():
    chip = FakeChip()
    chip.drop = (0, 0x801)
    assert "SUM" in str(raised(pair().plan().apply, Link(chip)))
    assert chip.run() == 0 and not any(words == [3] for _, _, words in chip.log)


@pytest.mark.parametrize("change, first, what", [
    # a pin of a running thread
    (lambda b: b.pin("uio0", invert=True), [call("thread", 0, HI)], "pin uio0"),
    # its line unit, through a pin that takes a line
    (lambda b: (b.drop_line_unit(0), b.line_unit(0, div=2)),
     [call("thread", 0, HI), call("line_unit", 0, div=1), call("pin", "uio0", line=(0, 0))], "line unit 0"),
    # a region of its group
    (lambda b: (b.drop_memory(0x200), b.memory(0x200, [2])),
     [call("thread", 0, LOOP), call("memory", 0x200, [1])], "region at 0x200"),
    # the group of its page
    (lambda b: (b.drop_memory(0x080), b.memory(0x080, size=1, group=1)),
     [call("thread", 0, LOOP), call("memory", 0x080, size=1)], "memory block 1"),
])
def test_what_a_running_thread_must_not_see_change(change, first, what):
    problem = raised(changed, change, *first)
    assert set(problem.keys) == {"affects"} and what in str(problem) and "restart=[0]" in str(problem)
    assert changed(change, *first, restart=[0]).replaced == [(0, 0)]


def test_a_region_of_another_group_changes_freely():
    plan = changed(lambda b: (b.drop_memory(0x200), b.memory(0x200, [2], group=1)),
                   call("thread", 0, LOOP), call("memory", 0x200, [1], group=1))
    assert plan.replaced == [] and Write(0, 0x200, [2], "") in plan.writes()


def test_a_restarted_thread_gets_its_region_again():
    board = with_calls(call("thread", 1, LOOP, group=1), call("memory", 0x200, [1], group=1))
    assert Write(0, 0x200, [1], "") in board.plan(previous=board, restart=[1]).writes()


WARNING_CASES = {
    "lu_unconfigured": lambda: build((0, USES_LU)),
    "port_unchecked": lambda: build((0, asm("st r0, SYS.PORT"))),
    "no_such_pins": lambda: build((0, asm("out uo6, x4"))),
    "region_half_page": lambda: with_calls(call("thread", 0, LOOP), call("memory", 0x080, size=1, group=1)),
}


def test_every_warning():
    assert set(WARNING_CASES) | {"pin_kept"} == set(WARNINGS)       # pin_kept: test_a_removed_protocol...
    for key, make in WARNING_CASES.items():
        warnings = make().check()
        start = WARNINGS[key].split("%")[0]
        assert len(warnings) == 1 and warnings[0].startswith(start), (key, warnings)
    assert board_module.Board().check() == []
