"""Simulation of top.sv with Icarus and cocotb. Usage: .venv/bin/python -B fpga/acorn/sim/run.py [test ...]

OPENOCD=1 adds test_openocd and test_cli, which need the image of Dockerfile.openocd. STAGES chooses those of
test_selftest and of test_cli."""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
ACORN = HERE.parent
ROOT = ACORN.parents[1]
BUILD = Path(os.getenv("SIM_BUILD", ROOT / "fpga/build/sim")).resolve()
SOURCES = ("acorn_pkg", "clock_gen", "jtag_sample", "jtag_spi", "jtag_regs", "wire_matrix", "pin_meter", "flash_guard", "top")


def main():
    chip = [ROOT / "src" / line for line in (ROOT / "src/files.f").read_text().split()]
    sources = chip + [ACORN / (name + ".sv") for name in SOURCES]
    sources += [HERE / "xilinx_sim.sv", HERE / "tb.sv", ROOT / "verif/devices/wires.v"]
    runner = get_runner("icarus")
    runner.build(sources=sources, hdl_toplevel="tb", includes=[HERE], build_dir=BUILD, timescale=("1ns", "1ps"), always=True)
    path = [HERE, ACORN, ROOT / "sw", ROOT / "verif", ROOT / "verif/devices", ROOT / "examples/uart", ROOT / "examples/i2c",
            ROOT / "examples/spi", ACORN / "pi", ROOT / "sw/demo_board"]
    sys.path[:0] = map(str, path)                    # the runner builds PYTHONPATH from this
    results = runner.test(hdl_toplevel="tb", test_module=["test_top", "test_flash"], build_dir=BUILD, test_dir=BUILD,
                          testcase=sys.argv[1:] or None,
                          extra_env={"PYTHONDONTWRITEBYTECODE": "1"})
    tests, failed = get_results(results)
    if failed or not tests:
        raise SystemExit("%d of %d tests failed" % (failed, tests))


if __name__ == "__main__":
    main()
