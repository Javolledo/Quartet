# CAN 2.0A and 2.0B

Controller: arbitration, acknowledge, CRC, error and overload flags, error counters, bus-off. Repeats a frame until it is acknowledged. Keeps 13 received frames.

**Pins**: one open-drain wire (`uio0`), or `(receive, transmit)` for a transceiver, `transmit` on a `uio` pin with a pull-up.
**Settings**: `rate`, `hz`.

```python
from quartet.board import Board
import can

board = Board()
port = can.add(board, rate=500_000, pins=("ui3", "uio5"))
board.plan().apply(link)
bus = can.Can(link, port)
bus.send(0x123, b"hello")
bus.send(0x1ABCDE0, b"x", extended=True)
frame = bus.receive(reads=1000)
print(frame, bus.status())
```

**Resources**: 1 thread, 1 line unit, 16 LUTs, 256 program words, 256 data words.
**Limits (60 MHz)**: 21,061 bit/s to 1 Mbit/s (60 clocks per bit, for the error flag). Other nodes at ±6250 ppm with the chip at ∓100 ppm.
**Standard**: CAN 2.0 parts A and B. `can.s` lists the differences. No filters.
