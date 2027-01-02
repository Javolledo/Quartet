"""Simulation of top.sv with Icarus and cocotb. Usage: .venv/bin/python -B fpga/acorn/sim/run.py [test ...]

Each test has a simulation of its own, as after a load: nothing else opens the guard of the flash again.
HZ=60000000 simulates the chip at that clock, 30000000 without it: top.sv is built for it. OPENOCD=1 adds test_openocd and
test_cli, which need the image of Dockerfile.openocd. STAGES chooses those of test_selftest and of test_cli."""
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
ACORN = HERE.parent
ROOT = ACORN.parents[1]
HZ = int(os.getenv("HZ", "30000000"))
BUILD = Path(os.getenv("SIM_BUILD", ROOT / "fpga/build" / ("sim" if HZ == 30_000_000 else "sim%d" % (HZ // 1_000_000)))).resolve()
VCO_HZ = 1_200_000_000                                # of clock_gen.sv
SOURCES = ("acorn_pkg", "clock_gen", "jtag_sample", "jtag_spi", "jtag_regs", "wire_matrix", "pin_meter", "flash_guard", "top")


def main():
    if VCO_HZ % HZ:
        raise SystemExit("HZ has to divide %d" % VCO_HZ)
    chip = [ROOT / "src" / line for line in (ROOT / "src/files.f").read_text().split()]
    sources = chip + [ACORN / (name + ".sv") for name in SOURCES]
    sources += [HERE / "xilinx_sim.sv", HERE / "tb.sv", ROOT / "verif/devices/wires.v"]
    runner = get_runner("icarus")
    runner.build(sources=sources, hdl_toplevel="tb", includes=[HERE], build_dir=BUILD, timescale=("1ns", "1ps"), always=True,
                 parameters={"CLK_DIV": VCO_HZ // HZ})
    path = [HERE, ACORN, ROOT / "sw", ROOT / "verif", ROOT / "verif/devices", ROOT / "examples/uart", ROOT / "examples/i2c",
            ROOT / "examples/spi", ACORN / "pi", ROOT / "sw/demo_board"]
    sys.path[:0] = map(str, path)                    # the runner builds PYTHONPATH from this
    os.environ.setdefault("QUARTET_OPENOCD_TRIES", "3000")       # OpenOCD opens its port after it has seen the TAP
    known = {}
    for module in ("test_top", "test_flash"):
        for how, name in re.findall(r"^@cocotb\.test\((.*)\)\nasync def (\w+)", (HERE / (module + ".py")).read_text(), re.M):
            if not how or os.getenv("OPENOCD"):       # the two that need the image say when to skip them
                known[name] = module
    if set(sys.argv[1:]) - set(known):
        raise SystemExit("the tests are " + " ".join(known))
    wrong = []
    for name in sys.argv[1:] or known:
        results = runner.test(hdl_toplevel="tb", test_module=known[name], build_dir=BUILD, test_dir=BUILD, testcase=name,
                              extra_env={"PYTHONDONTWRITEBYTECODE": "1", "HZ": str(HZ)})
        tests, failed = get_results(results)
        if failed or not tests:
            wrong.append(name)
    if wrong:
        raise SystemExit("failed: " + " ".join(wrong))


if __name__ == "__main__":
    main()
