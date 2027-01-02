# Faults found by the random sessions

One folder for each protocol, one test for each fault, as small as possible. A test fails as long as the fault is there, so these folders are
not in the list of the normal tests.

```
.venv/bin/python -B verif/bench/run.py verif/random/faults/can
COCOTB_TEST_FILTER=own_flag_not_seen .venv/bin/python -B verif/bench/run.py verif/random/faults/can
```

| Name | Test | What the chip does | Standard | Where |
|---|---|---|---|---|
| CAN-1 | `error_after_a_loss` | An error a few bits after a lost arbitration does not count in REC, and a long flag then counts in TEC | CAN 2.0, 5: rules 1, 2, 6 | `error:` in `can.s` still sees "arbitration" in `osr` |
| CAN-2 | `overload_when_alone` | Error passive and alone: an overload flag adds 8 to TEC | rule 3, exception 1 | `ALONE` stays set in `osr` |
| CAN-3 | `overload_after_a_silent_flag` | At 1 Mbit/s, after a flag that nobody made longer, or by 1 bit, a dominant bit 8 of the delimiter counts as an error (REC +1). A passive node sends no overload flag at all. And a dominant bit 2 of the delimiter is not seen | 7.1, point 3 | the delimiter of the program starts one or two bits late. So a frame of another node that starts right after the intermission (bit 12, or 11 with a fast clock) can also meet an overload flag of the chip |
| CAN-4 | `own_flag_not_seen` | Its own error flag is not on its receive pin in the last bit, or later. `can.v` makes the flag 1 or 2 bits longer, and the program counts the delimiter from the old end. So its next frame starts after 9 or 10 free bits. With more bits it can also send a second flag | 3.2.3.2; 4.2; 7.1, point 6 | `wait6:` has no look at our own dominant level. The header of `can.s` only says that this error is not counted |
| CAN-5 | `silent_in_bus_off` | At 250 kbit/s and below, the error that takes the node to bus-off is followed by a dominant bit of 0.6 (250 kbit/s) to 1 bit (125 kbit/s). It can damage the frame of another node | 12.1; 12.2, rule 10 | inferred: `join:` writes TXC without the passive tag while the eFPGA still has `error`, so its flag bit turns dominant. At 500 kbit/s and above the count takes longer than that bit |
| CAN-6 | `flag_of_six_bits` | Over 500 kbit/s a sender that does not see its own start bit, or its own dominant RTR or IDE bit, sends 5 of the 6 bits of its flag one bit late, and in some sessions two. So the flag has a recessive bit after the first one, or 7 bits, and then it can take its own flag for an error and send a second one. Which of the two bits it is depends on the rate and on the turn of the thread | 3.2.3.1 | inferred: `flag:` has to be in time within the bit, and there the program still loads the next word of the frame (`pump`) |
| CAN-7 | `passive_flag_of_five` | From 667 to 857 kbit/s, error passive, in all turns: a dominant bit behind a flag counts 8, and bit 2 of the delimiter is an error too. In the flag for that one 5 equal bits are enough, and the dominant bit after them counts 8 once more | 3.2.3.1; 12.2, rule 2 | inferred: `count` takes longer than the bit that is left, so the next `flag:` starts its deadline one bit late |
| CAN-8 | `passive_error_in_the_arbitration` | At 800 kbit/s and 1 Mbit/s an error passive sender does not see one of its own dominant bits in the arbitration, the start bit too, and the next bit is dominant because of another node. The transmit counter does not grow | 12.2, rule 3: + 8. Exception 2 is for a recessive stuff bit only | `error:` asks LU.EV0 ("lost") to find exception 2. The passive flag is recessive, so the dominant bit after the error also sets it, and above 500 kbit/s the program asks after that bit |
| USB-3 | `no_reset_after_a_lost_end` | The end of a packet is lost, and the next packet comes 20 us later or more. The chip can take a run of ones in that packet for a bus reset: it loses its address and its configuration, and the host does not know | 7.1.7.5: both lines low for 2.5 us; 8.7.4 | after 16 bytes the loop at `byte:` falls into `eop:`, and `waitp DM, 1, to` there looks at D- alone. It is right after the end of a packet, but here the packet goes on, and D- is low for up to 7 bits (4.7 us) with D+ high |

Corrected. Their tests stay here and pass:

| Name | Test | What it was | Now |
|---|---|---|---|
| USB-1 | `turn_around` | At 54 MHz the answer came after 6.5 bits when the end of the packet before was short (670 ns) | the driver and its README ask for 58.5 MHz, and for 51 MHz with a fixed cable, where the limit is 7.5 bits. `slow_chip` in `examples/usb` looks at it |
| USB-2 | `report_at_the_end_of_the_page` | GET_REPORT with a length over 8 gave a wrong byte after the report, when that was in the last words of the page | no packet ends the page. `whole_packets` in `examples/usb` looks at it |
