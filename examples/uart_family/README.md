# Serial lines with start and stop bits

Six protocols, no new program: they run [uart.s](../uart/uart.s) or [uart_messages.s](../uart_messages/uart_messages.s).
New: settings, host code ([uart_family.py](uart_family.py), 32 shared lines), two eFPGA designs. One thread, one unit.

| Protocol | The chip is, and rate | Read by somebody else | Own lines | LUTs |
|---|---|---|---|---|
| MIDI 1.0 | sender, 31,250 | sigrok `midi`: running status, real time inside messages | 56 | 10 |
| DMX512 | controller, 250 k 8N2, 1 to 512 slots | sigrok `dmx512` | 38 | 10 |
| SBUS | sender, 100 k 8E2 inverted, every 7 or 14 ms | sigrok `sbus_futaba` | 33 + 5 Verilog | 11 |
| Modbus RTU | client and server, 19,200 8E1 | sigrok `modbus` | 114 | 10 |
| NMEA 0183 | talker and listener, 4,800 and 38,400 | `pynmea2` (both), sigrok `uart` (talker) | 37 + 22 Verilog | 14 or 10 |
| SDI-12 | recorder and sensor, 1,200 7E1 inverted, one wire | sigrok `uart`: characters, parity, breaks | 65 | 14 |

## Waits for a judge
| What | Why it does not count yet |
|---|---|
| MIDI, DMX lamp and SBUS receiver: what the chip hands to the computer | sigrok reads the same wire; only our test compares the chip's side |
| Modbus: what client and server understand of the other end | The same. The server's answers, which sigrok reads, depend on it |
| SDI-12 commands and answers | sigrok has no SDI-12 decoder, only the characters are read |
| Modbus exception answers, Modbus other than 19,200 8E1, NMEA `!` sentences | Not judged; the last two are not tested either |

## Use

```python
from quartet.board import Board
from uart_family import DmxController, add_dmx_controller

board = Board()
port = add_dmx_controller(board, slots=512, pin="uio0")    # uio0 goes to an RS-485 driver
board.plan().apply(link)                                   # link: quartet.link.Link(transfer)
DmxController(link, port).send(bytes([255, 0, 128]))
```

The others: `add_midi`/`Midi`, `add_dmx_lamp`/`DmxLamp`, `add_sbus`/`Sbus`, `add_modbus`/`ModbusClient` or
`ModbusServer`, `add_nmea`/`Nmea`, `add_sdi12`/`Sdi12Recorder` or `Sdi12Sensor`.

## Run, from the root

```sh
.venv/bin/python -B verif/bench/run.py examples/uart_family                      # model
verif/sigrok/sim_build/venv/bin/python examples/uart_family/sigrok_cases.py --bad  # sigrok, with a flipped bit
python3 -m venv /tmp/nmea && /tmp/nmea/bin/pip install pynmea2                   # then, before run.py:
export UART_FAMILY_SITE=$(ls -d /tmp/nmea/lib/*/site-packages)
```

Tests: two other threads never stop; the other end is off by 1 % (MIDI) or 2 %, the chip by +100 ppm.
On the RTL, `CHIP=rtl CLUSTERS=2` runs three of them: `dmx_controller`, `sbus_in` and `slow_fabric`.

## Limits

- No transceivers and no RS-485 driver enable: Modbus on two wires needs an adapter that switches by itself.
- DMX: the computer sends every packet and reads every slot (44 us each, buffer of 128). A lamp takes any 0x00 without
  stop bit for a break. 512 slots out take data pages of threads 1 to 3.
- SBUS: footer 0x00 only, no SBUS2. The period holds if the computer queues the next frame in time.
- Below 7,400 baud (NMEA 4,800, SDI-12) the eFPGA counts 16 ticks a bit and has one counter: half duplex.
- Modbus: functions 1 to 6, 15, 16, no ASCII. The server's tables and CRC are in the computer. A frame ends after
  37.5 bit times of silence (1,953 µs at 19,200 baud) and not 38.5 (2,005 µs), so that a sender with a fast clock that
  leaves just 3.5 characters is still cut. After a write that raises `ModbusError` the server may have written.
- NMEA: the listener does not look at the data fields, nor at the second that a sentence may last (IEC 61162-1, 7.4).
- MIDI: 0xF9 and 0xFD are not defined, and `read` drops them.
- SDI-12: needs a 5 V level shifter. No CRC commands, service request or concurrent measurement. `command` sends up to
  nine times, with three breaks: without a sensor it takes 0.7 s.
- SDI-12 sensor: it answers as fast as its computer, and the 15 ms of the standard are not measured. Nor are the 100 ms
  of silence after which it has to sleep: `read` says if there was a break. It measures the mark after a break together
  with the break: less than 18.3 ms is refused. Inside a command it refuses marks over 2.1 ms (the standard: 1.66).
- All of it ran with an 8 MHz SPI host, never with a slow one (MicroPython on the demo board).
