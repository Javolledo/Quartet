# SWD Host

ADIv5.2 Serial Wire Debug host supporting JTAG-to-SWD switch (`0xE79E`), line reset, DPIDR, DP/AP reads and writes, WAIT/FAULT handling, and parity verification.

**Pins**: `swclk` (default `uio0`), `swdio` (`uio1`, bidirectional via pin matrix neighbour enable).
**Settings**: `div` (2–4096), `mid`.

```python
from quartet.board import Board
from swd import add, Swd

board = Board()
add(board, cluster=0, threads=0, unit=0, group=0, div=4)
board.plan().apply(link)
s = Swd(link, thread=0)
dpidr = s.connect(switch=True)
s.write_dp(4, 0x50000000)
stat = s.read_dp(4)
```

**Resources**: 1 thread, 1 line unit, 7 LUTs, 133 program words, 256 data words.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`, 34.1 µs phase) to 30 MHz (`div=2`, 16.7 ns phase; `div=1` violates the 10 ns `PULSE` minimum); passes ±100 ppm chip and ±500 ppm target.
**Standard**: Arm ADIv5.2 (IHI 0031D B1/B2/B4/B5), Microchip Table 41-57, Infineon Table D-1.
