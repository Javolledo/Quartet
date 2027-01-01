#!/bin/sh
# Bitstream of the chip on the Acorn CLE-215+, with open tools only: Yosys, nextpnr-xilinx, Project X-Ray.
# Needs yosys on the host and Docker. Runs with different seeds or dividers can go in parallel. The first run builds the image with the other two (about 5 minutes).
# Usage: fpga/acorn/build.sh [seed] [clk_div]   The clock of the chip is 1200 MHz / clk_div (default 40: 30 MHz).
# Output: fpga/build/out/quartet-acorn-flash-d<clk_div>-s<seed>.bit and its logs.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=$root/fpga/build/out
image=quartet-openxc7:1
seed=${1:-1}
div=${2:-40}
name=quartet-acorn-flash-d$div-s$seed
freq=$((1200 / div))
mkdir -p "$out" "$root/fpga/build/docker"

docker image inspect "$image" >/dev/null 2>&1 || docker build -t "$image" -f "$here/Dockerfile" "$root/fpga/build/docker"

# The sources of the chip come from src/files.f; those of this board are listed here, the package first.
sources=$(sed 's|^|src/|' "$root/src/files.f" | tr '\n' ' ')
for f in acorn_pkg clock_gen jtag_sample jtag_spi jtag_regs wire_matrix pin_meter flash_guard top; do
   sources="$sources fpga/acorn/$f.sv"
done

(cd "$root" && yosys -q -l "$out/$name.yosys.log" -p "read_verilog -sv $sources; chparam -set CLK_DIV $div top; \
   synth_xilinx -family xc7 -flatten -abc9 -top top; check -assert; tee -o fpga/build/out/$name.cells.txt stat; \
   write_json fpga/build/out/$name.netlist.json")

docker run --rm --cpus 4 -e NAME="$name" -e SEED="$seed" -e FREQ="$freq" -v "$here:/src:ro" -v "$out:/w" "$image" sh -euc '
   db=/opt/nextpnr-xilinx/xilinx/external/prjxray-db/artix7
   part=xc7a200tfbg484-3
   /opt/nextpnr-xilinx/build/nextpnr-xilinx --chipdb /opt/xc7a200tfbg484.bin --xdc /src/acorn.xdc \
      --json /w/$NAME.netlist.json --fasm /w/$NAME.fasm --freq $FREQ --seed $SEED >/w/$NAME.nextpnr.log 2>&1 \
      || { tail -40 /w/$NAME.nextpnr.log; exit 1; }
   PYTHONPATH=/opt/prjxray:/opt/prjxray/third_party/python-sdf-timing /opt/venv/bin/python \
      /opt/prjxray/utils/fasm2frames.py --db-root $db --part $part /w/$NAME.fasm /w/$NAME.frames
   /opt/prjxray/build/tools/xc7frames2bit --part_file $db/$part/part.yaml --part_name $part \
      --frm_file /w/$NAME.frames --output_file /w/$NAME.bit
   rm /w/$NAME.frames
'
# Only twelve balls may drive: the four wires, the four LEDs, and CS, MOSI, WP and HOLD of the flash.
drivers=$(grep -c "^[LR]IOB33.*\.DRIVE\." "$out/$name.fasm")
[ "$drivers" = 12 ] || { rm -f "$out/$name.bit"; echo "$drivers balls drive, not 12: no bitstream" >&2; exit 1; }
# nextpnr-xilinx ends well also when timing fails, so the last report of the log is checked here. A bitstream that does
# not meet its clock is not left on disk.
result=$(grep "Max frequency" "$out/$name.nextpnr.log" | tail -1)
echo "$result"
case $result in
   *"(PASS "*) ls -l "$out/$name.bit" ;;
   *) rm -f "$out/$name.bit"; echo "timing not met: no bitstream" >&2; exit 1 ;;
esac
