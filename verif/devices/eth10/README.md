# 10BASE-T

```sh
.venv/bin/python verif/devices/eth10/run.py
```

**The chip interface uses four digital pins after signal slicing.**
Each direction has a positive and a negative wire. Both low means
idle, 10 means positive, 01 negative, 11 invalid. Set pull=0 on all
four. In the tests pins 0/1 carry traffic from A to B and 2/3 from B
to A. No separate clock, carrier or collision pin is required. This
interface preserves the positive end pulse and normal link pulses.
Analog signal amplitudes and the AUI control circuits are outside it.

Give each Endpoint its TX pair, RX pair, Timebase, six MAC bytes and
four IPv4 bytes. Start Checker.run with the two driverless pairs and
a Report. Start Endpoint.run on each listening end and Endpoint.link
for long idle periods. Each uses its own clock. Receive and checker
instances share a decoder and have separate edge histories. The checker
observes only pins and simulation time. Its frames contain direction and
destination through FCS. The times list gives carrier onset in ns.

Endpoint.resolve broadcasts an [ARP][arp] request. Once the reply has
populated cache, ping sends [ICMP echo][icmp] over [IPv4][ip]. Replies
retain identifier, sequence and data. Endpoint.replies holds the source
and echo body. Endpoint.send transmits a single raw frame including FCS.
Use fault, offsets, gap, jam, force and eof to perturb it. For half duplex
set half=True at both ends and the observer. Endpoint.transmit retries
with truncated binary exponential backoff, 512 BT slots and a default
limit of 16 attempts.

## Wire checks

References are to [IEEE 802.3-2012 section one][std]. BT is one 100 ns
bit time. Every row has an isolated Report.expect control in negatives
or collision.

| Rule | Measured requirement | Clause | Negative stimulus |
|---|---|---|---|
| PAIR | One asserted polarity during activity, per digital mapping | [§§7.3.1, 14.2.1.1][std] | Both high |
| MANC | Transition at every midpoint, 0 positive to negative, 1 negative to positive | [§7.3.1.1][std] | Suppress midpoint |
| RATE | 10 Mbit/s ±100 ppm | [§7.3.2][std] | +101 ppm with no jitter |
| JITTER | DI receiver ±12 ns preamble and ±18 ns frame, or RD ±13.5 ns | [§§7.5.2.2, 14.3.1.3.1][std] | 23 ns edge shift |
| PRE | 56 alternating bits by default, configurable 47-bit receive stimulus | [§§3.2.1, 4.2.5, 7.5.2.2][std] | Flip bit 8 |
| SFD | D5 hex LSB first | [§§3.2.2, 4.2.6][std] | Flip bit 1 |
| SIZE | Whole octets, basic untagged frame 64–1518 bytes from destination through FCS | [§4.4.2][std] | 63 and 1519 bytes |
| FCS | Reflected CRC-32 over destination through pad, least significant byte first | [§§3.2.9, 4.2.4.1.2][std] | Invert last bit |
| EOF | Positive TP_IDL from last rising crossing, digital window 2.25–6 BT | [§14.3.1.2.1, fig. 14–11][std] | 180 ns |
| GAP | ≥96 BT from last data bit end to next preamble on same transmitter | [§§4.2.3.2.2, 4.4.2][std] | 95 BT |
| NLP | Single positive pulse, digital window 0.85–1.30 BT | [§14.3.1.2.1, fig. 14–13][std] | 60 ns |
| LINK | Silence after data or pulse until next pulse 8–24 ms, traffic restarts timer | [§14.2.1.1][std] | 6 ms or silent 25 ms |
| JAM | Collision in half duplex, finish preamble/SFD then 32 jam bits, or 32 after detection during data | [§§4.2.3.2.4, 4.2.5, 4.4.2, 14.2.1.4][std] | Jam shortened to 12 bits |

## Interpretation and limits

* The two jitter tests use different observation points. Set profile to
  di for the DTE receiver test or rd for the twisted-pair receiver.
  The tests exercise opposite ±100 ppm endpoints, seeded random jitter
  and explicit extremes on successive midpoints, for minimum and maximum
  frames. The 47-bit preamble uses the suffix of a normal preamble.
  The observer recovers 50 ns slots with rolling phase correction and
  intersects the allowed clock periods of all transitions referenced
  to carrier onset, with 2 ps slack. A uniform trace uses the tighter
  quantization window. On a jittered short frame, several rates may fit.
  A large shift can instead present as missing Manchester coding.
* Figures 14–11 and 14–13 specify voltage envelopes. The binary pulse
  windows above are model choices. The end pulse spans the final positive
  half-cell if the last bit was one. After a zero it starts at the next
  boundary. The 300 ns and 100 ns defaults lie inside the respective
  templates. GAP uses the transmit minimum, allowing the fastest clock.
  No receive gap shrinkage through repeaters is simulated.
* Collision means overlapping Manchester activity. A single link pulse
  does not count. A negative half-cell latches detection, then the
  transmitter completes its current bit or header and jams with alternating
  bits. Without an internal collision pin the checker allows 0–2 BT
  between observed overlap and the 32-bit jam, after any remaining header.
  This estimate cannot identify jam contents or the exact detection edge.
  Tests include simultaneous start, a forced start during data and recovery
  by backoff. No late-collision policy, jabber, SQE or propagation model.
* Link tests use ms=1000000 ns and a shortened 10000 ns. The observer
  starts its silence timers when started. The receiver skips isolated
  pulses. Link integrity enable/disable, autonegotiation, equalization,
  analog compliance, VLANs, fragmented IP, IP options and overlapping
  request handling while sending a reply are outside the model.

## Independent comparison

The sender computes FCS bit by bit. The receive path checks every valid
frame against Python zlib. The CRC-32 check vector for ASCII 123456789
is CBF43926 hex. Set ETH_CAPTURE to a filename for a Wireshark-compatible
Ethernet pcap of the conversation, including padding and excluding FCS.
Scapy 2.6.1 read all eight captured frames in a disposable container.
Both directions gave ARP request/reply and echo request/reply. Removing
and regenerating the IPv4 and ICMP checksums reproduced all four IP
frames byte for byte. This comparison starts after Manchester decoding.

```sh
ETH_CAPTURE=conversation.pcap .venv/bin/python verif/devices/eth10/run.py
```

[std]: https://www.my-wire.de/schnittstellenbeschreibung/ethernet.pdf
[arp]: https://www.rfc-editor.org/rfc/rfc826
[ip]: https://www.rfc-editor.org/rfc/rfc791
[icmp]: https://www.rfc-editor.org/rfc/rfc792
