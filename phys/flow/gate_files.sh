#!/usr/bin/env bash
# gate_files.sh <run folder> [output folder]: what a gate-level simulation needs from a finished run,
# compressed: netlist without power pins (nl), with them (pnl), the SDF of the three corners and the SPEF.
# PUBLISH=1 also puts the folder in the branch "layout" of origin: one commit more on top of it, never forced, because it is public.
set -euo pipefail
RUN=$(readlink -f "${1:?run folder}")
OUT=${2:-$RUN/gate_files}
F=$RUN/runs/wokwi/final
[ -d "$F" ] || { echo "$RUN has no final folder: the flow did not finish"; exit 1; }
FLOW=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
mkdir -p "$OUT"; OUT=$(readlink -f "$OUT"); rm -f "$OUT"/*.xz "$OUT"/{SHA256SUMS,README.txt,summary.txt}
top=$(basename "$F"/nl/*.nl.v .nl.v)
xz -9 -T 4 -c "$F/nl/$top.nl.v" > "$OUT/$top.nl.v.xz"
xz -9 -T 4 -c "$F/pnl/$top.pnl.v" > "$OUT/$top.pnl.v.xz"
for c in nom_slow_1p08V_125C nom_typ_1p20V_25C nom_fast_1p32V_m40C; do
  xz -9 -T 4 -c "$F/sdf/$c"/*.sdf > "$OUT/$top.$c.sdf.xz"
done
xz -9 -T 4 -c "$F"/spef/nom/*.spef > "$OUT/$top.nom.spef.xz"
commit=$(cat "$RUN/commit.txt" 2>/dev/null || echo unknown)
python3 "$FLOW/summary.py" "$RUN" > "$OUT/summary.txt"
cat > "$OUT/README.txt" <<T
Gate-level files of the run $(basename "$RUN").
RTL commit: ${commit%-dirty}$([ "$commit" = "${commit%-dirty}" ] || echo " (settings of the flow not committed yet)")
Unpack with: xz -dk *.xz
$top.nl.v   netlist without power pins       $top.pnl.v  netlist with VPWR and VGND
$top.<corner>.sdf   delays of the slow, typical and fast corners, with extracted wires
$top.nom.spef   the extracted wires
Models of the cells and of the memory: IHP-Open-PDK e73adb40, ihp-sg13cmos5l/libs.ref/{sg13cmos5l_stdcell,sg13cmos5l_sram}/verilog
summary.txt says whether this run meets timing.
T
(cd "$OUT" && sha256sum *.xz > SHA256SUMS)
du -ch "$OUT"/* | tail -n 1
[ "${PUBLISH:-0}" = 1 ] || exit 0
[ -z "$(find "$OUT" -size +49M)" ] || { echo "a file is over 49 MB: not published"; exit 1; }
cd "$FLOW"
tree=$(for f in "$OUT"/*; do printf '100644 blob %s\t%s\n' "$(git hash-object -w "$f")" "$(basename "$f")"; done | git mktree)
git fetch -q origin layout
commit=$(git commit-tree "$tree" -p FETCH_HEAD -m "Gate-level files of $(basename "$RUN")" -m "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>")
git push -q origin "$commit:refs/heads/layout"
echo "published in origin/layout: $commit"
