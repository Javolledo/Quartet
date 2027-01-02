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
| CAN-13 | `flag_after_a_wrong_crc` in `examples/can`, seed 7556 | Error active, after a wrong CRC, and another node is dominant in bit 1 of the flag from 1 to 14 clocks before the chip on, at 1 Mbit/s. Bits 2 to 6 of the flag come one bit late, or only bit 7 comes if the other one holds the bus. At 952 kbit/s it is from 8 to 14 clocks, and at 909 kbit/s and below never | 3.2.3.1, 7.1 | the way from the acknowledge over the two words of the delimiter to the flag is one clock too long there, and the eFPGA takes the dominant level of the other one for a lost arbitration. `OPEN` allows it over 900 kbit/s and error active only. The planted error `late_flag` does the same at every rate, and at 500 kbit/s the sessions find it |
| CAN-14 | `silent_after_a_long_flag`, seed 5043 | The dominant bits after a flag take TEC over 255, and then somebody pulls the bus down in bit 8 after the flag or in the intermission. The node in bus-off is dominant for 0.5 to 1.6 us more. Seen from 250 kbit/s on, not at 125 | 12.1 | the eFPGA sends the first bit of an overload flag alone, and the program looks for bus-off only after that. A look before it needs words that the program does not have. The other node is dominant for six bits then, and the chip ends before the third is over: `late_silence_is_hidden` in `examples/can`. It is not in `OPEN`: a session that meets it fails |
| ETH-1 | `shortest_preamble` in `limits/eth10` | With a 96-bit gap while sending, an 8-bit preamble can still be lost. With a 47-bit gap while receiving only, 24 bits can be lost | 4.2.9 allows any length | While RX is off the thread now services TX alone. The 32-bit regression `short_preamble_while_sending` passes. See the [measured limits](../../../examples/eth10/README.md#limits) |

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
| CAN-12 | `long_passive_flag` and `break_after_a_passive_flag` in `examples/can`, seeds 301, 452, 510, 538, 558, 7000 | Error passive, and another node sends on during the flag of the chip. The program looked for the six equal bits once in each bit of its own clock. With a node 6250 ppm away that left the bits after 28 of them at 1 Mbit/s and 60 to 100 at the other rates, also at 250 kbit/s. Then a dominant bit counted twice, REC or TEC + 8, or the delimiter began late. The first correction looked every 24 clocks, and at 1 Mbit/s no value of its time was right in every phase: an error in the delimiter could be missed | each look sets the time again, every 20 clocks. That time can be bit - 3 to bit, and it is bit - 2 |
| USB-1 | `turn_around` | At 54 MHz the answer came after 6.5 bits when the end of the packet before was short (670 ns) | the driver and its README ask for 58.5 MHz, and for 51 MHz with a fixed cable, where the limit is 7.5 bits. `slow_chip` in `examples/usb` looks at it |
| USB-2 | `report_at_the_end_of_the_page` | GET_REPORT with a length over 8 gave a wrong byte after the report, when that was in the last words of the page | no packet ends the page. `whole_packets` in `examples/usb` looks at it |
| USB-3 | `no_reset_after_a_lost_end` | After 16 bytes, D- low alone could reset the address and configuration | The thread drains the packet until it sees both lines low (7.1.7.5) |
| USB-6 | `stuffing_before_the_last_bit` | A seventh one could complete a byte with the right CRC | EV1 remembers the stuffing error until the thread checks the data (8.7.1) |
| USB-4 | `short_end_after_k` | A slow clock missed 670 ns between samples after a stretched K | Check D+ now and D- one clock earlier (table 7-10) |
| USB-5 | `report_after_slow_edges` | A report could start late after slow edges at 58.5 and 51 MHz | The token comparison and the path to send take two fewer instructions (7.1.18.1) |
