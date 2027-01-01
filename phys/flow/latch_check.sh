#!/usr/bin/env bash
# latch_check.sh <run folder> [clock period in ns]: timing of the configuration latches of a harden.sh run.
#   latch_check.tcl   that each latch takes its data (gate, data, pulse). HOLD_CLOCKS=0 shows what happens
#                     if the data is not held
#   latch_paths.tcl   the paths that go on through the latches; only with extracted wires. PATHS=3 prints three
# The STA of the flow has neither. Without extracted wires it uses the last database with estimated ones.
set -euo pipefail
FLOW=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
RUN=$(readlink -f "${1:?run folder}")
W=$RUN/runs/wokwi
T=$(dirname "$FLOW")/tools
env=(PERIOD="${2:-$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["CLOCK_PERIOD"])' "$W/resolved.json")}" HOLD_CLOCKS="${HOLD_CLOCKS:-1}")
nl=$(ls "$W"/final/nl/*.nl.v "$W"/*-openroad-*/*.nl.v 2>/dev/null | sort -V | tail -n 1)
env+=(LATCHES="$(grep -cE '^ *sg13cmos5l_dl[hl][a-z]*_[0-9]+ ' "$nl" || true)")
spef=$(ls "$W"/*-openroad-rcx/nom/*.spef 2>/dev/null | tail -n 1 || true)
if [ -n "$spef" ]; then
  odb=$(ls "$W"/*-openroad-fillinsertion/*.odb | tail -n 1); env+=(SPEF="$spef")
else
  odb=$(ls "$W"/*/*.odb | sort -V | tail -n 1)
fi
echo "database: ${odb#"$RUN"/}"
or() { "$T/bin/ll" env ODB="$odb" "${env[@]}" "$@"; }
status=0
sdc=$(ls "$W"/*-openroad-stapostpnr/*/resolved.sdc 2>/dev/null | tail -n 1 || true)
if [ -n "$spef" ] && [ -n "$sdc" ]; then
  mkdir -p "$RUN/latch_lib"
  for lib in "$T"/pdk/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_{slow_1p08V_125C,typ_1p20V_25C,fast_1p32V_m40C}.lib; do
    python3 "$FLOW/latch_paths.py" "$lib" "$RUN/latch_lib/$(basename "$lib")"
  done
  or LIB="$RUN/latch_lib" SDC="$sdc" ${PATHS:+PATHS="$PATHS"} openroad -exit -no_splash "$FLOW/latch_paths.tcl" > "$RUN/latch_paths.log" 2>&1 &
fi
or openroad -exit -no_splash "$FLOW/latch_check.tcl" || status=1
if [ -n "$spef" ] && [ -n "$sdc" ]; then
  wait $! || status=1
  sed -n '/^latch paths/,$p' "$RUN/latch_paths.log"
  grep -q "^LATCH PATHS PASSED\|no latches" "$RUN/latch_paths.log" || { grep -i error "$RUN/latch_paths.log"; status=1; }
fi
exit $status
