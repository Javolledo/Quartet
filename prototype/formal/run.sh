#!/bin/bash
# Proves that threads 1 to 3 cannot affect thread 0, with the SAT solver of Yosys: base case, induction step,
# and a run with one assumption removed that must fail.
cd "$(dirname "$0")/.."
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
prove() {
   yosys -p "read_verilog -sv -formal $2 rtl/seq.v formal/iso.sv; prep -top iso -flatten; memory_map; async2sync; dffunmap; opt -full; sat $3 -tempinduct -prove-asserts -set-assumes" > "$TMP/$1.log" 2>&1
}
prove base "" "-seq 2 -set-at 1 rst_n 0 -set-at 2 rst_n 1 -set-at 3 rst_n 1 -set-at 4 rst_n 1 -set-at 5 rst_n 1 -maxsteps 5 -tempinduct-baseonly" &
prove step "" "-tempinduct-inductonly -maxsteps 2" &
prove broken "-DBREAK" "-tempinduct-inductonly -maxsteps 2" &
wait
status=0
check() { if grep -q "$2" "$TMP/$1.log"; then echo "PASS isolation, $3"; else echo "FAIL isolation, $3"; tail -3 "$TMP/$1.log"; status=1; fi; }
check base   "Reached maximum number of time steps -> proved base case" "base case, 5 clocks from reset"
check step   "Induction step proven: SUCCESS!" "induction step"
check broken "Reached maximum number of time steps -> proof failed" "must fail with a different program in thread 0, and it does"
exit $status
