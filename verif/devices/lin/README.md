# LIN 2.2A

`LinCommander`, `LinResponder` and `LinChecker`, which only listens, on one open-drain wire. 1 to 20 kbit/s, 1 to 8 bytes of
data, classic and enhanced checksum. The responder finds the bit time in the sync field, as a node with an RC oscillator does.

```sh
.venv/bin/python verif/devices/lin/run.py
```

`test_self.py` has the models against each other and one negative control per rule. `test_mistakes.py` plays 40 mistakes of a
program on the bus, without the model of that role, and checks that each one is noticed.

## Rules

`bit` is the nominal bit time, and `Tm` the one of the commander, measured in the sync field. Sections and tables of [LIN 2.2A].

| Rule | Limit | Measured | Source |
| :--- | :--- | :--- | :--- |
| `LIN-BRK-LEN` | break >= 13 bits, less 0.5 %, and it ends | low time | 2.3.1.1; Table 6.1 |
| `LIN-BRK-DELIM` | >= 1 bit, less 0.5 % | end of the break to the start of the sync field | 2.3.1.1 |
| `LIN-SYNC` | 0x55 with its stop bit | middle of the bits | 2.3.1.2 |
| `LIN-MASTER-CLK` | bit within 0.5 %; every edge of the sync field and the identifier in its place | first to fifth falling edge of the sync field; each edge from the start of its byte | 6.3, Table 6.1 |
| `LIN-PID-PARITY` | P0 and P1 | value | 2.3.1.3 (1) and (2) |
| `LIN-HDR-TIME` | header <= 47.6 bits, and it is complete | start of the break to the end of the stop bit of the identifier | 2.3.2 (3) and (6) |
| `LIN-FRAME-ERR` | stop bit is 1 | middle of the bit | 2.3.1, Figure 2.4 |
| `LIN-SPACE` | a byte starts after the stop bit of the previous one | start to start >= 10 Tm, less the clock error | 2.3.1: spaces "must be non-negative" |
| `LIN-SLAVE-CLK` | average bit within 2 % of Tm; every edge of the response in its place | all the edges of the response, each from the start of its byte | 6.3, Table 6.2 |
| `LIN-RESP-TIME` | <= 14 (N + 1) bits | end of the header to the end of the checksum | 2.3.2 (4) and (7) |
| `LIN-DATA-LEN` | 1 to 8 bytes, or those of `data_lengths` | count | 2.3.1.4 |
| `LIN-CHKSUM` | classic for 0x3C, 0x3D and those marked in `checksum_enhanced`, enhanced for the rest | value | 2.3.1.5 |

"In its place" is the clock error times the position of the edge, plus 1/16 of a bit. The 1/16 is an own choice: the step of a
receiver that takes 16 samples per bit.

[LIN 2.2A]: https://www.cs-group.de/wp-content/uploads/2016/11/LIN_Specification_Package_2.2A.pdf

## Choices

- Give `data_lengths` to the checker. The length of a frame is not on the bus: an extra byte 0x00 leaves the checksum right.
- Only silence closes a frame. Leave the bus idle for 130 bits before you read `report`, 5 ms if it can be stuck low.
- A header without response is legal. It is in `frames` with `no_response`.
- A low pulse of 250 us to 5 ms without a header after it is a wake-up signal (2.6.2), counted in `wake_ups`.
- The responder takes a break of 11 bits of its own oscillator (2.3.1.1), so 14 % of error still separates it from a byte.

## Not seen from the wires

- A responder that does not answer looks like one that is not there: look at `no_response` in the result of `request`.
- Wrong data with a right checksum, and what a receiving chip does with it. Compare `frames` and the output of the chip.
- Slew rate, thresholds and duty cycle of the transceiver (6.5). The wire has two levels.
