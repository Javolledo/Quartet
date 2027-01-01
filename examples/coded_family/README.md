# Protocols with a code on one wire

Eight protocols, both ends. Most are a table for the two programs of `examples/pulse_family` (`pulse_out.s`,
`pulse_in.s`), with the code made by the computer. The SDQ host is `examples/onewire` as it is. Both folders must be
next to this one. Code: [coded_family.py](coded_family.py).
The judge is sigrok (commit 71f4514430), which reads the wire of a test of [protocol.py](protocol.py): what was sent
and nothing else, and it notices one planted error in each of the 13 cases ([sigrok_cases.py](sigrok_cases.py)). "Own
lines" are code lines of this folder, both ends (tests not counted). Shared: 33 lines. Resources: threads, line units, LUTs; (words) of a program of its own.

| Protocol | What a judge reads: the chip as, and rate | Judge | Own lines | Threads, units, LUTs |
|---|---|---|---|---|
| DSI | controller, 600 bit/s | `dsi` | 30 | 1, 0, 0 |
| Qi | power receiver, 2 kbit/s, checksum | `qi` | 67 | 1, 0, 0 |
| J1850 VPW | node, 10.4 kbit/s, CRC-8 | `sae_j1850_vpw` | 55 + 72 asm | 2, 0, 0 (61) |
| T55xx | writer, 125 kHz field with gaps | `t55xx` | 47 + 8 Verilog | 1, 1, 1 (tag 1, 1, 2) |
| SWIM | programmer and device, low speed | `swim` | 67 + 279 asm | 1, 0, 0 (256) each |
| SDQ | host; battery; slots of 62 to 120 us | `sdq` | 18 + 68 asm | host 1, 1, 7; battery 1, 0, 0 (59) |
| EV1527, PT2262 | remote, unit of 350 us | `rc_encode` | 39 | 1, 0, 0 |
| PJDL v5 | sender, modes 1, 2, 4 | `pjdl` | 43 + 95 asm | 1, 0, 0 (receiver 83) |

Tests: two busy neighbours, the chip 100 ppm off; the other end DSI 10 %, Qi 4 %, J1850 and T55xx 2 %, SWIM 4 %,
remote 25 % off, PJDL and SDQ at the ends of their times. RTL (`CHIP=rtl CLUSTERS=2`): one test a role, 3.5 min.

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
- J1850: 11 bytes before the CRC, no in-frame response, no 4x speed. PJDL: 23 bytes, no carrier sense, no acknowledge.
- SWIM: 60 MHz. No high speed, no NRST. The device has 128 bytes (low 7 bits of an address). Entry at any speed: four or
  more equal periods, then four of half of them, within 1/8. SDQ battery: four command bytes, then memory; no CRC.
- Qi charger: four ones before the start bit, no level over 625 us; noise between packets counts in `bad`. Garage: fixed
  codes. T55xx: the writer does not read the answer, the tag does not answer. DSI lamp: levels only.

## Waits for a judge

| What | Why it does not count yet |
|---|---|
| DSI lamp, Qi charger, J1850 receive, T55xx tag, garage receiver, PJDL receiver: what the chip understands | only our tests compare it |
| DSI at 1200 bit/s (the default), both ends | the decoder has half bits of 833 us fixed, which is 600 bit/s |
| J1850 frames of mode 0x01 with data (most OBD-II requests) | the decoder stops with a TypeError |
| PJDL mode 3 (not supported) | the decoder wants a pad of 88 us, the specification says 70 |
| J1850 giving way on a busy bus; SWIM "no answer" and "not acknowledged"; all refused frames | only our tests |

## What the decoders and the judge do

- `qi` stops on the headers 0x06 and 0x81. `sae_j1850_vpw` does not check the CRC, `swim` does not check parity.
  `t55xx` needs `w_gap=8:start_gap=12` for the shortest gaps, and reads a field coming on as a start gap. `sdq` needs
  `bitrate=`: its default is for another use. `rc_encode` needs 8 units of rest behind the last frame.
- `verif/sigrok/judge.py`: a pin that is pulled low is 1 at time 0 of the VCD, so a decoder sees an edge that was never
  there (the garage remote uses `uo4` for it). At a step under 500 ns the VCD ends 20 steps after the last edge, and
  `swim` loses the last bit: its cases record a neighbour's pin too (`rest`).
