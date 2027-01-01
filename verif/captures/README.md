# Real captures against the chip

Wires of [sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps) (public domain, pinned commit and hashes) drive the
simulated pins; sigrok decoders give the expected result. Differences: [differences.md](differences.md).

```sh
docker build -t quartet-sigrok verif/sigrok/
python -B verif/captures/fetch.py [all]
CAPTURES=all python -B verif/bench/run.py verif/captures
```

Options: `CAPTURES` (name pieces), `CAPTURE_FRAMES` (300), `CAPTURE_GAPS=keep`, `NEGATIVE=0`. Known differences fail.

CAN: the capture keeps the real receiver's acknowledge; the chip's own goes out on another pin and must match that slot.

| Protocol | Found | Played | Equal | Different | Skipped |
|---|--:|--:|--:|--:|---|
| UART | 229 | 165 | 161 | 4 | 50 slow, 10 undersampled, 3 word size, 1 analog |
| DMX512 | 17 | 15 | 15 | 0 | 2 undersampled |
| LIN | 5 | 5 | 4 | 1 | |
| CAN | 16 | 6 | 6 | 0 | 8 FD, 2 undersampled |
| PS/2 | 2 | 2 | 1 | 1 | |
| SPI target | 158 | 30 | 21 | 9 | 34 fast, 28 mode, 26 undersampled, 25 select, 15 other |
| SPI tap (flash, again) | 29 | 2 | 1 | 1 | 10 fast, 12 undersampled, 5 multi-line |
| I2C | 147 | 0 | | | listener later |
| USB, 1-Wire | 44 | 0 | | | chip must talk |
| Others | 400 | 0 | | | no listener |
