#!/bin/bash
# Lint of src/ with the three tools that read the chip: Verilator, Icarus and Yosys. Ends with an error if any complains.
# RELAX=1 allows unused and undriven signals, while some blocks are still empty.
cd "$(dirname "$0")/../src" || exit 1
options=(--lint-only -Wall -Wno-PINCONNECTEMPTY)
[ -n "$RELAX" ] && options+=(-Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-UNDRIVEN)
files=(); core=()
while read -r file; do
   files+=("$file")
   [ "$file" = tt_um_quartet.sv ] || core+=("$file")
done < files.f
bad=0
report() { if [ -n "$2" ]; then echo "== $1"; echo "$2" | head -40; bad=1; fi; }
for n in 1 2; do
   report "Verilator, $n cluster(s)" "$(verilator "${options[@]}" --top-module core -GN_CLUSTER=$n "${core[@]}" 2>&1 | grep -E '^%')"
done
report "Verilator, top" "$(verilator "${options[@]}" --top-module tt_um_quartet "${files[@]}" 2>&1 | grep -E '^%')"
report "Icarus" "$(iverilog -g2012 -Wall -s tt_um_quartet -o /dev/null "${files[@]}" 2>&1 | grep -v timescale)"
report "Yosys" "$(yosys -q -p "read_verilog -sv ${files[*]}; hierarchy -check -top tt_um_quartet; proc; check -assert" 2>&1)"
[ $bad = 0 ] && echo "Lint clean"
exit $bad
