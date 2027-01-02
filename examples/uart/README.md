# UART

Full duplex, one thread and line unit: 10 LUTs, 44 program words, 198 data words.

`pins=(tx, rx)`, any pins. Settings: `baud`, `data_bits` 7/8, `parity` none/even/odd, `stop_bits` 1/2,
`hz`, `threads`, `unit`, `group`, `cluster`. Same format, thread and unit for `Uart`.

```python
from quartet.board import Board
from uart import Uart, add

board = Board()
add(board, baud=115200, parity="even", pins=("uio0", "ui3"))
board.plan().apply(link)            # link: quartet.link.Link(transfer)
port = Uart(link, parity="even")
port.send(b"hello\n")
for byte in port.receive(6):        # data, framing, parity, lost
    print(byte)
```

At 60 MHz: 7.4 kbaud to 5 Mbaud, peer +2.3/-2.5 % off, chip ±100 ppm. `add` refuses other rates, and divider misses
over 2 %; smaller ones use the peer's tolerance (1.4 % at 1.8432 Mbaud, 1.7 % at 3.6864). Buffers: 64 to
send, 128 received. Sustained: up to 2 Mbaud (host SPI, 8 MHz). A break reads as 0 with `framing`.
After a stop and a start of the thread (`RUN`) it goes on where it was. A stop in the middle of traffic can lose one frame in
each direction, and none comes twice. The first byte received after it has `lost` set, because one may be missing.

Standards: ITU-T V.4, V.14; TL16C550C.
