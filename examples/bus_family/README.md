# Devices on a clock and data wires

The chip as a device that a board has, and as the one that talks to it. The controllers are `examples/spi` and
`examples/i2c` with other settings. NES pad, SSI encoder, AD7920 and MAX7219 are one program (`shift.s`, 49 words) and
one eFPGA configuration (`shift.v`, 7 of 16 LUTs) with other tables; the SD card uses `shift.v` too.
Own lines: code lines (no comments) that only this protocol has. Resources: threads / line units / LUTs / program words.

| Protocol | Role | Rates judged | Judge (sigrok) | Own lines | Resources |
|---|---|---|---|---|---|
| NES gamepad | pad | 83 kHz, 1 MHz | spi + nes_gamepad | 11 | 1/1/7/49 |
| | console | 83 kHz | spi + nes_gamepad | 5 | 1/1/6/211 |
| SSI, 8-31 bits | encoder | 100 kHz, 1 MHz | spi, 26-bit words | 23, and 23 in `shift.s` | 1/1/7/49 |
| | reader | 500 kHz | spi, 26-bit words | 10 | 1/1/6/211 |
| AD7920 | converter | 2, 4 MHz | spi + ad79x0 | 10 | 1/1/7/49 |
| | reader | 2 MHz | spi + ad79x0 | 4 | 1/1/6/211 |
| MAX7219 | display | 1, 4 MHz | spi + max7219 | 9 | 1/1/7/49 |
| | driver | 1 MHz | spi + max7219 | 8 | 1/1/6/211 |
| SD card, SPI mode | card | 0.4, 2 MHz | spi + sdcard_spi | 282 (new program) | 1/1/7/219 |
| | host | 2 MHz | spi + sdcard_spi | 75 | 1/1/6/211 |
| EDID over DDC | monitor | 100, 400 kbit/s | i2c + edid | 30 | 1/0/0/189 |
| | reader | 100 kbit/s | i2c + edid | 12 | 1/0/0/254 |
| MCP23008 | expander | 100, 400 kbit/s | i2c + mcp230xx | 55 | 2/0/0/230 |
| | driver | 100 kbit/s | i2c + mcp230xx | 17 | 1/0/0/254 |
| SMBus with PEC | device | 100 kHz | i2c, PEC by crccheck | 167 (new program) | 1/0/0/132 |
| | controller | 100 kHz | i2c, PEC by crccheck | 18 | 1/0/0/254 |

Shared by the shift devices: `ShiftDevice` (44 lines), `shift.s` (58) and `shift.v` (12). By the SPI controllers:
`SpiRole` (8). All tests run with two busy neighbours, the chip at +100 ppm and the other side at -100 ppm (except
SD host to SD card: both are this chip). On the RTL: pad, encoder, converter, display, SD block write, SMBus device.

```python
from quartet.board import Board
import bus_family as bus

board = Board()
bus.SsiEncoder.add(board, bits=25)          # CLK uio1, DATA uio3
board.plan().apply(link)
bus.SsiEncoder(link, bits=25).set_position(123456)
```
```
.venv/bin/python verif/bench/run.py examples/bus_family          # CHIP=rtl CLUSTERS=2 for the RTL
verif/sigrok/sim_build/venv/bin/pip install crccheck
verif/sigrok/sim_build/venv/bin/python -B examples/bus_family/sigrok_cases.py --bad
```

## Limits, and what does not fit
- Shift devices: the next word is armed when a frame ends, so the AD7920 gives the code set before the last frame
  ended, not the one at /CS fall. MAX7219: no DOUT (last of a chain). SSI: no repeat of a word for multi-turn readers.
- SD card: two blocks of 512 bytes (771 data words with the spare buffer); CMD0, 8, 16, 17, 24, 55, 41, 58 only. No
  CMD9 or CMD10: an operating system will not mount it. No check of CRC7. The CRC16 of a block that the card sends is
  stored by the host computer. `sdcard_spi` follows one block per capture and checks no CRC: `spi` judges every byte.
- EDID: a controller can write it. MCP23008: GP0-GP5 only, no interrupts or pull-ups; a controller write of GPIO
  between the port thread's check and its write can be lost.
- SMBus device: words and the low byte of a read only, no clock stretching, spike filter or timeout; a write without
  PEC is not stored.
- MCP23017 does not fit: 16 pins; beside SDA and SCL the chip has 6 bidirectional ones.
- sigrok `ssi32` is not the SSI of encoders (it is a protocol with CTRL and ACK words over SPI), so `spi` judges SSI.
## Waits for a judge (only our code reads it)
The SD card's error paths (wrong CRC16, unknown command, missing block) and read plus write in one session.
