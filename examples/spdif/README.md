# S/PDIF

Consumer digital audio (IEC 60958-3): a transmitter and a receiver, 24-bit stereo, channel status, V and U bits.

**Transmitter**: 44.1, 48 or 96 kHz. Without samples from the host it sends silence marked not valid.
**Receiver**: 32, 44.1, 48 or 96 kHz, found by itself. No clock from outside: it follows the edges of the source.
**Pins**: one each. Optical modules connect directly; a coaxial line needs a line receiver or a driver with its network.

```python
from quartet.board import Board
import spdif

board = Board()
spdif.add_transmitter(board, rate=48000, pin="uo0")     # thread 0, line unit 0
spdif.add_receiver(board, pin="ui3")                    # thread 2, line unit 1
board.plan().apply(link)

spdif.Transmitter(link).send([(left, right), ...])      # 24-bit signed, up to 32 frames wait in the chip
rx = spdif.Receiver(link)
rx.flush()                                              # the chip keeps the first 32 unread frames, not the last
frames = rx.receive(16)                                 # [(left, right), ...]; rx.frames() also has V, U, C, block
print(rx.lock(), rx.status(), rx.stats())               # rates of the setting, channel status, (lost, bad)
# status() waits for a whole block of 192 frames, 4 ms at 48 kHz, or more if frames are lost
```

**Resources**, each role: 1 thread, 1 line unit, 256 data words. Receiver 16 LUTs (all of them), 159 program words.
Transmitter 9 LUTs, 108 program words.

**Transmitter at 60 MHz.** A bit of the line is not a whole number of clocks, so some last one clock more.

| Rate | Average error | Jitter, peak to peak, at most |
|---|---|---|
| 44.1 kHz | +400 ppm | 18 ns, 0.10 UI |
| 48 kHz | -370 ppm | 18 ns, 0.11 UI |
| 96 kHz | -370 ppm | 18 ns, 0.22 UI |

The error is inside level II (1000 ppm). The jitter comes from edges on whole clocks of the chip and is **more than a
transmitter of the standard may have** (0.05 UI, from memory: IEC 60958 is not public). A good receiver takes it; do
not use it as a reference clock. 32, 88.2 and 192 kHz are not done. A stop of the thread (`RUN` = 0) cuts the subframe
on the wire and sets bit 4 of `ERR2`; after the start a new block begins.

**Receiver.** Tested together at every rate, with the source off by 1000 ppm:

- 0.2 UI (peak to peak) of jitter of the worst kind, every edge early and late in turn, and high pulses 0.1 UI longer
  with low ones 0.1 UI shorter;
- 0.25 UI of that jitter without this distortion.

0.25 UI of that jitter **and** the distortion is too much: 96 kHz loses almost half of the frames, 44.1 and 48 kHz a
few. With random jitter an edge is seldom so wrong. Of 3200 signals of 80 frames, with 0.25 UI and 0.1 of distortion or
0.2 and 0.15, 16 lost one or two frames at 48 kHz, 10 at 96 kHz and none at 44.1 kHz. No frame was wrong. One clock of the chip is 0.2 UI at 96 kHz. A clean source may be off by 10 %. After the start or a change of rate,
sound comes after at most 1.6 ms; 3.5 ms with a bad signal.

**After a disturbance** it is right again alone: glitches, inverted or missing pieces, noise, a line that holds still.
Tested: at most 4 frames are lost, and 2 after a pause or a cable that is plugged in again. A subframe with a preamble,
an interval or a length that the code does not have is dropped, so there is a skip, not a mute. One pulse of a quarter
of a UI never gave a wrong sample (39 000 tried, in every place, turn of the thread and rate). Three or more pulses in
one subframe can (6 of 11 at 32 kHz, later at higher rates), and so can, rarely, damage that removes or joins pieces:
parity does not see two wrong bits.

**Deadlines** at 96 kHz, in clocks, in the worst turn of the thread:

| What | Has | Needs | Left |
|---|---|---|---|
| Receiver: after a second word, look at `EV0` before the next preamble raises it | 39, or 19 with a short pulse in that preamble | 11 | 8 |
| Receiver: read a word before the next whole one is there | 154 | 43 | 111 |
| Transmitter: the next word, after 8, 24 and 32 half bits | 39, 117 and 156 | 16, 16 and 144 | 22, 100 and 11 |

The receiver is measured on the model, and the first row also counted. The transmitter is proved
([`examples.txt`](../../verif/timing/examples.txt)).

**Host port** (SPI at 8 MHz): it moves one direction at 96 kHz, or both at 48 kHz. The rings hold 32 frames (0.33 ms
at 96 kHz). The chip itself sends and receives at 96 kHz at once.

**What stops 192 kHz**: half a bit is 2.4 clocks, too short to tell 1, 2 and 3 apart, and the thread has 39
instructions for a subframe. **88.2 kHz** is read from a clean source but not promised: it fails with jitter and
distortion together.

**Standard**: IEC 60958-1 and 60958-3, consumer use. Not done: professional mode (AES3), different channel status in
the two channels of the transmitter. Channel status and U are read from the left channel.

**Tests**: `protocol.py`, with a source and a receiver written from the standard.
