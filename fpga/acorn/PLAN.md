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
| 5 | `688bc3f` | The flash of the card, with its own bitstream: **T0 to T2 and T9 to T12 passed, 7 of 7**, with every negative control noticed. The flash is the same before and after |
| 6 | `bcb866d` | The same RTL at **60 MHz**, all tests after one load, on another board than run 5: **13 of 14, so the run has not passed.** T8a failed: one of 11 reads of the thermometer gave an old value. The flash is the same before and after. [Result](#result-run-6) |
| 7 | `c881a05` | Run 6 again on the same board, with more for the thermometer in T8a: **13 of 14, so the run has not passed.** T8a failed: 3 of 11 orders Convert T were not carried out, and the recording of the wire could not tell why. The flash is the same before and after. [Result](#result-run-7) |
| 8 | `f0e2a26` | 60 MHz again on the same board, with the edges of the 1-Wire bus recorded by the chip in T8a, and a new test, T13: a clock from outside at up to 25 MHz. **15 of 15: the run has passed.** In T8a 2 of 11 reads are excused, as the recording shows the bit that Linux spoiled in each. The flash is the same before and after. [Result](#result-run-8) |

Between runs 2 and 3 each test was tried alone on the loaded card ([`trials.txt`](results/trials.txt)). The chip passed. What
was corrected, all of it outside the chip:

| Where | What |
|---|---|
| Scripts | The mark in the kernel log had no end of line, so `dmesg` did not show it yet |
| `examples/linux_board/pi/check.py` | On a Pi 5 the overlay `w1-gpio` is loaded as `w1-gpio-pi5`, and it stayed there after the end |
| The same | It waited 10 s for the thermometer, and Linux repeats a search that fails after 10 s. Now 25 |
| Nothing, explained | Why that search fails, 3 times in more than 1,051: `w1-gpio` counts the time of each bit in software, and an interrupt makes a bit longer. With the four cores busy, 4 of 216 searches failed and the others needed 3 to 15 resets. With `modprobe wire disable_irqs=1`, none of 238, with 3 or 4 resets. The error flags of the chip stayed at 0 |
| T8a, stricter | One loop read the three other drivers in turn, 15 reads in ten swaps. Now each one has its loop, and each swap waits until all three end a read that began before it |

**Changed on 1 January 2027, after run 5 and before any load of a bitstream with another clock** ([`60MHZ.md`](60MHZ.md)). At 30 MHz
every condition is the one it was:

| Test | Before | Now | Why |
|---|---|---|---|
| T0 | the SHA-256 is in this file, and the clock is 30 MHz | both come from [`pi/bitstreams.py`](pi/bitstreams.py), one line for each bitstream. T0 loads nothing that is not there, and nothing that is held there | The clock belongs to the bitstream |
| T1, negative control | told 60 MHz, `deadline` must fail | told twice the clock of the card | At 60 MHz the old one was no error |
| T1, stage `efpga` | one edge with the time before it and after `CAP`, in six commands to OpenOCD | as many edges as leave a chance of 1/64 that a wrong `CAP` passes, 40 at most, each with four scans in one line of Tcl and the second time read before `CAP`. If 40 are not enough, T1 is **not measured** | The 16 bits of `CAP` come round every 1.09 ms at 60 MHz, and six commands take about 1.9 ms: see "The run at 60 MHz" |
| T9, T10 | five rates, one moment of the sample | the rates that the clock of the card can give, and for each the first sample that comes at least 28 ns after the edge. The log says which | 33 ns at 30 MHz are 17 ns at 60 |
| T11 | 15 and 7.5 MHz | 1/2 and 1/4 of the clock of the card | the same |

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
5. At the end: wires and flash released, overlays removed, UART on its pins, then `acorn.py release`, and only if it ends with 0 Reset on
   the board page (the card's flash image returns).
6. Random data is `random.Random(seed)`. The log of every run is kept, with the SHA-256 of the bitstream and the
   commit.

**After a reset of the chip the programs and their data are loaded again**, as its specification asks. Here the memories are
block RAM, and the registers of their addresses have an asynchronous reset: a reset in the middle of an access can spoil a word,
with any tool (Vivado reports it, REQP-1840). No test counts on the content after a reset: only `rig.fresh()` resets the chip, and
every test that runs a program loads it after that. The fake board spoils every word at each reset, so that a test that forgets it fails.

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
| T13 a clock from outside ([run 8](#run-8-planned)) | no (`examples/external_clock`) |

### T0: load and host port

**Pass:** the SHA-256 of the file on the Pi is in [`pi/bitstreams.py`](pi/bitstreams.py), and not held; the loader ends with `done 1`; `acorn.py id` prints the clock
that this table has for it (30000000 Hz for the one above), ID `0x5112`, SIZE `0x0102`; `TIMEH:TIMEL`
read twice, 10 s apart by the Pi's clock, gives that clock within 0.5 %; 1,024 words of seed 100 written to the data memory
of each cluster read back equal, and `HERR` stays 0. The time of that transfer is recorded (it gives the TCK that
OpenOCD reaches; `top.sv` follows up to 1.5 MHz).
**Negative control:** `acorn.py id` before the load must fail.

### T1: self-test

`python3 fpga/acorn/acorn.py selftest`: `sw/demo_board/selftest.py` with the pins of the chip driven and read through
JTAG. It does not touch the four wires.
**Pass:** all 12 stages ok. No seed: its patterns are fixed.
**Negative control:** stages `host` and `deadline`, told twice the clock of the card, must fail in `deadline`.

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
  and thermometer. Seed 8001. From run 7 on with [more for the thermometer](#run-7-planned). **Pass:** no read of the other drivers fails or is wrong; after each swap the new driver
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

## The flash of the card: T9 to T12

**Written on 1 January 2027, before any run of this part and before the first load of its bitstream.** Changed on the same
day, still before both, after another reader had looked for ways to write the flash. No pass condition has changed:

| What | Before | Now |
|---|---|---|
| T9 | the status last | the status first, and again at the end. If it says at the start that a write goes on or is allowed, the pads are released and the flash gets no other order |
| T10 to T12 | ran also after a T9 that failed | do not start, and not alone either before T9 has passed |
| The dump | nothing looked at which card it is | [`pi/card_id.py`](pi/card_id.py) goes before it |
| The guard | proved on its source, and 256 orders through a netlist of it alone | proved also as it is in the netlist of this bitstream |

Until here the chip was the device and Linux the controller. Now the chip is the SPI controller of a real memory: the
configuration flash of the card, an S25FL256S. The card belongs to others and that flash is never written.

### What is loaded for it

`quartet-acorn-flash-d40-s1.bit`, built by `fpga/acorn/build.sh 1` from a clean clone of commit `cdfc93a`, with Yosys 0.70 and the image
`quartet-openxc7:1`.

SHA-256: `cb5ace2b942b26ebd218bbe423412d938a183583ae90a5eba7396003d4528058`

The chip runs at 30 MHz. nextpnr gives 44.58 MHz, that is, **10.9 ns of slack** in 33.3 ns. Seeds 2 to 5 gave 38.59, 39.58, 42.23 and 42.63 MHz. A second
placement of seed 1 gave the same `.fasm`, byte by byte.

The RTL of the chip is the same. New around it: [`flash_guard.sv`](flash_guard.sv), the primitive STARTUPE2, and five pads.
The layout of the registers has not moved, so `acorn.py` works with both bitstreams, and T0 to T8b can run on this one.

| Signal | Ball | Pin of the chip | Source |
|---|---|---|---|
| CS | T19 | `uio4` | `specifications.md`, "SPI Flash", and [`sqrl_acorn.py`](https://github.com/litex-hub/litex-boards/blob/51a4f958a7c8e8504650624b6c0426128de584a8/litex_boards/platforms/sqrl_acorn.py) |
| SCK | CCLK, through STARTUPE2 | `uio5` | the same file has no ball for it |
| MOSI | P22 | `uio6` | the same |
| MISO | R22 | `ui7` | the same |
| WP, HOLD | P21, R21 | none: 0 and 1 while the pads are on | the same |

All are released after the load, with a pull-up (WP: pull-down), until `card.flash(True)`. The build fails if any ball drives
besides these four, the four wires and the four LEDs.

### The guard

It is logic of the board, not of the program. An order goes on only if its first byte is `9F` (identity), `05` (status) or `03`
(read). At the first bit that none of them has, CS goes up instead of the clock edge, so the flash gets 7 clocks at most.
The data sheet (001-98283, write enable) says that an order needs its eighth bit. After a wrong order the guard stays closed
until the next load: the flip-flop has no reset.

STARTUPE2 swallows the first three clocks after the configuration (UG470, USRCCLKO). The guard gives 20 clocks first, with CS
high. Without them the flash would see `03` with its first bit lost, which begins like `06`, write enable.

[`proof/guard.py`](proof/guard.py) takes half a minute:

| What | Result |
|---|---|
| Seven rules for any inputs, any number of clocks, a reset at any moment and 0 to 15 swallowed clocks (Yosys, `pdr` of ABC) | proved |
| All 256 first bytes: plain, with a clock that stops after each bit, CS up after each bit, a glitch of one clock on each input at each of 24 moments | 46,562 runs, no wrong order reaches the flash |
| The 256 bytes through the netlist that Yosys makes for the FPGA | 256 right |
| 11 spoiled copies, among them `06` in the list, a late decision, no spare clocks | all rejected |

Yosys does not leave the guard as it is written: the state becomes one-hot, one of its bits is the same flip-flop as the one that
releases the pads, and the pins of the chip go into its LUTs. So [`proof/built.py`](proof/built.py) takes the guard out of the netlist
of the whole FPGA that `build.sh` gave to nextpnr for this bitstream (`quartet-acorn-flash-d40-s1.netlist.json`, SHA-256
e1c2a3c95d3351f2362bd7e84918a7ed07069c9bff556913cfad2acf52f2074a), from the pads back: 27 flip-flops and 64 cells of logic. A minute and a half:

| What | Result |
|---|---|
| The same seven rules, with any value in any clock on the 8 flip-flops that feed the guard | proved |
| The pads do in every clock what `flash_guard.sv` does, for any number of clocks | proved |
| The whole bench | 46,562 runs, no wrong order reaches the flash |
| 58 spoiled copies, each with one LUT inverted | the comparison rejects all 58, and each rule at least one |

**What it does not cover:** what comes after the netlist, that is, placement, routing and the bits of the FPGA; a fault in the FPGA itself; the analogue
shape of the signals; and JTAG, through which another tool can write the flash. **WP protects nothing here:** the makers of
the card set the QUAD bit, and with it WP and HOLD are data lines (data sheet, section on WP#). The guard is the only barrier.

**Changed after run 5, for the next bitstream.** All the above is the guard of run 5, commit `688bc3f`. In it, a loss of lock of the clock generator in the middle of an order
releases CS and the clock at the same moment, and both rise with their pull-ups. If the clock is the faster one, the flash counts one or two edges more with CS still low. An order with 6 or 7 bits could end so,
with a byte that the guard had not seen whole. This file said before that a reset of the chip does this. That was wrong: a reset of the chip only lets go of its own pins, and then the guard raises CS as always.

Now the release has no reset. It waits until CS has been driven high for a whole clock at least, and if the clock stops, CS stays driven high. Every register has a value from the configuration on. The proof
has no exception any more for the moment of a reset, and it begins in the first clock after the configuration, with a reset or without one:

| What | Result |
|---|---|
| Eight rules. The new one: pads released, CS high and the clock low until the program asks for the flash | proved |
| The bench, with a reset a quarter of a clock before an edge at each of 23 moments, CCLK with its pull-up, and CS 10 ns slower than it | 52,450 runs. The guard of run 5 fails it |
| 15 spoiled copies | all rejected |
| `proof/built.py` on the netlist of this source (Yosys 0.70, 30 MHz; no bitstream was made of it) | the eight rules and the comparison proved, 52,450 runs, 60 of 60 spoiled copies rejected |

The bench found a mistake in the first version of this change that the rules cannot see, because in them a reset lasts whole clocks: CS low for less than one clock was forgotten, and the pads were released 9 ns after it. It is now one of the spoiled copies.

### Speeds

With this bitstream the chip runs at 30 MHz (at 60: [`60MHZ.md`](60MHZ.md)) and its line unit needs 2 clocks per bit: **15 MHz is the limit**. Order `03` goes up to 50 MHz. The rates are
1, 3.75, 7.5, 10 and 15 MHz. At 15 MHz a bit lasts 67 ns and its data has 33 ns to come back:

`2.1 (route to STARTUPE2) + 6.0 (DS181, TUSRCCLKO) + 8.0 (tV) + 6.8 (route from MISO) + about 2 (flip-flop, input pad) = 25 ns`

The routes are those of this bitstream, and the 2 ns are an estimate. The program is `examples/spi` with another eFPGA function,
[`pi/flash_late.v`](pi/flash_late.v), that takes the sample one clock later, because the guard adds a clock on the way out.

### The reading to compare with

Another tool reads the same flash **before** the load, through the design that the card boots:

```sh
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-before.bin      # 32 MiB, about a minute
```

It is the tool of fpgas.online (`verify/src/fpgas_online_verify/boards/acorn/spi_flash.py`, commit `6ffb35f`), installed on the Pis. Without `write`
it refuses every order that is not a read. It needs the card on the PCIe bus as `10ee:7021`, that is, after a Reset and before T0. It writes registers
of whatever is at that address without a look at which card it is, so `card_id.py` looks first and stops if it is another one. It wants the subsystem
`1e24:021f` too, because other boards have `10ee:7021`.

The other way is openFPGALoader with its own bridge, if the card does not run that design:

```sh
openFPGALoader --cable libgpiod --device /dev/gpiochip15 --pins 10:9:11:8 --fpga-part xc7a200tfbg484 \
   --dump-flash --offset 0 --file-size 6475624 quartet-before.bin
```

It needs `spiOverJtag_xc7a200tfbg484.bit.gz` in the folder of openFPGALoader and the PCIe endpoint removed, and it resets the FPGA at the
end. It has no guard, and even for a dump it sends `FF`, `66`, `99` and `AB` before `9F` (`spiFlash.cpp`, constructor). None of them writes
an S25FL256S: `FF` ends a mode, `AB` reads a signature, `66` and `99` are not in its table of orders. The first way is better.

Third source: the makers publish both images (release `vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd`). The hash of the first
one, 2,051,024 bytes at address 0, is `a508e0c421569fcc2501857211bc4e763c7d0df4eb51ab751945893a62be5806`.

### Rules for this part, besides those above

7. T0, T1 and T2 with this bitstream first, then T9, T10, T11, T12 in this order. If T9 fails, the others do not start.
8. Before and after: `quartet-before.bin` and, after the Reset, a second dump. Their SHA-256 must be equal. **If they are
   not, that is the first thing reported**, to the owners of the card too.
9. A Reset empties `/home/pi`: the log and the first SHA-256 are copied before it.
10. **No load and no Reset while the chip has the flash.** `acorn.py release` ends with 0 before either of them
    ([why](60MHZ.md#the-second-reader)). If it cannot, there is no Reset, and a person decides.

### T9: identity

Order `05`, at 1 MHz. If WIP or WEL is 1, or nobody answers, T9 ends there as failed, with the pads released. Then 20 times at each rate, order `9F`; then order `05` again.
**Pass:** `01 02 19` every time; in the status WIP (bit 0) and WEL (bit 1) are 0; the guard is open. Bytes 4 to 8 are recorded.
**Planted error:** with the pads released the program runs and the identity must not come.

### T10: blocks

Six blocks of 4,096 bytes, at 0x000000, 0x400000 and four addresses of seed 9001 inside the two images, at each of the five rates,
twice. The SHA-256 of each read is in the log.
**Pass:** all 60 reads equal the same bytes of the other tool, which are not blank; the guard is open.
**Planted error:** with the sample of `examples/spi`, `late = 0`, block 0 at the fastest rate must come wrong. With the other
late sample, 2 or 1, the result is recorded: with both there is a measure of how long the data takes.

### T11: the whole first image

2,051,024 bytes at half the clock of the card and again at a quarter: 15 and 7.5 MHz with a chip at 30. About 5 minutes, nearly all of it JTAG (a guess from run 3).
**Pass:** both SHA-256 equal that of the same bytes of the other tool. Whether that one is the published hash is recorded.
**Planted error:** with the first 64 KiB read from address 1 the SHA-256 must be another one.

### T12: the guard

The chip sends order `35`, which reads the configuration register: if the guard failed, nothing would be written. It is the
last test, because only a new load opens the guard again.
**Pass:** the guard says closed; the identity does not come any more, nor after a reset of the chip, a new load of its program and
the pads off and on.
**Planted error:** order `05` sent in the same way must leave the guard open and the flash answering.

### The run

```sh
tar -xzf quartet-acorn.tar.gz
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-before.bin && sha256sum quartet-before.bin
# only if the three have ended well:
cd quartet-acorn
sudo python3 fpga/acorn/pi/run.py --bit ../quartet-acorn-flash-d40-s1.bit --flash ../quartet-before.bin T0 T1 T2 T9 T10 T11 T12
# copy quartet-log/ and the SHA-256, press Reset on the board page, unpack the archive again, and then
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-after.bin && sha256sum quartet-after.bin
```

### Result: run 5

Once, on one board: [`run5.txt`](results/run5.txt), [the two dumps](results/run5-dumps.txt). The commit is the one of the public repository.

| Test | Result |
|---|---|
| T9 | Status `00` before and after. `01 02 19` in 20 of 20 at 1, 3.75, 7.5, 10 and 15 MHz. The first 8 bytes: `01 02 19 4D 01 80 32 30` |
| T10 | 60 of 60 reads equal the other tool |
| T11 | 2,051,024 bytes at 15 and at 7.5 MHz: both times the SHA-256 that the makers of the card publish. 20.7 kB/s at both rates: the limit is JTAG |
| T12 | `35` closes the guard, and nothing but a load opens it |
| The whole flash, 32 MiB, before and after | The same: `bc2600161d377e3ad3aa25e410862a24c3eaa4ff7ee31277041c44e6882a9aea` |

**When the data comes back.** At 15 MHz our sample is right. The one a clock earlier, that of `examples/spi`, gives 1,307 wrong bytes of 4,096, and the one a clock later is right too. If each bit were the one before it, except the
first after each pause of the clock, 1,307 is the number that the same block would give. So the data comes back later than the early sample and before ours, 33 ns after it, as the budget above says. That is one block on one card.

So STARTUPE2 of nextpnr-xilinx works in the real part, which was open until this run. The run took 5 min 43 s, and everything from the upload to the second dump less than 11 minutes.

### Already checked without the board

[`sim/test_flash.py`](sim/test_flash.py), on `top.sv` with the flash model of `examples/spi`, its identity changed and its output 8 ns late,
behind a STARTUPE2 that swallows three clocks and adds 6 ns: the five rates, 600 bytes in one selection, the pads released before and after, six wrong
orders of which none arrives, and 15 swallowed clocks. The early sample fails there at 15 MHz. Stages `pins` and `mail` of the
self-test have now run to their end in simulation too, with 326 and 25 checks. `pi/dry.py` runs T9 to T12 on
the fake Pi, and each of 9 planted faults fails its test. Two of them are a status with WIP or WEL at 1: the flash gets one order `05` and nothing
else. After every fault of T9 the others do not start.

**Not checked before the run:** whether STARTUPE2 of nextpnr-xilinx works in the real part (the bits are in Project X-Ray, and the netlist ties GTS, GSR
and PACK to 0 and KEYCLEARB to 1); the routes to the pads, which the timing report leaves out; the real TCK.

## The run at 60 MHz

Written on 2 January 2027, before it. The same RTL, the same tests and the same seeds as runs 3, 4 and 5, all in one run and after one load,
with the bitstream of Vivado that [`60MHZ.md`](60MHZ.md) describes: `quartet-acorn-vivado-d20-base.bit`, SHA-256
`1ea74a464bb140de956c2439738b19a2d9aa977fe1dfd095dd87a468c575d76f`. It was built from commit 1f790a8. Everything that goes into it (`src/`, the
`.sv` and `.xdc` files of this folder and `vivado.tcl`) is the same in the commit of the run. (After the run `vivado.tcl` got one more check, of the balls.) A second reader has read the proof of its guard, and [its three conditions](60MHZ.md#the-second-reader) are rules here:
this file and no other, the balls looked at, and no load nor Reset while the chip has the flash.

**Pass:** T0 to T8b and T9 to T12, 14 of 14, each with the conditions above and its negative control noticed, the end as planned, and the 32 MiB
of the flash the same before and after.

### What changes with the clock

| Test | At 30 MHz | At 60 MHz |
|---|---|---|
| T0 | 30,000,000 Hz, and the time within 0.5 % | 60,000,000 Hz, and the time within 0.5 %: 59.7 to 60.3 MHz over 10 s. ID `0x5112` and SIZE `0x0102` are the same |
| T1 | 12 of 12 | 12 of 12, and `CAP` by the rule below |
| T1, negative control | told 60 MHz, `deadline` fails | told 120 MHz, `deadline` fails |
| T2 | | the same |
| T3, T4, T5, T6, T7, T8a, T8b | programs built for 30 MHz | the same programs built for 60. Baud rates, seeds, counts and conditions are the same |
| T9, T10 | 1, 3.75, 7.5, 10 and 15 MHz | 1, 3.75, 7.5, 10, 15, 20 and **30 MHz**. At 30 the sample comes 33.3 ns after the edge (`late = 2`), and the data takes 27.4 ns by our sum. So T10 has 84 reads, not 60 |
| T11 | 15 and 7.5 MHz | 30 and 15 MHz |
| T12 | | the same. Between two orders CS is high for 67 ns, and the flash asks for 10 after a read |

**`CAP`.** The measured TCK of this Pi is 322 to 364 kHz (T0 and T8b of runs 1 to 5), not the 1.5 MHz of the simulation. So the six commands
around the edge of runs 2 to 5 would take 1.7 turns of `CAP` at 60 MHz, and T1 would have failed without a fault of the chip. Now there are
four scans in one line of Tcl. On the C++ model of the chip, with 0.01 ms for each scan besides its bits, which is a guess:

| TCK | Span | Edges | `CAP` |
|---|---|---|---|
| 364 kHz | 44,876 clocks, 68 % of a turn | 11 | measured |
| 322 kHz | 50,508, 77 % | 16 | measured |
| 300 kHz | 54,092, 82 % | 22 | measured |
| 270 kHz | 59,724, 91 % | 40 | not measured |

For equal spans "not measured" begins above 59,000 clocks, 90 % of a turn. An edge with a whole turn does not count, and one wrong `CAP` is a fail. A `CAP` that
is always wrong by less than the span is not seen here. **If T1 is not measured and nothing in it has failed, the later tests run, and the run is not a
pass:** it is "13 of 14, and T1 not measured".

**T1 to T8b stop nothing but themselves, as before:** after a fail of T0, T1 or T2 nothing else runs, and after one of T9 no other test of the flash.

### Rules of this run

The rules above, and those of the run on the Arty ([its plan](../arty/PLAN.md)):

1. **A board without files of others, and nobody on it.** The first look only reads: `look.py --acorn` with a `--since` of an hour ago, and how many files
   the home folder and `Uploads` have. If somebody is there, or the home folder has files of others, we leave it. No shared session, no key of ours, and nothing private on the screen or in a
   file name.
2. **Look again right before the load,** with the time of the first look, or of the start of the Pi if it had to be reset. If anything has changed, nothing is loaded.
3. **One run.** No condition changes on the way, and there is no second try.
4. **Nothing is written into the flash.** No command here has an option to write, the guard lets only reads through, and two dumps by another tool are compared.
5. **The end always comes,** also after a fail, a time limit, a signal or a lost connection (`setsid`): the wires and the flash released, the chip reset, the
   overlays removed, the pins of the Pi as before. If the card cannot be reached, it is tried once more with a new OpenOCD. The end is a condition of the run: the
   guard says that it has released the flash, or the log says `NO RESET`.
6. **An end that is ours only.** Before the first write of each test, and at the end, our registers have to answer `AC07`. If they do not, nothing is written, and
   the run has failed. Our OpenOCD has a free port and a secret word, so nothing goes to one of somebody else.
7. **Reset only if nobody has come, and only after the release.** It starts the Pi again, which empties the home folder and brings the image of the
   flash back into the FPGA. So: look again with the time of the load, then `acorn.py release`, and Reset only if that has ended with 0. If it has
   not, the board stays as it is, and a person decides. If somebody is there, or there are files of others, no Reset: our files are deleted by their
   names, the chip stays with its wires and the flash released until the next load, and we say so in the result. Then there is no second dump
   either, and the flash counts as not compared.
8. The log is copied to our computer during the run, and with the first SHA-256 once more before the Reset.

What no script can close: somebody who loads between our question and our next write.

### Commands

```sh
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-before.bin && sha256sum quartet-before.bin
sha256sum quartet-acorn-vivado-d20-base.bit
cd quartet-acorn
python3 fpga/arty/pi/look.py --acorn --since "DATE TIME"        # in UTC. Only if it ends with "nobody is here":
sudo setsid python3 fpga/acorn/pi/run.py --bit ../quartet-acorn-vivado-d20-base.bit --flash ../quartet-before.bin --out ../quartet-log \
   T0 T1 T2 T3 T4 T5 T6 T7 T8a T8b T9 T10 T11 T12 > ../quartet-run.out 2>&1 < /dev/null &
# wait for the line "summary", copy the log, then
python3 fpga/arty/pi/look.py --acorn --since "TIME OF THE LOAD"
# only if nobody is there:
PYTHONPATH=sw python3 fpga/acorn/acorn.py release               # and only if it ends with 0: Reset on the board page, the archive again, and
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-after.bin && sha256sum quartet-after.bin
```

From the times of runs 3 and 5 it takes about 12 minutes, and 20 with the dumps and the Reset. The limits of the tests add up to 80 minutes.

### Result: run 6

Once, on one board, on 2 January 2027: [`run6.txt`](results/run6.txt), [the two dumps](results/run6-dumps.txt). The commit is the one of the public repository.
**13 of 14 tests passed. The run has not passed.** The flash, 32 MiB, is the same before and after:
`884fafb1fc22f0062a791c32fc900b4d587885343eb8cdfde23dd4b68c1f3c3e`. Every negative control was noticed, the guard had released the flash at the end, and the
Pi was as before.

| Test | Result |
|---|---|
| T0 | 59,999,792 Hz over 10 s of the Pi. TCK 249 to 290 kHz |
| T1 | 12 of 12. `CAP` was measured: 36 edges, with 61 to 66 % of a turn around each |
| T2, T3, T4 | passed. T3 up to 921,600 baud, both ways at once |
| T5 | passed, with the new program of `examples/spi_flash` |
| T6, T7 | passed: 100 of 100 reads of each driver, and 20 of 20 of the DHT11 |
| **T8a** | **failed.** Infrared and DHT11 right after 10 of 10 swaps, 102 reads of the memory and 206 of the temperature right. Of 11 reads of the thermometer one gave 23.25 degrees instead of 21.75 |
| T8b | passed: 20 of 20 replacements, not one byte of 27,912 lost or wrong |
| T9 | the identity in 20 of 20 at each of the seven rates, up to **30 MHz** |
| T10 | 84 of 84 reads equal the other tool |
| T11 | 2,051,024 bytes at 30 and at 15 MHz: both times the SHA-256 that the makers of the card publish. 20.7 kB/s at both |
| T12 | `35` closes the guard, and nothing but a load opens it |

**T8a, what is certain.** 23.25 degrees is the value with which the program of the thermometer starts. The host had set 21.75 before Linux found the device. The
program copies the value of the host into what Linux reads only when it gets the order Convert T, and nothing else writes it. So the wrong read was the first
one, no Convert T had been carried out before it, and the data came over the wire whole, with a right CRC.

**The likely cause, not proved:** the order Convert T of the first read was spoiled on the wire. `w1-gpio` makes each bit in software, and an interrupt makes a bit longer. That was
measured at 30 MHz (above, "Nothing, explained": 4 of 216 searches failed with the cores busy), and in T8a three loops and the overlays keep the Pi busy. A thermometer that
misses that order keeps its old value, and a real DS18B20 does the same. Linux does not notice it. **The other possibility is that the chip missed a good order.** This log cannot tell the two apart: it
does not have `CNT_CONV`, the number of orders that the program has carried out. T6 and T7 at 60 MHz say little about it, as the value is the same in all their reads, and a lost order
shows only in the first one.

**What would tell them apart,** in another run: the host sets a new value before each read, and the log has `CNT_CONV` and `CNT_READ` of the program. And a recording of the wire for a read in
which they differ. That was [run 7](#result-run-7), which could not tell them apart either, and [a simulation of this order](#the-first-convert-t-simulated) came first.

**When the data of the flash comes back.** At 30 MHz on the wire the sample 16.7 ns after the edge is right too, and the one at the edge is not. So on this card, for one block, the way
back is shorter than 16.7 ns, where the sum of the worst cases says 27.4.

**One difference with the commands above:** `run.py` had `--ignore-who`. Without it, it takes the window of the tmux that the site itself opens for a person, and does not start. `look.py`, which
knows that window, had found nobody one second before. Since then `run.py` knows it too.

### The first Convert T, simulated

After run 6, with no board: [`sim/onewire`](sim/onewire/protocol.py), the C++ model at 60 MHz. Linux has the times of `w1_io.c` of its kernel and sends Match ROM and the 8 bytes of the ROM, as
`w1_therm` does. The wire was judged by the [`pi/w1_log.py`](pi/w1_log.py) of then, which knew only the data sheet of the DS18B20.

**The chip missed no good order.** Of 144 good orders, each in a start of its own, it carried out 144. They come as the first order after a load, or after the search and the questions of the driver. In the four turns
of the threads, in four parts of a clock, and with the clock of the chip 100 ppm faster or slower, which takes each order through about ten turns. Meanwhile the DHT11 and the infrared
program are replaced again and again, and the I2C thread is read. At 30 MHz it is the same, 144 of 144, and on the RTL one start at 60 MHz. If the chip
lost one order in 50 or more, 144 without a loss would be a chance of 5 %: in run 6 it was one in 11. The planted error, a line unit that looks at the wire 3 µs after the edge and not 30, is noticed.

**One longer bit gives exactly what the log of run 6 shows:** the old temperature, with a right CRC and a presence. Linux does not notice it in any of these cases.

| What an interrupt makes longer | By | The chip |
|---|---|---|
| the low of a 1, 6 µs | up to 23 µs | carries the order out |
| | 25 to 2,000 µs | does not: **old temperature, CRC YES** |
| the low of a 0, 60 µs | up to 320 µs | carries the order out |
| | 328 to 1,000 µs | does not: **old temperature, CRC YES**. The chip takes 384 µs of low for a reset |
| the high after a bit | up to 3,000 µs | carries the order out |
| the low of the reset | up to 3,000 µs | carries the order out |
| the high of the reset | up to 90 µs | carries the order out |
| | 110 and 200 µs | would carry it out, but Linux misses the presence and begins again |

It is so for each of the 80 bits, one after the other, with 30 µs more in a 1 and 330 in a 0. Only the last bit is too late for it. The data sheet asks for at most 15 µs in a 1, so a real DS18B20 may
lose the order even sooner. **The weak point is the 1:** the order has 32 of them, and while one is low an interrupt of some 25 µs is enough. The kernel keeps interrupts off while it reads a bit and not
while it writes one, so a spoiled order does not come with a wrong CRC.

**What this does not say:** how long the interrupts of the Pi are. We have never measured it: what we have is how many searches failed (above, "Nothing, explained"). So the cause of run 6 is
likely, and still not proved.

### Run 7, planned

**Written on 2 January 2027, before the run.** The same bitstream, the same 14 tests, rules and commands as [run 6](#the-run-at-60-mhz). Only T8a changes:

- The host sets a new temperature before each read of the thermometer, one that the chip has not had before. In run 6 only the first read could show a lost order.
- The log has for each read: its two times, the value set and the value read, and `CNT_RESET`, `CNT_CONV` and `CNT_READ` of the program before and after it.
- `pi/w1_record.py` (gone since run 8) records the wire: a process that reads the levels of the GPIOs from `/dev/gpiomem0`, the only thing that it opens, and only for reading. No driver, overlay or pin
  changes, and it needs no more rights than `run.py` has. Each edge has the time of the last look before it and of the first one after it. A moment of more than 5 µs without a look is in the recording as blind.

**Pass,** for the thermometer: each read has the temperature set before it, **or** `CNT_CONV` did not grow in that read and the recording shows an order that was not a good Convert T. **A good order on the
wire with `CNT_CONV` the same is a failure of the chip.** Nothing is excused if:

- the recording cannot tell, because of a blind moment, or there is none;
- the recording is not right about the other reads: it has to show a good order in at least three reads with the right temperature, and in more of them than it shows a spoiled one;
- `CNT_CONV` grew and the temperature is the old one.

The other conditions of T8a are as before, and no other test changes. A lost order that is excused is in the log and in the result.

**A good Convert T,** for the judge of the recording: 80 bits after a reset, the right ones, each 1 low for at most 15 µs and each 0 for 55 to 120. The data sheet says 60; the 5 are for the clock of Linux.

**What may go wrong with it:** the recorder has never run on a Pi 5, only on Linux in a container. How often it looks there is a guess, 1 to 2 µs. It takes one of the four cores, so the Pi is busier than in run 6.
If it is blind too often and an order is lost, the run fails and does not tell the cause.

### Result: run 7

**13 of 14, so the run has not passed.** 2 January 2027, 04:47:39 to 04:59:20 UTC, the card of run 6, the scripts of public commit `c881a05`. **T8a failed: in 3 of 11 reads of the thermometer the order
Convert T was not carried out, and Linux got the temperature of the read before, with a right CRC. The recording could not tell whether Linux had spoiled these three, so none is excused.**
Log: [`run7.txt`](results/run7.txt), and the flash before and after: [`run7-dumps.txt`](results/run7-dumps.txt), both times `884fafb1…3c3e`. Every negative control was noticed, the guard had released the flash
at the end, and the Pi was as before.

The other 13 passed as in run 6: 59,999,130 Hz and a TCK of 274 to 303 kHz; 100 of 100 reads of each driver in T6 and T7, and 19 of 20 of the DHT11; the infrared and the DHT11 of T8a right after 10 of 10
swaps, with 97 reads of the memory and 195 of the temperature; in T8b not one byte of 13,084 lost; the flash read at up to 30 MHz.

**What the recording gave:**

- 6,418 edges in the 9.1 s of the 11 reads, and **733 moments of more than 5 µs without a look**, about 80 in each second.
- One look took about 3 µs, and not the 1 to 2 that we had guessed. This comes from the uncertainty of the lows in the log, 6 to 7 µs for the two edges together. The time of a look itself is not in the log, which is our omission, and
  nor are the edges: only what the judge said of them.
- **It did not recognise one good order, not even in the 8 reads with the right temperature.** For seven of them it says "unknown": a 1 that Linux wants low for 6 µs was seen low for between 8 to 11 and 15 to 17 µs, and the
  judge accepts 15 at most. In the eighth a 0 was low for 139 to 146 µs, more than the data sheet allows, and the chip took it. So "0 missed" in the log says nothing: a good order that the chip had missed would not have been seen either.

**What the counters of the program give.** `CNT_RESET` counts each low of more than 384 µs. A read that nobody disturbs has two, one before each order:

| Reads | Resets in each | `CNT_CONV` | Temperature |
|---|---|---|---|
| 6 | 2 | +1 | right |
| 2 | 4 | +1 | right |
| 3 | 3, 5 and 6 | the same | **the old one** |

So in all three there were more resets than Linux sends for one good read, and the recording has pieces of 24 to 49 bits between them, where an order has 80. In the first of the three it has 49 bits, with a low of 252 to 258 µs, then a
reset, then 24 bits.

**What we infer, and it is not proved:** Linux held the wire low for more than 384 µs in the middle of the order, and that is a reset for the chip. [The simulation](#the-first-convert-t-simulated) gives this result for such a
low. No read with the resets of a good one lost its order. But the pass condition asks for a recording that shows it, and this one does not. The chip is not cleared by this run.

**More orders were lost than in run 6,** 3 of 11 and not 1 of 11, though in run 6 only the first read could show it. The recorder kept one core of the Pi busy with a higher priority, and that may have made it worse: a guess.

**Counted afterwards, by another reader of the same log. It does not change the result.** `w1_therm` sends one reset before each order. It sends Convert T (80 bits) again only if there was no presence, and the
read of the scratchpad (80 bits, and 72 of the answer) until its CRC is right. The judge leaves out a complete read of 152 bits. After each low that is long enough for a reset it also leaves out the lows of the first 500 µs, as they could be the
presence: in the middle of an order that is room for 6 or 7 bits. So where an order was cut, its bits are the first piece, 1 for the long low, those 6 or 7, and the second piece:

| Read | Convert T | A read that Linux had to repeat | Resets in the recording, with the complete read | Resets that the chip counted |
|---|---|---|---|---|
| 3, **lost** | 49 + 1 + 6 + 24 = **80** | | 3 | 3 |
| 4, right | 80, not cut | 47 + 1 + 6 + 98 = **152** | 4 | 4 |
| 5, **lost** | 31 + 1 + 6 + 41 = 79, and up to 4 hidden | 49 + 1 + 6 + 96 = **152** | 5 | 6 |
| 7, right | 80, not cut | 47 + 1 + 6 + 98 = **152** | 4 | 4 |
| 8, **lost** | 47 + 1 + 6 + 26 = **80** | 39 + 1 + 6 + 106 = **152** | 5 | 5 |
| the other six | 80, not cut | | 2 | 2 |

With 6 the lengths come out right in six of the seven cuts, and the seventh is one bit short with some hidden. So in each of the three lost orders Linux held one bit low for about 480 µs or more, and then went on with the next one. In no order that
the chip carried out does the recording show such a cut. The Pi and the chip, each on its own side of the wire, agree on the number of resets in 10 of the 11 reads. **So the three orders were lost by Linux, as far as this log can say it.** A
recording that also recognises a good order is still missing, and with it the proof that the chip never misses one on this board.

**One difference with the commands above:** after the Reset the site checks its board by itself. The second dump waited until that had ended and `look.py` found nobody.

### Run 8, planned

**Written on 2 January 2027, before the run.** The bitstream, the rules and the commands of [run 6](#the-run-at-60-mhz), with T13 added to the list of tests. T8a has another recorder, and T13 is new. T0 to T7, T8b
and T9 to T12 have the conditions of before. They use the programs of `examples/` of this commit: UART, I2C and SPI flash have been corrected since run 7.

**Pass:** 15 of 15, each with its negative control noticed, the end as planned, and the flash the same before and after.

#### T8a: the chip records the wire

In run 7 a program of the Pi looked at the wire, too seldom, and kept a core busy. Now a free thread and a free line unit of our chip ([`pi/w1_edges.s`](pi/w1_edges.s)) keep the time of each edge, to one clock (16.7 ns).
They are in the other cluster than the thermometer, and drive nothing. The host takes the recording over JTAG when the bus is quiet: in the 750 ms in which Linux waits for the temperature, and after the read. So each read has two
recordings, each with the growth of `CNT_RESET`, `CNT_CONV` and `CNT_READ`. The presence and the 80 bits of an order are kept, and of the answer only the number of lows. All edges go to the log. The search that Linux repeats every 10 s is off in T8a,
as it would fill the memory.

**It is the same chip that is under test.** A recorder on the same die shares the clock and the input pin with the thermometer: a fault of those two would be in both. T0 measures the clock, and the edges have to fit the times that Linux uses.

Two things are kept apart in [`pi/w1_log.py`](pi/w1_log.py):

**1. The prediction, frozen with this commit.** From the edges alone, how much each counter has to grow. Its constants are those in the source of the program (`examples/linux_board`), not results of run 6 or 7:

| What the program does | Constant |
|---|---|
| looks at the wire this long after a fall: low is a 0, high a 1 | 30 µs |
| is deaf to another fall for this long after the one of a bit | 48 µs |
| takes a low for a reset, from | 384 µs (8 x 48) |
| answers a reset after 30 µs, for | 144 µs (3 x 48) |
| after a reset, carries out an order if all its 80 bits are right | Match ROM, the ROM, `44` or `BE` |

Closer than 1 µs to a limit both answers are right. For a reset that begins while the program is still in the bit before, the limit may be up to 48 µs lower.

**2. The excuse, from the data sheet of the DS18B20.** A 1 may be low for at most 15 µs, and a 0 for 120. Linux asks for 6 and 60.

**Pass,** for each read of the thermometer: the temperature set before it, **or** all of this:

- the three counters grew as the edges predict, in both recordings;
- the order was not carried out, and the first bit that the program read as something else than Linux had to send was low for longer than the data sheet allows. The log names the bit and its time.

**Nothing is excused** if the recording was full, damaged or cut, or if fewer than three reads have the right temperature and a whole Convert T in their edges, or if there are not more of those than lost ones.
**Any counter that differs from its prediction fails T8a,** also in a read with the right temperature: "the chip did with every order what its edges say". An order that is good by its edges and not carried out is a fault of the chip, and the log says "missed".
If a read is excused, the result says it in its first lines. The other conditions of T8a are as before.

**A low between 15 and 30 µs in a 1** is outside the data sheet, and our program still takes the order. That is no error and needs no excuse: the temperature is right.

#### T13: a clock from outside

The RP1 of a Pi 5 has a PIO, a small state machine with a clock of 200 MHz. [`pi/pio.py`](pi/pio.py) makes it a serial controller, and our chip only listens, with the programs of
[`examples/external_clock`](../../examples/external_clock/README.md). Linux fills a FIFO and does not make the edges. If it is late the clock waits low, which is allowed.

| Wire | GPIO | SPI listen | I2S receive |
|---|---|---|---|
| H5 | 4 | clock | clock |
| J5 | 3, with the pull-up of 1.8 kΩ | select | not connected |
| J2 | 14 | MOSI | WS |
| K2 | 15 | MISO | data |

For each program and rate there are 20 captures of random data, seeds 13001 and 13002: for SPI 510 bytes on each of the two lines, in four transfers, and for I2S 896 words of 16 bits without a gap. Each is compared word by word, with the length of each transfer, and by its CRC-32.

| Rate | Half of the clock | |
|---|---|---|
| 1, 5, 10 MHz | 500, 100, 50 ns | **has to pass** |
| 14.3 MHz | 35 ns | **has to pass.** At 15 MHz the halves could not be equal |
| 20 MHz | 25 ns | **has to pass** |
| 25 MHz | 20 ns | only measured. The chip has to see each half, and needs 17.5 ns of it: 2.5 are left for the pads, the wires and the jitter |

**Pass:** not one word wrong in the 20 captures of both programs at each rate up to 20 MHz, both negative controls noticed in both programs, and the four GPIOs as before. At 25 MHz the log has the number of wrong words, and that is the result.

**Negative controls:** one bit changed on its way, in each transfer, has to give as many wrong words, and another CRC. With the clock wire released nothing arrives.

**A rate that fails** is sent once more with data that change only once in 8 or 32 bits. If that fails too, the clock is not seen, and if it does not, the data come too late. This tells more about the error and does not change the result.

**Who drives the wires.** T13 loads its program, connects the four wires to pins of the chip that are only inputs, and reads that back from the card. Only then the PIO takes them. In the end, also after an error, the PIO is stopped and its state machine is freed, the GPIOs get
back their function, direction and pull, and they are read again and logged. If another process has `/dev/pio0` open, or a state machine is taken, T13 does not run, and that is a fail.

For another program or another chip: one more class in [`pi/t13_outside_clock.py`](pi/t13_outside_clock.py), in `PROGRAMS`.

#### Trials

A trial is not a run and does not count for one. Each is here, also if it fails.

| Trial | When | What | What it showed | Changed after it |
|---|---|---|---|---|
| 1 | 2 January 2027, 09:29:11 to 09:29:21 UTC | `pi/pio.py` alone: a state machine, no pin taken, no file written, no root. Nobody was there | 262,144 bits need 262,079 µs at 1 MHz and 10,616 at 25 MHz, where 262,144 and 10,486 are computed. So the clock of the PIO is 200 MHz, and the kernel fills the FIFO without a gap that can be seen in these times | nothing |
| 2 | 2 January 2027, 10:01:31 to 10:01:37 UTC | The same again, as the way in which `pi/pio.py` opens the PIO had changed | The same times, within 5 µs | nothing |
| 3 | 10:14:54 to 10:17:31 UTC, with our bitstream: [`trial3.txt`](results/trial3.txt) | T0, T1, T2, T8a and T13, then release and Reset. 4 of 5 passed | **T8a passed.** 11 of 11 reads right, and all 22 recordings say what the counters did. Linux pulls a 1 low for 10.7 to 13.4 µs, and not for the 6 that it asks for. Four zeros were low for 200 to 356 µs, which the data sheet does not allow, and the chip took them: its limit is 384. In one read a bit was low for 6,940 µs: a reset for the chip, and Linux sent the order again. No order Convert T was lost. **T13 failed: not one word arrived**, at no rate and with both programs | T13, see below |
| 4 | 10:21:53 to 10:24:12 UTC, with our bitstream: [`trial4.txt`](results/trial4.txt) | T0, T1, T2 and T13, then release and Reset. 4 of 4 passed | **Not one of 230,880 words wrong:** SPI and I2S, 20 captures at each of the six rates, **at 25 MHz too**. The PIO had its pins, and the GPIOs came back as they were | nothing |


**What trial 3 showed in the scripts.** No limit of T8a and no rate of T13 has changed.

- **The PIO ran and had no pins.** `pi/pio.py` used the call that makes a pin a plain GPIO (50), and not the one that gives it to the PIO (51, function 7). The fake could not see it, as its PIO takes the pins by itself. Now T13 reads, before it sends anything, that the four GPIOs have the function of the PIO,
  the clock is low and the select is high. If not, T13 fails there. New planted fault: a PIO without pins.
- **The control "one bit changed" was noticed with every word wrong,** so it said nothing. Now only as many words may be wrong as bits were changed: one in each transfer, 4 for SPI and 1 for I2S.
- **The comparison of the GPIOs at the end had those of JTAG in it,** which OpenOCD changes while it runs. Now it is the four of the wires, and the end of the run compares all of them, as before. The fake changes those of JTAG too.
- **The kernel was late now and then,** up to 1.3 ms more in the longest transfer. The simulation had no such pause. Now it has, in one word of 20 and for up to 0.3 ms, at 20 and 25 MHz: no bit is lost.
- **After the Reset `look.py` said that somebody was there.** It was a service that the site starts on each Pi, for demo boards that this one does not have. Trial 4 waited until that was clear. `look.py` now knows it, by its system service and not by its command line, which a visitor could copy.

#### Checked without the board

At 30 and at 60 MHz, if nothing else is said:

- **The recorder and the prediction** ([`sim/onewire`](sim/onewire/protocol.py), the C++ model). 144 good orders at each clock, all carried out, with every edge of the wire in the recording. Each of the 80 bits made too long, one after the other: the recording names the bit. Orders near each
  limit, on both sides: the low of a 1, the low of a 0 and the one of the reset, in Convert T and in the read. In all of them the counters are what the edges predict. With the recorder and without it the thermometer pulls the wire at the same clocks.
  A chip that misses a good order, and a full memory, excuse nothing. One good order on the RTL at 60 MHz.
- **T13** ([`sim/pio`](sim/pio/protocol.py)), with the words and the configuration that the PIO gets, run clock by clock at 200 MHz. At 60 MHz both programs receive every word at all six rates, with the chip 100 ppm slow, and with it 100 ppm fast and each rising edge 1 ns late. Once each on the RTL.
  At 25 MHz they still do with the rising edges up to 3 ns early or late, and lose words at 4 ns late, and with halves of 15 ns. A chip that still drives a wire is noticed before the PIO takes it. At 30 MHz the chip has to hear up to 10 MHz, and does.
- **`pi/dry.py`**: the 15 tests on the fake Pi, and 55 planted faults, each noticed. For T8a, among others: an order that the chip misses, one that Linux spoils (that one passes, and is in the log as lost), a full memory, no recording, one reset more, no answer. For T13: the PIO open or taken by
  another process, a wire that the chip drives, a wrong bit, a clock that is not needed, an error of the kernel in the middle, and a GPIO that does not come back. After an error and after a Ctrl-C the Pi is as before.
- **Found by these checks and corrected before any run:** the recorder counted the first reset as a bit, or not, as `TIME` happened to be, and then kept one low less. And an interrupt between the opening of the PIO and the note that it has to be closed left it open.

**Not checked before the run:** an order Convert T that Linux really spoils, as there was none in trial 3; the shape of the edges of the PIO on these wires; T3 to T7 and T8b with the programs as they are now.

### Result: run 8

**15 of 15, so the run has passed, and 2 of the 11 reads of the thermometer in T8a are excused:** Linux got the temperature from before, and the recording shows in each of the two a bit of Convert T that Linux held too long.
Once, 2 January 2027, 10:33:32 to 10:45:14 UTC, the card of runs 6 and 7, the scripts of public commit `f0e2a26`. Log: [`run8.txt`](results/run8.txt), and the flash before and after: [`run8-dumps.txt`](results/run8-dumps.txt), both times `884fafb1…3c3e`.
Every negative control was noticed, the guard had released the flash at the end, and the Pi was as before. It is the first run at 60 MHz in which all tests passed. **Runs 6 and 7 stay failed.**

| Test | Result |
|---|---|
| T0, T1 | 59,997,622 Hz over 10 s of the Pi, TCK 299 to 303 kHz. 12 of 12 stages, and `CAP` was measured with 38 edges |
| T2 to T5 | passed, UART up to 921,600 baud |
| T6, T7 | 100 of 100 reads of each driver, and 20 of 20 of the DHT11 |
| **T8a** | passed: 10 of 10 swaps, 106 reads of the memory and 215 of the temperature right. Thermometer: 9 reads right, 2 excused, 0 missed, 0 wrong. **22 of 22 recordings agree with the counters** |
| T8b | 20 of 20 replacements, not one byte of 12,996 lost or wrong |
| **T13** | passed: **not one of 230,880 words wrong**, SPI and I2S, at each rate up to 20 MHz, **and at 25, which was only measured** |
| T9 to T12 | passed, the flash read at up to 30 MHz |

**The two lost orders.** Both are in the log with all their edges:

| Read | Bit of Convert T | Linux held it low | The data sheet allows | For our program a reset begins at |
|---|---|---|---|---|
| 3 | 43, a 0 | 715.9 µs | 120 | 384 |
| 5 | 76, a 0 | 407.9 µs | 120 | 384 |

In both the chip counted the second reset and no Convert T, as the edges say, and Linux saw a presence and a right CRC. In the nine others the order was whole on the wire and the chip carried it out. In trial 3, with the same scripts of T8a, none was lost.

**What this says about runs 6 and 7:** the loss that they saw has here a cause that was measured. That theirs had the same one is likely, and it is not proved: run 6 had no recording, and that of run 7 was too coarse.

**What it does not say:**

- The recorder is in the chip under test. A fault of its clock or of its input pin would be in the recording too.
- Nine whole orders, and eleven in trial 3, are few. That the chip never misses a good one rests on the simulation.
- A real DS18B20 may lose an order with a shorter low than our program does.
- In T13 the chip only listens. It does not answer the clock from outside. They are captures of up to 896 words, one direction, on one board at room temperature. 25 MHz worked in 40 captures of the run and 40 of trial 4, with 2.5 ns of margin by our count. It is no promise.

### Checked without the board

All of it with the scripts and the RTL of this commit, at 30 and at 60 MHz:

- `sim/run.py`, `top.sv` behind a TAP: the 13 tests pass at both clocks.
- **With a real OpenOCD 0.12** on that simulation, at both clocks: `test_openocd`, now also with the four scans in one line of Tcl, and `test_cli`.
- `pi/dry.py`: T0 to T12 on the fake Pi, and 42 planted faults, 47 after run 6, each noticed. New: somebody who loads another design after T1. Nothing is written into it, and the run fails. And
  a JTAG too slow for `CAP`: T1 is not measured, the others run, and the run is not a pass.
- The flash, in every way out: an error, each of the signals, the time limit and a dead OpenOCD at about ten moments of each of T9 to T12. The chip has
  released it at the end, or the log says `NO RESET`. Two new faults: a guard that does not let go fails the end, and a card that a killed run has left with the
  flash in hand fails T0, which loads nothing. `acorn.py release` ends with 0 only if the guard is off, also in `test_cli` with OpenOCD 0.12.
- `look.py --acorn` on four of these Pis on 2 January 2027, only reading: what the site itself runs there (two services of root, and the tmux with the help that the first
  login starts) is nobody. In a container, and with lists in [`../arty/pi/test_host.py`](../arty/pi/test_host.py): beside them a person at a terminal, a shell in that tmux and a
  program that reads the flash are seen. Before, `look.py` took the site for a visitor.
- An error and a Ctrl-C after every fifth change of the Pi: it is left as before.
- **New for run 7.** T8a tells the two causes apart: with one good order that the chip does not carry out it fails, and says that the chip missed it; with one order that Linux spoils it passes, and says that
  it was lost. It fails too if the recording was blind in that order, if there is none, if it shows every order spoiled, or if the chip counts an order and keeps the old temperature.
  `sim/onewire/recorder.py` (gone since run 8): of 2,000 drawn orders, with breaks of the recorder of up to 1 ms, no good one is taken for a spoiled one and no spoiled one for a good one. Without
  the blind moments some are. [`pi/linux_check.py`](pi/linux_check.py), in a container: the recorder in its own process, against a loop that plays 16 orders. It
  found that a 0 of 59.9 µs counted as spoiled, hence the 55 above.
- **`run.py` knows the window of the site by itself,** with the rule of `look.py`: a window of tmux in `who` is nobody if no session is attached. With one attached, a tmux that does not answer, or a person at a
  terminal, it does not start. So run 7 has no `--ignore-who`.
- `sim/at30`: the programs of T7 with models of the drivers pass, and programs built for the other clock fail.
- [`../arty/pi/test_ocd.py`](../arty/pi/test_ocd.py): an OpenOCD of somebody else on our port gets one harmless question and lives, with the class of the Acorn too.
- [`../arty/sim/test_usb.py`](../arty/sim/test_usb.py): the table of `CAP` above.
- The self-test on the model and with MicroPython (24,798 calls), and its stages `host` and `efpga` on the RTL.
- `proof/guard.py`: the eight rules of then, and the spoiled copies rejected.

**Not checked before the run** (the result is above): the chip at 60 MHz on any board; the time that OpenOCD needs between the scans of one line, and with it whether `CAP` can be measured;
the way back of the flash at 30 MHz.

## Run 9, planned: the chip 1.3 answers a clock from outside

**Written on 2 January 2027, before the run and after the trials at its end.** The sources of this bitstream and the scripts of this run are of the chip 1.3 and come into this repository with it; until then only this plan is here.

**What it has to show:** a clock that is not ours moves the chip, and the chip answers in time. In run 8 (T13) the chip only listened. It is a demonstration of what is new in 1.3, and no repetition of run 8.

| | |
|---|---|
| Bitstream | `quartet-acorn-vivado-rings-d20-base.bit`, 9,730,774 bytes, 60 MHz, chip ID `5113` |
| SHA-256 | `320865b95792125b209f3bf320f4c1235368d3269a03e3e8cc1e21c55b17423e` |
| Tests | T0, T1, T2, T14, T15, in this order. If one of the first three fails nothing else runs |
| Flash of the card | This design has no way to it: none of its five balls and no `STARTUPE2` in the netlist, before and after the route. It is still dumped before and after, by the tool of the site |

**Pass:** 5 of 5, each negative control noticed, the end as planned, and the flash the same before and after. T0 to T2 have the conditions of before: in T0 the ID has to be the one of 1.3, and in T1 12 of 12 stages.

### The wires

The Pi is the controller, with the PIO of the RP1 at 200 MHz, and the chip is the device. Cluster 0 has two programs of `examples/external_clock_ring`, each on its ring: thread 2 sends a frame of 64 words from its first word in each transfer, and thread 0 listens. The eFPGA of thread 2 is not the one of the library: see the trials.

| Wire | GPIO | Pin of the chip | | Driven by |
|---|---|---|---|---|
| H5 | 4 | `ui3` | clock | the PIO |
| J5 | 3, with the pull-up of 1.8 kΩ | `ui5` | select | the PIO |
| J2 | 14 | `ui4` | MOSI | the PIO |
| K2 | 15 | `uio0` | MISO | **the chip, while the select is low** |

GPIO15 is an input before the chip gets K2, and the PIO never makes it an output. The test reads the card and the GPIOs back before it sends anything. At the end, also after an error, the PIO is stopped and freed, the four GPIOs get back what they had, and that is read again.
If another process has the PIO, the test does not run, and that is a fail.

The listener also takes what the chip itself sends. So there are three comparisons, and an error says where it is: the chip got a wrong bit, sent a wrong one, or the Pi got a wrong one.

### The count of the time

From an edge of the clock at the pad of the Pi until the data of the chip are at the same pad:

| Part | ns | |
|---|---|---|
| In the FPGA, ball to ball, H5 to K2 | 18.4 | after the route, slow corner |
| The two wires | 2 | a guess |
| The pads of the Pi, out and in | 5 to 8 | a guess |
| Together | 26 to 29 | the count before any trial |
| **Measured in trials 6, 7 and 11** | **more than 30, 35 at most** | the sweep of T14. So the guesses were 1 to 9 too low. **Taken as 35** |

The PIO sees its input two clocks late, 10 ns. That is already taken off in the next table, and in the 35 as well: if it is another number, both move together.

| Rate | The chip answers | The sample gets the level of | The answer may need | To spare of it | |
|---|---|---|---|---|---|
| 5 MHz | the falling edge | 70 ns after the rising edge | 170 ns | 135 | **has to pass** |
| 10 MHz | the falling edge | 30 ns after it | 80 ns | 45 | **has to pass** |
| 14.3 MHz | the falling edge | 15 ns after it | 50 ns | 15 | **has to pass.** At 15 MHz the halves could not be equal |
| 20 MHz | the rising edge before (`EARLY`) | the rising edge itself | 50 ns | 15 | **has to pass** |
| 25 MHz | the rising edge before (`EARLY`) | the rising edge itself | 40 ns | **5 or more** | **has to pass** |

- With the answer at the falling edge 20 MHz would have 30 ns and 25 MHz 20: both are too short. So `EARLY`, as the library does above 14.7 MHz.
- With `EARLY` the answer to one edge must not come before that edge is sampled. It comes 6.5 ns after it or later.
- **25 MHz is the limit of this pair, and not far from it:** 5 ns to spare, on one card at room temperature. It has to pass all the same.

### T14: both directions, modes 0 and 3, five rates

For each of the ten: 20 captures, seed 14001. A capture is a new random frame in the chip, one transfer that nobody looks at, and four transfers of 4 to 252 bytes of random data. Two of them are longer than the FIFO of the PIO.

**Pass:** in each of the ten not one byte wrong or missing in any of the three comparisons, with the length of each transfer.

**Measured, no condition:** how late the answer is. At 7.1 MHz the sample goes from 0 to 55 ns after the falling edge, in steps of 5, and the first one without an error is the time of the count above, with the real pads and wires. The output is enabled during the whole
transfer, so this is the way of the data. The slowest way that Vivado gives ends at the enable of the pad, which here only moves with the select.

**Planted errors,** each has to be noticed:

| Error | What has to be seen |
|---|---|
| One bit changed on its way to the chip, in each of four transfers | 4 bytes wrong at the chip, none at the Pi |
| One bit of the frame changed in the chip | as many bytes wrong at the Pi as times that word was sent, the same number in what the chip sent, none at the chip |
| The sample at the falling edge itself, 0 ns | wrong bytes at the Pi |
| The clock wire released | more than half of all bytes wrong, in both directions |

### T15: the same while the chip does two other things

At 25 MHz, modes 0 and 3, seed 15001. Cluster 1 has a UART of 9600 baud. Thread 1 of cluster 0, which is in another group than the SPI, has a program that counts, and it is replaced by another one. For each mode 10 replacements. In each:

1. 128 random bytes go to the UART, which are 133 ms on its line: 96 before the replacement and 32 during it, as the chip holds 64 that wait.
2. The thread is replaced over JTAG, in about 16 commands. Before every second one the Pi makes one SPI transfer of 32 bytes. So there are transfers while the thread is stopped, half written and started again.
3. The UART has to be still sending after the last transfer.

**Pass:** not one byte of the SPI wrong in any of the three comparisons, not one of the UART wrong, lost or with a framing error, the UART still sending each time, and after each replacement the new program runs.

**Planted errors:** one bit of one UART byte changed on its way has to give one wrong byte. And the same replacement onto thread 2, the one that answers, has to give wrong bytes at the Pi and none at the chip.

**What it does not show:** the UART gets back what it sends inside the chip, as the SPI needs all four wires. And no transfer runs in the same microseconds as a write of JTAG, as they come in turn.

### Rules and commands

[The rules of the run at 60 MHz](#rules-of-this-run), with these changes:

- **No Reset at the end.** Rule 7 had one, which cuts the power of the whole Pi. It is not needed: `openFPGALoader --reset` makes the FPGA load the image of its own flash again and writes nothing, and a rescan brings the card back to the PCIe bus. The site measured this
  on a CLE-215+ with a Pi 5 ([its page](https://docs.fpgas.online/en/latest/boards/acorn/checks/jtag-and-the-pcie-endpoint.html)). We have not tried it yet.
- **If the card does not come back,** the second dump is missing and the flash counts as not compared. Only then is a Reset the last way out, and only `fpga/arty/pi/board.py` may press it: if nobody is there, if the name that the Pi says and the one on the page of the button are
  the same within a minute, and once.
- **The run has a number,** `run9`. `run.py` refuses one that is in `results/numbers.txt` or that was started on this Pi before, so nothing starts twice by accident.
- The look and every command go through `board.py` too, which runs nothing on a Pi with another name.

`sudo` only for what is written here:

```sh
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-before.bin && sha256sum quartet-before.bin
sha256sum quartet-acorn-vivado-rings-d20-base.bit
cd quartet-acorn
python3 fpga/arty/pi/look.py --acorn --since "DATE TIME"        # in UTC. Only if it ends with "nobody is here":
sudo setsid python3 fpga/acorn/pi/run.py --number run9 --bit ../quartet-acorn-vivado-rings-d20-base.bit --out ../quartet-log T0 T1 T2 T14 T15 \
   > ../quartet-run.out 2>&1 < /dev/null &
# wait for the line "summary", copy the log, then
python3 fpga/arty/pi/look.py --acorn --since "TIME OF THE LOAD"
# only if nobody is there:
PYTHONPATH=sw python3 fpga/acorn/acorn.py release               # and only if it ends with 0, the image of the card again:
openFPGALoader --cable libgpiod --device "/dev/$(gpiodetect | sed -n 's/ \[pinctrl-rp1\].*//p' | head -1)" --pins 10:9:11:8 --reset
for p in 8 9 10 11; do sudo pinctrl set $p ip pd; done
sleep 1; echo 1 | sudo tee /sys/bus/pci/rescan
cd ..
python3 quartet-acorn/fpga/acorn/pi/card_id.py && sudo fpgas-acorn-flash dump quartet-after.bin && sha256sum quartet-after.bin
# copy the dumps' SHA-256, then our files by their names:
sudo rm -r quartet-log
rm -rf quartet-acorn quartet-acorn.tar.gz quartet-acorn-vivado-rings-d20-base.bit quartet-run.out quartet-before.bin quartet-after.bin quartet-used-run9
```

About 3 minutes for the tests, as trial 6 took, and some 5 more with the two dumps, which is an estimate.

### Trials before it

None counts as a run. All on 2 January 2027, on the card of run 8, with nobody there. Their logs come with the chip 1.3 too.

**A mistake of ours:** on 2 January we reset another board of the site twice, without having looked if somebody was there, and since then the script compares the names.

| Trial | UTC | What | What it showed | Changed after it |
|---|---|---|---|---|
| 5 | 12:43 to 12:44 | The PIO alone in both directions, no pin taken, no root | The kernel moves words both ways at once, 1 to 56 of them, in about 65 to 330 µs. One instruction put in by the kernel, as for the select, takes 2 to 2.5 ms. A second program of another length failed | The old program is removed with its own length. T15 makes fewer and longer transfers, as 16 of 7 ms did not fit in the time of the UART |
| 6 | 12:45 to 12:48 | T0, T1, T2, T14, T15 | T0 to T2 passed, 12 of 12 stages. **Mode 0 right at all five rates, and mode 3 wrong at all five.** The word that moves the select also took the clock low for 5 ns, which in mode 3 is one clock too many. An error of our PIO program | The word keeps the clock of the mode. The simulation did not know that an instruction put in moves the clock: now it does, and fails with the old word |
| 7 | 12:50 to 12:51 | T14 and T15 again | T15 passed. T14: 9 of 10, and **26 wrong bytes in mode 3 at 25 MHz, sent wrong by the chip** | nothing yet |
| 8, 9 | 12:51 to 12:55 | T14 in parts, only to find that | In both modes, about 1 transfer of 100 at 25 MHz. In all 34 that were kept whole, some 20 bits are 0 and then the frame begins again, and what the chip received is right | nothing |
| 10 | 12:56 to 12:58 | The same, with a second line unit that counts the rises of the select | **Each of the 55 wrong transfers has a rise of the select that is not ours, and no right one has any.** See below | The eFPGA that answers |
| 11 | 13:00 | T14 and T15 with it, and 1,600 more transfers at 25 MHz | **Both passed. In the 1,600: 25 such rises seen by the chip, and not one of 131,252 bytes wrong** | nothing |
| 12 | 13:02 | T14 and T15 once more, with the same scripts. **Not intended:** our script was started a second time by mistake. It had looked before, and nobody was there | Both passed | nothing |

**The select of this card has noise.** It rises for less than one clock in the middle of a transfer. Wrong transfers of trial 10, of 800 (the first line, of 1,200):

| | Wrong |
|---|---|
| 25 MHz, mode 0, halves of 20 and 20 ns | 8 |
| The same, mode 3 | 20 |
| 25 MHz, clock high for 25 ns and low for 15, or 15 and 25 | 0 and 0 |
| 20 MHz | 1 |
| 14.3 MHz | 0 |

So it needs the falling edge of the clock and the change of MISO at the same moment. Weaker pads for the select do not take it away (5 of 800), and stronger ones make it much worse (187 of 600). It is on the card, the wires or the Pi; where, we did not measure.

**What the chip did was right by its specification:** a select that is high when the clock of the chip looks is the end of a transfer. The program of the library begins the frame again. On this card that is not what we want, so T14 and T15 have another eFPGA, `spi_stream_quiet.v`:
a rise of the select counts only when it has lasted for two clocks. It is one flip-flop more, the end of a transfer is seen 16.7 ns later, and the start as before. We did not make the clock uneven, which would also have hidden it. The log of each rate says how many such rises the chip saw. That is no condition.

### Result: run 9

**5 of 5, each planted error noticed, the end as planned and the flash the same: the run has passed.** A clock that is not ours moves the chip, and the chip answers it in time, at each of the five rates up to 25 MHz and in both modes.
Once, 2 January 2027, 13:30:48 to 13:33:10 UTC, the card of runs 6 to 8, with nobody there. The plan as published in commit `a0eb84e`. The scripts are commit `c26f5ff` of the branch of chip 1.3, which is not public yet. Log: [`run9.txt`](results/run9.txt), and the
flash before and after: [`run9-dumps.txt`](results/run9-dumps.txt), both times `884fafb1…3c3e`.

| Test | Result |
|---|---|
| T0 | passed: ID `5113`, 60,002,534 Hz over 10 s of the Pi, TCK about 300 kHz. The load took 93 s |
| T1 | passed: 12 of 12 stages, `CAP` measured with 38 edges |
| T2 | passed: the four wires, in both directions, as open drain and released |
| **T14** | passed: **0 of 65,344 bytes wrong in each of the three comparisons**, at the chip, at the Pi and as the chip sent them |
| **T15** | passed: **0 of 5,280 bytes of the SPI wrong in each of the three, and 0 of 2,560 of the UART**, while a thread was replaced 20 times. The new program ran 20 of 20 times |

T14 by rate, 20 captures in each mode. The length of each transfer counts as one byte:

| | 5 MHz | 10 MHz | 14.3 MHz | 20 MHz | 25 MHz |
|---|---|---|---|---|---|
| Bytes wrong, mode 0 | 0 of 6,536 | 0 of 6,600 | 0 of 6,544 | 0 of 6,644 | 0 of 6,464 |
| Bytes wrong, mode 3 | 0 of 6,480 | 0 of 6,532 | 0 of 6,472 | 0 of 6,476 | 0 of 6,596 |
| Rises of the select that are not ours, mode 0 and 3 | 0, 0 | 0, 0 | 0, 0 | 0, 0 | 2, 2 |

- **The answer is at the Pi more than 30 and at most 35 ns after the edge**, as in the trials. With the sample at 30 ns 1,233 bytes were wrong, and from 35 to 55 ns none.
- **Planted errors of T14:** the sample at the edge itself, 1,272 bytes wrong. One bit changed in each of 4 transfers, 4 bytes wrong at the chip and 0 at the Pi. One bit of the frame, 6 wrong of 6 expected. The clock released, 320 and 316 of 320 wrong.
- **Planted errors of T15:** one byte of the UART changed, 1 wrong. The thread that answers replaced, 124 of 264 bytes wrong at the Pi and 0 at the chip.
- **The noise of the select was there in this run too:** 4 rises in T14 and 2 in T15, all at 25 MHz. With `spi_stream_quiet.v` none of them did anything. With the eFPGA of the library we would expect wrong transfers, from trial 10. This run does not test that.
- **The card came back without a Reset:** two seconds after the release it was on the bus again with the image of its flash.

**What was left on the Pi:** the folder `quartet-acorn` with four cache files of Python (`.pyc`). Root wrote them, as a program that `run.py` starts did not have the switch against them, and our `rm` was not root. The plan had no command for it, so they stay until this is published. After this is published, once,
if nobody is there and the folder has nothing but those four files:

```sh
sudo rm -r quartet-acorn
```

Done at 13:36:46 UTC, after the result was public. Nothing of ours is left there.

**What it does not say:**

- **How much is to spare at 25 MHz.** The budget is 40 ns and the answer needs 35 at most, so 5 or more by our count. The steps of the sweep are 5 ns, and it was measured at 7.1 MHz, not at 25.
- One card, one Pi, at room temperature, for about two minutes. T14 and T15 together compared 18,340 bytes at 25 MHz in each direction. That is no error rate, and no promise for another card or a warm one.
- Where the noise of the select comes from: the card, the wires or the Pi.
- Whether the chip answers a controller that is not a Pi. The five rates are those that the PIO can make with equal halves, and 15 MHz is not one of them.
- No transfer ran in the same microseconds as a write of JTAG, and the UART got back inside the chip what it sent, as the plan says.
