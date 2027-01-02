# Data with a clock, second part

Ten protocols, each judged by a decoder of sigrok. "Own lines" are code lines of its program, eFPGA and Python.
Resources are threads + line units, program words and LUTs of 16. Names are those of `clocked_family.py`.

| Protocol | Roles of the chip | Rate tested | Decoder | Own lines | Resources |
|---|---|---|---|---|---|
| Microwire 93C46 | `Eeprom93C46`, `...Controller` | SK 1 MHz; 500 kHz | `eeprom93xx` | 113+29+63 | 1+1, 107, 16 |
| Smart card SLE4442 | `Sle4442`, `...Reader` | 50 kHz | `sle44xx` | 338+0+83 | 1+0, 229 or 87 |
| DAC TLC5620 | `Tlc5620`, `...Writer` | 1 MHz | `tlc5620` | 32+13+47 | 1+1, 29, 5 |
| Display ST7735 | `St7735Display`, `...Driver` | 15 MHz | `st7735` | 18+14+70 | 1+1, 15, 5 |
| TDM 4 or 8 x 16 bits | `TdmTarget`, `TdmController` | 48 kHz frames | `tdm_audio` | 132+28+89 | 1+1, 113, 10 or 14 |
| EEPROM SDA2506 | `Sda2506`, `...Controller` | 100 kHz; 20 kHz | `sda2506` | 56+17+70 | 1+0, 52; 1+1, 214, 5 |
| AC'97 | `Ac97Controller` | 12.288 MHz | `ac97` | 126+25+47 | 1+1, 107, 8 |
| Maple bus | `Maple`: host, peripheral | 2 Mbit/s | `maple_bus` | 110+29+42 | 1+1, 101, 16 |
| FlexRay, one channel | `FlexRay`: sends, receives | 10, 5 and 2.5 Mbit/s | `flexray` | 196+44+56 | 1+1, 187, 16 |
| AUD | `AudSource`, `AudProbe` | CK 1.9 MHz; 500 kHz | `aud` | 107+0+54 | 1+0, 66 or 25 |

The controllers of Microwire, TLC5620 and ST7735 are `examples/spi` unchanged, and the one of SDA2506 is its program
with the eFPGA `sda.v`. `TdmController` uses the eFPGA of `examples/i2s` unchanged. Maple, FlexRay and AUD do not use
a program of another example.

```python
board = Board()
fam.Maple.add(board, address=0x20)              # a controller in port A of a Dreamcast
board.plan().apply(link)
port = fam.Maple(link)
port.answer(bytes([3, 0x20, 0x00, 0x08]) + state)   # state: 12 bytes; sent after each good request
print(port.received(), port.counts())
```

```sh
.venv/bin/python -B verif/bench/run.py examples/clocked_family                        # 34 tests, about 4 min
CHIP=rtl CLUSTERS=2 .venv/bin/python -B verif/bench/run.py examples/clocked_family   # 25 tests, about 14 min
verif/sigrok/sim_build/venv/bin/python -B examples/clocked_family/sigrok_cases.py --bad   # 28 cases
```

Both ends are 100 ppm off in opposite directions, with two busy neighbours. On the RTL, SLE4442 runs a short session
at 200 kHz and SDA2506 runs faster than above.

**What the tests take from the documents**
- FlexRay: `flexray_streams` sends random frames, broken frames and symbols, as close as eleven bits. A second receiver,
  written in Python from the text of the standard (2.1A, 3.2), says which are good. `SEED=7` gives others.
- SDA2506: the data sheet (06.94, p. 21) wants D still for 2.5 us before and after the **fall** of CLK. The recordings
  of `verif/captures` move D 28 us or more away from it, so they say nothing against that. The memory takes the D of
  just before the fall (`sda_hold`), and the controller moves D a quarter of a period after it (`sda_controller`).
- SLE4442: the card opens only after one bit of the counter and then the three bytes in order (`sle_attempts`), and
  three wrong codes close it for ever (`sle_blocked`).

**Limits**
- The judge reads the wires. What the chip receives is checked only by `protocol.py`, against models written here.
- AC'97: controller only. As a codec it would have to make BIT_CLK, and 60 MHz gives 12 MHz with a 33 or 50 ns high
  time, out of the standard. No slot 12, no reset of the link. Slots that the tag does not declare go out as zeros.
- FlexRay: coding and frame only, no cycle. The host makes the CRCs of what is sent; the chip checks both CRCs of what
  comes, the length, each byte start and the end. Payload of 112 bytes at most (the standard has 254): the page of the
  thread holds 120 bytes. Each level is the majority of five samples, as in the standard, but at 60 MHz for every
  rate. A pulse of one clock breaks nothing (`flexray_ends`); longer ones are not tested. A start with four or more
  HIGH bits is refused but not counted. A transmission start of any length is taken; the standard ends at
  gdTSSTransmitter + 1 bits, and the 16 LUTs are full.
- SDA2506: a write or an erase needs the start pulse of the data sheet, one clock after CE falls. There is no total
  erase, and our memory does not check the 10 ms of programming; the controller waits 20 ms. CLK from 8.4 to 100 kHz.
- SLE4442, not SLE4428. Each update and each refused command takes the same number of clocks (`busy`, 123). The data
  sheet has 255 for an erase with a write and 8 at most for a refusal; the recorded card takes 302 for all of them,
  also for a wrong code. A command with too few clocks is not noticed until RST.
- ST7735: writes only; the display keeps a log of 768 bytes, not a picture. `start()` takes 120 ms, as the panel needs.
- Maple: open drains, so pull-ups of about 1 kOhm. 28 words of data at most. One stored answer for every request.
- AUD: a real port gives CK at half the clock of its chip (20 MHz in the SH7055), and the probe follows 500 kHz, so it
  cannot follow the source of this folder either. The source moves the data 67 ns and SYNC 133 ns after the rise of
  CK, one and two instructions; the manual has 40 ns at most. SYNC has the sense that the decoder reads.
- Microwire: 16-bit words only; DO shows busy or ready 0.7 us after CS.
- TDM and AC'97: the host port cannot carry every channel both ways without a stop; what is dropped is counted.
