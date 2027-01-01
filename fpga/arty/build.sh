#!/bin/sh
# Bitstream of the chip on the Arty A7-35T, with open tools only and the Docker image of fpga/acorn/build.sh, which this script
# makes if it is not there. The device database of the 35T is made once, in about half a minute.
# Usage: fpga/arty/build.sh [seed]   Output: fpga/build/out/quartet-arty-s<seed>.bit and its logs. The clock is 25 MHz.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=$root/fpga/build/out
image=quartet-openxc7:1
seed=${1:-1}
name=quartet-arty-s$seed
mkdir -p "$out" "$root/fpga/build/docker"

docker image inspect "$image" >/dev/null 2>&1 || docker build -t "$image" -f "$root/fpga/acorn/Dockerfile" "$root/fpga/build/docker"

sources=$(sed 's|^|src/|' "$root/src/files.f" | tr '\n' ' ')
for f in acorn_pkg jtag_sample jtag_spi jtag_regs wire_matrix pin_meter; do
   sources="$sources fpga/acorn/$f.sv"
done
sources="$sources fpga/arty/arty_clock.sv fpga/arty/top.sv"

(cd "$root" && yosys -q -l "$out/$name.yosys.log" -p "read_verilog -sv $sources; \
   synth_xilinx -family xc7 -flatten -abc9 -top top; check -assert; tee -o fpga/build/out/$name.cells.txt stat; \
   write_json fpga/build/out/$name.netlist.json")

# The databases know the part as xc7a35tcsg324-1: the same die, package and IDCODE. PLAN.md, "Timing", has the speed grade.
# The bitstream is called .unchecked until the checks below have passed.
docker run --rm --cpus 4 -e NAME="$name" -e SEED="$seed" -v "$here:/src:ro" -v "$out:/w" "$image" sh -euc '
   db=/opt/nextpnr-xilinx/xilinx/external/prjxray-db/artix7
   part=xc7a35tcsg324-1
   if [ ! -s /w/xc7a35tcsg324.bin ]; then
      cd /opt/nextpnr-xilinx
      pypy3 xilinx/python/bbaexport.py --device $part --bba /tmp/a35.bba >/dev/null
      build/bbasm -l /tmp/a35.bba /w/xc7a35tcsg324.part && mv /w/xc7a35tcsg324.part /w/xc7a35tcsg324.bin
   fi
   /opt/nextpnr-xilinx/build/nextpnr-xilinx --chipdb /w/xc7a35tcsg324.bin --xdc /src/arty.xdc \
      --json /w/$NAME.netlist.json --fasm /w/$NAME.fasm --freq 25 --seed $SEED >/w/$NAME.nextpnr.log 2>&1 \
      || { tail -40 /w/$NAME.nextpnr.log; exit 1; }
   PYTHONPATH=/opt/prjxray:/opt/prjxray/third_party/python-sdf-timing /opt/venv/bin/python \
      /opt/prjxray/utils/fasm2frames.py --db-root $db --part $part /w/$NAME.fasm /tmp/frames
   /opt/prjxray/build/tools/xc7frames2bit --part_file $db/$part/part.yaml --part_name $part \
      --frm_file /tmp/frames --output_file /w/$NAME.unchecked
'
# Only nine balls may drive: MDIO, MDC, the clock, the reset and TX_EN of the PHY, and the four LEDs.
drivers=$(grep -c "^[LR]IOB33.*\.DRIVE\." "$out/$name.fasm")
[ "$drivers" = 9 ] || { echo "$drivers balls drive, not 9: no bitstream" >&2; exit 1; }
result=$(grep "Max frequency" "$out/$name.nextpnr.log" | tail -1)
echo "$result"
case $result in
   *"(PASS "*) mv "$out/$name.unchecked" "$out/$name.bit"; ls -l "$out/$name.bit" ;;
   *) echo "timing not met: no bitstream" >&2; exit 1 ;;
esac
