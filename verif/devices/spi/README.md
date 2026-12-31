# Four-wire SPI

```sh
.venv/bin/python verif/devices/spi/run.py
```

Pass pins in /CS, SCK, MOSI, MISO order. Give Controller and Target separate
Timebase instances. Start Target.run and Checker.run before calling
Controller.transfer with a sequence of integers. Checker.transactions is a
list of selections, each containing (MOSI, MISO) pairs. The passive checker
needs the expected Format and Timing. Pass `so_driven` (a signal handle or
callable reporting whether MISO is driven) to verify high-impedance release
even when the driven bit matches the bus pull, or when MISO is never released
or driven while deselected. A callable is sampled on bus events and at the
release deadline. Use a signal to catch enable pulses between those samples.
No framing on the wire identifies word width or
bit order. Delays use `Timebase.wait` from `common.py`.

Target is a one-word pipeline. Sensor implements the [LIS3DH][st] four-wire
register protocol (pp. 27–29), WHO_AM_I, R/W, MS and six-bit address wrap.
Flash implements [W25Q64JV][wb] §8.2 commands 9F, 05, 06, 04, 03, 0B, 02 and
20 with 8 MiB erased to FF, WEL, BUSY, page wrap, one-to-zero programming
and 4 KiB sector erase. Completion is delayed by configurable 0.4 ms and
45 ms typical times. Only status is available while busy. Fast Read (0B,
figure 16) takes a 24-bit address and eight dummy clocks before data.
It uses the 133 MHz limit and the 10 ns read deselect time at 3.0–3.6 V.

## Checks

All times in ns. Each row has an isolated Report.expect control in negatives.
L and W refer to [LIS3DH table 7 and figure 3][st] and
[W25Q64JV Rev C §9.6][wb] at 3.0–3.6 V.

| Rule | Limit and source | Negative stimulus |
|---|---|---|
| CPOL | Clock at configured idle level on select, [§24.6.2.5][modes] | Low in mode 3 |
| WORD | Whole configured words and final idle clock, [§24.6.2.5][modes], [§8.2][wb] | Omit last bit |
| PERIOD | L ≥100, W ≥20 for 03 and ≥1000/133 otherwise | L 99 |
| DUTY | W high and low each ≥45% of minimum cycle Pc = 1/fC(MAX) (9 ns for 03, 450/133 ns otherwise), §9.6 Note 1 | W 8 high in 20 on 03 |
| LEAD | L ≥5 to first edge, W ≥3 to first rising edge | L 4 |
| LAG | L ≥20 after last edge, W ≥3 after last rising edge | L 19 |
| IDLE | W ≥10 after read, ≥50 after write or erase, L unspecified | W 46 after 02 |
| SI-S | MOSI setup L ≥5, W ≥2 | L 4 |
| SI-H | MOSI hold L ≥15, W ≥3 | L 10 |
| SO-V | Output valid L ≤50, W ≤6 after launch | L 51 |
| SO-H | Output unchanged after launch L ≥5, W ≥1.5 | L 4 |
| SO-Z | Output release L ≤50, W ≤7 after deselection; undriven while deselected | L 51, never released, or driven while idle |

The sweep uses modes 0–3, widths 4–32 and both orders with three words
per selection. The products use eight-bit MSB-first words, mode 3 for
the sensor and modes 0/3 for the flash. Tests reach 10 MHz and 50 MHz
and use 7.520 ns for the 133 MHz ceiling. ±500 ppm and jitter are stress
settings. Synchronous SPI has no separate ppm requirement. Set the target
delay below the available launch-to-sample interval, e.g. 2 ns for fast
commands. The slowest allowed output may miss a half-cycle at maximum rate.

Only transitions reveal output timing; without `so_driven`, SO-Z needs a
final value different from the pull and cannot detect a permanently driven
output. The checker assumes one selected device and no unrelated MISO
traffic. It does not check deselected clock activity (`tCHSL`/`tSHCH`),
analog levels, sensor dynamics, flash protection, power transitions or
dual/quad commands. Idle after unknown commands uses the write limit.

A temporary edge replay adapter ran the unmodified [sigrok SPI decoder][pd]
on recorded wires. All eight mode-3 pairs agreed across WHO_AM_I, two
writes and their incrementing readback (52, 97 hex). This checked payload
decoding, not electrical limits.

[st]: https://www.st.com/resource/en/datasheet/lis3dh.pdf#page=13
[wb]: https://datasheet.octopart.com/W25Q64JVSSAQ-Winbond-datasheet-181529482.pdf#page=62
[modes]: https://onlinedocs.microchip.com/oxy/GUID-A9964E93-D46C-42E6-98D2-4ED783ABB2CE-en-US-2/GUID-0E901CC4-8D8D-458D-8FF5-8898F0C41259.html
[pd]: https://github.com/sigrokproject/libsigrokdecode/blob/master/decoders/spi/pd.py
