# How the chip was verified

Three rules guided all of it:

1. **Nobody checks their own work.** The specification, the RTL, the model, the devices and the programs were written by different authors, most of them AI models of three companies (section 7).
   Each one worked from the [specification](spec.md), without looking at what the others wrote.
2. **Every check has to be able to fail.** Next to each check there is an error planted on purpose that it has to catch. A check that never failed proves nothing.
3. **What was not checked is written down** (section 6).

## 1. The layers

| Layer | The question it answers | Judge | Command |
|---|---|---|---|
| Attack on the text | Can the specification itself be wrong? | Three AI models that try to break it, before any RTL | Section 2 |
| Lint | Is the RTL plain and without surprises? | Verilator, Icarus and Yosys, no warning allowed | `verif/lint.sh` |
| Lockstep | Does the RTL do what the specification says, in every clock? | A second implementation in C++ | `verif/lockstep/run.sh` |
| eFPGA proof | Do these 39 words do the same as this Verilog? | SAT, for every input | `python -m quartet.fabric x.v --prove --spoil` |
| Protocols | Does a real device understand the chip? | Device models written from the standards | `verif/bench/run.py examples/spi` |
| Third party | Do other people read the same on the wires? | The decoders of sigrok | `verif/sigrok/judge.py --all --bad` |
| Gates | Did synthesis and layout keep all this? | The same tests on the netlist | `verif/gates/`, `CHIP=gates` |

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

The specification says what the chip does in each clock. Two authors who never saw the code of each other turned it into RTL and into a [C++ model](../verif/model). Then both run side by side, with random
programs, random configuration, random eFPGA functions, traffic of the host and noise on the pins, and their whole state is compared in every clock.

When they differ, one of the two is wrong or the text can be read in two ways. All three things happened:

| Found | Where was the fault | What it was |
|---|---|---|
| `addi r0, -1` gave 255 | RTL | The constant entered the adder without its sign |
| A thread that read its own program counter saw the next one | Model | The counter moved before the access |
| The second of two writes of the host was served two clocks later than the model expected | The text | It did not say when the next request may start. Now it does |

One minute on a laptop compares 160 million clocks. The random programs reach every branch of the RTL (318 of 318), 200 of 203 lines and 1,451 of 1,451 functional cases (each instruction with each result of its
flags, each pair of actions on the same pin in the same clock, and so on).

**Is it able to see an error?** A script makes 251 copies of the RTL with one change each: an inverted condition, an exchanged operand, a missing term. The comparison catches 249. The other two are known: one only
makes a memory read more often than needed, and the other one is a gap in the test, a late read of the host with the bus busy.

## 4. A proof for each function of the eFPGA

The user of an FPGA trusts its compiler. Here nobody has to. After mapping and placing the Verilog of a function, `--prove` takes the RTL of the eFPGA, writes the 39 words into its configuration, and proves by
induction that its 13 outputs are equal to those of the Verilog in every clock after reset, for any input. The proof takes seconds. `--spoil` then inverts one bit of the configuration and requires that the proof fails.

The 52 functions of [the study](../prototype/fabric_study) pass, and so does every function of `examples/`.

## 5. Protocols against devices that somebody else wrote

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

**A third party.** We wrote both ends of these wires. So the decoders of [sigrok](https://sigrok.org), written by other people for real logic analysers, read the same wires and have to find the same bytes.

## 6. What is not checked

- No silicon and no FPGA board: everything here is simulation and proof.
- The devices are models. Real parts have habits that no data sheet mentions.
- The free simulators ignore the timing checks of the cells. A netlist that passes in Icarus can still have a setup violation of 0.8 ns: we tried.
- Static timing analysis covers the inside of the chip. The multiplexer and the pads of Tiny Tapeout add a delay that nobody has measured yet in this process.

## 7. Who did what

The project was made by one engineer and several AI models in parallel. The engineer chose the goal and the direction, asked for the rules above and took the decisions. The models wrote the code, the tests and most of the text.
So that no model confirms its own mistakes, the work crosses from one to another:

| Part | Written by | Checked by |
|---|---|---|
| Specification | Claude Opus 5.6 | Reviews by GPT-6.3 Astra, Gemini 4 Neon and Claude Mythos 5.2, and the two implementations |
| RTL: sequencer and eFPGA | Claude Opus 5.6 | Lockstep, proof |
| RTL: bus, registers, flags | Claude Sonnet 5.6 | Lockstep |
| RTL: line unit, pins, host port | Gemini 4 Neon | Lockstep |
| Model in C++, lockstep, test bench | GPT-6.3 Astra | The RTL, planted errors |
| Devices: UART, LIN, I2C, 1-Wire, PS/2 | Gemini 4 Neon | Claude Opus 5.6 |
| Devices: SPI, JTAG, SWD, CAN, USB, 10BASE-T | GPT-6.3 Astra | Gemini 4 Neon. USB and 10BASE-T only in part |
| Compiler of the eFPGA | Claude Opus 5.6, GPT-6.3 Astra | A proof for each result |
| Programs of `examples/` | An author who did not write the device | sigrok, and the review of another model |
| Layout | Claude Opus 5.6 and Sonnet 5.6 | Precheck of Tiny Tapeout, LVS, netlist simulation |

What we learnt from it: two models that read the same text make different mistakes, and that is worth more than one model that reads it twice. Most faults came to light in a comparison or in the
review of another model.
