# Real captures against the chip

Wires of [sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps) (public domain, pinned commit, hashes) drive the
simulated pins; sigrok gives the expected result. See [differences.md](differences.md).

```sh
docker build -t quartet-sigrok verif/sigrok/
python -B verif/captures/fetch.py [all]
CAPTURES=all python -B verif/bench/run.py verif/captures
```

Options: `CAPTURES` (name pieces), `CAPTURE_FRAMES` (300), `CAPTURE_GAPS=keep`, `NEGATIVE=0`. Known differences fail.

CAN and I2C: our chip must acknowledge where the recorded device did. I2C reads: only the address is compared. In MDIO,
SWIM, PDI and the cards and memories the chip takes the place of the device, with its data: each answer is compared.

Results of 2027-01-01.

| Protocol | Found | Played | Equal | Different | Skipped |
|---|--:|--:|--:|--:|---|
| UART | 229 | 165 | 161 | 4 | 50 slow, 10 undersampled, 3 word size, 1 analog |
| DMX512 | 17 | 15 | 15 | 0 | 2 undersampled |
| LIN | 5 | 5 | 5 | 0 | |
| CAN | 16 | 6 | 6 | 0 | 8 FD, 2 undersampled |
| PS/2 | 2 | 2 | 1 | 1 | |
| SPI target | 158 | 39 | 39 | 0 | 22 fast, 28 mode, 29 undersampled, 25 select, 15 other |
| SPI listen (the 22 fast ones, again) | 22 | 20 | 20 | 0 | 1 without a transfer, 1 without a select |
| SPI tap (flash, again) | 29 | 2 | 2 | 0 | 10 fast, 12 undersampled, 5 multi-line |
| I2C | 147 | 139 | 123 | 16 | 3 undersampled, 2 too large, 1 analog, 1 no rate, 1 mute |
| I2S | 2 | 1 | 1 | 0 | 1 no rate |
| AM2302, AM2301, DHT11 | 30 | 24 | 24 | 0 | 6 without an answer |
| EM4100 | 16 | 16 | 15 | 1 | |
| T55xx; again as EM4305, equal | 2 | 2 | 1 | 1 | |
| WS2812, SK6812 | 8 | 8 | 6 | 2 | |
| SIRC, RC-5, RC-6 | 9 | 9 | 8 | 1 | |
| Calipers, Wiegand, PT2262 | 18 | 18 | 18 | 0 | |
| CEC, DSI, J1850 VPW, Maple | 8 | 8 | 8 | 0 | |
| MDIO, DCF77, XY2-100 | 14 | 9 | 9 | 0 | 1 fast, 3 without a whole minute, 1 undersampled |
| SD card | 14 | 12 | 12 | 0 | 1 fast, 1 undersampled |
| SD card, SPI mode | 6 | 1 | 1 | 0 | 5 another card or cut |
| AVR PDI, Qi, SWIM | 10 | 9 | 9 | 0 | 1 device already awake |
| AC'97, TDM | 9 | 9 | 6 | 3 | |
| FlexRay | 4 | 4 | 4 | 0 | |
| SDA2506 | 6 | 6 | 6 | 0 | |
| SLE4442, Microwire | 9 | 6 | 6 | 0 | 3 larger memories |
| MIDI, DMX512 lamp, Modbus, NMEA, MAX7219 (again) | 30 | 30 | 30 | 0 | |
| ST7735, SDQ, AUD | 7 | 0 | | | 4 undersampled, 2 another kind, 1 fast |
| USB, 1-Wire | 44 | 0 | | | left out |
| Others | 228 | 0 | | | no listener |

SPI listen: [external_clock](../../examples/external_clock/README.md) plays all transfers, 6,429, in captures of 512 bytes. Of the four longer ones only the first 512 count.
I2S: the first 224 frames. On the RTL: 15 of these 20, not the five of the MAX3420E nor the one of I2S.

USB and 1-Wire are left out: a recorded partner cannot react to packets or pulses other than the ones it answered.
