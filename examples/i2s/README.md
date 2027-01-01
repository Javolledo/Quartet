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

For the controller role, call `i2s.add_controller(board, bits=24, slot=32, sck_hz=3_000_000)` and use `i2s.I2sController(link, bits=24, slot=32)`.

**Resources:**
- Target: 1 thread, 1 line unit, 16 LUTs, 129 program words, 256 data words (64-word TX ring, 128-word RX ring).
- Controller: 1 thread, 1 line unit, 8 LUTs, 88 program words, 256 data words.

**Limits at 60 MHz:**
- Target (32- and 16-SCK slots): up to **6.144 MHz** `SCK` (96 kHz, 32-bit slots; 192 kHz, 16-bit slots) and any slower clock, with `SCK` duty cycle from 35 % to 65 % (UM11732) and ±2000 ppm external clock offset.
- Target (shortened slots with `slot=32`): continuous **31-SCK** slots up to **4.608 MHz**; continuous slots of **24 to 30 SCK** up to **3.072 MHz** (`t_dtr` ≤ 216 ns with pads ≤ `0.8 T` = 260 ns, and the 8-bit short word fits in 156 clocks). Faster shortened slots raise `ERR2` and both directions recover on their own once normal slots resume. After a disturbance of any length (1 to 70 SCK in one to five slots, random) both directions are right again after one frame up to 3.072 MHz and after two at 4.608 MHz. At 6.144 MHz it was 8 frames in the worst of 240 cases. A slot of 1 to 5 SCK can also take the frame before it.
- Target edge timing: `WS` and `SD_IN` are sampled one chip clock before `SCK` rises, so receiver hold time is **0 ns** (UM11732 Table 3) and required setup time is **21 ns** (1 chip clock + 4 ns input pad; UM11732 gives 32.6 ns at 6.144 MHz). `SD_OUT` delay from `SCK` rising edge is 50–67 ns (66–83 ns with pads), within `0.8 T` (130 ns at 6.144 MHz).
- Controller: up to 6.0 MHz `SCK` (`DIV = 10` to `4095`). Rates missed by more than 0.5 % raise `ValueError` with the two nearest rates unless `allow_rate_error=True`.
- Latency buffer: 16 stereo frames TX and 32 stereo frames RX in 32-bit slots (32 / 64 in 16-bit slots). On TX underrun, whole stereo frames of silence keep left/right alignment.

**Controller rates at 60 MHz (32-bit slots, `SCK = 64 × fs`):**

| Sample rate | Asked `SCK` | `DIV` | Real `SCK` | Error | Accepted by default |
|---|---|---|---|---|---|
| 32 kHz | 2.048 MHz | 29 | 2.069 MHz | +1.02 % | No (`allow_rate_error=True`) |
| 44.1 kHz | 2.8224 MHz | 21 | 2.857 MHz | +1.23 % | No (`allow_rate_error=True`) |
| 48 kHz | 3.072 MHz | 20 | 3.000 MHz | −2.34 % | No (`allow_rate_error=True`) |
| 96 kHz | 6.144 MHz | 10 | 6.000 MHz | −2.34 % | No (above 6.0 MHz max) |

**What stops it:** the target loop takes 34–37 instructions (136–148 clocks) per 16-bit word at 6.144 MHz (156.25 clocks/word), and 8 MHz host SPI bandwidth limits sustained duplex streaming at 6 MHz.
