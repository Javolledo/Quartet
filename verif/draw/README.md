# Random protocol draw (v2)

`draw.py` generates serial protocols from one seed so the chip can be tested on unseen protocols. It uses SHA-256 counter mode and fixed-precision `Decimal` math (Python 3.11+ standard library only) for byte-identical output on any machine.

```sh
python3 verif/draw/draw.py SEED N [OUT_DIR]
```

Each protocol folder holds `spec.md` (<=300 words), `device.py` (`Transmitter`, `Receiver`, `Checker`, `ClockSource`), and `vectors.json` (payloads, bits, wire transitions).

## Family

Every property is drawn independently:

| Property | Values |
|---|---|
| Wires | `single`, `clk_dev` (device always drives CLK), `clk_chip` (host always drives CLK, drawn DATA delay), `diff` (D+/D-), `open_drain` (5–15 ns rise) |
| Line code | NRZ, NRZI (1/0), Manchester (01/10), biphase (mark/space), RZ (25–75%), PWM, PDM, 4-PPM, or random 2–4 state, 2–4 chip/bit machine (~1/3) |
| Rate / Clock | 10 kbit/s–10 Mbit/s (log-uniform); 50 ppm–2% error (exact run-limited) + 1–4% jitter |
| Coding | None or 3–9 bit self-sync LFSR; none, equal-bit, or ones stuffing (`n`=3..7) |
| Frame / Check | 4–16 b preamble, 8–16 b start, MSB/LSB, fixed/in-frame/end-of-signal/illegal-symbol (1–64 B), 2–64 b `min_gap_bits`; none, parity, or 4–32 b CRC |
| Conversation | Listen, speak, or command-and-answer (reply within `response_min_ns`..1 ms after last command bit) |

## Public beacon

We use **drand quicknet** (`52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971`, 3 s period, genesis `1692803367`). Before hardware freeze, a future round `ROUND = floor((utc - 1692803367)/3) + 1` is committed. Once published, anyone repeats the draw:

```sh
SEED=$(curl -s https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/$ROUND | python3 -c "import json,sys; print(json.load(sys.stdin)['randomness'])")
python3 verif/draw/draw.py "$SEED" 20
```

## Redraws and exclusions

Redrawn only when physically impossible or non-constant-CLK: shortest level <75 ns (4.5 clocks at 60 MHz, including CLK half-periods); `pdm` on clocked wires (variable CLK period); `illegal_symbol` on 1-chip NRZ/NRZI; `end_of_signal` on unclocked unbounded-idle codes; or reply deadline shorter than the end-of-signal gap.

## Real protocols that we did not choose

`named.py SEED` draws eight real protocols out of 35. The list is made with a rule, before the draw:

- It starts with the 67 decoders of [sigrok](https://sigrok.org) that read wires directly, not the output of another decoder.
- Out, because the chip already speaks them or an example is being written: `can i2c i2s jtag onewire_link ps2 spdif spi swd uart usb_signalling am230x ir_nec`.
- Out, because they are tools, encodings or displays without a protocol: `counter graycode guess_bitrate jitter miller morse numbers_and_state ook parallel pwm seven_segment signature stepper_motor timing`, and
  `ir_irmp`, which is a collection of the other infrared ones.
- Out, because no program can change it: `lfast` (up to 320 Mbit/s) and `lpc` (a clock of 33 MHz) are too fast for 60 MHz, and `ieee488` and `mcs48` need more than eight wires in both directions.

What counts as a success is fixed too: the decoder of sigrok reads exactly the bytes that were sent, and the chip reads what a device written by another author sends. Who writes the program has not worked on the chip. A protocol that does not fit, or
fits only in part, stays in the table with the reason. Four of the list have a line code in `sw/fabric` since the study of the eFPGA, and the table says which: `dali rgb_led_ws281x tdm_audio usb_power_delivery`.
