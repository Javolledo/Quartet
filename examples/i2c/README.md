# I2C

UM10204 Standard, Fast and Fast-mode Plus. No Hs-mode or Ultra Fast-mode.

Controller and 24C02 driver. The controller sends 7- and 10-bit addresses. For a general call, write to 7-bit address 0.
`transfer` makes one repeated START at most, between its write and its read.
The target is a 256-register sensor. It answers only its own 7-bit address.

SDA, SCL: `uio0 uio1`; target `uio2 uio3`; pulled up. See `add`; multi-controller: set `free_us`.

```python
from quartet.board import Board
from i2c import add, I2cController, I2cSensor, Eeprom24C02

board = Board()
add(board, speed=400_000)
add(board, role="target", threads=(2,), address=0x2B, speed=400_000)
board.plan().apply(link)
i2c, sensor = I2cController(link), I2cSensor(link, thread=2)
Eeprom24C02(i2c).write(16, b"hello"); print(Eeprom24C02(i2c).read(16, 5))
sensor.set(0, 2500); print(i2c.transfer(0x2B, [0], read=2))
```

One thread each. Controller: 256 program words, 256 data words; 99.3, 394.7 and 883.2 kbit/s (slowest pull-ups); `ppm=0`: 1000 kbit/s without rise, 884 kbit/s at 120 ns; sustained 79 and 59 kB/s (write, read).

Target: 217 program words, 132 data words, up to 541 kbit/s; 1179 kbit/s with the line unit (`speed`>400,000): 15 LUTs, 170 program words. No stretching.
The 541 kbit/s sweep uses 300 ns of SDA hold. A separate read at 492 kbit/s uses zero hold and SCL high for 601 ns.

50 ns spikes are filtered (line unit: 49.9), but not high ones on SCL by a thread alone: the controller sees them, and the target
can take one for a START or a STOP when it comes just after SDA has changed.

STOP against another controller's data bit is undefined (3.1.8). Either can lose, or both can report success.
If a controller ends a read with ACK and STOP in the same clock, the line unit advances one register further than the thread alone.

A stop with `RUN` can leave a partial write. On restart the target drops any pending high byte and starts at register 0.
Stopping a thread does not release SDA. The line unit keeps shifting until restart clears the transmitter.
If SDA is still low with SCL high, clock the bus clear (3.1.16).
The controller runs pending mail on restart. After a cut transfer gives `TimeoutError`, the same driver can send a new one.
