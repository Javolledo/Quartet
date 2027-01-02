# Is the proof of the time right?

`sw/quartet/timing.py` says that a program is never late. These checks try to show that it is wrong. About a minute each, with
at most three processes, and every line with a random choice prints its seed.

| Command (`.venv/bin/python -B` before it) | What it does |
|---|---|
| `-m pytest -p no:cacheprovider sw/tests/test_timing.py` | One small program for each rule, with the clocks counted by hand |
| `verif/timing/check.py --seed 1 --programs 300` | Random programs against the C++ model of the chip |
| `verif/timing/mutants.py` | 22 broken copies of `timing.py`: the two lines above have to notice each one |
| `verif/timing/examples.py [name]` | The table of the examples. With a name, also the full report |

**What `check.py` does with each program.** It looks for the shortest period P that is proved, and then:

- runs it on the model with random inputs and random neighbours: `late` and `lost` have to stay 0, and no deadline may have less
  time left than the analysis says. Once more with the states joined at once, which the analysis does only in long programs;
- looks for inputs that reach each bound, and runs them on the model, which has to give the same number. Where it finds none, the
  bound can be too careful: most of those are at most 3 clocks away;
- takes one clock from P. That has to be refused, and if the analysis gives an example, the model has to be late with it.

**The examples.** With the notes 84 of 204 deadlines are proved, without them 24. 84 more still need a note, 25 the tool cannot follow,
and 11 may be late on purpose. `examples.txt` has the notes, because their sources are not changed here. It says where each number
comes from. They are assumptions: nothing here checks that the host writes only those values.

**Not covered.** The model is the C++ one, not the RTL. The random programs use one thread, and no `swap`, `mov` or `ror4` on a
time. The length of a word in the line unit is what the note says: no check compares it with the eFPGA. The notes of the examples were
not run on the model.
