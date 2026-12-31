"""Step 3, first part: what each SDF puts into the simulator, and which checks are off.

For each corner the netlist is loaded with its SDF, no test runs, and the simulator writes back every delay and
limit that it holds. They are compared with the SDF. Step 4 is checked here too: the timing checks are off in the
17 cells of syncs.py and on in every other flip-flop, latch and memory."""
import re
import subprocess
import sys
from argparse import ArgumentParser
from collections import Counter

from common import OUT, need, table, wait_memory
import gate
import sram
from netgraph import Netlist

KINDS = ("SETUP", "HOLD", "RECOVERY", "REMOVAL", "WIDTH")
WHICH = {"slow": 2, "typ": 1, "fast": 0}          # of min:typ:max, the one that -sdfmax, -sdftyp and -sdfmin take
TRIPLE = r"\((-?[\d.]+):(-?[\d.]+):(-?[\d.]+)\)"
# The only thing that may stay without a delay: a reset never makes Q rise.
EXPECTED_LEFT = "(negedge RESET_B => Q) = (0, 0) : (IATE:01)"


def limits(sdf, which):
    """Counter of (kind, limit in ps)."""
    found = re.findall(rf"^\s*\(({'|'.join(KINDS)}) .*{TRIPLE}\)\s*$", sdf, re.M)
    return Counter((m[0], round(float(m[1 + which]) * 1000)) for m in found)


def interconnects(sdf, which):
    """(entries, entries with no delay in this corner)"""
    found = re.findall(rf"\(INTERCONNECT \S+ \S+ {TRIPLE}(?: {TRIPLE})?\)", sdf)
    zero = sum(1 for m in found if not float(m[which]) and not float(m[3 + which] or 0))
    return len(found), zero


def checks_of(status, netlist):
    """From tcheck_status. (cells seen, cells that the list switched off, of those the ones only in part,
    checks that the simulator switched off itself, of those the ones not explained). tcheck_set writes MsgOff;
    the simulator writes MsgOFF where an input is constant and the check can never fire."""
    seen, listed, part, itself, strange = 0, [], [], 0, []
    for block in re.split(r"^(?=/bench/chip/)", status, flags=re.M):
        if not block.startswith("/bench/chip/"):
            continue
        seen += 1
        name = block.split(":\n")[0][len("/bench/chip/"):].strip()
        lines = [line for line in block.split("\n") if re.search(r"Msg(On|Off|OFF)\b", line)]
        if any("MsgOff" in line for line in lines):
            listed.append(name)
            if any("MsgOn" in line for line in lines):
                part.append(name)
        for line in lines:
            if "MsgOFF" not in line:
                continue
            itself += 1
            tied_reset = "WIDTH (negedge  RESET_B)" in line and netlist.source(netlist.pin(name, "RESET_B")) == ("tie", 1)
            bist = "RM_IHPSG" in netlist.cells[name][0] and "A_BIST_" in line
            if not tied_reset and not bist:
                strange.append(f"{name}: {line.strip()}")
    return seen, listed, part, itself, strange


def load(corner, build, layout, off, sequential):
    case = OUT / "gates/annotate" / corner
    gate.prepare(case, build, off)
    # As in a run: checks_off.do switches them on when rst_n rises.
    lines = ["source checks_off.do", "force /bench/rst_n 1'b1", "run 100 ns", "set status [open status.txt w]"]
    lines += [f"puts $status [tcheck_status {{/bench/chip/{name}{' ' if name[0] == chr(92) else ''}}}]"
              for name in sequential]
    lines += ["close $status", "write timing -recursive /bench/chip -file annotated.txt", "quit -f"]
    (case / "probe.do").write_text("\n".join(lines) + "\n")
    args = gate.sim_args(corner, layout.sdf(corner), case)
    args = args[:args.index("-do")]
    wait_memory()
    with open(case / "load.log", "wb") as log:
        code = subprocess.call(["vsim", "-c", *args, "+sdf_verbose", "-sdfreport=unannotated.txt", "top.bench",
                                "-do", "source probe.do"], cwd=case, stdout=log, stderr=subprocess.STDOUT)
    text = (case / "load.log").read_text(errors="replace")
    if code or "** Error" in text:
        raise SystemExit(f"{corner}: the simulator did not load the netlist with the SDF, see {case}/load.log")
    return case, text


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--corner", action="append", choices=list(gate.CORNERS))
    args = parser.parse_args()
    need("vsim")
    layout = gate.Layout(args.layout)
    netlist = Netlist(layout.netlist)
    sequential = netlist.of_kind(r"_df|_dl[hl]|RM_IHPSG")
    off = gate.sync_list(layout.netlist)
    build = gate.library(layout.netlist, layout.sdf("slow"))

    checks, delays, failures = [], [], []
    for corner in args.corner or list(gate.CORNERS):
        case, log = load(corner, build, layout, off, sequential)
        sdf = layout.sdf(corner).read_text()
        wrapper = sram.text(layout.sdf(corner))[0]
        if wrapper != (build / f"{sram.MODULE}.v").read_text():
            failures.append(f"{corner}: the SRAM of this SDF needs another wrapper")
        dump = (case / "annotated.txt").read_text(errors="replace")

        in_sdf = limits(sdf, WHICH[corner])
        in_sim = Counter((k, int(v)) for k, v in
                         re.findall(rf"^\s+({'|'.join(KINDS)}): .*: (-?\d+)\s*$", dump, re.M))
        for kind in KINDS:
            wanted = {v: n for (k, v), n in in_sdf.items() if k == kind}
            got = {v: n for (k, v), n in in_sim.items() if k == kind}
            negative = sum(n for v, n in wanted.items() if v < 0)
            checks.append((corner, kind, sum(wanted.values()), sum(got.values()), negative,
                           sum(n for v, n in got.items() if v < 0), "same" if wanted == got else "DIFFERENT"))
            if wanted != got or not wanted:
                failures.append(f"{corner}: {kind} limits in the simulator are not the ones of the SDF")

        entries, zero = interconnects(sdf, WHICH[corner])
        at_port = len(re.findall(r"^\s+From port ", dump, re.M))
        at_driver = len(set(re.findall(r"\.sdf\((\d+)\): Annotating cell drivers of INTERCONNECT", log)))
        report = (case / "unannotated.txt").read_text(errors="replace")
        left = Counter(line.split(":", 1)[1].strip() for line in report.split("\n") if re.match(r"\s+\d+: ", line))
        other = sum(n for text, n in left.items() if text != EXPECTED_LEFT)
        zeroed = len(re.findall(r"vsim-3316|vsim-3616|[Nn]egative timing check limit", log))
        delays.append((corner, sdf.count("(IOPATH "), other, left[EXPECTED_LEFT], entries, at_port, at_driver, zero,
                       zeroed))
        if other:
            failures.append(f"{corner}: {other} paths or checks without annotation, see {case}/unannotated.txt")
        if entries != at_port + at_driver + zero:
            failures.append(f"{corner}: {entries - at_port - at_driver - zero} INTERCONNECT entries unaccounted")
        if zeroed:
            failures.append(f"{corner}: the simulator changed {zeroed} negative limits")

        seen, listed, part, itself, strange = checks_of((case / "status.txt").read_text(), netlist)
        if seen != len(sequential) or sorted(listed) != sorted(off) or part or strange:
            failures.append(f"{corner}: the list switched off the checks of {len(listed)} cells ({len(part)} only "
                            f"in part) of {seen}, {len(off)} of {len(sequential)} expected; "
                            f"{len(strange)} checks off that nobody asked for {strange[:3]}")
        print(f"{corner}: checks off by the list in {len(listed)} of {seen} flip-flops, latches and memories; "
              f"{itself} more checks off on constant inputs (reset tied high, BIST of the memories)", flush=True)

    print("\nLimits of the SDF and limits that the simulator holds (ps, compared value by value)")
    table(("corner", "check", "in SDF", "in sim", "negative in SDF", "negative in sim", "values"), checks)
    print("\nDelays. 'left' = specify paths and checks with no value; reset edge = Q cannot rise on reset")
    table(("corner", "IOPATH", "left", "reset edge", "INTERCONNECT", "= at input", "+ at driver", "+ zero",
           "limits zeroed"), delays)
    for failure in failures:
        print("FAIL:", failure)
    print("ok" if not failures else f"{len(failures)} failures")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
