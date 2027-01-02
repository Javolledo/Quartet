# JTAG Controller

IEEE 1149.1 JTAG controller supporting TAP reset, IDCODE reads, arbitrary-length IR/DR scans, and multi-device scan chains.

**Pins**: `tck` (`uio0`), `tms` (`uio1`), `tdi` (`uio2`), `tdo` (`ui3`).
**Settings**: `div` (4–4096), clocks of the chip per TCK period. `mid` (2 to `div` − 2, normally `div` / 2), how many of them TCK is low. Other values are a `ValueError`.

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

**Resources**: 1 thread, 1 line unit, 7 LUTs, 54 program words, 256 data words.
**Not here**: TRST (`reset()` uses TMS), and a pause inside a scan.
**Interrupted calls**: a call waits until the scan of the call before has ended, also if the computer interrupted that one. If a scan was cut (the thread was stopped with `RUN`, or a scan of more than 1,969 bits was interrupted), the TAP is in an unknown state: the next scan raises `JtagError` until you call `reset()`. If the thread does not answer, because it is stopped or its line unit is off, a call raises `JtagError` after twice the time that its work can take, and 5 ms at least.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to 15 MHz (`div=4`, 66.7 ns >= 55.5 ns `tJCP`; TDO sampled 50 ns after TCK fall, 13 ns margin for a 15 ns TAP). Counted outside the chip: 15.5 ns out and 6.5 in, [computed for the slow corner](../../docs/layout.md#outside-the-tile), not measured. Passes ±100/±1000 ppm.
**Standard**: IEEE 1149.1-2013, MAX V Table 3–41.
