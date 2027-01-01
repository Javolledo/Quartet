# MDIO (IEEE 802.3 clauses 22 and 45)

`.venv/bin/python verif/devices/mdio/run.py`. Pins are always `(mdc, mdio)`, times are ns, MDC at most 2.5 MHz.

- `MdioTransmitter(mdc, mdio, period_ns=400, high_ns=None, setup_ns=None, hold_ns=None, timebase=None)`: `send(frame, preamble=32, idle=1)`, `send_bits([0, 1, "z", ...])`. It sends as the station. Clock off and jitter: `Timebase(ppm, jitter_ns)`; then raise `period_ns` (415 for 2 %).
- `MdioController` (same arguments) asks: `write(phy, reg, data)`, `read(phy, reg)`, `c45_write(port, dev, address, data)`, `c45_read(port, dev, address)`. A read returns an `MdioFrame` with `.data` and `.answered`.
- `MdioPhy(mdc, mdio, address=1, registers={}, clause=22, devices=(1, 3), delay_ns=150, jitter_ns=0, suppression=False)` answers: `await phy.run()`, then `.registers`, `.frames`, `.ignored`. Registers of clause 45 are `{(dev, reg): value}`. Try a program with `delay_ns` 0 and 300.
- `MdioReceiver(mdc, mdio)`: `receive(timeout_ns=None)` or `run()` and `.frames`.
- `MdioChecker(mdc, mdio, report, preamble=32, clauses=(22, 45))`: `run()`, `.frames`, and `finish()` at the end.
- `MdioFrame(clause, op, phy, reg, data)`, `.write`, `.read`, `.c45_address`, `.c45_write`, `.c45_read`, `.c45_read_inc`.

Wires: MDIO needs a pull-up (1.5 kOhm at the PHY) and three-state drivers; clause 45 also allows open drain. MDC is driven (the tests pull it down). Levels, clause 45: 1.2 V, VIH 0.84, VIL 0.36, VOH 1.0, VOL 0.2. Clause 22: TTL, VIH 2.0, VIL 0.8 (from memory).

| Rule | Broken when | Paragraph |
| :--- | :--- | :--- |
| `MDIO-PERIOD`, `-HIGH`, `-LOW` | MDC period < 400, high or low < 160 | 22.2.2.11; 45.4.2 |
| `MDIO-SETUP`, `-HOLD` | MDIO of the station < 10 before or after a rising edge | 22.3.4; 45.4.2 |
| `MDIO-DELAY` | MDIO of the PHY later than 300 after a rising edge | 22.3.4; 45.4.2 |
| `MDIO-PRE`, `-ST`, `-OP` | < 32 ones; a clause that is not in `clauses`; op 00 or 11 in clause 22 | 22.2.4.5.2 to .4; 45.3.2 to .4 |
| `MDIO-TA` | write or address without 10; data of a read without the 0 | 22.2.4.5.7; 45.3.7 |
| `MDIO-DRIVE`, `-CONTENTION` | MDIO driven in the first turnaround bit of a read, two drivers, or two that differ | 22.2.4.5.7; 45.3.7 |
| `MDIO-IDLE` | the PHY still drives one clock after its last bit | 22.2.4.5.1; 45.3.1 |
| `MDIO-FRAME` | MDC stops inside a frame (seen by `finish()`) | 22.2.4.5; 45.3 |

## Sources

- Read: [clause 45, IEEE draft of 2002/2003](https://www.ieee802.org/3/ak/public/jan03/WP2p0_cls45.pdf): 45.3, 45.4 and the PICS (160 and 400 ns).
- Clause 22 was **not read**: no full public copy loaded. Its times and frame are those that clause 45 repeats or refers to; the pull-up is from a search excerpt of [802.3-2008](https://opencores.org/websvn/filedetails?repname=1000base-x&path=/1000base-x/trunk/doc/802.3-2008_section2.pdf). The subclause numbers of clause 22 and its op codes are from memory.
- The [decoder of sigrok](https://github.com/sigrokproject/libsigrokdecode/tree/71f451443029322d57376214c330b518efd84f88/decoders/mdio). `sigrok-cli` is not needed: `SIGROK_MDIO_PD=.../decoders/mdio/pd.py` makes `wires_for_sigrok` run its code on `sim_build/mdio.vcd` with a stand-in for `sigrokdecode`; it agreed on all frames. It needs more than 16 ones before a frame (32 or it warns), so it cannot read suppressed preambles, and it calls an unanswered read `TA invalid`.

## Missing, or not seen from the wires

- When the station samples, and wrong data: compare `.frames` with what was meant. A station that keeps driving after a write.
- No meaning of registers (reset, latching bits, suppression bit of register 1), no broadcast address, no MDC above 2.5 MHz, no currents, capacitance or rise times.
