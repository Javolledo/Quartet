"""Section 10, including both directions of the equivalence test."""
from pathlib import Path
import re
import shutil
import sys

import pytest

from quartet import fabric
from quartet.board import Board, BoardError
from quartet.fabric import FabricError, compile_file
from quartet.fabric.frontend import find_yosys

pytest.importorskip("pysat")
pytestmark = pytest.mark.skipif(not find_yosys(),
                                reason="optional compiler tools missing")
SW = Path(__file__).resolve().parents[1]
STUDY = sorted((SW / "fabric").glob("*.v"))
CASES = SW / "tests" / "fabrics"


def test_collection():
    assert len(STUDY) == 52


@pytest.mark.parametrize("source", STUDY, ids=lambda p: p.stem)
def test_study(source):
    image = compile_file(source, prove=True, spoil=True)
    assert len(image.words) == 39
    assert all(0 <= word < 65536 for word in image.words)
    for word, mask in zip(image.words[35:], (0x777F, 0x7777, 0x3F7, 0x7FFF)):
        assert word & ~mask == 0


@pytest.mark.parametrize("name,phrase", [
    ("delay16", "16/16 LUTs"), ("all_ports", "Counter unused"), ("forever", "1/16 LUTs"),
    ("polarity", "1/16 LUTs"), ("free_run", "ticks: wrap at 15"), ("mod6", "line: wrap at 5"),
    ("zero_limit", "wrap at 0"), ("saturate", "saturate at 11"), ("step3", "Counter unused"),
    ("quiet", "0/16 LUTs"), ("bypass", "rx_bit from pin_q[1]"),
    ("wide_enable", "uses registers"), ("wide_clear", "uses registers"),
    ("share", "2/16 LUTs"), ("fanout", "Counter unused"),
])
def test_limits(name, phrase):
    image = compile_file(CASES / (name + ".v"), prove=True, spoil=True)
    assert phrase in image.report
    if name == "quiet":
        assert image.words == (0,) * 39
    if name == "bypass":
        assert image.words == (0,) * 35 + (9, 0, 0, 0)
    if name == "saturate":
        assert 1 <= (image.words[37] & 7) <= 7  # rx_cut also lives here
        assert (image.words[37] & ~7) == (11 << 4) | (1 << 8) | (1 << 9)
        assert image.words[38] == 3 | (1 << 5)
    if name == "polarity":
        assert image.words[34] & 0xFF00 == 0x8000


@pytest.mark.parametrize("name,reason", [
    ("delay21", "history: best mapping needs 21 LUTs of 16"),
    ("parity17", "rx_cut: more than 16 inputs need three levels"),
])
def test_hardware_limits(name, reason):
    with pytest.raises(FabricError) as err:
        compile_file(CASES / (name + ".v"))
    assert f"{name}.v:3: {reason}" in str(err.value)


@pytest.mark.parametrize("body,name,reason", [
    ("input tx_bti, output rx_bit); assign rx_bit = tx_bti;", "tx_bti", "did you mean tx_bit"),
    ("input [4:0] pin, output rx_bit); assign rx_bit = pin[0];", "pin", "at most 4 bits"),
    ("input rx_bit, output restart); assign restart = rx_bit;", "rx_bit", "as output"),
    ("input tx_bit, output reg rx_bit); always @* if (tx_bit) rx_bit = 1;", "rx_bit", "latch"),
    ("output rx_bit); reg [2:0] data[0:7]; assign rx_bit = data[0][0];", "data", "memory"),
    ("input tx_bit, output rx_bit); assign rx_bit = tx_bit ? 1'bz : 1'b0;", "rx_bit", "tristate"),
    ("input clk, tx_bit, output reg rx_bit); always @(posedge clk) rx_bit <= tx_bit;", "rx_bit", "reset value"),
    ("input clk, rst_n, output reg rx_bit); always @(negedge clk or negedge rst_n) "
     "if (!rst_n) rx_bit <= 0; else rx_bit <= ~rx_bit;", "rx_bit", "use posedge clk"),
    ("input clk, rst_n, output rx_bit, restart); "
     "fabric_counter a(clk,rst_n,1'b1,1'b0,,rx_bit), b(clk,rst_n,1'b1,1'b0,,restart);", "b", "second counter"),
    ("input clk, rst_n, output rx_bit); fabric_counter #(.LIMIT(16)) a(clk,rst_n,1'b1,1'b0,,rx_bit);",
     "a", "LIMIT 0 to 15"),
])
def test_diagnostics(tmp_path, body, name, reason):
    path = tmp_path / "input.v"
    path.write_text("module fabric(\n" + body + "\nendmodule\n")
    with pytest.raises(FabricError) as err:
        compile_file(path)
    assert f"input.v:2: {name}:" in str(err.value)
    assert reason in str(err.value)


def test_board_and_cache(tmp_path, monkeypatch, chip):
    from quartet.link import Link
    monkeypatch.setattr(fabric, "CACHE", tmp_path / "cache")
    path = tmp_path / "test.v"
    path.write_text("module fabric(output line); assign line = 1; endmodule")
    calls = []
    build = fabric._build

    def track(*args):
        calls.append(args[1])
        return build(*args)

    monkeypatch.setattr(fabric, "_build", track)
    board = Board()
    board.line_unit(1, fabric=path, ctrl=0x80)
    board.plan().apply(Link(chip))
    # Unit 1 starts at 0x500, CFG at +0x40. Invert selector zero.
    assert (0, 0x540, [0] * 34 + [8] + [0] * 4) in chip.log
    Board().line_unit(0, fabric=path)
    assert len(calls) == 1
    path.write_text(path.read_text().replace("= 1", "= 0"))
    assert fabric.cached_words(path) == (0,) * 39
    assert len(calls) == 2
    monkeypatch.setattr(fabric, "_fingerprint", lambda: b"another compiler")
    assert fabric.cached_words(path) == (0,) * 39
    assert len(calls) == 3
    for entry in fabric.CACHE.glob("*.bin"):
        entry.write_bytes(b"incomplete")
    assert fabric.cached_words(path) == (0,) * 39
    assert len(calls) == 4
    with pytest.raises(BoardError, match="cannot|No such file"):
        board.line_unit(0, fabric=tmp_path / "missing.v")


def test_command(tmp_path, monkeypatch, capsys):
    from quartet.fabric.__main__ import main
    path = tmp_path / "new name.v"
    path.write_bytes((SW / "fabric/spi_ctrl.v").read_bytes())
    out = tmp_path / "words.bit"
    monkeypatch.setattr(sys, "argv", ["fabric", str(path), "-o", str(out), "--report", "--prove", "--spoil"])
    main()
    assert "spoiled configuration rejected" in capsys.readouterr().out
    assert re.fullmatch(r"([0-9a-f]{4}\n){39}", out.read_text())
    assert tuple(int(w, 16) for w in out.read_text().split()) == compile_file(SW / "fabric/spi_ctrl.v").words
    before = out.read_bytes()
    path.write_text("module fabric(output rx_bit); assign rx_bit = ; endmodule")
    with pytest.raises(SystemExit):
        main()
    error = capsys.readouterr().err
    assert f"{path}:1:" in error and "Traceback" not in error
    assert out.read_bytes() == before


def test_manual(tmp_path, chip, monkeypatch):
    guide = (SW / "FABRIC.md").read_text()
    assert len(guide.split()) <= 500
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fabric, "CACHE", tmp_path / "cache")
    Path("spi.v").write_text(re.search(r"```verilog\n(.*?)```", guide, re.S)[1])
    exec(re.search(r"```python\n(.*?)```", guide, re.S)[1], {"transfer": chip})
    assert chip.memory[0, 0x405] == 0x85
    assert chip.memory[0, 0x400] == 0x96


def test_read_only_installation(tmp_path, monkeypatch):
    from quartet.fabric import proof
    proof.elaborate.cache_clear()
    # A file in place of a cache directory makes writes fail even as root.
    blocked = tmp_path / "blocked"
    blocked.touch()
    monkeypatch.setattr(fabric, "CACHE", blocked)
    monkeypatch.setattr(fabric.tempfile, "tempdir", str(tmp_path))
    original = fabric.Source.run

    def check_folder(self, script):
        assert self.folder.parent == tmp_path
        return original(self, script)

    monkeypatch.setattr(fabric.Source, "run", check_folder)
    source = CASES / "bypass.v"
    assert fabric.cached_words(source) == compile_file(source, prove=True).words
    assert list(tmp_path.iterdir()) == [blocked]


@pytest.mark.parametrize("timeout", [True, False])
def test_placement_failure(tmp_path, monkeypatch, timeout):
    from quartet.fabric import placer

    def refuse(m, st):
        raise placer.TimedOut if timeout else placer.Unplaceable

    monkeypatch.setattr(placer, "place", refuse)
    path = tmp_path / "input.v"
    path.write_text("module fabric(input tx_bit, output rx_bit); assign rx_bit = tx_bit; endmodule")
    with pytest.raises(FabricError, match="no placement found" if timeout else "proved no placement"):
        compile_file(path)


def test_separate_taps_for_current_and_delayed_bits(tmp_path):
    path = tmp_path / "input.v"
    path.write_text("""module fabric(input clk, rst_n, tx_bit, output reg rx_bit, output rx_valid);
    assign rx_valid = tx_bit;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) rx_bit <= 0; else rx_bit <= tx_bit;
    endmodule""")
    # COMB selects D or Q for every output of this element.
    assert "2/16 LUTs" in compile_file(path, prove=True).report


def test_tool_fallback(tmp_path, monkeypatch):
    from quartet.fabric.frontend import Source
    monkeypatch.setattr(shutil, "which", lambda name, path=None: name if name == "yowasp-yosys" and not path else None)
    assert Source("user.v", "", tmp_path).tool == "yowasp-yosys"
    monkeypatch.setattr(shutil, "which", lambda name, path=None: f"{path}/{name}" if path or name == "yosys" else None)
    assert Source("user.v", "", tmp_path).tool == str(Path(sys.executable).parent / "yowasp-yosys")
    monkeypatch.setattr(shutil, "which", lambda name, path=None: None)
    with pytest.raises(FabricError, match="requirements.txt"):
        Source("user.v", "", tmp_path)
