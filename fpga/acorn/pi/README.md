# The tests of PLAN.md, on the Pi

`run.py` runs T0 to T8b and T13 of [`../PLAN.md`](../PLAN.md), with their negative controls, and writes `run.jsonl` and
`run.txt`. It needs Python 3.11 and the standard library. What it gave on the boards is in
[`../results/`](../results).

## Start

```sh
.venv/bin/python -B fpga/acorn/pi/pack.py quartet-acorn.tar.gz      # here, with sw/requirements.txt
tar -xzf quartet-acorn.tar.gz && cd quartet-acorn                   # on the Pi
sudo python3 fpga/acorn/pi/run.py --bit ../quartet-acorn-d40-s3.bit
```

Keep the folder `quartet-log/`. Before any change, `run.py` stops if a tool is missing, if `ttyAMA0` is taken, or if
somebody else seems to be on the board. T0, T1 and T2 run first; later ones can be run alone (`run.py --bit FILE T4`).
Afterwards: `PYTHONPATH=sw python3 fpga/acorn/acorn.py release`, and if it ends with 0, Reset on the board page. **Not before:** a Reset or a load
while the chip has the flash of the card would cut an order off in the middle.

`python3 fpga/acorn/pi/pio.py` alone is a trial of the PIO of the Pi without a pin: how fast the kernel feeds it. T13 needs a Pi 5 with `/dev/pio0`.

The pack brings `words.json`, the eFPGA words: the Pi has no Yosys and no python-sat.

The tests take the clock from the card. Which bitstreams they know, with the SHA-256 and the clock of each, is in
[`bitstreams.py`](bitstreams.py): T0 loads no other, and none that is held there.

T9 to T12 use the flash of the card and run only if they are named, with the bitstream that has a way to it and with
what another tool has read from it. The commands are in [`../PLAN.md`](../PLAN.md), "The run".

## Time

Guesses, from the waits in the scripts and an assumed JTAG speed. T0 2 min, T1 1, T2 10 s, T3 30 s, T4 2.5 min,
T5 20 s, T6 1.5 min, T7 2.5 min, T8a 1 min, T8b 1 min, T13 1 min: about 14 minutes. Each test has its own limit (`LIMIT`).

One difference with the plan: `openFPGALoader --device` names the GPIO chip, instead of a link to `gpiochip0`.

## Without a board

| Command | Shows |
|---|---|
| `.venv/bin/python -B fpga/acorn/pi/dry.py` | all tests pass on a fake Pi, and each fault of `fake.FAULTS` fails its test |
| `... dry.py --mhz 60` | the same with the bitstream of 60 MHz ([`../60MHZ.md`](../60MHZ.md)). Without it, 30 |
| `... dry.py --only faults --tests T9 T10` | the same for some tests |
| `HZ=60000000 .venv/bin/python -B fpga/acorn/sim/run.py` | the simulations of `top.sv` at 60 MHz. Without `HZ`, 30 |
| `python3 fpga/acorn/proof/guard.py` | the guard of the flash lets only reads through |
| `python3 fpga/acorn/proof/built.py NETLIST` | the same for the guard inside the netlist of a bitstream, of Yosys or of Vivado |
| `python3 fpga/acorn/proof/built.py --copies FOLDER` | the spoiled guards are still rejected after the synthesis of Vivado. First [`vivado_copies.tcl`](../proof/vivado_copies.tcl) |
| `... dry.py --sweep 1` | after an error or a Ctrl-C at every change, the Pi is as before |
| `python3 fpga/acorn/pi/linux_check.py` (Linux) | the parts of `rpi.py` that need no hardware |
| `OPENOCD=1 .venv/bin/python -B fpga/acorn/sim/run.py test_cli` | `acorn.py id` and `selftest host`, `acorn.link()` and 1,024 words, with a real OpenOCD on the simulation of `top.sv` |
| `.venv/bin/python -B verif/bench/run.py fpga/acorn/sim/at30` | the programs of T7 built for 30 MHz work with models of the drivers; with `BUILT_HZ=60000000` they fail. With `HZ=60000000` the chip is the one of 60 MHz, and `BUILT_HZ=30000000` fails |
| `HZ=60000000 .venv/bin/python -B verif/bench/run.py fpga/acorn/sim/onewire` | the thermometer carries out every good Convert T of Linux, what each length of an interrupt does to one, and that the recorder of T8a tells them apart and changes nothing. Some minutes; `COCOTB_TEST_FILTER=turn=0` and so on for a part |
| `HZ=60000000 .venv/bin/python -B verif/bench/run.py fpga/acorn/sim/pio -j 4` | T13: the chip listens to the clock of the PIO, clock by clock, at each of its rates, and a clock that is too fast is noticed |

The fake runs no program of the chip. Its times, its TCK (600 kHz) and its pull resistors are assumptions.

## Only the board can tell

TCK from OpenOCD on a Pi 5, and with it the time of T1 and the rate of T8b. The whole self-test at 30 MHz (here only
`host` went through OpenOCD). All of `rpi.py` that needs hardware: the counters of the serial port, I2C, MTD, `/dev/lirc`.
