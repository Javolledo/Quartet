#!/bin/bash
# Area and speed of one module of src/ after synthesis with the IHP cells, before placement.
#   phys/area.sh <module> [NAME=value ...]        parameters of the module, for example N_CLUSTER=2
#   FF=1 phys/area.sh <module>                    configuration in flip-flops instead of latches
#   BOX=lu_fabric phys/area.sh lu                 leaves a module out, but keeps the logic around it
# IHP_LIB is the folder with the two .lib files of sg13cmos5l_stdcell (default: .local/ihp).
# The time is the longest logic between flip-flops in the slow corner. A flip-flop adds about 0.7 ns, and layout more.
root="$(cd "$(dirname "$0")/.." && pwd)"
lib="${IHP_LIB:-$root/.local/ihp}"
typ="$lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib"
slow="$lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib"
[ -f "$typ" ] && [ -f "$slow" ] || { echo "No cell library in $lib. Set IHP_LIB."; exit 1; }
top="${1:?module}"; shift
parameters=""
for pair in "$@"; do parameters+=" -chparam ${pair%%=*} ${pair#*=}"; done
[ -n "$BOX" ] && box="blackbox *$BOX*" || box=""
[ -n "$FF" ] && defines="-DSRAM_MACRO" || defines="-DSRAM_MACRO -DCFG_LATCH"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
cd "$root/src" || exit 1
files="$(tr '\n' ' ' < files.f)"
if ! yosys -q -p "read_verilog -sv $defines $files" > /dev/null 2>&1; then
   # Somebody is writing one of the files. Go on without those that cannot be read.
   good=""
   for file in $files; do
      if yosys -q -p "read_verilog -sv $defines quartet_pkg.sv $([ $file = quartet_pkg.sv ] || echo $file)" > /dev/null 2>&1
      then good+=" $file"; else echo "Left out, it has errors: $file"; fi
   done
   files="$good"
fi
echo '(* blackbox *) module RM_IHPSG13_1P_1024x16_c2_bm_bist (input A_CLK, A_MEN, A_WEN, A_REN, A_DLY, input [9:0] A_ADDR,
   input [15:0] A_DIN, A_BM, output [15:0] A_DOUT, input A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN,
   input [9:0] A_BIST_ADDR, input [15:0] A_BIST_DIN, A_BIST_BM); endmodule' > "$tmp/macro.v"
printf 'set_driving_cell sg13cmos5l_buf_2\nset_load 15.0 [all_outputs]\n' > "$tmp/drive.sdc"
printf '%s\n' strash ifraig scorr dc2 'dch -f' 'map -B 0.9 -D 12000' topo 'buffer -c -N 12' 'upsize -D 12000' \
   'dnsize -D 12000' 'stime -p' > "$tmp/delay.abc"
read_all="read_verilog $tmp/macro.v; read_verilog -sv $defines $files; hierarchy -check -top $top$parameters; $box; synth -top $top -flatten"
yosys -q -p "read_liberty -lib $typ; $read_all; dfflibmap -liberty $typ; abc -liberty $typ -D 14000; opt_clean -purge
   tee -o $tmp/stat.txt stat -liberty $typ" > "$tmp/area.log" 2>&1 &
yosys -p "read_liberty -lib $slow; $read_all; dfflibmap -liberty $slow
   abc -liberty $slow -constr $tmp/drive.sdc -script $tmp/delay.abc" > "$tmp/delay.log" 2>&1 &
wait
[ -s "$tmp/stat.txt" ] || { grep -E 'ERROR|error' "$tmp/area.log" | head -5; exit 1; }
awk -v name="$top $*" '
   FILENAME ~ /stat/ && /Chip area for/                { area = $NF }
   FILENAME ~ /stat/ && /^ +[0-9]+ .*cells$/           { cells = $1 }
   FILENAME ~ /stat/ && /sg13cmos5l_s?dfrbp/           { flops += $1 }
   FILENAME ~ /stat/ && /sg13cmos5l_dl/                { latches += $1 }
   FILENAME ~ /delay/ && match($0, /Delay = +[0-9.]+ ps/) { delay = substr($0, RSTART + 7, RLENGTH - 10) }
   END { printf "%-16s %8.0f um2  %5d cells  %4d flip-flops  %4d latches  %5.2f ns\n", name, area, cells, flops, latches, delay / 1000 }
' "$tmp/stat.txt" "$tmp/delay.log"
