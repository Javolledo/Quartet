# Gate-level simulation

The routed netlist with the delays of its layout, in Questa. Needs `PDK_ROOT`; `DIR` holds one netlist (`*.nl.v`) and one SDF per corner.

| step | `python verif/gates/...` |
|---|---|
| RTL against Icarus, and with X propagation | `rtl.py` |
| netlist without delays | `netlist.py [--netlist FILE]` |
| annotation complete, checks off | `sdf.py --layout DIR` |
| programs in three corners, reload, power-up | `cases.py --layout DIR --full` |
| shortest working period | `limit.py --layout DIR` |
| delay from `clk` to the output ports | `pads.py --layout DIR` |
| static setup paths, also through latches | `paths.py --layout DIR --plant 3` |
| deliberate faults are detected | `faults.py --layout DIR` |
| the netlist is the RTL, by proof | `equal.py --netlist FILE` |

Run with Questa 2024.1, Icarus 14.0 (devel), Yosys 0.72, cocotb 2.1.0, Python 3.12, IHP-Open-PDK e73adb40 (`sg13cmos5l`), on the one-cluster netlist of revision fe8c355. Use a checkout with the `src/` of the netlist: the bench refuses another chip ID.

Timing checks are off only in the 17 first flip-flops of the synchronisers, and everywhere during reset. Other periods are made by scaling every number of the SDF. The SRAM model checks setup and hold of its inputs and the clock high width.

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

## What this does not prove

- A path that no program exercises, or not as they configure the eFPGA.
- Late data fires no check: only a wrong result shows it.
- Nothing between these ports and the package pins: it is not in the SDF.
- SRAM clock period and low width are not checked, and an SRAM violation does not corrupt data.
- Metastability: the synchronisers have no checks and no random delay.
- Beyond `spi`, `spi_target`, `jtag` and `swd`, each example ran one test of normal use, in the slow corner.
- Icarus and Questa differ before the first clock edge (test bench order).
