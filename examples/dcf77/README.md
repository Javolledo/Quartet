# DCF77

Gives or takes the time, one pulse a second. No radio: the wire is the output of a receiver module, without the 77.5 kHz
carrier. One thread for each side, no line unit, no LUTs. To send: 77 program words, 137 data words. To receive: 174
program words, 154 data words.

Pins: `pins=(data,)`. Send drives any output (default `uio0`), low when idle, push-pull, no pull-up. Receive reads any
input (`ui3`). A module with an open collector needs a pull-up there (10 kOhm) and often `invert=True`, pulses low.
Settings: `role`, `hz`, `invert`, `threads`, `group`, `cluster`. `hz`: clocks in a second, as measured (60,000 or more).

```python
from quartet.board import Board
from dcf77 import Dcf77Receiver, Dcf77Sender, Minute, add

HZ = 60_000_000
board = Board()
add(board, role="send", pins=("uio0",), hz=HZ, threads=(0,))
add(board, role="receive", pins=("ui3",), hz=HZ, threads=(1,))     # wire uio0 to ui3
board.plan().apply(link)          # link: quartet.link.Link(transfer)
clock, taker = Dcf77Sender(link, hz=HZ), Dcf77Receiver(link, hz=HZ, thread=1)
clock.send([Minute(27, 3, 28, 1, 59), Minute(27, 3, 28, 3, 0, cest=True)])
for got in taker.receive(2):      # takes two minutes
    print(got.minute, got.errors, got.bits, got.begins_in)
```

- `send(minutes)` queues fields, 32 minutes at most; `send_bits(lists)` any 59 or 60 bits, 0 or 1, as they are. First
  a lead mark and 2 s, which sigrok shows as an unknown bit, then bit 0. What is queued in time follows without a gap.
- `receive(count)` returns `Received(minute, errors, bits, begins_in)`, oldest first, 1.5 s after the last pulse began.
  `errors == ()`: all rules kept. `receive()` does not wait. Each minute interrupts (host event 2t). Bit 0 has
  to come 2 s after another pulse, or its minute is not seen. 16 minutes wait; `lost()` counts the rest.
- `Minute(year, month, day, hour, minute, cest, info, call, change, leap, weekday)`: year 0 to 99, `info` bits 1 to 14.
  With `leap` and minute 0 it has 60 pulses. The day of the week is not compared with the date.
- To test without waiting, `hz=60_000`: a second then lasts 1 ms on a chip at 60 MHz, and 1 s on a chip at 60 kHz.

Sends exact seconds, and pulses of 100 and 200 ms, up to 33 us more if `hz` is no multiple of 2000. Takes 40 to 140 ms
as 0, 150 to 260 as 1, seconds of 0.85 to 1.15 s. Ignores less than 10 ms. A longer disturbance marks its minute with an
error and may cost the next one too. If it touches a pulse it can change a bit. Parity shows that in the
time, and nothing does in bits 1 to 16 and 19.
Missing: carrier and phase modulation, a clock that runs on without signal, comparing minutes with each other.
Standard: PTB, DCF77 time code. Pulse widths: Meinberg RU226, Atmel T4227.
