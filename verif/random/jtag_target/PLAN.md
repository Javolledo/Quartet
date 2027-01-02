# JTAG target: what the standard asks

The rows were written from public texts, before reading the program, the driver, the controller model or their tests.
The sources and their limits are those of [the controller](../jtag/PLAN.md).

Here the chip is the device and the outside is the controller. So TCK comes from outside, at any rate and phase.

| N | Paragraph | Requirement | Bins that show it |
|---|---|---|---|
| T1 | TAP 6.1 | 16 states, two arcs out of each, moved by TMS at the edge | `state` 16, `arc` 32 |
| T2 | TAP 6.1 | Five ones reach Test-Logic-Reset from any state | `reset5_from` 16 |
| T3 | TAP 4.6 | TRST, if the device has it, resets at once. If it does not, the text for the user says so | `trst_from` or the line of the README |
| T4 | TAP 6.1, 12 | After a reset the instruction is IDCODE, and the first DR scan gives it. Its bit 0 is 1 | `after_reset_scan` × `reset` power-up, five ones, TRST |
| T5 | TAP 4.5 | TDO changes only after the falling edge, and is stable around the rising one | checker × `rate` |
| T6 | TAP 4.5 | TDO is released when no Shift state is active | `tdo_released` in each of the 14 other states |
| T7 | TAP 7 | Capture-IR loads ...01 | `ir_capture` |
| T8 | TAP 7 | A new instruction acts after Update-IR, not before. A reset in the middle of the scan does not store it | `ir_abort` in shift, exit1, pause, exit2 |
| T9 | TAP 10 | BYPASS: one bit, captures 0, delay of exactly one TCK for any length. All ones selects it. Codes that the device does not use select it too | `bypass` ones, unused code × `dr_len` |
| T10 | TAP 6.1 | Capture-DR takes the value of the register in that moment, one coherent value | `capture_during_host_write` |
| T11 | TAP 6.1 | Update-DR stores the last n bits that came, once. If the scan is longer than the register, what came first falls out at TDO | `dr_len` shorter, equal, longer than the register × `reg_len` 1, 2 to 15, 16, 17 to 31, 32, 33 to 63, 64 |
| T12 | TAP 6.1 | Pause in DR and IR keeps everything, for any number of edges, and goes on with the next bit | `pause_at` first, word limit, middle, last × DR, IR × `pause_len` |
| T13 | TAP 6.1 | Capture, Exit1, Update without a shift stores what was captured | `zero_scan` DR, IR |
| T14 | TAP 4.2 | TCK may stop at 0 for any time, and every state stays. TMS and TDI may move meanwhile | `tck_stop` × `stop_state` 16 |
| T15 | TAP 4.2, 4.3 | TMS and TDI are taken at the rising edge only, whatever they do between edges | `glitch` on TMS, TDI away from the edge |
| T16 | TAP 4.2 | The highest rate that is promised, with unequal halves and jitter, and any slower one | `rate` × `duty` 40, 50, 60 % × `jitter` |
| T17 | TAP 6.1 | Test-Logic-Reset in the middle of a DR scan does not update the register | `dr_abort` shift, exit1, pause, exit2 |
| T18 | TAP 6.1 | Consecutive scans through Select-DR without Run-Test/Idle | `next_after_update` idle, select |
| T19 | TAP 5 | In a chain the device delays its neighbours by exactly its register. It works at each place | `place` alone, first, middle, last |
| T20 | TAP 6.1 | Each update is told to the host once, in order, with the right value. None is invented | scoreboard. `updates_in_row` 1, 2, 3 or more, host slow |
| T21 | this chip | Host writes a register while the controller scans it: old or new value, never a mixture | `host_write_at` capture, shift, update, idle |
| T22 | this chip | The phase of TCK against clock and turns is free | `phase` 4 turns × `rate` |
| T23 | this chip | A mailbox, if it exists: no word lost or twice, full and empty are told | `mailbox` empty, full, both at once × direction |
| T24 | TAP 6.1 | Power-up: the TAP starts in Test-Logic-Reset, or arrives there with five ones, when the program starts with TCK already running | `start` TCK still, TCK running |

Crosses: `reg_len` × `dr_len`. `reg_len` × `pause_at`. `rate` × `phase`. `abort` × `reg_len`.

## Where it is checked today

Filled in after the rows were committed, from `examples/jtag_target/protocol.py` and `mutants.py`. Here the tests of the example were random already.

| N | Before the random sessions | Gap |
|---|---|---|
| T1 | `test_walk`, random steps against a TAP in software | Nobody counts the arcs |
| T2 | `test_walk`, `test_too_fast`, `test_restart` | Not counted for each state |
| T3 | `test_trst`, in each of the 16 states | At one rate and one thread |
| T4 | `test_complete_use`, `test_trst`, `test_restart` | |
| T5 | Rule TDO with 67 ns in `test_chain`. In the walks TDO is read 1 ns before the rising edge only | |
| T6 | `Link.clock` looks at the driver in each clock | |
| T7 | `test_walk` | |
| T8 | `test_walk` | |
| T9 | `test_walk`, `test_chain` | |
| T10 | `test_new_values`, `test_walk` with an odd seed | |
| T11 | `test_walk` | Not counted |
| T12 | `test_walk`, `test_chain` | |
| T13 | `test_walk`, `test_new_values` | |
| T14 | `test_stopped_clock`, 16 states, low and high | TMS and TDI do not move while TCK stands still |
| T15 | `test_inputs` | |
| T16 | `test_rates` | 50 % and others by chance |
| T17 | `test_walk` | |
| T18 | `test_walk`, `test_new_values` | |
| T19 | `test_chain`, in the middle of 3 | First and last place |
| T20 | `same_as_soft` counts the updates. `read` gives the last one, and the README says so | |
| T21 | `test_new_values`, `test_torn`, `busy_host` | |
| T22 | The load starts at one phase, and then a random delay of up to 100 ns | |
| T23 | `test_mailbox` | |
| T24 | No test of TCK that runs during the start of the thread. The README says that it needs a reset after `RUN` | |
| | Boundary scan (EXTEST, SAMPLE, PRELOAD): not supported, the README says it | |
