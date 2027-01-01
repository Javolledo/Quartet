# USB 1.1/2.0 low and full speed

```sh
.venv/bin/python verif/devices/usb/run.py
```

Connect D+ first and D− second. Pass `speed="low"` (default, 1.5 Mbit/s)
or `speed="full"` (12 Mbit/s) to Host, Keyboard and Checker. For low speed
set pull=0 on D+ and pull=1 on D− (idle J is 01, K is 10). For full speed
set pull=1 on D+ and pull=0 on D− (idle J is 10, K is 01). SE0 is 00 and
SE1 is 11. Both drivers release the pair between packets.

Give Host and Keyboard separate Timebase instances. Start Keyboard.run
and Checker.run before calling Host.enumerate. The checker takes two
driverless pins and a Report. Its events include timing and edge indices.
Its packets contain PID through CRC, excluding SYNC, stuffing and EOP.
Endpoint receivers and checker run separate instances of the edge decoder.
No endpoint reads the other endpoint's state.

The host drives a continuous 51 ms root reset, sends keep-alives (low speed)
or SOF tokens (full speed) during recovery, reads 8 then 18 device
descriptor bytes, sets the address, waits for address recovery, reads the
9-byte header and full configuration, then sets the configuration. Tests
also cover address-first and double-reset enumeration orders and the HID
report descriptor. Queue eight-byte boot keyboard reports in
Keyboard.reports. Host.poll issues interrupt IN on EP1 at the advertised
ten-frame interval. An empty queue returns NAK. Use Host.sleep_ms for idle
frames after reset. The host schedules keep-alives/SOFs while these
operations run, so an arbitrary external simulation delay can deliberately
starve the bus.

Host.control takes type, request, value, length and optional `index`
(wIndex) and `payload` (OUT data, exactly wLength bytes). This profile
uses eight-byte EP0 packets. Data starts at DATA1. Status uses DATA1 in
the opposite direction, or IN without data (§§8.5.3, 9.3).

NAK is flow control (§§5.3.2, 8.6.3). Host counts it in `naks`, separately
from error retries. The `naks` argument to Host sets the EP0 retry limit
(default 1000 per transaction). Host.transaction accepts an override for
any endpoint. Exhaustion raises TimeoutError on EP0 and returns None on
other endpoints, which default to a single poll. The model retries in
the next frame, or after a frame duration without a running frame clock.
This spacing is a host policy. SETUP must be acknowledged.

## Wire checks

All section numbers refer to the [USB 2.0 specification][usb]. BT means
one bit time (nominally 2000/3 ns low speed, 1000/12 ns full speed).
Each row has an isolated Report.expect in negatives. A negative case may
violate several instances of one rule.

| Rule | Measured requirement | Section | Negative stimulus |
|---|---|---|---|
| LINE | J to K starts a packet; SE1 and same-polarity SE0/SE1 glitches invalid | [§7.1.7.1][usb] | One BT at 11 or 50 ps SE0 glitch |
| SKEW | Distance of the D+ and D− edges ≤1.06 ns (FS) or ≤19.9 ns (LS). Derived from the crossover voltage, see below | [§7.1.2.1, table 7-7][usb] | 0.1 ns (LS) and 0.01 ns (FS) more |
| RATE | LS 1.5 Mbit/s: host ±500 ppm, function ±15000 ppm; FS 12 Mbit/s: host ±500 ppm, function ±2500 ppm | [§7.1.11, tables 7-9, 7-10][usb] | LS +2000/+16000 ppm; FS +3000 ppm |
| TXJ | Whole-packet driver jitter relative to recovered clock ≤25/10 ns (LS) or ≤2.0/1.0 ns (FS); total jitter relative to nominal ≤25/14 ns down, ≤95/150 ns up (LS) or ≤3.5/4.0 ns (FS) | [§7.1.13.1.1, tables 7-5, 7-9, 7-10][usb] | 15 ns paired, 26 ns consecutive, or whole-packet wander |
| RXJ | Receiver input total jitter ≤75/45 ns down, ≤152/200 ns up (LS) or ≤18.5/9.0 ns (FS) | [§7.1.15.1, tables 7-9, 7-10][usb] | 80, 48 and 160 ns displacements |
| EOPT | Last crossing one BT before SE0: −40 to +100 ns upstream (LS), −2 to +5 ns both directions (FS) | [Tables 7-9, 7-10, note 11][usb] | −50 ns |
| SYNC | NRZI zero changes polarity, one holds. SYNC is KJKJKJKK | [§§7.1.8, 7.1.10][usb] | SYNC byte 84 hex |
| STUFF | Zero after six ones, counting final SYNC one, including end of packet | [§7.1.9.1][usb] | Seventh one or missing final stuff bit |
| EOP | Source SE0 1250–1500 ns (LS) / 160–175 ns (FS); receiver ≥670 ns (LS) / ≥82 ns (FS), followed by J | [§7.1.13.2.1, tables 7-9, 7-10][usb] | 1200 ns / 1550 ns LS, 150 ns FS |
| PID | Supported speed PID (plus SOF at FS) and complemented upper nibble | [§8.3.1, table 8-1][usb] | Inverted bit 7 |
| SIZE | Whole octets, 3-byte tokens/SOF, 1-byte handshakes, 8-byte SETUP data, 0–8 (LS) or 0–64 (FS) data bytes plus PID and CRC | [§§8.4.1–5, 9.3][usb] | Nine LS payload bytes or 4-byte SETUP |
| CRC5 | Token/SOF CRC on 11 bits | [§8.3.5.1][usb] | Invert last CRC bit |
| CRC16 | Data CRC on unstuffed payload, including zero length (0000 hex) | [§8.3.5.2][usb] | Invert last CRC bit or FFFF on ZLP |
| ORDER | Valid token/data/handshake sequence; host ACK required after valid IN data; no NAK/STALL on SETUP; no doubled handshake | [§§8.4.6, 8.5.3–4][usb] | Orphan ACK, missing host ACK, or NAK/STALL on SETUP |
| TOGGLE | SETUP DATA0, control starts DATA1, interrupt starts DATA0, advance on ACK. SET_CONFIGURATION, SET_INTERFACE and CLEAR_FEATURE(ENDPOINT_HALT) go back to DATA0 | [§§8.6.1–4, 9.1.1.5, 9.4.5][usb] | First interrupt DATA1, or no return to DATA0 after each request |
| ADDR | Single attached device only answers assigned address after SET_ADDRESS recovery | [§9.2.6.3][usb] | Response to address 6 after SET_ADDRESS(5) |
| TURN | SE0-to-J to next K (or keep-alive) ≥2 response BT. Within transaction ≤7.5 BT host, <7.5 BT captive function | [§7.1.18.1][usb] | 1.8 and 8 BT |
| TIMEOUT | Host waits ≥18 BT before new token after unanswered IN, data needing handshake, or corrupted response | [§7.1.19.1][usb] | Retry at 17 BT or 5 BT after CRC16 |
| KEEP | Active root profile, one isolated EOP (LS) or SOF (FS) every 1 ms ±500 ns after reset (paused during reset SE0) | [§§7.1.12, 11.8.4.1][usb] | Late and missing EOP |
| RESET | Continuous root reset ≥50 ms, configurable 10 ms minimum for hub tests | [§7.1.7.5, table 7-13][usb] | 9 ms |
| RECOVER | Allow ≥10 ms after reset before non-SOF packets | [§9.2.6.2][usb] | Token at 20 µs |

## Interpretation and limits

* Default source checks apply at the connector. Set receiver=True for
  receiver stress instead. The table's total jitter includes clock
  tolerance. Jitter tests displace edges in both directions and verify
  both endpoint decoders. Rate uses the span between the first and last
  same-direction differential crossings so constant rise/fall skew cancels.
  The configured edge_error bounds endpoint uncertainty per crossing, with
  2 ps rounding slack. Short traces cannot separate slow phase wander from
  frequency error. The digital model pairs the edges
  of both pins and groups common-mode transients up to 210 ns (LS) or 14 ns (FS). It
  cannot measure analog crossover, termination or slew.
* The 100 ps of table 7-12 (T_SKEW, §7.1.3) belong to the cable, not to
  the driver, so they are not a rule here. For the driver the standard
  gives the crossover voltage, 1.3 to 2.0 V. With equal edges from 0 to
  3.3 V that last the shortest time allowed, 4 ns (FS) or 75 ns (LS), two
  edges that start 1.06 or 19.9 ns apart still cross inside. This is our
  derivation, for a model without analog levels.
* Direction follows the transaction phase. Start the observer at reset or
  with default toggles. A damaged token or a capture cut mid-transaction
  can make subsequent direction and toggle attribution ambiguous. Visible
  ACK means success to the observer. It cannot prove receipt at the far
  end. The keyboard waits about 17 BT from SE0-to-J for ACK, within the
  16–18 BT window. The checker does not count an ACK or host data that
  come 18 BT or more after the last packet. For an ACK between 16 and
  18 BT it takes either toggle next. The keyboard commits address,
  configuration and IN state on ACK.
* `Checker(interfaces={number: endpoint addresses})` says which toggles
  SET_INTERFACE resets. Without it, interface 0 has all the endpoints.
* A STALL raises `Stalled`, a ValueError, so a test can tell a refused
  request from a broken one.
* The tests sweep opposite ppm extremes with 0.3 ns (LS) or 0.05 ns (FS)
  oscillator jitter and 99 ps skew. Others use 197 ps and the limit. The ms parameter scales only long
  intervals, tested at 1000000 and 200000 ns. At the slow host frequency
  extreme, frame scheduling caps the interval at 1.0005 ms to respect the
  separate frame limit. Before each attempt the host budgets worst-case
  stuffing, EOPs, turnaround and timeout at the slowest allowed rate,
  using eight bytes at low speed and the maximum IN payload or actual OUT
  length at full speed. It rounds up to whole microseconds and keeps
  41 full-speed bit times before SOF plus the conservative 20-bit low-speed
  prefix allowance (§11.3.3). Standalone keep-alives/SOFs are a fixed-phase root-port
  assumption. The specification allows other hub derivations and segmented
  resets.
* Inject errors via Port.send fault, offsets, eop or Keyboard.faults.
  DROP and CRC16 retries preserve the report until ACK. Control support
  covers the listed descriptors, address and configuration. This is a
  single attached keyboard without hub PRE, suspend/resume,
  disconnect, detailed HID class requests or exhaustive
  Chapter 9 validation. The checker does not verify descriptor contents.
  Bus contention producing X is raised by the shared Pin.
* Endpoints and the checker in receiver mode tolerate one apparent extra
  NRZI one at EOP (§7.1.9.1). The source checker still requires whole
  octets. Seven consecutive ones and bad CRCs remain errors. So does a
  missing final stuffed zero, which a sender must send, although a
  receiver has to accept the packet without it (§7.1.9.1).

## Independent comparison

With USB_CAPTURE set to an output filename, enumeration writes the
real-time D+/D− capture as 48 MHz binary samples (bits 0 and 1) and
prints the expected packet bytes. Replaying the 48 MHz capture through
the unmodified `libsigrokdecode` `usb_signalling` decoder matched reset
and all 107 packet byte strings verbatim. This checks decoding at sample
resolution, which cannot resolve the skew.

```sh
USB_CAPTURE=usb.bin .venv/bin/python verif/devices/usb/run.py
sigrok-cli -I binary:numchannels=2:samplerate=48000000 -i usb.bin -P usb_signalling:dp=0:dm=1:signalling=low-speed,usb_packet
```

[usb]: https://eater.net/downloads/usb_20.pdf
