# XY2-100 (laser scan heads)

Controller or scan head for two axes, X and Y: 20 bits per axis and frame, 2 MHz, 100,000 frames per second. Positions of 16 bits, and from XY2-100-E positions of 18 bits, commands and the status.

**Pins** (`pins={...}` changes them). The wires are differential: put RS-422 drivers and receivers between them and the chip.

| | `clk` | `sync` | `x` | `y` | `x_status` | `y_status` |
|---|---|---|---|---|---|---|
| Controller | `uo0` out | `uo1` out | `uo4` out | `uo5` out | `ui3` in | `ui4` in |
| Head | `ui5` in | `ui6` in | `ui7` in | `uio0` in | `uio1` out | `uio2` out |

**Levels:** every output is driven high and low from the load on, so no wire needs a pull-up. At rest the controller has `sync` high, and `clk` low before its first frame and high after every frame. The status lines of the head are low at rest. Inputs must not float: use receivers that give a level without a cable. **Settings:** `clk_hz` (7.3 kHz to 10 MHz, rounded down to 60 MHz / 2n: 4 MHz gives 3.75), `repeat`, `status`, `first`, `kind`, `threads`, `cluster`, `group`.

```python
from quartet.board import Board
import xy2_100 as xy
board = Board()
xy.add_controller(board)                                # repeat=True: the clock never stops, the last frame repeats
xy.add_head(board)                                      # the other end. Here both in one chip
board.plan().apply(link)
port, head = xy.Controller(link), xy.Head(link)
head.set_status(1234, 5678)                             # from the second frame on: the first one has `first`
port.send([(0, 65535), (32768, xy.position18(5)), (xy.command(5, 0x82), 7)])   # (x, y), an int is a position of 16 bits
print(port.receive(3))                                  # one status for each frame sent: [(0, 0), (1234, 5678), (1234, 5678)]
print(head.receive(3))                                  # [(("position", 0), ("position", 65535)), ...]
```

- `Controller.send(frames)` sends each frame once, in order. `Controller.receive(count, kind)` returns the status of each: a number, or None if its fixed bits are wrong. `kind`: `"16"` (01, 16 bits, 00), `"old16"` (11, 16 bits, 00), `"18"` (1, 18 bits, 0) or `"raw"` (20 bits, also for heads that only give a level).
- `Head.receive(count)` returns each axis as `("position", n)`, `("position18", n)`, `("command", (code, parameter))` or `("error", bits)`. `Head.send_status([(x, y), ...], kind)` gives one status to each frame, and the last one stays. The one that already waits in the chip goes before them: after the load it is `first` of `add_head`, (0, 0). `counts()`: frames lost without room, and frames without 20 bits.
- Positions have no sign, 32768 is the centre. sigrok prints 32768 to 65535 as n - 65536. It shows a status without its last bit, `bits >> 1`, and not the first one. It reads 18-bit positions wrong: it takes their low 16 bits for the high ones.

**Resources:** each end 2 threads, 1 line unit, 95 program words, 512 data words. 15 LUTs the controller, 16 the head. With `status=False` the controller is 1 thread, 46 program words, 256 data words.

**Limits at 60 MHz, measured on the model:**
- Controller: 2 MHz without a pause as long as the host sends, and 72,000 frames per second if it also reads each status (host SPI at 8 MHz). Above, CLK waits high between frames. Bursts of 62 frames have no pause up to 7.5 MHz. At 10 MHz CLK waits high 0.5 µs after each frame. The status may come up to one period less 67 ns after the falling edge, 89 with pads: 411 ns at 2 MHz.
- Head: 2 MHz for as long as the host reads. 4 MHz with its clock 1 % off and 10 ns of jitter, 5 MHz without jitter. Data right from 1 ns before the falling edge to 34 ns after it, without pads (Newson: 50 and 100). Status 50 to 85 ns after the edge with the delays of the layout, without pads.
- After a frame of any other length the next good frame is right, and the status one frame later. A few bad ones in a row can take one good frame more. If CLK already runs at the load, the first status can be wrong.
- The ring to send holds 62 frames, the one to receive 63. Stop and start the two threads together.

**Missing:** the Z axis, checks of the meaning of commands, and an answer of the head that depends on the command without the host. 18-bit frames and commands with a wrong parity look like each other: so says XY2-100-E. **Standard:** Newson XY2-100 data sheet, rev. 0703. Raylase SS-III XY2-100-E interface, 2013.
