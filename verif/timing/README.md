# Is the proof of the time right?

`sw/quartet/timing.py` says that a program is never late. These checks try to show that it is wrong. About a minute each, with
at most three processes, and every line with a random choice prints its seed.

| Command (`.venv/bin/python -B` before it) | What it does |
|---|---|
| `-m pytest -p no:cacheprovider sw/tests/test_timing.py` | One small program for each rule, with the clocks counted by hand |
| `verif/timing/check.py --seed 1 --programs 300` | Random programs against the C++ model of the chip |
| `verif/timing/mutants.py` | 31 broken copies of `timing.py`: the two lines above have to notice each one |
| `verif/timing/examples.py [name]` | The table of the examples. With a name, also the full report |
| `verif/timing/ranges.py [name]` | Do the drivers write only what the notes of the examples say? |

**What `check.py` does with each program.** It looks for the shortest period P that is proved, and then:

- runs it on the model with random inputs and random neighbours: `late` and `lost` have to stay 0, and no deadline may have less
  time left than the analysis says. Once more with the states joined at once, which the analysis does only in long programs;
- looks for inputs that reach each bound, and runs them on the model, which has to give the same number. Where it finds none, the
  bound can be too careful: most of those are at most 3 clocks away;
- takes one clock from P. That has to be refused, and if the analysis gives an example, the model has to be late with it.

**The examples.** With the notes 167 of 197 deadlines are proved, without them 24. The other 30 may be late on purpose: the line over
each note says why. `examples.txt` has the notes, because their sources are not changed here. It says where each number comes from.

**What `ranges.py` does.** The notes are assumptions, so it compares them with the drivers. Each driver builds its board with extreme and
random settings and clocks of the chip, from 1 to 60 MHz, and its class gives orders to a chip that is only a memory. At the start and at each order, the words that the thread is going to
read have to be inside the notes, all together in one of their cases, and the program has to be the one that was analysed.
Settings that the driver refuses do not count, but it may not refuse the normal ones. One driver still
takes a clock that is too slow, the receiver of PJDL under 6 MHz, and is not tried there. Then it moves each note past a value that it has seen: it has to notice every one.

**Not covered.** The model is the C++ one, not the RTL. The random programs use one thread, and no `swap`, `mov` or `ror4` on a
time. The length of a word in the line unit is what the note says: no check compares it with the eFPGA. The notes of the examples were
not run on the model. `ranges.py` does not look at what one thread writes for another, nor
at the times that come from the eFPGA: it lists those notes at its end.
