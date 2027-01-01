# Gate-level simulation

The routed netlist with the delays of its layout, in Questa. Needs `PDK_ROOT`; `DIR` holds one netlist (`*.nl.v`) and one SDF per corner.

| step | command |
|---|---|
| RTL, Questa against Icarus, and with X propagation | `python verif/gates/rtl.py` |
| netlist without delays | `python verif/gates/netlist.py [--netlist FILE]` |
| annotation complete, checks off | `python verif/gates/sdf.py --layout DIR` |
| programs in three corners, reload, power-up | `python verif/gates/cases.py --layout DIR --full` |
| shortest working period | `python verif/gates/limit.py --layout DIR` |
| delay from `clk` to the output ports | `python verif/gates/pads.py --layout DIR` |
| deliberate faults are detected | `python verif/gates/faults.py --layout DIR` |

Run with Questa 2024.1, Icarus 14.0 (devel), Yosys 0.72, cocotb 2.1.0, Python 3.12, IHP-Open-PDK e73adb40 (`sg13cmos5l`), on the netlist of one cluster made from revision fe8c355. Run the scripts from a checkout with the `src/` of the netlist: the bench refuses a chip with another ID.

Timing checks are off only in the 17 first flip-flops of the synchronisers, and everywhere while reset is low. A period other than 16.667 ns is made by scaling every number of the SDF.

The SRAM model checks setup and hold of its inputs and the clock high width.

## What this does not prove

- A path that no program exercises. The slow corner passes at 16.667 ns with the paths that these programs use, as configured by them.
- Data that arrives after the clock edge fires no check: only a wrong result shows it.
- What lies between the ports of this design and the pins of the package: it is not in the SDF.
- SRAM clock period and low width are not checked, and an SRAM violation does not corrupt data.
- Metastability: the synchronisers have no checks and no random delay.
- Only the examples `spi`, `spi_target`, `jtag` and `swd` run here.
- Icarus and Questa differ before the first clock edge (test bench order).
