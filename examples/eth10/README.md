# 10BASE-T

Full duplex. The port sends and receives frames even without a link.
It has no address filter.

The driver pads outgoing frames to 64 bytes including the CRC.
The receiver drops and counts frames shorter than 64 bytes, even with a good CRC.
It also drops and counts damaged and oversized frames. It ignores 1 to 7 extra bits.

**Pins**: receive, transmit positive, transmit negative, to a digital line receiver and driver.
**Settings**: `pages`, `longest_send`, `longest_receive`.

```python
from quartet.board import Board
import eth10

board = Board()
port = eth10.add(board)
board.plan().apply(link)
net = eth10.Ethernet(link, port)
net.send(destination + source + b"\x88\xb5" + b"hello")
print(net.receive(reads=1000), net.status())
```

**Resources**: 1 thread, 1 line unit, 15 LUTs, 203 program words, 256 data words.

Sustained, % of the line, host SPI at 8 / 10 MHz:

| Bytes | Receive | Send | Both, each |
|---|---|---|---|
| 64 | 90 / 100 | 69 / 86 | 40 / 50 |
| 256 | 81 / 100 | 73 / 91 | 40 / 50 |
| 1518 | 43 / 49 | 78 / 98 | no memory |

## Limits

60 MHz. Edges ±8 ns (standard ±13.5 ns).
A burst fits in `len(port.buffers)` frames (default 2). Further frames are lost uncounted.

Shortest preambles received without loss in the burst test, in bits before the start delimiter:

| Gap in bits | Sending | Receive only |
|---|---|---|
| 96 | 16 | 8 |
| 47 | Outside the operating range | 32 |

The test sends 72 frames of 64 to 67 bytes with ±4 ns jitter and opposite 100 ppm clock errors.
A shorter preamble can pass before the receiver is ready. This loss is not counted.

**Standard**: IEEE 802.3 clause 14, without half duplex, polarity correction, autonegotiation.
