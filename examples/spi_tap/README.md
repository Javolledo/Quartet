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

**Resources**: 2 threads, 1 line unit, 16 LUTs, 281 program words, 512–1024 data words.
**Limits**: modes 0, 3; `03h`, `0Bh`. MISO +33–50 ns. Empty table: transparent to 8.8 MHz. Patch, log, trigger: 4.2 MHz. Faster, the log is not valid, and `log()` says so in most cases, not in all. Select high 1.5 µs, also after a cut byte. `delay` 40 clocks; first byte, `bit` SCK periods + 90. Log: last six. The time of a command after a cut one can be 0.7 µs late.
**Part**: W25Q64JV.
