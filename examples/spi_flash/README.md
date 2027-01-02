# SPI boot flash

Like a W25Q, modes 0 and 3, repeating image of up to 1,024 bytes. Commands: `9Fh 05h 06h 04h 03h 0Bh 02h 20h`. The log keeps 15 reads.

```python
board = Board()
add(board, threads=0, image=boot_bin)
board.plan().apply(link)
SpiFlash(link, thread=0).write_bytes(0x100, b"\x5A\xA5")
```

**Resources:** 1 thread (0 to 2), 1 line unit, 15 LUTs, 427 program words (also the next page), 623 data words.

**Limits at 60 MHz**, with 15.5 ns to MISO and 6.5 from the pins ([slow corner, computed](../../docs/layout.md#outside-the-tile)): `03h` 5 MHz (3.7 in other threads or under 512 bytes), `05h 9Fh 06h 04h` 5.3 (4.8 in other threads), `0Bh 02h` 5.9. Select high 50 ns, select to SCK and back 5 ns, SCK high 18 ns, low 80 ns.

**Unlike the real one:** a `02h` cut inside a byte writes the bytes before. `06h 04h 20h` ignore a whole byte more, not a few bits.

**What stops `03h`:** from A1 to the first bit.
