# 10BASE-T

Full-duplex port. Drops and counts damaged, short and long frames. Ignores 1 to 7 extra bits.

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

**Resources**: 1 thread, 1 line unit, 15 LUTs, 191 program words, 256 data words.

Sustained, % of the line, host SPI at 8 / 10 MHz:

| Bytes | Receive | Send | Both, each |
|---|---|---|---|
| 64 | 90 / 100 | 69 / 86 | 40 / 50 |
| 256 | 81 / 100 | 73 / 91 | 40 / 50 |
| 1518 | 43 / 49 | 78 / 98 | no memory |

**Limits**: 60 MHz. Bursts: `len(port.buffers)` frames (default 2); more are lost uncounted. Gap: 47 bits, 96 while sending. Edges ±8 ns (standard: ±13.5).
**Standard**: IEEE 802.3 clause 14, without half duplex, polarity correction, autonegotiation.
