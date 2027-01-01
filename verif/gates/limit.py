"""Step 7: the shortest period at which programs still work in the slow corner, against the static analysis.

The period is shortened in steps until a test fails or a timing check fires (see cases.py for how a period is made).
A failure at a period that the analysis of the layout calls good would be a finding."""
import re
import sys
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor

from common import ROOT, need, table
import cases
import gate
import paths
from netgraph import Netlist

PERIODS = [cases.PERIOD, 15, 14, 13, 12, 11, 10, 9.5, 9, 8.5, 8, 7.5, 7]
CASES = ["stress", "longpath", "powerup", "reload0"]


def analysis_limit(layout, netlist):
    """(shortest period in ns of the slow corner, where it comes from)"""
    summary = next(iter(layout.folder.rglob("summary.txt")), None)
    if summary:
        text = summary.read_text()
        clock = re.search(r"clock ([\d.]+) ns", text)
        slack = re.search(rf"{gate.CORNERS['slow'][1]}\s+(-?[\d.]+)", text)
        if clock and slack:
            return float(clock[1]) - float(slack[1]), "the analysis of the layout run"
    found = paths.every_set(netlist, paths.Delays(layout.sdf("slow"), 2), 16.6)
    return 16.6 - min(paths.worst_of(f) for f in found.values()), "paths.py"


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--case", action="append", choices=list(cases.CASES))
    parser.add_argument("--period", action="append", type=float, help="ns, longest first")
    parser.add_argument("-j", type=int, default=3)
    args = parser.parse_args()
    need("vsim")
    layout = gate.Layout(args.layout)
    netlist = Netlist(layout.netlist)
    off = gate.sync_list(layout.netlist)
    build = gate.library(layout.netlist, layout.sdf("slow"))
    state = cases.OUT / "gates/state.txt"
    state.write_text("\n".join(netlist.of_kind(r"_df|_dl[hl]")) + "\n")
    names = args.case or CASES
    expect = cases.reference(build, layout, off)[0] if "stress" in names else ""
    static, source = analysis_limit(layout, netlist)

    def sweep(name):
        passed = None
        for period in args.period or PERIODS:
            result = cases.run_case((name, 0, "slow", period, build, layout, off, state, expect, False))[3]
            if result.functional and not result.violations:
                passed = period
                continue
            reason = re.search(r"AssertionError: ([^\n]*)", result.text)
            return (name, f"{passed:.3f}" if passed else "-", f"{period:.3f}", len(result.violations),
                    reason[1][:70] if reason else "-", passed is None or period >= static)
        return name, f"{passed:.3f}", "-", 0, "-", False

    with ThreadPoolExecutor(max(1, min(args.j, 3))) as pool:
        rows = list(pool.map(sweep, names))
    print(f"\nSlow corner. Shortest period by {source}: {static:.3f} ns ({1000 / static:.1f} MHz)")
    table(("case", "works at ns", "first fails at ns", "violations there", "what failed", "verdict"),
          [(*r[:5], "FINDING: before the analysis" if r[5] else "after the analysis") for r in rows])
    return int(any(r[5] for r in rows))


if __name__ == "__main__":
    sys.exit(main())
