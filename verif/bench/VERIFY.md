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
  and combinational outputs. 262,144 clocks matched in 86,457 spans with 20,460 rewinds.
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
  RXD result. Seven transmitted bits break `WORD`. RXNB is captured on the first bit.

## Hardware and fabric limits

Run the examples from the root with the project Python environment.

```sh
CHIP=rtl .venv/bin/python -B verif/bench/run.py
CHIP=rtl REAL_FABRIC=1 .venv/bin/python -B verif/bench/run.py verif/bench/examples/spi
make -C test
make -C test GATES=yes
```

The runner reads the ordered sources from [files.f](../../src/files.f). Icarus runs the
tile and the same external wire and device models as the C++ backend. A hardware load uses
actual SPI transfers. The model omits SPI, but spaces LU writes to respect the configuration
port and four-clock visibility of CFG. Both paths use the board's normal load, checksum
and start sequence.

The chip starts reading the following word before select rises (§12). With unknown SRAM,
even an unused lookahead word can put X on MISO after the final sample. For the shipped
examples the bench writes zero to just that extra location through SPI before loading
the board. The locations are 6 for I²C, 2 for SPI and 0x103 for UART. It leaves the
result locations 5, 1 and 0x102 untouched. Initialize a guard word in new tests that
end a read burst in uninitialized SRAM. An HDL monitor fails on any unknown output level,
enable, MISO or IRQ after reset, including data for released pins.

### User fabric

The model uses a CXXRTL callback with the 17 inputs and 13 outputs of §10. Yosys flattens
the module and exposes D and Q as explicit checkpoint state. The callback computes outputs
from the old state and then advances. While disabled its outputs and state are zero.

A folder with user Verilog gets its own RTL build. The generated lu_fabric stand-in
selects each module by cluster and unit at elaboration. Unassigned slots return zero.
Both inputs and outputs are masked when disabled. User Verilog has no reset port, so
arbitrary private state need not clear just from clocking zeros. Use the real fabric
when reset behaviour of such state matters. Without a fabric file, RTL uses the full
design and a board may supply CFG directly.

Gate simulation always uses the synthesized eFPGA. [hardware.py](hardware.py) has a
hand-placed 39-word image for the supplied SPI example. The bench adds it to a copy of
the board plan and programs it over SPI. A source digest rejects changed circuits
instead of exercising the wrong image. REAL_FABRIC=1 uses that path on RTL too.
Other gate tests should provide their own CFG through the board and omit fabric files.
This is one verified placement, not a general Verilog mapper.

Only --smoke uses the small port fixtures. The tile and power fixtures exercise a
two-word write and a two-word read at 62.5 ns half-periods, including dummy data.
They do not stand in for the protocol tests in the Tiny Tapeout job.

### Tiny Tapeout

The [Makefile](../../test/Makefile) uses one normal transaction per protocol plus its
negative control, serially. It merges the three simulator reports in results.xml
and checks the result with cocotb_tools. The [gate job](https://github.com/TinyTapeout/tt-gds-action/blob/ttihp27a/gl_test/action.yml)
supplies PDK_ROOT, PDK and the gate netlist. The default PDK is ihp-sg13cmos5l.
The runner loads the optional UDP file, standard cells, the single-port behavioural
SRAM core and its 1024×16 wrapper. These are functional simulations without SDF.

Local verification used Icarus 13, cocotb 2.1 and Python 3.11. The netlist was produced
with Yosys on the full tile, SRAM_MACRO and CFG_LATCH, flattened synthesis and
dfflibmap and abc against the typical standard-cell library. It retains two SRAM macros.
The [public PDK revision](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/a1101c1ac59873c8600dac26cfebee1080b91953)
shares its SRAM directory with sg13g2. The routed submission and its pinned PDK have
not yet been tested.
