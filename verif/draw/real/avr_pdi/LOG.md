# Log

1 January 2027, times of Madrid (CET). First `date`: 15:47:05.

- 15:47 Clean copy at 3bd4169. Read the specification, the README files, the SWD, UART and SPI target examples, and chapter 32 of the XMEGA AU manual.
- 15:51 Two eFPGA designs that fit: programmer 10 LUTs, device 13 LUTs.
- 15:57 First test run. **First correct bits on the pins**, in both roles: the model of the device took the whole enable sequence, the key
  and the instructions, and the model of the programmer got right answers. Two failures: one in the test, one in the program (`turn` overwrote the saved pointer).
- 15:59 The main test of each role passes: 7.5 MHz as the programmer, 4 MHz as the device.
- 16:03 The decoder of sigrok, its original `pd.py` under a small stand-in for `sigrokdecode`, reads exactly the bytes of both roles, and no error.
  Not done with `sigrok-cli`: it is not on this computer.
- 16:05 Limits measured: the device loses bytes of a long ST with REPEAT from 4.6 MHz on (4.4 MHz is good). An answer of 600 bytes in one piece at 7.5 MHz is too fast
  for a host port of 8 MHz: `transfer` has a limit of 128 bytes, and `read` cuts.
- 16:09 Fault found by a test and repaired: RUN 0 and 1 between two instructions could send a byte twice. Now the thread drops the rest and the driver says so.
- 16:11 The same test, with other times, found a race in the driver (the mark was read before the tail). Repaired 16:12.
- 16:13 **Everything green**: 11 tests on the model, 3 of them (`test_programmer`, `test_device`, `test_planted_error`) also with `CHIP=rtl CLUSTERS=2`. `verif/rules.py` passes,
  and the compiler proves both eFPGA designs.

## Questions that the documents did not answer

| Question | Answer, and where from |
|---|---|
| The highest PDI_CLK | Not in the manual nor in three data sheets. The Atmel-ICE user guide gives 32 kHz to 7.5 MHz, so 7.5 MHz |
| The reset pulse before the clock | Data sheet of the ATxmega128A4U: 95 ns typical, 1000 ns at most. The driver waits 12 us |
| Who drives PDI_DATA in the guard time | Nobody: figure 32-8 and the bus keeper. So the programmer lets go right after its second stop bit |
| One stop bit or two from a real device | The manual says two. The sigrok decoder says that real devices do not always send the second. The programmer takes both |
| What a read gives without the key, or outside the memory | Not written. Here 0 |
| REPEAT before LDS or STS | Not written. Here it is ignored |
| Chip: where an eFPGA output goes when its tag changes between two words | Specification, section 9: without a word the tag is the one of `TXC`, at once. So the clock enable has a flip-flop of its own |
| Chip: how a program larger than one page shares the cluster | `board.py`: it rejects the overlap. The device is assembled as one program and given to two threads in two halves |
| Bench: which bit of `used` is the chip | Only in `verif/bench/top.sv`: 4 + number of the pin |

## What the chip could not do

- Device above 4.4 MHz with a long ST and REPEAT: the loop has 40 instructions, 160 clocks, and a byte takes 12 bits.
- A bus keeper: the chip has none. With `keeper=True` the wire needs one.

## Faults seen elsewhere, not corrected

- `examples/swd/protocol.py:42` and `:399`: they take bit 0 of `used` for the chip, but `verif/bench/top.sv` gives the chip the bits from 4 on. So `test_restart` can never see
  the chip and the target drive SWDIO at the same time.
- `verif/bench/README.md` shows no way to tell who drives a wire: `used` and its bits are not there.
- sigrok `avr_pdi/pd.py`, `handle_bits`: it compares a number with the text `'0'`, so the end of a BREAK stays `None`, and `put()` raises an exception.
