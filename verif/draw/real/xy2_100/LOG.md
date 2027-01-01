# Log of the one try, 1 January 2027 (CET)

| Time | |
|---|---|
| 15:46:24 | Start: clone, documents of the repository, search for the standard |
| 15:47 | Newson's data sheet (base protocol, 50 ns and 100 ns) and Raylase's manual of XY2-100-E (status, 18 bits, commands, isolated frames) |
| 15:51 | Design: one frame is 40 bits, X and Y in turn, in words of 16, 16 and 8. Both ends use the same two programs |
| **15:55:00** | **First correct bit on a pin**, and the first test green: 200 frames of the controller at 2 MHz with their status |
| 15:55:54 | The head receives and answers |
| 15:56:56 | Found by the test of wrong lengths: after some bad frames the status stayed one bit off for ever. A word came to the transmitter between the bit of X and the bit of Y. `head.v` now counts bits and not pairs, and `send.s` writes `TXC` right before the word |
| 15:58:58 | RTL with two clusters green |
| 16:00:44 | The source of the sigrok decoder, with a small stand-in for sigrok, reads the wires of both ends. It lost the first frame, because CLK rested high before it. Now CLK rests low until the first frame |
| 16:02:17 | RTL green again with that change |
| **16:03:11** | **Everything green**: 16 tests on the model, 3 of them also on the RTL |
| 16:03:24 | The example of the README was run as it is printed. Its first status was not what the text said: text corrected |

## Questions that the documents did not answer

- **When does the status change?** Newson: not synchronised, one level. Raylase: at the falling edge of CLK, 20 bits. The second is built, and `kind="raw"` gives the 20 samples for the first.
- **May CLK stop?** Newson says that it runs continuously, Raylase draws isolated frames. Both exist: `repeat=True` and `False`. With `False` sigrok sees each frame once.
- **How far off may the clock be?** No document says it. The tests use 1 % and 10 ns of jitter.
- **Setup and hold at 10 MHz?** Raylase allows the rate and gives no times, and Newson's 150 ns do not fit. The model asks for 40 % of the period there: my choice.
- **Does `signal` take a number, 0 for nobody?** `sw/README.md` only lists names. Tried: it does.
- **How does a test load a broken eFPGA?** Not in the bench README. `planted_errors` copies the private `board._units`.
- **How long before the falling edge is the status read?** Estimated 50 ns from section 2 of the specification, measured 67.

## What the chip could not do

- The Z axis: a line unit has four lines, and CLK, SYNC, X and Y take them. The head has the same limit with four inputs.
- Read every status at full rate for long: the host port at 8 MHz gives 72,000 frames per second in both directions together, of 100,000.
- The head at 10 MHz: its programs are too slow, and its status comes up to 83 ns after the edge. It was right up to 5 MHz, and at 6 MHz in two of three runs.

## Not checked

The real sigrok-cli, line drivers, a real scan head, the gate-level netlist. Most limits were only measured on the model.
