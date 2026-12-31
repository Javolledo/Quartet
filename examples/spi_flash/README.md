# SPI Boot Flash

W25Q-compatible boot flash (modes 0, 3) with up to **1984 bytes** (992 words) of RAM, address wrap, live host patching, and a 16-entry read log. Commands: `9Fh`, `05h`, `06h`, `04h`, `03h`, `0Bh` (8 dummy clocks), `02h` (one-to-zero, 256 B wrap), `20h`, with configurable BUSY time.

**Pins**: `cs` (`ui5`), `sck` (`ui3`), `mosi` (`ui4`), `miso` (`uio0`).
**Settings**: `mode` (0 or 3), `image` (bytes), `image_words` (default 992), `busy_clocks` (0–32767).

```python
from quartet.board import Board
from spi_flash import add, SpiFlash

board = Board()
add(board, threads=0, unit=0, image=boot_bin)
board.plan().apply(link)
flash = SpiFlash(link, thread=0)
flash.write_bytes(0x100, b"\x5A\xA5")
count, addrs = flash.read_log()
```

**Resources**: 1 thread, 1 line unit, 14 LUTs, 254 program words, 1024 data words (1984 B).
**Limits (60 MHz)**: `03h` 1.67 MHz (`600 ns`, 1-bit-early lookup + wrap); `0Bh` 5.56 MHz (`180 ns`, address decode inside 8 dummy clocks; 6.25 MHz even-aligned).
**Standard**: W25Q64JV §8.2.
