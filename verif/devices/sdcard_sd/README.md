# Native SD command bus

Run `python verif/devices/sdcard_sd/test_device.py` with the project Python.
Use (clk, cmd) pins in that order. Host drives CLK, idle low here. CMD is shared
push-pull, idle high. Use 3.3 V and 10–100 kΩ pull-ups on CMD and DAT0–3
([S] §3.7.1, [T] §6.6 table 53). Sample MSB first on rising CLK.

- `Transmitter(clk, cmd, hz=400000, ppm=0, jitter_ns=0, seed=1)` clocks
  `await send(data)` (raw bytes) or `await idle(cycles=8)`. Host has the same arguments.
- `await host.command(index, arg=0)` returns an integer, or None for silence.
  Call `await host.idle(74)` at power-up. Bad replies raise ValueError, missing replies TimeoutError.
- `command(index, arg=0)` and `response(index, value)` build bytes. R2 value is CID/CSD bits 127–8.
  `await Receiver(clk, cmd).receive(size=6, timeout_ns=None)` returns raw bytes (17 for R2).
- Start `Card(clk, cmd, reply=None, gap=5, delay_ns=8, jitter_ns=0, seed=1, mode="default").run()`.
  Its outputs move after the falling edge of CLK, and after the rising one with mode="high" ([T] figs 41, 42).
  `reply(index, arg)` returns an integer or None. Default `SDHC()` (RCA 1, configurable rca, cid, csd)
  handles CMD0/2/3/6/7/8/9/10/13/16/55 and ACMD6/13/41/51. See [S] §§4.2, 4.8, 4.10.1.
  Read `card.commands` for (index, arg) pairs and `card.rejected` for malformed bytes.
- Start `Checker(clk, cmd, report, mode="default", power_up=False, commands_only=False, driven=None).run()`.
  End with `check.finish()` and `report.clean()`. Frames are (kind, bytes) in `check.frames`.
  Use commands_only for host-only traces. Optional driven() returns true if anyone drives CMD.

[S] SD Physical Layer Simplified [v6.00](https://academy.cba.mit.edu/classes/networking_communications/SD/SD.pdf).
POWER ≥74 high clocks if enabled (§6.4.1.1), TAIL ≥8 (§4.4), CRC7 (§4.5).
DIR, END, LENGTH, INDEX for 48-bit commands and R1/R1b/R3/R6/R7 or 136-bit R2 (§§4.7.2, 4.9).
VHS and R7 ECHO (§§4.2.2, 4.9.6), OCR reserved bits (figs 4-3/4), R3 ones (§4.9.4),
APP prefix and ACK (§4.3.9.1), ACMD6 WIDTH 0 or 2 (§4.7.4).

[T] SD Physical Layer [v1.10](https://infinitefactors.org/docs/SDA_Physical_Layer_Specification_v1.10.pdf).
[S] omits §4.12 timing values. [T] §§4.12.1, 4.12.4 table 28 count idle clocks.
NID = 5 for CMD2/ACMD41, otherwise NCR 2–64. TURN first two released. NRC/NCC ≥8.
[T] §§6.8–9 tables 55–56, [S] figs 6-10–13. In ident/default/high order, one card,
PERIOD ≥2500/40/20 ns (400 kHz, 25/50 MHz), LOW and HIGH ≥10/10/7 ns,
SETUP ≥5/5/6 ns, HOLD ≥5/5/2 ns, OUT-H ≥0/0/2.5 ns, OUT-V ≤50/14/14 ns.

Fixed timing profile. Assumes addressed commands. No full state or register audit,
continuous-clock polling checks, analog edges, DAT blocks, busy, SPI or UHS.
Set SD_VCD to an absolute path to record identification. Without sigrok-cli, a temporary
adapter replayed rising edges through [sigrok](https://github.com/sigrokproject/libsigrokdecode/blob/71f451443029322d57376214c330b518efd84f88/decoders/sdcard_sd/pd.py).
All 36 payloads matched. It labels CMD7 selection R6 instead of R1b ([S] §4.7.4).
