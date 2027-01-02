# Devices on a clock and data wires

The chip as a device that a board has, and as the one that talks to it. The controllers are `examples/spi` and
`examples/i2c` with other settings. NES pad, SSI encoder, AD7920 and MAX7219 are one program (`shift.s`, 53 words) with
other tables, and one eFPGA configuration (`shift.v`, 7 of 16 LUTs), which the SD card uses too. MAX7219 has its own,
`max7219.v` (4 LUTs), because its bits do not depend on LOAD.
Own lines: code lines (no comments) that only this protocol has. Resources: threads / line units / LUTs / program words.

| Protocol | Role | Rates judged | Judge (sigrok) | Own lines | Resources |
|---|---|---|---|---|---|
| NES gamepad | pad | 83 kHz, 1 MHz | spi + nes_gamepad | 11 | 1/1/7/53 |
| | console | 83 kHz | spi + nes_gamepad | 5 | 1/1/6/214 |
| SSI, 8-31 bits | encoder | 100 kHz, 1 MHz | spi, 26-bit words | 23, and 28 in `shift.s` | 1/1/7/53 |
| | reader | 500 kHz | spi, 26-bit words | 15 | 1/1/6/214 |
| AD7920 | converter | 2, 4 MHz | spi + ad79x0 | 10 | 1/1/7/53 |
| | reader | 2 MHz | spi + ad79x0 | 13 | 1/1/6/214 |
| MAX7219 | display | 1, 4 MHz | spi + max7219 | 21 | 1/1/4/53 |
| | driver | 1 MHz | spi + max7219 | 8 | 1/1/6/214 |
| SD card, SPI mode | card | 0.4, 2 MHz | spi + sdcard_spi | 321 (new program) | 1/1/7/253 |
| | host | 2 MHz | spi + sdcard_spi | 99 | 1/1/6/214 |
| EDID over DDC | monitor | 100, 400 kbit/s | i2c + edid | 30 | 1/0/0/217 |
| | reader | 100 kbit/s | i2c + edid | 12 | 1/0/0/256 |
| MCP23008 | expander | 100, 400 kbit/s | i2c + mcp230xx | 64 | 2/0/0/254 |
| | driver | 100 kbit/s | i2c + mcp230xx | 17 | 1/0/0/256 |
| SMBus with PEC | device | 100 kHz | i2c, PEC by crccheck | 181 (new program) | 1/0/0/144 |
| | controller | 100 kHz | i2c, PEC by crccheck | 19 | 1/0/0/256 |

Shared by the shift devices: `ShiftDevice` (46 lines), `shift.s` (63) and `shift.v` (12). By the SPI controllers:
`SpiRole` (8). The tests run with two busy neighbours, except five short ones of errors, and with the chip at +100 ppm
and the other side at -100 ppm (except SD host to SD card: both are this chip). On the RTL: at least one test of each
role but the EDID reader.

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

Where the chip does not keep a number or a rule of the data sheet. Times without the pads, which add up to 22 ns.

| Device | Data sheet | This chip | Where it does not hurt |
|---|---|---|---|
| AD7920, first zero after /CS (t3) | 22 ns at most | 33 to 50 ns: an input is seen two clocks late | If the controller reads that zero at the first fall of SCLK, 75 ns or more after /CS, or drops it, as it has no data |
| AD7920, bit after the fall of SCLK (t4) | 40 ns at most | 50 to 67 ns | SCLK up to 4 MHz, read at the next edge (125 ns) |
| AD7920, /CS high between frames | 50 ns | 500 ns | Most software controllers |
| AD7920, the code | taken at the fall of /CS | the one set before the frame before ended | A slow signal. Else read twice |
| AD7920 as the device | goes to power-down | is always awake: the frame that wakes it up has a code | The controller drops that frame |
| MAX7219, LOAD to the next rise of CLK | 50 ns | 200 ns | CLK up to 2.5 MHz, or a pause after LOAD |
| MCP23008, pins after a write | 0.5 us | 5 us | LEDs, keys, relays |
| SD card, CRC7 of the commands | checked for CMD0 and CMD8 | never checked | Short wires |
| SD card, ACMD41 without CMD8 | never ready | gets ready | A host of version 2 sends CMD8 |

- MAX7219: no DOUT (last of a chain). SSI: no repeat of a word for multi-turn readers.
- SD card: two blocks of 512 bytes (771 data words with the spare buffer), high capacity; CMD0, 8, 13, 16, 17, 24, 55, 41,
  58, 59 only. No CMD9 or CMD10: an operating system will not mount it. It checks CRC16 only after CMD59. The host stores
  the CRC16 of a block to send. A block is stored before the host has read the whole data response, so the select may go
  up at any moment after it. `sdcard_spi` follows one block per capture and no CRC: `spi` judges every byte.
- SD host: cards of version 2, of standard and high capacity. It asks with CMD13 after each write.
- EDID: a controller can write it. 128 bytes and no segment pointer (DDC, not E-DDC). The reader reads the first block only.
- MCP23008: GP0-GP5 only, no interrupts or pull-ups.
- SMBus device: words and the low byte of a read only, no clock stretching or spike filter; a write without PEC is not
  stored. It lets go of the bus when SCL has been low for 25 to 26 ms. The controller gives up after 30 ms.
- MCP23017 does not fit: 16 pins; beside SDA and SCL the chip has 6 bidirectional ones.
- sigrok `ssi32` is not the SSI of encoders (it is a protocol with CTRL and ACK words over SPI), so `spi` judges SSI.

## Waits for a judge (only our code reads it)
The SD card's error paths (wrong CRC16, unknown command, missing block, HCS = 0, select up while busy) and read plus
write in one session. The time limits: SMBus 25 to 35 ms, and those of the SD host, which a pretended card tries.
