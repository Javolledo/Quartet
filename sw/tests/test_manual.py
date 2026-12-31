"""The manual: its programs are taken from its own text, assembled, loaded and checked for the times it promises."""

import os
import re

from conftest import SW, FakeChip
from minisim import Sim
from quartet import isa
from quartet.asm import assemble, assemble_file

with open(os.path.join(SW, "README.md"), encoding="utf-8") as handle:
    MANUAL = handle.read()

PROGRAMS = dict(re.findall(r"<!-- file: (\S+) -->\n```asm\n(.*?)```", MANUAL, re.S))
SCRIPTS = re.findall(r"<!-- run -->\n```python\n(.*?)```", MANUAL, re.S)
UNO, LED = isa.DRIVE_PINS.index("uo4"), isa.DRIVE_PINS.index("uo0")


def test_the_examples_are_there_and_assemble_without_warnings():
    assert sorted(PROGRAMS) == ["blink.s", "ping.s", "pong.s", "uart_tx.s"]
    for name, source in PROGRAMS.items():
        result = assemble(source, name)
        assert result.warnings == [], name


def test_the_table_has_every_instruction():
    table = MANUAL.split("## 3. Instructions")[1].split("**Flags z and n**")[0]
    listed = [row.split()[0] for row in re.findall(r"^\| `([^`]+)` \|", table, re.M)]
    assert sorted(listed) == sorted(list(isa.INSTRUCTIONS) + list(isa.PSEUDO))
    for name, (_, _, _, options, syntax) in isa.INSTRUCTIONS.items():
        if options:
            assert "| `%s` |" % syntax in table, name


def test_the_names_of_the_manual_are_those_of_the_chip():
    for name in isa.SYS_REGS + isa.LU_REGS + isa.SIGNAL_NAMES:
        assert name in MANUAL, name


def test_the_python_of_the_manual_loads_the_examples(tmp_path, monkeypatch):
    for name, source in PROGRAMS.items():
        (tmp_path / name).write_text(source)
    monkeypatch.chdir(tmp_path)
    chip = FakeChip()

    def answer(fake, cluster, mask):        # the UART program says when it has sent the byte
        fake.memory[cluster, isa.sys_address("HEV")] = 1

    chip.on_mail = answer
    namespace = {"transfer": chip}
    assert len(SCRIPTS) == 3
    exec(SCRIPTS[0], namespace)
    assert chip.run() == 0b0011
    exec(SCRIPTS[1], namespace)
    assert chip.run() == 0b0111
    exec(SCRIPTS[2], namespace)
    assert chip.run() == 0b0101
    assert chip.memory[0, 1] == ord("A")


def test_blink_times():
    assert "exactly 30,000,000 clocks" in MANUAL
    program = assemble(PROGRAMS["blink.s"], defines={"TICK": 1000, "TICKS": 5})
    sim = Sim()
    sim.load(0, program)
    sim.run(40000)
    clocks = [clock for clock, _ in sim.edges[LED]]
    assert [level for _, level in sim.edges[LED][:4]] == [1, 0, 1, 0]
    assert {b - a for a, b in zip(clocks, clocks[1:])} == {1000 * 5} and len(clocks) > 5
    assert not sim.late


def test_blink_with_the_tick_of_the_manual():
    sim = Sim()
    sim.load(0, assemble(PROGRAMS["blink.s"], defines={"TICKS": 3}))       # 1000 ticks take a minute here
    sim.run(400_000)
    clocks = [clock for clock, _ in sim.edges[LED]]
    assert {b - a for a, b in zip(clocks, clocks[1:])} == {3 * 30000} and len(clocks) > 2


def test_uart_frames():
    sim = Sim()
    program = assemble(PROGRAMS["uart_tx.s"])
    sim.load(0, program)
    sim.run(2000)
    assert sim.edges[UNO] == [(sim.edges[UNO][0][0], 1)]       # idle high while it waits
    for byte in (0x48, 0x00, 0xFF, 0xA5):
        sim.threads[0].data[1] = byte
        sim.mail[0] |= 1
        sim.events = 0
        before = len(sim.edges[UNO])
        sim.run(12 * 520 + 100)
        edges = sim.edges[UNO][before:]
        start = edges[0][0]
        assert edges[0][1] == 0 and all((clock - start) % 520 == 0 for clock, _ in edges)

        def level(clock):
            return [v for c, v in sim.edges[UNO] if c <= clock][-1]

        bits = [level(start + 520 * i + 260) for i in range(10)]
        assert bits == [0] + [byte >> i & 1 for i in range(8)] + [1], hex(byte)
        assert sim.events == 1 and not sim.late


def test_ping_and_pong_times():
    assert "period of 44 clocks, high 20 and low 24, and `B` follows `A` by 9" in MANUAL
    a, b = isa.DRIVE_PINS.index("uo0"), isa.DRIVE_PINS.index("uo1")
    for first in range(8):                  # whatever the clock in which they start
        sim = Sim()
        sim.time = first
        sim.load(0, assemble(PROGRAMS["ping.s"]))
        sim.load(1, assemble(PROGRAMS["pong.s"]))
        sim.run(2000)
        up_a = [c for c, v in sim.edges[a] if v]
        down_a = [c for c, v in sim.edges[a] if not v]
        up_b = [c for c, v in sim.edges[b] if v]
        down_b = [c for c, v in sim.edges[b] if not v]
        assert len(up_a) > 20
        assert {y - x for x, y in zip(up_a[2:], up_a[3:])} == {44}
        assert {down - up for up, down in zip(up_a[2:], down_a[2:])} == {20}
        assert {down - up for up, down in zip(up_b[2:], down_b[2:])} == {20}
        assert {y - x for x, y in zip(up_a[2:20], up_b[2:20])} == {9}


def test_an_error_message_of_the_manual(tmp_path):
    path = tmp_path / "blink.s"
    path.write_text("\n" * 6 + "addi r0, 200\n")
    try:
        assemble_file(str(path))
    except Exception as problem:
        assert str(problem).replace(str(path), "blink.s") in MANUAL
    else:
        raise AssertionError("no error")
