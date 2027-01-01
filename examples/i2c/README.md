# I2C

UM10204 controller, 24C02 driver; target: 256-register sensor.

SDA, SCL: `uio0 uio1`; target `uio2 uio3`; pulled up. See `add`; multi-controller: set `free_us`.

```python
from quartet.board import Board
from i2c import add, I2cController, I2cSensor, Eeprom24C02

board = Board()                                     # one bus
add(board, speed=400_000)
add(board, role="target", threads=(2,), address=0x2B, speed=400_000)
board.plan().apply(link)
i2c, sensor = I2cController(link), I2cSensor(link, thread=2)
Eeprom24C02(i2c).write(16, b"hello"); print(Eeprom24C02(i2c).read(16, 5))
sensor.set(0, 2500); print(i2c.transfer(0x2B, [0], read=2))     # never torn
```

One thread each. Controller: 252 program words, 256 data words; 99.3, 394.7 and 883.2 kbit/s (slowest pull-ups); `ppm=0`: 1000 kbit/s without rise, 884 kbit/s at 120 ns; sustained 79 and 59 kB/s (write, read).

Target: 190 program words, 132 data words, up to 418 kbit/s; 1130 kbit/s with the line unit (`speed`>400,000): 15 LUTs, 146 program words. No stretching.

45 ns spikes are filtered; controller: SDA only.

STOP against another's data bit (undefined, 3.1.8): on 0 we repeat, on 1 they lose.
