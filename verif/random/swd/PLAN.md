# SWD: what the standard asks

The rows were written from ARM IHI 0031C (ADIv5.2), before reading the program, the driver, the device model or their tests.
The paragraph is the one of that issue. The chip is the host (the debugger).

| N | Paragraph | Requirement | Bins that show it |
|---|---|---|---|
| S1 | 4.3.1 | A request has 8 bits: start 1, APnDP, RnW, A2, A3, parity, stop 0, park 1. The host drives park high before it lets go | `request` 16 (AP/DP × R/W × address) |
| S2 | 4.2.5 | The parity of a request is even over APnDP, RnW, A2, A3 | the same 16, checker |
| S3 | 4.2.2 | Nobody drives in the turnaround. One clock by default, 1 to 4 with `DLCR.TURNROUND` | `turnaround` 1, 2, 3, 4 × `request` R/W × ACK |
| S4 | 4.2.2, 2.4 | The turnaround changes with a write to DLCR, and a line reset brings it back to 1 | `turn_change`, `turn_after_line_reset` |
| S5 | 4.3.2 | Write with OK: turnaround, ACK, turnaround, 33 bits by the host. No turnaround after | `ack` OK × write |
| S6 | 4.3.3 | Read with OK: turnaround, ACK, 33 bits by the target without a turnaround between, then a turnaround | `ack` OK × read |
| S7 | 4.2.4, 4.2.5 | Data goes with the lowest bit first. Even parity over the 32 bits, ACK not included | `data` zeros, ones, one bit, random × parity 0, 1 × R/W |
| S8 | 4.2.5, 4.3.10 | The host checks the parity of what it reads, and tells or repeats | `read_parity` good, bad × AP/DP |
| S9 | 4.2.5 | A bad parity of written data gets OK, and sets `WDATAERR`. The next access that can fail gets FAULT | `write_parity` bad (made by the wire) × next access |
| S10 | 4.3.4 | WAIT: turnaround, ACK, turnaround, no data. The host repeats the same request | `ack` WAIT × R/W × AP/DP × `waits_in_row` 1, 2, up to the limit, above it |
| S11 | 4.3.4 | After many WAITs the host may write `ABORT.DAPABORT`, which is always taken | `after_wait` retry, abort, give up |
| S12 | 4.3.4, 4.3.5 | DPIDR read, CTRL/STAT read and ABORT write never get WAIT or FAULT | `always_ok` 3 × sticky, busy |
| S13 | 4.3.5 | FAULT: no data, the host tells it, does not repeat blindly, and the sticky flags are cleared through ABORT | `ack` FAULT × R/W × AP/DP × `after_fault` read CTRL/STAT, clear, other access |
| S14 | 4.3.6 | No answer: the host leaves the line alone for the length of a data phase, and then makes a line reset | `ack` none × R/W × AP/DP. Checker: 33 clocks not driven |
| S15 | 4.3.10 | An ACK that is none of the three (000, 011, 101, 110, 111) is a protocol error. The host backs off for a data phase | `ack_bits` all 8 × R/W |
| S16 | 4.3.6 | After an error of protocol the target is silent until a line reset, or a read of DPIDR if it likes. The host recovers | `recovery` line reset, DPIDR read |
| S17 | 4.3.7 | With `ORUNDETECT` a data phase follows WAIT and FAULT too. The host sends or ignores 33 bits, and does not check the parity | `orun` on, off × `ack` WAIT, FAULT × R/W |
| S18 | 4.3.3 | AP reads are posted: each gives the result of the one before, and RDBUFF the last one | `ap_reads_in_row` 1, 2, 3 or more, `after_ap_read` RDBUFF, other DP read, write |
| S19 | 4.2.3, 4.1 | Between transfers the line is low with the clock running, or the next start bit comes at once | `idle` 0, 1 to 7, 8 or more |
| S20 | 4.1 | Before the clock stops, 8 idle cycles at least | checker, `clock_stop` after write, after read |
| S21 | 4.4.3 | Line reset: 50 clocks or more with the line high, and then 2 or more low. After it DPIDR is read | `line_reset` at start, in the middle of a session, after an error |
| S22 | 5.2.1 | JTAG to SWD: 50 ones, 0xE79E with the lowest bit first, 50 ones, and then the line reset is complete with 2 idle | `start_state` JTAG, SWD |
| S23 | 5.2.2 | SWD to JTAG: 50 ones, 0xE73C, 5 ones | `to_jtag`, or not supported |
| S24 | 5.3 | Dormant state: selection alert of 128 bits and activation code | `dormant`, or not supported |
| S25 | 4.4.4 | Protocol version 2: a write to TARGETSEL after a line reset gets no ACK, and the host sends the data all the same | `targetsel`, or not supported |
| S26 | 4.4.1 | The clock may stop while the port is idle, for any time | `gap` none, short, long |
| S27 | 4.4.2 | An unplugged target: the pull-up gives ones, or the line stays low. The host tells it and never hangs | `unplugged` line high, line low × from the start, in the middle |
| S28 | 4.4.1 | Host and target never drive different levels, except after a loss of synchronisation | fight of drivers in the bench |
| S29 | 4.3.1 | RESEND gives the last value of a read again, after a parity error | `resend` after AP read, after RDBUFF |
| S30 | this chip | The phase, the neighbours and the host change nothing | `phase` 4 turns × `rate` × `neighbours` × `host` |
| S31 | this chip | A transfer after any result of the one before is right | `pair` result before (OK, WAIT, FAULT, none, parity, bad ACK) × request after |

Crosses: `ack` × R/W × AP/DP × `next`. `turnaround` × `ack` × R/W. `rate` × `delay of the target`. `phase` × `rate` × R/W.

## Where it is checked today

Filled in after the rows were committed, from `examples/swd/protocol.py` and its checker in `verif/devices/swd`. "Rule" is a rule of the checker.

| N | Before the random sessions | Gap |
|---|---|---|
| S1 | Rules HEADER, REQUEST in most tests | 9 of the 16 requests are never sent |
| S2 | Rule REQUEST, `test_negative_control` | |
| S3 | Rule TURN. Turnaround 1 in most tests, 3 in `test_cut_call` | 2 and 4, and a turnaround above 1 with each answer |
| S4 | `test_cut_call` | |
| S5, S6 | `test_complete_use` | |
| S7 | Rule DATA, fixed values | Random data |
| S8 | `test_bad_neighbour`, DP only. The driver tells it in `parity_ok`, and the user repeats | AP |
| S9 | **No test.** The driver has `bad_parity` for it | |
| S10 | `test_complete_use` (two WAITs on a DP read), `test_connect_wait`. `transfer` tells it, and the user repeats | WAIT on a write, and on the AP |
| S11 | `connect` writes ABORT | `DAPABORT` |
| S12 | Rule ACK, which is about the target | |
| S13 | `test_complete_use`, one DP read | Writes, AP |
| S14 | No test of a target that is silent. `test_bad_neighbour` has ACK 7, without the checker | |
| S15 | ACK 7 only | 0, 3, 5, 6 |
| S16 | `connect` after ACK 7 | |
| S17 | `test_cut_call`: WAIT on a read. `test_connect_wait` | FAULT. Writes with data |
| S18 | `test_complete_use`, one read and RDBUFF | |
| S19 | 8 idle clocks after each transfer, always | |
| S20 | Rule STOP | |
| S21 | Rules RESET, IDLE. At the start and in `test_connect_wait` | |
| S22 | Rule SWITCH. Start in JTAG and in SWD | |
| S23 | **Not supported, and the README does not say it: finding** | |
| S24 | **Not supported (dormant state), and the README does not say it: finding** | |
| S25 | **Not supported (several targets, TARGETSEL), and the README does not say it: finding** | |
| S26 | Between two calls the clock always stops | |
| S27 | **No test** | |
| S28 | `_enables` and rule TURN. `test_restart` | |
| S29 | **No test** | |
| S30 | `test_chip_neighbours`, one phase | The phases |
| S31 | A few pairs | |
