# Classical CAN 2.0A and 2.0B

```sh
.venv/bin/python verif/devices/can/run.py
```

Connect each Node to the same pulled-up wire with its own driver and
Timebase. Dominant pulls low, recessive releases. Start Checker.run on
a driverless pin before SOF. The checker uses its own clock and records
frames, errors and overload count. Nodes and checker use separate instances
of the streaming decoder. The encoder has a separate stuffing path.
Timebase delays are calculated in integer ps to avoid Timer rounding errors.

Start Node.attempt on an idle bus, with a Frame to contend for arbitration
or without one to receive (pass `timeout_ns` to raise `TimeoutError` if no
SOF arrives). A loser switches to receiving and ACKs the winner. Node.receive
listens continuously. Node.send retries a pending frame, with a configurable
attempt bound. Node.recover also accepts `timeout_ns`. The model accepts
standard and extended frames, including remote requests with DLC but no
payload. Use fault on attempt to change the transmitted encoding, ack=False
to suppress ACK, or overloads to request delay after a frame.

## Timing

[CAN 2.0 Part B §10][spec] defines the segments (and §9 gives the 1.58%
oscillator tolerance bound). Defaults are 1 sync,
7 propagation, 4 phase 1 and 4 phase 2 quanta with SJW 2. Sampling is at
12/16 or 75%. SOF restarts the receiver clock. A later recessive-to-dominant
edge can lengthen phase 1 or shorten phase 2 by at most SJW. The model uses
continuous phase error with ps rounding. The [oscillator tolerance
equations][osc] give min(2/(20×16), 4/(2×(13×16−4))) = 0.00625.
The sweep tests both signs of ±6250 ppm against the opposite endpoint,
with 0.05 ns jitter at 125, 250, 500 and 1000 kbit/s.

## Checks

Sections refer to [Bosch CAN 2.0 Part B][spec]. Every row has an isolated
Report.expect control in negatives or malformed_flags.

| Rule | Limit and section | Negative stimulus |
|---|---|---|
| RATE | Falling-edge interval after arbitration through CRC within [oscillator tolerance][osc], §§3.2.1, 9–10 | +8000 ppm |
| STUFF | Complement after five identical bits through CRC sequence, §6 | Inverted stuff bit |
| CRC | Zero remainder for polynomial 4599 hex, §3.2.1 | Invert low CRC bit before stuffing |
| CRCDEL | One recessive CRC delimiter, §3.2.1 | Dominant |
| ACK | Dominant ACK slot, §§3.2.1, 7.1 | Lone transmitter |
| ACKDEL | One recessive ACK delimiter, §3.2.1 | Dominant |
| EOF | Receiver checks first six of seven recessive bits, §§3.2.1, 5 | Dominant third bit |
| FLAG | Visible active or overload flag 6–12 dominant bits including superposition, §§3.2.3–4 | Four dominant bits |
| DELIM | Eight recessive bits, eighth dominant starts overload, §§3.2.3–4 | Fifth dominant |
| OVERLOAD | At most two requested delays, §3.2.4 | Three consecutive overloads |

RATE estimates integer bit counts from adjacent falling edges with an
allowance of twice configured jitter plus 2 ps per bit. It assumes an
ideal bus and a common nominal rate. It starts with the first falling edge
after standard IDE or extended RTR, counted without stuff bits. Earlier
edges can come from different contenders, and receivers drive ACK.
Phase corrections, missing edges and propagation delay can bias this
estimate. No wire-only observer can recover each node's internal sample
point or error counters.

## Coverage and limits

Tests check three-way standard/extended and remote/data arbitration,
last-bit arbitration at ±6250 ppm, immediate retry after losing,
all-zero/all-one payloads, CRC-adjacent bit stuffing (00000→1 and 11111→0),
CRC-15/CAN check value 059E for ASCII 123456789, ACK, active and passive
error flags, second errors during error-delimiter recovery, stuck-dominant
flags (>12 bits), overload after EOF and after error delimiters,
3rd-intermission-bit SOF, TEC/REC, passive suspend, bus-off and explicit
recovery after 128 groups of 11 recessive bits (§8). The passive ACK
exception keeps TEC at 128 without another dominant driver. A successful
receive above 127 sets REC to 127, one of the permitted choices.

This is a digital link model. No transceiver, cable, CAN FD, acceptance
filters or bit-rate discovery. A passive error flag can look identical
to idle. The observer identifies errors by their first visible symptom,
not the offending node. Tests do not exhaust §8 combinations, late joins
mid-frame, or independent bus-off recovery under heavy traffic. These
public references do not establish ISO conformance.

A temporary callback adapter replayed recorded transitions through the
unmodified [sigrok CAN decoder][pd]. Standard 123 with bytes 61 62 63
and extended 1ABCDE with 78 79 7A agreed (hex). For remote 555, DLC 3,
sigrok recognized the identifier, DLC and RTR but emitted bytes 3F 77 7F
when the capture included trailing idle. Its last-data-bit calculation
uses DLC even for RTR. This checker keeps the data field empty per §3.2.2.

[spec]: https://tech-tools.com/files/can2spec.pdf
[osc]: https://www.kvaser.cn/wp-content/uploads/2015/04/boschcia99-can-bit-timing.pdf#page=6
[pd]: https://github.com/sigrokproject/libsigrokdecode/blob/master/decoders/can/pd.py
