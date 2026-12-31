# Size and structure of the eFPGA of a line unit

**Recommendation: 16 LUT4, one hard counter of 4 bits, one shared clock enable, `pin_q` inside the block, 7 choices per output, and latches for the
configuration.** 609 bits, 39 words, 37,950 um2, 5.4 ns. The exact structure is in [PROPOSAL.md](PROPOSAL.md).

All 52 functions fit, against 41 in the block of the prototype, for 14 % more area. The same without the counter and the enable needs 24 LUTs and 51,200 um2.

| Kind of configuration bit | LUTs | One block, um2 | Four blocks, mm2 | Fits |
|---|---|---|---|---|
| Latch | **16** | 37,950 | 0.152 | 52 of 52 |
| Own cell of 10 um2 | **20** | 33,750 | 0.135 | 52 of 52, with four spare LUTs. 16 would be 27,470 um2 |
| Flip-flop, one cluster | **16** | 62,260 | 0.125 for its two blocks | 52 of 52 |
| Flip-flop, two clusters | **12** | 48,340 | 0.193 | 46 of 52 |

Budget for two clusters: 0.40 mm2 with the blocks of the prototype, of 0.51. With 16 LUTs and latches they are 0.42, with 16 LUTs and flip-flops 0.52.
This assumes that the 0.40 includes four blocks of 33,000 um2 with latches.

## Results

Area and delay are synthesis with the IHP cells: no placement, no wires. The area includes the configuration bits, but not their write strobes. "Sometimes" is
a function that fits with some of three random crossbars. Everything is in [`results/`](results).

| Structure | Fit | First to fall | Bits | Delay, ns | Latch, um2 |
|---|---|---|---|---|---|
| Prototype | 41 | `can can_crc enc4b5b_tx hdlc i2s_target jtag_target ps2 sent_rx tdm_slot uart_parity usb` | 554 | 4.2 | 33,190 |
| 12 LUTs | 46 | `can enc4b5b_tx tdm_slot usb`, and the next two | 473 | 5.3 | 29,460 |
| 14 LUTs | 50 | `can_crc jtag_target` | 541 | 5.3 | 33,660 |
| **16 LUTs** | **52** | - | 609 | 5.4 | 37,950 |
| 18 LUTs | 52 | - | 677 | 5.0 | 42,170 |
| 20 LUTs | 52 | - | 745 | 5.1 | 46,580 |
| 16 without counter | 46 | `can_crc nec_rx onewire_target sent_rx tdm_slot usb` | 593 | 5.0 | 36,070 |
| 16 without clock enable | 50 | `enc4b5b_tx jtag_target` | 588 | 5.1 | 36,780 |
| 16 without `pin_q` | 50 | `can_crc jtag_target` | 608 | 5.3 | 37,610 |
| 16, outputs only from first-level LUTs and flip-flops | 49 | `can can_crc tdm_slot` | 609 | 4.5 | 37,820 |
| 24 without counter and enable | 52 | - | 836 | 4.8 | 51,220 |
| 32 without counter and enable | 48 | 4 sometimes | 1100 | 5.1 | 67,420 |

- **Crossbar.** 8 signals per input: 9 functions fit. 12: 39. 14: 43. 16: 52. 24: 52, and 9,400 um2 more. All the signals: 52, and 25,300 um2 more.
- **Outputs.** With 3 choices, as in the prototype, only 37 fit always. With 5, 50. With 7, 52, for 1,200 um2.
- **First-level share.** 8 to 10 of 16. With 4, the TDM slot is lost, and with 12 too.
- **LUT3** loses 9 functions with any number of LUTs, because two levels are not enough. **LUT5**: 14 LUTs do the work of 16 LUT4, but cost 48,340 um2.
- **A second counter** or a second enable adds no function.

Margin in LUTs: `can_crc` and `jtag_target` use 16. `can`, `enc4b5b_tx`, `tdm_slot` and `usb` use 13. The median is 7.

## Signals

17 inputs and 13 outputs, as in section 9 of the specification. `pin_q[1:0]` is made inside, because 42 of 52 functions use it. No function uses `rx_hunt`
or `crc_msb`, and one uses `rx_last`. They stay because each one reaches only one input per element. Four lines are enough except for quad SPI.

`rx_cut` delivers the piece of word before a cut as one more word. After each flag or sync the thread must ignore words that are too short.

## How it is checked

| Check | What it says |
|---|---|
| Testbench with the Verilog of the function | The function does its protocol, against a model of the other side written for this study |
| Proof with Yosys, by induction | The block with its configuration equals that Verilog, for any input and any state after reset |
| Testbench with the loaded block | The same through the configuration words |
| Spoiled configuration, one LUT inverted | The proof and the testbench must both reject it |
| Any configuration | No loop. Zeros while the block is off. A configuration of zeros gives zeros |
| Tables built again from the text of PROPOSAL.md | Text and tables are the same |

The compiler maps with MaxSAT and places with SAT. "No placement exists" is a proof for each mapping tried, up to 8 of them. The number of LUTs is the
smallest among the candidate decompositions, not a proven minimum.

**Is it fitted to its own examples?** Partly, and it was tested:

- 8 functions were written after the first choice. 7 fitted. The eighth, the TDM slot, is the reason for second-level outputs, so these no longer count as blind.
- 7 more were written after that, and all fitted at the first try with 9 LUTs or fewer: `rz2_tx rz2_rx mlong_tx mlong_rx nec_rx lin i3c_ctrl`.
- The rule of the crossbar was tuned on all of them. With the input signals exchanged at random, 153 of 156 cases still fit. Balanced random tables give 154.

## Open

- Layout: 5.4 ns has no wires, and the limit is 6 ns before them. If it is too slow, second-level outputs cost 0.85 ns and three functions.
- CAN corrects its phase without the limit of the standard (SJW), and ignores early edges while it sends. A noisy bus can break it.
- The two halves of quad SPI were never simulated together.
- The testbenches use a line unit written from section 9, not `src/lu.sv`. Speeds are those of each testbench, not the maximum.
- Some results are not monotonic: 24 LUTs with helpers lose two functions, because a crossbar of 16 is short for so many sources.

## Use

```
./run.sh                        # every check, about a minute
./run.sh prove can_crc          # one function
./run.sh rtl                    # src/lu_fabric.sv with the 52 programs and 300 random configurations
LIB=<folder> ./run.sh explore   # the exploration again, about ten minutes
```

`tools/compile.py -s <structure> -o <folder>` writes the configuration words of each function, one per line. The LUTs of every function are in
`results/size.json`. `tools/shuffle.py` repeats the test with exchanged signals.
