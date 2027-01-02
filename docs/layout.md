# Layout

Two clusters in an 8x4 tile of Tiny Tapeout: 1724 x 711 µm, IHP SG13CMOS5L, 60 MHz. The words are those of the [README](../README.md).

![Placed cells, coloured by block](layout.png)

Real positions. Grey is the time base, white is empty. The pins of the tile are on the top edge, at the left.

| Block | Area, µm² | Flip-flops | Latches | Power, mW |
|---|---|---|---|---|
| Cluster 0 / 1: threads, bus, registers | 96,500 / 94,900 | 784 / 784 | 25 / 25 | 4.4 / 3.8 |
| Cluster 0 / 1: two line units with their eFPGAs | 162,700 / 163,100 | 661 / 658 | 1,362 / 1,362 | 2.4 / 2.3 |
| Cluster 0 / 1: program and data memory, 2 kB each | 161,400 / 161,400 | | | 1.7 / 1.8 |
| Pins, host, time base | 44,700 | 225 | 128 | 0.8 |
| Clock tree, antenna diodes | 16,100 | | | 5.1 |
| **Total**, in a core of 1,208,200 µm² | **900,600** | **3,112** | **2,902** | **22.3** |

A gate counts for the block that it drives. The power is an estimate for 1.20 V and 25 °C: 200 µs of the [six protocols](../examples/board) with a busy host, without glitches or pads. Two thirds (15 mW) are the clock.

| Corner, wires extracted from the layout | Setup slack | Hold slack | Worst through a latch, setup / hold |
|---|---|---|---|
| Slow, 1.08 V, 125 °C | 0.98 ns | 0.81 ns | 1.56 / 0.47 ns |
| Typical, 1.20 V, 25 °C | 6.70 ns | 0.41 ns | 7.11 / 0.19 ns |
| Fast, 1.32 V, -40 °C | 9.95 ns | 0.18 ns | 10.33 / 0.04 ns |

The period is 16.6 ns; 5 % of derate and 0.25 ns of clock uncertainty are already taken off. The PDK only has nominal wires. With 15 % more resistance and capacitance the slow corner has no margin left
(0.005 ns), the typical one has 6.0 ns, and three memory outputs have a load of 0.067 pF, over their limit of 0.064.

**The smallest margin is the hold through a latch, 0.04 ns in the fast corner.** It is computed with the nominal wires, as all the table: the PDK has no model of the fastest wires, no chip has been measured, and a slower clock does not help a hold.

**The supply was only computed at low activity:** at 15.9 mW and 1.20 V the worst static drop is 0.28 mV on VPWR and 0.18 on VGND. That estimate gives the four memories 0.27 mW, and by their data sheet they take about 8 when all work in every clock.
The drop with everything busy, the short peaks, and the power switch of Tiny Tapeout and the package were not computed or measured.

## Outside the tile

A signal also passes a pad and the multiplexer of Tiny Tapeout. This is computed, not measured on this process: Liberty for the pads, OpenSTA on the netlists and parasitics of Tiny Tapeout.
The wires of their top level are a guess (length from the layout), and the pad tables are extrapolated. Our own flip-flops are not in it.

| ns, outputs at 40 pF | Slow | Typical | Fast |
|---|---|---|---|
| Input `ui` or `uio`, pin to tile | 3.4 to 6.2 | 2.4 to 4.8 | 1.8 to 4.1 |
| Clock | 4.6 to 6.1 | 3.4 to 4.7 | 2.7 to 3.9 |
| Reset | 4.5 to 5.9 | 3.4 to 4.6 | 2.7 to 3.8 |
| Output `uo` or `uio`, tile to pin | 10.3 to 15.1 | 6.5 to 11.1 | 4.7 to 8.5 |
| Output enable, on | 10.8 to 13.6 | 6.9 to 9.6 | 4.9 to 7.4 |
| Output enable, off | 6.4 to 10.2 | 4.2 to 7.1 | 3.1 to 5.5 |

Between two input pins of one tile, `ui` or `uio`, the difference is at most 1.6 ns, or 3.0 with the worst of the guesses, and a rising edge comes 0.1 to 0.5 ns later than a falling one.

**The answer of the host port** comes up to three clocks after the rising edge of its clock, and passes all of this: 50 ns at 60 MHz, 6.5 in, 2.6 in the chip and 15.5 out are about 75 ns. At 10 MHz the host has 25 ns left for the board and its own set-up, at 8 MHz 50.

Our pages use 6.5 in and 15.5 out. [How to repeat it](../phys/flow/pads/README.md). Sources:
[PDK](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/main/ihp-sg13cmos5l/libs.ref), [multiplexer](https://github.com/TinyTapeout/tt-multiplexer/tree/ihp-sg13cmos5l), [shuttle](https://github.com/TinyTapeout/tinytapeout-ihp-27a).

## What was hard

- **Configuration in latches.** Flip-flops would take 116,000 µm² more, and the chip is 75 % full. But the flow does not time the paths through them.
  [Our script](../phys/flow/latch_paths.tcl) does, for all 2,902. Their hold rests on data that keeps still one clock after the gate: see [the proof](../verif/recovery) and
  [the check of the structure](../verif/structure.py).
- **The inputs of the memories** need an edge of 0.38 to 0.60 ns, and the repair of the flow left weak cells 300 µm away. [A step of ours](../odb_sram_buf.py) puts a strong buffer next to each of the 116 pins.
- **The order of the memories.** In the bottom corners, pins towards the logic, data memories inside. All four on one side was worse. With cells or signals between or over them, routing did not finish.
- **Wires are slower than the technology file says:** it has half of the real capacitance. The tools saw +0.9 ns where the layout had -4.5. `LAYERS_RC` has the measured value.

## Waived

94 overlaps, all of one kind: power stripes on Metal4 over the memories. Their abstract view (LEF) calls that metal an obstacle, and LVS takes a memory as a black box, so it cannot see a short there.
[Our check](../phys/flow/stripes.py) uses the real shapes: the 84 stripes touch only columns of their own net, and inside the memory no supply is joined to the ground. It must also find a planted error, a stripe moved by one column.
KLayout DRC is clean. Magic DRC is off, as in the Tiny Tapeout example with memories.

## Repeat it

Linux x86-64 with `bubblewrap` and 16 GB of memory, no Docker, no root. One hour, 15 GB of disk. [More about the flow](../phys/flow/README.md).

```sh
phys/flow/setup.sh                                 # the tools, in the versions of Tiny Tapeout
phys/flow/harden.sh . chip                         # layout, checks and phys/runs/chip/summary.txt
python3 phys/flow/blocks.py phys/runs/chip         # area by block
phys/tools/venv-tt/bin/python phys/flow/picture.py phys/runs/chip docs/layout.png
```

A clean clone gave the same netlist, DEF and OAS, byte for byte, and the same GDS except its dates. [The official run of Tiny Tapeout](https://github.com/Javolledo/Quartet/actions/runs/53131168395), on a computer of GitHub, gave the same OAS as this flow on our laptop, byte for byte (SHA-256 `bdfb4be7bc2092e89e5067aa9df46bb88b901c746c76c2ffae4e7ddafa55da8b`). Its precheck passes the ten checks, and its last job proves that the netlist is the RTL.
