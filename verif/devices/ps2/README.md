# PS/2

`Ps2Device` (a keyboard or a mouse), `Ps2Host` and `Ps2Checker`, which only listens. Two open-drain wires: wire 0 is DATA and
wire 1 is CLK in the tests. Both directions, requests of the host, and frames that the host stops.

```sh
.venv/bin/python verif/devices/ps2/run.py
```

`test_self.py` has the models against each other and one negative control per rule. `test_mistakes.py` plays 58 mistakes of a
program on the wires, without the model of that role, and checks that each one is noticed.

## Rules

Pages of [IBM 1988], chapter "Keyboard and Auxiliary Device Controller (Type 1)" (C) or "Keyboards (101 and 102 Key)" (K).

| Rule | Limit | Measured | Source |
| :--- | :--- | :--- | :--- |
| `PS2-CLK-LO` | 30 to 50 us | CLK low | C 13 and 14, T3 and T7 |
| `PS2-CLK-HI` | 30 to 50 us, and every clock comes | CLK high between two clocks of a frame | C 13 and 14, T4 and T8 |
| `PS2-SETUP` | 5 to 25 us | device: DATA moves to CLK falls | C 13, T1 |
| `PS2-HOLD` | >= 5 us, and never with CLK low | device: CLK rises to DATA moves | C 13, T2 |
| `PS2-STABLE` | <= 1 us, and then still until CLK falls | host: CLK rises to DATA moves | C 14, step 5 |
| `PS2-GAP` | >= 50 us | end of a frame to the start bit of the next one of the device | C 13, T5; [Chapweske] |
| `PS2-START` | 0 | DATA in the first clock | C 12, Figure 7 |
| `PS2-PARITY` | odd | value | C 12, Figure 7 |
| `PS2-STOP` | 1 | value | C 12, Figure 7; C 14, step 6 |
| `PS2-ACK` | 0 | DATA when CLK falls for the last time, after a byte of the host | C 14, step 7 |
| `PS2-INHIBIT` | > 60 us | CLK low before a byte of the host | K 40 |
| `PS2-REPLY` | <= 20 ms | end of a byte of the host to the start bit of the reply | K 40 |

The first clock after a request of the host has to come in 15 ms ([Chapweske], a secondary source). It is `PS2-CLK-HI` too.

[IBM 1988]: https://ftp.mirrorservice.org/sites/www.bitsavers.org/pdf/ibm/pc/ps2/Personal_System_2_Hardware_Interface_Technical_Reference_May88.pdf
[Chapweske]: http://www.burtonsys.com/ps2_chapweske.htm

## Choices

- The host stops a frame with CLK low for 100 us, because the device looks at CLK at least that often (C 12, step 3). A shorter
  one in the middle of a frame is a wrong clock. After the 10th clock the host has to take the frame (C 13).
- Many texts ask for 100 us before a byte of the host. IBM says more than 60 when the device is not sending.
- `PS2-REPLY` ends if the host holds CLK low, because the device may not send then.
- `Ps2Host` reads DATA when CLK falls, and `Ps2Device` 6 us after it rises (5 to 25: C 14, T9). Try both ends with `sample_ns`.

## Not seen from the wires

- Who holds a wire low. One clock more after a frame looks like a short inhibit of the host: the next frame that the host reads
  is wrong, so send two.
- Bytes that are wrong, lost or repeated are legal frames: compare `checker.frames` with what was sent.
- What a receiving host does with a wrong frame. Read its output, also with `parity_flip`, `start_bit` and `stop_bit`.
