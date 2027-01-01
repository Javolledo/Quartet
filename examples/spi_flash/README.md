# SPI Boot Flash

W25Q-compatible boot flash (modes 0, 3) with a power-of-two RAM image up to **1024 B** (512 words), O(1) wrap, live patching, and 16-entry read log. Commands: `9Fh`, `05h` (clears `BUSY` with CS low), `06h`, `04h`, `03h`, `0Bh`, `02h` (`&=`, 256 B wrap), `20h` (sector 0, `A23..12=0`).

**Pins**: `cs` (`ui5`), `sck` (`ui3`), `mosi` (`ui4`), `miso` (`uio0`).
**Settings**: `mode` (0/3), `image`, `image_words` (pow2, 16–512), `busy_clocks` (0–32767).

```python
from quartet.board import Board
from spi_flash import add, SpiFlash

board = Board()
add(board, threads=0, unit=0, image=boot_bin)
board.plan().apply(link)
flash = SpiFlash(link, thread=0)
flash.write_bytes(0x100, b"\x5A\xA5")
```

**Resources**: 1 thread, 1 line unit, 14 LUTs, 256 program words, 544 data words (1024 B).
**Limits (60 MHz)**: `03h`/`05h`/`9Fh` 1.67 MHz (`1.5 MHz` with pads); `0Bh` 5.56 MHz (`5.0 MHz` with pads); `02h` 5.0 MHz; CS high >= 300 ns after read (50 ns after WREN/WRDI); `tV` ~66 ns. Assumes 12 ns output and 4 ns input pad delays (estimated until final layout).
**Standard**: W25Q64JV §8.2/§9.6.
