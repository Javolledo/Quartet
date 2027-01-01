# Log

1 January 2027, CET. One try, by an AI model that had not seen the project. A second session only looked for web pages, and found nothing that is not below.

| Time | |
|---|---|
| 15:46 | First `date`. Repository, sigrok decoder, documents |
| 15:56 | **First correct bit on a pin**, and in the same run activation, IDCODE and 40 bytes in both directions: the chip as the controller, 5 MHz |
| 15:56 | The chip as the device answers: IDCODE, a register written and read back, 5 MHz |
| 15:58 | The decoder of sigrok reads both roles. First run of all the tests: 8 of 13 pass |
| 16:01 | Fault in `front.s`: after a reset escape the program was late, and took the chip offline for a moment when the code was complete. Fixed |
| 16:05 | **Everything green** on the model (13 tests), and four of them on the RTL with two clusters |
| 16:06 | 11 planted errors in the Verilog and in `front.s`: all noticed (5 tests that had been chosen for them, on a copy) |
| 16:09 | Fault in `cjtag.v`: TDO was sampled 17 ns before TCKC rises and not at the edge. All tests were green with it; a measurement of the limit found it. Fixed, and the test of the rates now has TDO 1 ns before the limit |
| 16:11 | README, its example as a test, last run of everything: 15 tests on the model, 4 on the RTL, 11 planted errors noticed |

## Questions that the documents did not answer

| Question | Answer, and where from |
|---|---|
| The text of IEEE 1149.7 costs money | Free descriptions: the driver `ftdi.c` of OpenOCD (riscv-collab), SEGGER "J-Link cJTAG specifics", the bridges `mfkiwl/cjtag_bridge` and `kuopinghsu/cjtag`, `augs/glasgow-cjtag`, the article "We disassemble the 2-wire JTAG protocol" (sudonull), and the sigrok decoder |
| When does the device drive TDO? | From the falling edge before the third clock until the rising one; then a keeper holds it (SEGGER). The two bridges hold it until the falling edge, so the controller also waits 17 or 33 ns before it drives again |
| Check packet: 0000 or OAC XOR EC (0100)? | OpenOCD, SEGGER and one bridge send 0000, the other bridge says 0100. The chip sends 0000 and takes both |
| Edges of the escape of selection | 6 or 7. SEGGER sends 7, the sigrok decoder only takes 6. The chip sends 6 and takes both |
| State of the TAP after the activation | The sources do not agree. The chip starts in Test-Logic-Reset, as the sigrok decoder says; the controller sends six TMS = 1 first |
| Does the device drive TMSC in the TDO clock outside Shift? | Not found. The chip does not, as TDO in IEEE 1149.1 |
| Highest rate, set-up, hold | Not found for cJTAG. The checker uses the JTAG times of `verif/devices/jtag` |
| How do two line units talk? | `docs/spec.md`, section 9, `PSEL` 13 and 14: two lines. TDI and TMS share one, one clock after the other |
| A keeper in the bench | Not written down. `chip.pull(pin, 1, 1e9)`: a resistor so slow that the wire stays as it was |
| Name of the module of the counter | `sw/FABRIC.md` says its ports and not its name, `fabric_counter`. It is in `sw/fabric/can_crc.v` |
| Another use of the program of `jtag_target` | Its `add()` always takes its own pins and Verilog. `add_target()` here uses its inner functions `_table`, `_split` and `_top` |

## What the chip could not do

- The device faster than 5 MHz. The limit is the program of the TAP (34 clocks in each packet), not the wires. Random walks also pass at 6 MHz and fail at 6.7 MHz, but the slowest path of `jtag_target` needs 34.
- The TAP and the two wires do not fit in one line unit: 16 and 15 LUTs. The device takes both of a cluster.
- After an escape the TAP gets one clock more, with TMS = 0. There was no LUT left to stop it.
- Not tried: the long code of activation, zero-bit scans and commands, other formats, and JTAG while offline.
