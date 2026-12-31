# I2C and SMBus

`I2cController`, two targets (`I2cRegisterSensor` and `I2cEeprom24C02`) and `I2cChecker`, which only listens. Standard, Fast and
Fast-mode Plus, addresses of 7 and 10 bits, general call, clock stretching, arbitration, and the PEC and time-out of SMBus.
Wire 0 is SDA and wire 1 is SCL in the tests.

```sh
.venv/bin/python verif/devices/i2c/run.py
```

`test_self.py` has the models against each other and one negative control per rule. `test_mistakes.py` plays 53 mistakes of a
program on the wires, without the model of that role, and checks that each one is noticed.

## Rules

Limits for Standard / Fast / Fast-mode Plus. Sections and tables of [UM10204] Rev. 7.0, unless it says SMBus.

| Rule | Limit | Measured | Source |
| :--- | :--- | :--- | :--- |
| `I2C-FREQ` | period >= 10 / 2.5 / 1 us | SCL falls to SCL falls | Table 11, fSCL |
| `I2C-TLOW` | >= 4.7 / 1.3 / 0.5 us | SCL low | Table 11 |
| `I2C-THIGH` | >= 4.0 / 0.6 / 0.26 us | SCL high | Table 11 |
| `I2C-HD-STA` | >= 4.0 / 0.6 / 0.26 us | SDA falls to SCL falls | Table 11 |
| `I2C-SU-STA` | >= 4.7 / 0.6 / 0.26 us | SCL rises to SDA falls, repeated START | Table 11 |
| `I2C-SU-DAT` | >= 250 / 100 / 50 ns | SDA moves to SCL rises | Table 11 |
| `I2C-VD-DAT` | <= 3.45 / 0.9 / 0.45 us | SCL falls to SDA has moved, data and acknowledge | Table 11, tVD;DAT and tVD;ACK, note 4 |
| `I2C-SU-STO` | >= 4.0 / 0.6 / 0.26 us | SCL rises to SDA rises | Table 11 |
| `I2C-BUF` | >= 4.7 / 1.3 / 0.5 us | STOP to START | Table 11 |
| `I2C-DATA-VALID` | SDA does not move while SCL is high | START or STOP inside a byte or its acknowledge | 3.1.3, 3.1.4 |
| `I2C-FORMAT` | no clock without START | SCL falls with the bus free | 3.1.4 |
| | an address follows every START | START, then STOP or START | 3.1.10 note 5 |
| | STOP or START after a NACK | first clock after it | 3.1.6 |
| | the controller refuses the last byte that it reads | acknowledge before STOP or START | 3.1.6 |
| `SMBUS-TIMEOUT` | SCL low < 25 ms | SCL low | [SMBus] 4.2.2, Table 2 |
| `SMBUS-THIGH` | SCL high <= 50 us | SCL high inside a transaction | [SMBus] Table 2 |
| `SMBUS-PEC` | CRC-8 of the whole message is 0 | value, at the STOP | [SMBus] 6.4 |

[UM10204]: https://www.pololu.com/file/0J435/UM10204.pdf
[SMBus]: http://www.smbus.org/specs/SMBus_3_2_20220112.pdf
[24LC02B]: https://ww1.microchip.com/downloads/en/DeviceDoc/21709c.pdf

## Choices

- The hold time of the data may be 0, in I2C and in SMBus 3.2. If SDA and SCL move at the same instant, SDA goes after the fall
  and before the rise. The targets hold SDA for 300 ns (100 in Fast-mode Plus). Try `hold_ns=0` and the largest one too.
- `I2C-VD-DAT` has no meaning if somebody stretches the low period (note 4), and the wires do not say who holds SCL. It is only
  checked when the low period is not longer than the period of the mode less the shortest high time.
- Edges count when the wire changes in `wires.v`, whose `rise` is a delay and not a ramp between 30 % and 70 %.
- Fast and Fast-mode Plus inputs ignore pulses up to 50 ns (Table 10, tSP). Standard mode has no filter.
- The EEPROM follows [24LC02B]: pages of 8 bytes, 5 ms of write cycle, no acknowledge in the meantime, an address counter that
  goes on after the last byte used, and nothing written without STOP. It answers to one address, not to the eight of that chip.
- A target of SMBus gives up as soon as SCL is low for 25 ms. The controller raises `TimeoutError` after 35 ms.

## Not seen from the wires

- A transaction without STOP breaks no limit. It is not in `checker.transactions`: compare them with what you expect.
- Two nodes that hold a wire low look like one. A controller that drives the acknowledge clock is only seen if the target refuses
  the byte, and a target that drives it only when the controller refuses it.
- Who stretches the clock, so tLOW:SEXT and tLOW:CEXT of SMBus are not checked. The minimum frequency of SMBus is not either.
- High-speed mode, thresholds, currents and rise times.
