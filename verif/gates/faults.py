"""Step 8: the simulation has to be able to fail. Three faults, each with test/stress.

clock  the slow corner at twice the frequency (every number of its SDF doubled, the test unchanged). Not the typical
       corner: there these programs do work at twice the frequency
hold   typical corner: in the SDF, the clock of one bit of the receive shift register 2 ns late: it takes what its neighbour
       already has, one clock early
cell   typical corner: in the netlist, the gate that drives the D of that bit changed for one with the same pins

The same test without a fault has to pass first, in both corners."""
import re
import sys
from argparse import ArgumentParser

from common import OUT, ROOT, need, table
import cases
import gate
from netgraph import Netlist

# A bit that test/stress reads back: the first line unit receives what it sends.
TARGET = r"g_cluster\[0\]\.u_cluster\.g_lu\[0\]\.u_lu\.rsh\[3\]$"
LATE_NS = 2.0
PARTNERS = [("nand2", "nor2"), ("nand3", "nor3"), ("and2", "or2"), ("o21ai", "a21oi"), ("xor2", "xnor2")]


def target_of(netlist):
    found = [n for n in netlist.of_kind(r"_df") if re.search(TARGET, netlist.cells[n][1].get("Q", [""])[0])]
    if len(found) != 1:
        raise SystemExit(f"{len(found)} flip-flops on a net that matches {TARGET}")
    return found[0]


def gate_of_d(netlist, flop):
    """(instance, cell, other cell) of the gate that drives D. The other cell has the same pins and another function."""
    name = netlist.driver[netlist.pin(flop, "D")]
    kind = netlist.cells[name][0]
    for one, other in PARTNERS:
        for a, b in ((one, other), (other, one)):
            if f"_{a}_" in kind:
                return name, kind, kind.replace(f"_{a}_", f"_{b}_")
    raise SystemExit(f"{name} drives the flip-flop: no partner for {kind}")


def late_clock(sdf, flop, ns):
    pattern = rf"(\(INTERCONNECT \S+ {re.escape(flop)}\.CLK )(.*)\)$"

    def later(match):
        return match[1] + re.sub(r"-?\d+\.\d+", lambda v: f"{float(v[0]) + ns:.3f}", match[2]) + ")"

    text, count = re.subn(pattern, later, sdf.read_text(), flags=re.M)
    if count != 1:
        raise SystemExit(f"{count} wires to the clock of {flop} in the SDF")
    out = OUT / "gates/sdf" / "fault-hold.sdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    return out


def swapped(layout, cell, kind, other):
    """A netlist and an SDF where the instance is the other cell."""
    out = OUT / "gates/fault"
    out.mkdir(parents=True, exist_ok=True)
    name = re.escape(cell)
    text, count = re.subn(rf"{kind}(\s+{name}\s)", rf"{other}\1", layout.netlist.read_text())
    sdf, entries = re.subn(rf'\(CELLTYPE "{kind}"\)(\s+\(INSTANCE {name}\))',
                           rf'(CELLTYPE "{other}")\1', layout.sdf("typ").read_text())
    if count != 1 or entries != 1:
        raise SystemExit(f"{cell}: {count} instances in the netlist and {entries} in the SDF")
    (out / layout.netlist.name).write_text(text)
    (out / "swapped.sdf").write_text(sdf)
    return out / layout.netlist.name, out / "swapped.sdf"


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--fault", action="append", choices=["none", "clock", "hold", "cell"])
    args = parser.parse_args()
    need("vsim")
    layout = gate.Layout(args.layout)
    netlist = Netlist(layout.netlist)
    off = gate.sync_list(layout.netlist)
    build = gate.library(layout.netlist, layout.sdf("slow"))
    flop = target_of(netlist)
    gate_cell, kind, other = gate_of_d(netlist, flop)
    expect, _ = cases.reference(build, layout, off)
    env = {"CHIP_HZ": str(cases.HZ), "EXPECT": expect}
    rows, missed = [], 0
    for fault in args.fault or ["none", "clock", "hold", "cell"]:
        library, corner, what = build, "typ", "-"
        sdf = layout.sdf(corner)
        if fault == "clock":
            corner = "slow"
            sdf, what = cases.scaled(layout.sdf(corner), 2), f"{cases.PERIOD / 2:.3f} ns"
        elif fault == "hold":
            sdf, what = late_clock(sdf, flop, LATE_NS), f"{flop}.CLK +{LATE_NS} ns"
        elif fault == "cell":
            changed, sdf = swapped(layout, gate_cell, kind, other)
            library, what = gate.library(changed, layout.sdf("slow"), name="fault"), f"{gate_cell} {kind.split('_')[-2]} -> {other.split('_')[-2]}"
        case = OUT / "gates/faults" / fault
        result = gate.run(library, case, ROOT / "test/stress", corner, layout, off, env=env, sdf=sdf)
        if fault == "none":                      # the other corner that a fault uses has to pass too
            slow = gate.run(build, OUT / "gates/faults/none-slow", ROOT / "test/stress", "slow", layout, off, env=env)
            missed += not slow.functional or bool(slow.violations)
            rows.append(("none", "-", "slow", "passes" if slow.functional else "fails", len(slow.violations), "-",
                         "ok" if slow.functional and not slow.violations else "NOT AS EXPECTED"))
        failed = not result.functional
        reason = re.search(r"AssertionError: ([^\n]*)", result.text)
        detected = failed or bool(result.violations)
        ok = detected if fault != "none" else not detected
        missed += not ok
        rows.append((fault, what, corner, "fails" if failed else "passes", len(result.violations),
                     (reason[1][:60] if reason else "-"), "ok" if ok else "NOT AS EXPECTED"))
    print(f"\nThe bit: {flop}, the gate that drives it: {gate_cell}")
    table(("fault", "change", "corner", "test", "violations", "first failure", "verdict"), rows)
    return int(bool(missed))


if __name__ == "__main__":
    sys.exit(main())
