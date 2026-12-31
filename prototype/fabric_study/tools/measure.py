#!/usr/bin/env python3
"""Cell area and delay of a structure with the standard cells of IHP SG13CMOS5L. Synthesis only: no placement and no wires.

Usage: LIB=<folder with the two .lib files, see ../tools/synth.sh> measure.py [n=20,first=12,...]
"""
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import structure

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LATCH, OWN = 27.216, 10.0                           # sg13cmos5l_dlhrq_1, and the hypothetical cell of the brief
FF = 67.1328                                        # sg13cmos5l_dfrbpq_1 (48.99) and its enable, measured by enable_cost()
STUB = "(* blackbox *) module cfg_cell (input we, d, rst_n, output q); endmodule\n"
# the recipe of ../tools/synth.sh
DELAY = ["strash", "ifraig", "scorr", "dc2", "dch -f", "map -B 0.9 -D 12000", "topo", "buffer -c -N 12", "upsize -D 12000",
         "dnsize -D 12000", "stime -p"]


def yosys(script):
    r = subprocess.run(["yosys", "-p", script], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    if r.returncode:
        raise RuntimeError("yosys: " + (r.stdout + r.stderr)[-400:])
    return r.stdout


def libs():
    folder = os.environ.get("LIB", "")
    typ, slow = (f"{folder}/sg13cmos5l_stdcell_{c}.lib" for c in ("typ_1p20V_25C", "slow_1p08V_125C"))
    if not (os.path.exists(typ) and os.path.exists(slow)):
        raise SystemExit("set LIB to the folder with the Liberty files, see ../tools/synth.sh")
    return typ, slow


def chip_area(text):
    return float(re.findall(r"Chip area for (?:top )?module.*: *([0-9.]+)", text)[-1])


def measure(st):
    """Returns (area without configuration bits in um2, delay in ns at the slow corner)."""
    typ, slow = libs()
    with tempfile.TemporaryDirectory() as tmp:
        with open(f"{tmp}/structure.vh", "w") as out:
            out.write(st.header())
        with open(f"{tmp}/stub.v", "w") as out:
            out.write(STUB)
        with open(f"{tmp}/drive.sdc", "w") as out:
            out.write("set_driving_cell sg13cmos5l_buf_2\nset_load 15.0 [all_outputs]\n")
        with open(f"{tmp}/delay.abc", "w") as out:
            out.write("\n".join(DELAY) + "\n")
        yosys(f"read_verilog -sv -DCONFIG_CELL -I{tmp} {tmp}/stub.v {HERE}/rtl/block.v; chparam -set CFG {st.words} lu_block; "
              f"synth -top lu_block -flatten; write_rtlil {tmp}/net.il")
        area = chip_area(yosys(f"read_liberty -lib {typ}; read_rtlil {tmp}/net.il; dfflibmap -liberty {typ}; abc -liberty {typ} -D 14000; "
                               f"opt_clean -purge; stat -liberty {typ}"))
        text = yosys(f"read_liberty -lib {slow}; read_rtlil {tmp}/net.il; dfflibmap -liberty {slow}; "
                     f"abc -liberty {slow} -constr {tmp}/drive.sdc -script {tmp}/delay.abc")
    return area, float(re.findall(r"Delay = +([0-9.]+) ps", text)[-1]) / 1000


def enable_cost():
    """Area per bit of 16 flip-flops with a shared enable, to check the constant FF."""
    typ, _ = libs()
    with tempfile.TemporaryDirectory() as tmp:
        with open(f"{tmp}/t.v", "w") as out:
            out.write("module t (input clk, rst_n, we, input [15:0] d, output reg [15:0] q);\n"
                      "always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (we) q <= d;\nendmodule\n")
        return chip_area(yosys(f"read_verilog {tmp}/t.v; synth -top t; dfflibmap -liberty {typ}; abc -liberty {typ}; "
                               f"opt_clean -purge; stat -liberty {typ}")) / 16


def areas(st, logic):
    return {"flip-flop": logic + st.bits * FF, "latch": logic + st.bits * LATCH, "own cell": logic + st.bits * OWN}


if __name__ == "__main__":
    s = structure.parse(sys.argv[1] if len(sys.argv) > 1 else "")
    logic, delay = measure(s)
    print(f"{s.bits} bits, {s.words} words, logic {logic:.0f} um2, {delay:.2f} ns, " +
          ", ".join(f"{k} {v:.0f} um2" for k, v in areas(s, logic).items()))
