# SPI Controller

Four-wire SPI controller (modes 0–3, 8–32 bit words, MSB/LSB, zero-gap bursts) plus W25Q64 driver (auto-splits page writes across 256-byte pages).

**Pins**: `cs` (`uio0`), `sck` (`uio1`), `mosi` (`uio2`), `miso` (`ui3`).
**Settings**: `mode` (0–3), `width` (8–32), `lsb`, `div` (2–4096), `mid`.

```python
from quartet.board import Board
from spi import add, Spi, W25Q64

board = Board()
add(board, cluster=0, threads=0, unit=0, group=0, mode=0, div=4)
board.plan().apply(link)
flash = W25Q64(Spi(link, mode=0, width=8))
flash.page_program(0x0010F0, b"hello!")
data = flash.read(0x0010F0, 6)
```

**Resources**: 1 thread, 1 line unit, 6 LUTs, 201 program words, 256 data words.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to **15 MHz** (`div=4`, 28 ns margin with 6 ns W25Q64, widths 8–32) for real parts; **30 MHz** (`div=2`, 16/32-bit, <1 ns after pads) ideal only. Assumes 12 ns output and 4 ns input pad delays (estimated until final layout).
**Standard**: Motorola SPI, W25Q64JV §8.2/§9.6.
