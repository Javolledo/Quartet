# Faults found by the random sessions

One folder for each protocol, one test for each fault, as small as possible. A test fails as long as the fault is there, so these folders are
not in the list of the normal tests.

```
.venv/bin/python -B verif/bench/run.py verif/random/faults/can
COCOTB_TEST_FILTER=own_flag_not_seen .venv/bin/python -B verif/bench/run.py verif/random/faults/can
COCOTB_TEST_FILTER=latest_answer .venv/bin/python -B verif/bench/run.py verif/random/limits/usb
```

| Name | Test | What the chip does | Standard | Where |
|---|---|---|---|---|
| CAN-6 | `unseen_start` in `examples/can`, seed 39 | From 667 kbit/s, when the chip does not see its own start bit, 5 of the 6 bits of its flag come one bit late, or two right after a good frame. For RTR, IDE and the other bits it is corrected, and `flag_of_six_bits` passes | 3.2.3.1 | the way from the start bit to the flag has no room for the rest of the flag within the bit. The README of the example tells it. One such bit can cost more than one error: 4 errors and TEC + 32 in seed 39, on the model and on the RTL. After it the session takes the counters of the chip, on the RTL from the next status that the host reads |
| USB-3 | `no_reset_after_a_lost_end` | The end of a packet is lost, and the next packet comes 20 us later or more. The chip can take a run of ones in that packet for a bus reset: it loses its address and its configuration, and the host does not know | 7.1.7.5: both lines low for 2.5 us; 8.7.4 | after 16 bytes the loop at `byte:` falls into `eop:`, and `waitp DM, 1, to` there looks at D- alone. It is right after the end of a packet, but here the packet goes on, and D- is low for up to 7 bits (4.7 us) with D+ high |
| USB-4 | `shortest_end_after_one_bit_more` in `limits/usb` | With a clock 1.49 % slow, 22 of 500 packets are lost when a hub stretches the last bit and the end has the shortest time, 670 ns. With 1 % it is 2 of 500, and from 680 ns on none. The host repeats the packet | table 7-10: an end of 670 ns is an end; 7.1.9.1 | `usb.v` looks at both lines once in a bit, and the bit of a slow chip is 677 ns. After J the fall of D- starts the bit again, so it is only after K |
| USB-5 | `latest_answer` in `limits/usb` | With the slowest clock, and both lines low for some time in each edge, the report comes after 6.63 bits at 58.5 MHz, 6.55 at 59 MHz and 7.66 at 51 MHz. At 60 MHz 6.47 is the latest | 7.1.18.1: 6.5 bits, or 7.5 with a fixed cable. A host waits for 16 | the limits of USB-1 were measured with clean edges |
| USB-6 | `stuffing_before_the_last_bit` | The data end in six ones, the stuffed bit and a one, and the stuffed bit is wrong. The chip takes the packet and gives ACK. The data are right all the same, because only the stuffed bit was wrong | 8.7.1: an error of the stuffing, so no answer | the CRC is good after the 7th one, and the bit after it can be one that a hub made longer (`byte:` keeps the CRC of each byte for that) |
| ETH-1 | `shortest_preamble` in `limits/eth10` | While the chip sends, and frames come with the shortest gap (96 bits), those with a preamble under 50 bits can be lost: 2 of 72 with 49 bits, 9 with 43, a quarter with 40 or less. With nothing to send it needs 32 bits at a gap of 47. A lost frame is not counted | 4.2.9: any length of the preamble. A transceiver takes 5 bits off (14.2.1.2), which leaves 51 | to get ready for the next frame the program needs up to 150 bits when both directions are busy. The README has no word about the preamble |

Corrected. Their tests stay here and pass:

| Name | Test | What it was | Now |
|---|---|---|---|
| CAN-1 | `error_after_a_loss` | An error a few bits after a lost arbitration did not count in REC, and a long flag then counted in TEC | the path after the loss is shorter |
| CAN-2 | `overload_when_alone` | Error passive and alone: an overload flag added 8 to TEC | the mark goes away before the pause |
| CAN-3 | `overload_after_a_silent_flag`, `frame_after_a_late_delimiter` | From 800 kbit/s the delimiter of the program started one or two bits late: a dominant bit 8 counted as an error, and a dominant bit 2 was not seen | the times start from the end of the flag itself. Left at 1 Mbit/s, error passive: in some phases between the clocks the delimiter has one bit more when others hold the bus for 1 or 8 bits after the flag, or are dominant during it. `OPEN` allows that over 800 kbit/s and error passive only. The planted error `late_delimiter` does the same at every rate, and at 500 kbit/s the sessions find it |
| CAN-4 | `own_flag_not_seen` | The eFPGA makes a flag whose end is not seen longer, and the program counted the delimiter from the old end | the program waits for the end that the eFPGA gives |
| CAN-5 | `silent_in_bus_off` | At 250 kbit/s and below, the error that takes the node to bus-off was followed by a dominant bit | the first thing that `join` writes has the passive tag |
| CAN-7 | `passive_flag_of_five` | At 800 kbit/s and above 4 or 5 equal bits ended a passive flag | six. Left at 1 Mbit/s: the first bit after the flag can be taken for a recessive one, if its edge is more than 0.1 of a bit late |
| CAN-8 | `passive_error_in_the_arbitration` | At 800 kbit/s and 1 Mbit/s an error passive sender did not count a wrong bit in the arbitration when the next one was dominant | corrected with CAN-1 |
| CAN-9 | `start_in_a_late_delimiter` | From 667 kbit/s a frame that waited was sent into the identifier of another node | the look at the bus comes right before the start bit, and the delimiter is not late |
| CAN-10 | `error_in_the_delimiter_when_alone` | From 667 kbit/s, error passive and alone, an error in the delimiter after its flag did not count in TEC | it counts 8. It came with the correction of CAN-2 |
| CAN-11 | `flag_of_one_bit` | After an error flag, an edge near the end of the second bit of the intermission got an overload flag of 1 bit from 667 kbit/s on, and of 4 bits at 500 kbit/s | right at 500 kbit/s and below, and for a passive node. Left: the edge is more than 0.7 of a bit late at 667 kbit/s, 0.6 at 800 kbit/s, 0.5 at 1 Mbit/s. The test leaves that out, and the README of the example tells it. `OPEN` allows it over 600 kbit/s and error active only |
| CAN-12 | `long_passive_flag` in `examples/can`, seeds 301, 452, 510, 538, 558 | Error passive, and another node sends on during the flag of the chip. The program looked for the six equal bits once in each bit of its own clock. With a node 6250 ppm away that left the bits after 28 of them at 1 Mbit/s and 60 to 100 at the other rates, also at 250 kbit/s. Then a dominant bit counted twice, REC or TEC + 8, or the delimiter began late | each look sets the time again |
| USB-1 | `turn_around` | At 54 MHz the answer came after 6.5 bits when the end of the packet before was short (670 ns) | the driver and its README ask for 58.5 MHz, and for 51 MHz with a fixed cable, where the limit is 7.5 bits. `slow_chip` in `examples/usb` looks at it |
| USB-2 | `report_at_the_end_of_the_page` | GET_REPORT with a length over 8 gave a wrong byte after the report, when that was in the last words of the page | no packet ends the page. `whole_packets` in `examples/usb` looks at it |
