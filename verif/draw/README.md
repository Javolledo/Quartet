# Random protocol draw

`draw.py` generates serial protocols from one seed so the chip can be tested on unseen protocols. It uses SHA-256 counter mode and fixed-precision `Decimal` math (Python 3.11+ standard library only) for byte-identical output on any machine.

```sh
python3 verif/draw/draw.py SEED N [OUT_DIR]
```

`OUT_DIR` (default `drawn`) has to be inside the repository. Each protocol folder holds `spec.md` (data sheet, <=250 words), `device.py` (bench transmitter, receiver and checker backed by `engine.py`), and `vectors.json` (payloads, bits and wire transitions).

## Family

Every property is drawn independently:

| Property | Values |
|---|---|
| Wires | `single`, `clk_dev`, `clk_chip`, `diff` (D+/D-), `open_drain` (pull-up, 5–15 ns rise) |
| Line code | NRZ, NRZI (1/0), Manchester (01/10), biphase (mark/space), RZ (25–75%), PWM, PDM, 4-PPM, or random 2–4 state, 2–4 chip/bit machine (~1/3) |
| Rate / Clock | 10 kbit/s–10 Mbit/s (log-uniform); 50 ppm–2% error (run-limited) + 1–4% jitter |
| Coding | None or 3–9 bit self-sync LFSR; none, equal-bit, or ones stuffing (`n`=3..7) |
| Frame / Check | 4–16 b preamble, 8–16 b start, MSB/LSB, fixed/in-frame/end-of-signal/illegal-symbol (1–64 B); none, parity, or 4–32 b CRC |
| Conversation | Listen, speak, or command-and-answer (reply within 3 bits–1 ms) |

## Public beacon

We use **drand quicknet** (`52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971`, 3 s period, genesis `1692803367`). Before hardware freeze, a future round `ROUND = floor((utc - 1692803367)/3) + 1` is committed. Once published, anyone repeats the draw:

```sh
SEED=$(curl -s https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/public/$ROUND | python3 -c "import json,sys; print(json.load(sys.stdin)['randomness'])")
python3 verif/draw/draw.py "$SEED" 20
```

## Redraws and exclusions

Redrawn only when physically impossible for a 60 MHz synchronous chip: shortest wire level <75 ns (4.5 clocks, including CLK half-periods); `illegal_symbol` on 1-chip NRZ/NRZI; `end_of_signal` on unclocked codes with unbounded idle runs; or reply deadline shorter than the end-of-signal gap. Analog and multi-level signaling are excluded.
