# Real Linux kernel on USB and 10BASE-T

Drives the Quartet chip (C++ model or SystemVerilog RTL) against a real Linux kernel (`vhci_hcd`, `cdc_acm`, `usbhid`, `tun`, IPv4/ARP/ICMP) over simulated D+/D- and 10BASE-T wires.

## Commands

Run all three cases on the C++ chip model (`--usb-source head` takes the USB examples of the last commit instead of the files as they are):

```sh
python3 verif/linux/run.py --all
```

Run negative controls (each plants one fault and requires the check to catch it):

```sh
python3 verif/linux/run.py --all --bad
```

Run the short RTL cases (one USB, one Ethernet):

```sh
python3 verif/linux/run.py --case usb_full_cdc --chip rtl
python3 verif/linux/run.py --case eth10_linux --chip rtl
```

One run at a time: two of them on the same kernel take each other's USB devices.

The long runs, about a quarter of an hour each on the model. `LINUX_COUNTS=pings,messages,bytes` makes them shorter or longer:

```sh
LINUX_COUNTS=300,2,0 python3 verif/linux/run.py --case eth10_linux --long --seed 12
LINUX_COUNTS=10,300,0 python3 verif/linux/run.py --case eth10_linux --long --seed 13
python3 verif/linux/run.py --case usb_full_cdc --long --seed 14
```

On a Linux host (such as the GitHub runner workflow in `.github/workflows/linux.yaml`), pass `--native` as root after loading `vhci-hcd`, `cdc_acm`, `usbhid`, and `tun`. Otherwise `run.py` builds `verif/linux/Dockerfile` and runs inside a temporary `--rm --privileged` container with the repository mounted read-only.

## What is real and what is simulated

- **Real:** Linux kernel (`usbcore`, `vhci_hcd`, `cdc_acm`, `usbhid`, `hid-generic`, `evdev`, `tun` TAP, ARP/IPv4/ICMP), `/dev/ttyACM0`, `/dev/input/event0`, `arping`, `ping`, and the Quartet chip host programs (`examples/usb_full`, `examples/usb`, `examples/eth10`) over SPI.
- **Simulated:** the Quartet chip (C++ model or SystemVerilog RTL in Icarus Verilog, one cluster, 60 MHz), the D+/D- and 10BASE-T differential wires, the USB host controller (`verif/devices/usb`), and the 10BASE-T Manchester transceiver (`verif/devices/eth10`). Both wire checkers run on every test.
- **Linux `vhci_hcd` detail:** `vhci_hcd` handles root-port reset and `SET_ADDRESS` inside the kernel without forwarding them over USB/IP. The bridge performs a real SE0 bus reset before attach and mirrors `SET_ADDRESS` on D+/D- right after the first device-descriptor read so the chip runs at a non-zero USB address.

## Ethernet split: who answers what

- **Quartet chip** (1 thread, 1 line unit, 15 LUTs in eFPGA): 10BASE-T Manchester receive/transmit, preamble/SFD hunt, normal link pulses, hardware CRC-32 verification, and ring buffering.
- **Chip host program** (`eth_bridge.py` via `eth10.Ethernet` over SPI): L2/L3 protocol replies—builds ARP replies (`02:00:00:00:00:01` for `10.77.0.1`) and ICMPv4 echo replies, and appends TX CRC-32 (`eth10.with_crc`).
- **Linux kernel** (`qeth0` TAP, `10.77.0.2/24`): ARP cache, IPv4/ICMP stack, `arping`, and `ping`.

## Measured results and kernel time limits

| Case | Chip | Sim time | Wall time | Slowdown | Result |
|---|---|---:|---:|---:|---|
| `usb_full_cdc` | model | 18.58 ms | 6.69 s | 360× | `/dev/ttyACM0`, 276 B echoed (12 + 64 + 200 B, seed 42), 115200 8N1 |
| `usb_keyboard` | model | 24.65 ms | 2.92 s | 118× | `/dev/input/event0`, 6 keys (`hi 42\n`) press+release |
| `eth10_linux` | model | 25.40 ms | 6.74 s | 265× | `arping` 2/2, `ping` 3/3 (0% loss), 6/6 frames (498 B), 0 damaged |
| `usb_full_cdc` | RTL | 2.48 ms | 36.82 s | 14,818× | `/dev/ttyACM0`, 16 B echoed, 0 errors (92.5 s with RTL load) |
| `eth10_linux` | RTL | 0.80 ms | 12.86 s | 16,071× | `arping` 1/1, `ping` 1/1 (0% loss), 0 damaged (23.6 s with RTL load) |

Long runs on the model, one after the other without a loss:

| Case | What | Result |
|---|---|---|
| `eth10_linux`, seed 12 | 300 pings of 0 to 554 bytes, every byte of the answer compared | 300 back, 328 of 328 frames, 0 damaged |
| `eth10_linux`, seed 13 | 300 UDP messages of 2 to 554 bytes, two on the way at a time | 300 back, 313 of 313 frames, 0 damaged |
| `usb_full_cdc`, seed 14 | 64 KiB through `/dev/ttyACM0` and back, closed and opened again in the middle | equal, 281 kB/s each way, 0 errors |

The pings are sent one at a time by the test, and the ARP entry is made permanent before the messages. Our first version used `ping -A`, which
goes by the clock on the wall: 16 pings were on the way at the same time, for two buffers, and some were lost. That is the limit of the program, not of Linux.

Kernel time limits observed:
- `USB_CTRL_GET_TIMEOUT` (5 s, compile-time constant): full-speed `usb_full_cdc` stays under 5 s on RTL once scaled frames are 300 µs (all 11 EP0 transactions of the 67 B config descriptor fit in one frame). Low-speed `usb_keyboard` (1.5 Mbit/s, 8× slower on the wire) completes device descriptor, `SET_ADDRESS`, and 9 B config header on Icarus RTL, then exceeds 5 s (`error -110`) on the 34 B config descriptor (~680 µs × 7,639× ≈ 5.2 s).
- Linux repeats its question of ARP after 1 s (`retrans_time_ms`) and gives up after three. The simulation runs behind the clock on the wall, about 200 times on the model and 15,000 on the RTL, so `qeth0` waits a minute each time. For the same reason no command sends a second question before the first answer.
- `eth10` burst depth (2 buffers with default `pages=0`): one ping at a time never has 3 frames on the way (with `ping -i 0.2`, the 3rd pipelined frame overflowed the ring and was safely rejected as damaged).

## Negative controls (`--bad`)

- `usb_full_cdc`: flips 1 bit in the host echo loop -> `/dev/ttyACM0` verification fails.
- `usb_keyboard`: replaces `'h'` with `'x'` -> `/dev/input/event0` catches keycode `45 != 35`.
- `eth10_linux`: injects a wire FCS error (`fault="FCS"`) -> the chip drops the frame and counts it (`damaged=1`), checker flags `FCS`, and `arping` gets no answer.

## Not checked

- Low-speed `usb_keyboard` full enumeration on Icarus RTL (hits Linux's compile-time 5 s `USB_CTRL_GET_TIMEOUT` at 7,639× slowdown).
- Gate-level netlist (`CHIP=gates`).
- USB suspend/resume, remote wakeup, HID LED write-back verification from userspace, and analog signal levels.
- Ethernet frames larger than 128 B (`pages=0` default) or half-duplex collisions.
