# Log of RC-5

1 January 2027, CET. One session, no help.

| Time | |
|---|---|
| 15:46 | Start: clone, documents, source of the sigrok decoder |
| 15:47 | SAA3010 data sheet and ST AN4834 found |
| 15:50 | First program, eFPGA and host code. The assembler refuses `r7` as the base of an address: two lines changed |
| 15:51 | **First correct bit on a pin**, at the first run: six frames sent and six received, on the model |
| 15:51 | The code of the sigrok decoder (`pd.py`) reads the `data` wire: 6 of 6 |
| 15:54 | All tests written: 26 of 34 pass. One fault of the program: the filter let spikes of 80 us through (4 samples, now 5). The rest were faults of the tests and a wrong number in the README |
| 15:56 | **Everything green on the model**, 34 of 34 |
| 16:00 | RTL with two clusters: 5 of 5 with a chip clock of 3.6 MHz, and `send` at 60 MHz |
| 16:02 | Model again with the final files, 34 of 34. The sigrok code reads 30 random frames of 30, `standard` and `extended` |
| 16:04 | RTL at 60 MHz, `receive` with carrier: green. End |

## Questions that the documents did not answer

- **How far off may a remote be?** The SAA3010 data sheet gives no tolerance. Table 1 of ST AN4834 does: message time
  +-5 %, half a bit 640 to 1140 us, a whole one 1340 to 2220 us, carrier +-2 %.
- **Duty of the carrier.** The data sheet contradicts itself: 25 % in its table of pins, 50 % in its text. AN4834 says 25
  or 33 %. Default 25 %.
- **With or without carrier?** The decoder of sigrok reads the wire behind an infrared receiver, active low. The SAA3010
  has both outputs, so the chip has both too, and its input takes both.
- **How long does the RTL take for a slow protocol?** Not written. Measured with two clusters: 0.13 ms of the wire in a
  second at 60 MHz, so 3 to 4 minutes for a frame. With `Chip(hz=3_600_000)` the same program takes 17 s.

## What the chip could not do

Nothing of the protocol. RC-5 goes one way, so there is no answer to test.

## What was not tested

- sigrok itself is not installed here. Its `pd.py` ran with a small replacement of the library around it, outside the
  repository.
- A real infrared receiver or LED. A chip clock other than 3.6 and 60 MHz.
- On the RTL: limits, disturbances, full ring, restart and neighbours ran only on the model.
