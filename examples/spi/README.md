# SPI Controller

Four-wire SPI controller (modes 0–3, 8–32 bit words, MSB/LSB, zero-gap bursts) plus W25Q64 driver (auto-splits page writes across 256-byte pages).

**Pins**: `cs` (`uio0`), `sck` (`uio1`), `mosi` (`uio2`), `miso` (`ui3`).
**Settings**: `mode` (0–3), `width` (8–32), `lsb`, `div` (2–4096, from 4 on for odd widths above 16), clocks of the chip per SCK period. `mid` (1 to `div` − 1, normally `div` / 2), how many of them belong to its first half. Other values are a `ValueError`.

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

**Resources**: 1 thread, 1 line unit, 6 LUTs, 211 program words, 256 data words.
**Interrupted calls**: a call waits until the transfer of the call before has ended, also if the computer interrupted that one, and then begins with a new selection. If the thread was stopped with `RUN` in the middle of a transfer, CS goes high when it starts again. If the thread does not answer, because it is stopped or its line unit is off, a call raises `SpiError` after twice the time that its work can take, and 5 ms at least. After an interrupted `page_program()` or `sector_erase()`, call `wait_ready()` before you read: a busy flash does not answer.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to **15 MHz** (`div=4`, 28 ns margin with 6 ns W25Q64, widths 8–32) for real parts; **30 MHz** (`div=2`, 16/32-bit, <1 ns after pads) ideal only. Assumes 12 ns output and 4 ns input pad delays (estimated until final layout).
**Standard**: Motorola SPI, W25Q64JV §8.2/§9.6.
