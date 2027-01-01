# RC-5

Infrared remote control, sender and receiver at the same time. One thread, one line unit: 7 LUTs, 171 program words,
141 data words.

Pins: `pins=(led, data, rx)`, `None` for one that is not used.
- `led`, a `uo` pin (low after reset): bursts of 36 kHz, high is light. The chip always drives it.
- `data`: the same frames without carrier, low in a burst, high when idle. This is the wire for the decoder of sigrok.
  On a `uio` it needs a pull-up (10 kOhm) until the chip is loaded; then the chip always drives it.
- `rx`: low in a burst, from an infrared receiver (TSOP) or with the carrier still in it. High when idle: pull-up.

Settings: `active="high"` inverts `data` and `rx` (then pull-downs), `duty` 1/4 or 1/3, `period` 64 bit times from
frame to frame, `hz`, `threads`, `unit`, `group`, `cluster`. Same thread, unit and cluster for `Rc5`.

```python
from quartet.board import Board
from ir_rc5 import Rc5, add

board = Board()
add(board, pins=("uo0", "uio0", "ui3"))
board.plan().apply(link)                            # link: quartet.link.Link(transfer)
port = Rc5(link)
port.send([(5, 53, 0), (5, 53, 0), (5, 54, 1)])     # address, command, toggle
for frame in port.receive(1):                       # waits for one
    print(frame.address, frame.command, frame.toggle)
```

**Send:** `send(list)`, address 0-31, command 0-127 (from 64 on RC-5X: second start bit 0), toggle 0-1. It returns when
the chip has them; `flush()` waits for the wire. `press(address, command, frames)` holds a key and sets the toggle.
**Receive:** `receive()` gives the list of what has arrived, `receive(n)` waits for n. `lost()`: (frames that nobody
took, signals refused). Buffers: 32 frames to send, 64 received.

Measured: 1.778 ms a bit, 113.8 ms from frame to frame. Remote 5 % off (2 % with carrier), bursts 160 us longer or
shorter and 30 us of jitter, all at once, chip +-100 ppm; or each half bit 640 to 1140 us. One spike of 80 us inside
each half bit does no harm. A frame is given 2.4 ms after its end and needs that silence. Chip at 3.6 and 60 MHz; `add`
takes up to 147 MHz if the carrier is right to 0.5 %, not tested.
Missing: RC-5 has no CRC, so several disturbances in a frame can make another one. No keyboard, RC-6 or other carrier.
Standards: SAA3010 data sheet (Philips, 1989), ST AN4834.
