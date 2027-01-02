# USB keyboard

Low speed device, 1.5 Mbit/s. The chip answers the USB host alone: enumeration, HID requests, reports.

One thread, one line unit: 16 LUTs, 256 program words, 249 data words.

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

Measured with a 670 ns packet end, a clock 1.49 % slow and both lines low for up to 180 ns at each edge:
the latest report starts after 6.42 bits at 58.5 MHz (limit 6.5), 7.42 at 51 MHz (fixed cable, limit 7.5).
Clock error ±1.49 %. Jitter of the host: 300 ns to the next edge and 180 ns to the one after it at 60 MHz;
the standard asks for 75 and 45 ns.

Standard: USB 2.0 chapters 8 and 9, HID 1.11 boot keyboard. Missing: remote wakeup, low suspend current, and the 18-bit limit
for the ACK and the data of the host. The analog levels are not tested.

`GET_STATUS` of endpoint 0 is answered with index 0 and refused with 0x80, as 9.3.4 allows.
