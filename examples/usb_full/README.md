# USB full speed serial port

12 Mbit/s, CDC-ACM class, no driver needed. Endpoint 1: 64 bytes in both directions, two buffers each. The chip does chapter 9 alone.

Pins D+ and D-. D+ needs 1.5 kΩ to 3.3 V: a resistor, or `attach`, a pin that feeds it. The clock must be 60 MHz ±0.25%.

Settings: `vendor product release name self_powered milliamps`. 1209:0001 is only for tests.

```python
from quartet.board import Board
from quartet.link import Link
import usb_full as usb

link = Link(transfer)
board = Board()
device = usb.add(board, threads=(0, 1, 2), pins=("uio0", "uio1"), attach="uio2")
board.plan().apply(link)
serial = usb.Serial(link, device)
serial.wait_ready()
serial.write(serial.read())
```

Resources: 3 threads, 2 line units (16 + 9 LUTs), 579 program words.

Measured on the model: answers 3.5 to 6.1 bits after a packet, where USB 2.0, 7.1.18.1 allows 2 to 6.5. To the chip 824 kB/s, from it 811, with the host port at 10 MHz.

If a hub makes the last bit of a token 42 to 50 ns longer and its edges fall within 0.2 ns of our clock, the token can be lost. The USB host repeats it.

Standard: USB 2.0 and CDC PSTN 1.2. The drivers of a real Linux kernel [find it and use it](../../verif/linux) over simulated wires. Not tried on a real USB port.
