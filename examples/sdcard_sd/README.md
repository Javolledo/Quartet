# SD card bus (SD mode, 3.3 V, Default Speed)

The chip as the **host** of a card, with 1 or 4 data lines, or as a **card** with 1 data line, whose blocks are in the computer.

**Pins:** `uio0`-`uio3` DAT0-DAT3, `uio4` CMD, `uio5` CLK, fixed. A card uses only DAT0. CMD and DAT0-DAT3 are free (`z`) when nobody sends and need a pull-up of 10 to 100 kΩ each, so they rest at 1. CLK has no pull-up: the host always drives it, and it rests at 0.

```python
from quartet.board import Board
from sdcard_sd import SdCard, SdHost, add, add_card, frame

board = Board()
add(board)                          # thread 0 or 2 (it takes the next one too), group, cluster
board.plan().apply(link)
host = SdHost(link)                 # 395 kHz until you change it
host.start(width=4)                 # identification, 7.5 MHz, 4 lines. Returns rca, cid, csd, ocr
host.write_block(7, bytes(512))
data = host.read_block(7)
answer = host.transfer(frame(13, host.card.rca << 16), 48)      # any six bytes
```

**What the host sends and receives.** `transfer(six_bytes, answer_bits)` sends them on CMD as they are, and returns the 6 (48) or 17 (136) bytes of the response, or `None` if no response came or `answer_bits` is 0. It needs no `start()`. `command(index, arg, kind)` adds the CRC7 and checks the answer (`R1 R1b R2 R3 R6 R7` or `None`). `send(data)` and `receive(...)` move a block of 2 to 512 bytes. What fails is an `SdError`. `clock(div)` is 60 MHz / div.

**As a card:** `add_card(board, blocks=65536, cid=, csd=, rca=, ocr=)`: what CMD2, CMD9, CMD10, CMD3 and ACMD41 answer, `cid` and `csd` of 120 bits without their CRC. `card = SdCard(link)`, then call `card.serve()` all the time: it gives and takes the blocks, `card.blocks[number]`. `card.commands()` returns the good commands that came, as `(index, argument)`. CMD0, 2, 3, 7, 8, 9, 10, 13, 16, 17, 24, 55 and ACMD6, 13, 41, 42, 51 are answered without the computer, except for the data. The rest is illegal: no answer, and a bit in the next status.

| | Resources | Limits at 60 MHz |
|---|---|---|
| Host | 2 threads, 1 line unit, 10 LUTs, 72 + 188 program words, 2 pages of data | Commands: 154 kHz to 15 MHz (`div` 4 to 390). Blocks: 7.5 MHz (`div=8`), or 155 kHz to 1.88 MHz (`div` a multiple of 4 from 32 on) |
| Card | 2 threads (0 and 2), 2 line units, 12 + 12 LUTs, 253 + 129 program words, the data memory of a cluster | CLK up to 3 MHz, 35 to 65 % low. It may stand still |

Tested with ±100 ppm, answers after 2 to 64 clocks, outputs of the card 0 to 14 ns (50 in the identification), and the other threads busy. As a card also with 2 ns of jitter.

**Where the card is not inside the standard:** its outputs move 33 to 50 ns after the falling edge of CLK, before pads (up to 22 ns more, [slow corner, computed](../../docs/layout.md#outside-the-tile)). The identification allows 50, the data transfer 14. So the host has to sample at the rising edge with CLK low for 80 ns or more, and no faster than the 2.5 MHz that our CSD gives. A standard card does 25 MHz.

**What is missing:** several blocks in one command (CMD18, CMD25, CMD12, CMD23); CMD6 and High Speed; 1.8 V; erase, lock and write protection. As a card also 4 lines, which the standard asks of every card: ACMD6 with 2 gives an error. The host computer checks the CRC16 of the blocks that the host role receives, and CRC7. Not tested with a real card.

Tests: `.venv/bin/python -B verif/bench/run.py examples/sdcard_sd`. On the RTL (`CHIP=rtl CLUSTERS=2`) the five that matter run, each about one and a half minutes at most. `CARD_NS=250 COCOTB_TEST_FILTER=card_limits` shows the card above its limit.

Sources: SD Physical Layer Simplified Specification 6.00. Its section 4.12 (pauses in clocks) is blank, so these come from the SanDisk SD Card Product Manual 2.2.
