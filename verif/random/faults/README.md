# Faults found by the random sessions

One folder for each protocol, one test for each fault, as small as possible. A test fails as long as the fault is there, so these folders are
not in the list of the normal tests. When a fault is corrected, its test moves to the tests of the protocol.

```
.venv/bin/python -B verif/bench/run.py verif/random/faults/can
COCOTB_TEST_FILTER=own_flag_not_seen .venv/bin/python -B verif/bench/run.py verif/random/faults/can
```

| Name | Test | What the chip does | Standard | Where |
|---|---|---|---|---|
| CAN-1 | `error_after_a_loss` | An error a few bits after a lost arbitration does not count in REC, and a long flag then counts in TEC | CAN 2.0, 5: rules 1, 2, 6 | `error:` in `can.s` still sees "arbitration" in `osr` |
| CAN-2 | `overload_when_alone` | Error passive and alone: an overload flag adds 8 to TEC | rule 3, exception 1 | `ALONE` stays set in `osr` |
| CAN-3 | `overload_after_a_silent_flag` | At 1 Mbit/s, after a flag that nobody made longer, or by 1 bit, a dominant bit 8 of the delimiter counts as an error (REC +1). A passive node sends no overload flag at all | 7.1, point 3 | the delimiter of the program starts one or two bits late. So a frame of another node that starts right after the intermission (bit 12, or 11 with a fast clock) can also meet an overload flag of the chip: seed 19 of the sessions |
| CAN-4 | `own_flag_not_seen` | Its own error flag is not on its receive pin in the last bit, or later. `can.v` makes the flag 1 or 2 bits longer, and the program counts the delimiter from the old end. So its next frame starts after 9 or 10 free bits | 3.2.3.2; 4.2; 7.1, point 6 | `wait6:` has no look at our own dominant level. The header of `can.s` only says that this error is not counted |
