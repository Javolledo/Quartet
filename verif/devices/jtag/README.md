# JTAG scan chain

```sh
.venv/bin/python verif/devices/jtag/run.py
```

Give Controller and each Tap separate Timebase instances and pins ordered
TCK, TMS, TDI, TDO. Wire one TAP's TDO to the next TDI. Start each Tap.run
and a passive Checker.run on the endpoints. Pass `tdo_driven` (a signal
handle or callable reporting whether TDO is driven) to verify high-impedance
release outside Shift even when the driven bit matches the bus pull, or when
TDO is never released or driven in non-Shift states. Controller.reset applies
five ones then zero. Controller.scan starts and ends in Idle. The least
significant bits go to the TAP closest to TDO. Checker.scans contains
(ir/dr, bit count, incoming, outgoing) at Update, including scans split by
Pause.

The 16-state TAP follows IEEE Std 1149.1-2013 and Altera MAX V Device
Handbook (Chapter 8, *IEEE 1149.1 (JTAG) Boundary-Scan Testing*). TMS and
TDI are sampled on rising TCK. Capture and shift execute on the rising edge
leaving their state. The falling edge in Update commits the instruction or
user data. TDO is launched on falling edges and released outside Shift.
Instruction codes are local choices. 1 selects a 32-bit IDCODE on reset, 2
selects the writable data register, all ones and other unsupported codes
select one-bit BYPASS. Capture-IR returns low bits 01. Test reset leaves
user data intact.

## Checks

Altera/Intel *MAX V Device Handbook*, Chapter 3 (*DC and Switching
Characteristics for MAX V Devices*, Table 3–41, 3.3 V LVTTL/LVCMOS)
supplies this timing profile (not directly opened during review; numbers
unconfirmed). All times in ns. Every row has an isolated Report.expect in
negatives.

| Rule | Limit and source | Negative stimulus |
|---|---|---|
| PERIOD | Rising to rising ≥55.5 tJCP | 55 |
| LOW | Low ≥20 tJCL | 19 |
| HIGH | High ≥20 tJCH | 19 |
| TMS-S | TMS setup ≥8 tJPSU | 7 |
| TMS-H | TMS hold ≥10 tJPH | 3 |
| TDI-S | TDI setup ≥8 tJPSU | 7 |
| TDI-H | TDI hold ≥10 tJPH | 3 |
| TDO | Change or enable in Shift ≤15 after falling edge, tJPCO, tJPZX | 16 |
| TDO-Z | Release ≤15 after falling edge leaving Shift (tJPXZ); undriven outside Shift | 16, never released, or driven outside Shift |
| IR-CAP | Capture-IR low two bits 01 (LSB 1, bit 1 0), IEEE Std 1149.1-2013 §7.1.1 | Capture-IR outputs 00 |

The two-device test uses IR widths 4/5 and data widths 8/12, both
BYPASS and mixed IDCODE/BYPASS, pause/resume and reset. Single-TAP
tests check the exact Update edge and 15 ns output limit. Clock periods
are 55.5, 56 and 1000 ns. ±1000 ppm and jitter exercise the remaining
margin. TCK has absolute limits and no independent ppm specification.
Delays use `Timebase.wait` from `common.py`.

Without `tdo_driven`, the observer sees wire changes only: it cannot prove
high impedance when the pull matches the driven bit or detect a permanently
driven TDO. It cannot measure an internal chain link unless attached to it.
No TRST pin, boundary cells, board-specific BSDL or programming instructions
are modeled.

A temporary adapter replayed captured edges through the unmodified
[sigrok JTAG decoder][pd]. Both directions agreed for four scans,
including 64-bit IDCODE 1234500187654003, IR input 042 and output 021,
and 20-bit BA123 write and readback (hex).

[pd]: https://github.com/sigrokproject/libsigrokdecode/blob/master/decoders/jtag/pd.py
