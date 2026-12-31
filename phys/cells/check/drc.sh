#!/bin/bash
# DRC of one GDS with the KLayout decks of the PDK.
#   precheck : ihp-sg13cmos5l.drc with exactly the options of the Tiny Tapeout precheck (precheck.py, klayout_sg13cmos5l)
#   maximal  : rule_decks/sg13cmos5l_maximal.drc. Not part of the precheck. It is NOT a superset of the first deck:
#              it holds the rules the first one leaves out (enclosures, end caps, minimum areas, ...), so both are needed.
#   pinned   : the precheck deck again, from the PDK commit that the precheck itself installs ($PDK_PIN, optional).
#              The metal spacing rules Mn.e and Mn.f were rewritten between that commit and the one in $PDK_ROOT.
# Usage: drc.sh <gds> <report dir>     Prints the number of violations of each deck, exits 1 if any.
set -e
GDS=$(realpath "$1"); OUT=$(realpath "$2"); N=$(basename "$GDS" .gds)
T=$PDK_ROOT/ihp-sg13cmos5l/libs.tech/klayout/tech/drc
mkdir -p "$OUT"
DECKS="precheck maximal"
klayout -b -r "$T/ihp-sg13cmos5l.drc" -rd sg13cmos5l=true -rd input="$GDS" -rd thr=1 \
        -rd report="$OUT/$N.precheck.lyrdb" -rd report_file="$OUT/$N.precheck.lyrdb" > "$OUT/$N.precheck.log" 2>&1
klayout -b -r "$T/rule_decks/sg13cmos5l_maximal.drc" -rd input="$GDS" -rd report="$OUT/$N.maximal.lyrdb" \
        -rd log="$OUT/$N.maximal.klog" > "$OUT/$N.maximal.log" 2>&1
P=${PDK_PIN:-}/ihp-sg13cmos5l/libs.tech/klayout/tech/drc
if [ -n "${PDK_PIN:-}" ] && [ -f "$P/ihp-sg13cmos5l.drc" ]; then
   DECKS="$DECKS pinned"
   klayout -b -r "$P/ihp-sg13cmos5l.drc" -rd sg13cmos5l=true -rd input="$GDS" -rd thr=1 \
           -rd report="$OUT/$N.pinned.lyrdb" -rd report_file="$OUT/$N.pinned.lyrdb" > "$OUT/$N.pinned.log" 2>&1
fi
python3 - "$OUT/$N" $DECKS <<'P'
import sys, klayout.rdb as rdb
bad = 0
for deck in sys.argv[2:]:
    r = rdb.ReportDatabase("x"); r.load(f"{sys.argv[1]}.{deck}.lyrdb")
    cats = {c.name(): c.num_items() for c in r.each_category() if c.num_items()}
    print(f"DRC {deck:9s} {r.num_items():4d} violations", " ".join(f"{k}:{v}" for k, v in cats.items()))
    bad += r.num_items()
sys.exit(1 if bad else 0)
P
