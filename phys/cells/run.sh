#!/bin/bash
# Repeats everything from zero: draws the cells, checks them, simulates them, builds the eFPGA block with them
# and places and routes it. Needs Docker and network access (the PDK is cloned from GitHub). Nothing is
# installed on the host; everything outside this folder lives in one temporary folder that is removed at the end.
#
#   ./run.sh            everything (two to four hours on five cores, most of it place and route)
#   SKIP_EXPLORE=1      skip the topology exploration of the bit (sim/explore_bit.py)
#   FULL_EXPLORE=1      explore in all ten corners instead of the four that decide
#   SKIP_PNR=1          skip place and route of the block; the blocks kept in out/blocks get their DRC again
#   PNR="ref:70 hyb:70"  which place-and-route runs to do: <ref|hyb|qf>:<core utilisation %> ...
#                       default: ref and hyb at 70 and 80 %, qf at 55, 62 and 70 %
#   MC=200              cells per Monte Carlo deck (two decks per line of the table)
#
# Results: out/ (GDS, LEF, CDL, SPICE, Liberty, Verilog), out/reports/ (DRC, LVS), out/results/ (tables).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
RTL=$(cd "$HERE/../../prototype/rtl" && pwd)
IMAGE=hpretl/iic-osic-tools:2026.12
PDK_REPO=https://github.com/IHP-GmbH/IHP-Open-PDK
PDK_COMMIT=a1101c1ac59873c8600dac26cfebee1080b91953     # dev branch, 23 Dec 2026
PIN_COMMIT=e73adb4045731ddec21634146d536380057f6a26     # the commit the Tiny Tapeout precheck installs, 10 Nov 2026
NAME=qf-cells-$$
WORK=$(mktemp -d)
cleanup() {
   docker rm -f "$NAME" > /dev/null 2>&1 || true
   if [ -n "$WORK" ] && [ -d "$WORK" ]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT

echo "== PDK: sparse clone at $PDK_COMMIT"
git clone -q --filter=blob:none --no-checkout "$PDK_REPO" "$WORK/pdk"
git -C "$WORK/pdk" sparse-checkout set ihp-sg13cmos5l ihp-sg13g2/libs.tech/klayout/tech/drc \
    ihp-sg13g2/libs.tech/klayout/tech/lvs ihp-sg13g2/libs.tech/librelane ihp-sg13g2/libs.tech/ngspice
git -C "$WORK/pdk" checkout -q "$PDK_COMMIT"
echo "== DRC deck of the precheck: sparse clone at $PIN_COMMIT"
git clone -q --filter=blob:none --no-checkout "$PDK_REPO" "$WORK/pin"
git -C "$WORK/pin" sparse-checkout set ihp-sg13cmos5l/libs.tech/klayout ihp-sg13g2/libs.tech/klayout/tech/drc
git -C "$WORK/pin" checkout -q "$PIN_COMMIT"
mkdir -p "$WORK/rtl" "$WORK/pnr" "$HERE/out/reports" "$HERE/out/results"
cp "$RTL/fabric.v" "$RTL/xbar.vh" "$WORK/rtl/"

echo "== container: 5 cores, 8 GB"
docker run -d --name "$NAME" --cpus 5 --memory 8g -v "$WORK:/work" -v "$HERE:/cells" --entrypoint sleep "$IMAGE" infinity > /dev/null
# in the container: /cells is this folder, /work the temporary one
dx() {
   docker exec -e PDK_ROOT=/work/pdk -e PDK_PIN=/work/pin -e PDK=ihp-sg13cmos5l -e JOBS=4 -e MC="${MC:-200}" -e PYTHONDONTWRITEBYTECODE=1 \
      -e PATH=/foss/tools/bin:/foss/tools/klayout:/usr/local/bin:/usr/bin:/bin \
      -e LD_LIBRARY_PATH=/foss/tools/klayout:/foss/tools/iverilog/lib -w /cells "$NAME" "$@"
}
# the compiled device models (OSDI) are built with the image, not stored in the repository
dx cp -r /foss/pdks/ihp-sg13cmos5l/libs.tech/ngspice/osdi /work/pdk/ihp-sg13cmos5l/libs.tech/ngspice/
dx sh -c 'klayout -v; ngspice -v | grep -m1 ngspice; magic --version; librelane --version | head -1' || true
FAIL=""
step() { local name=$1; shift; echo; echo "== $name"; if ! "$@"; then FAIL="$FAIL [$name]"; echo "   ^^^ FAILED"; fi; }
O=out; R=out/reports; S=out/results

step "decks on a library cell (sg13cmos5l_inv_1): both must be clean" dx sh -c \
   'python3 check/cellgds.py $PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/gds/sg13cmos5l_stdcell.gds sg13cmos5l_inv_1 /work/inv_1.gds &&
    check/drc.sh /work/inv_1.gds /work'

step "draw" dx python3 layout/draw.py $O
step "Liberty and Verilog views" dx python3 layout/views.py $O
for c in qf_cfgbit qf_mux16; do
   step "DRC $c" dx check/drc.sh $O/$c.gds $R
   step "LVS $c" dx check/lvs.sh $O/$c.gds $O/$c.cdl $c $R/lvs_$c
   step "parasitic extraction $c" dx check/pex.sh $O/$c.gds $c $O/$c.pex.spice
done
step "abutment with library cells, two rows, both orientations" dx sh -c \
   "python3 check/abut.py $R/abut_all.gds $O/qf_cfgbit.gds $O/qf_mux16.gds && check/drc.sh $R/abut_all.gds $R"
step "negative test: the decks must find a moved contact" dx sh -c \
   "python3 check/negative.py $O/qf_cfgbit.gds $R/neg_bit.gds && ! check/drc.sh $R/neg_bit.gds $R"

if [ -z "${SKIP_EXPLORE:-}" ]; then
   # the four corners that decide (slow, and the two skewed ones, cold; fast, hot). FULL_EXPLORE=1 runs all ten.
   QUICK=1; [ -n "${FULL_EXPLORE:-}" ] && QUICK=0
   step "bit: topology and sizes" dx sh -c "cd sim && QUICK=$QUICK python3 -u explore_bit.py | tee ../$S/explore_bit.txt"
fi
step "pin capacitances" dx sh -c "cd sim && python3 -u pincap.py ../$O/qf_cfgbit.pex.spice ../$O/qf_mux16.pex.spice | tee ../$S/pincap.txt"
step "bit: corners, mismatch, leakage, disturb, power-up" dx bash -c \
   "cd sim && python3 -u bit_char.py ../$O/qf_cfgbit.pex.spice | tee ../$S/bit_char.txt; exit \${PIPESTATUS[0]}"
step "multiplexer: delay, static current, kickback, look-up table" dx bash -c \
   "cd sim && python3 -u mux_char.py ../$O/qf_mux16.spice ../$O/qf_mux16.pex.spice ../$O/qf_cfgbit.pex.spice | tee ../$S/mux_char.txt; exit \${PIPESTATUS[0]}"

step "block netlist and equivalence with the prototype RTL" dx bash -c '
   set -e; cd /work/rtl; python3 /cells/fabric/gen.py xbar.vh fabric_qf.v | tee /cells/out/results/fabric_cells.txt
   python3 /cells/fabric/hyb.py fabric.v fabric_hyb.v
   V=$PDK_ROOT/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog
   iverilog -g2012 -o tb.vvp -I . /cells/fabric/tb.v fabric.v fabric_hyb.v fabric_qf.v /cells/out/qf_cells.v $V/sg13cmos5l_stdcell.v $V/sg13cmos5l_udp.v
   vvp tb.vvp | tee /cells/out/results/equivalence.txt; grep -q "EQUIVALENCE PASS" /cells/out/results/equivalence.txt'

if [ -z "${SKIP_PNR:-}" ]; then
   : > "$HERE/$S/pnr.txt"
   for run in ${PNR:-ref:70 ref:80 hyb:70 hyb:80 qf:55 qf:62 qf:70}; do
      step "place and route ${run%:*} at ${run#*:} %" dx bash -c \
         "fabric/pnr.sh ${run%:*} ${run#*:} /work/pnr /cells/out /work/rtl | tee -a $S/pnr.txt"
   done
else
   # no place and route: the DRC of the blocks kept from the last one, for the record (not a pass/fail step)
   echo; echo "== DRC of the stored blocks"
   for g in "$HERE"/$O/blocks/*.gds; do
      [ -f "$g" ] || continue
      b=$(basename "$g"); echo "$b"; dx sh -c "check/drc.sh $O/blocks/$b /work/pnr | sed 's/^/   /'" || true
   done | tee "$HERE/$S/blocks_drc.txt"
fi
step "area of the logic element" dx sh -c "python3 fabric/area.py $S | tee $S/area.txt"

echo
if [ -n "$FAIL" ]; then echo "FAILED STEPS:$FAIL"; exit 1; fi
echo "ALL STEPS PASSED"
