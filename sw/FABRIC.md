# A line code from Verilog to pins

[52 study functions](fabric/) and how to use them: proved, never on wires. The [examples](../examples/) were.

Work in this directory with Python 3.11 or later. Install the optional compiler once.

```sh
python -m pip install -r requirements.txt
```

The compiler prefers native Yosys (tested with 0.64). Otherwise it uses the pinned
WebAssembly build. Use matching tool versions for reproducible words. The assembler
and raw board configurations need neither package.

Save this mode 0 transmitter as `spi.v`. Line 0 is the clock, line 1 the data.

```verilog
module fabric(input tx_act, tx_bit, tx_half, output [1:0] line);
    assign line = {tx_bit, tx_act & ~tx_half};
endmodule
```

```sh
python -m quartet.fabric spi.v -o spi.bit --prove --report --spoil
```

The file holds 39 hexadecimal words, lowest address first. Without `-o` it only checks the design. The proof compares all
13 outputs with the enabled chip RTL by induction from reset, for arbitrary inputs.
It substitutes constants at the configuration cells. It does not check loading or
protocol timing. The optional negative test flips the line 0 inversion bit and must
find a mismatch. Only the good image is written.

Use the SPI host callback from [the board example](README.md). With the target
selected, this sends one byte on uio2, MSB first, with eight clocks per bit on uio1.

```python
from quartet.board import Board
from quartet.link import Link

link = Link(transfer)
board = Board()
board.line_unit(0, fabric="spi.v", ctrl=0x85, txc=7, div=8, mid=4)
board.pin("uio1", line=(0, 0), enable="always")
board.pin("uio2", line=(0, 1), enable="always")
board.plan().apply(link)
link.write(0, 0x400, 0x96)
```

The board caches compilation by source and tool contents. To load the exact proved
file instead, replace `fabric="spi.v"` with `cfg=[int(w,16) for w in open("spi.bit")]`.

## Writing a function

Declare only the [section 9](../docs/spec.md) ports you use. Short vectors start at
bit zero. Unused outputs are zero. Input `pin_q[1:0]` gives the previous samples
of pins 1 and 0. Use `always @(posedge clk or negedge rst_n)` and reset each register
to a constant. Use the pin matrix for tristate. For zero hold, register the data and detect the clock edge one sample later ([I2S](../examples/i2s/i2s.v)).

Simple zero-reset increments of two to four bits can use the counter, including
enable and wrap at a constant. Other arithmetic uses LUTs. For saturation or
conditional clear, request the single counter explicitly as in [CAN](fabric/can_crc.v).
Its ports are `clk, rst_n, en, clr, q[3:0], tc`. At LIMIT (default 15), tc is high.
On enable it wraps, or holds with SAT=1. Clear wins and requires enable only
with CLR_EN=1.

Counter controls see only first-level LUTs or registers. For wider controls the compiler
tries a counter in registers. Adding a pipeline stage would change the protocol.

An output can share a LUT with a register when it needs the same input function and
all readers can still reach the stored bit. COMB selects the LUT for every output
tap. CE controls updates only.

Every placement meets the two-level clock rule. Search is limited. If routing fails,
simplify the reported logic or move a step to another clock.
