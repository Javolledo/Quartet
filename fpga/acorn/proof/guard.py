"""Proves that flash_guard.sv lets no order reach the flash but identity, status and read.

    python fpga/acorn/proof/guard.py        # Yosys with its ABC, and Icarus
    python fpga/acorn/proof/guard.py --write DIR    # only writes the spoiled copies, for vivado_copies.tcl

1. The rules of flash_rules.sv, for any inputs and any number of clocks (property directed reachability of ABC).
2. All 256 first bytes in simulation (guard_tb.sv) with the chip at 30 and at 60 MHz, and once each through the netlist for the FPGA.
3. Spoiled copies of the guard: the proof has to reject each one, by the rule that it breaks."""
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUARD = HERE.parent / "flash_guard.sv"
RULES = ("only 9F, 05 and 03", "data stable around a clock", "CS apart from a clock", "closed for ever",
         "released only with CS high", "spare clocks spent", "CS high for 4 clocks", "released until the program asks",
         "released until the FPGA has started")
CLOCKS = {30: "16.667", 60: "8.333"}            # MHz of the chip: half a clock in ns
# What is spoiled, the text, what replaces it, the rule that has to notice, and whether the simulation has to notice too.
# None: no rule can, because there a reset lasts whole clocks.
BROKEN = [
    ("06, write enable, is in the list", "{8'h9F, 8'h05, 8'h03}", "{8'h9F, 8'h05, 8'h06}", 0, True),
    ("any first byte", "allowed = (cnt_bit_q == BYTE_BITS);", "allowed = 1'b1;", 0, True),
    ("the last bit is not compared", "allowed = (cnt_bit_q == BYTE_BITS);", "allowed = (cnt_bit_q >= 4'd7);", 0, True),
    ("compares the pin of the chip, not the pad", "== {first_q, mosi_q}", "== {first_q, mosi_i}", 0, True),
    ("the data follows at any time", "end else if (!sck_i) begin\n               mosi_next = mosi_i;",
     "end\n            if (!cs_n_i) begin\n               mosi_next = mosi_i;", 1, False),
    ("CS and the clock go up together", "sck_next   = sck_q; ", "sck_next   = sck_i; ", 2, False),
    ("a wrong order is forgotten", "closed_next   = closed_q;", "closed_next   = closed_q && on_i;", 3, False),
    ("closed does not count", "!sck_i && !closed_q)", "!sck_i)", 3, True),
    ("no spare clocks", "sck_next = (cnt_q >= SPARE_FROM) && cnt_q[0];", "sck_next = 1'b0;", 5, True),
    ("no time between two orders", "if ((cnt_q == GAP) &&", "if (", 6, False),
    ("a reset releases the pads at once", "assign released_o = released_q;", "assign released_o = released_q || !rst_n;", 4, True),
    ("the release does not wait for CS", "released_next && (released_q || (&high_q))", "released_next", 4, True),
    ("CS low for less than a clock is forgotten", "{high_q[0], cs_n_next};", "{high_q[0], cs_n_q};", None, True),
    ("no first value for the release", "released_q = 1'b1;", "released_q = 1'b0;", 7, False),
    ("no first value for CS", "cs_n_q = 1'b1, sck_q", "cs_n_q = 1'b0, sck_q", 7, False),
    ("does not wait for EOS", "if (on_i && eos_i) begin", "if (on_i) begin", 8, True),
]


def command(*argv, limit=600):
    done = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=limit)
    return done.returncode, done.stdout + done.stderr


def prove_rule(guard, rule, work):
    return prove((guard, HERE / "flash_rules.sv"), rule, work)


def prove(files, rule, work, bound=None):
    """'proved', 'broken after N clocks', or what the tools said, of bad_o of the module flash_rules in these files.
    bound: only look for an error in so many clocks, for 2 s."""
    aig = Path(work, "rule%s.aig" % rule)
    choose = "" if rule is None else "chparam -set RULE %d flash_rules; " % rule
    status, text = command("yosys", "-q", "-p", "read_verilog -sv %s; %s"
                           "hierarchy -check -top flash_rules; proc; flatten; async2sync; opt -nodffe -nosdff; techmap; "
                           "opt -fast -nodffe -nosdff; dffunmap; aigmap; opt_clean; write_aiger -zinit %s"
                           % (" ".join(map(str, files)), choose, aig))
    if status:
        raise SystemExit("Yosys: " + text[-600:])
    search = "bmc3 -F %d -T 2" % bound if bound else "pdr -T 300"
    _, text = command("yosys-abc", "-c", "read_aiger %s; strash; print_stats; %s" % (aig, search))
    broken = re.search(r"asserted in frame (\d+)", text)
    if "Property proved" in text:
        return "proved"
    return "broken after %s clocks" % broken[1] if broken else "no answer: " + text.strip()[-300:]


def simulate(guard, first=0, last=255, *options, mhz=30):
    """What guard_tb.sv says of these first bytes. It stops at the first error. options: more for Icarus."""
    with tempfile.TemporaryDirectory() as work:
        out = Path(work, "tb")
        status, text = command("iverilog", "-g2012", "-DHALF_NS=" + CLOCKS[mhz], "-o", out, *options, guard, HERE / "guard_tb.sv")
        if status:
            raise SystemExit("Icarus: " + text[-600:])
        said = command("vvp", "-n", out, "+first=%d" % first, "+last=%d" % last)[1]
        return [line for line in said.splitlines() if line.startswith(("ok:", "FAILED"))][-1]


def netlist():
    """Each first byte through the netlist that Yosys makes of the guard for the FPGA: how many are right."""
    with tempfile.TemporaryDirectory() as work:
        cells, out = Path(work, "guard.v"), Path(work, "tb")
        status, text = command("yosys", "-q", "-p", "read_verilog -sv %s; synth_xilinx -family xc7 -flatten -abc9 -top "
                               "flash_guard -noiopad; write_verilog -noattr %s" % (GUARD, cells))
        models = command("yosys-config", "--datdir")[1].strip() + "/xilinx/cells_sim.v"
        if not status:
            status, text = command("iverilog", "-g2012", "-DNETLIST", "-o", out, "-s", "guard_tb", cells,
                                   HERE / "guard_tb.sv", models)
        if status:
            raise SystemExit("netlist: " + text[-600:])
        return sum("ok:" in command("vvp", "-n", out, "+first=%d" % n)[1] for n in range(256))


def spoil(case):
    """The text of a spoiled copy."""
    what, old, new = case[:3]
    text = GUARD.read_text()
    assert text.count(old) == 1, (what, text.count(old))
    return text.replace(old, new)


def spoiled(case):
    rule, in_simulation = case[3:]
    with tempfile.TemporaryDirectory() as work:
        copy = Path(work, "flash_guard.sv")
        copy.write_text(spoil(case))
        return (prove_rule(copy, rule, work) if rule is not None else None,
                [simulate(copy, mhz=mhz) for mhz in CLOCKS] if in_simulation else [])


def write_copies(folder):
    """good.sv and 01.sv to 16.sv, in the order of BROKEN."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "good.sv").write_text(GUARD.read_text())
    for number, case in enumerate(BROKEN, 1):
        (folder / ("%02d.sv" % number)).write_text(spoil(case))


def main():
    good = True
    with tempfile.TemporaryDirectory() as work, ThreadPoolExecutor(4) as pool:
        quarters = [(mhz, pool.submit(simulate, GUARD, first, first + 63, mhz=mhz))
                    for mhz in CLOCKS for first in range(0, 256, 64)]
        for rule, answer in zip(RULES, pool.map(lambda n: prove_rule(GUARD, n, work), range(len(RULES)))):
            good &= answer == "proved"
            print("%-11s %s %s" % ("proved" if answer == "proved" else "FAILED", rule, "" if answer == "proved" else answer),
                  flush=True)
        for mhz, quarter in quarters:
            good &= quarter.result().startswith("ok:")
            print("simulation  %d MHz, %s" % (mhz, quarter.result()), flush=True)
        right = netlist()
        good &= right == 256
        print("netlist     %d of 256 first bytes go through or are stopped as they should" % right, flush=True)
        for (what, _, _, rule, _), (answer, lines) in zip(BROKEN, pool.map(spoiled, BROKEN)):
            seen = (answer or "broken").startswith("broken") and all(line.startswith("FAILED") for line in lines)
            good &= seen
            said = (["%s: %s" % (RULES[rule], answer)] if answer else []) + (["simulation at 30 and 60 MHz: " + ", ".join(lines)] if lines else [])
            print("%-11s spoiled: %-42s %s" % ("rejected" if seen else "NOT NOTICED", what, "; ".join(said)), flush=True)
    return not good


if __name__ == "__main__":
    if sys.argv[1:2] == ["--write"] and len(sys.argv) == 3:
        sys.exit(write_copies(Path(sys.argv[2])))
    sys.exit(main())
