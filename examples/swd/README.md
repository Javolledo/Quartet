# SWD Host

ADIv5.2 Serial Wire Debug host supporting JTAG-to-SWD switch (`0xE79E`), line reset, DPIDR, DP/AP reads and writes, WAIT/FAULT, and parity.

**Pins**: `swclk` (`uio0`), `swdio` (`uio1`, neighbour enable).
**Settings**: `div` (2–4096), clocks of the chip per SWCLK period. `mid` (1 to `div` − 1, normally `div` / 2), how many of them SWCLK is low. Other values, and an `addr` that is not 0, 4, 8 or 12, are a `ValueError`.

```python
from quartet.board import Board
from swd import add, Swd

board = Board()
add(board, cluster=0, threads=0, unit=0, group=0, div=4)
board.plan().apply(link)
s = Swd(link, thread=0)
dpidr = s.connect(switch=True)
s.write_dp(4, 0x50000000)
```

**Resources**: 1 thread, 1 line unit, 7 LUTs, 143 program words, 256 data words.
**Connecting**: `connect()` also works if the target has ORUNDETECT set, and repeats what the target answers with WAIT, up to 100 times.
**Interrupted calls**: a call waits until the transfer of the call before has ended, also if the computer interrupted that one. If the thread was stopped with `RUN` in the middle of a transfer, it first releases SWDIO for 49 clocks, so that the target can finish, and the next transfer raises `SwdError` until you call `connect()`. A write that was cut like this may have reached the target. If the thread does not answer, because it is stopped or its line unit is off, a call raises `SwdError` after twice the time that its work can take, and 5 ms at least.
**Limits (60 MHz)**: 14.65 kHz (`div=4096`) to **15 MHz** (`div=4`, 34 ns margin) for real targets, and **30 MHz** (`div=2`, <1 ns after pads) for an ideal target (`div=1` violates 10 ns `PULSE`). Assumes 12 ns output and 4 ns input pad delays (estimated until final layout). Passes ±100/±500 ppm.
**Standard**: Arm ADIv5.2 (IHI 0031D B1–B5).
