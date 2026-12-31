#!/bin/bash
# LVS with the KLayout deck of the PDK (run_lvs.py), transistor level. The precheck runs no LVS, and the LVS
# of LibreLane compares the block with every cell as a black box, so this is the only check of what is inside
# the hand-drawn cells: on each cell alone, and on a whole placed and routed block.
# Usage: lvs.sh <gds> <cdl> <top cell> <run dir> [flat|deep]
set -e
T=$PDK_ROOT/ihp-sg13cmos5l/libs.tech/klayout/tech/lvs
mkdir -p "$4"
python3 "$T/run_lvs.py" --layout="$1" --netlist="$2" --topcell="$3" --run_dir="$4" --run_mode="${5:-flat}" \
        --disable_tap_extraction > "$4/run.log" 2>&1 || true
grep -E "Status|Outcome" "$4/run.log" | sed 's/.*INFO *| *//' | tr -s ' ' | sed "s/^/LVS $3 /"
grep -q "Status *| *PASS" "$4/run.log"
