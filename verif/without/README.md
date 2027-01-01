# What does the eFPGA give?

**It doubles the SPI target, receives UART 1.4 to 1.7 times faster, does 10BASE-T with one line unit and its CRC, and frees the thread in CAN and USB. In CAN it gives no speed, and the same eFPGA used only as wires beats our example in UART send and I2S receive.**

Three cases against the same device models, with two busy neighbours, both clocks at the limits of the standard and several phases:

- **Thread:** one thread moves and reads the pins.
- **Wires:** a thread and its line unit, with an eFPGA that only joins inputs and outputs: no gate of two inputs, no flip-flop. With the bit `FABEN` at 0 the line unit sees no bit, sends none, raises no event and its CRC stands still (`nothing_without_fabric`), so that strict case is the thread alone.
- **eFPGA:** the example of today, pushed past what its driver promises. UART is measured one direction at a time in every case, I2S of the example in both at once.

Each cell: highest rate, **clocks of the chip for a bit that pass / that fail**, share of its time that the thread has free, program words.

| | Thread | Wires | eFPGA |
|---|---|---|---|
| UART, receive | 5 Mbaud, 12 / 11, 23 %, 42 | 6 Mbaud, 10 / 9, 16 %, 37 | 8.6 Mbaud, 7 / 6, 11 %, 41 |
| UART, send | 7.5 Mbaud, 8 / 7, 10 %, 45 | **12 Mbaud**, 5 / 4, 27 %, 13 | 8.6 Mbaud, 7 / 6, 9 %, 41 |
| SPI target | 2.66 MHz, 376 / 374 ns, 6 %, 473 | the same (count) | 5.2 MHz, 193 / 192 ns, 35 %, 219 |
| I2S, receive | 7.5 MHz if the rate is known, 8.05 / 8, 37 %, 127. Any rate: 3.6 MHz, 16.5 / 16, 0 %, 175 | **10 MHz**, 6 / 5.9, 83 %, 60. Known rate | 6.3 MHz and sends too, 9.5 / 9.4, 4 %, 129. Any rate |
| CAN | 1 Mbit/s, 60 / 56, 34 %, 437. In part | 1 Mbit/s, 60 / 56, 34 %, 355. In part | 1 Mbit/s, 60 / 56, **93 %**, 256. All of it |
| 10BASE-T, receive | 2.95 Mbit/s, 20.32 / 20.1, 64 %, 186. No CRC | 10 Mbit/s, 6, 54 %, 425. **Two line units**, no CRC | 10 Mbit/s, 6, 33 %, 191. With CRC |
| USB low speed | 1.5 Mbit/s from 60 MHz, 40 / 39, 1 %, 470. No CRC16 of what arrives | The same, 40 / 39, 1 %, 498. With CRC16 | 1.5 Mbit/s from 51 MHz, 34 / 33, **44 %**, 256 |

Each case takes one thread and, but for the first column, one line unit. 10BASE-T with wires takes two units.

**Only a part**
- SPI, thread: the select has to stay high for 4 µs between transfers. The example needs 35 ns.
- CAN without the eFPGA: both kinds of frames, CRC, stuffing, acknowledge, arbitration lost. No error or overload flags, no error counters, and not the frame that wins against ours. It looks at a third of the bit, which leaves less room for a long cable.
- 10BASE-T without the eFPGA: the host finds the end of the frame by its CRC. Frames of 64, 65 and 300 bytes. In one try with 1518, which the tests do not repeat, the host at 8 MHz of SPI was late for the ring of 128 words.
- USB without the eFPGA: the host computer answers the requests and the thread says NAK until then. In the example the chip answers alone.

**What a count excludes.** An instruction lasts 4 clocks, a pin is seen 2 clocks late and the thread sees an edge 6 to 10 clocks after it.
- UART receive, thread, 11 clocks: the other end may be 2.5 % off, so the stop bit has to be seen between clocks 101.5 and 107.5 from the look at the start bit. A look falls in 4n to 4n + 4: 4n > 101.5 and 4n + 4 < 107.5 has no whole n. With wires and 9 clocks, the place of the sample has to be between 2.08 and 2.97 clocks.
- UART send, thread, 7 clocks: outputs fall on a grid of 4, so some bytes last 68 clocks and not 70. The other end, 2.5 % slow, looks at the stop bit at 9.5 × 7 × 1.025 = 68.2.
- SPI target, MISO by the thread: 10 clocks from the falling edge (167 ns) and 21 ns of pads have to fit in half a period, so 376 ns at least for any program. `TXSYNC` by wires would escape only in a narrow window of a clock known before.
- I2S with wires: a clock that is high for 35 % has to last 4 clocks of the chip at its start: 5.7 at least.
- 10BASE-T at 10 Mbit/s, thread: half a bit lasts 3 clocks, 2.04 without the jitter of 8 ns on each side, and an instruction 4. To follow the edges, a look, a branch and a wait have to fit in half a bit: 17 clocks for a bit at least. Ours needs 20.3.
- CAN: 1 Mbit/s is the end of the standard. CRC16 of USB in the thread: about 4 instructions more for each bit, and of its 10 it uses 8 to 10.

Not excluded by a count, only by our programs: I2S for any rate under 16.5 clocks, 10BASE-T between 17 and 20.3, CAN under 60, and USB under 40 (to load the next word while it sends takes 10 instructions).

## Repeat it

```sh
.venv/bin/python verif/bench/run.py verif/without                                    # all, about 4 minutes
COCOTB_TEST_FILTER=uart .venv/bin/python verif/bench/run.py verif/without            # one protocol: uart spi i2s can_ eth10 usb
```

Each test runs its case at the rate that passes and at the next step, which has to fail, and prints a line `WITHOUT` with the numbers of the table. They come from the model of the chip, not from the RTL or a board.
