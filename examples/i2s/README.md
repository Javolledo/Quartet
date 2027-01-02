# I2S audio

Full-duplex I2S (NXP/Philips UM11732) in two roles: target (external `SCK` and `WS`) and controller (the chip drives `SCK` and `WS`). Supports 16-, 24- and 32-bit two's complement stereo samples in 32-bit slots, 24-bit samples in 24-bit slots (target), and 16-bit samples in 16-bit slots. Ring buffers in the thread's data page let the host pause for several stereo frames without losing a sample; on receive overflow, whole stereo frames are dropped so left/right alignment is never broken. Every `WS` edge realigns both directions, and stopping/restarting `RUN` mid-frame realigns cleanly.

```python
from quartet.board import Board
import i2s

board = Board()
i2s.add(board, bits=24, slot=32, tx_preload=initial_frames)
board.plan().apply(link)

port = i2s.I2sTarget(link, bits=24, slot=32)
port.send(more_frames)
received = port.receive(16)
```

For the controller role, call `i2s.add_controller(board, bits=24, slot=32, sck_hz=3_072_000)` and use `i2s.I2sController(link, bits=24, slot=32)`.

**Resources:**
- Target: 1 thread, 1 line unit, 16 LUTs, 132 program words, 256 data words (64-word TX ring, 128-word RX ring).
- Controller: 1 thread, 1 line unit, 14 LUTs, 97 program words, 256 data words.

**Limits at 60 MHz:**
- Target (32- and 16-SCK slots): up to **6.144 MHz** `SCK` (96 kHz, 32-bit slots; 192 kHz, 16-bit slots) and any slower clock, with `SCK` duty cycle from 35 % to 65 % (UM11732) and ±2000 ppm external clock offset.
- Target (shortened slots with `slot=32`): continuous **31-SCK** slots up to **4.608 MHz**; continuous slots of **24 to 30 SCK** up to **3.072 MHz** (`t_dtr` ≤ 222 ns with pads ≤ `0.8 T` = 260 ns, and the 8-bit short word fits in 156 clocks). Faster shortened slots raise `ERR2` and both directions recover on their own once normal slots resume. After a disturbance of any length (1 to 70 SCK in one to five slots, random) both directions are right again after one frame up to 4.608 MHz. At 6.144 MHz it was 3 frames in the worst of 1040 cases. A slot of 1 to 5 SCK can also take the frame before it.
- Target edge timing: `WS` and `SD_IN` are sampled one chip clock before `SCK` rises, so receiver hold time is **0 ns** (UM11732 Table 3) and required setup time is **23 ns** (1 chip clock + 6.5 ns input pad, slow corner; UM11732 gives 32.6 ns at 6.144 MHz). `SD_OUT` delay from `SCK` rising edge is 50–67 ns (72–89 ns with pads), within `0.8 T` (130 ns at 6.144 MHz).
- Controller: up to 5.714 MHz `SCK` with the fractional-N divider (`TXSYNC` + `restart` at `MID = 0`, 1 chip clock = **16.7 ns** peak-to-peak jitter) and up to 6.0 MHz with a plain integer divider (0 ns jitter; pass `fractional=False` to force plain `DIV`, which refuses > 0.5 % error unless `allow_rate_error=True`).
- Latency buffer: 16 stereo frames TX and 32 stereo frames RX in 32-bit slots (32 / 64 in 16-bit slots). On TX underrun, whole stereo frames of silence keep left/right alignment.

**Controller rates at 60 MHz (fractional-N divider, 16.7 ns peak-to-peak jitter):**

| Sample rate | Slot | Asked `SCK` | Period (clocks) | Steady error | Jitter |
|---|---|---|---|---|---|
| 32 kHz | 32 | 2.048 MHz | 29–30 (`DIV=14`) | 0 ppm | 16.7 ns |
| 44.1 kHz | 32 | 2.8224 MHz | 21–22 (`DIV=10`) | 0 ppm | 16.7 ns |
| 48 kHz | 32 | 3.072 MHz | 19–20 (`DIV=9`) | 0 ppm | 16.7 ns |
| 32 kHz | 16 | 1.024 MHz | 58–59 (`DIV=29`) | 0 ppm | 16.7 ns |
| 44.1 kHz | 16 | 1.4112 MHz | 42–43 (`DIV=21`) | 0 ppm | 16.7 ns |
| 48 kHz | 16 | 1.536 MHz | 39–40 (`DIV=19`) | 0 ppm | 16.7 ns |
| 96 kHz | 32 | 6.144 MHz | — | Refused (above 6.0 MHz max) | — |

**Deadlines.** The next word has to be in `TXD` before the word that goes out ends, and a received word has to be read before the next one is complete. Clocks left in the worst turn, with the external clock in every place against the turns of the thread:

| Role | Case | Clocks of a word | Left for `TXD` | Left for `RXD` |
|---|---|---|---|---|
| Target | 6.144 MHz, slots of 32 or 16 | 155–157 | 22 | 23 |
| Target | 4.608 MHz, slots of 31 | 195 | 29 | 70 |
| Target | 3.072 MHz, slots of 24 to 30 | 156 and more | 97 | 38 |
| Controller | 6.0 MHz, no fraction | 160 | 32 | 20 |
| Controller | 5.46 to 5.714 MHz, with a fraction | 168 or 176 | 24 | 12 |

The first row is counted on all paths of the program (`quartet.timing`, full slots). The simulation never came nearer than 70 and 24. The others are the smallest of a sweep on the model. The controller has the least time for `TXD` in the second word after a start (slots of 16; 24 is at 5.5 MHz). After the first words 51 and 52 are left. `test_every_turn` and `test_controller_top_rates` go to these places.

**What stops it:** the target loop takes 33–38 instructions (132–152 clocks) per 16-bit word at 6.144 MHz (156.25 clocks/word), and 8 MHz host SPI bandwidth limits sustained duplex streaming at 6 MHz.
