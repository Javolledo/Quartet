# UART

Full duplex. One thread, one line unit: 10 LUTs, 43 program words, 197 data words.

Pins: `pins=(tx, rx)`, any output and input. Settings: `baud`, `data_bits` 7/8, `parity` none/even/odd, `stop_bits` 1/2,
`hz`, `threads`, `unit`, `group`, `cluster`. Give `Uart` the same format, thread and unit.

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

At 60 MHz: 7.4 kbaud to 5 Mbaud (beyond, the thread drops received bytes), with a peer +2.3/-2.5 % off and the chip
±100 ppm. Buffers: 64 to send, 128 received. Sustained full duplex is limited by the host SPI, about 2 Mbaud (computed).
A break reads as 0 with `framing`.

Standards: ITU-T V.4, V.14; TL16C550C.
