# Log of sdcard_sd

1 January 2027, CET. One AI session, no help. Start: 15:46:33.

| Time | What |
|---|---|
| 15:46 | Clone, source of the sigrok decoder, the documents of the repository |
| 15:50 | The standard (Physical Layer Simplified 6.00). Its section 4.12, the pauses in clocks, is blank |
| 15:52 | Both Verilog files fit and are proved, at the first try: 10 and 12 LUTs |
| **15:56:16** | **First correct bits on the pins:** the card model takes CMD0 and CMD8 from the chip. The answer comes back moved by one bit |
| 15:56:57 | Host: from power-up to blocks, 1 and 4 lines at 7.5 MHz |
| 16:01:23 | Card: identified at 400 kHz. 16:01:46: blocks in both directions at 2 MHz |
| 16:04 | Limits measured. Host commands at 20 MHz fail, so the driver stops at 15. The card fails above 3 MHz |
| 16:08:59 | First blocks on the RTL, host and card |
| 16:11 | A test with the program in the other threads finds a period of CLK that is too short, during the load. Corrected |
| **16:13:53** | **Everything green** on the model, 15 tests, and `verif/rules.py` |
| 16:17:14 | The five RTL tests with the last version, `CHIP=rtl CLUSTERS=2` |

## Errors of mine that the tests found

- The size of a received word is taken at its first bit. I changed `RXNB` after the start bit, before that bit.
- One clock of SD is too short for a thread to queue the next word: a word of one bit, then another, left a gap. The start bit now has three ones before it.
- After CMD0 the computer could still give the block of before, in the middle of the new identification.
- A model of mine took the end bit of its own answer for a start bit.

## Questions that the documents did not answer

| Question | Answer, and how |
|---|---|
| Pauses in clocks: NCR, NID, NAC, NRC, NCC, NWR | Blank in the simplified standard. A web search quoted the table of the SanDisk manual 2.2 (2 to 64, 5, 2 or more, 8, 8, 2). I did not open that manual. That the CRC status comes two clocks after a block is from memory |
| Output delay of 50 ns in the identification, pull-ups of 10 to 100 kΩ | From a data sheet of an industrial card |
| Can `PAIR.n` have a name of `.equ`? | No, only a number. The assembler says so, `sw/README.md` does not |
| How does a program keep its phase against a clock that a line unit makes? | Not in the documents, but it follows from the specification: a thread writes `DIV`, which starts the timer, and `DIV` is a multiple of 4 |
| In the bench, which bit of `used` is the chip? | Only in `verif/bench/top.sv`: 4 + number of the pin. The devices are 0 to 3 |
| What does a pin do when a line that already moves is given to it? | It starts in the middle of a pulse. So CLK stays off until the thread has started |

## What the chip could not do

- As a card, the output delay of the data transfer mode, 14 ns. An input takes up to two clocks to be seen and the line one more: 33 to 50 ns.
- As a card, more than 3 MHz: after a block the thread has two and a half clocks of SD to compare the CRC and prepare the status.
- Commands at 20 MHz: with the earliest answer the thread is late for a word. 25 MHz needs a divider of 2.4.
- 4 lines go through a thread (`in` and `out` with `x4`), two instructions for each clock: 7.5 MHz is the end. The CRC unit sees one line, so the CRC16 of the host role is made in the computer.

Not tried for lack of need, not of room: several blocks in one command, and 4 lines as a card.

## Faults found in the repository

- `examples/swd/protocol.py:40-44`: `_enables` takes bit 0 of `used` for the chip. The chip is bit 4 + 1 there (`verif/bench/top.sv:15`). I read both during a transfer: the chip drives and bit 0 stays 0. So the check of two drivers in the SWD checker never sees the chip.

## Outside of the tests

The decoder of sigrok, at the commit of the draw, run in Python without `sigrok-cli` on the recorded CMD and CLK: it names the 21 commands of a whole use in their order, and the 11 of an identification as a card. It writes `OUT_OF_RANGE` at every R1: that is the name of the field, not an error.
