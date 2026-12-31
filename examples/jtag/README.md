# JTAG Controller

IEEE 1149.1 JTAG controller supporting TAP reset, IDCODE reads, arbitrary-length IR and DR scans, and multi-device scan chains.

**Pins**: `tck` (default `uio0`), `tms` (`uio1`), `tdi` (`uio2`), `tdo` (`ui3`).
**Settings**: `div` (4–4096), `mid`.

```python
from quartet.board import Board
from jtag import add, Jtag

board = Board()
add(board, cluster=0, threads=0, unit=0, group=0, div=4)
board.plan().apply(link)
j = Jtag(link, thread=0)
ids = j.read_idcodes(2)
j.scan_ir((2 << 4) | 2, 9)
val = j.scan_dr(0xBA123, 20)
```

**Resources**: 1 thread, 1 line unit, 7 LUTs, 42 program words, 256 data words.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to 15 MHz (`div=4`, 66.7 ns period; `div=3` violates the 55.5 ns `tJCP` minimum); passes ±100 ppm chip and ±1000 ppm TAP.
**Standard**: IEEE Std 1149.1-2013 (16-state TAP) with MAX V Table 3–41 timing profile.
