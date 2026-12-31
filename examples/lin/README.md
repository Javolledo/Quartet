# LIN

Commander or responder, 1 to 20 kbit/s. One thread, no line unit, no LUTs. Commander: 94 program words, 18 data.
Responder: 133 and 175.

Pins: `pins=(bus,)`, one uio to a transceiver. Settings: `role`, `baud`, `hz`, `threads`, `group`, `cluster`.

```python
from quartet.board import Board
from lin import LinCommander, add

board = Board()
add(board, pins=("uio0",), baud=19200)
board.plan().apply(link)          # link: quartet.link.Link(transfer)
node = LinCommander(link)
node.publish(0x10, b"\x01\x02")
print(node.request(0x11, 4))
```

Responder: `LinResponder(link)` with `publish(id, data)`, `subscribe(id, length)`, `received(id)`, ten identifiers.
It takes the chip's clock and does not measure the sync field.

A response may take 1.4 times its nominal time. Measured: a peer 4.5 % off passes; up to 400 kbit/s as commander, 150
as responder (instruction time). No wake-up or sleep frames.

Standard: LIN 2.2A.
