# No state is a trap

A state machine can be right from reset and still have a value with no way out, where a glitch leaves it for ever. Here the solver
starts each block with **any value in its flip-flops**, also the ones it can never reach, and proves that the normal way to stop
the block is enough to start clean.

```sh
python verif/recovery/recovery.py             # 10 s
python verif/recovery/recovery.py --broken    # 17 broken copies of src/, each one has to fail
```

| Block | What is done to it | What is proved |
|---|---|---|
| Host port | The select goes up for one clock, then a whole frame | It reads `ID` without an error, or writes 0 in `RUN`: the host can always stop the threads |
| Sequencer | A thread is halted, the other three do anything | It does nothing from that clock on. Four clocks later it starts again at its first word, with no old action left |
| Receiver | Off for two clocks | Its first word is complete: it ends in the bit in which it has to |
| Transmitter | Off for one clock | Two copies that started with different values are equal for ever |
| eFPGA | Off for one clock | Its flip-flops and its counter are 0, for any function |
| Latches of the configuration | Everything, from reset | The data keeps still while the gate is open and in the clock after it, for ever. Three proofs: the SPI separates its events, the requests keep their data if they come so, and the registers of a line unit do too |

"For ever" is an induction. The others cover the whole sequence of the table, clock by clock: 14 to 99 clocks.
Each proof also has to reach a good end, so that no assumption can make it true for nothing.

## Not proved

- Registers that belong to the program stay as they were when a thread stops: `r0` to `r7`, `z`, `n` and the deadline. So do `SUM` and `HERR`.
- A thread can wait for ever in `waitp` or `waite` without a limit, because the program says so. The host stops it.
- Synthesis. Yosys likes to give a state machine a one-hot code, and there the value with no bit set has no way out. So the two state
  machines of the host port keep their codes (`fsm_encoding = "none"`), and `verif/structure.py` fails if synthesis changes one.
  The netlist itself is in `verif/gates`.

Needs Yosys with `yosys-smtbmc`, and Z3.
