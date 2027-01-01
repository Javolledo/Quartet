# SPI boot flash

Like a W25Q, modes 0 and 3, with an image of up to 1,024 bytes that repeats. Commands: `9Fh 05h 06h 04h 03h 0Bh 02h 20h`. The log keeps the last 15 reads.

```python
board = Board()
add(board, threads=0, image=boot_bin)
board.plan().apply(link)
SpiFlash(link, thread=0).write_bytes(0x100, b"\x5A\xA5")
```

**Resources:** 1 thread (0 to 2), 1 line unit, 15 LUTs, 363 program words (also the page of the next thread), 623 data words.

**Limits at 60 MHz**, with 12 ns to MISO and 4 ns from the pins: `03h` 5 MHz (3.7 in other threads or under 512 bytes), `05h 9Fh` 5.3 MHz, `0Bh 02h` 5.9 MHz. Select high: 50 ns, and 150 ns after a write.

**What stops it:** in `03h`, the way from A1 to the first bit: both bytes are queued interleaved, and A0 picks. In `0Bh`, 19 instructions for each first byte.
