"""The manual: its program is taken from its own text, assembled, loaded and checked for what it promises."""

import os
import re

from conftest import SW, FakeChip
from minisim import Sim
from quartet import isa
from quartet.asm import assemble

with open(os.path.join(SW, "README.md"), encoding="utf-8") as handle:
    MANUAL = handle.read()

PROGRAMS = dict(re.findall(r"<!-- file: (\S+) -->\n```asm\n(.*?)```", MANUAL, re.S))
SCRIPTS = re.findall(r"<!-- run -->\n```python\n(.*?)```", MANUAL, re.S)
UNO = isa.DRIVE_PINS.index("uo4")


def test_the_manual_is_short():
    assert len(MANUAL.split()) <= 800


def test_the_example_is_there_and_assembles_without_warnings():
    assert sorted(PROGRAMS) == ["uart_tx.s"]
    assert assemble(PROGRAMS["uart_tx.s"], "uart_tx.s").warnings == []


def test_every_instruction_option_and_name_is_there():
    words = set(re.findall(r"[A-Za-z_]+[0-9]*(?:_[0-9])?", MANUAL))
    for name, (_, _, _, options, _) in isa.INSTRUCTIONS.items():
        assert name in words, name
        for option in options:
            assert option in words, (name, option)
    assert set(isa.PSEUDO) <= words
    names = [name for name in isa.SYS_REGS if name and name not in ("PC1", "PC2")]     # written as PC0-PC3
    for name in names + list(isa.LU_REGS) + ["CAP"] + list(isa.SIGNAL_NAMES):
        assert re.search(r"\b%s\b" % name, MANUAL), name


def test_the_python_of_the_manual_loads_the_example(tmp_path, monkeypatch):
    (tmp_path / "uart_tx.s").write_text(PROGRAMS["uart_tx.s"])
    monkeypatch.chdir(tmp_path)
    chip = FakeChip()

    def answer(fake, cluster, mask):        # the program says when it has sent the byte
        fake.memory[cluster, isa.sys_address("HEV")] = 1

    chip.on_mail = answer
    assert len(SCRIPTS) == 1
    exec(SCRIPTS[0], {"transfer": chip})
    assert chip.run() == 0b0001
    assert chip.memory[0, 1] == ord("A")


def test_uart_frames():
    sim = Sim()
    sim.load(0, assemble(PROGRAMS["uart_tx.s"]))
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
