# Real captures against the chip

Wires of [sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps) (public domain, pinned commit, hashes) drive the
simulated pins; sigrok gives the expected result. See [differences.md](differences.md).

```sh
docker build -t quartet-sigrok verif/sigrok/
python -B verif/captures/fetch.py [all]
CAPTURES=all python -B verif/bench/run.py verif/captures
```

Options: `CAPTURES` (name pieces), `CAPTURE_FRAMES` (300), `CAPTURE_GAPS=keep`, `NEGATIVE=0`. Known differences fail.

CAN and I2C: our chip must acknowledge where the recorded device did. I2C reads: only the address is compared.

Results of 2027-01-01.

| Protocol | Found | Played | Equal | Different | Skipped |
|---|--:|--:|--:|--:|---|
| UART | 229 | 165 | 161 | 4 | 50 slow, 10 undersampled, 3 word size, 1 analog |
| DMX512 | 17 | 15 | 15 | 0 | 2 undersampled |
| LIN | 5 | 5 | 4 | 1 | |
| CAN | 16 | 6 | 6 | 0 | 8 FD, 2 undersampled |
| PS/2 | 2 | 2 | 1 | 1 | |
| SPI target | 158 | 39 | 39 | 0 | 22 fast, 28 mode, 29 undersampled, 25 select, 15 other |
| SPI tap (flash, again) | 29 | 2 | 2 | 0 | 10 fast, 12 undersampled, 5 multi-line |
| I2C | 147 | 139 | 123 | 16 | 3 undersampled, 2 too large, 1 analog, 1 no rate, 1 mute |
| USB, 1-Wire | 44 | 0 | | | left out |
| Others | 400 | 0 | | | no listener |

USB and 1-Wire are left out: a recorded partner cannot react to packets or pulses other than the ones it answered.
