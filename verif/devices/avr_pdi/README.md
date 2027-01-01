# AVR PDI on two wires
Run `python verif/devices/avr_pdi/run.py` with the cocotb interpreter. Set PDI_VCD to an absolute file for a trace.
Pins in order [PDI_CLK, PDI_DATA]. Use 0 and VCC, common ground, push-pull CLK from the programmer,
half-duplex DATA. Both idle high here. Use the bench's fast weak pulls. Avoid strong pulls and reset
capacitors ([AVR1005 §5.1][hw]). A held output models the target's bus keeper (AU §32.3.8).

- `Transmitter(pins, Timebase(ppm, jitter_ns), hz=1_000_000)` clocks `send(bytes)`, `bits(iterable)`
  (None releases DATA), `enable(lead_ns=2000)` and `send_break(length=12)`. Await each call.
- `Receiver(pins).receive(count=1, timeout_ns=None)` returns bytes, skips BREAK and raises on bad frames.
  `receive_frame()` returns Character(data, idle, errors) with data None for BREAK.
- `Programmer` extends Transmitter. Await `transfer(request, read=0, timeout_cycles=256)` for reply bytes.
  Supply the opcode and operands in wire order, e.g. `await p.transfer([0x82], 1)` reads CTRL.
- Start `Target(pins, memory=None, enable=False).run()` and `Checker(pins, report).run()` first.
  Set enable=True on both for entry checks and call p.enable(). Default assumes an active link.
  Both log transactions as (opcode, operand bytes, reply bytes) per execution. Checker.bytes logs good frames.
  Checker accepts commands=False for raw bytes and enables=lambda: (host_on, target_on) for ownership.
  Call checker.finish() before report.clean(). Test controls break each rule separately.

## Checks and sources
- LEAD, LATE, ENABLE — [AU][au] §32.3.1, [64A1U][ds] table 37-18. From listener start or DATA rising,
  hold high >1 µs (worst tEXT), begin within 100 µs of that threshold, then 16 high samples.
- SLOW — AU §32.3.2, about 10 kHz minimum. FAST — max_hz=25_000_000, conservative 3.3 V test
  setting from 64A1U fig. 38-82, no guaranteed universal maximum. Compare consecutive falling edges.
  Tested 10 kHz to 25 MHz, including 24 MHz at +500 ppm with 0.25 ns jitter.
- EDGE, PARITY, STOP — AU §§32.3.3–6. Allow one change after falling while low, sample rising.
  Low start, eight LSB first, even parity, two high stops. ≥12 lows signal BREAK, one high separates BREAKs.
- GUARD, RETURN, TURN — AU §§32.3.7–8, table 32-1. Before target 128/64/32/16/8/4/2/2 high bits
  by CTRL index, before programmer ≥1. Probe drivers at rising edges only.
- OPCODE, REPEAT, REG, SHORT — AU fig. 32-14, §§32.5.6, 32.6.4, 32.7.1–3. Reject reserved forms,
  repeated REPEAT, reserved register bits and unfinished frames or instructions. Errors recover on BREAK (§32.5.4).
- All eight opcodes, little-endian pointer (§32.6.2), KEY status (§32.5.3) and sparse memory dict (default FF).
  No NVM access gating, flash operations, analog collision recovery, automatic disable or JTAG.
- Replayed VCD with unmodified [sigrok decoder][pd] via callback adapter, without sigrok-cli.
  All 84 bytes and 24 mnemonics matched. Its one-stop and 11-low checks differ from AU §32.3.3.

[au]: https://ww1.microchip.com/downloads/en/DeviceDoc/Atmel-8331-8-and-16-bit-AVR-Microcontroller-XMEGA-AU_Manual.pdf#page=394
[ds]: https://ww1.microchip.com/downloads/en/DeviceDoc/ATxmega128A1U-64A1U-Data-Sheet-DS40002058A.pdf
[hw]: https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ApplicationNotes/ApplicationNotes/doc8169.pdf#page=10
[pd]: https://github.com/sigrokproject/libsigrokdecode/blob/71f451443029322d57376214c330b518efd84f88/decoders/avr_pdi/pd.py
