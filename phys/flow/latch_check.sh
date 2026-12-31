#!/usr/bin/env bash
# latch_check.sh <run folder> [clock period in ns]: timing of the configuration latches of a
# harden.sh run (see latch_check.tcl). HOLD_CLOCKS=0 shows what happens if the data is not held.
# Uses the routed layout with extracted wires, or the last database with estimated ones.
set -euo pipefail
FLOW=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
RUN=$(readlink -f "${1:?run folder}")
W=$RUN/runs/wokwi
env=(PERIOD="${2:-$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["CLOCK_PERIOD"])' "$W/resolved.json")}" HOLD_CLOCKS="${HOLD_CLOCKS:-1}")
spef=$(ls "$W"/*-openroad-rcx/nom/*.spef 2>/dev/null | tail -n 1 || true)
if [ -n "$spef" ]; then
  odb=$(ls "$W"/*-openroad-fillinsertion/*.odb | tail -n 1); env+=(SPEF="$spef")
else
  odb=$(ls "$W"/*/*.odb | sort -V | tail -n 1)
fi
echo "database: ${odb#"$RUN"/}"
exec "$(dirname "$FLOW")/tools/bin/ll" env ODB="$odb" "${env[@]}" openroad -exit -no_splash "$FLOW/latch_check.tcl"
