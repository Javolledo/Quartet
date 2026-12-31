# Verification scope

Run from the repository root with cocotb 2.1, Icarus, Yosys with CXXRTL headers and a C++17 compiler.

```sh
.venv/bin/python -B verif/bench/equivalence.py
.venv/bin/python -B verif/bench/run.py --smoke
CHIP=rtl .venv/bin/python -B verif/bench/run.py --smoke
CHIP=gates .venv/bin/python -B verif/bench/run.py --smoke
.venv/bin/python -B verif/bench/run.py -j 3 --waves
SPAN=1 REPEAT=1 .venv/bin/python -B verif/bench/run.py
REPEAT=32 .venv/bin/python -B verif/bench/run.py verif/bench/examples/uart verif/bench/examples/i2c
```

## Model

The model receives the output of the second sampling flop. A transition at the exact edge normally
affects the next sample. The optional aperture randomly retains the previous first-stage sample
or updates the one just captured. This is a seeded digital timing stress, without analog metastability.
A native span stops at the first new output level, enable, IRQ, grant, requested masked state
or horizon (`SPAN`, default 512 clocks). Input edges and new requests wake the simulator earlier.
The bench restores the checkpoint and replays only the elapsed clocks before applying the change.
Seven recent span starts allow failure reporting to reconstruct the last slot of each thread
and its three-clock RUN eligibility. Hardware exposes no PC on the pins. The physical clock counter
and wire history are available there. FST records the HDL signals, including the model's pin results.

- [Differential test](equivalence.py) compares every visible clock against independent calls to
  `q_step`, including unchanged intervals, grants and data. Sixteen deterministic seeds cover one
  and two clusters, randomized programs, raw inputs, host traffic and a fabric with both registered
  and combinational outputs. 262,144 clocks matched in 87,483 spans with 20,528 rewinds.
  The test also checks known fabric outputs, rejection of opaque state and invalidation on reattachment.
  This tests scheduling equivalence. Both runs use the same ISA model.
- [Model smoke](tests/protocol.py) checks replacement with a live counter in another group, stop/start,
  a shared wire, a named breakpoint, source diagnostics and samples 50 ps on either side of an edge.
- UART uses two threads, 521 clocks per nominal 115200 baud bit at 60 MHz with −100 ppm chip error,
  a separate transmitter and receiver, and two passive checkers. A zero byte exposes accumulated
  drift at 547 clocks per bit (`UART-BIT`). Alternating bits alone did not expose it.
- I²C uses 64 MHz and 160 clocks per steady bit. It measures 2.5 µs periods and stretched lows,
  writes the sensor, sets its pointer, issues a repeated START and checks the value read back.
  The shortened low interval breaks `I2C-FREQ` and `I2C-TLOW`.
- SPI mode 0 uses 60 MHz divided by four, a generic target with 3 ns output delay and the
  W25Q64 timing profile. It checks all eight rising edges, both decoded bytes and the chip's
  RXD result. Seven transmitted bits break `WORD`. The board programs RXNB with RXEN clear
  before the thread enables reception, so the first RX counter reload uses the new width.

Three serial runs with 32 iterations each, no waves, timed from after setup through host traffic,
devices and checker assertions, gave the following medians. Wall time varies with load.

| Case | Committed clocks | Wall seconds | Clocks/s |
|---|---:|---:|---:|
| UART duplex | 186114 | 0.155247 | 1198825 |
| I²C write/read with stretching | 404098 | 2.314648 | 174583 |

## Hardware and fabric limits

For full builds select `CHIP=rtl` and supply an ordered, shell-quoted, space-separated
`RTL_SOURCES` list of package and block sources. The runner appends the tile if missing.
For `CHIP=gates` supply `GATE_SOURCES` including cell models and netlist. The wrapper defines
`USE_POWER_PINS` and connects VPWR high and VGND low. The same protocol tests are selected
with either backend. No fixture is substituted for missing full sources.

Only `--smoke` uses port fixtures. The RTL smoke compiles the actual tile with
[stand-ins](tests/stubs.sv) for dependencies outside the allowed source list. The [power fixture](tests/power.v)
checks the gate wrapper signature. Both independently decode a two-word write and a two-word read at
the tile inputs, validate mode 0, select timing and 62.5 ns half-periods, and return a known MISO
sequence after the dummy word. No full core, synthesized netlist, SDF or physical timing was tested.
The real SPI target must implement arbitration and HERR. The model instead holds one request to grant.

[Opposing drivers](tests/fight.v) on the unmodified device wires produced 1 with Verilator 5.048
(`--binary --timing -Wno-LATCH`) and X with Icarus 13.0. Icarus preserves the conflict a listener needs.

[Fabric builds](build.py) flatten the module, expose D and Q as explicit state, and generate
combinational CXXRTL. Outputs use current inputs and old Q, then D becomes the next Q.
Disabled flops are held at zero. The SPI example maps to 3 LUT4s in one level. The estimate
counts mapped LUTs and the longest LUT chain between inputs, flops and outputs. Routing, packing
and CFG encoding remain open in §10. A model fabric is fixed per unit for one simulation.
Hardware requires a real CFG image from the board setup once the format and compiler exist.
No device or software changes were required. Board plans retain words but omit source listings,
so the caller passes the assemblies separately to `load`.
