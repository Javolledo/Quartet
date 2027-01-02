# Standby: a second thread takes over in the middle of a byte

Two threads run the same words and book the same edges. The chip does the one of the lower thread and drops the other
([spec](../../docs/spec.md), section 11). Halt thread 0 in any clock: the edges of thread 1 are already booked. No gate
more, only a second thread. The idea comes from [Escapement](https://github.com/parthDOOM/escapement), which calls it an
understudy. Nothing of its code is here.

## UART transmitter: [uart_tx.s](uart_tx.s), 35 words, 8N2 on uo4, no line unit

- **Same data.** Threads 0 and 1 read the ring count `HEAD` in consecutive clocks, so the host cannot write between the
  two reads. Both get the same value.
- **Who moves the pointer.** Both. Each counts the frames in a register and stores the same `TAIL`. Nothing depends on
  which one wrote it.
- **Same time.** Each slot is 11 bits from a start kept in the shared word `NEXT`. A thread that starts again reads it
  and joins by itself, within two slots.
- **Update.** [uart_tx_v2.s](uart_tx_v2.s) (43 words) sends what the old one sends while thread 0 runs (`SYS.RUN`), and
  8E1 from the first slot without it. Load it into thread 1 while thread 0 sends, then halt thread 0.

## Measured (seed 1, model and RTL)

| Case | Halting clocks | Failed | What was checked |
|---|---|---|---|
| UART | all of a slot: 5,720 model, 1,408 RTL | 0 | each byte once, in order; edges as without a halt, to 1 ps |
| Update | all of a slot, on both | 0 | every byte; each frame all 8N2 or all 8E1; one change, on a slot boundary |
| I2C read, 2 bytes | all 8,135 of a transfer | 0 | acknowledges, data, UM10204 checker |
| I2C write, 2 bytes | all 6,425 of a transfer | 0 | acknowledges, registers, checker |

A bit of the UART is 520 clocks in the model (115,385 baud) and 128 on the RTL (469 kbaud), where every clock of 520
would take hours.

**I2C** is [examples/i2c/target.s](../i2c/target.s) unchanged on threads 0 and 1, each with its own page (189 program
words and 132 data words twice, no line unit), at 400 kbit/s. SDA is not identical, because `target.s` moves it without
a booked time: after a halt an edge can be one clock (16.7 ns) later, and there are pulses shorter than a clock, while
SCL is low, where SDA passes from one end of the bus to the other. It was identical in 386 read and 4,020 write halting
clocks.

**Which clock was it?** No wire shows the clock of the chip during an I2C transfer, so the test finds it first, from
the clock in which a thread stops. `clock_from_any_moment` does that from 64 moments, 1/16 of a clock apart, in the four
turns of the threads: the halt always came in the clock that was asked for.

**Errors on purpose**, all noticed: thread 1 one clock late; a bit 4 clocks longer; a read of `HEAD` one instruction
later; a first slot that is not a multiple of 4; another I2C address; another register in the page of thread 1.

## Deadlines

Every one is counted on all paths ([timing](../../verif/timing/README.md)). Clocks left in the worst case:

| Deadline | `uart_tx.s`, bit of 520 | of 128 | `uart_tx_v2.s`, 520 | of 128 |
|---|---|---|---|---|
| Start bit, after the look at the ring | 465 | 73 | 433 | 41 |
| Each wait for the next bit | 460 | 68 | 428 | 36 |
| A thread that joins: the second of its three waits | 411 | 19 | 411 | 19 |

The first of those three waits can find its time passed, by 105 clocks at most. That is why there are more: no pin moves
before the next slot. The I2C target books no time. Alone it keeps up to 492 kbit/s ([i2c](../i2c/README.md)); here
it runs at 400.

## What a stopped thread leaves

Its booked action is dropped. **The pin keeps its level and enable.** One thread alone, halted in a start bit, leaves
the line low; halted after booking the start bit and before its clock, leaves it high. Registers, flags, memory and line
units stay as they are.

## Which programs can have a second one

The second one has to see the same inputs, take the same decisions and move pins at the same time.

- **Not with a line unit:** one shift register, one buffer, one received flag. `examples/uart` on two threads, given
  `hello` twice, sends `hehlolo`, and of 20 received bytes one thread gets most and the other the rest.
- Pin edges have to be booked (`t`) to be identical. Untimed ones land at each thread's own clock.
- The shared words need the same value from both, and the first slot has to be a multiple of 4 (so that thread 0 runs
  just before thread 1). A count that each adds to in memory would count twice (not tried).

## Limits

- It covers a thread that stops. It does not cover a thread 0 that is wrong: thread 0 wins.
- A new version has to keep the slot time and the instructions from the slot start to the read of `HEAD`. While thread 0
  runs, the wire does not show whether the new one is right.
- `board.load` writes the memory regions of the group again when it starts a thread: declare the shared words without
  initial values (`size=`), or the update overwrites the ring.
- An I2C thread that comes back has lost the register number, and its page may be old: the test writes both pages again.
  A host that changes a register has to write two pages; a read between the two writes was not tried.
- Not checked: halting thread 1; two halts within one slot; other bit rates than those two; another seed; other I2C
  speeds and addresses; gate netlist; synthesis or a real chip.

## Commands

```sh
.venv/bin/python -B verif/bench/run.py examples/standby                   # model, a sample of the clocks
CHIP=rtl .venv/bin/python -B verif/bench/run.py examples/standby          # RTL, a sample
# every clock; run i = 0, 1, 2 at the same time
STANDBY_STEP=1 STANDBY_PART=0/3 COCOTB_TEST_FILTER='every_clock|update|sensor/kind' \
   .venv/bin/python -B verif/bench/run.py examples/standby
```
