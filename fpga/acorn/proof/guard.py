"""Proves that flash_guard.sv lets no order reach the flash but identity, status and read.

    python fpga/acorn/proof/guard.py        # Yosys with its ABC, and Icarus

1. The rules of flash_rules.sv, for any inputs and any number of clocks (property directed reachability of ABC).
2. All 256 first bytes in simulation (guard_tb.sv), and once each through the netlist for the FPGA.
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
         "released only with CS high", "spare clocks spent", "CS high for 4 clocks")
# What is spoiled, the text, what replaces it, the rule that has to notice, and whether the simulation has to notice too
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
    ("released at once", "if (cs_n_i || !on_i) begin", "if (!on_i) begin\n               released_next = 1'b1;\n"
     "               cs_n_next = 1'b0;\n            end else if (cs_n_i) begin", 4, False),
    ("no time between two orders", "if ((cnt_q == GAP) &&", "if (", 6, False),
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


def simulate(guard, first=0, last=255, *options):
    """What guard_tb.sv says of these first bytes. It stops at the first error. options: more for Icarus."""
    with tempfile.TemporaryDirectory() as work:
        out = Path(work, "tb")
        status, text = command("iverilog", "-g2012", "-o", out, *options, guard, HERE / "guard_tb.sv")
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


def spoiled(case):
    what, old, new, rule, in_simulation = case
    text = GUARD.read_text()
    assert text.count(old) == 1, (what, text.count(old))
    with tempfile.TemporaryDirectory() as work:
        copy = Path(work, "flash_guard.sv")
        copy.write_text(text.replace(old, new))
        return prove_rule(copy, rule, work), simulate(copy) if in_simulation else None


def main():
    good = True
    with tempfile.TemporaryDirectory() as work, ThreadPoolExecutor(4) as pool:
        quarters = [pool.submit(simulate, GUARD, first, first + 63) for first in range(0, 256, 64)]
        for rule, answer in zip(RULES, pool.map(lambda n: prove_rule(GUARD, n, work), range(len(RULES)))):
            good &= answer == "proved"
            print("%-11s %s %s" % ("proved" if answer == "proved" else "FAILED", rule, "" if answer == "proved" else answer),
                  flush=True)
        for quarter in quarters:
            good &= quarter.result().startswith("ok:")
            print("simulation  " + quarter.result(), flush=True)
        right = netlist()
        good &= right == 256
        print("netlist     %d of 256 first bytes go through or are stopped as they should" % right, flush=True)
        for (what, _, _, rule, _), (answer, line) in zip(BROKEN, pool.map(spoiled, BROKEN)):
            seen = answer.startswith("broken") and (line is None or line.startswith("FAILED"))
            good &= seen
            print("%-11s spoiled: %-42s %s: %s%s" % ("rejected" if seen else "NOT NOTICED", what, RULES[rule], answer,
                                                    "; simulation " + line if line else ""), flush=True)
    return not good


if __name__ == "__main__":
    sys.exit(main())
