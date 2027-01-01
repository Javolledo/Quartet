# The chip on an Acorn CLE-215+: test plan

Written on 1 January 2027, before the first load on a board. A result that does not meet its pass condition is a fail,
and is reported as one. A condition changes only by a new commit of this file that says why, before the run it applies
to.

**Changed on 1 January 2027, still before the first load**, when the scripts of [`pi/`](pi) were written and tried on a
fake board:

| Test | Before | Now | Why |
|---|---|---|---|
| T2 (d) | a released wire reads 0 with the pull-down of the Pi | the wire of a pin that pulls low reads 1 as soon as it is released | The pull-up of the FPGA (10 to 37 kΩ, data sheet DS181) is stronger than the pull-down of the Pi: the old condition could not be met, and did not tell a released wire from one that the chip drives high |
| T5 | the ID of the flash in the kernel log | the ID that the driver gives in sysfs | `spi-nor` prints it only with dynamic debug, which the kernel of these Pis does not have |
| T7 | `check.py` as it is | the same through `pi/check_at_hz.py` | It builds the programs for 60 MHz. This chip runs at 30 |
| T8b | 115200 baud | the fastest usual rate that the measured JTAG can feed | A byte costs 32 bits of JTAG, which here is the only way to the host port and is slower than the SPI port of the chip |
| T6, T8a, T8b | no negative control | one each | |

## Runs

The output of each run is in [`results/`](results), also of those that fail.

| Run | Commit | Result |
|---|---|---|
| 1 | `fec27af` | T0 passed: **the chip runs on the board**. T1 failed, 11 of 12 stages. In stage `efpga` the self-test reads the time, makes an edge, and expects `CAP`, the time of the edge, in between. `CAP` has 16 bits and comes round every 2.2 ms, and over JTAG those steps took 2.3 ms or more. With fewer steps 60 of 60 edges were right. The chip was not wrong, the self-test was: it now moves one pin instead of three, and tries again if the time was too long. The condition stays: 12 of 12 |
| 2 | `b3b3b49` | T0 and T1 passed, 12 of 12 stages. T2 did not start: the kernel has no `unbind` for the driver of the serial port. Now `pinctrl` takes its two pins (rule 3) |
| 3 | `c855a22` | **T0 to T8b passed, 10 of 10**, with every negative control noticed |
| 4 | `c855a22` | The same on another board of the same kind: **10 of 10** |

Between runs 2 and 3 each test was tried alone on the loaded card ([`trials.txt`](results/trials.txt)). The chip passed. What
was corrected, all of it outside the chip:

| Where | What |
|---|---|
| Scripts | The mark in the kernel log had no end of line, so `dmesg` did not show it yet |
| `examples/linux_board/pi/check.py` | On a Pi 5 the overlay `w1-gpio` is loaded as `w1-gpio-pi5`, and it stayed there after the end |
| The same | It waited 10 s for the thermometer, and Linux repeats a search that fails after 10 s. Now 25 |
| Nothing, explained | Why that search fails, 3 times in more than 1,051: `w1-gpio` counts the time of each bit in software, and an interrupt makes a bit longer. With the four cores busy, 4 of 216 searches failed and the others needed 3 to 15 resets. With `modprobe wire disable_irqs=1`, none of 238, with 3 or 4 resets. The error flags of the chip stayed at 0 |
| T8a, stricter | One loop read the three other drivers in turn, 15 reads in ten swaps. Now each one has its loop, and each swap waits until all three end a read that began before it |

## What is loaded

The frozen RTL of `src/`, unchanged, with two clusters, behind [`top.sv`](top.sv). Built by
[`build.sh`](build.sh) with Yosys, nextpnr-xilinx 0.9.8 and Project X-Ray.

The bitstream is `quartet-acorn-d40-s3.bit`, built from a clean clone of commit db6b7f8 with Yosys 0.72. SHA-256:
`f34b41ecb4ba4e00380b6462fbbe83bde203ea21e5d4f7cd655a4c35cb06bc02`. Read back with Project X-Ray, it gives the same
configuration words, and only the eight balls of the wires and the LEDs can drive.

**The clock is 30 MHz, not the 60 MHz of the chip.** After routing, seed 3 reaches 44.1 MHz. Seeds 1 to 9 give 39.2 to
44.1, and 36.5 to 38.9 with Yosys 0.64. The worst path goes from the sequencer of cluster 1 through the pin matrix to the
level flip-flop of a pin, and most of it is routing. The timing model of nextpnr-xilinx is not a vendor sign-off and
checks no hold times, hence the margin to 30 MHz. Every program gets the clock from `card.hz`.

Differences from the chip: a level reaches a wire one clock (33 ns) later; the memories are block RAM; the host port
comes from JTAG, not from pins; a `ui` pin with no wire on it reads 0.

## Pins

Source: <https://github.com/fpgas-online/fpgas.online-docs>, folder `docs/`, read on 1 January 2027.

| Ball | Use | Source file |
|---|---|---|
| J19, H19 | 200 MHz clock, DIFF_SSTL15 | `boards/acorn/overview/specifications.md`, "Clock" |
| J2 | Pi GPIO14 (TXD0), `pi_io[0]` | `boards/acorn/generated/acorn-pi5-p2.md` |
| K2 | Pi GPIO15 (RXD0), `pi_io[1]` | the same |
| J5 | Pi GPIO3, `pi_io[2]` | the same |
| H5 | Pi GPIO4, `pi_io[3]` | the same |
| G3, H3, G4, H4 | LEDs 0 to 3 (polarity not stated) | `specifications.md`, "User LEDs" |
| JTAG | Pi GPIO TDI 10, TDO 9, TCK 11, TMS 8 | `generated/acorn-pi5-p1.md`, `user/boards/acorn/load.md` |

The part is XC7A200T-FBG484-3 (`specifications.md`). GPIO3 of a Pi has a 1.8 kΩ pull-up on the board (Raspberry Pi
documentation). The four wires have the weak pull-up of the FPGA.

## Rules for every run

1. **Never two drivers on a wire.** After the load all four wires are released. Before a wire is connected to a pin
   that drives it, `pinctrl get 3,4,14,15` must show that the Pi does not drive it. `uart0` drives GPIO14 all the time:
   J2 is then only connected to an input of the chip, or to an open-drain pin after GPIO14 is taken off the UART
   (rule 3).
2. The PCIe endpoint is removed before every load (a load with it present reboots the Pi).
3. To use GPIO14 and 15 for something else than `uart0`: `pinctrl set 14 ip pu` and the same for 15, with nothing that
   has `ttyAMA0` open, and `a4` afterwards. The driver stays: the kernel of these Pis has no `unbind` for it.
4. T0, T1 and T2 first, in this order. If one fails, no later test runs.
5. At the end: wires released, overlays removed, UART on its pins, Reset on the board page (the card's flash image
   returns).
6. Random data is `random.Random(seed)`. The log of every run is kept, with the SHA-256 of the bitstream and the
   commit.

## Load

Upload the `.bit` and, keeping the layout, `sw/quartet/`, `sw/demo_board/`, `examples/` and `fpga/acorn/acorn.py`. Then,
as in `user/boards/acorn/load.md` and `boards/acorn/setup/rpi-5/pi-settings.md`:

```sh
echo 1 | sudo tee /sys/bus/pci/devices/0001:01:00.0/remove
sudo gpiodetect            # openFPGALoader opens gpiochip0: link it to the pinctrl-rp1 chip if it is another one
sha256sum quartet-acorn-d40-s3.bit      # the one above: the file has no CRC of its own for the FPGA to check
openFPGALoader --cable libgpiod --pins 10:9:11:8 quartet-acorn-d40-s3.bit
for p in 8 9 10 11; do sudo pinctrl set $p ip pd; done
export PYTHONPATH=sw:sw/demo_board:fpga/acorn
python3 fpga/acorn/acorn.py id
```

The way to the chip afterwards is OpenOCD (`/usr/bin/openocd`, driver `linuxgpiod`), started by `acorn.py`. Any program
that takes a `quartet.link.Link` gets one from `acorn:link`, with `QUARTET_WIRES="J2=uio0,K2=uio1,..."`.

## Tests

"New program" means a program for the chip that is not one of `examples/` as it is today. Each test also has a
script for the Pi. All of them are in [`pi/`](pi): `run.py` runs T0 to T8b in order and keeps the log.

| Test | New program |
|---|---|
| T0 load, T1 self-test, T2 wires | no |
| T3 UART | no (`examples/uart`) |
| T4 I2C sensor and memory | no (`examples/i2c`) |
| T5 SPI flash | no (`examples/spi_flash`) |
| T6 1-Wire thermometer, T7 six drivers | yes (`examples/linux_board`) |
| T8a DHT11 replaced by an infrared receiver | yes (`examples/linux_board`) |
| T8b sensor replaced under a UART | no |

### T0: load and host port

**Pass:** the SHA-256 of the file on the Pi is the one above; the loader ends with `done 1`; `acorn.py id` prints 30000000 Hz, ID `0x5112`, SIZE `0x0102`; `TIMEH:TIMEL`
read twice, 10 s apart by the Pi's clock, gives 30 MHz within 0.5 %; 1,024 words of seed 100 written to the data memory
of each cluster read back equal, and `HERR` stays 0. The time of that transfer is recorded (it gives the TCK that
OpenOCD reaches; `top.sv` follows up to 1.5 MHz).
**Negative control:** `acorn.py id` before the load must fail.

### T1: self-test

`python3 fpga/acorn/acorn.py selftest`: `sw/demo_board/selftest.py` with the pins of the chip driven and read through
JTAG. It does not touch the four wires.
**Pass:** all 12 stages ok. No seed: its patterns are fixed.
**Negative control:** stages `host` and `deadline` with `chip_hz=60_000_000` must fail in `deadline`.

### T2: the four wires

For each wire, with `pinctrl` on the Pi and `SYS.PINS` and the pin words on the chip:
(a) the chip drives 64 bits of seed 2001 from a `uo` pin, the Pi reads them;
(b) the Pi drives 64 bits of seed 2002, the chip reads them on a `ui` pin;
(c) an open-drain `uio` pin pulls low and releases 64 times;
(d) an open-drain pin at 0 and the Pi's pull-up: 0 with the wire connected, 1 once it is released. The level with the
Pi's pull-down is recorded.
**Pass:** no bit wrong. **Negative control:** (a) with the wire not connected must fail.

### T3: UART with `pl011` (`/dev/ttyAMA0`)

`J2=ui3`, `K2=uio0`. 9600, 115200, 460800 and 921600 baud, 8N1. At each rate 4,096 bytes in each direction, in blocks of
96 (the chip holds 128 received bytes while JTAG is busy). Seeds 3001 to 3004.
**Pass:** the bytes are equal both ways; `Uart.receive` reports no framing, parity or lost; the framing and overrun
counters of the Pi's port do not move.
**Negative control:** the Pi at 57600 with the chip at 115200 must not give the bytes.

### T4: I2C sensor and memory with `i2c-gpio`

`H5=uio2` (SDA), `J5=uio3` (SCL):
`sudo dtoverlay i2c-gpio i2c_gpio_sda=4 i2c_gpio_scl=3 i2c_gpio_delay_us=10 bus=3`.

- T4a, `lm75` at 0x48: 64 temperatures of seed 4001 in steps of 0.5 °C, set by the host in registers 0 and 1, read from
  `temp1_input` at least 2 s later. **Pass:** all 64 equal.
- T4b, `at24` as `24c02` at 0x50: 256 bytes of seed 4002 written through the driver's `eeprom` file, read back through
  it and by the host. **Pass:** equal, 10 times in a row (seeds 4002 to 4011).
- **Negative control:** a read of address 0x51 must fail.
- Optional, recorded apart: the Pi's hardware I2C (`i2c3-pi5,pins_14_15`, `J2` SDA, `K2` SCL) at 100 kHz. Its pull-ups
  are only the weak ones of the Pi and the FPGA.

### T5: SPI flash with `spi-nor`

`J5=ui3` (SCK), `J2=ui4` (MOSI), `H5=ui5` (select), `K2=uio0` (MISO), UART off the pins, overlay
[`quartet-spi-overlay.dts`](quartet-spi-overlay.dts). Image: 1,024 bytes of seed 5001.
**Pass:** `spi-nor` finds the flash and gives the ID `ef4017` in sysfs (`jedec_id`); the first 1,024 bytes of the MTD device
equal the image 10 times; after an erase and a write of 1,024 bytes of seed 5002 through MTD, MTD and the host read
them back.
**Negative control:** with the thread stopped (`RUN` = 0) the probe must not find the flash.
The program knows only the commands `9F 05 06 04 03 0B 02 20`; whether `spi-nor` needs another is what this test finds
out.

### T6: 1-Wire thermometer with `w1-gpio` and `w1_therm`

Part of T7, run alone first: `J5=uio2`, `sudo dtoverlay w1-gpio gpiopin=3`.
**Pass:** one device `28-*` appears; 100 reads of `w1_slave` all with `crc=.. YES` and the temperature that the host set.
**Negative control:** with the wire released the read must fail.

### T7: six stock drivers at once

UART off the pins. `QUARTET_WIRES="J2=uio0,K2=uio1,J5=uio2,H5=uio3"` and
`examples/linux_board/pi/check.py --link acorn:link --seed 6001`, started by `pi/check_at_hz.py`, which builds its programs
for the clock of the card, takes only the devices that appear after its start, and reads the infrared codes from
`/dev/lirc` if the Pi has no `ir-keytable`. Then the counts below, with the same programs and drivers.
I2C on GPIO14/15 (`at24`, `lm75`, `rtc-ds1307`), 1-Wire on GPIO3 (`w1_therm`), on GPIO4 a DHT11 (`dht11`).
**Pass:** the script exits 0, and: 100 of 100 reads of the memory, the temperature and the 1-Wire thermometer are
correct; the clock of the DS1307 advances 60 s ± 2 s in 60 s; of 20 reads of the DHT11 at least 18 succeed and none
gives a wrong value; no I2C or 1-Wire error in the kernel log.
**Negative control:** the same reads with wire H5 released must fail for the DHT11 only.

### T8: one protocol replaced while Linux uses the others

- T8a: the swap of T7 (DHT11 to infrared receiver and back, `gpio-ir`), 10 times, while three loops read memory, temperature
  and thermometer. Seed 8001. **Pass:** no read of the other drivers fails or is wrong; after each swap the new driver
  gets the value that the host set. **Negative control:** with wire H5 released no infrared code arrives.
- T8b: `examples/uart` on `J2`, `K2` with a stream in both directions (`pl011`), while the I2C sensor on `H5`, `J5` is
  replaced 20 times between addresses 0x2B and 0x2C. One program does both, because only one can hold JTAG. The rate is
  the fastest of 115200, 57600, 38400, 19200 and 9600 baud that is at most a fifth of the TCK measured just before, and
  the bytes per second of each direction are recorded. Seed 8002. **Pass:** not one UART byte lost or wrong; after each replacement the new address answers
  and the old one does not. **Negative control:** with wire K2 released the bytes to the Pi must be missed.

### Not planned

- **LIN:** the Pi's kernel has no LIN driver (`sllin` is not in it). `examples/lin` could only be tried from user space.

## Already checked in simulation

[`sim/run.py`](sim/run.py), Icarus and cocotb, on `top.sv` with models of the Xilinx primitives and of the TAP.
Passed: the host port at three TCK rates; the wires released after configuration; `examples/uart` and the I2C sensor
together over the four wires; a replacement of the sensor under a UART stream; stages `host`, `registers` and
`deadline` of the self-test; and, with `OPENOCD=1`, a real OpenOCD 0.12 that drives the same simulation through
`acorn.py` (adapter `remote_bitbang`), also through `acorn.link()` and the command line. The scripts of [`pi/`](pi) ran
on a fake Pi, where each of 25 planted faults fails its test and an error at any step leaves the Pi as it was.

**Not checked:** the other stages of the self-test in this simulation, the virtual pins among them (stage `pins` was
not run to its end); the driver `linuxgpiod`. The runs on the board do both.
