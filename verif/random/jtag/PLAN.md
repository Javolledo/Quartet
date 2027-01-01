# JTAG controller: what the standard asks

The rows were written from public texts, before reading the program, the driver, the device model or their tests.

- **TAP** = IEEE 1149.1, as it is publicly described. Only the clause is given, from memory and not from a copy of the standard:
  4 for the pins, 6.1 for the TAP controller, 7 for the instruction register, 10 for bypass, 12 for the identification register.
- **ADI** = ARM IHI 0031C, chapter 3 (JTAG-DP), which repeats the rules for a real TAP.

"Edge" is the rising edge of TCK unless it says falling.

| N | Paragraph | Requirement | Bins that show it |
|---|---|---|---|
| J1 | TAP 6.1 | Each edge moves the TAP of every device by the level of TMS: 16 states, two arcs out of each | `state` 16, `arc` 32 |
| J2 | TAP 6.1 | TMS high for five edges reaches Test-Logic-Reset from any state | `reset5_from` 16 states |
| J3 | TAP 4.6 | TRST low resets the TAP at once, without TCK, at any moment. TMS is high while TRST rises, or the next state is not certain | `trst_from` 16 states, `trst_tck` high and low |
| J4 | TAP 6.1 | After a reset the instruction is IDCODE, or BYPASS in a device without that register. A DR scan without an IR scan tells which | `after_reset_scan` idcode, bypass × five ones, TRST |
| J5 | TAP 4.3, 4.4 | TMS and TDI are sampled at the edge. Setup and hold of the device have to be met | `rate` slowest, middle, fastest × checker of setup and hold |
| J6 | TAP 4.5 | TDO changes after the falling edge. The controller samples it before or at the next edge, with the delay of the device inside half a period | `tdo_delay` zero, middle, longest × `rate` |
| J7 | TAP 4.5 | TDO is driven in Shift-DR and Shift-IR only. Elsewhere it floats, and the controller must not take a value from it | `tdo_idle` pulled up, pulled down. No extra bit in the result |
| J8 | TAP 4.2 | The device keeps its state while TCK stands still at 0, for any time. At 1 it may be allowed by the device | `tck_stop` none, short, long × `stop_state` shift, pause, idle |
| J9 | TAP 6.1 | An IR scan shifts exactly the sum of the lengths of the chain. Bit 0 of the last device first | `ir_total` by chain, `ir_len` of one device |
| J10 | TAP 7 | The instruction register captures 1 in its bit 0 and 0 in bit 1. The controller gives back those bits | `ir_capture` read |
| J11 | TAP 6.1 | A DR scan of n bits has exactly n edges in Shift-DR. The last one is with TMS high, to Exit1 | `dr_len` 1, 2, 3 to 14, 15, 16, 17, 31, 32, 33, 47, 48, 49, 63, 64, 65, 66 to 127, 128 to 400 |
| J12 | TAP 6.1 | Data in and out keep their order, the lowest bit first, over the whole length | scoreboard × `dr_len` × `data` zeros, ones, alternate, one bit, random |
| J13 | TAP 6.1 | Pause-DR and Pause-IR stop a scan in the middle. It goes on through Exit2 with no bit lost or twice | `pause_at` first bit, middle, last bit, at a word limit × DR, IR. `pause_len` 1, 2 to 15, 16 or more |
| J14 | TAP 6.1 | Update happens once at the end of a scan, at the falling edge in Update. A scan that goes to reset does not update | `updates` equals the scans, `reset_in_scan` |
| J15 | TAP 6.1 | Capture and Update without a shift: Capture-DR, Exit1-DR, Update-DR | `zero_scan` DR, IR |
| J16 | TAP 10 | BYPASS is one bit, and captures 0. Unknown instructions select it. All ones is always BYPASS | `bypass` 0, some, all devices of the chain |
| J17 | TAP 12, ADI 3.4.2 | The identification register has 32 bits, and its bit 0 is 1. So a chain can be read after reset without knowing it | `chain` 1, 2, 3, 4 or more × with and without IDCODE |
| J18 | TAP 6.1 | Run-Test/Idle counts edges: a device can need n of them between scans | `idle_len` 0, 1, 2 to 15, 16 or more |
| J19 | TAP 6.1 | From Update, the next scan can start without passing Run-Test/Idle | `next_after_update` idle, select-DR |
| J20 | ADI 3.3, 3.5 | DPACC and APACC have 35 bits, ABORT too, IR 4 bits | `dr_len` 35, `ir_len` 4 |
| J21 | TAP 4.2 | The rate of TCK is the choice of the controller, from the slowest to the highest that it promises. Both halves of TCK have the minimum of the device | `rate` × checker |
| J22 | TAP 4.5 | A chain that is broken reads constant ones or zeros. The controller reports what it reads and does not hang | `tdo_stuck` 0, 1, unplugged |
| J23 | this chip | Nothing depends on the phase between the load, the turns of the threads and the outside, nor on neighbours, nor on reads of the host | `phase` 4 turns × `neighbours` off, on × `host` quiet, reading |
| J24 | this chip | A transfer leaves nothing for the next one: lengths and kinds in any order | `pair` kind before × kind after (reset, IR, DR, zero scan, idle, TRST) |

Crosses: `dr_len` × `pause_at`. `dr_len` × `rate`. `chain` × `dr_len`. `phase` × `rate` × `dr_len` mod 16.
