# SPI sensor

A target with 64 registers like a LIS3DH: modes 0 and 3, `WHO_AM_I` at `0Fh`, bursts with or without increment.

```python
board = Board()
add(board, threads=(0, 1), mode=3, registers={0x28: 0x12})
board.plan().apply(link)
SpiSensor(link, threads=(0, 1)).write_reg(0x21, 0x5C)
```

One thread runs. With `threads=0` all data is in its page.

**Resources:** 1 thread, 1 line unit, 16 LUTs, 219 program words, 192 data words.

**Limits at 60 MHz**, with 15.5 ns to MISO and 6.5 from the pins ([slow corner, computed](../../docs/layout.md#outside-the-tile)): 5 MHz in thread 0, 4.3 MHz in others, and any slower clock. Select high 35 ns, select to SCK 5 ns and back 20 ns, SCK high 18 ns, low 80 ns. MISO is free three clocks after the select rises: 52 ns at the chip, 74 with those pins. A LIS3DH takes 50, so on a shared bus the next select has to wait that long.

**What stops it:** the way from A1 to the first data bit, and the instructions between two transfers. A0 comes too late, so the thread queues both registers with their bits interleaved, and the line unit picks.
