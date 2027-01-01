#!/bin/sh
# The public files that pads.py reads, into a new folder. Needs curl, unzip and a logged-in gh (GitHub asks for it).
#   phys/flow/pads/fetch.sh DIR
set -eu
dir=${1:?usage: fetch.sh DIR}
[ ! -e "$dir" ] || { echo "$dir exists already" >&2; exit 1; }
mkdir -p "$dir/pdk"

pdk=https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/e73adb4045731ddec21634146d536380057f6a26
ref=$pdk/ihp-sg13cmos5l/libs.ref
for c in typ_1p20V_25C slow_1p08V_125C fast_1p32V_m40C; do
    curl -sSfL -o "$dir/pdk/std_$c.lib" "$ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_$c.lib"
done
for c in typ_1p2V_3p3V_25C slow_1p08V_3p0V_125C fast_1p32V_3p6V_m40C; do
    curl -sSfL -o "$dir/pdk/io_$c.lib" "$ref/sg13cmos5l_io/lib/sg13cmos5l_io_$c.lib"
done
curl -sSfL -o "$dir/pdk/io.lef" "$ref/sg13cmos5l_io/lef/sg13cmos5l_io.lef"

# The shuttle build of 1 January 2027 (commit 665f008 of tinytapeout-ihp-27a). GitHub drops its artifacts on 2027-04-01.
api=repos/TinyTapeout/tinytapeout-ihp-27a/actions/artifacts
gh api "$api/18412317468/zip" > "$dir/macros.zip"             # multiplexer and controller: netlists, parasitics, LEF
gh api "$api/18411952949/zip" > "$dir/foundry_submission.zip" # layout of the whole chip
unzip -q "$dir/macros.zip" 'ol2/tt_top/spef/*' 'ol2/tt_top/verilog/tt_ctrl.nl.v' 'ol2/tt_top/verilog/tt_mux.nl.v' \
    'ol2/tt_top/lef/tt_ctrl.lef' 'ol2/tt_top/lef/tt_mux.lef' 'ol2/tt_top/lef/tt_um_factory_test.lef' -d "$dir"
unzip -q "$dir/foundry_submission.zip" 'oas/tt_ihp_wrapper.oas' -d "$dir"
echo "ready: $dir"
