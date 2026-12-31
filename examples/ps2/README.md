# PS/2

Host of a keyboard (`role="host"`), or the keyboard. One thread, no line unit, no LUTs. Host: 116 program words, 75 data.
Keyboard: 137 and 148.

Pins: `pins=(data, clk)`, two uio with pull-ups. Settings: `role`, `hz`, `threads`, `group`, `cluster`, `times`.

```python
from quartet.board import Board
from ps2 import Ps2Host, add

board = Board()
add(board, pins=("uio0", "uio1"), role="host")
board.plan().apply(link)          # link: quartet.link.Link(transfer)
keyboard = Ps2Host(link)
keyboard.set_leds(caps=True)
for code, ok in keyboard.receive(3):
    print(code, ok)
```

Keyboard role: `Ps2Keyboard(link).type(codes)` and `.commands()`, the last 64 of which are kept. The thread itself
answers ACK, RESEND and ECHO.

Measured: keyboard clocks 2.8 to 83 kHz (the host's 2 us filter), pull-ups rising in 1.5 us, chip ±100 ppm. A pulse
inside a frame restarts it: `ok` is False, then the code comes again.

Standard: PS/2 Technical Reference (1988), keyboard interface.
