# 1-Wire

`OneWireController`, two devices (`Ds18b20`, a thermometer, and `Ds2431`, a memory with overdrive) and `OneWireChecker`, which
only listens. Both speeds, all the ROM commands, search with several devices, CRC-8 and CRC-16.

```sh
.venv/bin/python verif/devices/onewire/run.py
```

`test_self.py` has the models against each other and one negative control per rule. `test_mistakes.py` plays 60 mistakes of a
program on the wire, without the model of that role, and checks that each one is noticed.

## Rules

In microseconds, standard speed / overdrive. Standard speed comes from the electrical characteristics of [MAX31820], which are
those of the DS18B20, and overdrive from those of [DS2431].

| Rule | Standard | Overdrive | Measured |
| :--- | :--- | :--- | :--- |
| `OW-RSTL` | >= 480 | 48 to 80 | reset pulse, tRSTL |
| `OW-RSTH` | >= 480 | >= 48 | end of the reset pulse to the first slot, tRSTH |
| `OW-PDH` | 15 to 60 | 2 to 6 | end of the reset pulse to the presence pulse |
| `OW-PDL` | 60 to 240 | 8 to 24 | presence pulse; 45 and 4 more with several devices |
| `OW-PRESENCE` | | | slots without a reset pulse, or after one that nobody answers |
| `OW-SLOT` | >= 61 | >= 8 | falling edge to falling edge: tSLOT with its recovery |
| `OW-REC` | >= 1 | >= 2, and 5 before a reset | end of the low time to the next falling edge, tREC |
| `OW-WRITE-LOW` | 1 to 15, or 60 to 120 | 1 to 2, or 6 to 15.5 | low time of a slot that writes 1, or 0 |
| `OW-READ-LOW` | 1 to 60 | 1 to 6 | low time of a slot that reads, by whoever holds the wire |
| `OW-BYTE` | | | reset inside a byte that is written, or before the last byte of Write Scratchpad |
| `OW-SEARCH` | | | the controller follows a bit that no device has answered |
| `OW-CRC8` | | | ROM, and scratchpad of the DS18B20: x^8 + x^5 + x^4 + 1 |
| `OW-CRC16` | | | scratchpad of the DS2431, inverted: x^16 + x^15 + x^2 + 1 |

The commands, the scratchpads and both polynomials are in [DS18B20] and [DS2431]. The write slots of the controller have the
times of table 1 of [AN126] with some margin.

[MAX31820]: https://cdn.sparkfun.com/datasheets/Sensors/Temp/MAX31820.pdf
[DS18B20]: https://user-web.icecube.wisc.edu/~kitamura/NK/Datasheets/Dallas_1Wire/DS18B20.pdf
[DS2431]: https://nonprod.docs.rs-online.com/269a/0900766b8095d188.pdf
[AN126]: https://rose-hulman.edu/class/ee/hoover/ece331/old%20stuff/LCD%20and%201-Wire%20Temp%20Sensor%20Data/1-wire%20Temp%20Sensor/app126.pdf

## Choices

- The DS2431 is stricter than the rest at standard speed: slot 65, recovery 5, read low 5 and reset up to 640. The checker has
  the limits of the DS18B20. `reset_low_max_ns` sets a longest reset pulse.
- The devices answer only to a reset pulse of the length of the data sheet. Real ones also take shorter ones.
- By default a device releases a 0 only 0.5 us (0.1 in overdrive) after the controller has to have read it. Try the other end
  too, 60 and 6 us, with `DeviceTiming`.
- The thermometer has an alarm when the temperature is equal to TH. The sheet of the MAX31820 says so, that of [DS18B20] says
  higher than TH.
- A reset pulse in the middle of a byte that is read is legal: that is how a controller stops reading.

## Not seen from the wires

- When the controller samples. If it is late it reads 1 where these devices send 0: compare what it reads.
- Bytes that are wrong, lost or repeated: compare `checker.messages` with what was sent. A byte that is not complete at the end
  of the run is not there.
- The strong pull-up that a parasite-powered DS18B20 needs, and the rise time of the wire.
