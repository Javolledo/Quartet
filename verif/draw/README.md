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

We use **drand quicknet** (`52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971`, 3 s period, genesis `1692803367`). The number of a future round, `ROUND = floor((utc - 1692803367)/3) + 1`, is published first. When the round comes, anyone can repeat the draw:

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

### The rules of the draw

Published before the number exists. Nothing here changes afterwards.

- **Number:** round **35337112** of drand quicknet, due on 1 January 2027 at 14:45:00 UTC. `named.py` with its `randomness` gives the eight names. There is one draw. The table below has all eight, also those that fail or do not fit.
- **The chip** is the one of the layout, and `src/` does not change. `sw/` only changes if somebody finds a fault in it, and then the table says so.
- **Who writes the program:** for each name a new session of an AI model that knows nothing of this project. It gets a clean copy of the public repository, the name and the web, one try of at most two hours, and no help.
- **Who writes the device** at the other end: a session of another model, from the standard, without seeing the program or its tests.
- **The judge** is sigrok: it has to read exactly the bytes that the chip sent, in order and nothing else. The bytes come from the SHA-256 of the `randomness` and the name. If the protocol has an answer or another role, the chip also has to read what the device sends. One planted error in each has to be noticed.
- **First try and last try.** The table gives the result when the two parts meet for the first time, and after at most two corrections by the same author, who then sees what failed.
- **Done** means both directions, if the protocol has them, at a rate that its standard allows. Anything less is **in part**, and the table says what is missing.

```sh
ROUND=35337112
SEED=$(curl -s https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/$ROUND | python3 -c "import json,sys; print(json.load(sys.stdin)['randomness'])")
python3 verif/draw/named.py "$SEED"
```

Drawn on 1 January 2027 at 15:45 local time, 14:45 UTC. The `randomness` is `d81d3778b4d0c4d2531d14c99aa8f6f16fdec983810d272e7458aacee8173221`, and the eight names are
`ir_rc5`, `mdio`, `xy2-100`, `sdcard_sd`, `dcf77`, `em4305`, `cjtag` and `avr_pdi`. Their authors are working on them.
