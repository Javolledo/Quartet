# Architecture

Quartet is a chip that speaks serial protocols that were not known when it was made. It contains no UART, SPI or I2C block. It has small programs that never disturb each other,
and next to the pins it has small eFPGAs that you program in Verilog.

This page explains the parts and the reasons. The exact behaviour of every bit is in [spec.md](spec.md).

![Block diagram](architecture.svg)

## 1. The idea: each job goes to the part that is fast enough for it

A serial protocol mixes jobs of very different speeds. An answer to a packet can take microseconds, a word takes tens of clocks, and a line code such as Manchester needs a decision in
every clock. A processor is good at the first two and too slow for the third. An FPGA does the third well and wastes its area on the other two.

| Part | Pace at 60 MHz | Its job | You write |
|---|---|---|---|
| eFPGA of 16 LUTs, one in each line unit | A decision every clock, 17 ns | Line codes, bit stuffing, clock recovery, external clocks | Verilog. 39 configuration words |
| Thread, four in each cluster | An instruction every 4 clocks, 67 ns | Words, bit times, frames, addresses, answers | Assembly. 16-bit instructions |
| Host, any microcontroller with SPI | A message | Loads programs, reads results | Python or MicroPython |

Slow protocols such as UART or 1-Wire need only a thread. A fast one adds a line unit: the eFPGA takes care of the bits while the thread takes care of the words. At 10 Mbit/s a 16-bit
word lasts 96 clocks. That is 24 instructions of a thread, enough to fetch the next word and count, and far too few to encode the bits.

## 2. What we do differently from PIO and PRU

The two usual references for this kind of chip are the PIO of the Raspberry Pi microcontrollers and the PRU of the TI Sitara parts.

| | PIO (RP2350) | PRU | Quartet |
|---|---|---|---|
| Programs at once | 12, in three blocks | 2 per subsystem | 8, in two clusters |
| Program size | 32 instructions, shared by the four of a block | Kilobytes | 256 instructions each |
| Arithmetic and decisions | Almost none: the processor does them | Complete, 32 bits | Complete, 16 bits |
| Line codes | A program: several instructions per bit | A program | **Verilog**: one decision per clock, beside the program |
| CRC | Outside, in the DMA | Fixed polynomials, on newer parts | Any polynomial up to 32 bits, on the bits of the wire |
| Exact time of an edge | Counting instructions | Counting instructions | A deadline: the pin moves in that clock, whatever the program is doing |
| One protocol cannot delay another | True between state machines, but they share the processor and the DMA that feed them | Each core is alone, but they share memory and buses | True up to the last word of data, because everything a protocol needs is inside its group (section 6) |

## 3. Threads

One datapath serves four threads in turns that never change: in each clock the thread that executes is `TIME mod 4`. A thread runs 15 million instructions per second, not one more and not
one less. There are no stalls, no caches and no interrupts, so the time of a program can be read from its listing.

**Why not four small processors?** The registers of the four threads take 29,000 µm² and the rest of the sequencer 21,000 µm². Four copies would pay that second part four times.
The turns also remove the hazards of a pipeline: when a thread executes again, its previous instruction ended long ago.

**A pin action has a deadline.** `waitt r0` waits for the deadline of the thread and moves it `r0` clocks forward, so errors do not add up. An action with the option `t` is prepared at any
moment and happens in the exact clock of the deadline. The program does not have to be punctual, only early. If it is late, the action happens at once and an error flag tells the host.

**Reaction.** From the edge that samples a pin to the edge that moves another one, a thread needs 6 to 9 clocks and a line unit needs 2.

## 4. Line units

A line unit turns words into bits and bits into words. The common part of all protocols is fixed logic: a buffered shift register for sending and another one for receiving, two bit timers, a
detector for the start pattern and a CRC register with any polynomial. What differs from one protocol to another goes through the eFPGA:

- what each bit looks like on the wire, when a received bit is valid, when the bit timer has to start again;
- when to repeat a bit (stuffing), when to cut a word, which bits count for the CRC, which events wake a thread.

**Control travels with the data.** At 10 Mbit/s a thread is too slow to act between two bits. So the number of bits, four control bits for the eFPGA and the order "send the CRC now" are written
next to each word and take effect exactly at its first bit. That is how the CRC of an Ethernet frame follows the data without a gap.

**An external clock is data.** When somebody else drives the clock, as for an SPI target, the eFPGA looks for its edges and moves the shift registers. No second clock enters the chip.

## 5. The eFPGA

Sixteen elements, each with a four-input LUT and a flip-flop, and one 4-bit counter. It is small on purpose, because the threads do everything that can wait four clocks. To find the right size
we wrote 52 functions of real and invented protocols and tried them on many structures ([the study](../prototype/fabric_study)):

| Structure | Functions that fit | Area with its configuration |
|---|---|---|
| 12 LUTs and the counter | 46 of 52 | 29,460 µm² |
| **16 LUTs and the counter** | **52 of 52** | **37,950 µm²** |
| 16 LUTs without the counter | 46 of 52 | 36,070 µm² |
| 24 LUTs without the counter | 52 of 52 | 51,220 µm² |

**What it gives** is measured in [`verif/without`](../verif/without): the fastest programs that we found for seven jobs with its logic and without it, against the same devices. With it a line unit receives a UART at 20 Mbaud instead of 7.5, and an SPI target takes
any clock up to 5.1 MHz instead of 2.6. In 10BASE-T it adds the CRC. During a USB transfer it leaves the thread 67 % of its time instead of 33 %, and on a full CAN bus 32 % instead of 8 %. To send a UART, to receive I2S, and for the rate of CAN and 10BASE-T it gives nothing: there an eFPGA that only joins wires is as fast.

**No configuration can break it.** The elements form two levels, and a signal crosses at most two LUTs between flip-flops. A loop cannot be written. So one timing analysis covers every
function that anybody will ever load, and the user needs no timing tools. In an ordinary FPGA both things depend on the design.

**The compiler proves its work.** `python -m quartet.fabric spi.v -o spi.bit --prove` maps the Verilog with Yosys and MaxSAT, places it with SAT, and then proves by induction that the RTL of the
chip, with those 39 words, does the same as the Verilog, for every input and for ever.

**Why not FABulous?** It is the better choice for a large array. With 16 LUTs, its border tiles and its configuration logic weigh too much: its reference tile takes 4,500 µm² per LUT with the
cells of this process, and ours takes 2,400 with the counter included. It would also need nextpnr on the side of the user, and an analysis of time for each function.

**The configuration is in latches**, 609 in each unit, less than half as large as flip-flops with an enable. The strobe of each word comes from a flip-flop, and the data stays still before and after it.
[A script](../phys/flow/latch_check.sh) checks both things on the finished layout.

## 6. Groups: a chip that can be changed while it works

A protocol is a **group**: some threads, some pins, some blocks of memory and perhaps a line unit. The hardware does not let a program write outside its group. What it tries is ignored and sets an
error flag. Together with the fixed turns, this gives the property that we consider the most useful of the chip:

> Whatever the programs of the other groups do, also if they are wrong, no pin of this group moves one clock earlier or later, as long as it does not wait for something from them.

So a protocol can be stopped, replaced by another one and started while the rest keep running. The host does it through free slots of the memories: it can delay nobody.
There are four groups in each cluster. After reset everything is in group 0, so a simple use needs no configuration.

## 7. Memories, bus and host

Each cluster has 1024 words of program and 1024 of data, in two SRAM macros of the foundry kit. The program memory always serves the thread whose turn comes. On the data bus only one thread executes
in each clock, so there is nothing to arbitrate. Every target answers in one clock, and the bus has no way to say "wait".

The host port is an SPI target with a clock of up to a sixth of ours. It reads and writes the whole memory map, also while the threads run. It is enough to load a complete cluster, programs, data and configuration,
in about 4 ms. A register adds up everything that was written, so a load can be checked with one read.

## 8. Pins

Five pins belong to the host port. The other 19 are free: eight bidirectional, five inputs and six outputs. For each output the pin matrix chooses the group, the source (the threads or a line of a
line unit), the inversion and the output enable: decided by the program, always on, by another line, or open drain. All inputs pass through two flip-flops.

The first bidirectional pins are those of the Pmod connector, and two pins are those that the demo board connects to the UART of its microcontroller, so a UART works without any wire.

## 9. Area and speed

Synthesis with the cells of the process, before placement:

| Block | Area, µm² | Share |
|---|---|---|
| Two line units | 133,200 | 58 % |
| &nbsp;&nbsp;&nbsp;of them, the two eFPGAs | 75,700 | 33 % |
| Sequencer, with the registers of the four threads | 50,100 | 22 % |
| Pin matrix | 18,400 | 8 % |
| System registers, bus and flags | 12,200 | 5 % |
| Host port, time base and input flip-flops | 14,300 | 6 % |
| **One cluster and the common part** | **228,800** | |
| **Two clusters** | **435,100** | |
| Memories, 79,700 each | 159,300 or 318,700 | |

A clock of 60 MHz is what the demo board gives without a fractional divider, and what its pads are expected to follow. It leaves 16.7 ns for each path. The longest ones start at the program
memory (7.4 ns in the slow corner), pass through the decoder and end at the registers.

## 10. Limits

- **Speed on the wire.** Outputs change on the edges of the 60 MHz clock and inputs are sampled there. To recover the clock of a line code takes about five clocks per bit, so the end is
  near 12 Mbit/s. A clock that the chip itself drives can go up to 30 MHz.
- **An external clock** is seen two clocks later. As an SPI target the chip answers in time only up to a few MHz.
- **Memory.** 256 instructions and 256 words of data for each thread, if they are shared equally. Longer messages pass through the host.
- **The voltages are those of the board.** CAN needs its transceiver, 10BASE-T its transformer, and USB its resistor.
- **The program is lost** when the chip is not selected, like in every design of the shuttle. The host has to load it again.
