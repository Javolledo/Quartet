# UART messages

A UART that delivers whole messages, one interrupt each. One thread, one line unit: 10 LUTs, 256 program words
([uart.v](../uart/uart.v)).

```python
from quartet.board import Board
from uart_messages import Messages, add, modbus_rtu

board = Board()
port = add(board, pins=("uio0", "ui3"), **modbus_rtu(19200))
board.plan().apply(link)                       # link: quartet.link.Link(transfer)
line = Messages(link, port)
line.send(b"\x01\x03\x00\x00\x00\x01")         # the CRC is added
reply, = line.receive(1)
print(reply.data, reply.reason, reply.bad_crc, reply.paused)
```

What separates two messages, alone or together:

| Setting | Meaning |
|---|---|
| `start=b"\xAA\x55"` | 1 to 4 bytes that come first. What comes before them is thrown away and counted |
| `end=b"\r\n"` | 1 to 4 bytes that come last |
| `length=8` | Always the same number of bytes |
| `length=dict(at=2, size=1, order="big", add=5)` | The message says its length: a field of 1 or 2 bytes at byte 2, and 5 bytes more than it counts |
| `timeout=38.5` | A silence longer than this many bit times ends the message |
| `pause=16.5` | A silence longer than this inside a message does not end it: the message says `paused` |
| `maximum=256` | A longer message is cut, and the rest starts the next one |

The first rule that happens ends the message, also an end byte inside the data: there is no escape byte.
`TEXT_LINES`, `FIXED_LENGTH`, `FRAMED` and `modbus_rtu(baud)` are ready to use. `line.configure(...)` changes the rules
and the rate between two messages; a new rate needs a quiet line.

**Cutting by silence.** A silence is measured from the end of a stop bit to the next start bit. `timeout` says where a
message ends. `pause` is a second, shorter limit for what is too long inside a message: you get it whole, marked, and
decide. Modbus RTU (serial line specification V1.02) needs both, and `modbus_rtu` sets them: `pause` is 1.5 characters
and `timeout` 3.5, above 19,200 baud 750 µs and 1.75 ms. Discard a frame that says `paused` or `bad_crc`. Its `timeout`
is one bit (at least 4 µs) short, so that a sender who leaves just 3.5 characters is still cut.

- A silence up to `timeout` never cuts; 2 µs longer does (3.7 µs while sending).
- A silence up to `pause` never marks; 13 µs longer does (15 µs while sending). `pause` is at least one byte and 10 µs
  under `timeout`. Silences between start bytes are not marked.
- Above 1 Mbaud both need up to one byte time more.
- A clock error of the other end moves both limits by that error times one byte.
- Smallest `timeout`: 3.9 bit times at 1 Mbaud, 9.7 at 2 Mbaud, none below 300,000 baud. Longest: 0.55 s.

Highest rate, 30 short messages without pause, other end 2.3 % fast, in Mbaud:

| end | start | fixed | field | maximum | timeout | all |
|---|---|---|---|---|---|---|
| 1.5 | 1.66 | 1.36 | 1.5 | 1.25 | 3.75 | 2.0 |

Sending too: 1.66 with all. Lowest: 7,330 baud.

`add` and `configure` refuse a rate under 7,330 baud or over 5 Mbaud, and one that the divider misses by over 2 %; a
smaller miss takes its part of the other end's tolerance. Up to where the thread keeps up is in the table, not in this
check.

Longest: 512 bytes received, 256 sent. 32 messages wait; the host takes a short one in 23 µs.
Losses: `missed()`, `lost`.

The Modbus CRC is checked in Python: in the thread it does not fit (about 30 words, none free); the line unit's CRC needs
another eFPGA design and, reseeded late, could fail good messages.

By default it uses all data memory; with other protocols, set `rx=` and `tx=`.
