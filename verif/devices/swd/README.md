# SWD single-drop debug port

```sh
.venv/bin/python verif/devices/swd/run.py
```

Use SWCLK and SWDIO pins in that order. Give Controller and Target separate
Timebase instances. Start Target.run and Checker.run before Controller.reset.
Both listeners default to the JTAG start state, paired with reset(switch=True).
Set jtag=False on both to start directly in SWD. Controller.transfer takes
APnDP, RnW, byte address and optional write value. It returns a Transfer
including the raw ACK and parity result. Checker.transactions is the passive
decode. Supply enables as a read-only callback returning both driver enables
for the TURN check. Call Checker.stopped when clocking ends.

[ADIv5.0–5.2 IHI 0031D][adi] B1, B2, B4, B5 and C2 are the protocol
references. This is SWD protocol v1. The host writes and samples on falling
edges, the target on rising edges (as in Infineon/Cypress *CY8C4xxx, CYBLxxxx
Programming Specification*, Appendices C and D). The first turnaround ends at
the target launch edge. One nominal turn therefore gives half a clock before
ACK launch and one and a half before the host writes again. Extra turns add
whole clocks. SELECT bank 1 exposes DLCR bits 9–8 (with bit 6 RES1 per B2.2.3).
A line reset restores DLCR (one turn); SELECT.DPBANKSEL is preserved across
line resets per B4.3.3 and B2.2.9.

## Checks

Times in ns. Each row has an isolated Report.expect control in negatives.
The electrical profile combines [Microchip table 41-57][ac] for clock and
target input with Infineon/Cypress *CY8C4xxx, CYBLxxxx Programming
Specification* (Appendix D, Table D-1; not directly opened during review,
numbers unconfirmed) for rising-edge target output. These are explicit test
settings, not universal Arm limits.

| Rule | Limit and source | Negative stimulus |
|---|---|---|
| SWITCH | ≥50 highs then E79E LSB first, [B5.2][adi] | Zero key |
| RESET | ≥50 highs on connection, [B4.3.3][adi] | 49 |
| IDLE | ≥2 lows after reset, [B4.3.3][adi] | One |
| DPIDR | First transaction after line reset reads DPIDR, [B4.3.3][adi] | Write SELECT after reset |
| STOP | ≥8 idle cycles before stopping after transfer, [B4.1.1][adi] | Seven |
| HEADER | Stop 0 and park 1, [B4.2][adi] | Park 0 |
| REQUEST | Even request parity over APnDP, RnW, A2, A3, [B4.1.6, B4.2][adi] | Inverted parity |
| TURN | Neither driver enabled at 1–4 turnaround samples or overrun read WAIT/FAULT data cycles, and no dual-driver contention, [B2 Table B2-9, B4.1.3, B4.2.6][adi] | Host drives high |
| ACK | 001 OK, 010 WAIT or 100 FAULT; OK required on DPIDR, CTRL/STAT read, and ABORT write, [B4.2.3–4][adi] | 111 |
| DATA | Even parity on 32 data bits for OK transfers, [B4.1.6, B4.2.6][adi] | Inverted on read and write |
| PULSE | Each phase ≥10, [table 41-57][ac] | 9 |
| SLOW | Each phase ≤500000, [table 41-57][ac] | 500001 |
| SETUP | Host data stable ≥4 before rising, [table 41-57][ac] | 3 |
| HOLD | Host data stable ≥1 after rising, [table 41-57][ac] | 0.5 |
| VALID | Target valid ≤half period from rising, Infineon Table D-1 | 55 of 100 |
| OUT-H | Target hold ≥1 from rising, Infineon Table D-1 | 0.5 |

The test exercises 20, 21, 100 and 1000 ns periods, 1–4 turns and both
signs of 500 ppm with jitter away from the shortest legal period. SWD
does not specify a separate oscillator mismatch limit. Delays use
`Timebase.wait` from `common.py`. Target.waits, force_fault, bad_ack,
bad_read and Controller.bad_write, flip and drive_turn inject faults.

Implemented DP operations include DPIDR, immediate power request/acknowledge,
CTRL/STAT, SELECT, RDBUFF, RESEND, ABORT and sticky STICKYERR, WDATAERR and
STICKYORUN. WAIT/FAULT data phases follow ORUNDETECT (undriven for reads and
ignored without parity error for writes per B4.2.6 Fig B4-6/B4-7). AP 0 has
IDR, CSW, TAR, DRW and 1 KiB of little-endian word memory with optional
increment. AP reads return the preceding posted result. Bad addresses set
STICKYERR. Absent AP reads post zero. Tests check data through the wire,
including the final RDBUFF read.

Scope excludes multidrop, dormant mode, packed or subword transfers, actual
power sequencing, TRNCNT and pushed operations. The checker expects a
connection sequence and ends on malformed headers or reserved ACK.
Turnaround ownership is only observable with enable probes. Pulse maxima
need a following edge. Same-level output changes have no timing evidence.

Independent replay of captured edges with the unmodified [sigrok SWD
decoder][pd] initially exposed a target edge mismatch. After correcting the
launch and sample edges, all four default-turn requests, ACKs and values
agreed (DPIDR 2BA01477, SELECT F0, AP read 0, RDBUFF 24770011 hex).
The temporary adapter emulated decoder callbacks, without a sigrok runtime.

[adi]: https://documentation-service.arm.com/static/5f900abff86e16515cdc063b
[ac]: https://onlinedocs.microchip.com/oxy/GUID-22527069-B4D6-49B9-BACC-3AF1C52EB48C-en-US-21/GUID-9D442109-7533-4393-8D83-F970512D9147_2.html
[pd]: https://github.com/sigrokproject/libsigrokdecode/blob/master/decoders/swd/pd.py
