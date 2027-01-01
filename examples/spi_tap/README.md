# SPI flash tap

Sits in the MISO wire between a controller and its flash. Changes bytes on the fly, logs commands, gives a pulse at an exact clock.

**Pins**: `cs` `ui5`, `sck` `ui3`, `mosi` `ui4` (listen only), `miso_in` `ui6`, `miso_out` `uio0`, `trigger` `uo4`.
**Settings**: `size`, `pages` (2 to 4: more ranges).

```python
from quartet.board import Board
from spi_tap import add, Tap

board = Board()
add(board, pages=4)
board.plan().apply(link)
tap = Tap(link, pages=4)
tap.patch([(0x1000, b"\x12\x34"), (0x2345, b"\xff")])
tap.trigger(0x1001, bit=7, delay=600, width=60)
commands, lost = tap.log()
tap.check()
```

**Resources**: 2 threads, 1 line unit, 16 LUTs, 328 program words, 512–1024 data words.
**Limits**: modes 0, 3; `03h`, `0Bh`. Select 5 ns from SCK, both ends. MOSI setup 17 ns. MISO +33–50 ns at the chip, and up to 22 ns more with the pads ([slow corner, computed](../../docs/layout.md#outside-the-tile)). Empty table: transparent to 6 MHz. Patch, log, trigger: 4.2 MHz. Faster, `log()` is wrong, and mostly says so. Select high 1.5 µs. `delay` 40 clocks; first byte, `bit` SCK periods + 90. Log: last six. Time after a cut command: up to 0.7 µs late. During a pulse, commands cut 1–3 bits after the address can log it wrong.
**Part**: W25Q64JV.
