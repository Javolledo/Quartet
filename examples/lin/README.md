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
It uses the chip's clock, not the sync field.

A commander waits `slot` bit times for a response (200 by default); a responder takes one up to the next break
(LIN 2.2A, 2.3.2). Measured: a peer 4.5 % off passes; up to 312 kbit/s as commander, 200 as responder (instruction
time). `add` takes 1 kbit/s up to these, missed by 0.5 % at most. No wake-up or sleep frames.

Standard: LIN 2.2A.
