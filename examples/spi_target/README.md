# SPI Target (Register Sensor)

Four-wire SPI target emulating a 64-register LIS3DH sensor in modes 0 and 3 (8-bit MSB first, read-only `WHO_AM_I` at `0x0F`, auto-increment with 6-bit address wrap).

**Pins**: `cs` (default `ui5`), `sck` (`ui3`), `mosi` (`ui4`), `miso` (`uio0`, tristated while deselected).
**Settings**: `mode` (0 or 3), `registers` (optional initial dict).

```python
from quartet.board import Board
from spi_target import add, SpiSensor

board = Board()
add(board, cluster=0, threads=0, unit=0, group=0, mode=3)
board.plan().apply(link)
sensor = SpiSensor(link, thread=0)
sensor.write_reg(0x21, 0x5C)
val = sensor.read_reg(0x20)
count = sensor.transactions()
```

**Resources**: 1 thread, 1 line unit, 7 LUTs, 62 program words, 66 data words.
**Limits (60 MHz)**: 50 kHz (tested) to 1.2 MHz (834 ns period, limited by the 22–25 clock half-cycle turnaround from command `RXF` to `LU.TXD`); passes ±100 ppm chip and ±500 ppm controller.
**Standard**: LIS3DH four-wire SPI (pp. 27–29, table 7, figure 3).
