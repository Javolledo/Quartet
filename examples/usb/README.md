# USB keyboard

Low speed device, 1.5 Mbit/s. The chip answers the USB host alone: enumeration, HID requests, reports.

One thread, one line unit: 16 LUTs, 256 program words, 245 data words.

Pins: `pins=(D+, D-)`, any `uio`. D- needs 1.5 kohm to 3.3 V; `attach` names a pin that feeds it.
Settings: `hz`, `vendor`, `product`, `name`, `report`, `interval`, `self_powered`, `threads`, `group`, `cluster`.

```python
from quartet.board import Board
from usb import Keyboard, add

board = Board()
device = add(board, pins=("uio0", "uio1"), attach="uo4")
board.plan().apply(link)            # link: quartet.link.Link(transfer)
keyboard = Keyboard(link, device)
keyboard.wait_ready()
keyboard.type("hello\n")
print(keyboard.lights(), keyboard.errors())
```

Measured: answers in 4.4 to 5.5 bits at 60 MHz (limit 6.5). Chip from 54 MHz, or 48 MHz with a fixed cable. Clock error ±1.49 %.

Standard: USB 2.0 chapters 8 and 9, HID 1.11 boot keyboard. Missing: remote wakeup, low suspend current, and the 18-bit limit
for the ACK of the host. The analog levels are not tested.
