# Protocols with a code on one wire

Eight protocols, both ends. Most are a table for the two programs of `examples/pulse_family` (`pulse_out.s`,
`pulse_in.s`), with the code made by the computer. The SDQ host runs the program of `examples/onewire`. Both folders must be
next to this one. Code: [coded_family.py](coded_family.py).
The judge is sigrok (commit 71f4514430), which reads the wire of a test of [protocol.py](protocol.py): what was sent
and nothing else, and it notices one planted error in each of the 13 cases ([sigrok_cases.py](sigrok_cases.py)). "Own
lines" are code lines of this folder, both ends (tests not counted). Shared: 33 lines. Resources: threads, line units, LUTs; (words) of a program of its own.

| Protocol | What a judge reads: the chip as, and rate | Judge | Own lines | Threads, units, LUTs |
|---|---|---|---|---|
| DSI | controller, 600 bit/s | `dsi` | 30 | 1, 0, 0 |
| Qi | power receiver, 2 kbit/s, checksum | `qi` | 69 | 1, 0, 0 |
| J1850 VPW | node, 10.4 kbit/s, CRC-8 | `sae_j1850_vpw` | 57 + 72 asm | 2, 0, 0 (61) |
| T55xx | writer, 125 kHz field with gaps | `t55xx` | 47 + 8 Verilog | 1, 1, 1 (tag 1, 1, 2) |
| SWIM | programmer and device, low speed | `swim` | 65 + 326 asm | 1, 0, 0 (programmer 124, device 167) |
| SDQ | host; battery; slots of 61 to 120 us; CRC-8 | `sdq` | 31 + 99 asm | host 1, 1, 7; battery 1, 0, 0 (90) |
| EV1527, PT2262 | remote, unit of 350 us | `rc_encode` | 46 | 1, 0, 0 |
| PJDL v5 | sender, modes 1, 2, 4 | `pjdl` | 44 + 105 asm | 1, 0, 0 (receiver 92) |

Tests: two busy neighbours, the chip 100 ppm off; the other end DSI 10 %, Qi 4 %, J1850 and T55xx 2 %, SWIM 4 %,
remote 25 % off, PJDL and SDQ at the ends of their times. RTL (`CHIP=rtl CLUSTERS=2`): 17 tests, 8 min on a busy computer.

```python
board = Board()
port = coded_family.add_j1850(board, "uio0")        # or add_qi_phone, add_swim, add_garage_remote, ...
board.plan().apply(link)                            # link: quartet.link.Link(transfer)
node = coded_family.J1850(link, port)
lost = node.send(bytes.fromhex("686af10902"))       # adds the CRC; how often another node won
print(node.read(), node.bad)                        # frames with a good CRC, and what was not one
```

## Limits

- Every line needs its own electronics (driver, coil, radio, pull-up). Nothing ran on hardware. A receiver on
  `pulse_in.s` holds 7 messages: read them as they come.
- J1850: 12 bytes with the CRC, as the standard; no in-frame response, no 4x speed.
- PJDL: 23 bytes, no carrier sense, no acknowledge. The sender has no preamble, the receiver takes one. Mode 1 takes a pad
  of 98 to 146 us, more than the 105 to 127 us of the standard: behind a 1 the error of the last byte adds to it.
- The drivers refuse times that the receiver cannot keep: DSI over 32 kbit/s, a garage remote with a unit under 17.9 us.
- SWIM: 60 MHz. No high speed, no NRST. The device has 128 bytes (low 7 bits of an address). Entry at any speed: four or
  more equal periods, then four of half of them, within 1/8. The programmer repeats up to 20,000 frames in an order (0.8 s),
  then it raises `SwimError`. While the device answers a read it does not see a new command, only a reset of 128 clocks.
- SDQ: 128 bytes. The battery knows Skip ROM with Read Memory (F0h) and is silent after any other command. The host can only
  check the data when it reads up to the last byte: the CRC of the data comes there. The CRC of the command it always checks.
- Qi charger: four ones before the start bit, no level over 625 us, and the modulator has to go off 150 us or more after the
  last bit; noise between packets counts in `bad`.
- T55xx: the times of T5557 and ATA5577, field within 2 % of 125 kHz. The writer does not read the answer, the tag does not
  answer and knows only writes and the reset. DSI lamp: levels only.
- Garage: fixed codes. A code counts with its synchronization, which an EV1527 sends before it and a PT2262 behind it.

## Waits for a judge

| What | Why it does not count yet |
|---|---|
| DSI lamp, Qi charger, J1850 receive, T55xx tag, garage receiver, PJDL receiver: what the chip understands | only our tests compare it |
| DSI at 1200 bit/s (the default), both ends | the decoder has half bits of 833 us fixed, which is 600 bit/s |
| J1850 frames of mode 0x01 with data (most OBD-II requests) | the decoder stops with a TypeError |
| PJDL mode 3 (not supported) | the decoder wants a pad of 88 us, the specification says 70 |
| J1850 giving way on a busy bus; SWIM "no answer" and "not acknowledged"; all refused frames | only our tests |

## What the decoders and the judge do

- `qi` stops on the headers 0x06 and 0x81, and loses the last byte of a packet with an even number of them: it wants an edge
  behind it, which the standard does not have. `sae_j1850_vpw` does not check the CRC, `swim` does not check parity.
  `t55xx` needs `w_gap=8:start_gap=12` for the shortest gaps, and reads a field coming on as a start gap. `sdq` needs
  `bitrate=`: its default is for another use. `rc_encode` needs 8 units of rest behind the last frame, and a code at
  the first edge: it reads the first frame of an EV1527 one bit late, and the next ones right.
- `verif/sigrok/judge.py`: a pin that is pulled low is 1 at time 0 of the VCD, so a decoder sees an edge that was never
  there (the garage remote uses `uo4` for it). At a step under 500 ns the VCD ends 20 steps after the last edge, and
  `swim` loses the last bit: its cases record a neighbour's pin too (`rest`).
