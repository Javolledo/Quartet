# The chip on the Acorn at 60 MHz, with Vivado

The whole chip, two clusters, closes at **60 MHz** on the xc7a200tfbg484-3 with Vivado 2025.2 and its default strategy. The
open tools reach 44.58 MHz. The flash guard is proved on Vivado's netlist. **This bitstream has not been loaded anywhere, and must not
be before another model has read that proof:** T0 refuses it until then (`held` in [`pi/bitstreams.py`](pi/bitstreams.py)).

## The bitstream

| | |
|---|---|
| Sources | commit 1f790a8 |
| Tool | Vivado v2025.2 (64-bit), build 6299465 of 14 November 2025, speed file `-3 PRODUCTION 1.23 2018-06-13` |
| Command | `vivado -mode batch -source fpga/acorn/vivado.tcl` (clk_div 20, strategy base). About 10 minutes on a busy computer |
| File | `fpga/build/vivado/d20-base/quartet-acorn-vivado-d20-base.bit`, 9,730,768 bytes. Only on the PC that built it: the folder is not in the repository |
| SHA-256 | `1ea74a464bb140de956c2439738b19a2d9aa977fe1dfd095dd87a468c575d76f` |
| SHA-256 of its netlist, `.netlist.v` beside it | `92e09ae3fb8c01a9b80cc6a86d3d6f7472b71538674277e01ad079e6af93f61d` |
| The same netlist without its line 6, a comment with the name of the computer | `90fcd50956febdc86c0c2da94659be5e9ed5412af5bedffc0b56392918175b3c` |

Both files carry the date, so another build has other hashes. Then the new one goes into `pi/bitstreams.py`, and the proof is run again.

## Result, after the route

| Clock | Limit | Worst set-up slack | Worst hold slack | Pulse width |
|---|---|---|---|---|
| `clk_chip`, the chip and all around it | 16.667 ns | 2.738 ns | 0.105 ns | 7.563 ns |
| `clk_chip`, release of the resets | 16.667 ns | 5.884 ns | 0.358 ns | |
| `clk_chip` to `flash_sck`: CS and MOSI | 33.333 ns | 7.248 ns | 7.962 ns | |
| `flash_sck` to `clk_chip`: MISO, two clocks | 33.333 ns | 8.515 ns | 4.482 ns | |
| `pi_wire` to `clk_chip`: the four wires in | max 12, min -5 | 9.813 ns | 3.944 ns | |
| `clk_chip` to `pi_wire`: wires out, LEDs | max 16.667 and 33.333 | 9.869 ns | no limit | |
| JTAG and EOS into their synchronisers | max 16.667 | 14.601 ns | no limit | |
| TDO, release of CCLK | max 16.667 | 13.790 ns | no limit | |
| `clk200` and the feedback of the MMCM | 5 ns | no path | no path | 1.100 and 3.751 ns |

| Resource | Used |
|---|---|
| LUTs | 8,210 (6.14 %) |
| Flip-flops | 6,395 (2.39 %) |
| Block RAM tiles | 2 (0.55 %) |
| DSP, latches | 0 |

- No path without a constraint: the 12 lists of `check_timing` are empty, and so are the table of unconstrained paths and the list
  of ignored exceptions.
- With 2.738 ns left this placement would allow about 72 MHz inside the chip. That is an estimate: nothing was built for it.
- The worst paths have 21 or 22 levels, and 68 to 70 % of the delay is routing: from a counter of a line unit, through the eFPGA, to
  the pin matrix or back to the line unit.

## Where the delays of the flash come from

All are in [`timing.xdc`](timing.xdc).

| Delay | Value | Source |
|---|---|---|
| CCLK through STARTUPE2 | 0.50 to 6.00 ns | AMD DS181 v1.27.1, table 66, `TUSRCCLKO`, grade -3 |
| Flash, S25FL256S at 2.7 to 3.6 V | clock to data 8.0 ns, data kept 0 (the data sheet gives 2), set-up 1.5, hold 2, CS 3 before and 3 after, CS high 10 after a read | Infineon 001-98283 Rev. *T, table 13 |
| Traces of the card | 0 to 1.2 ns each way | **Not found:** no public drawing gives their length. So a worse one: twice the diagonal of an M.2 2280 card, 166 mm, at 7 ps/mm |

## What the reports of Vivado say

| Report | Finding | Why it stays |
|---|---|---|
| `report_cdc` | one crossing, TCK, right | **It sees no other**, as the other sources have no clock. So `vivado.tcl` follows every asynchronous source through the routed netlist: 99 ends, all declared, and 28 synchronisers with both flip-flops in one slice |
| (the same) | the wires pass the wire matrix before the first flip-flop | the matrix only changes when the host writes it. A glitch of its logic is like one on the wire |
| (the same) | bits 17 to 24 of the status word have no synchroniser | a diagnostic read. A wire that moves at that moment reads as either level |
| `report_drc` | REQP-1840, on the block RAMs | **Real.** The registers of their addresses have an asynchronous reset, so a reset of the chip in the middle of an access can spoil a word. It is so with the open tools too. **After a reset the programs and their data are loaded again** ([`PLAN.md`](PLAN.md), "Rules for every run"). Every test does |
| `report_drc` | CFGBVS and CONFIG_VOLTAGE not set | the voltage of configuration bank 0 of this card is not in our sources |
| `report_methodology` | TIMING-11, 8: `-datapath_only` from our clock to the wires | the Pi has no relation to our clock. Vivado compares them only because both are declared with 16.667 ns |
| `report_methodology` | TIMING-18, 3: flash pins without a delay to `pi_wire` | no path joins the wires and the flash pins |
| `report_methodology` | XDCH-2, 14: same delay for max and min | 0 on purpose: the wires have no timing of their own |
| `report_methodology` | SYNTH-6, 4: no output register in the block RAM | the RTL is frozen, and the paths close |

Not compared with the open build: what the unused balls do. Vivado gives them a pull-down.

## The guard

`flash_guard` is the only barrier between a program and a flash that is not ours. [`proof/guard.py`](proof/guard.py) proves its source,
and [`proof/built.py`](proof/built.py) the guard as it is in the netlist that Vivado wrote after the route, in the same run as this `.bit`.

```sh
python fpga/acorn/proof/guard.py                                                                      # the source
python fpga/acorn/proof/built.py fpga/build/vivado/d20-base/quartet-acorn-vivado-d20-base.netlist.v   # the netlist of this .bit
python fpga/acorn/proof/guard.py --write fpga/build/copies                                            # the spoiled copies
vivado -mode batch -source fpga/acorn/proof/vivado_copies.tcl -tclargs fpga/build/copies
python fpga/acorn/proof/built.py --copies fpga/build/copies
```

The guard in the netlist: 27 flip-flops, 70 cells of logic and 8 inputs, from the pads back.

| What | Result |
|---|---|
| The eight rules, for any inputs, any number of clocks and a reset at any moment (Yosys, `pdr` of ABC) | 8 of 8 proved |
| The pads do in every clock what `flash_guard.sv` does, for any number of clocks | proved |
| The whole bench with all 256 first bytes, at 30 and at 60 MHz | 52,450 runs at each, no wrong order reaches the flash |
| That netlist with one LUT inverted, one at a time | the comparison rejects 69 of 69, and each rule at least one |
| The 15 spoiled sources of `guard.py`, each through the synthesis of Vivado | 15 of 15 rejected, each by the rule or the bench that rejects its source |
| The good source in the same way | 8 of 8 proved, and the bench passes at both clocks |

**What it does not cover:** how Vivado turns that netlist into the bits; the models of the primitives (those of Yosys);
a fault in the FPGA; the analogue shape of the signals; and JTAG, through which another tool can write the flash.

## What was changed for a second clock

The tests, the simulations and the fake Pi take the clock as a parameter. At 30 MHz the conditions are those of before.

| Where | Before | Now |
|---|---|---|
| T0 | 30 MHz, and the SHA-256 from PLAN.md | both from [`pi/bitstreams.py`](pi/bitstreams.py). An unknown or held file is not loaded |
| T1, negative control | told 60 MHz, which here is right | told twice the clock of the card |
| T1, stage `efpga` | `CAP`, 16 bits, comes round every 2.2 ms, and here every 1.1 | the second time is read before `CAP`, in one line of Tcl with the first one, and edges go on until a wrong `CAP` passes with 1/64 at most. The 0.24 ms of the simulation are for a TCK of 1.5 MHz; the boards gave 322 to 364 kHz, so there it is about 0.8 ms ([`PLAN.md`](PLAN.md#the-run-at-60-mhz)) |
| T9, T10 | five rates, `late = 1` | the rates of 1, 3.75, 7.5, 10, 15, 20 and 30 MHz that the clock gives, and the first `late` that samples at least 28 ns after the edge. At 60 MHz: `late = 2` at `DIV = 2`, 33.3 ns, and 1 at all others. The log says both |
| T11 | `DIV` 2 and 4, `late = 1` | the same `DIV`, 30 and 15 MHz here, and `late` as above |
| `pi/fake.py`, `pi/fakechip.py`, `pi/dry.py` | 30 MHz | `--mhz 30` or `60`. New planted faults: a held file, a bitstream with another clock, a flash that answers later. A reset spoils the memories |
| `sim/` | 30 MHz | `HZ=60000000` builds `top` with `CLK_DIV = 20`. New: the longest way back from the flash, with the routes and the traces. One clock earlier fails |
| `sim/at30` | the control is a program built for 60 MHz | the control is a program built for another clock than `HZ` |
| `proof/guard_tb.sv` | a clock of 30 MHz | 30 and 60 |

The times of `flash_guard.sv` are in clocks. Between two orders CS is high for 4, 67 ns here, and the flash asks for 10 after a read.

These follow the clock by themselves: the programs of T3 to T8b, built with `hz=rig.card.hz`; `pi/check_at_hz.py`; and `pin_meter`, which
counts in clocks. LED 0 beats at 0.9 Hz and not at 0.45. `CLK_DIV = 40` stays the default of `top.sv`, `clock_gen.sv` and
`build.sh`: `vivado.tcl` sets 20 from outside, so the open build is as it was.

## Checked at both clocks

| What | 30 MHz | 60 MHz |
|---|---|---|
| `proof/guard.py`: eight rules, 52,450 runs at each clock, 15 spoiled copies | passes | passes |
| `pi/dry.py --mhz`: T0 to T12 on the fake Pi, and 37 planted faults | passes, all noticed | passes, all noticed |
| `sim/run.py`: the 13 tests on `top.sv` | 13 pass | 13 pass |
| The `CAP` part of stage `efpga`, over JTAG, in the four line units | passes, window of 7,123 clocks of 65,536 with a TCK of 1.5 MHz | passes, window of 14,248 |
| `sim/at30`: the programs of T7 with models of the drivers | passes | passes |
| The same, with programs built for the other clock | fails, as it has to | fails, as it has to |

`proof/built.py` still passes on a netlist of Yosys too: eight rules, the comparison, and 60 of 60 spoiled copies. With the new order of the two reads
in `sw/demo_board/selftest.py`, its tests pass on the model and, for stage `efpga`, on the RTL, and `cover.py` notices every planted error.

`sim/run.py` now gives each test a simulation of its own. Before, all in one went wrong, also at 30 MHz with the old files: a test closes the guard
on purpose, and only a load opens it.

With a real OpenOCD 0.12 (`OPENOCD=1`, on another computer, which has Docker) the chip at 60 MHz passes `test_openocd`, also with the four scans in one
line of Tcl, and `test_cli`.

**Not checked:** the whole stage `efpga` through JTAG in simulation (it takes hours; it ran on the boards at 30 MHz), and anything on a board at 60 MHz.
