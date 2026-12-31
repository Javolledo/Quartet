# SPI Target (Register Sensor)

Four-wire SPI target emulating a 64-register LIS3DH sensor in modes 0 and 3 (8-bit MSB first, read-only `WHO_AM_I` at `0x0F`, auto-increment with 6-bit wrap).

**Pins**: `cs` (`ui5`), `sck` (`ui3`), `mosi` (`ui4`), `miso` (`uio0`).
**Settings**: `mode` (0 or 3), `registers` (optional dict).

```python
from quartet.board import Board
from spi_target import add, SpiSensor

board = Board()
add(board, threads=(0, 1), unit=0, mode=3)
board.plan().apply(link)
sensor = SpiSensor(link, threads=(0, 1))
sensor.write_reg(0x21, 0x5C)
val = sensor.read_reg(0x20)
```

**Resources**: 2 threads, 1 line unit, 11 LUTs, 103 program words, 259 data words.
**Limits (60 MHz)**: 50 kHz to 3.0 MHz (`334 ns`). The eFPGA cuts the 7-bit command prefix so two threads look up even/odd registers in parallel; stopped at 3.0 MHz by the 26–29 clock path vs 1.5 SCK cycles (30 clocks). Passes ±100/±500 ppm.
**Standard**: LIS3DH four-wire SPI (pp. 27–29, table 7, figure 3).
