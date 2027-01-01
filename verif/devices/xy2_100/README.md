# XY2-100 and XY2-200

`.venv/bin/python verif/devices/xy2_100/run.py`. In `device.py`, `data` is one pin for each axis (1 to 3: X, Y, Z):
- Controller: `Transmitter(clk, sync, data, timebase, timing, status, data_delay_ns)`, `idle()`, `await send(frames)` (returns the
  `Status` list), `send_bits(syncs, wires)` for wrong patterns. The clock stands low between calls.
- Head: `Receiver(clk, sync, data, status, statuses, timebase, status_delay_ns)`, `run()`, `await receive(n, timeout_ns)`, `frames`.
- `Checker(clk, sync, data, report, timing, status, modes)`: `run()`, `frames`, `statuses`, `check_running()`.
- A frame is a tuple, one `pos16(v)`, `pos18(v)` or `command(code, par)` for each axis. `v` is the raw unsigned field.
- Rates: `XY2_100` (2 MHz, 100k frames/s, default), `XY2_200` (4 MHz), or `Timing(...)`. ppm and jitter: `Timebase`.
- Wires: one "+" wire of each RS-422 pair, push-pull, no pull-ups ([SMC] 10.1: 3.3 to 5 V TIA/EIA-422-B; real pins need line
  drivers and receivers). **Pull CLOCK down** (`chip.pull(name, 0)`) and start `run()` before its first rise.

| Rule `XY-` | Limit | Source |
| :--- | :--- | :--- |
| `PERIOD`, `RUN` | 500 ns ±5 %; the clock never stops | [Newson] SENDCK and pins; [SMC] 10.2; ±5 % is ours |
| `RATE` | 20 periods = 10 us ±1 % | [E1803] appendix B; ±1 % is ours |
| `PHASE` | high and low >= 0.2 period | ours |
| `SETUP`, `HOLD` | SYNC, data: 50 ns before the fall, 100 ns after | [Newson] timing table; [SMC] 10.1 holds 50 ns only |
| `SYNC`, `LENGTH` | SYNC low in bit 20 and in no other | [Newson] SYNC; [SMC] 10.2 to 10.4 |
| `CONTROL` | 001: 16 bits; 1: 18 bits; 111: command; in `modes` | [Newson] DATA; [SMC] 10.4; [E1803] B; [sigrok] (111) |
| `PARITY` | even; odd for 18 bits | [Newson] DATA; [SMC] 10.4; [E1803] B |
| `STATUS-CONTROL`, `-PARITY` | 001 with even parity (3 axes), 011 without | [SMC] 10.5 |
| `STATUS-SETUP`, `-EDGE` | changes while CLOCK is high, 50 ns before the fall | [SMC] 10.5 and [sigrok]; 50 ns is ours |

[Newson]: http://www.newson.be/doc.php?id=XY2-100 (data sheet, revision 0703)
[SMC]: https://novantaphotonics.com/wp-content/uploads/2022/04/SMC-Hardware-Reference-Manual.pdf (1040-0011, appendix F)
[E1803]: https://halaser.eu/manuals/e1803_manual.pdf
[sigrok]: https://github.com/sigrokproject/libsigrokdecode/blob/71f451443029322d57376214c330b518efd84f88/decoders/xy2-100/pd.py

There is no public standard of a standards body: these are vendor documents. Checked by running `pd.py` on a VCD of these two
ends (`sigrok-cli` not installed; a small stand-in for its module): 16-bit positions, commands and status frames agree.
- `pd.py` shows positions as two's complement ([Newson]: offset binary). For 18 bits it drops the two top bits: it shows
  `4 * v` modulo 2^18. It reports a frame at the next rising edge, and no status for the first frame.

Missing: the one-level STATUS of [Newson] (read the wire yourself), meaning of status bits and commands, XY3-100, pairs and volts.
Not seen: wrong values or swapped axes (compare `frames`), a SYNC pulse between two samples, a short group before the first SYNC low.
