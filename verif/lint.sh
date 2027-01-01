#!/bin/bash
# Lint of the RTL (rule T-05), with one and two clusters: Verilator with every warning, Icarus and Yosys, the coding
# rules that a program can read (rules.py), and clocks, resets, synchronisers, outputs and latches (structure.py).
# Any message is an error. Usage: verif/lint.sh
cd "$(dirname "$0")/../src" || exit 1
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
files=(); while read -r f; do files+=("$f"); done < files.f
top=tt_um_javolledo_quartet
# The library cell of the configuration latches, only for its ports.
echo 'module sg13cmos5l_dlhrq_1 (input D, GATE, RESET_B, output Q); assign Q = D & GATE & RESET_B; endmodule' > "$work/sg13cmos5l_dlhrq_1.sv"
python3 ../verif/rules.py > "$work/rules" 2>&1 &
python3 ../verif/structure.py > "$work/structure" 2>&1 &
for n in 1 2; do
   verilator --lint-only -Wall --top-module $top -GN_CLUSTER=$n "${files[@]}" > "$work/verilator.$n" 2>&1 &
   verilator --lint-only -Wall -DCFG_LATCH --top-module $top -GN_CLUSTER=$n "${files[@]}" "$work/sg13cmos5l_dlhrq_1.sv" > "$work/verilator.latch.$n" 2>&1 &
   iverilog -g2012 -Wall -Wno-timescale -s $top -P$top.N_CLUSTER=$n -o /dev/null "${files[@]}" > "$work/icarus.$n" 2>&1 &
   # No latch, no loop and no net with two drivers. The memories of the simulation model stay as memories.
   yosys -q -e "" -p "read_verilog -sv ${files[*]}; chparam -set N_CLUSTER $n $top; hierarchy -check -top $top; proc; flatten; opt_clean;
      check -assert; select -assert-none t:\$dlatch t:\$_DLATCH*" > "$work/yosys.$n" 2>&1 &
done
wait
bad=0
rm "$work/sg13cmos5l_dlhrq_1.sv"
for log in "$work"/*; do
   if [ -s "$log" ] && grep -qv '^- ' "$log"; then bad=1; echo "== $(basename "$log")"; grep -v '^- ' "$log" | head -40; else echo "$(basename "$log"): clean"; fi
done
exit $bad
