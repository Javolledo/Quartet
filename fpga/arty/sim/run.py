"""Simulation of the whole path on the Arty: top.sv, the program of examples/mdio, the model of the PHY, and the tests of pi/ as they
run on the board. Icarus and cocotb.

    .venv/bin/python -B fpga/arty/sim/run.py [test ...]     PHY_MODEL: another file than dp83848_model.sv
    FAULT=1 ... fpga/arty/sim/run.py test_rounds            with an error on purpose in the model: the test has to fail

Different SIM_BUILD folders can run at once."""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ACORN = ROOT / "fpga/acorn"
FAULT = int(os.getenv("FAULT", "0"))
BUILD = Path(os.getenv("SIM_BUILD", ROOT / ("fpga/build/sim-arty-%d" % FAULT))).resolve()


def main():
    sources = [ROOT / "src" / line for line in (ROOT / "src/files.f").read_text().split()]
    sources += [ACORN / (name + ".sv") for name in ("acorn_pkg", "jtag_sample", "jtag_spi", "jtag_regs", "wire_matrix", "pin_meter")]
    sources += [HERE.parent / "arty_clock.sv", HERE.parent / "top.sv", ACORN / "sim/xilinx_sim.sv"]
    sources += [Path(os.getenv("PHY_MODEL", HERE / "dp83848_model.sv")).resolve(), HERE / "tb.sv"]
    runner = get_runner("icarus")
    runner.build(sources=sources, hdl_toplevel="tb", includes=[ACORN / "sim"], build_dir=BUILD, timescale=("1ns", "1ps"),
                 parameters={"FAULT": FAULT}, always=True)
    path = [HERE, HERE.parent, HERE.parent / "pi", ACORN / "pi", ACORN, ACORN / "sim", ROOT / "sw", ROOT / "sw/demo_board",
            ROOT / "examples/mdio", ROOT / "examples/uart", ROOT / "examples/i2c", ROOT / "verif", ROOT / "verif/devices"]
    sys.path[:0] = map(str, path)                    # the runner builds PYTHONPATH from this
    os.environ.setdefault("QUARTET_OPENOCD_TRIES", "3000")       # as in fpga/acorn/sim/run.py
    results = runner.test(hdl_toplevel="tb", test_module="test_arty", build_dir=BUILD, test_dir=BUILD,
                          testcase=sys.argv[1:] or None, extra_env={"PYTHONDONTWRITEBYTECODE": "1"})
    tests, failed = get_results(results)
    if failed or not tests:
        raise SystemExit("%d of %d tests failed" % (failed, tests))


if __name__ == "__main__":
    main()
