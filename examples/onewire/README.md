# 1-Wire

Controller, standard and overdrive. One thread, one line unit: 7 LUTs, 64 program words, 207 data words.

Pins: `pins=(bus,)`, one uio with its pull-up. Settings: `hz`, `threads`, `unit`, `group`, `cluster`, `microseconds`.
Give `OneWire` the same thread.

```python
from quartet.board import Board
from onewire import OneWire, add

board = Board()
add(board, pins=("uio0",))
board.plan().apply(link)          # link: quartet.link.Link(transfer)
bus = OneWire(link)
rom = bus.read_rom()              # one device on the bus
if rom[0] == 0x28:                # DS18B20
    print(bus.temperature(rom))
else:                             # DS2431
    bus.overdrive(rom)
    bus.write_scratchpad(0, b"8 bytes!", rom)
    print(bus.read_scratchpad(rom))
```

Also `command(data, read, rom)`, `write_scratchpad`, `standard`. No search, no strong pull-up: the DS18B20 needs its own
supply.

Measured: pull-up rise up to 5 us, 0.5 us in overdrive; chip ±100 ppm; devices at both ends of their timing. At most
82 kbit/s (overdrive, the standard's limit; 9 kbyte/s).

Standard: the DS18B20, MAX31820 and DS2431 data sheets.
