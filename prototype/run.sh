#!/bin/bash
# Runs every feasibility check of the prototype in about twenty seconds. Needs yosys, iverilog and python3.
# Set LIB as described in tools/synth.sh to measure area and delay too.
cd "$(dirname "$0")"
P=$PWD; TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
set -e
for f in fabric/{eth,usb_tx,usb_rx,spi_ctrl,spi_target,i2c_target}.v; do
   tools/fabtool.py $f "$TMP/$(basename $f .v).bit" > "$TMP/$(basename $f .v).fit" &
done
wait
cat "$TMP"/*.fit
image() { local out=$1; shift; tools/asm.py "$TMP/$out.hex" "$@" > /dev/null; }
image threads  programs/uart_tx.s@0 programs/spi_ctrl.s@256 programs/i2c_ctrl.s@512 programs/mover.s@768
image square   programs/square.s@256
image waits    programs/timeout.s@0 programs/count_events.s@256
image uart_rx  programs/uart_rx.s@0
image answer_pin   programs/answer_pin.s@0
image answer_event programs/answer_event.s@0
image line     programs/lu_tx.s@0 programs/lu0_rx.s@256 programs/uart_tx.s@512
image line_usb programs/lu_tx.s@0 programs/lu1_rx.s@256 programs/uart_tx.s@512
image frame    programs/frame_tx.s@0 programs/frame_rx.s@256
cd "$TMP"
# negative control: the LUT that drives the first line output is stuck at 0
python3 - <<'PY'
for name in ("eth", "usb_tx", "spi_ctrl"):
    config = sum(int(w, 16) << 16 * i for i, w in enumerate(open(name + ".bit")))
    used = 4 * (config >> 16 * 33 & 3)          # the selector of output 0 takes LUT 4, 8 or 12
    config &= ~(0xFFFF << 33 * used)
    open(name + "_bad.bit", "w").writelines(f"{config >> 16 * i & 0xFFFF:04x}\n" for i in range(35))
PY
RTL="$P/rtl/seq.v $P/rtl/lu.v $P/rtl/fabric.v $P/rtl/crc.v $P/rtl/host.v"
build() { iverilog -g2012 -s tb -I"$P/rtl" "${@:3}" -o "$1.vvp" "$P/tb/tb_$2.v" $RTL; }
for t in threads reload line frame crc waits latency host; do build $t $t; done
for s in 15 -15; do build uart_rx_$s uart_rx -Ptb.SKEW=$s; done
for s in 1000 100; do build i2c_target_$s i2c_target -Ptb.SETUP=$s; done
for h in 8 6 4; do build spi_target_$h spi_target -Ptb.H=$h; done
set +e
sim() { local log=$1; shift; timeout 100 vvp -n "$@" 2>&1 | grep -v 'finish called' > "$log.log"; }
for t in threads reload crc waits host uart_rx_15 uart_rx_-15 i2c_target_1000 i2c_target_100 spi_target_{8,6,4}; do sim $t $t.vvp & done
sim frame frame.vvp &
sim frame_slow frame.vvp +jit=9000 +ppm=200 +phase=5000 &
sim frame_fast frame.vvp +jit=9000 +ppm=-200 +phase=11000 &
for c in eth:eth usb:usb_tx spi:spi_ctrl; do
   sim line_${c%:*} line.vvp +name=${c%:*} +cfg=${c#*:}.bit &
   sim line_${c%:*}_bad line.vvp +name=${c%:*} +cfg=${c#*:}_bad.bit +expect_bad &
done
sim latency_event latency.vvp &
sim latency_pin latency.vvp +pin &
"$P/formal/run.sh" > isolation.log 2>&1 &
wait
cat ./*.log
[ -n "$LIB" ] && "$P/tools/synth.sh"
missing=$(grep -L -E 'PASS|KNOWN LIMIT' ./*.log)
if [ -n "$missing" ] || grep -q -E 'FAIL|FATAL|ERROR' ./*.log; then echo "SOME CHECKS FAILED: $missing"; exit 1; fi
echo "ALL $(ls ./*.log | wc -l | tr -d ' ') RUNS AS EXPECTED"
