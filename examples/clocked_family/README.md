# Data with a clock, second part

Ten protocols, each judged by a decoder of sigrok. "Own lines" are code lines of its program, eFPGA and Python.
Resources are threads + line units, program words and LUTs of 16. Names are those of `clocked_family.py`.

| Protocol | Roles of the chip | Rate tested | Decoder | Own lines | Resources |
|---|---|---|---|---|---|
| Microwire 93C46 | `Eeprom93C46`, `...Controller` | SK 1 MHz; 500 kHz | `eeprom93xx` | 113+29+63 | 1+1, 107, 16 |
| Smart card SLE4442 | `Sle4442`, `...Reader` | 50 kHz | `sle44xx` | 338+0+83 | 1+0, 233 or 83 |
| DAC TLC5620 | `Tlc5620`, `...Writer` | 1 MHz | `tlc5620` | 31+13+47 | 1+1, 28, 5 |
| Display ST7735 | `St7735Display`, `...Driver` | 15 MHz | `st7735` | 18+14+71 | 1+1, 15, 5 |
| TDM 4 or 8 x 16 bits | `TdmTarget`, `TdmController` | 48 kHz frames | `tdm_audio` | 132+28+89 | 1+1, 113, 10 or 14 |
| EEPROM SDA2506 | `Sda2506`, `...Controller` | 100 kHz; 20 kHz | `sda2506` | 53+0+65 | 1+0, 49 |
| AC'97 | `Ac97Controller` | 12.288 MHz | `ac97` | 126+25+44 | 1+1, 107, 8 |
| Maple bus | `Maple`: host, peripheral | 2 Mbit/s | `maple_bus` | 105+29+42 | 1+1, 96, 16 |
| FlexRay, one channel | `FlexRay`: sends, receives | 10, 5 and 2.5 Mbit/s | `flexray` | 96+37+47 | 1+1, 89, 16 |
| AUD | `AudSource`, `AudProbe` | CK 2.5 MHz; 500 kHz | `aud` | 100+0+54 | 1+0, 59 or 25 |

The controllers of Microwire, TLC5620, ST7735 and SDA2506 are `examples/spi` unchanged; `TdmController` uses the
eFPGA of `examples/i2s` unchanged. Maple, FlexRay and AUD do not use a program of another example.

```python
board = Board()
fam.Maple.add(board, address=0x20)              # a controller in port A of a Dreamcast
board.plan().apply(link)
port = fam.Maple(link)
port.answer(bytes([3, 0x20, 0x00, 0x08]) + state)   # state: 12 bytes; sent after each good request
print(port.received(), port.counts())
```

```sh
.venv/bin/python -B verif/bench/run.py examples/clocked_family                        # 25 tests, about 2 min
CHIP=rtl CLUSTERS=2 .venv/bin/python -B verif/bench/run.py examples/clocked_family   # 23 tests, about 5 min
verif/sigrok/sim_build/venv/bin/python -B examples/clocked_family/sigrok_cases.py --bad   # 28 cases
```

Both ends are 100 ppm off in opposite directions, with two busy neighbours. On the RTL, SLE4442 runs a short session
at 200 kHz and SDA2506 runs faster than above.

**Limits**
- The judge reads the wires. What the chip receives is checked only by `protocol.py`, against models written here.
- AC'97: controller only. As a codec it would have to make BIT_CLK, and 60 MHz gives 12 MHz with a 33 or 50 ns high
  time, out of the standard. No slot 12, no reset of the link.
- FlexRay: coding and frame only, no cycle. The host makes the CRCs of what is sent; the chip checks the frame CRC, not
  the header CRC. Payload of 112 bytes at most (the standard has 254). Each level is the majority of five samples, as in
  the standard, but at 60 MHz for every rate. A pulse of two clocks (31 ns) broke 0 of 400 frames at 5 and 2.5 Mbit/s and
  11 of 400 at 10 Mbit/s, where a bit has six clocks; one of 16 ns broke none. The second bit of the frame end is not
  checked. A frame that is broken inside can count as more than one bad frame.
- SDA2506: a write or an erase needs the start pulse of the data sheet, one clock after CE falls. There is no total erase,
  and the 10 ms of programming are not checked.
- Maple: open drains, so pull-ups of about 1 kOhm. 28 words of data at most. One stored answer for every request.
- AUD: the probe cannot follow the source of this folder. SYNC has the sense that the decoder reads.
- Microwire: 16-bit words only; DO shows busy or ready 0.7 us after CS. SLE4442 only, not SLE4428.
- TDM and AC'97: the host port cannot carry every channel both ways without a stop; what is dropped is counted.
- ST7735: writes only; the display keeps a log of 768 bytes, not a picture.
