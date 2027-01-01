# SpaceWire link model (ECSS-E-ST-50-12C)

Run self-test: `.venv/bin/python -B verif/devices/spacewire/run.py`

## Interface

Wires follow the chip view: `(d_in, s_in, d_out, s_out)` — the node drives `d_in/s_in` and reads `d_out/s_out`.
- `Node(d_in, s_in, d_out, s_out, config=None, **kwargs)`: `NodeConfig` sets `init_mbps` (10.0), `run_mbps` (10.0), `ppm`, `jitter_ns`, `skew_ns`, `fct_delay_ns`, `rx_credit_max` (56), `link_start`, `auto_start`, `link_disabled`, `disconnect_ns` (850).
- Calls: `run()`, `wait_run(timeout_ns)`, `send_packet(data, end="EOP")`, `packets()`, `send_time(n, flags=0)`, `time_codes()`.
- Faults: `inject_parity_error()`, `inject_silence(duration_ns)`, `inject_credit_error(kind="data"|"fct")`, `inject_escape_error(follow="ESC"|"EOP"|"EEP")`, `inject_early(char, in_state)`, `inject_ds_error()`, `inject_first_bit_error()`.
- `Checker(d_in, s_in, d_out, s_out, report, rate_margin_ns=0.2, reaction_ns=2000.0, character_ns=None)`: listens passively to driverless pins and checks only what the chip drives on `d_out/s_out` (`d_in/s_in` may be `None` for single-direction checks).

## Checker rules (ECSS-E-ST-50-12C)

| Rule | Checked requirement on chip outputs (`d_out`, `s_out`) | Clause |
|---|---|---|
| `DS` | Exactly one of Data and Strobe changes per bit; controlled reset without simultaneous edges | §6.5.1, §6.5.2, §5.4.3 |
| `RATE` | 10 Mb/s ±10% before Run (90.91–111.11 ns); ≥2 Mb/s in Run (≤500 ns); no early rate change | §6.6.1, §6.6.5, §6.6.6 |
| `PARITY` | First bit after reset is 0 (Strobe rises first); odd parity across prev bits + DC + P | §7.4, §8.5.2.5 |
| `ESC` | `ESC` followed only by `FCT` (`NULL`) or `Data` (`Time-Code`), never `ESC`/`EOP`/`EEP` | §7.3, §8.5.3.7.4 |
| `ORDER` | First char is `NULL`; only `NULL` in Started; `NULL`/`FCT` in Connecting; N-Char/Time-Code in Run | §8.5.2.5–§8.5.2.7 |
| `CREDIT_TX` | Never transmit an N-Char without credit from peer FCTs | §8.3, §8.5.3.8 |
| `CREDIT_MAX` | Outstanding credit granted by chip FCTs never exceeds 56 (7 FCTs) | §8.3 |
| `SILENCE` | Fall silent to `(0, 0)` on peer error/disconnect or 12.8 µs Started/Connecting timeout | §8.5.2.2–§8.5.2.6, §8.5.3.7 |
| `WAIT` | Stay silent ≥17.46 µs (`ErrorReset` 5.82 µs + `ErrorWait` 11.64 µs) before restarting, and again after a peer error in `ErrorWait` or `Ready` | §8.5.2.2–§8.5.2.4 |
| `RESET` | Strobe and Data go to 0 one after the other: not closer than the shortest bit, nor more than 555 ns apart | §8.11.1 |

`reaction_ns` is the time to fall silent after a parity error or a disconnect, and `character_ns` after an escape or credit error.
The standard gives neither. If `character_ns` is longer, `WAIT` allows for a chip that is still reading what came before.
Every rule has a planted error in `test_self.py`.

## Not modelled

- LVDS electrical levels, common-mode voltage, connectors, cables, and propagation delay.
- Routing switches, wormhole routing, path/logical addressing, and RMAP (network/packet layers above EOP/EEP).
- Distributed interrupts and Rev.1 broadcast codes (time-code flags T6..T7 are carried raw without Rev.1 semantics).
- Upper bit-rate limit (200/400 Mb/s) and jitter/skew eye-opening budget equation (§6.6.4).
