# JTAG Controller

IEEE 1149.1 JTAG controller supporting TAP reset, IDCODE reads, arbitrary-length IR/DR scans, and multi-device scan chains.

**Pins**: `tck` (`uio0`), `tms` (`uio1`), `tdi` (`uio2`), `tdo` (`ui3`).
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

**Resources**: 1 thread, 1 line unit, 7 LUTs, 45 program words, 256 data words.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to 15 MHz (`div=4`, 66.7 ns >= 55.5 ns `tJCP`; TDO sampled 50 ns after TCK fall, 19 ns margin for a 15 ns TAP). Assumes 12 ns output and 4 ns input pad delays (estimated until final layout). Passes ±100/±1000 ppm.
**Standard**: IEEE 1149.1-2013, MAX V Table 3–41.
