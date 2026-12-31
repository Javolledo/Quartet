# I2C

Controller, with a 24C02 driver, and target: a sensor with 256 registers. UM10204.

Pins (SDA, SCL), pulled up: `uio0 uio1`; target `uio2 uio3`. Settings: see `add`. Another controller needs `free_us`.

```python
from quartet.board import Board
from i2c import add, I2cController, I2cSensor, Eeprom24C02

board = Board()                                     # here: all four pins on one bus
add(board, speed=400_000)
add(board, role="target", threads=(2,), address=0x2B, speed=400_000)
board.plan().apply(link)
i2c, sensor = I2cController(link), I2cSensor(link, thread=2)
Eeprom24C02(i2c).write(16, b"hello"); print(Eeprom24C02(i2c).read(16, 5))
sensor.set(0, 2500); print(i2c.transfer(0x2B, [0], read=2))     # never torn
```

One thread each. Controller: 252 program words, 256 data words; 99.3, 394.7 and 937.5 kbit/s (slowest pull-ups), 1000 kbit/s without rise time, 938 kbit/s at 120 ns; sustained write and read 81 and 64 kB/s.

Target: 143 program words, 132 data words, up to 475 kbit/s; 1300 kbit/s with the line unit (`speed` above 400,000): 10 LUTs, 138 program words. No stretching, no spike filter.
