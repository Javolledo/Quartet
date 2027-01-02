# 10BASE-T: what the standard asks

Source: IEEE 802.3, clause 3 (frame), clause 4 (sending and receiving), clause 7 (Manchester code) and clause 14 (twisted pair).
The text of the IEEE is not free, so the rows of clause 14 were compared with the public test suite of the University of New Hampshire
(MAU test suite 5.2), which quotes its limits. The rows were written before the tests of `examples/eth10` were read, and committed
before the last two columns were filled. BT is the bit time, 100 ns.

Voltages, wave forms, filters and impedances are the work of the transformer and the resistors. They are not here.

The column **Checked before the sessions** says what the tests in `examples/eth10/protocol.py` did when this plan was written. `Sessions` is filled from the
coverage of `verif/random/eth10`.

## Twisted pair, clauses 7 and 14

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| E-01 | 7.3.1.1 | Manchester: the first half of a bit is the complement, the second half the value. A 1 rises in the middle | data 00, FF, 55, AA, random; in both directions | checker MANC | scoreboard, checker |
| E-02 | 7.3.2, 4.4.2 | Rate of the sender 10 Mbit/s ±0.01 % | clock of the chip -100, 0, +100 ppm | checker RATE, limits | `settings` chip_ppm, checker |
| E-03 | 4.4.2 | We receive with the rate of the other end ±0.01 %, for the longest frame | other end -100, 0, +100 ppm × frame 64, 1518 | limits | `good frame in` ppm × size |
| E-04 | 14.3.1.3.1, B.4 | We receive with jitter of the edges: ±13.5 ns with a cable at the input of the receiver | jitter none, half, full, early and late in turn | not supported: README, "Edges ±8 ns (standard: ±13.5)". limits at ±8 | `good frame in` jitter 0, 4, 8 ns |
| E-05 | 14.3.1.2.3 | Our own jitter: ±3.5 ns at the output with no cable | each frame sent is measured | checker JITTER (limit of a receiver, 13.5 to 18 ns, **not 3.5**) | checker, with its wider limit |
| E-06 | 14.2.1.1, 14.3.1.2.1 | The end of a frame is TP_IDL: high for at least 250 ns from the last edge to the middle, then silence | last bit 0, last bit 1 | checker EOF | checker |
| E-07 | 14.2.1.1 | While there is nothing to send, a link pulse of 100 ns after 16 ms ±8 ms of silence | pause between pulses with no frame, after a frame, while frames come in | checker LINK, link_pulses, pulses_while_receiving | checker, `link` pulse of ours |
| E-08 | 14.2.1.1 | No link pulse during a frame or closer than 8 ms to its end | frame near the time of the pulse | checker LINK | checker |
| E-09 | 14.2.1.7 | Link lost after 50 to 150 ms with no pulse and no frame | silence of less than 50 ms, more than 150 ms | link_lost | `link` lost, kept |
| E-10 | 14.2.1.7 | The link comes back after 2 to 10 pulses with a right distance, or with a frame | return by pulses, by a frame | link_found | `link` by pulses, by a frame |
| E-11 | 14.2.1.7 | Pulses closer than 2 to 7 ms, or further than 25 to 150 ms, do not count | pulses at 1 ms, 5, 8, 16, 24, more than 150 ms | link_found, link_kept | `link` pulses too close |
| E-12 | 14.2.1.7 | Without a link, we send no frames and take none, but go on with pulses | frame to send with the link down; frame received with the link down | **not as in the standard and README is silent**: without a link the chip sends and takes frames | no: the chip sends and takes frames without a link. **README does not say it** |
| E-13 | 14.2.1.7 | A link pulse is not a frame and not an error of a frame | pulse between frames, just before, just after a frame | link_found, damaged_frames | `good frame in` before: pulse; damaged frames counted |
| E-14 | 14.3.1.3.4 | Pulses of 60 to 200 ns are accepted | 60, 100, 200 ns | 100 ns; 60 and 150 as noise | pulses of 60, 100, 200 ns; `noise` |
| E-15 | 14.2.1.2, 14.3.1.3.2 | Noise that is too short or too slow does not start a frame | edge alone, bursts of 1 to 4 edges, edges at 2 MHz or less | damaged_frames: single pulses of 20 to 1000 ns. Bursts: **no test** | `noise` what × before |
| E-16 | 14.2.1.2 | A receiver may lose the first bits of the preamble (up to 5 for the transceiver) | preamble shorter by 1 to 5 bits and more | **no test** of a short preamble | `good frame in` preamble 51 to 55. ETH-1 |
| E-17 | 14.2.1.4, 14.2.1.3 | Half duplex: a collision is a frame in while we send. Full duplex: both at once is normal | both directions at once, in each part of the frame | sustained, phases, full_duplex. Collision: README "without half duplex" | `good frame in` chip: what the chip sends then; `frame out` line |
| E-18 | 14.2.1.6 | Jabber: a transmitter stops after 20 to 150 ms of sending | longest frame that the driver accepts | by construction: the driver takes 1518 bytes, 1.2 ms | no |
| E-19 | 14.2.1.1 | The polarity of the pair is as wired. Correction of a crossed pair is a plus | pair inverted | not supported: README, "without polarity correction" | no |

## Frame and MAC, clauses 3 and 4

| # | Paragraph | Requirement | Bins | Checked before the sessions | Sessions |
|---|---|---|---|---|---|
| E-30 | 3.2.1, 4.2.5 | We send a preamble of 7 bytes 55 and the SFD D5 | each frame sent | checker PRE, SFD | checker |
| E-31 | 3.2.2, 4.2.9 | We receive with any length of preamble that is left, also none of the first bytes, until the SFD | preamble of 56 bits, 40 to 55, 16 to 39, 8 to 15 bits, and longer, up to 20 bytes | damaged_frames: one wrong bit. Short and long: **no test** | `good frame in` preamble 16 to 160. ETH-1 |
| E-32 | 3.3 | Bytes with the lowest bit first | data against the scoreboard | all tests | scoreboard |
| E-33 | 3.2.3, 4.2.9 | Destination address: own, broadcast, multicast, other. Who filters is said to the user | each kind | nothing is filtered. **README is silent** | `good frame in` address: all kinds come. **README does not say it** |
| E-34 | 3.2.6 | Type or length field goes through as it is | length, type, and a length that is wrong | type 88B5, ARP, IP. Lengths: **no test** | `good frame in` length |
| E-35 | 3.2.7, 4.2.3.3 | A frame has at least 64 bytes. Less data are filled up by the sender | data of 1 to 45, 46, 47 bytes sent | sizes from 64 on: **the padding has no test of its own** | `frame out` given 0 to 59. **README does not say that the driver fills it up** |
| E-36 | 3.2.7, 4.2.7 | At most 1518 bytes | 1517, 1518, 1519 sent and received | longest_frames for limits 64 to 128; limits for 1518. 1519: **no test** | `good frame in` 1518, `bad frame in` 1519, `frame out` 1514 |
| E-37 | 3.2.9 | CRC-32 over everything from the destination address, inverted, highest coefficient first | CRC sent, CRC received, over all lengths | checker FCS | scoreboard |
| E-38 | 3.4, 4.2.4.1 | A frame with a wrong CRC is invalid. It is not given as good | wrong bit in address, type, data, CRC; 1, 2, many bits | damaged_frames, extra_bits, after_a_dropped_one | `bad frame in` CRC × place |
| E-39 | 4.2.4.1.2, 4.2.9 | 1 to 7 bits too many at the end (dribble) are cut. The frame is good if the CRC is | 1 to 7 bits more, CRC good and bad | extra_bits | `good frame in` and `bad frame in` dribble |
| E-40 | 3.4, 4.2.4.2.2 | A frame under 64 bytes is a fragment of a collision and is thrown away | 1 to 13 bytes, 14 to 59, 60 to 63, with a good CRC and a bad one | short_frames, from 5 bytes. 1 to 4: **no test** | `bad frame in` short × size |
| E-41 | 4.2.4.2.1 | A frame over 1518 bytes is not given as good, or its length is said. The next one is received | 1519, 1530, 2000 bytes | longest_frames | `bad frame in` long × size |
| E-42 | 4.4.2 | We leave at least 96 BT between our frames | pause between two frames that wait | checker GAP | `frame out` pause at once; checker |
| E-43 | 4.2.3.2.1, 4.4.2 note | We receive frames with a gap that hubs made shorter: 96 BT, down to 47 BT | 47 to 60, 61 to 95, 96, more | shrunk_gap. README: 47 bits, 96 while sending | `good frame in` gap × before |
| E-44 | 4.2.9 | Each good frame that fits is given once, in order, and no other | scoreboard | all tests | scoreboard |
| E-45 | 4.2.9, 5.2.4 | A frame that is lost because there is no room is counted or said, and it is never given in part | host slow, ring full, host reads in that moment | unread_frames, freed_in_a_frame. README: "more are lost uncounted" | `room` |
| E-46 | 4.2.3.2.1 | Half duplex: wait while the line is busy, then 96 BT | send while a frame comes in | README "without half duplex" | no |
| E-47 | 4.2.3.2.4, 4.2.3.2.5 | Half duplex: jam of 32 bits, again after a random time, at most 16 attempts | collision in the preamble, in the first 64 bytes, later | README "without half duplex" | no |
| E-48 | 4.2.8 | Each frame that the driver took is sent once, in order | one, several waiting, queue full | sustained, full_duplex | scoreboard, `frame out` pause |
| E-49 | 3.4 | Line silent in the middle of a frame: what came is not given as good, and the next frame is received | cut in the preamble, SFD, address, data, CRC | **no test** of a cut frame, but short_frames | `bad frame in` cut × place |
| E-50 | 7.3.1.1, 3.4 | A bit without an edge in its middle ends the frame or is an error | a wrong half bit in the preamble, data, CRC | damaged_frames: one place | `bad frame in` half a bit × place |
| E-51 | 3.2.2 | A byte 55 or D5 in the data is not a new start | data full of 55 and D5 | by chance | `good frame in` content 55, D5, a frame inside |

## Crosses

| # | Cross | Sessions |
|---|---|---|
| EX-1 | error of the frame × length (short, 64, middle, 1518, long) | `bad frame in` fault × size |
| EX-2 | dribble bits 0 to 7 × CRC good or bad | `good frame in` rest × dribble, `bad frame in` fault × dribble |
| EX-3 | gap × length of the frame before × good or bad frame before | `good frame in` gap × before, size × gap |
| EX-4 | sending (idle, preamble, data, CRC, pulse) × receiving (idle, preamble, data, CRC, pulse) | `good frame in` chip, `frame out` line, not as a cross |
| EX-5 | phase of the outside (16 parts of 4 clocks) × good or bad frame | `good frame in` and `bad frame in` phase |
| EX-6 | length mod 4 × direction | `good frame in` rest, `frame out` rest |
| EX-7 | preamble length × jitter | `good frame in` preamble × jitter |
