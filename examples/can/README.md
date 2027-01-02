# CAN 2.0A and 2.0B

Controller: arbitration, acknowledge, CRC, error and overload flags, error counters, bus-off. Repeats a frame until it is acknowledged. Keeps 13 received frames.

**Pins**: one open-drain wire (`uio0`), or `(receive, transmit)` for a transceiver, `transmit` on a `uio` pin with a pull-up.
**Settings**: `rate`, `hz`.

```python
from quartet.board import Board
import can

board = Board()
port = can.add(board, rate=500_000, pins=("ui3", "uio5"))
board.plan().apply(link)
bus = can.Can(link, port)
bus.send(0x123, b"hello")
bus.send(0x1ABCDE0, b"x", extended=True)
frame = bus.receive(reads=1000)
print(frame, bus.status())
```

**Resources**: 1 thread, 1 line unit, 16 LUTs, 256 program words, 256 data words.
**Limits (60 MHz)**: 21,061 bit/s to 1 Mbit/s (60 clocks per bit, for the error flag). Other nodes at ±6250 ppm with the chip at ∓100 ppm.
**Standard**: CAN 2.0 parts A and B. `can.s` lists the differences. No filters.

**Delay of the bus**: the whole way from the transmit pin to the bus and back to the receive pin, in parts of a bit. Up to here nobody
sees an error, when the chip loses and wins the arbitration and both sides give the acknowledge. Measured in steps of 5 %, with the
chip 100 ppm the other way.

| Clock of the other node | 1 Mbit/s | 500 kbit/s | 125 kbit/s |
|---|---|---|---|
| within ±2000 ppm | 60 %, 600 ns | 65 %, 1.3 µs | 65 %, 5.2 µs |
| 6250 ppm fast | 55 % | 60 % | 60 % |
| 6250 ppm slow | 15 % | 15 % | 20 % |

The last row is short because an edge more than a quarter of a bit away from its place is ignored.

**Where the time is short**: at 500 kbit/s and below nothing of this table happens.

| From | What the chip does |
|---|---|
| 667 kbit/s | Somebody asks for an overload frame in the second bit of the intermission, more than 0.7 of a bit late (0.6 at 800 kbit/s, 0.5 at 1 Mbit/s): the overload flag of the chip has one bit, not six. If that was the start of a good frame, it is lost. Only while the chip is error active |
| 667 kbit/s | The chip does not see its own start bit: the other five bits of its error flag come one bit late, or two right after a good frame. Others can answer that with flags of their own, and then one start bit costs more than one error: 4 errors and 32 in TEC in one measured case, not 8. An error passive sender is then one bit late with its delimiter |
| 1 Mbit/s | The chip is error passive: the first bit after its error flag can be taken for a recessive one, if its edge is more than 0.1 of a bit late |
| 1 Mbit/s | The chip is error passive: in some phases between the clocks its error delimiter has one bit more when others are dominant during its flag, or hold the bus for 1 or 8 bits after it. A dominant bit at the start of the intermission is then an error, and not an overload flag |
| 952 kbit/s | The chip finds a wrong CRC while it is error active, and another node becomes dominant a little before its error flag: 8 to 14 clocks of 60 MHz, or 1 to 14 at 1 Mbit/s. If that node holds the bus for one bit, bits 2 to 6 of the flag come one bit late. If it holds it for six, they do not come at all, and that other flag is the one on the bus. Never at 909 kbit/s and below |

**One fault is left, from 250 kbit/s on.** When dominant bits after an error flag take the chip to bus-off, and then another node begins an overload
flag, the chip is dominant for up to 1.6 µs more before it is silent. That node holds the bus for six bits, and the chip has ended before the third
of them is over, so nobody sees it: `late_silence_is_hidden` measures it. It would be seen only if the chip alone had seen that dominant bit. It is CAN-14 in
[the faults](../../verif/random/faults).

How often: 900 random sessions with the final program, with disturbed bits in the frames and flags, clocks up to 6250 ppm away and late edges.
All passed, and 18 of them met a line of this table.

| Rate | Sessions | Met one |
|---|---|---|
| 1 Mbit/s | 288 | 17 |
| 800 kbit/s | 165 | 1 |
| 500 kbit/s | 142 | 0 |
| 250 kbit/s | 150 | 0 |
| 125 kbit/s | 155 | 0 |

They are the seeds 4000 to 4299 and 7000 to 7599. Some of them failed before and showed what had to be corrected, in the program or in the
sessions, so they are not all new to it. No session has 667 or 952 kbit/s: what the table says of those rates comes from tests of their own.
The third line and CAN-14 have no entry in `OPEN`, so a session that meets one fails. None of these did.
