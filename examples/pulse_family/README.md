# The length of a pulse is the bit

Seven protocols with two programs, [pulse_out.s](pulse_out.s) and [pulse_in.s](pulse_in.s), and a table of lengths: a
list of steps (level, time), two steps for each bit, a last list, a gap. CEC needs programs of its own. All the tables
and the host code are in [pulse_family.py](pulse_family.py).

| Protocol | The chip is, and rate | Judge: sigrok | Own lines | Threads, units, LUTs |
|---|---|---|---|---|
| Sony SIRC | remote, 12, 15 and 20 bits, one key every 45 ms | `ir_sirc` | 31 | 1, 0, 0 |
| RC-6 | remote, modes 0 and 6, bits of 889 us | `ir_rc6` | 41 | 1, 0, 0 |
| WS2812, SK6812 | controller, RGB at 769 and RGBW at 789 kbit/s, 128 or 96 LEDs | `rgb_led_ws281x` | 31 | 1, 0, 0 |
| HDMI CEC | initiator and follower, acknowledge bit, lost arbitration | `cec` | 58 + 174 asm | 2, 0, 0 |
| Wiegand | card reader, 26 bits, 1 ms a bit | `wiegand` | 38 + 3 Verilog | 2, 0, 0 |
| EM4100 | tag, Manchester, 64 cycles of 125 kHz a bit | `em4100` | 67 | 1, 0, 0 |
| Calipers | calipers, 24 bits, 360 us a bit | `caliper` | 28 | 2, 0, 0 |
| AM2302 (DHT22) | sensor, and the one that asks (its question) | `am230x` | 45 + 14 asm | 2, 0, 0 |

Own lines are for both ends. Shared: 184 lines of Python, 277 of assembler. The carrier of an infrared LED takes a line
unit, 1 LUT and 9 + 6 lines more (`add_carrier`). For two wires, two threads send the same bits from two tables.

The decoders (`pd.py`, commit 71f4514430) read what was sent and nothing else, and notice one planted error each. What
they repeat or miss at the start or end of a recording is written in [sigrok_cases.py](sigrok_cases.py).

## Waits for a judge

| What | Why it does not count yet |
|---|---|
| What the chip understands as the receiver, in all eight | Only our tests compare it, with waves of our own |
| CEC arbitration, EM4100 bi-phase or faster, the infrared carrier | sigrok cannot read it or was not asked |

## Use

```python
from quartet.board import Board
from pulse_family import LedStrip, add_led_strip
board = Board()
port = add_led_strip(board, "uio0")             # kind=SK6812 for LEDs with white
board.plan().apply(link)                        # link: quartet.link.Link(transfer)
LedStrip(link, port).show([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
```
Run, from the root:
```sh
.venv/bin/python -B verif/bench/run.py examples/pulse_family   # with CHIP=rtl CLUSTERS=2, 9 tests
verif/sigrok/sim_build/venv/bin/python examples/pulse_family/sigrok_cases.py --bad
```
## Limits

- The other end was off by 5 % (SIRC), 4 % (EM4100), 3 % (RC-6), or at the ends of its table; the chip by 100 ppm.
- LED lamps read each bit 0.53 to 0.60 us after the edge (SK6812: 0.40 to 0.47), because a thread looks every 4 clocks.
  A WS2812 may have a 0 of 0.55 us: not always read well. The lamps pass nothing on to a next LED.
- Sending: 20 clocks a step, 76 a bit at least. `quartet.timing` does not prove it; the tests look at the flag `late`.
- The CEC follower signals no wrong bit times, rejects no broadcast and does not choose its address. Its ring has 128
  bytes, 3 s of a busy line: if the host reads later, the driver counts it in `lost` and goes on with the next message.
- EM4100: levels up to a quarter of a bit too long or short; the tag does not follow the field. AM2301: 24 zeros more.
  Calipers: no standard, 1.5 V wires. An edge too many spoils a message; in SIRC, RC-6, EM4100 a wrong length too.

## What does not fit

CEC in the two programs: the sender has to read back each bit and the follower has to answer inside one. The LED lamps
in the table of lengths: a bit is 18 instructions, so pulse_in.s has a second way, a sample after the edge.
