# How the chip was verified

Three rules guided all of it:

1. **Nobody checks their own work.** The specification, the RTL, the model, the devices and the programs were written by different authors, most of them AI models of three companies (section 8).
   I2S and S/PDIF are the exception: one author wrote the program and the device, and sigrok is the independent judge. Each one worked from the [specification](spec.md), without looking at what the others wrote.
2. **Every check has to be able to fail.** Next to each check, except the lint, there is an error planted on purpose that it has to catch. A check that never failed proves nothing.
3. **What was not checked is written down** (section 7).

## 1. The layers

| Layer | The question it answers | Judge | Command |
|---|---|---|---|
| Attack on the text | Can the specification itself be wrong? | Three AI models that try to break it, before any RTL | Section 2 |
| Lint | Is the RTL plain and without surprises? | Verilator, Icarus and Yosys, no warning allowed | `verif/lint.sh` |
| Structure | One clock, one reset, every input synchronised, every output from a flip-flop, every state machine with its own codes? | The netlist of Yosys, and 17 broken copies | `verif/structure.py` |
| Recovery proof | Is there a state with no way out? | SMT, from any value of the flip-flops | `verif/recovery/recovery.py` |
| Lockstep | Does the RTL do what the specification says, in every clock? | A second implementation in C++ | `verif/lockstep/run.sh` |
| eFPGA proof | Do these 39 words do the same as this Verilog? | SAT, for every input | `python -m quartet.fabric x.v --prove --spoil` |
| Isolation proof | Can a protocol disturb its neighbours? | SAT, for every program and configuration | `verif/isolation/run.sh` |
| Protocols | Does a real device understand the chip? | Device models written from the standards | `verif/bench/run.py examples/spi` |
| Time | Can a program be late for its own deadline? | Every path of the program, and the C++ model against the answer | `python -m quartet.timing x.s` |
| Old events | Can a thread that is started again take an old event for a new one? | Every path of the program, and the C++ model against the answer | `python -m quartet.flags x.s` |
| Third party | Do other people read the same on the wires? | The decoders of sigrok | `verif/sigrok/judge.py --all --bad` |
| Netlist proof | Is the final netlist the RTL, whatever its registers hold? | SAT, for every register, memory pin and output | `verif/gates/equal.py` |
| Gates | Did synthesis and layout keep all this? | The same tests on the netlist | `verif/gates/`, `CHIP=gates` |
| Real board | Does it work outside a simulator? | The RTL in an FPGA, and the drivers of Linux on a Raspberry Pi 5 | [`fpga/acorn`](../fpga/acorn/PLAN.md) |

## 2. The specification was attacked first

Before anybody wrote RTL, three AI models of different companies received the specification with one order: break it. A fault in the text costs a line to correct there, and it passes every later check, because
everybody implements it faithfully. The most serious ones:

| Found in the text | What would have happened |
|---|---|
| A request of the host that waited for the bus stopped the following ones, also the order to stop a thread | Four programs that load data in every instruction would have locked the host out for ever |
| A deadline of more than 32,768 clocks ago looked like one in the future | A program that was very late would have waited a millisecond more instead of reporting the error |
| The property of isolation was false as it was written | The proof would have failed, or worse, would have proved something else |
| A gap between two words that have to be continuous left no trace | A damaged frame on the wire, without an error flag |
| A received word could be read twice | A byte repeated, only with some timing of the program |

## 3. Two implementations of one text

The specification says what the chip does in each clock. The authors of the RTL and the author of the [C++ model](../verif/model) worked from it and never saw the code of each other. Then both run side by side, with random
programs, random configuration, random eFPGA functions, traffic of the host and noise on the pins, and their whole state is compared in every clock.

When they differ, one of the two is wrong or the text can be read in two ways. All three things happened:

| Found | Where was the fault | What it was |
|---|---|---|
| `addi r0, -1` gave 255 | RTL | The constant entered the adder without its sign |
| A thread that read its own program counter saw the next one | Model | The counter moved before the access |
| The second of two writes of the host was served two clocks later than the model expected | The text | It did not say when the next request may start. Now it does |

One minute on a laptop compares 160 million clocks. The long runs, five hours on two laptops, compared 70,656 million, from 590,125 random programs on chips of one and two clusters, without a difference. (2,712 of them stop early: they turn on an eFPGA in the middle of its configuration, and the specification does not say what it does then.) The random programs reach every branch of the RTL (306 of 306), 201 of 204 lines and 1,464 of 1,464 functional cases (each instruction with each result of its
flags, each pair of actions on the same pin in the same clock, and so on).

**Is it able to see an error?** A script makes 649 copies of the RTL with one change each: an inverted condition, an exchanged operand, a missing term. The comparison catches 647. The other two change nothing that
can be seen. One makes a memory read more often than needed, and nobody uses what it reads. The other copies the number of the cluster of a request one clock earlier, when it has had its final value for a long time.

The first version of the script took at most 15 places of each file, made 278 copies and caught 277. With all the places, two changes in the priority between the threads on a pin escaped: the random programs almost never
made several threads move the same pin in the same clock to different levels. Now two more cases do it 120 times each. The RTL passed them as it was. Another change had escaped before, a read of the host
answered so late that its place in the SPI frame has passed. It has its own test too.

## 4. A proof for each function of the eFPGA

The user of an FPGA trusts its compiler. Here nobody has to. After mapping and placing the Verilog of a function, `--prove` takes the RTL of the eFPGA, writes the 39 words into its configuration, and proves by
induction that its 13 outputs are equal to those of the Verilog in every clock after reset, for any input. The proof takes seconds. `--spoil` then inverts one bit of the configuration and requires that the proof fails.

The 52 functions of [the study](../prototype/fabric_study) pass, and so does every function of `examples/`.

## 5. A proof that protocols do not disturb each other

The promise of the chip is that a protocol can be replaced while the others keep running. A test can only show some cases, so this is [proved](../verif/isolation) on the RTL of the whole chip. Take two copies with the same pins, in which
only one group is the same. Programs, data, line units and configuration of the other groups are anything, and different in each copy, and the host may load and start them. Then the threads, line units, memory
and pins of that group are the same in both copies in every clock, for ever.

- It is an induction: from any state in which the group is equal, the next one is equal too. Every flip-flop of the chip needs an owner in the statement, or the script stops.
- It holds for one and two clusters, with latches and with flip-flops, in two minutes.
- The assumptions are nine rows, for example that the group does not read the memory of others. Without any one of them the proof fails, so none is there for nothing. And they do not contradict each other: a real run from
  reset, loaded through the pins of the host, fulfils them for 399 clocks while the others attack.
- 22 copies of the RTL with one permission check less, one turn that depends on another thread or one register shared by two are all caught.

**No state is a trap.** The lockstep starts from reset, so it never visits a value that the chip should not reach. [Another proof](../verif/recovery) starts each block with any value in its flip-flops. Raising the
select once is enough for the host port to read and write well again, and to stop the threads. Halting a thread removes its old actions, and turning a line unit or an eFPGA off makes it forget what it was doing.
The same proofs show that the data of a configuration latch never moves while the latch closes, and the check of the structure that every latch takes its data straight from one of the two registers of that proof. 17 broken copies are all caught.

## 6. Protocols against devices that somebody else wrote

Models of UART, LIN, I2C, 1-Wire, PS/2, SPI, JTAG, SWD, CAN, USB and 10BASE-T devices are in [`verif/devices`](../verif/devices). Each one was written from the public standard and the data sheet of a real part, by an author
who did not know the chip, and was reviewed by a third one. A **checker** listens to the wires and reports every limit that is broken, with the paragraph of the standard. It has a negative test for each rule. To see if these
tests are good enough, 239 mistakes were injected in the models of UART, LIN, I2C, 1-Wire and PS/2. The first versions noticed 198 of them. Now all of them are noticed.

Each protocol of [`examples/`](../examples) then passes five kinds of tests:

1. The complete use, through the same Python code that runs on the real host.
2. The slowest and the fastest rate, the error of the clock at the other end that the standard allows, and the clock of the chip at ±100 ppm.
3. Errors on the wire: the program notices, says so, never hangs, and the next transfer works.
4. Noise inside: every other thread uses the bus in each instruction while the host reads memory. The edges on the pins stay in the same clocks.
5. A program with one wrong constant, which has to be caught.

They run on the C++ model, which is fast, and the first and the last kind also on the RTL. The model starts with random memories when `QUARTET_SEED` is set, because a real SRAM does.

**A third party.** We wrote both ends of these wires. So the decoders of [sigrok](https://sigrok.org), written by other people for real logic analysers, read the same wires, and their list has to be exactly the
one of the test: the same bytes, in the same order, and nothing else. A run with one wrong bit has to be noticed, in each of the 13 cases, and in the 89 that the four families of protocols and the external clock bring in their own `sigrok_cases.py`. Sigrok has no decoder for 10BASE-T, and SpaceWire, USB at full speed and the SPI tap have no case.

**A real Linux kernel.** In [`verif/linux`](../verif/linux) the other end of the wires is not a model of a computer but the kernel itself, with the drivers that it has for everybody. It finds the USB port of the chip and makes
`/dev/ttyACM0`, finds the keyboard and reads its keys, and reaches the Ethernet port with its own ARP. 300 pings, 300 UDP messages and 64 KiB through the serial port, there and back, came without a loss. The chip and the wires are still simulated.

**Real devices.** The sigrok project publishes 1,018 recordings of real devices, made with logic analysers. [`verif/captures`](../verif/captures) plays into the pins those that a chip can understand by listening.
The first round had 364, of UART, DMX512, LIN, CAN, PS/2, SPI and I2C. At first the chip and sigrok said the same in 326. Eleven of the other 38 showed five faults of our programs that no device model had found: an SPI sensor that mixed two address bits when the clock was slow,
a wrong length in a log, an I2C sensor that could miss a START or store an address as data after an unusual STOP, and a LIN responder that refused a slow node. Next to the second one there was a worse one, a word lost in a read from address 0.
All of them are corrected, and the SPI sensor became fast enough for nine more recordings: since then it is 352 of 373.

The second round came with the protocols of 1 January, which had passed our tests and sigrok: 171 recordings more, and 135 equal. Eight programs were wrong, of an AM2301 sensor, EM4100 tags, PDI, Qi, SWIM, FlexRay, an SD card in SPI mode and an SDA2506 memory. In several of them the device model and the program agreed
on something that real devices do in another way: the sensor sends 24 bits that its data sheet does not have, a programmer enters SWIM at another speed, a host sends no CRC because nobody asked for it. Agents that had not written those programs corrected them, each with a test that fails on the old one.
A program for [clocks of up to 25 MHz](../examples/external_clock) then took the SPI recordings that were too fast for the sensor: 20 more, all equal, among them an Ethernet controller at 16 MHz. With one of I2S it is 536 of 565 today. In the other 29 the recording breaks its standard or is too coarse, cannot be replayed as it is, or comes from a device that had its own reasons to refuse. [Each one is explained](../verif/captures/differences.md).

**A second reader of the standard.** For the four families of protocols of 1 January the same author had written the program and the device at the other end, so a wrong reading of a standard was in both, and the tests passed. Another model then read the documents and wrote 67 short tests from them. 34 failed.
An SD card acknowledged a write and lost it if the host raised the select at once, a CEC device went on sending after another one had won the bus, and a charger refused half of the packets that a phone may send. The authors of the corrections read the rest of each document too and found more, such as a smart card that let anybody try its code without end.
Five of the 67 still fail: four ask an SDQ battery for its data without the CRC that comes first, and the fifth wants the first bit of an AD7920 in 22 ns, where the chip needs 33 to 50. Since then the device is written from the standard by another model than the program.

**A real board.** The same RTL, with both clusters, runs in an FPGA next to a Raspberry Pi 5, on public boards of [fpgas.online](https://fpgas.online). The two runs of the table are at 30 MHz. Three later ones are at the 60 MHz of the chip: below the table.
[The plan](../fpga/acorn/PLAN.md) with the condition and the planted error of each test was public before the run it applies to, and [the output of every run](../fpga/acorn/results) is next to it, also of the four that failed.
The programs of the other side are the drivers that the kernel of the Pi has for everybody:

| Test | Result on each of two boards |
|---|---|
| Self-test, 12 stages | 12 of 12 |
| UART, 9,600 to 921,600 baud | 4,096 bytes each way at each of four rates, none wrong |
| SPI flash | Linux finds it by its ID `ef4017`, reads it 10 times, erases and writes it |
| I2C thermometer and memory | 64 of 64 temperatures, and 256 bytes 10 times |
| Six devices on four wires: memory, thermometer and clock on I2C, 1-Wire thermometer, and a humidity sensor or an infrared receiver | 100 of 100 reads of the memory and of both thermometers, 20 of 20 of the humidity sensor, and the clock advances 60 s in 60 s |
| The humidity sensor becomes an infrared receiver and comes back, ten times, while Linux reads the others | No read failed or was wrong |
| An I2C sensor is replaced 20 times under a UART that sends in both directions | Not one byte lost |

On one of these boards the chip was also the controller of a real memory, the S25FL256S flash that configures the FPGA. It read its identity and 2 MB of it at 15 MHz, and the SHA-256 is the one that the makers of the card publish. The card belongs to others,
so a guard in the FPGA lets only read orders through. It is [proved](../fpga/acorn/proof), also as it is in the netlist of the bitstream, and the 32 MiB of the flash were the same before and after.

The first runs found mistakes in our self-test and in our scripts, none in the chip. About 3 in 1,000 first searches of the 1-Wire thermometer fail, and that is Linux: it counts the time of each bit in software, and an interrupt makes a bit longer.
Without interrupts none of 238 failed.

**The same card at 60 MHz: two runs failed, and the third passed, 15 of 15 tests.** With Vivado the whole chip closes its timing at 60 MHz in this FPGA. Each run has all the tests after one load: the self-test, the UART, the devices of the table, the replacements under traffic, and the flash at up to 30 MHz on the wire.
The first two runs had 13 of 14. In both the same test failed: while other threads were replaced, the 1-Wire thermometer gave the temperature from before, whole and with a right CRC, in 1 of 11 reads and then in 3 of 11. So the order to measure had been lost, and we could not show by whom. They stay failed.

For the third run a free thread of the chip recorded the wire, with the time of each edge to 17 ns. Before the run we published what excuses a lost order: one of its bits is longer than the data sheet of the thermometer allows, and the three counters of our program did exactly what the edges say. Two of 11 orders were lost.
In one Linux held a bit low for 716 µs and in the other for 408, where 120 are allowed and our program takes 384 for a reset. The Pi makes these bits in software, and an interrupt makes them longer. In all 22 recordings the counters agree with the edges. The limits: the recorder is in the chip that is tested, so a wrong clock would be
in both; and it is likely, but not proved, that the orders of the first two runs were lost in the same way. [The result](../fpga/acorn/PLAN.md#result-run-8) has every edge.

**A clock that is not ours.** In the same run the Pi sent SPI and I2S with a clock of its own, from a small state machine at 200 MHz and without Linux in between, and the chip listened. Of 230,880 words not one was wrong, at 1, 5, 10, 14.3, 20 and 25 MHz. Up to 20 MHz it had to pass, and 25 was only measured.
The chip looks at that clock with its own, so each half has to last 17.5 ns. At 25 MHz it lasts 20, and little is left for a worse board. In this test the chip only listens, and does not answer.

**A real Ethernet PHY: one test of five failed.** On an Arty A7-35T, also of fpgas.online, the chip wrote by MDIO what a DP83848J offers over the cable, and the network adapter of a Raspberry Pi at the other end saw exactly that in 8 of 8 rounds.
The run has failed all the same, because one condition was not met: for the way back, the pause bit that the chip read from the PHY is not the one that Linux gives for its own adapter. [The result](../fpga/arty/RESULT.md) has the log, and what we know of the cause.

**Never late.** The thread of a program always runs at the same speed, so the time of each path can be counted. [`quartet.timing`](../verif/timing) follows all of them and says how many clocks are left at each deadline, or gives an
input with which the program is late. Nearly all the deadlines depend on values that the host writes, such as the length of a bit, so the tool needs their range in [a note](../verif/timing/examples.txt). The examples have 197 deadlines. 168 are proved and the other 29 may be late on purpose: each note
says why. Without the notes 24 are proved. [A second check](../verif/timing/ranges.py) builds each driver with extreme and random settings and compares what it writes with
the notes. It found settings that the drivers accepted and that made the program late, and notes that were not true. Is the tool right? 1,450 random programs ran on the
C++ model: none that was proved was ever late, and with one clock less than the tool asks for, the tool refuses all of them. 31 broken copies of the tool are all caught.

**Cases that nobody chose.** All these tests were written one by one, by somebody who knew the program. So UART, SPI, I2C, USB at low speed, 10BASE-T, JTAG, SWD, PS/2 and CAN also have [random sessions](../verif/random). A seed gives the settings, the
data, the pauses, the errors of the other side, the error of both clocks and the phase between them. Before the sessions, a plan for each protocol lists what its standard asks, with the cases that have to come up, and a case that never comes up needs a written reason.
They found more than thirty faults in programs and drivers that had passed everything above, and none in the chip. Sixteen were in CAN, most of them in its error counters, which nobody sees on the wire. A correction counts only after sessions with seeds that
its author has not seen: the last ones of CAN were 1,000 on the model and 26 on the RTL. A rare case is still a matter of luck there, so CAN has [a grid](../verif/random/grid/can) too. It makes each bit of a frame wrong, one after the other, with each of 35 events after it: 96,040 cases at two rates.
A fault that one session of 800 had met shows there 30 times at 500 kbit/s. What is left is in [the list of limits](../examples/can) of the example, nearly all of it above 600 kbit/s.

**Old events.** An event stays raised until the thread looks at it. Random sessions found that our I2C device, stopped in the middle of a transfer and started again, took an old START for a new one and blocked the bus. That can be seen in the program without knowing the
protocol, so [`quartet.flags`](../sw/FLAGS.md) now looks for it in any program. It found that fault, and the same pattern in a second program that we had not suspected. Both are corrected. [Is it right?](../verif/flags) 32,000 random programs ran on the C++ model with and without old events.
The 18,489 in which the tool finds nothing behave the same, clock by clock. Of those in which it finds something, two thirds really change. A first version missed the programs that read the flags from a register: another model found that with this check. 21 broken copies of the
tool are all caught. It pointed at 37 of the 89 example programs, and in the end every place was judged. 20 were faults, each corrected with a test that fails on the program of before: the SPI device sent a word twice, the trigger of the SPI tap fired at a wrong byte, and the
SPI flash answered its first command with wrong bytes. The others cannot do harm, and the program says why in a comment next to the instruction (`;! old MAIL0: reason`). Most of them wait for an order of the host, which has to count if it came before the start. The tool now finds nothing in the examples, and a
new finding makes the check fail.

**An assumption that hid mistakes.** At first a transfer of the host took 7 clocks on the model. On the wire it takes 360 at 8 MHz. Every test passed. With the true time seven of them failed: two promised more Ethernet
frames per second than the host can fetch, and the others needed a host that answers at once. The model now takes the same time as the pins, and one test measures it.
The memories of the model were empty at the start, too. On a chip they hold anything: with random words, the USB keyboard gave a wrong answer to one request. Now they always start with random words.

**The first hour with a real chip.** The [self-test](../sw/demo_board) for the demo board runs here first: on the model and on the RTL, with one and with two clusters, and under MicroPython. To know that it would find
a fault, eight are planted between it and the chip, such as two crossed address lines, a thread that never runs or one wrong bit in an eFPGA. Each one fails the stages that it should, and no other. In the eFPGA it goes bit by bit and wire by wire: each of the 609 configuration bits stuck at 0 or at 1, each multiplexer that takes a wrong source, and each of their inputs stuck. They are 20,201 planted errors, all noticed.

## 7. What is not checked

- No silicon. On the FPGA all tests have passed together at 60 MHz in one run of three, on one board. The host comes there through JTAG and not through the pins of Tiny Tapeout, and only four wires leave the board.
- On those four wires a real computer uses the devices that our programs imitate. The opposite, a controller of ours with a real part at the other end, has been tried with one part, the flash memory. Real parts have habits that no data sheet mentions.
- The free simulators ignore the timing checks of the cells. A netlist that passes in Icarus can still have a setup violation of 0.8 ns: we tried.
- Static timing analysis covers the inside of the chip. The multiplexer and the pads of Tiny Tapeout add a delay that nobody has measured yet in this process. We [computed it](layout.md#outside-the-tile), and the limits of the examples count with the slow corner.

## 8. Who did what

The project was made by one engineer and several AI models in parallel. The engineer chose the goal and the direction, asked for the rules above and took the decisions. The models wrote the code, the tests and most of the text.
So that no model confirms its own mistakes, the work crosses from one to another:

| Part | Written by | Checked by |
|---|---|---|
| Specification | Claude Opus 5.6 | Reviews by GPT-6.3 Astra, Gemini 4 Neon and Claude Mythos 5.2, and the two implementations |
| RTL: sequencer and eFPGA | Claude Opus 5.6 | Lockstep, proof |
| RTL: bus, registers, flags | Claude Sonnet 5.6 | Lockstep |
| RTL, all of it, before the freeze | | Claude Mythos 5.2 and GPT-6.3 Astra, each without the report of the other |
| RTL: line unit, pins, host port | Gemini 4 Neon | Lockstep |
| Model in C++, lockstep, test bench | GPT-6.3 Astra | The RTL, planted errors |
| Devices: UART, LIN, I2C, 1-Wire, PS/2 | Gemini 4 Neon | Claude Opus 5.6 |
| Devices: SPI, JTAG, SWD, CAN, USB, 10BASE-T | GPT-6.3 Astra | Gemini 4 Neon. USB and 10BASE-T only in part |
| Device: SpaceWire | Gemini 4 Neon | Claude Sonnet 5.6 and Opus 5.6 |
| Linux kernel at the other end | Gemini 4 Neon | Claude Opus 5.6 |
| Analysis of the time of a program | Claude Opus 5.6 | The C++ model, and another session with other random programs |
| Compiler of the eFPGA | Claude Opus 5.6, GPT-6.3 Astra | A proof for each result |
| Isolation proof | Claude Opus 5.6 | 22 broken copies, and every assumption shown to be needed |
| Structure, recovery and netlist proofs | Claude Opus 5.6 | 17, 17 and 200 broken copies |
| Programs of `examples/` | An author who did not write the device | sigrok, and the review of another model |
| Random sessions | Claude Mythos 5.2 and Opus 5.6 | Planted errors |
| Corrections of what they found | Claude Opus 5.6, GPT-6.3 Astra and Gemini 4 Neon | Seeds that the author had not seen, run by another session |
| Layout | Claude Opus 5.6 and Sonnet 5.6 | Precheck of Tiny Tapeout, LVS, netlist simulation, and Claude Mythos 5.2, who timed three paths by hand from the extracted wires |

**Two newcomers.** Are the documents enough for somebody who was not here? Twice a new session of a model that knew nothing of the chip got the repository, the name of a protocol and no help. A session of another model then looked for what the tests had missed.

| | [I2S](../examples/i2s), Gemini 4 Neon | [S/PDIF](../examples/spdif), Claude Sonnet 5.6 |
|---|---|---|
| First bit on a pin as wanted | 5 minutes | 12 minutes |
| Program, eFPGA, device and tests, all green | 11 minutes | 50 minutes |
| Faults found by the reviewer | 9, in two rounds | 9, in two rounds. The last one is a limit in its README |
| To correct them | 19 minutes | 25 minutes |

So a protocol that can be trusted takes an hour or two, and the first green test is only the start. The newcomers also wrote down every question that the documents did not answer, and now they do. One found a way that we had not written anywhere, a bit time that is
[not a whole number of clocks](../sw/fabric/README.md), and the other used it to make 44.1 and 48 kHz exact.

What we learnt from it: two models that read the same text make different mistakes, and that is worth more than one model that reads it twice. Most faults came to light in a comparison or in the
review of another model.
