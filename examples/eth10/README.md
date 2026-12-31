# 10BASE-T

Full-duplex Ethernet port: frames with their CRC, and link pulses. Drops damaged frames and counts them.

**Pins**: receive, transmit positive, transmit negative, to a digital line receiver and driver.
**Settings**: `pages`, `longest_send`, `longest_receive`.

```python
from quartet.board import Board
import eth10

board = Board()
port = eth10.add(board, pins=("ui3", "uio0", "uio1"))
board.plan().apply(link)
net = eth10.Ethernet(link, port)
net.send(destination + source + b"\x88\xb5" + b"hello")
frame = net.receive(reads=1000)
print(frame, net.status())
```

**Resources**: 1 thread, 1 line unit, 7 LUTs, 119 program words, 256 data words.
**Limits**: 60 MHz only. Frames of 128 bytes, or 1518 in one direction with `pages=3`. With no free buffer, frames are lost uncounted. Edges ±8 ns; the standard allows ±13.5 ns.
**Standard**: IEEE 802.3 clause 14, without collisions (half duplex), polarity correction or autonegotiation.
