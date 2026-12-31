# USB 2.0 low speed

```sh
.venv/bin/python verif/devices/usb/run.py
```

Connect D+ first and D− second. On the shared wires set pull=0 on D+ and
pull=1 on D−. This represents the attached low-speed function's pull-up
winning over the host pull-down on D−. The idle state J is 01, K is 10,
SE0 is 00 and SE1 is 11. Both drivers release the pair between packets.

Give Host and Keyboard separate Timebase instances. Start Keyboard.run
and Checker.run before calling Host.enumerate. The checker takes two
driverless pins and a Report. Its events include timing and edge indices.
Its packets contain PID through CRC, excluding SYNC, stuffing and EOP.
Endpoint receivers and checker run separate instances of the edge decoder.
No endpoint reads the other endpoint's state.

The host drives a continuous 51 ms root reset, sends keep-alives during
recovery, reads 8 then 18 device descriptor bytes, sets the address, waits
for address recovery, reads the 9-byte header and full configuration,
then sets the configuration. Tests also read the HID report descriptor.
Queue eight-byte boot keyboard reports in Keyboard.reports. Host.poll
issues interrupt IN on EP1 at the advertised ten-frame interval. An empty
queue returns NAK. Use Host.sleep_ms for idle frames after reset. The host
schedules keep-alives while these operations run, so an arbitrary external
simulation delay can deliberately starve the bus.

## Wire checks

All section numbers refer to the [USB 2.0 specification][usb]. BT means
one bit time, nominally 2000/3 ns. Each row has an isolated Report.expect
in negatives. A negative case may violate several instances of one rule.

| Rule | Measured requirement | Section | Negative stimulus |
|---|---|---|---|
| LINE | J to K starts a packet, persistent SE1 invalid | [§7.1.7.1][usb] | One BT at 11 |
| SKEW | D+/D− crossing separation below 100 ps in the ideal driver model | [§7.1.3][usb] | 100 ps |
| RATE | 1.5 Mbit/s, host ±500 ppm, function ±15000 ppm | [§7.1.11][usb] | +2000 and +16000 ppm respectively |
| TXJ | Consecutive and same-direction intervals within 25/10 ns of recovered clock. Total relative to nominal ≤25/14 ns downstream, ≤95/150 ns upstream | [§7.1.13.1.1, tables 7-5 and 7-10][usb] | 15 ns paired error or 26 ns consecutive |
| RXJ | Receiver input total jitter ≤75/45 ns downstream and ≤152/200 ns upstream | [§7.1.15.1, table 7-10][usb] | 80, 48 and 160 ns displacements |
| EOPT | Upstream last crossing one BT before SE0, −40 to +100 ns | [Table 7-10, note 11][usb] | −50 ns |
| SYNC | NRZI zero changes polarity, one holds. SYNC is KJKJKJKK | [§§7.1.8, 7.1.10][usb] | SYNC byte 84 hex |
| STUFF | Zero after six ones, counting final SYNC one, including end of packet | [§7.1.9.1][usb] | Seventh one |
| EOP | SE0 1250–1500 ns at source, accept down to 670 ns at receiver, followed by J | [§7.1.13.2.1][usb] | 1200 ns source |
| PID | Supported low-speed PID and complemented upper nibble | [§8.3.1][usb] | Inverted bit 7 |
| SIZE | Whole octets, three-byte tokens, one-byte handshakes, 0–8 data bytes plus PID and CRC | [§§8.4.1, 8.4.4–5][usb] | Nine payload bytes |
| CRC5 | Token CRC on 11 address and endpoint bits | [§8.3.5.1][usb] | Invert last CRC bit |
| CRC16 | Data CRC on unstuffed payload, including zero length | [§8.3.5.2][usb] | Invert last CRC bit |
| ORDER | IN then data or negative handshake, SETUP/OUT then data, ACK only after data | [§§8.4.6, 8.5.3–4][usb] | Orphan ACK |
| TOGGLE | SETUP DATA0, control starts DATA1, interrupt starts DATA0, advance on ACK | [§8.6.1–4][usb] | First interrupt DATA1 |
| TURN | SE0-to-J to next K ≥2 response BT. Within transaction ≤7.5 BT for host, <7.5 BT for captive function | [§7.1.18.1][usb] | 1.8 and 8 BT |
| TIMEOUT | Host waits ≥18 BT before new token after unanswered IN or data needing function handshake | [§7.1.19.1][usb] | Retry at 17 BT |
| KEEP | Active root profile, one isolated EOP every 1 ms ±500 ns after reset | [§§7.1.12, 11.8.4.1][usb] | Late and missing EOP |
| RESET | Continuous root reset ≥50 ms, configurable 10 ms minimum for hub tests | [§7.1.7.5][usb] | 9 ms |
| RECOVER | Allow ≥10 ms after reset before packets | [§9.2.6.2][usb] | Token at 20 µs |

## Interpretation and limits

* Default source checks apply at the connector. Set receiver=True for
  receiver stress instead. The table's total jitter includes clock
  tolerance. Jitter tests displace SYNC edges in both directions and
  verify both endpoint decoders. Rate uses the span between first and
  last differential crossings. The configured edge_error bounds endpoint
  uncertainty per crossing, with 2 ps rounding slack. Short traces cannot
  separate slow phase wander from frequency error. The digital model
  treats paired pin edges as cable skew and groups common-mode transients
  up to 210 ns. It cannot measure analog crossover, termination or slew.
* Direction follows the transaction phase. Start the observer at reset or
  with default toggles. A damaged token or a capture cut mid-transaction
  can make subsequent direction and toggle attribution ambiguous. Visible
  ACK means success to the observer. It cannot prove receipt at the far
  end. The keyboard waits about 17 BT from SE0-to-J for ACK, within the
  16–18 BT window. Only early retries are directly observable. It commits
  address, configuration and IN state on ACK.
* The tests sweep opposite ppm extremes with 0.3 ns oscillator jitter
  and 99 ps skew. The ms parameter scales only long intervals, tested at
  1000000 and 200000 ns. At the slow host frequency extreme, frame
  scheduling caps the interval at 1.0005 ms to respect the separate frame
  limit. A transaction starts only with sufficient frame time remaining.
  Standalone keep-alives are a fixed-phase root-port assumption. The
  specification allows other hub derivations and segmented resets.
* Inject errors via Port.send fault, offsets, eop or Keyboard.faults.
  DROP and CRC16 retries preserve the report until ACK. Control support
  covers the listed descriptors, address and configuration. This is a
  single attached keyboard without hub PRE, suspend/resume, dribble
  compensation, disconnect, detailed HID class requests or exhaustive
  Chapter 9 validation. The checker does not verify descriptor contents.
  Bus contention producing X is raised by the shared Pin.

## Independent comparison

With USB_CAPTURE set to an output filename, enumeration writes the
real-time D+/D− capture as 48 MHz binary samples (bits 0 and 1) and
prints the expected packet bytes. In a disposable Debian container,
sigrok-cli 0.7.2 and libsigrokdecode 0.5.3 decoded reset, 46 keep-alives
and 107 packets. Reassembling the decoded PID, address, endpoint,
payload and CRC fields matched all 107 byte strings. This checks decoding
at sample resolution, which cannot resolve 100 ps skew.

```sh
USB_CAPTURE=usb.bin .venv/bin/python verif/devices/usb/run.py
sigrok-cli -I binary:numchannels=2:samplerate=48000000 -i usb.bin -P usb_signalling:dp=0:dm=1:signalling=low-speed,usb_packet
```

[usb]: https://eater.net/downloads/usb_20.pdf
