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

Run with Questa 2024.1, Icarus 14.0 (devel), Yosys 0.72, cocotb 2.1.0, Python 3.12, IHP-Open-PDK e73adb40 (`sg13cmos5l`), on the one-cluster netlist of revision fe8c355. Use a checkout with the `src/` of the netlist: the bench refuses another chip ID.

Timing checks are off only in the 17 first flip-flops of the synchronisers, and everywhere during reset. Other periods are made by scaling every number of the SDF. The SRAM model checks setup and hold of its inputs and the clock high width.

A configuration write opens latches for one clock, so `paths.py` reports apart the paths from flip-flops, through a latch by GATE and by D.

## What this does not prove

- A path that no program exercises, or not as they configure the eFPGA.
- Late data fires no check: only a wrong result shows it.
- Nothing between these ports and the package pins: it is not in the SDF.
- SRAM clock period and low width are not checked, and an SRAM violation does not corrupt data.
- Metastability: the synchronisers have no checks and no random delay.
- Only the examples `spi`, `spi_target`, `jtag` and `swd` run here.
- Icarus and Questa differ before the first clock edge (test bench order).
