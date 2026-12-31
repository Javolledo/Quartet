"""Run the cocotb verification suite for verif/draw on wires.v."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "devices"))
from common import run_self_test  # noqa: E402

run_self_test(HERE, "test_self")
