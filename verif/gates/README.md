# Gate-level simulation

The routed netlist with the delays of its layout, in Questa. Needs `PDK_ROOT`; `DIR` holds one netlist (`*.nl.v`) and one SDF per corner.

| step | `python verif/gates/...` |
|---|---|
| RTL against Icarus, and with X propagation | `rtl.py` |
| netlist without delays | `netlist.py [--netlist FILE]` |
| annotation complete, checks off | `sdf.py --layout DIR` |
| programs per corner, reload, power-up, self-test | `cases.py --layout DIR --full --corner slow --corner fast -j N` (`--resume` keeps results) |
| shortest working period | `limit.py --layout DIR` |
| delay from `clk` to the output ports | `pads.py --layout DIR` |
| static setup paths, also through latches | `paths.py --layout DIR --plant 3` |
| deliberate faults are detected | `faults.py --layout DIR` |
| the netlist is the RTL, by proof | `equal.py --netlist FILE` |

Run with Questa 2024.1, Icarus 14.0 (devel), Yosys 0.72, cocotb 2.1.0, Python 3.12, IHP-Open-PDK e73adb40 (`sg13cmos5l`). Use a checkout with the `src/` of the netlist: the bench refuses another chip ID.

Timing checks are off only in the 17 first flip-flops of the synchronisers, and everywhere during reset. The memories start with random words, as on the model. Other periods are made by scaling every number of the SDF. The SRAM model checks setup and hold of its inputs and the clock high width.

A configuration write opens latches for one clock, so `paths.py` reports apart the paths from flip-flops, through a latch by GATE and by D.

## The netlist is the RTL

A formal proof, without simulation. `verif/recovery` proves on the RTL that no state is a trap. That is true in the chip only if the
netlist does the same **from any value of its registers**, also from those that it can never reach.

```sh
python verif/gates/equal.py --netlist FILE                 # against src/: 10 to 30 s
python verif/gates/equal.py --netlist FILE --rev COMMIT    # a netlist made from another commit
python verif/gates/equal.py --netlist FILE --broken 200    # planted errors, one to two minutes
```

Needs only Yosys with its `yosys-abc`, and the typical `.lib` of the cells: from `PDK_ROOT`, or from the folder in `IHP_LIB`.
`FILE` is the netlist without power pins: `tt_submission/tt_um_javolledo_quartet.v` in the official run. The exit code is 1 if they are not
equal.

1. Each flip-flop and each latch of the RTL is paired with one of the netlist: by name, or by what it does if synthesis took the
   name away. A flip-flop can hold the opposite value: the library has none that is 1 in reset.
2. Registers, memory outputs and input pins can have any value, the same one on both sides.
3. With that, these have to be the same function on both sides: next value, clock, reset and reset value of each flip-flop, gate
   and data of each latch, each input of the memories, each output pin. ABC proves it twice, with two different solvers.

Nothing is assumed. A register without a pair also has any value, and so has every `x` of the RTL: the proof passes only if nothing
depends on them. The pairs are not trusted either: a wrong one makes the proof fail.

If synthesis gives another code to a state machine, the answer is `NOT EQUAL`. Then the tool looks for the codes that both sides
hold from reset on, proves that there are no others, and says if the rest is equal with them. That is not enough for the chip: it
says nothing of the other codes.

What it does not say:

- Timing, which is for `sdf.py`, `cases.py` and `paths.py`.
- That the layout is this netlist: that is the LVS of the flow.
- That a cell does what its `.lib` says, or what is inside the memory.
- That Yosys reads the RTL as the standard says. Synthesis uses the same reader, so both would be wrong; the simulators are others.

## external_clock

Run on the layout `k1` (below): every test passes in both corners. [These programs](../../examples/external_clock/README.md) read a clock of up to 25 MHz from outside, and their limits leave 0.3 ns for the flip-flop and for the
difference between two inputs inside the tile. Only the netlist with delays can say if that is enough. In both corners:

```sh
python verif/gates/cases.py --layout DIR --case external_clock --corner slow --corner fast -j 4
```

| Test | What it shows | Left, ns |
|---|---|---|
| `i2s_receive`, `spi_listen` (two corners of the clocks each) | 25 MHz, equal halves | 2.8 |
| | 25 MHz, halves of 45 % | 0.8 |
| | 25 MHz, 49 %, each edge up to 1 ns early or late | 0.4 |
| `i2s_clock`, `spi_clock` (four each) | 23.1, 25.7, 17.9 and 20.0 MHz at the limit of the count. 3 % more has to fail | 0.3 |
| `data_window` | Hold of 17.5 ns and set-up of 2 ns. 16 and 1 have to fail | 0.3 |
| `gaps` | Transfers close together: two threads and the line unit, no delay | |

The test adds the pads. If a rate that has to work fails only here, the tile delays `ui3` more than `ui4` to `ui6`, or its rise more than its fall: compare them in the SDF, from the port to
the first flip-flop, and move the clock to another pin or lower the rate in the README. A rate that has to fail and works is no problem of the chip: the count is too careful. The
synchronisers have no timing checks, so metastability is not in it. `spi_stream` is not in the list: its test already adds 7 ns for the outputs of the tile.

## Results on the layout `i5`

Two clusters, `src/` of d64713c, programs of dbfd946: `cases.py` (slow and fast: every example but `any`, the self-test of `sw/demo_board`, `test/`), `sdf.py` (all annotated), `netlist.py` (passes), `pads.py`. 72 simulations: **no setup, hold, recovery or width violation**. 79 of 86 tests pass. The other 7:

| corner | case | only rule broken | with that limit relaxed |
|---|---|---|---|
| both | `spi_target` (3), `spi_flash` (1, slow) | MISO free after 50 or 51 ns; 51.17 ns measured: three clocks and the output | `spi_target` `test_limits` passes with 70 ns |
| slow | `usb`, `usb_full`, `board` | D+ and D- 0.197 ns apart, limit 0.1 (a cable figure) | all pass with 0.5 ns |

At the ports, ns:

| corner | `clk` to `uo`, `uio`, `uio_oe` | SCK falls to MISO: target, flash | MISO to next rise: target, flash |
|---|---|---|---|
| slow | 1.66 to 2.50 | 87.8, 51.2 | 27.1, 33.7 |
| typical | 1.10 to 1.61 | not run | not run |
| fast | 0.78 to 1.09 | 86.6, 50.5 | 28.4, 34.7 |

The README of each SPI example allows 15.5 ns for the output pad and 6.5 for the input ([computed](../../docs/layout.md#outside-the-tile)): 27 with set-up, so both fit in the slow corner, the target with only 0.1 ns to spare (its figures are from `test_limits` with 70 ns to release). No open-drain pin had level and enable at 1 together.

## Added examples on the layout `k1`

The delays of `i5` under the final names, `src/` of 4efbc5f. Slow and fast corner: **no setup, hold, recovery or width violation** in 67 simulations, 73 of 73 tests pass. 7 long simulations were cut by a stop of the computer and are still to be run.

| example | tests passed, slow and fast | outside clock edge to the ports, longest ns, slow and fast | its README said, without delays |
|---|---|---|---|
| `external_clock` | 14/14, 14/14 | | |
| `usb`, `usb_full` | 1/1, 1/1 each | | |
| `mdio` | 3/3, 2/2 (`test_both` cut) | 73.0, 71.7 | 66 |
| `xy2_100` | 3/3, 3/3 | 84.6, 83.8 | 83 |
| `cjtag` | 2/2, 2/2 | 51.2, 50.5 | 50 |
| `sdcard_sd` | 4/4, 4/4 | 39.9, 38.6 | 50 |
| `ir_rc5`, chip at 3.6 MHz | 4/4, 4/4 (the frame at 60 MHz cut) | | |
| `dcf77`, chip at 60 kHz | 2/2, 2/2 | | |
| `em4305` | 2/2, 2/2 | | |
| `uart_family` | 1/1, 1/1 (`sbus_in`, `slow_fabric` cut) | | |

Only the tests that `cases.py` lists for each example.

## What this does not prove

- A path that no program exercises, or not as they configure the eFPGA.
- Late data fires no check: only a wrong result shows it.
- Nothing between these ports and the package pins: it is not in the SDF.
- SRAM clock period and low width are not checked, and an SRAM violation does not corrupt data.
- Metastability: the synchronisers have no checks and no random delay.
- Beyond `spi`, `spi_target`, `jtag` and `swd`, each example ran one test of normal use (`uart` and `uart_messages` all of theirs).
- `limit.py`, `paths.py` and `faults.py` were not run on `i5`.
- Icarus and Questa differ before the first clock edge (test bench order).
