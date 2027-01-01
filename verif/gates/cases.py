"""Steps 3 and 5 to 7: programs against their device models on the netlist with the delays of a corner.

The tests run at 60 MHz, as written. Another period is made by scaling every number of the SDF by 16.667 / period:
the chip at that period, with every time of the test (devices, host, serial rates) scaled the same way.

  python verif/gates/cases.py --layout DIR                        every case, the three corners
  python verif/gates/cases.py --layout DIR --full                 spi, spi_target, jtag and swd also at their fastest and slowest rates
  python verif/gates/cases.py --layout DIR --case stress --corner slow --period 18
"""
import hashlib
import os
import re
import sys
import time
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor

from common import OUT, ROOT, bench, need, table
import gate
from netgraph import Netlist

HZ = 60e6
PERIOD = 1e9 / HZ
# The other tests of the examples exercise the handling of a bad neighbour, the same logic at the same rates.
EXAMPLE = "test_complete_use$"        # the four with --full; the other examples run one test of normal use
FULL = "test_(complete_use|limits|negative_control)$"
CASES = {"spi": ("examples/spi", {"COCOTB_TEST_FILTER": EXAMPLE}),
         "spi_target": ("examples/spi_target", {"COCOTB_TEST_FILTER": EXAMPLE}),
         "jtag": ("examples/jtag", {"COCOTB_TEST_FILTER": EXAMPLE}),
         "spi_flash": ("examples/spi_flash", {"COCOTB_TEST_FILTER": r"test_complete_use$"}),
         "spi_tap": ("examples/spi_tap", {"COCOTB_TEST_FILTER": r"test_complete_use$"}),
         "uart": ("examples/uart", {"COCOTB_TEST_FILTER": r"\.use/"}),
         "i2c": ("examples/i2c", {"COCOTB_TEST_FILTER": r"\.use/"}),
         "can": ("examples/can", {"COCOTB_TEST_FILTER": r"\.both_directions$"}),
         "eth10": ("examples/eth10", {"COCOTB_TEST_FILTER": r"\.both_directions$"}),
         "lin": ("examples/lin", {"COCOTB_TEST_FILTER": r"\.both_on_one_chip$"}),
         "onewire": ("examples/onewire", {"COCOTB_TEST_FILTER": r"\.read_rom$"}),
         "ps2": ("examples/ps2", {"COCOTB_TEST_FILTER": r"\.both_on_one_chip$"}),
         "usb": ("examples/usb", {"COCOTB_TEST_FILTER": r"\.complete$"}),
         "usb_full": ("examples/usb_full", {"COCOTB_TEST_FILTER": r"\.complete$"}),
         "swd": ("examples/swd", {"COCOTB_TEST_FILTER": EXAMPLE}),
         "reload0": ("test/reload", {"UNIT": "0"}),
         "reload1": ("test/reload", {"UNIT": "1"}),
         "powerup": ("test/powerup", {}),
         "stress": ("test/stress", {}),
         "longpath": ("test/longpath", {})}


def scaled(sdf, factor):
    """A copy of the SDF with every delay and limit multiplied by factor."""
    if abs(factor - 1) < 1e-9:
        return sdf
    source = hashlib.sha1(f"{sdf.resolve()} {sdf.stat().st_mtime_ns}".encode()).hexdigest()[:8]
    out = OUT / "gates/sdf" / f"{sdf.stem}-{source}-x{factor:.5f}.sdf"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        text = re.sub(r"\((-?[\d.]+):(-?[\d.]+):(-?[\d.]+)\)",
                      lambda m: "(" + ":".join(f"{float(v) * factor:.3f}" for v in m.groups()) + ")", sdf.read_text())
        part = out.with_suffix(f".{os.getpid()}")
        part.write_text(text)
        part.replace(out)
    return out


def signature(text, log):
    found = re.search(r"SIGNATURE (\w+)", text)
    if not found:
        raise SystemExit(f"test/stress gives no signature, see {log}")
    return found[1]


def reference(build, layout, off):
    """(the signature of test/stress that every corner has to give, does the RTL give the same one). It is the one of
    the netlist without delays, so that a netlist that is not of this RTL does not hide what the delays do."""
    log = OUT / "gates/reference.log"
    code, _, text = bench(log, [ROOT / "test/stress"], env={"CHIP": "rtl", "SIM": "questa", "CHIP_HZ": str(HZ)})
    if code:
        raise SystemExit(f"test/stress does not pass on the RTL, see {log}")
    rtl = signature(text, log)
    case = OUT / "gates/cases/stress-no-delays"
    result = gate.run(build, case, ROOT / "test/stress", None, layout, off, env={"CHIP_HZ": str(HZ)})
    netlist = signature(result.text, case / "sim.log")
    if netlist != rtl:
        print(f"DIFFERENCE: test/stress gives {rtl} on the RTL and {netlist} on the netlist without delays. The netlist "
              f"does not do what this RTL does (other sources, or synthesis). Corners are compared with {netlist}.")
    return netlist, netlist == rtl


def run_case(job):
    name, corner, period, build, layout, off, state, expect = job
    folder, env = CASES[name]
    env = {"CHIP_HZ": str(HZ), "STATE": str(state), "EXPECT": expect, **env}
    tag = corner if abs(period - PERIOD) < 0.001 else f"{corner}-{period:g}ns"
    case = OUT / "gates/cases" / f"{name}-{tag}"
    start = time.time()
    result = gate.run(build, case, ROOT / folder, corner, layout, off, env=env,
                      sdf=scaled(layout.sdf(corner), PERIOD / period))
    seconds = time.time() - start
    print(f"{name} {tag}: {result.passed}/{result.total}, {len(result.violations)} violations, {seconds:.0f} s",
          flush=True)
    return name, corner, period, result, seconds, case


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--case", action="append", choices=list(CASES))
    parser.add_argument("--corner", action="append", choices=list(gate.CORNERS))
    parser.add_argument("--period", type=float, default=PERIOD, help="ns, default 16.667 (60 MHz)")
    parser.add_argument("--full", action="store_true", help="the limits and the negative control of the examples too")
    parser.add_argument("-j", type=int, default=2, help="simulations at the same time, at most 3")
    args = parser.parse_args()
    need("vsim")
    if args.full:
        for _, env in CASES.values():
            if env.get("COCOTB_TEST_FILTER") == EXAMPLE:
                env["COCOTB_TEST_FILTER"] = FULL
    layout = gate.Layout(args.layout)
    off = gate.sync_list(layout.netlist)
    build = gate.library(layout.netlist, layout.sdf("slow"))
    netlist = Netlist(layout.netlist)
    state = OUT / "gates/state.txt"
    state.write_text("\n".join(netlist.of_kind(r"_df|_dl[hl]")) + "\n")
    names = args.case or list(CASES)
    expect, same = reference(build, layout, off) if "stress" in names else ("", True)
    jobs = [(n, c, args.period, build, layout, off, state, expect)
            for c in args.corner or list(gate.CORNERS) for n in names]
    with ThreadPoolExecutor(max(1, min(args.j, 3))) as pool:
        done = list(pool.map(run_case, jobs))
    print()
    table(("case", "corner", "period ns", "tests", "violations", "cells that violate", "s"),
          [(n, c, f"{p:.3f}", f"{r.passed}/{r.total}", len(r.violations), len(r.by_instance()), f"{s:.0f}")
           for n, c, p, r, s, _ in done])
    for name, corner, _, result, _, case in done:
        if result.violations or not result.functional:
            print(f"\n{name} {corner}: {case / 'sim.log'}")
            for (check, instance), count in result.by_instance().most_common(8):
                print(f"  {count:6d} {check:10s} {instance}")
    return int(not same or any(r.violations or not r.functional for _, _, _, r, _, _ in done))


if __name__ == "__main__":
    sys.exit(main())
