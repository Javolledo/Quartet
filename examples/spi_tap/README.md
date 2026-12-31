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

**Resources**: 2 threads, 1 line unit, 16 LUTs, 263 program words, 512–1024 data words.
**Limits**: modes 0, 3; `03h`, `0Bh`. MISO +33–50 ns: 8.8 MHz with an empty table, 4.2 MHz with changes. Select high 1.5 µs. First byte: `delay` over eight bits. Log: last six.
**Part**: W25Q64JV.
