# Architecture proposal

Working name: **quartet**. Status: proposal, 31 December 2026. The chip is not written yet. The numbers come from
the models in [`prototype/`](../prototype), where `run.sh` repeats them, and from the files of the PDK and Tiny Tapeout.

**The blocks and the reasons are current. The details are not:** the instruction table, the memory map, the ownership of pins and
the size of the eFPGA below are those of the first models. [spec.md](spec.md) is the text in force for all of them.

Quartet is a chip that speaks serial protocols that were not known when it was made. It contains no UART, SPI or I2C block.
It has four small programs running at the same time and, next to the pins, two small eFPGAs that are programmed in Verilog.

![Block diagram](architecture.svg)

## 1. The idea: each job goes to the part that is fast enough for it

| Part | Pace | Its job | Programmed in |
|---|---|---|---|
| eFPGA of 16 LUTs, one per line unit | A decision every clock, 17 ns | Bits: Manchester, NRZI, bit stuffing, clock recovery, external clocks | Verilog, compiled to 35 words |
| Thread, four per cluster | An instruction every 4 clocks. Answers a pin in 7 to 10 clocks | Words, bit times, frames, moving data, time stamps | Assembly, 16-bit instructions |
| Host | A message at a time | Loading programs, reading results | SPI from any microcontroller |

A slow protocol such as UART or I2C needs only a thread. A fast one adds a line unit, which handles the bits while the
thread handles one word at a time. At 10 Mbit/s a 16-bit word lasts 96 clocks, which is 24 instructions for each thread.

## 2. Blocks

| Block | What it does | Area, µm² | State |
|---|---|---|---|
| Sequencer | One datapath shared by four threads in fixed turns | 77,500 | Model simulated, isolation proved |
| Line unit, two | Serialiser, bit timers, start pattern, CRC and an eFPGA of 16 LUTs | 51,600 each | Model simulated |
| Host port | SPI target that reads and writes the whole memory map | 7,600 | Model simulated |
| Pin matrix | Owner, source and output enable of every pin | 10,800 | Model for area only |
| Registers, address decoding, events | | 12,000 | Estimate |
| Program SRAM, data SRAM | 1024 × 16 each, one port | 79,700 each | IHP macro |

Areas are standard cells after synthesis, before placement. They move by one or two per cent between runs.

### Sequencer

Every clock belongs to one thread, always in the same order: 0, 1, 2, 3. A thread runs one instruction every four clocks,
15 million per second, and that never changes, whatever the other threads do. Each thread has eight 16-bit registers, a
program counter, a zero flag, a **deadline** and one **timed pin action**.

The timed pin action is what makes bit times exact. The program prepares the next pin value at any moment, and the pin changes
in the very clock in which the time base reaches the deadline. `waitt r0` waits for the deadline and moves it forward by `r0`,
so errors do not add up.

| Opcode | Instruction | Effect |
|---|---|---|
| 0 | `nop`, `signal mask` | Raise event flags |
| 1 | `ldi`, `ldih` rd, imm8 | Load the low byte and clear the high one, load the high byte |
| 2 | `addi` rd, imm8 | Add a signed constant |
| 3 | `add sub and or xor mov` rd, rs · `shl shr` rd · `now` rd | Arithmetic, and read the time base |
| 4 | `jmp bz bnz bdue` label | Jump: always, zero, not zero, deadline reached |
| 5 | `djnz` rd, label | Subtract one and jump if the result is not zero |
| 6 | `out` pin | Shift one bit from `r6` to a pin. Options: MSB first, open drain, timed |
| 7 | `in` pin | Shift one bit from a pin into `r7`. Option: MSB first |
| 8 | `hi lo z` pin | Set, clear or release a pin. Option: timed |
| 9 | `waitp` pin, level | Wait for a pin. Option: give up at the deadline |
| A | `waitt` rd | Wait for the deadline, then add rd to it |
| B, C | `ld`, `st` rd, rs, imm6 | Read or write data memory and registers at rs + imm6 |
| D | | Free |
| E | `sync` rd | Set the deadline to now + rd |
| F | `waite` mask | Wait for any of these events and clear them. Option: give up at the deadline |

### Line unit

A double-buffered 16-bit serialiser for sending, a shift register for receiving, one bit timer for each direction, a detector
for the start pattern, a CRC register of up to 32 bits with any polynomial, and an eFPGA of 16 four-input LUTs, each with its
flip-flop, that connects all of them to the pins.

The eFPGA is small on purpose. An [existing FPGA](https://tinytapeout.com/chips/ttihp26a/402) on an earlier IHP shuttle fills
the same 8x4 tile with 168 LUTs and nothing else, and an ordinary I2C controller
([OpenCores](https://github.com/freecores/i2c), mapped to four-input LUTs by Yosys) needs 416. As a program for a thread, the part
of I2C tried so far (start, address, acknowledge, stop) takes 42 words of SRAM. So the threads do everything that can wait four
clocks, and the eFPGA does only what cannot: line codes, bit stuffing, clock recovery, external clocks and conditions on two pins
in the same clock, such as the start of an I2C transfer.

The block is our own design and not a FABulous fabric. FABulous is the better choice for a large array, but not for 16 LUTs. Its
reference tile (`LUT4AB`, version 2.2.0), synthesised like ours with the cells of this process, takes 4,500 µm² per LUT, and ours
2,000.
It also needs border tiles and configuration logic, and tiles laid out apart. And here no path crosses more than two LUTs, so a
single timing analysis covers every possible configuration. The price is a small compiler of our own instead of nextpnr.

- **The configuration cannot create a loop.** Signals cross at most two LUTs between flip-flops, by construction.
- **Control travels with the data.** At 10 Mbit/s a thread is too slow to act between two bits. So the number of bits, the four
  control bits for the LUTs and the order "send the CRC now" are written next to each word and take effect exactly at the
  word boundary. That is how the model adds the CRC-32 of an Ethernet frame without a gap.
- **An external clock is data.** As an SPI target, the LUTs look for the edges of the external clock and move the serialiser.

### Memories and bus

Program and data have separate single-port memories. The program memory always serves the thread whose turn it is. On the data
side only one thread executes per clock, so there is nothing to arbitrate, and every target answers in one clock. No bus
target can stop a thread because the bus has no way to say "wait".

The host uses what is left: data slots that no thread uses, and the program slots of a thread that is halted. A protocol can
therefore be replaced while the other three keep running.

| Address (16-bit words) | Content | Access |
|---|---|---|
| `0x000`–`0x3FF` | Data memory | Host and threads |
| `0x400`–`0x47F` | Line unit 0: data, word control, timers, CRC, LUT configuration | Host and the owner thread |
| `0x480`–`0x4FF` | Line unit 1 | Host and the owner thread |
| `0x500`–`0x53F` | Pin matrix, one word per output | Host |
| `0x540`–`0x57F` | Identification, run bits, events, interrupt mask, time base, error flags | Host, and threads except the run bits |
| `0x800`–`0xBFF` | Program memory. Thread n starts at `0x800` + n × `0x100` | Host, while at least one thread is halted |

### Events

Sixteen flags (the model has eight). Eight are raised by programs with `signal`, and four by each line unit: buffer empty, word
received and two from its LUTs. A thread waits for flags without using the bus. The mask of `waite` has eight bits, so the
instruction needs one more to choose which half it looks at. Another mask selects which flags interrupt the host. Each flag has one
consumer, and an event that arrives in the clock in which its flag is cleared is not lost. A flag does not count: two events before
the thread looks are one.

### Host port

SPI mode 0. The first word is `{write, 000, address[11:0]}`, then any number of data words follow and the address counts up.
A read returns one dummy word first. If a word is still waiting for a free memory slot when the next one arrives, the new one is
dropped and an error flag stays set.

## 3. Pins

| Pin | Use |
|---|---|
| `ui_in[0]`, `ui_in[1]`, `ui_in[2]` | Host: select, clock, data in |
| `uo_out[3]`, `uo_out[2]` | Host: data out, interrupt |
| `uio[0..7]` | Eight bidirectional protocol pins, on the Pmod connector for the device under test |
| `ui_in[3..7]` | Five protocol inputs. `ui_in[3]` is the receive pin of the USB-UART bridge of the board |
| `uo_out[0]`, `[1]`, `[4..7]` | Six protocol outputs. `uo_out[4]` is the transmit pin of the same bridge |

The four SPI signals of the host fall on one hardware SPI controller of the RP2350 of the current demo board (SPI0: GPIO 17, 18,
19 and 36), so loading a program needs no bit banging.

Each output has an owner thread, a source (its owner, or a line of a line unit) and an enable mode: by the owner, always on, by
the neighbour line, or open drain. An order from a thread that does not own the pin is ignored. After reset the bidirectional
pins are released and the outputs are low.

## 4. What each protocol uses

| Protocol | Threads | Line units | State |
|---|---|---|---|
| UART, transmit and receive, 461 kbit/s | 1 each | 0 | Simulated. Receives from a sender 1.5 % faster or slower |
| I2C controller, 395 kHz | 1 | 0 | Simulated: start, address, acknowledge, stop, and a target that stretches the clock |
| I2C target, 400 kHz | 1 | 1, with 7 LUTs | Only the bit layer simulated: start, stop and data bits |
| SPI controller, 3 MHz | 1 | 0 | Simulated |
| SPI controller, 15 MHz | 2 | 1, with 6 LUTs | Simulated |
| SPI target, up to 5 MHz | 1 | 1, with 5 LUTs | Line unit simulated without a thread. At 7.5 MHz it receives well, but its output is late |
| Ethernet 10BASE-T, 10 Mbit/s | 2 | 1 per direction, 14 LUTs | Simulated: complete frame with preamble and CRC-32. Link pulses still to do |
| USB low speed, 1.5 Mbit/s | 2 | 2, with 8 and 10 LUTs | Simulated: NRZI and bit stuffing. Packets still to do |
| CAN | | | A first version of its bit layer needs 20 LUTs and does not fit in 16 |
| 1-Wire, SWD, SENT, BiSS-C, WS2812 | | | Not tried yet |

## 5. Does it fit?

The 8x4 tile has 1.225 mm². With two SRAMs, 10 µm of margin around them and the 60 % density of the template, there is room for
0.625 mm² of cells.

| | Cells | Room | Used |
|---|---|---|---|
| One cluster: 4 threads, 2 line units, 2 SRAMs | 0.211 mm² | 0.625 mm² | 34 % |
| Two clusters: 8 threads, 4 line units, 4 SRAMs | 0.401 mm² | 0.515 mm² | 78 % |

The clock tree and the buffers come on top. **The plan is to finish one cluster first, and to add the second one only if the
first layout confirms these numbers.** The second cluster is another instance of the same module, so it adds protocols without
adding new logic to verify.

A clock at 60 MHz gives 16.7 ns. At the slow corner (1.08 V, 125 °C), before wires, the longest path is the program memory
followed by the operand read: 7.4 + 2.3 = 9.7 ns. The sequencer needs 5.1 ns and the line unit 5.9 ns.

## 6. What has been checked

| ID | Claim | Result | Where |
|---|---|---|---|
| A-01 | Threads do not disturb each other | UART, SPI, I2C and a data mover at once: 2,769 UART edges, all exactly 130 clocks apart | `tb_threads` |
| A-02 | The same, for any program | Proved by induction: nothing that threads 1 to 3 execute changes the registers, timing, memory requests or waiting pin action of thread 0. Events and shared data are taken as equal, because they are the channels between threads. The proof stops before the pins: in the model any thread can write any pin | `formal/` |
| A-03 | A protocol can be replaced while the others run | New program written over SPI, read back and started. No fetch of another thread disturbed. A write that waits for a free slot keeps its address and data | `tb_reload`, `tb_host` |
| A-04 | A complete Ethernet frame at 10 Mbit/s | 60 bytes and CRC-32 sent without a gap and received without errors, also when every edge moves by up to 9 ns and the clock of the sender is 200 ppm off. At 13 ns most frames fail | `tb_frame` |
| A-05 | Line coding is only configuration | Ethernet, USB and SPI run on the same hardware. With the LUT that drives the line stuck at 0, all three fail | `tb_line` |
| A-06 | Any CRC | Check values of Ethernet, USB data and USB token | `tb_crc` |
| A-07 | Waits end, and clearing a flag loses no event | Pin and event waits give up on time. 80 events sent, half of them in the clock of the clear, 80 counted | `tb_waits` |
| A-08 | The I2C clock keeps the times of fast mode | Low 1,333 ns, high 1,199 ns, period 2,532 ns at least, also with a target that stretches the clock | `tb_threads` |
| A-09 | An I2C target sees every start and stop | 200 transfers whose data settles 100 ns before the clock, none wrong | `tb_i2c_target` |

Faults were also put into the models on purpose. The checks found the first eight. A ninth, an interference at the output pin, was
not found, because the proof of A-02 stops before the pins. These faults are not kept as a script yet.

**Known gaps, to be closed in the chip.** Independent reviews found them on 31 December:

- The pin matrix takes one action per clock, but four timed actions and an immediate one can fall in the same clock.
- A timed pin action whose deadline has already passed waits for the next turn of the time base, 1.1 ms. It has to act at once and
  set an error flag.
- The proof of isolation has to reach the pins, through their owners.
- The gate of the configuration latches comes straight from logic. They have to become flip-flops, or get a registered strobe.
- `waite` clears the events without saying which one arrived.
- The model of the sequencer has 10 address bits, and the memory map needs 12.
- The time base has 16 bits and starts again every 1.1 ms, too short for the time stamps of a slow sensor.

**Not checked yet:** placement and routing, the SRAM macros in the Tiny Tapeout flow, the pin matrix and its owners, the
instructions that no example program uses (`or mov shl shr bnz bdue`), the gate-level netlist, and any real device. The
configurations of the eFPGA have been simulated, but not yet proved equivalent to their Verilog. The devices at the other end of
these tests are our own models, so independent ones are still needed.

## 7. Plan

Target dates, counted back from the deadline of 18 January 2027.

| Date | Result | If it fails |
|---|---|---|
| 4 January | One cluster and two SRAMs through the Tiny Tapeout flow and its precheck | Memories made of latches: 64 words per thread and 64 of data. It still fits, at 53 % |
| 9 January | One cluster complete, with a test for each claim and both roles of UART, SPI and I2C | Cut protocols, not tests |
| 12 January | Decision on the second cluster, with the real numbers of the layout | Submit one cluster |
| 14 January | No more changes to the RTL | |
| 16 January | Gate-level simulation, documentation, example programs and demo | |
| 17 January | Submission, one day early | |

**The demo:** an accelerometer on SPI, a magnetometer on I2C and a GPS on UART at the same time, each sample with its time
stamp. Then one of the three is replaced live by a protocol that was not on the list, without stopping the other two.

## 8. Decisions to confirm

1. **SystemVerilog.** It is the direct path through the Tiny Tapeout flow, the formal tools and gate-level simulation.
2. **One cluster first**, the second only after a clean layout.
3. **Five fixed pins for the host**, 19 for protocols.
