# The chip on the Acorn at 60 MHz, with Vivado

The whole chip, two clusters, closes at **60 MHz** on the xc7a200tfbg484-3 with Vivado 2025.2 and its default strategy. The
open tools reach 44.58 MHz. **This bitstream has not been loaded anywhere, and must not be yet: see "The guard".**

```sh
vivado -mode batch -source fpga/acorn/vivado.tcl                     # clk_div 20, strategy base
```

Built from commit fb9f398. About 8 minutes on a busy computer. The `.bit` carries the date, so another build has another hash:
`44b58b1055d035785d5086729761da2ba8526cbcbefd6438846beb33f143ec52`.

## Result, after the route

| Clock | Period | Worst set-up slack | Worst hold slack | Pulse width |
|---|---|---|---|---|
| `clk_chip`, the chip and all around it | 16.667 ns | 2.982 ns | 0.078 ns | 7.563 ns |
| `clk_chip`, release of the resets | 16.667 ns | 5.164 ns | 0.358 ns | |
| `clk_chip` to `flash_sck`: CS and MOSI | 33.333 ns | 8.238 ns | 8.972 ns | |
| `flash_sck` to `clk_chip`: MISO, two clocks | 33.333 ns | 10.413 ns | 4.472 ns | |
| `pi_wire` to `clk_chip`: the four wires in | max 12, min -5 | 9.748 ns | 3.777 ns | |
| `clk_chip` to `pi_wire`: wires out, LEDs | max 16.667 and 33.333 | 9.869 ns | no limit | |
| JTAG and EOS into their synchronisers | max 16.667 | 14.601 ns | no limit | |
| TDO, release of CCLK | max 16.667 | 13.790 ns | no limit | |
| `clk200` and the feedback of the MMCM | 5 ns | no path | no path | 1.100 and 3.751 ns |

- No path without a constraint: the 12 lists of `check_timing` are empty, and so is the table of unconstrained paths.
- With 2.982 ns left this placement would allow about 73 MHz inside the chip. That is an estimate: nothing was built for it.
- The worst paths have 20 to 22 levels, and 72 to 75 % of the delay is routing: from a counter of a line unit or a
  synchroniser of a `ui` pin, through the eFPGA, to the pin matrix or back to the line unit.
- Use: 8,210 LUTs (6.14 %), 6,395 flip-flops (2.39 %), 2 block RAM tiles (0.55 %), no DSP, no latch.

Guesses inside these numbers: the traces of the card (0.2 ns), and the least delay of STARTUPE2 (0.5 ns, from memory).

## What the reports of Vivado say

| Report | Finding | Why it stays |
|---|---|---|
| `report_cdc` | one crossing, TCK, right | **It sees no other**, as the other sources have no clock. So `vivado.tcl` follows every asynchronous source through the routed netlist: 99 ends, all declared, and 28 synchronisers with both flip-flops in one slice |
| (the same) | the wires pass the wire matrix before the first flip-flop | the matrix only changes when the host writes it. A glitch of its logic is like one on the wire |
| (the same) | bits 17 to 24 of the status word have no synchroniser | a diagnostic read. A wire that moves at that moment reads as either level |
| `report_drc` | REQP-1840, on the block RAMs | **Real.** The registers of their addresses have an asynchronous reset, so a reset of the chip in the middle of an access can spoil a word. `acorn.py` says "memories keep their content": on the FPGA nobody may count on it, with the open tools either. The board tests load again after each reset |
| `report_drc` | CFGBVS and CONFIG_VOLTAGE not set | the voltage of configuration bank 0 of this card is not in our sources |
| `report_methodology` | TIMING-11, 8: `-datapath_only` from our clock to the wires | the Pi has no relation to our clock. Vivado compares them only because both are declared with 16.667 ns |
| `report_methodology` | TIMING-18, 3: flash pins without a delay to `pi_wire` | no path joins the wires and the flash pins |
| `report_methodology` | XDCH-2, 14: same delay for max and min | 0 on purpose: the wires have no timing of their own |
| `report_methodology` | SYNTH-6, 4: no output register in the block RAM | the RTL is frozen, and the paths close |

Not compared with the open build: what the unused balls do. Vivado gives them a pull-down.

## What has to change before this bitstream can be tested

Nothing below is changed yet. The programs are right for 30 MHz, and most of them take the clock from `card.hz`, which
`acorn.py` computes from the divider that the bitstream itself reports.

### These give a wrong result at 60 MHz

| Where | What it assumes | At 60 MHz |
|---|---|---|
| `pi/t0_load.py`, `HZ` and two conditions | 30,000,000 Hz, and TIME at 30 MHz within 0.5 % | T0 fails. The expected clock has to belong to the bitstream |
| `pi/t0_load.py`, `planned_digests` | the SHA-256 is in PLAN.md | T0 loads nothing until the digest is there |
| `pi/t1_selftest.py`, negative control | told 60 MHz, `deadline` must fail | 60 MHz is now right, so the control is not noticed and T1 fails. Use 30,000,000 |
| `pi/card_flash.py`, `LATE = 1` | MISO is taken `DIV - 1` clocks after SCK falls, and a clock is 33 ns | at `DIV = 2` that is 16.7 ns, and the budget of PLAN.md is 25 ns. **`late = 2` at `DIV = 2`**: 33.3 ns, the same moment that run 5 found right. With `late = 1` the slack of MISO would be 10.4 - 16.7 = -6.3 ns. From `DIV = 3` on, `late = 1` is enough |
| `pi/t10_flash_blocks.py`, `late = 2` | is "one clock later than ours" | at `DIV = 2` it is ours, and there is no later one. The planted error, `late = 0`, stays |
| `pi/t11_flash_image.py`, `div` 2 and 4 | 15 and 7.5 MHz, with `LATE` | 30 and 15 MHz, and the first needs `late = 2` |
| `pi/t9_flash_id.py`, `DIVS` | 30 is 1 MHz, for the first order `05` | 30 is 2 MHz. 60, 16, 8, 6, 4 give the rates of PLAN.md; 3 and 2 add 20 and 30 MHz |
| `sim/test_top.py`, lines 273, 364 and 439 | 30,000,000 | they fail if `top` is built with `CLK_DIV = 20` |
| `sim/test_flash.py`, the cases and their text | rates as 30 / div, and which `late` is right | the cases at `DIV = 2` need `late = 2` |
| `pi/fake.py`, `pi/fakechip.py` | `HZ`, `clk_div: 40`, the text of `acorn.py id`, `deadline` right only at 30 MHz, the fault with 29 MHz | the dry run has to imitate the other bitstream |
| `proof/built.py` | a netlist of Yosys in JSON | it does not read Vivado's netlist. See "The guard" |

### These work, but something gets tighter

| Where | What changes |
|---|---|
| T1, stage `efpga`: `CAP` has 16 bits | it comes round every 1.1 ms and not every 2.2. The stage needs a write, a pin and a read inside one turn, and tries 10 times. Run 1 already failed here on slow JTAG steps. The likeliest failure of a first run at 60 MHz, and it would say nothing of the chip |
| `sim/at30/protocol.py` | default `HZ` 30,000,000, negative control `BUILT_HZ=60000000`. At 60 MHz `HZ=60000000` is needed, and the control has to be another clock |
| `flash_guard.sv` | its times are in clocks: CS high between two orders 4 clocks, 67 ns and not 133. The flash asks for 10 ns after a read (from memory, not read again in the data sheet). Its header says "33 ns": 16.7 |
| `proof/guard_tb.sv` | clock of 30 MHz, and CS 10 ns slower than CCLK. That is less than a clock at 60 MHz too, but the bench has to be run with `#8.333` |
| `sim/xilinx_sim.sv` | CCLK 6 ns late: with a flash of 8 ns this model is what tests the sample at 30 MHz of SCK |

### These follow the clock without a change

- The baud rates of T3 and T8b, I2C in T4, 1-Wire and the other drivers in T6, T7 and T8a: every program is built with
  `hz=rig.card.hz`. `pi/check_at_hz.py` takes `QUARTET_HZ`. The flash of T5 is a target and follows the clock of the Pi,
  500 kHz in `quartet-spi-overlay.dts`. T2 and T12 have no time in them.
- TCK: `jtag_sample` can follow twice as fast, about 3 MHz. What OpenOCD on the Pi does is far below.
- `pin_meter` counts in clocks. LED 0 beats at 0.9 Hz and not at 0.45.

### Only text and names

- `CLK_DIV = 40` is the default in `top.sv`, `clock_gen.sv` and `build.sh`. The Vivado script sets it to 20 from outside, so
  the open build stays as it was.
- PLAN.md: "What is loaded", T0, T1, "Speeds" (15 MHz as the limit, 33 ns to come back), T9 to T11, and `d40` in the names of
  the files. The same in `pi/README.md`, `pi/run.py`, `pi/card_flash.py`, `pi/flash_late.v` and `acorn.py` (TCK 1.5 MHz).

## The guard

`flash_guard` is the only barrier between a program and a flash that is not ours. Its proof on the source
([`proof/guard.py`](proof/guard.py)) holds for any build. The one on the netlist ([`proof/built.py`](proof/built.py)) holds only
for a build of Yosys: Vivado encodes and merges its flip-flops in another way. **So this bitstream must not be loaded on a
card before the same is proved on Vivado's netlist**, which `vivado.tcl` writes beside the `.bit`.
