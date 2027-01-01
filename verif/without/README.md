# What does the eFPGA give?

**Its logic receives UART at 20 Mbaud, where wires reach 7.5 and a thread alone 6. It takes any SPI clock up to 5.1 MHz, and a thread alone up to 2.58. In CAN and USB it frees the thread, and in CAN and 10BASE-T it does the whole job where the others do a part. It gives no speed in UART send, I2S receive, CAN or 10BASE-T: there the same eFPGA used only as wires is at least as fast.**

Every case has the same device models, two busy neighbours, both clocks at the limits of the standard and several phases:

- **Thread:** one thread moves and reads the pins.
- **Wires:** a thread and its line unit, with an eFPGA that only joins inputs and outputs: no gate of two inputs, no flip-flop. With the bit `FABEN` at 0 the line unit sees no bit, sends none, raises no event and its CRC stands still (`nothing_without_fabric`), so that strict case is the thread alone.
- **Logic:** a thread and its line unit, with an eFPGA written for this one job (`*_logic.v`).
- **Example:** the program of `examples/`, which uses logic too, pushed past what its driver promises. It does more: UART and I2S have both directions in one eFPGA.

Each cell: highest rate, **clocks of the chip for a bit that pass / that fail**, share of its time that the thread has free, program words.

| | Thread | Wires | Logic | Example |
|---|---|---|---|---|
| UART, receive | 6 Mbaud, 10.01 / 10, 4 %, 42 | 7.5 Mbaud, 8 / 7, 1 %, 40 | **20 Mbaud**, 3 / 2, 37 %, 63 | 8.6 Mbaud, 7 / 6, 11 %, 41 |
| UART, send | 7.5 Mbaud, 8 / 7, 10 %, 45 | **30 Mbaud**, 2 / 1, 33 %, 22 | not written: nothing to win | 8.6 Mbaud, 7 / 6, 9 %, 41 |
| SPI target, any clock up to | 2.58 MHz, 388 / 387 ns, 6 %, 473 | the same (count) | the example | **5.1 MHz**, 197 / 196 ns, 36 %, 219 |
| SPI target, known clock | 3.5 to 3.7 MHz, 270 / 266 ns, 14 %, 392 | | | |
| I2S, receive, any clock up to | 4 MHz, 14.9 / 14.8, 0 %, 175 | **20 MHz**, 2.95 / 2.92, 66 %, 52 | **20 MHz**, 2.95 / 2.92, 56 %, 53 | 6.3 MHz and sends too, 9.5 / 9.4, 4 %, 129 |
| I2S, receive, known clock | 7.6 MHz, 7.87 / 7.8, 36 %, 125 | | | |
| CAN, 1 Mbit/s | from 56 MHz, 56 / 52, 40 %, 432. In part | from 52 MHz, 52 / 48, 39 %, 362. In part | the example | from 60 MHz, 60 / 56, **93 %**, 256. All of it |
| 10BASE-T, receive | 3.2 Mbit/s, known rate, 18.79 / 18.54, 62 %, 174. No CRC | 10 Mbit/s, 6 / 5.9, 47 %, 428. No CRC | the example | 10 Mbit/s, 6, 33 %, 191. **With CRC** |
| USB low speed | from 54 MHz, 36 / 32, 1 %, 484. No CRC16 of what arrives | from 54 MHz, 36 / 32, 1 %, 512. With CRC16 | the example | from 51 MHz, 34 / 33, **44 %**, 256 |

Each case takes one thread and, but for the first column, one line unit.

**Where logic gives nothing, or little**
- UART send: a line unit with wires already sends a bit every two clocks.
- I2S: the same rate as wires. At 6 clocks for a bit, data may come 30 ns after the edge and not 15, and a half frame of a wrong length costs a frame or two; with wires every frame after it is wrong (`i2s_receive_late`). At 3 clocks it is the other way: wires take data 15 ns late, logic only 5.
- CAN: no speed. 10BASE-T: the CRC. USB: 3 MHz less for the chip, and a free thread.

**Only a part**
- UART receive, thread: a program for one rate. Most rates from 11 clocks on have a safe place for every bit, but 10.5 does not. At 10.01, if a fast sender has a low stop bit and a high line right after it, the fault can pass unseen: 14 of 24. With wires: every whole number of clocks from 8 on, but not 9.
- UART receive, logic: the ring moves in blocks of eight bytes, so it needs room for eight. Above 10 Mbaud `LOST` counts fewer bytes than it lost.
- UART send, wires: no gap inside what the host has put in the ring. The line rests some bits between two such parts, and at the end of the ring.
- SPI, thread: the select has to stay high for 4 µs between transfers, and the example needs 35 ns. SCK may not stop inside a transfer for more than 0.5 µs (any clock) or 1.3 µs (known clock): the thread looks at the select then, and can lose an edge. The example takes a stop of 30 µs (`spi_target_stops`).
- SPI, known clock: only from 270 to 285 ns, with equal halves.
- I2S, known clock: below 9 clocks only some rates have a place for every bit, such as 7.87 and 8.1.
- CAN without logic: both kinds of frames, CRC, stuffing, acknowledge, arbitration lost, and an error flag for a fault in a frame that it receives. No error flag for its own frame, no overload flag, no error counters, and not the frame that wins against ours. In the table it looks at 0.3 of the bit, which leaves less room for a long cable. With a chip of 60 MHz it can look at 0.4 (thread) or 0.53 (wires).
- 10BASE-T without logic: the host finds the end of the frame by its CRC. Frames of 64, 65 and 300 bytes. The thread alone has margin only at some rates.
- USB without logic: the host computer answers the requests and the thread says NAK until then. In the example the chip answers alone.

**What a count excludes.** An instruction lasts 4 clocks, a pin is seen 2 clocks late and the thread sees an edge 6 to 10 clocks after it.
- UART receive, thread, 10 clocks: the other end may be 2.5 % off, so the eighth bit has to be looked at between clocks 82.06 and 83.96 after the look at the start bit, and no 4n is there. We said before that 11 was impossible. That count wanted one look inside the stop bit. It forgot that the wait for the next start bit is a second look: if it had to wait, the line was high.
- UART receive, wires: the place of the sample is a whole number of clocks. With 8 it has to be between 1.86 and 2.19, so 2. With 9 between 2.09 and 2.97, and with 7 between 1.45 and 1.57: none.
- UART receive, logic, 2 clocks: between 0.47 and 0.55: none.
- UART send, thread, 7 clocks: each edge may be 0.44 clocks off. That needs an output and a timed wait for each bit, 8 clocks. Wires, 1 clock: a byte has 2.5 instructions, and takes five.
- SPI target, any clock, MISO by the thread: 10 clocks from the falling edge (167 ns) and 27 ns of pads and set-up have to fit in half a period, so 388 ns at least. With a known clock MISO does not wait for that edge.
- I2S with wires or logic: a level that lasts 35 % of the clock has to be there for one clock of the chip: 2.9. We said 5.7 before, because that program needed four clocks of it.
- 10BASE-T at 10 Mbit/s, thread: half a bit lasts 3 clocks and an instruction 4. To follow the edges, a look, a branch and a wait have to fit in half a bit: 17 clocks for a bit at least.
- CAN: 1 Mbit/s is the end of the standard.

Not excluded by a count, only by our programs: SPI under 270 ns with a known clock, I2S for any rate with a thread under 14.9 clocks, 10BASE-T with a thread between 17 and 18.79, CAN under 52 and USB under 36. Nor is a faster SPI target with logic: the example uses all 16 LUTs, and we did not write another one.

## Repeat it


```sh
.venv/bin/python verif/bench/run.py verif/without                                    # all, about 3 minutes
COCOTB_TEST_FILTER=uart .venv/bin/python verif/bench/run.py verif/without            # one protocol: uart spi i2s can_ eth10 usb
```

Each test runs its case at the rate that passes and at the next step, which has to fail, and prints a line `WITHOUT` with the numbers of the table. 10BASE-T with the example has no next step: its clock is fixed. They come from the model of the chip, not from the RTL or a board.
