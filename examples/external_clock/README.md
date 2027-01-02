# External clock

Three small programs for a serial clock that comes from outside and has nothing to do with the clock of the chip: I2S receive and SPI listen
up to 25 MHz, and a small SPI device up to 9.6 MHz. [i2s](../i2s/README.md) and [spi_target](../spi_target/README.md) do more, at 6.1 and 5 MHz.

```python
from quartet.board import Board
from external_clock import add_i2s, add_listener, Capture, Listener

board = Board()
add_listener(board, words=512)                      # or add_i2s(board, words=512), and Capture in place of Listener
board.plan().apply(link)
listener = Listener(link)
listener.start()                                    # from 2 us after it on, also in the middle of the traffic
...
for transfer in listener.transfers():               # mosi, miso, and the time of its end. Of add_i2s: capture.words()
    print(transfer.mosi.hex(), transfer.miso.hex())
```

- **I2S receive**: 16-bit words, from the start of a left channel. Slots of 16 or 32 bits.
- **SPI listen**: both data lines and where each transfer ends. Modes 0 and 3, whole bytes, MSB first. It changes nothing on the bus.
- **SPI stream**: a device that sends the same words in each transfer. The host changes the address in `WHERE` for the next one.

**Resources**: 1 line unit each. I2S 1 thread, 21 program words, 5 LUTs. Listener 2 threads, 51 words, 7 LUTs. Stream 1 thread, 28 words, 5 LUTs.

## The clock

The eFPGA looks at the clock once in each clock of the chip, so it has to see every half. **Each half has to last 17.5 ns at the pin, always**:
16.67 of the chip at 60 MHz - 100 ppm, 0.5 because the pad delays a rising edge more than a falling one (computed, worst corner and guesses), and
0.3 for the flip-flop. Edges that come up to 1 ns early or late take 2 ns more. Counted first and then measured; I2S and SPI gave the same:

| Shortest half, part of the period | Edges up to 1 ns early or late | | No jitter | |
|---|---|---|---|---|
| | works | fails | works | fails |
| 45 % (a clock of 45 to 55 %) | **23.1 MHz** | 23.8 | **25.7 MHz** | 26.5 |
| 35 % (what the I2S standard allows) | **17.9 MHz** | 18.4 | **20.0 MHz** | 20.6 |

- 25 MHz with that jitter needs halves of 49 to 51 %. 24.576 MHz (384 kHz, 32 bits) works with 49 % too.
- **The data** have to stand still from 2 ns before the rising edge to 17.5 ns after it. A transmitter that changes them with the falling edge does, up to
  18 ns late at 25 MHz. One that changes them right after the rising edge, as I2S allows, does not work here, and does with [i2s](../i2s/README.md).
- **The pins**: in one tile the pads delay two inputs by [up to 1.6 ns](../../docs/layout.md#outside-the-tile) differently, 3.0 with the worst guesses. Put the
  clock on the lowest `ui` pin of the protocol, as here: then the data come 0.2 ns before to 1.6 ns after it. Each ns that they come earlier is a ns more of hold.
- **SPI select**: low from 19 ns before the first edge (with 18 a bit is lost in some phases) until 20 ns after the last one. 0.15 us from its rise to the next edge, and 0.75 us between two ends (only transfers of one or
  two bytes come closer than that at 25 MHz). 100 ns to a clock for another device.
- **SPI stream**: 9.6 MHz with 5 ns of set-up at the controller and the slow pads. At 10.2 the set-up is too short. Select high for 1.3 us, and 90 ns before the first edge.

## What you get

**A capture, not a flow without end.** The host port has 10 MHz, so it cannot take a line with a faster clock, and two lines only to 5 MHz.

| | By default | Alone in its cluster |
|---|---|---|
| I2S | 256 words: 164 us at 25 MHz | 896 words (`where=0x080`): 573 us |
| SPI listen | 256 bytes of each line, 80 transfers | 512 bytes of each line, 80 transfers. Of a longer transfer its first bytes (`transfers(rest=True)`) |

Or the thread digests them itself and the host reads the result. At 25 MHz it has time for 4 instructions more in each word of I2S, or in each four words of the
listener. Measured with `nop`s: with 5 it loses data. The other cluster is free.

**Against [verif/without](../../verif/without/README.md)**, where I2S receive ends at 20 MHz (2.95 clocks): no contradiction, it is the same limit. There each rate has to work with
halves of 35 %, and 25 MHz is for a clock with equal ones. With the clock of there this program also ends at 2.95. What is better here is only the count of how even the clock has to be.
There the host reads a buffer all the time; here it is one capture.

## Tested

- The tables, on the C++ model and the RTL: two clusters, one or two busy threads of another group in the same cluster, the host at work, both clocks at 100 ppm in opposite directions, slow and fast
  pads, each edge as early or as late as it can, 2,048 bits or more at any phase in each run. The next step has to fail.
- The other ends are the I2S controller of [i2s](../i2s/protocol.py) and the controller, flash and checker of [devices/spi](../../verif/devices/spi/README.md).
- **sigrok** reads the wires of eight of these tests, and the chip has to have received its list. One wrong bit in each has to be noticed (`sigrok_cases.py --bad`).
- **Recordings of real devices**, the ones that were too fast for our SPI sensor: all 20 that have a select and a transfer, 6,429 transfers, and one of I2S. All
  equal to sigrok. Among them an Ethernet controller at 16 MHz. [How](../../verif/captures/README.md).
- Not tested: the delays of the gates, metastability, a real board. [The gate level](../../verif/gates/README.md#external_clock) has the list for it.
