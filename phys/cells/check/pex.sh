#!/bin/bash
# Parasitic extraction with Magic (the KLayout decks of this PDK extract devices only).
# Capacitance to substrate and coupling capacitance, no threshold, in the style given (default: high R, high C).
# With RES=1 the wire and contact resistances are extracted too (extresist).
# Usage: pex.sh <gds> <cell> <out.spice> [style]
set -e
GDS=$(realpath "$1"); CELL=$2; OUT=$(realpath -m "$3"); STYLE=${4:-"ngspice(hrhc)"}
RC=$PDK_ROOT/ihp-sg13cmos5l/libs.tech/magic/ihp-sg13cmos5l.magicrc
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT; cd "$D"
cat > x.tcl <<T
gds read $GDS
load $CELL
select top cell
extract style $STYLE
extract do local
extract all
ext2spice lvs
ext2spice cthresh 0
ext2spice format ngspice
$( [ "${RES:-0}" = 1 ] && printf 'extresist tolerance 1\nextresist all\next2spice extresist on\n' )
ext2spice -o $OUT
quit -noprompt
T
magic -dnull -noconsole -rcfile "$RC" x.tcl > "$OUT.log" 2>&1 < /dev/null
grep -c -i "^C" "$OUT" | sed "s/^/PEX $CELL capacitors: /"
