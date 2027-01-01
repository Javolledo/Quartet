# Log

1 January 2027, CET. One session, at commit 3bd4169.

| Time | |
|---|---|
| 15:46:17 | Start: first `date`, clone. Then README, spec, `sw/`, the bench and the examples SPI target and SWD |
| 15:52 | The timing of MDIO from data sheets: see question 1 |
| 15:53:59 | Both eFPGA designs compile (5 and 13 LUTs), both programs assemble |
| 15:56:41 | **First correct bit on a pin**, in the first simulation, which started at 15:56:23. All 60 frames of the station had the right answers, and so had the first 60 of the PHY. The two tests still failed, by errors of the checker: rounding of 1 ps, and a slow pull-up in the released bit |
| 15:57:59 | The decoder of sigrok reads the same frames, in both roles |
| 15:58 | Changes in the chip's side: the PHY prepares the next clause 45 read before the frame, because it had no time left above 2.5 MHz. The station refuses `div` 4 and 5: it read its own bits back too early |
| 15:59:48 | The main tests pass on the RTL with two clusters |
| 16:00:38 | **Everything green** on the model, 15 tests. Proof of both eFPGAs and `verif/rules.py` at 16:00:44 |
| 16:03:17 | README, its example as a 16th test, this log. Last full run: 16 tests on the model, 5 on the RTL, all green. At 16:03:28 the limits again: 2.9 MHz and 17 ns pass, 3.2 MHz and 16 ns fail |

## What the documents did not answer

1. **The standard.** The text of IEEE 802.3 was not found free. The times (400, 160, 10, 300 ns) are from the LAN8720A data sheet, the frames and the pull-up from that of the DP83848, and the opcodes of clause 45 from sigrok and a slide set of 802.3ah. That address 65535 does not increment, and that a register that does not exist reads 0, is from memory and not checked.
2. **Which bit of `used` is the chip?** The bench README does not say. Found in `verif/bench/top.sv`, lines 13 to 20: 0 to 3 are the devices, 4 + the drive number is the chip.
3. **How soon can a pin be read back after the chip moves it?** The spec gives both halves in section 2, but not the sum. A test showed it: three clocks with `pin_q`.

## What the chip could not do

- **Set-up of 10 ns in the PHY.** The chip looks every 16.7 ns, and the standard promises 10 ns before the rise of MDC and 10 after. One sample always falls inside, but nothing says which one. We take the one before, so MDIO needs 17 ns before the rise and 0 after. At 16 ns the test fails.
- More than about 2.9 MHz as a PHY. The thread has one bit and 300 ns to see the device address and answer.
- It cannot tell a write that was cut from one with ones at its end.

## Fault found in the repository, not changed

`examples/swd/protocol.py`, lines 39 to 42 and 399, take bit 0 of `used` for the chip. It is bit 5 there (`uio1`). In a run `used` was only 0, 2 and 32. So the SWD checker never sees the chip drive SWDIO, and `test_restart` cannot notice a fight with `used & 3 == 3`.
