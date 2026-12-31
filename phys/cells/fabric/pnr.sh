#!/bin/bash
# Place and route the eFPGA block with LibreLane, three ways:
#   ref  library cells only: prototype/rtl/fabric.v, configuration in dlhrq_1 latches
#   hyb  the same RTL with the latches replaced by qf_cfgbit (fabric/hyb.py), multiplexers from the library
#   qf   bits and multiplexers hand-drawn (fabric/gen.py)
# Usage: pnr.sh <ref|hyb|qf> <core utilisation %> <work dir> <cells out dir> <prototype rtl dir>
# Runs inside the tools container. Each run gets a new folder under <work dir>. Prints one summary line and,
# when the flow reaches a final GDS, the result of the two DRC decks and of a transistor-level LVS on it
# (check/drc.sh, check/lvs.sh). The final GDS is copied to <cells out dir>/blocks.
set -e
KIND=$1; UTIL=$2; WORK=$(realpath "$3"); OUT=$(realpath "$4"); RTL=$(realpath "$5"); HERE=$(dirname "$(realpath "$0")")
D=$(mktemp -d "$WORK/${KIND}_${UTIL}.XXXXXX"); cd "$D"
cp "$RTL/fabric.v" "$RTL/xbar.vh" .
COMMON='"CLOCK_PORT": "clk", "CLOCK_PERIOD": 25, "FP_SIZING": "relative", "FP_ASPECT_RATIO": 1,
  "FP_CORE_UTIL": '$UTIL', "PL_TARGET_DENSITY_PCT": '$((UTIL + 6))', "RT_MAX_LAYER": "Metal4", "PDN_MULTILAYER": false,
  "OPENROAD_THREADS": 4, "DRT_OPT_ITERS": 12, "RUN_ANTENNA_REPAIR": true, "RUN_MAGIC_DRC": false, "RUN_KLAYOUT_XOR": false, "RUN_IRDROP_REPORT": false,
  "ERROR_ON_KLAYOUT_DRC": false, "ERROR_ON_LVS_ERROR": false, "ERROR_ON_TR_DRC": false, "ERROR_ON_MAGIC_DRC": false'
if [ "$KIND" = qf ]; then
  TOP=fabric_qf; CDLS="$OUT/qf_cfgbit.cdl $OUT/qf_mux16.cdl"
  python3 "$HERE/gen.py" xbar.vh fabric_qf.v > cells.txt
  cat "$OUT/qf_cfgbit.cdl" "$OUT/qf_mux16.cdl" > qf_cells.cdl
  cat > config.json <<J
{ "DESIGN_NAME": "fabric_qf", "VERILOG_FILES": ["dir::fabric_qf.v"], "SYNTH_ELABORATE_ONLY": true,
  "EXTRA_LEFS": ["$OUT/qf_cfgbit.lef", "$OUT/qf_mux16.lef"], "EXTRA_GDS": ["$OUT/qf_cfgbit.gds", "$OUT/qf_mux16.gds"],
  "EXTRA_LIBS": ["$OUT/qf_cells.lib"], "EXTRA_VERILOG_MODELS": ["$OUT/qf_cells.v"], "EXTRA_CDLS": ["dir::qf_cells.cdl"],
  $COMMON }
J
elif [ "$KIND" = hyb ]; then
  TOP=fabric_hyb; CDLS="$OUT/qf_cfgbit.cdl"
  python3 "$HERE/hyb.py" fabric.v fabric_hyb.v
  cat > config.json <<J
{ "DESIGN_NAME": "fabric_hyb", "VERILOG_FILES": ["dir::fabric_hyb.v"], "VERILOG_INCLUDE_DIRS": ["dir::."], "VERILOG_DEFINES": ["SYNTHESIS"],
  "EXTRA_LEFS": ["$OUT/qf_cfgbit.lef"], "EXTRA_GDS": ["$OUT/qf_cfgbit.gds"],
  "EXTRA_LIBS": ["$OUT/qf_cells.lib"], "EXTRA_VERILOG_MODELS": ["$OUT/qf_cells.v"], "EXTRA_CDLS": ["$OUT/qf_cfgbit.cdl"],
  $COMMON }
J
else
  TOP=fabric; CDLS=""
  cat > config.json <<J
{ "DESIGN_NAME": "fabric", "VERILOG_FILES": ["dir::fabric.v"], "VERILOG_INCLUDE_DIRS": ["dir::."], "VERILOG_DEFINES": ["SYNTHESIS"],
  $COMMON }
J
fi
librelane --pdk-root /foss/pdks --pdk ihp-sg13cmos5l --run-tag r config.json > flow.log 2>&1 || echo "flow ended with an error, see $(basename "$D")/flow.log"
python3 "$HERE/summary.py" "$D/runs/r" "$KIND" "$UTIL"
python3 "$HERE/cellarea.py" "$D/runs/r" | sed 's/^/   /'
G=$D/runs/r/final/gds/$TOP.gds
if [ -f "$G" ]; then
  mkdir -p "$OUT/blocks" "$D/signoff"
  if [ "$KIND" != ref ]; then cp "$G" "$OUT/blocks/${TOP}_$UTIL.gds"; fi
  "$HERE/../check/drc.sh" "$G" "$D/signoff" | sed 's/^/   /' || true
  python3 "$HERE/../check/v2cdl.py" "$D/runs/r/final/pnl/$TOP.pnl.v" $TOP "$D/signoff/top.cdl" \
     "$PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/cdl/sg13cmos5l_stdcell.cdl" $CDLS > /dev/null
  "$HERE/../check/lvs.sh" "$G" "$D/signoff/top.cdl" $TOP "$D/signoff/lvs" deep | sed 's/^/   /' || true
fi
