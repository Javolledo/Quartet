# SPI Controller

Four-wire SPI controller supporting modes 0–3, 8–32 bit words (MSB or LSB first), zero-gap bursts, and a W25Q64 flash driver.

**Pins**: `cs` (default `uio0`), `sck` (`uio1`), `mosi` (`uio2`), `miso` (`ui3`).
**Settings**: `mode` (0–3), `width` (8–32), `lsb` (bool), `div` (2–4096), `mid`.

```python
from quartet.board import Board
from spi import add, Spi, W25Q64

board = Board()
add(board, cluster=0, threads=0, unit=0, group=0, mode=0, div=4)
board.plan().apply(link)
flash = W25Q64(Spi(link, mode=0, width=8))
ident = flash.jedec_id()
flash.page_program(0x001000, b"hello")
data = flash.read(0x001000, 5)
```

**Resources**: 1 thread, 1 line unit, 6 LUTs, 141 program words, 256 data words.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to 15 MHz (8-bit zero-gap burst, limited by 28-clock refill loop) / 30 MHz (16-bit, `div=2`); passes ±100 ppm chip and ±500 ppm target.
**Standard**: Motorola four-wire SPI (modes 0–3) and W25Q64JV §8.2 / §9.6.
