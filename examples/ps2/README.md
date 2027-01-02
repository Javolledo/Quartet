# PS/2

Host of a keyboard (`role="host"`), or the keyboard. One thread, no line unit, no LUTs. Host: 117 program words, 76 data.
Keyboard: 176 and 179.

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

Keyboard role: `Ps2Keyboard(link).type(codes)` and `.commands()`, the last 64. The thread answers every command and
value; the computer types 0xAA 300 to 500 ms after 0xFF, and the set number after 0xF0 0x00.

Not here: a call of the host to stop the keyboard for a time (the thread does it when its memory is full), and the
overflow code 00 or FF of the keyboard: `type` waits until there is room.

Notes:
- Stopping and starting a thread (`RUN`) keeps the rings; a byte half way out goes again, and one coming in is lost.
- If the computer holds CLK low between the 10th and 11th clock our keyboard sends the byte again (not as IBM, which finishes the frame).
- If the keyboard holds CLK low during our byte, `send()` raises and `receive()` can also give `Code(None, False)`.

Measured: keyboard clocks 2.8 to 83 kHz (the host's 2 us filter), pull-ups rising in 1.5 us, chip ±100 ppm. A pulse
inside a frame restarts it: `ok` is False, then the code comes again.

Standard: PS/2 Technical Reference (1988), keyboard interface.
