# One chip is the whole board

Six protocols work at the same time on one chip, each with its own device. Then the UART becomes an Ethernet port, eFPGA
included, and a UART again. The others do not move one edge.

![Wires around the replacement](board.svg)

```sh
.venv/bin/python -B verif/bench/run.py examples/board                            # all 23, 8 minutes
COCOTB_TEST_FILTER=together .venv/bin/python -B verif/bench/run.py examples/board      # one test, a minute or so
CHIP=rtl CLUSTERS=2 .venv/bin/python -B verif/bench/run.py examples/board        # the short one, 2 minutes
CHIP=rtl CLUSTERS=2 .venv/bin/python -B examples/board/edges.py                  # the edges on the RTL, 6 minutes
```

In use: all threads, line units, data words and `uio` pins, and 15 of 19 pins. See [board.py](board.py).

| Protocol | Cluster | Group | Threads | Line units | Pins | Program words | Data words |
|---|---|---|---|---|---|---|---|
| USB serial port, 12 Mbit/s | 0 | 0 | 0, 1, 2 | 0, 1 | `uio0 uio1 uo5` | 538 | 768 |
| I2C sensor, 400 kbit/s | 0 | 1 | 3 | none | `uio2 uio3` | 217 | 256 |
| CAN, 500 kbit/s | 1 | 0 | 0 | 0 | `ui4 uio7` | 256 | 256 |
| PS/2 keyboard | 1 | 1 | 1 | none | `uio4 uio5` | 176 | 256 |
| LIN commander, 19,200 baud | 1 | 3 | 3 | none | `uio6` | 94 | 128 |
| **The slot:** UART messages, 115,200 baud | 1 | 2 | 2 | 1 | `uo4 ui3` | 256 | 384 |
| or 10BASE-T | 1 | 2 | 2 | 1 | `ui5 uo0 uo1` | 203 | 384 |

## Measured

Model, host port at 8 MHz, without computer time.

| From the last edge of the old one to the first bit of the new one | Total | Old one ends, as the host sees it | Load | First message |
|---|---|---|---|---|
| UART to Ethernet, 511 words | 1.60 ms | 0.40 (the silence after a message) | 1.11 | 0.09 |
| Ethernet to UART, 398 words | 1.03 ms | 0.09 | 0.89 | 0.05 |

`same_edges`: the 130,000 edges of the five that stay are at the same picosecond with and without the replacement, while
the host reads and writes. Three start orders, two moments each. On the RTL, one: 58,000 edges.

Who needs the host waits for its port. A line over USB that the host sends back takes:

| Words of a write, `longest` in `Plan.apply()` | Mean | Longest | Load |
|---|---|---|---|
| No replacement | 195 us | 300 us | |
| Whole writes | 549 us | 1293 us | 1.32 ms |
| 64 | 503 us | 1206 us | 1.43 ms |
| 16 | 413 us | 652 us | 1.68 ms |

The tests notice a program in the group of a neighbour (`intruder`), and one clock more in a time of PS/2 (`thief`). In its
own group, the intruder does nothing.

## What does not fit

| Wish | Why not |
|---|---|
| CAN, UART and Ethernet together, or 1-Wire too | One line unit each. USB has two of the four |
| LIN responder instead of commander | 4 pages of 256 words and 128 for the UART: 1152 of 1024 |
| UART messages with their default buffers | 1024 words, the whole cluster. Here 64 + 64, so 64 bytes a message |
| Ethernet frames of 1518 bytes | 760 words each. The page has room for two of 128 bytes |
| One protocol more | No thread is free, no `uio` pin, and no group in cluster 1 |
