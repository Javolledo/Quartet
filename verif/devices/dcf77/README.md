# DCF77

One wire, one way, as a receiver module gives it: high for 100 ms (0) or 200 ms (1) from the start of each second, no pulse
in second 59. Push-pull, idle low, no pull-up. On the chip bench use `chip.pull(name, 0)`, or a released wire is a pulse.
No questions or answers. `.venv/bin/python verif/devices/dcf77/test_device.py`

- `Time(minute, hour, day, weekday, month, year, cest, change, leap, call, civil)`, `Time.of(datetime, ...)`, `.bits()`, `Time.from_bits`.
- `Dcf77Transmitter(pin, timebase, second_ns, widths_ms, active)`: `sync()`, then `send_minute(Time or bits, leap_second)`,
  `send_bits(bits)`, `send_bytes(data)` (LSB first, 59 per minute: our choice), `pulse(width_ms, period_ms)`. `Timebase(ppm, jitter_ns)`.
- `Dcf77Receiver(pin, second_ns, timebase, active)`: `receive_minute(timeout_ns)` (bits after a second 59),
  `receive_bits(count, timeout_ns)`. A wrong pulse is `None`. `bits_to_bytes`, `bytes_to_bits`.
- `Dcf77Checker(pin, report, second_ns, active, zero_ms, one_ms, period_tolerance_ms, ignore)`: `run()`, `.bits`, `.minutes`.

Only a minute after a missing second is decoded (also by sigrok): call `sync()` first, and assert `minutes`, because a short
last minute is not reported. Leave the wire idle 3 s at the end. `second_ns` scales every time.

| Rule | Limit | Source |
| :--- | :--- | :--- |
| `DCF-WIDTH` | 100 ms as 50 to 110, 200 ms as 150 to 230 | [TF] Fig. 7; window: [U] p.5 "Decoding characteristics" |
| `DCF-PERIOD` | 1 s, or 2 s over second 59, +-1 ms per second | [TF] recommends 3 (1 ms from UTC); per second is our reading |
| `DCF-LENGTH` | 59 pulses, then none | [TF] Fig. 7; [U] p.8 "Modulation" |
| `DCF-LEAP` | 60 pulses only with A2, minute 0, second 59 a 0 | [TF] text under Fig. 7; [PTB] last paragraph |
| `DCF-M`, `DCF-S` | bit 0 is 0, bit 20 is 1 | [TF] Fig. 7 "Coding scheme" |
| `DCF-ZONE` | bits 17 and 18 differ (CET 0 1, CEST 1 0) | [TF] text under Fig. 7 |
| `DCF-P1` `P2` `P3` | even parity of bits 21-28, 29-35, 36-58 | [TF] last paragraph of the text |
| `DCF-RANGE` | BCD digits 0-9, values in range, weekday 1-7 | [TF] Fig. 7 weights; [PTB] "Details": ISO 8601 |
| `DCF-DATE` | the date exists (20yy) and has that weekday | [PTB] "Details": ISO 8601, Monday is 1 |
| `DCF-NEXT` | one minute after the one before; zone changes at minute 0 after A1 | [PTB] first paragraph and A1 |

- [TF] [Rec. ITU-R TF.583-5](https://itu.int/dms_pubrec/itu-r/rec/tf/R-REC-TF.583-5-200105-S!!PDF-E.pdf), Annex 1, Figure 7.
- [PTB] [DCF77 time code](https://www.ptb.de/cms/en/ptb/fachabteilungen/abt4/fb-44/ag-442/dissemination-of-legal-time/dcf77/dcf77-time-code.html).
- [U] Temic U4221B data sheet, A1, 1996. The receiver limits (40-130, 140-250 ms) and the polarity: [MAS] MAS6180B data sheet
  DA6180B.003, p.8 Table 5 and p.2 note 2. No source gives a tolerance for the pulses of a transmitter: both windows are for chips.

sigrok: `pd.py` of the decoder, run with a stand-in for `sigrokdecode` (no `sigrok-cli`), read 4 sent minutes bit for bit. By
its source it takes 40-160 ms as 0 and 161-260 as 1, so a 1 of 150-160 ms passes the checker and it reads 0. It warns on second 59 of a leap minute.

Missing: the 77.5 kHz carrier and phase modulation, the meaning of bits 1-14, negative leap seconds, the hours in which A1 and
A2 have to be on, edge time against UTC, noise of a real receiver.
