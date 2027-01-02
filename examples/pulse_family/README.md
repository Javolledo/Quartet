# The length of a pulse is the bit

Seven protocols with two programs, [pulse_out.s](pulse_out.s) and [pulse_in.s](pulse_in.s), and a table of lengths: a
list of steps (level, time), two steps for each bit, a last list, a gap. CEC needs programs of its own. All the tables
and the host code are in [pulse_family.py](pulse_family.py).

| Protocol | The chip is, and rate | Judge: sigrok | Own lines | Threads, units, LUTs |
|---|---|---|---|---|
| Sony SIRC | remote, 12, 15 and 20 bits, one key every 45 ms | `ir_sirc` | 32 | 1, 0, 0 |
| RC-6 | remote, modes 0 and 6, bits of 889 us | `ir_rc6` | 41 | 1, 0, 0 |
| WS2812, WS2812B, WS2812B-V5, SK6812 | controller, 698 to 789 kbit/s, 128 LEDs of RGB or 96 of RGBW | `rgb_led_ws281x` | 40 + 13 Verilog | 1, 0, 0. Lamps: 1, 1, 8 |
| HDMI CEC | initiator and follower, acknowledge bit, lost arbitration | `cec` | 57 + 209 asm | 2, 0, 0 |
| Wiegand | card reader, 26 bits, 1 ms a bit | `wiegand` | 38 + 3 Verilog | 2, 0, 0 |
| EM4100 | tag, Manchester, 64 cycles of 125 kHz a bit | `em4100` | 69 | 1, 0, 0 |
| Calipers | calipers, 24 bits, 360 us a bit | `caliper` | 28 | 2, 0, 0 |
| AM2302 (DHT22) | sensor, and the one that asks (its question) | `am230x` | 45 + 14 asm | 2, 0, 0 |

Own lines are for both ends. Shared: 184 lines of Python, 311 of assembler. The carrier of an infrared LED takes a line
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
port = add_led_strip(board, "uio0")             # for a WS2812B-V5. Others: kind=WS2812, WS2812B or SK6812
board.plan().apply(link)                        # link: quartet.link.Link(transfer)
LedStrip(link, port).show([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
```
Run, from the root:
```sh
.venv/bin/python -B verif/bench/run.py examples/pulse_family   # with CHIP=rtl CLUSTERS=2, 13 tests
verif/sigrok/sim_build/venv/bin/python examples/pulse_family/sigrok_cases.py --bad
```
## Limits

- The other end was off by 5 % (SIRC), 4 % (EM4100), 3 % (RC-6), or at the ends of its table; the chip by 100 ppm.
  SIRC and RC-6 also with a receiver module that makes each mark 5 periods of the carrier longer or shorter.
- LED parts differ, so each has its row in `pulse_family.py`, and `kind` has to be the real one: the 0 of a WS2812 may
  last 0.50 us and the 1 of a WS2812B-V5 starts at 0.58, a pause of 100 us is a reset for the first and not for the
  second.
- LED lamps read a bit inside of a window of one clock (17 ns), which needs the line unit. A SK6812 may have a 0 of
  0.45 us and a 1 of 0.45 us: no sample tells them apart. The chip takes each 1 of the table and a 0 up to 0.433 us.
  The lamps pass nothing on to a next LED.
- Sending: 24 clocks a step (16 the first one of a 0), 76 a bit. More around the bits and between messages without a gap:
  72 and 184. The driver refuses less.
- The CEC initiator stops as soon as the line is low while it lets go (HDMI 1.4, CEC 9). So of two that start together
  the one with the faster clock can win, not the lower address. It does not look in the last 64 clocks (1 us) before
  its own edges. The follower takes starts of 3.45 to 3.99 ms low and 4.25 to 4.75 ms in all: 50 to 90 us more than
  the standard, for slow edges.
- The CEC follower signals no wrong bit times, rejects no broadcast and does not choose its address. Its ring has 128
  bytes, 3 s of a busy line: if the host reads later, the driver counts it in `lost` and goes on with the next
  message.
- EM4100: levels up to a quarter of a bit too long or short; the last number before a silence needs the right level of
  it (`idle`); the tag does not follow the field; no PSK. AM2301: 24 zeros more. The sensor answers a start of 0.75 ms
  or more; the data sheets ask for 0.8. Calipers: no standard, 1.5 V wires, only the format of 24 bits, tested with
  bits of 150 to 700 us. An edge too many spoils a message; in SIRC, RC-6, EM4100 a wrong length too.

## What does not fit

CEC in the two programs: the sender has to read back each bit and the follower has to answer inside one. The LED lamps
in the table of lengths: a bit is 18 instructions. And a thread looks every 4 clocks, 67 ns, where a WS2812 leaves 50 ns
between its longest 0 and its shortest 1. So [led.v](led.v) in the line unit takes the bits.
