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

Synthesis mixes the blocks, so a gate counts for the block that it drives. The power is an estimate: typical corner, 200 µs of the [six protocols](../examples/board) with a busy host, simulated on the netlist without delays, so without glitches or pads.
Two thirds (15 mW) are the clock: its tree and the clock pins of the flip-flops.

| Corner, wires extracted from the layout | Setup slack | Hold slack | Worst through a latch, setup / hold |
|---|---|---|---|
| Slow, 1.08 V, 125 °C | 0.98 ns | 0.81 ns | 2.93 / 0.47 ns |
| Typical, 1.20 V, 25 °C | 6.70 ns | 0.41 ns | 7.95 / 0.19 ns |
| Fast, 1.32 V, -40 °C | 9.95 ns | 0.18 ns | 10.90 / 0.04 ns |

The period is 16.6 ns. 5 % of derate and 0.25 ns of clock uncertainty are already taken off.

## What was hard

- **Configuration in latches.** Flip-flops would take 116,000 µm² more, and the chip is 75 % full. But the gate of these latches is data, not a clock, and the timing analysis of the flow skips the paths through them.
  [Our script](../phys/flow/latch_paths.tcl) times them. Some were 0.13 ns too long, and their registers went back to flip-flops.
- **The inputs of the memories** need an edge of 0.38 to 0.60 ns, and a normal cell accepts 2.5. The repair of the flow left weak cells 300 µm away. [A step of ours](../odb_sram_buf.py) puts a strong buffer
  next to each of the 116 pins: from 39 violations to none.
- **The order of the memories.** In the bottom corners, pins up towards the logic, data memories inside. All four on one side was worse. No cell or signal goes between or over them: with that space open, routing did
  not finish. Their x is 3.36 + n × 11.24 µm, to meet the power stripes.
- **Wires are slower than the technology file says:** it has half of the real capacitance. The tools saw +0.9 ns where the layout had -4.5. `LAYERS_RC` has the measured value.

## Waived

94 overlaps, all of one kind: power stripes on Metal4 over the memories. The abstract view (LEF) of a memory calls that metal an obstacle, but the stripes run on its own power columns. On the real shapes, the KLayout DRC
has no error and the LVS finds no short. Magic DRC is off, as in the Tiny Tapeout example with memories.

## Repeat it

Linux x86-64 with `bubblewrap` and 16 GB of memory, no Docker, no root. One hour, 15 GB of disk. [More about the flow](../phys/flow/README.md).

```sh
phys/flow/setup.sh                                 # the tools, in the versions of Tiny Tapeout
phys/flow/harden.sh . chip                         # layout, checks and phys/runs/chip/summary.txt
python3 phys/flow/blocks.py phys/runs/chip         # area by block
phys/tools/venv-tt/bin/python phys/flow/picture.py phys/runs/chip docs/layout.png
```

It gives the same chip: in a clean clone, with another path and another number of threads, the netlist, DEF and OAS were equal byte for byte, and the GDS except its dates.
