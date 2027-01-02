# What does the eFPGA give?

**Its logic receives UART at 20 Mbaud, where wires reach 7.5 and a thread alone 6. It takes any SPI clock up to 5.1 MHz, where a thread takes 2.58. In 10BASE-T it checks the CRC. It leaves the thread more time: 32 % against 8 % on a full CAN bus, 67 % against 33 % in a USB transfer. It gives no speed in UART send, I2S receive, CAN or 10BASE-T: there the same eFPGA used only as wires is at least as fast.**

All the cases of a protocol have the same device models, busy neighbours, both clocks at the limits of the standard, and several phases:

- **Thread:** one thread moves and reads the pins.
- **Wires:** a thread and its line unit, whose eFPGA only joins inputs and outputs: no gate of two inputs, no flip-flop. This is not a chip without the eFPGA: the line unit needs it to send and receive (`nothing_without_fabric`).
- **Logic:** the same, with an eFPGA written for this one job.
- **Example:** the program of `examples/`, with logic, pushed past what its driver promises. It does more: UART and I2S have both directions.

## Highest rate

Each cell: rate, **clocks of the chip for a bit that pass / that fail** (SPI: ns), program words.

| | Thread | Wires | Logic | Example |
|---|---|---|---|---|
| UART, receive | 6 Mbaud, 10.01 / 10, 42 | 7.5 Mbaud, 8 / 7, 40 | **20 Mbaud**, 3 / 2, 63 | 8.6 Mbaud, 7 / 6, 44 |
| UART, send | 7.5 Mbaud, 8 / 7, 53 | **60 Mbaud**, 1, 355 | not written | 8.6 Mbaud, 7 / 6, 44 |
| SPI target, any clock up to | 2.58 MHz, 388 / 387, 473 | not written | the example | **5.1 MHz**, 197 / 196, 224 |
| SPI target, known clock | 3.73 MHz, 268 / 267, 392 | | | |
| I2S, receive, any clock up to | 4 MHz, 14.9 / 14.8, 175 | **20 MHz**, 2.95 / 2.92, 52 | **20 MHz**, 2.95 / 2.92, 53 | 6.5 MHz, 9.2 / 9.15, 132 |
| I2S, receive, known clock | 7.6 MHz, 7.87 / 7.8, 125 | | | |
| CAN, 1 Mbit/s | chip from 56 MHz, 56 / 52, 432 | 52 MHz, 52 / 48, 366 | the example | 60 MHz, 60 / 56, 256 |
| 10BASE-T, receive | 3.33 Mbit/s, 18.01 / 18, 126. No CRC | 10 Mbit/s, 6 / 5.9, 428. No CRC | the example | 10 Mbit/s, 6, 191. **CRC** |
| USB low speed | chip from 54 MHz, 36 / 32, 480 | 54 MHz, 36 / 32, 508 | the example | 49.5 MHz, 33 / 32, 256 |

## Free time of the thread

Measured with real work (`spare.py`): steps of three instructions that add to a sum in memory, in place of `nop`s and in waits. The program has to pass the same checks with them, and the sum has to be right. 100 % is a thread that does nothing else. Pieces too small for a step do not count. The chip has 60 MHz.

| | Thread | Wires | Logic | Example |
|---|---|---|---|---|
| UART receive, 5 Mbaud | 10 % | 20 % | **77 %** | 44 % |
| UART send, 5 Mbaud | 39 % | **77 %** | | 43 % |
| CAN, frames without a pause | 8 % | 23 % | | **32 %** |
| CAN, nobody sends | 43 % | 60 % | | **75 %** |
| USB, a control transfer | 33 % | 30 % | | **67 %** |
| USB, only keep-alives | 66 % | 59 % | | **93 %** |

We published 93 % for CAN before, and 40 % for the thread alone. That counted every wait as free. But an error can come in any bit, so the thread has to look for it every few instructions, or its flag comes late.

This is the most work that we could place, not a bound. Program and work share 512 words, and USB without logic fills them. SPI, I2S and 10BASE-T are not measured.

## Limits

- **UART receive:** the thread has one program for each rate, and at 10.01 a low stop bit can pass unseen. Logic above 10 Mbaud counts fewer lost bytes than it lost.
- **UART send, wires:** no gap inside what the host has put in the ring, 128 bytes at most.
- **SPI, thread:** the select stays high for 4 µs, and MISO is free 3 µs after it; the example is tested with 60 ns. SCK may stop inside a transfer for 0.5 µs, or 1.1 µs with the known clock, and 30 µs in the example. Known clock: 268 to 285 ns, equal halves.
- **I2S:** at 6 clocks logic takes data 30 ns late and wires 15; at 3 clocks, 5 and 15. After a half frame of a wrong length only logic recovers.
- **CAN, tested here:** both kinds of frames in both directions, acknowledge, and an error flag for each kind of fault and for a wrong level in the recessive bits from the start to the middle of the CRC. Not here: arbitration. Without logic there are no error counters, no overload flag, and no error flag for its own frame. Its sample at 52 and 56 clocks is at 0.3 of the bit, which shortens the cable.
- **10BASE-T:** frames of 64, 65 and 300 bytes. Without logic the host finds the end by the CRC.
- **USB:** without logic the host computer answers the requests. The thread alone does not check the CRC16.

## What a count excludes

An instruction lasts 4 clocks, and a thread changes a pin 6 to 10 clocks after an edge.

- UART send at 1 clock is the end: a line changes once in a clock.
- UART receive with one look for each bit, at a fixed distance from the start edge. Thread, 10 clocks: the eighth look has to be between 82.06 and 83.96, and there is no 4n. Wires, 7 clocks, and logic, 2: no whole clock is right for all bits. Other ways to receive are not excluded.
- SPI, any clock, if the thread waits for the edge and moves MISO itself: 10 clocks and 27 ns in half a period, 388 ns.
- I2S with line unit: a level of 35 % has to last one clock, so 2.9.
- CAN: 1 Mbit/s is the end of the standard.

For the rest we did not find a faster program, which proves nothing. We had called UART send at 1 clock and 10BASE-T under 17 impossible, without a count that holds for any program.

## Repeat it

```sh
.venv/bin/python -B verif/bench/run.py verif/without                            # all, about 8 minutes
COCOTB_TEST_FILTER=uart .venv/bin/python -B verif/bench/run.py verif/without    # a part: uart spi i2s can_ eth10 usb free
```

The lines `WITHOUT` have the first table and `FREE` the second. The next step has to fail. The numbers come from the model of the chip, not from the RTL or a board.
