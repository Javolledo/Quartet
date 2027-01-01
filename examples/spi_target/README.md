# SPI Target (Register Sensor)

Four-wire SPI target emulating a 64-register LIS3DH sensor (modes 0, 3; 8-bit MSB; read-only `WHO_AM_I` at `0x0F`; 6-bit auto-increment wrap).

**Pins**: `cs` (`ui5`), `sck` (`ui3`), `mosi` (`ui4`), `miso` (`uio0`).
**Settings**: `mode` (0/3), `registers` (optional dict).

```python
from quartet.board import Board
from spi_target import add, SpiSensor

board = Board()
add(board, threads=(0, 1), unit=0, mode=3)
board.plan().apply(link)
sensor = SpiSensor(link, threads=(0, 1))
sensor.write_reg(0x21, 0x5C)
```

**Resources**: 2 threads (1 active, 1 register page), 1 line unit, 12 LUTs, 112 program words, 261 data words.
**Limits (60 MHz)**: 50 kHz to 1.67 MHz (`600 ns` ideal, `1.5 MHz` with pads), CS high >= 50 ns. A0 is sampled at the 8th rising edge (`LU.EV0`); `tV` is ~66 ns (3 clocks + pads, >50 ns 25-series limit). Assumes 12 ns output and 4 ns input pad delays (estimated until final layout).
**Standard**: LIS3DH SPI (pp. 27–29, table 7).
