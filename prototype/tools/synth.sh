#!/bin/bash
# Cell area and logic delay of every block with the standard cells of IHP SG13CMOS5L. No placement and no wires.
# Usage: LIB=<folder with the two .lib files> tools/synth.sh [block ...]
#   sg13cmos5l_stdcell_typ_1p20V_25C.lib    area
#   sg13cmos5l_stdcell_slow_1p08V_125C.lib  delay
# Source: https://github.com/IHP-GmbH/IHP-Open-PDK, ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib
set -e
cd "$(dirname "$0")/.."
TYP=$LIB/sg13cmos5l_stdcell_typ_1p20V_25C.lib
SLOW=$LIB/sg13cmos5l_stdcell_slow_1p08V_125C.lib
[ -f "$TYP" ] && [ -f "$SLOW" ] || { sed -n '2,6p' "$0"; exit 1; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

cat > "$TMP/latch.v" <<'V'
module \$_DLATCH_P_ (input E, D, output Q); sg13cmos5l_dlhq_1 _TECHMAP_REPLACE_ (.GATE(E), .D(D), .Q(Q)); endmodule
V
printf 'set_driving_cell sg13cmos5l_buf_2\nset_load 15.0 [all_outputs]\n' > "$TMP/drive.sdc"
printf '%s\n' strash ifraig scorr dc2 'dch -f' 'map -B 0.9 -D 12000' topo 'buffer -c -N 12' 'upsize -D 12000' 'dnsize -D 12000' 'stime -p' > "$TMP/delay.abc"

block() {
   local prep="hierarchy -top $1; synth -top $1 -flatten; techmap -map $TMP/latch.v"
   local tie="hilomap -hicell sg13cmos5l_tiehi L_HI -locell sg13cmos5l_tielo L_LO; opt_clean -purge"
   yosys -q -p "read_liberty -lib $TYP; read_verilog -sv -Irtl rtl/*.v; $prep; dfflibmap -liberty $TYP; abc -liberty $TYP -D 14000; $tie; tee -o $TMP/$1.stat stat -liberty $TYP" > "$TMP/$1.log" 2>&1 \
      || { tail -5 "$TMP/$1.log"; return 1; }
   yosys -p "read_liberty -lib $SLOW; read_verilog -sv -Irtl rtl/*.v; $prep; dfflibmap -liberty $SLOW; abc -liberty $SLOW -constr $TMP/drive.sdc -script $TMP/delay.abc" > "$TMP/$1.delay" 2>/dev/null
   awk -v n="$1" '
      FILENAME ~ /stat$/ && /Chip area for (top )?module/ { area = $NF }
      FILENAME ~ /stat$/ && /^ +[0-9]+ .*cells$/          { cells = $1 }
      FILENAME ~ /stat$/ && /dfrbp/                       { ff += $1 }
      FILENAME ~ /stat$/ && /dlh/                         { latch += $1 }
      FILENAME ~ /delay$/ && match($0, /Delay = +[0-9.]+ ps/) { d = substr($0, RSTART + 7, RLENGTH - 10) }
      END { printf "%-8s %8.0f um2  %5d cells  %4d flip-flops  %4d latches  %5.2f ns\n", n, area, cells, ff, latch, d / 1000 }' "$TMP/$1.stat" "$TMP/$1.delay"
}
for b in "${@:-seq operands lu fabric crc pins host}"; do for m in $b; do block "$m" & done; done
wait
