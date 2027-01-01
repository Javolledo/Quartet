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
`ir_rc5`, `mdio`, `xy2-100`, `sdcard_sd`, `dcf77`, `em4305`, `cjtag` and `avr_pdi`.

### The result

Each protocol has two roles, and the chip was tried in both. "First try" is what happened when the program met the device of the other author for the first time. The two times are from the start of the session: first correct bit on a pin, and all the tests of the author green.

| Protocol | The chip as | First try | Last try | Times | What is missing |
|---|---|---|---|---|---|
| [RC-5](../../examples/ir_rc5), infrared remote control | Remote, with and without carrier | Done | | 5 and 10 min | |
| | Receiver, with and without carrier | Done | | | |
| [MDIO](../../examples/mdio), management of Ethernet PHYs, clauses 22 and 45 | Station, 2.4 MHz | Done | | 10 and 14 min | |
| | PHY, 2.5 MHz | In part | | | It needs its data 17 ns before the clock. The standard gives 10: with the 10 ns of the judge it passed, and the author found a phase of the two clocks where 16 ns fail |
| [XY2-100](../../examples/xy2_100), laser scan heads | Controller, 2 MHz | Done | | 9 and 17 min | The axis Z. One of the two forms of status that makers use has a parity bit: the driver gives it only as raw bits |
| | Head, 2 MHz | Done | | | The same |
| [SD card](../../examples/sdcard_sd), SD mode | Host, 1 and 4 lines, 7.5 MHz | Done | | 10 and 27 min | Several blocks in one command |
| | Card, 1 line, 2.5 MHz | In part | | | Its outputs move 46 ns after the edge of the clock, and the standard allows 14 after the identification. The mode of 4 lines |
| [DCF77](../../examples/dcf77), time by radio, behind the receiver | Transmitter | Done | | 7 and 67 min | The carrier of 77.5 kHz and its phase modulation: the wire is the one of a receiver module |
| | Clock | Done | | | The same |
| [EM4305](../../examples/em4305), RFID tag of 125 kHz | Tag | Done | | 12 and 27 min | |
| | Reader | **Failed**: it began the next command in the middle of the last bit of an answer | Done, after one correction of 23 minutes | | |
| [cJTAG](../../examples/cjtag), JTAG on two wires, format OScan1 | Controller, 5 MHz | Done | | 10 and 19 min | The long activation, and the other formats |
| | Device, 5 MHz | Done | | | The same. Its data come 35 to 42 ns after the edge. The standard is not free, and a chip of TI promises 20 |
| [PDI](../../examples/avr_pdi), programming of AVR XMEGA | Programmer, 7.5 MHz | Done | | 10 and 26 min | |
| | Device, 4 MHz | Done | | | |

**How it was judged.** [`real/NAME/protocol.py`](real) joins the program with the device of the other author, which also checks the times of the standard. [`real/NAME/judge.py`](real) gives the same wires to sigrok. Both use the bytes of `named.py SEED NAME`, and both have to notice a wrong bit.
The logs of the authors are next to them, with their questions and mistakes.

```sh
.venv/bin/python -B verif/bench/run.py -j 4 $(dirname verif/draw/real/*/protocol.py)                                                # the two ends
for judge in verif/draw/real/*/judge.py; do verif/sigrok/sim_build/venv/bin/python -B $judge --bad; done        # sigrok, as in verif/sigrok
```

**What was changed after they met.** Nothing in a program, except what the table says under "last try". Two faults of the devices: the checker of PDI looked at the clock and the data in an order that depended on the simulator when both change at once, and the
one of the SD card measured the outputs of a card from the rising edge, which is right at 50 MHz only. The figure 41 of the SD specification 1.10 has the falling edge.

**What a recording of a real device changed later.** The PDI device had passed everything above. On 1 January the [recordings of a real XMEGA](../captures/differences.md) were played into it: 1,152 of 1,153 answers were equal, and one was not.
The chip stayed in the programming mode when the programmer left it in a way that the device of the other author did not use. `target.s` is corrected since then, so it is not the program of the draw any more. The MDIO recordings were equal at once.

**What the judge cannot see.** The device and the decoder of the SD card have no data lines, so the blocks are checked by a card and a host that the judge wrote, with the CRC16 of Python. No decoder shows everything: the one of EM4305 loses the ones at the end of a command, the
one of PDI stops with an error at a BREAK, the one of XY2-100 reads positions of 18 bits wrong, and the one of SD calls the answer to CMD7 by the name of another.

**What was not perfect in the method.** The list of processes of the computer showed some lines of the work of the other author to two of the sixteen sessions (the devices of RC-5 and MDIO), when their files were already written. `named.py` got the part that makes the bytes three minutes after the draw,
with the rule that was published before. None of the eight has been on a real bus.
