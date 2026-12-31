# UART and RS-485

`UartTransmitter`, `UartReceiver` and `UartChecker`, which only listens. 5 to 9 data bits, no, even, odd, mark or space parity,
1, 1.5 or 2 stop bits, any rate. With an enable wire (DE) the transmitter is a node of a half-duplex RS-485 bus.

```sh
.venv/bin/python verif/devices/uart/run.py
```

`test_self.py` has the models against each other and one negative control per rule. `test_mistakes.py` plays 28 mistakes of a
program on the wire, without the models, and checks that each one is noticed.

## Rules

| Rule | Limit | Measured | Source |
| :--- | :--- | :--- | :--- |
| `UART-START` | start bit >= 0.5 bit | falling edge to the next rising edge | own choice: a receiver samples it in the middle |
| `UART-BIT` | n bits last between n/1.023 - 1/16 and n/0.975 + 1/16 bits | between two consecutive edges | rate: [V.14] 3 b; 1/16: one tick of the 16x clock of [TL16C550C] 7.7.11, own choice |
| `UART-PARITY` | as configured | value of the bit | [V.4] II and IV; mark and space: [TL16C550C] 7.7.7 |
| `UART-FRAME` | first stop bit is 1 | middle of the bit | [V.4] III; [TL16C550C] 7.7.8 bit 3 |
| `UART-STOP` | stop element at most 1/8 of a bit too short | last edge of the frame to the next start | [V.4] III; [V.14] 7.2 |
| `UART-BREAK` | line low for a whole frame | start edge to the end of the stop bits | [TL16C550C] 7.7.8 bit 4 |
| `RS485-DE-PRE` | DE high >= `min_de_setup_ns` | rising edge of DE to the start bit | data sheet of the transceiver |
| `RS485-DE-HOLD` | DE high until the end of the stop bits (less 1/16 bit) plus `min_de_hold_ns` | falling edge of DE | consequence of [V.4] III |
| `RS485-TURN` | never two DE high; >= `min_turnaround_ns` between them | falling edge of one to the rising edge of the other | [SLLA272D] 3; the time comes from the transceiver |

[V.4]: https://www.itu.int/rec/T-REC-V.4-198811-I/en
[V.14]: https://www.itu.int/rec/T-REC-V.14-199303-I/en
[TL16C550C]: https://www.ti.com/lit/ds/symlink/tl16c550c.pdf
[SLLA272D]: https://www.ti.com/lit/an/slla272d/slla272d.pdf

## Choices

- No standard limits the rate of a plain UART. The limits of V.14 for a start-stop terminal (+2.3 % and -2.5 %) leave the
  receiver the other half of the error that a frame of 10 or 11 bits can stand.
- A break is reported because no program sends one by accident. If yours sends it on purpose, use `report.expect("UART-BREAK")`.
- The RS-485 pair is one wire with a pull-up, which is the level that a fail-safe receiver gives when nobody drives.

## Not seen from the wires

- Bytes that are wrong, lost, repeated or in the wrong bit order are legal frames: compare `checker.frames` with what was sent.
- What a receiving chip does with the frames. Read its output, also with `parity_error`, `framing_error`, `stop_bits` and
  `glitch_ns` of `UartErrorInjection`.
- After bits equal to 1 the start of the stop element has no edge. A short stop is then measured from the last edge, with 2.3 %
  of slack per bit. Send at least one byte whose last bit is 0.
- A DE that stays high too long is only seen when another node enables its driver.
