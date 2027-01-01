#!/usr/bin/env bash
# wires.sh <run folder>: the sign-off timing with the resistance and the capacitance of every wire x 0.85 and x 1.15.
# The PDK has only nominal extraction rules, so this shows what is left if the wires come out different.
# It is information, not a limit: the exit code is 1 only if it could not measure.
set -euo pipefail
FLOW=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
RUN=$(readlink -f "${1:?run folder}")
W=$RUN/runs/wokwi
odb=$(ls "$W"/*-openroad-fillinsertion/*.odb | tail -n 1)
spef=$(ls "$W"/*-openroad-rcx/nom/*.spef | tail -n 1)
sdc=$(ls "$W"/*-openroad-stapostpnr/*/resolved.sdc | tail -n 1)
LIB=$RUN/latch_lib; mkdir -p "$LIB"
for l in "$(dirname "$FLOW")"/tools/pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_{slow_1p08V_125C,typ_1p20V_25C,fast_1p32V_m40C}.lib; do
  [ -s "$LIB/$(basename "$l")" ] || python3 "$FLOW/latch_paths.py" "$l" "$LIB/$(basename "$l")"
done
tmp=$(mktemp -d "$RUN/wires.XXXX"); trap 'rm -rf "$tmp"' EXIT
pids=()
for k in 0.85 1.15; do
  ( awk -v k=$k '
      /^\*D_NET/ { $3 *= k; mode = 0 }
      /^\*(CAP|RES)/ { mode = 1; print; next }
      /^\*(CONN|END)/ { mode = 0 }
      mode && /^[0-9]/ { $NF *= k }
      { print }' CONVFMT=%.6g OFMT=%.6g "$spef" > "$tmp/$k.spef"
    "$(dirname "$FLOW")/tools/bin/ll" env ODB="$odb" SDC="$sdc" LIB="$LIB" SPEF="$tmp/$k.spef" K=$k openroad -exit -no_splash "$FLOW/wires.tcl" > "$tmp/$k.log" 2>&1 ) & pids+=($!)
done
for p in "${pids[@]}"; do wait "$p" || { grep -ih error "$tmp"/*.log; exit 1; }; done
echo "  wires      corner    setup     hold  latch setup  latch hold  slew  cap"
grep -h "^  wires" "$tmp"/{0.85,1.15}.log | sed 's/^  wires /  x /'
[ "$(grep -h "^  wires" "$tmp"/*.log | wc -l)" = 6 ]
