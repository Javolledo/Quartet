#!/bin/bash
# Repeats the checks of this study in about a minute, with at most five processes. Needs yosys, iverilog and the python of the project.
#   ./run.sh                              functions, compiler, proofs, simulations of the loaded block and negative controls
#   ./run.sh prove NAME [STRUCTURE]       places one function and proves it equal to its Verilog
#   LIB=<folder> ./run.sh explore [SET]   the exploration, about ten minutes in all. LIB as in ../tools/synth.sh. Without it, no area
#   ./run.sh rtl [FILE]                   tests src/lu_fabric.sv, or another file with that module, with the programs and with random configurations
# Another python: PYTHON=<path> ./run.sh. It needs the package python-sat.
cd "$(dirname "$0")" || exit 1
PYTHON="${PYTHON:-../../.venv/bin/python}"
export PYTHONDONTWRITEBYTECODE=1
"$PYTHON" -c 'import pysat' 2> /dev/null || { echo "No python-sat in $PYTHON. Install it: uv pip install --python $PYTHON python-sat"; exit 1; }
RECOMMENDED="$("$PYTHON" -c 'import sys; sys.path.insert(0, "tools"); import explore; print(explore.around())')"
case "$1" in
   prove)   exec "$PYTHON" tools/compile.py -s "${3:-$RECOMMENDED}" --prove --spoil "${2:?function}" ;;
   explore) shift; exec "$PYTHON" tools/explore.py "$@" ;;
   "" | rtl) ;;
   *) sed -n '2,7p' "$0"; exit 1 ;;
esac
export TMP_RUN; TMP_RUN="$(mktemp -d)"; trap 'rm -rf "$TMP_RUN"' EXIT
fail=0

# the RTL of the chip in the place of the block of this study
if [ "$1" = rtl ]; then
   src="../../src"; rtl=("$src/quartet_pkg.sv" "$src/tech/cfg_word.sv" "${2:-$src/lu_fabric.sv}")
   "$PYTHON" tools/compile.py -s "$RECOMMENDED" -o "$TMP_RUN" --expect none > "$TMP_RUN/fit.log" || { cat "$TMP_RUN/fit.log"; exit 1; }
   words=$(sed -n 's/^localparam WORDS = \([0-9]*\);/\1/p' "$TMP_RUN/structure.vh")
   iverilog -g2012 -s random -I"$TMP_RUN" -o "$TMP_RUN/random.vvp" tb/random_config.sv rtl/block.v "${rtl[@]}" && vvp -n "$TMP_RUN/random.vvp" | tee "$TMP_RUN/random.log"
   grep -q '^PASS' "$TMP_RUN/random.log" || fail=1
   for f in $(ls functions | sed -n 's/\.v$//p' | grep -v '^lib$'); do
      mkdir "$TMP_RUN/$f"; cp "$TMP_RUN/$f.bit" "$TMP_RUN/$f/block.bit"
      iverilog -g2012 -s tb -Itb -DCFG_WORDS="$words" -o "$TMP_RUN/$f/tb.vvp" "tb/$f.v" rtl/lu.v rtl/adapter.sv "${rtl[@]}" || fail=1
      (cd "$TMP_RUN/$f" && timeout 60 vvp -n tb.vvp | grep -E '^(PASS|FAIL)')
   done > "$TMP_RUN/rtl.log"
   grep -v '^PASS' "$TMP_RUN/rtl.log"; echo "$(grep -c '^PASS' "$TMP_RUN/rtl.log") of $(ls functions/*.v | grep -vc 'lib.v') functions pass"
   [ "$(grep -c '^PASS' "$TMP_RUN/rtl.log")" = "$(ls functions/*.v | grep -vc 'lib.v')" ] && [ $fail = 0 ] && echo "ALL CHECKS PASS" && exit 0
   echo "SOMETHING FAILED"; exit 1
fi

echo "== Recommended block: placement, proof, and a spoiled configuration that the proof must reject"
"$PYTHON" tools/compile.py -s "$RECOMMENDED" -o "$TMP_RUN" --prove --spoil --expect none || fail=1

echo "== Block of the prototype with the same tools: the list of what does not fit is known"
"$PYTHON" tools/compile.py -s fixed=1,pinq=0 --prove \
   --expect can,can_crc,enc4b5b_tx,hdlc,i2s_target,jtag_target,ps2,sent_rx,tdm_slot,uart_parity,usb > "$TMP_RUN/old.log" || fail=1
grep -E 'LUT4|DOES NOT|ERROR|expected' "$TMP_RUN/old.log"

echo "== The tables and the positions of PROPOSAL.md, built again from its text"
"$PYTHON" tools/check_proposal.py "$TMP_RUN" || fail=1
for n in 12 14 16 18 20; do cmp "$TMP_RUN/structure_$n.vh" "tables/structure_$n.vh" || fail=1; done

echo "== For any configuration: no combinational loop, zeros while en = 0. With a configuration of zeros: zeros for any input and state"
cat > "$TMP_RUN/zero.v" <<'V'
module zero (input clk, rst_n, input [18:0] x, input [16*WORDS-1:0] c, output [13:0] s, off);
`include "structure.vh"
   lu_core u_zero (.clk(clk), .rst_n(rst_n), .en(1'b1), .x(x[NX-1:0]), .s(s), .c({16*WORDS{1'b0}}));
   lu_block #(.CFG(WORDS)) u_off (.clk(clk), .rst_n(rst_n), .en(1'b0), .x(x[16:0]), .s(off), .cfg_d(c[15:0]), .cfg_we(c[WORDS+15:16]));
endmodule
V
words=$(sed -n 's/^localparam WORDS = \([0-9]*\);/\1/p' "$TMP_RUN/structure.vh")
sed -i.old "s/input \[16\*WORDS-1:0\] c/input [$((16 * words - 1)):0] c/" "$TMP_RUN/zero.v"
yosys -q -p "read_verilog -sv -I$TMP_RUN rtl/block.v; hierarchy -top lu_core; synth -top lu_core -flatten; scc -expect 0" > "$TMP_RUN/loop.log" 2>&1 \
   && echo "  no loop" || { echo "  ERROR: loops"; tail -3 "$TMP_RUN/loop.log"; fail=1; }
yosys -p "read_verilog -sv -I$TMP_RUN rtl/block.v $TMP_RUN/zero.v; hierarchy -top zero; proc; flatten; opt_clean; async2sync; dffunmap; opt_expr
   sat -verify -tempinduct -prove s 0 -prove off 0 zero" > "$TMP_RUN/zero.log" 2>&1 \
   && echo "  zeros proved" || { echo "  ERROR: not zero"; tail -3 "$TMP_RUN/zero.log"; fail=1; }

echo "== Each testbench three times: with the Verilog of the function, with the loaded block, and with the spoiled block, which must fail"
one() {
   local f=$1 d="$TMP_RUN/$1" words=$2 ok=1 a b c
   mkdir "$d" "$d/bad"; cp "$TMP_RUN/structure.vh" "$d"
   cp "$TMP_RUN/$f.bit" "$d/block.bit"; cp "$TMP_RUN/$f.bad.bit" "$d/bad/block.bit"
   iverilog -g2012 -s tb -Itb -o "$d/source.vvp" "tb/$f.v" rtl/lu.v "$TMP_RUN/$f.w.v" functions/lib.v "functions/$f.v" || ok=0
   iverilog -g2012 -s tb -Itb -I"$d" -DCFG_WORDS="$words" -o "$d/block.vvp" "tb/$f.v" rtl/lu.v rtl/block.v || ok=0
   a=$(timeout 60 vvp -n "$d/source.vvp" | grep -E '^(PASS|FAIL)')
   b=$(cd "$d" && timeout 60 vvp -n block.vvp | grep -E '^(PASS|FAIL)')
   c=$(cd "$d/bad" && timeout 60 vvp -n ../block.vvp | grep -E '^(PASS|FAIL)')
   [[ $ok = 1 && $a = PASS* && $b = "$a" && $c = FAIL* ]] && echo "  ok     $a" || echo "  ERROR  $f: source '$a', block '$b', spoiled '$c'"
}
export -f one
ls functions | sed -n 's/\.v$//p' | grep -v '^lib$' | xargs -P 5 -I{} bash -c 'one {} '"$words" | sort > "$TMP_RUN/sim.log"
grep -v '  ok ' "$TMP_RUN/sim.log"
echo "  $(grep -c '  ok ' "$TMP_RUN/sim.log") of $(ls functions/*.v | grep -vc 'lib.v') functions pass"
[ "$(grep -c '  ok ' "$TMP_RUN/sim.log")" = "$(ls functions/*.v | grep -vc 'lib.v')" ] || fail=1

[ $fail = 0 ] && echo "ALL CHECKS PASS" || { echo "SOMETHING FAILED"; exit 1; }
