# Random sessions

The tests of `examples/` were written case by case, by people who knew the program. Here a seed writes the case. Each
protocol has three things in its folder:

| File | Content |
|---|---|
| `PLAN.md` | What the standard asks, one row for each requirement, written before the tests were read. Each row names the bins that show that it was exercised, and where it is checked |
| `protocol.py` | The sessions: the real driver of the example against the device model of `verif/devices`, with a scoreboard for both directions |
| `reasons.txt` | The bins that stay empty, and why |

```sh
.venv/bin/pip install -r verif/requirements.txt
QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/uart      # the seeds 7 to 26, on the model
CHIP=rtl QUARTET_RANDOM=7 .venv/bin/python -B verif/bench/run.py verif/random/uart
QUARTET_PLANT=ring QUARTET_RANDOM=100:40 .venv/bin/python -B verif/bench/run.py verif/random/uart
.venv/bin/python verif/random/report.py                                            # the coverage of all runs so far
```

- **One seed gives everything** of a session: settings, data, lengths, pauses, errors of the other side, the clock error
  of both ends, and the phase of the outside against the clock of the chip and the turns of its threads
  (`QUARTET_PHASE`, with a part of a clock too). A failure prints the seed, the last things that the session did and one
  command that repeats it.
- **Coverage** is built on [cocotb-coverage](https://github.com/mciepluc/cocotb-coverage). A bin counts only if its
  session passed. A value that fits no bin is an error. Each process writes its counts to `verif/random/runs/`, which is
  not in the repository, and `report.py` adds them up. It ends with 1 if a bin is empty and has no reason.
- **`QUARTET_PLANT=name`** runs the sessions with an error planted in the program, in the eFPGA or in the device model.
  The run is then good only if a session fails.
- **`QUARTET_BLIND=1`** is for CAN on the model. The session does not look into the memory of the chip, as on the RTL and on a board, so it
  has more references open. A session that fails only on the RTL can then fail on the model too, in less time: 1 minute and not 8 for seed 9003 of CAN. With
  less to see it is also wrong sometimes: 7 of the first 323 sessions failed, and all of them pass without it. So repeat a failure without it before you believe it.
- **The grid** in `grid/can` does not leave it to the seed. It makes each bit of a CAN frame wrong, one after the other, with each event of a
  list after it, and the judge is the reference of the sessions. 48,020 cases for each rate.
- **Open faults.** A fault that the sessions found has its smallest case in `<protocol>/faults/protocol.py`, a test
  that fails while the fault is there. Until it is corrected its name is in `OPEN_FAULTS` of the protocol, and the
  sessions stay away from it, so that they can look for the next one. `QUARTET_CLOSED=name` takes a name out for one
  run, to see the fault in a session again or to try its correction. `QUARTET_TRACE=1` prints all that a failed
  session did.
- Each line `seed ok` has a digest of every edge of every wire. The same seed gives the same digest alone or after other
  seeds. If it ever does not, repeat the whole run: the models of the devices count time in nanoseconds with fractions,
  and a rounding can depend on how late in the simulation a session starts.

## A session

`common.py` is loaded by its path, because the bench already has a module with that name.

```python
import importlib.util
from pathlib import Path
import cocotb
from bench import Chip

spec = importlib.util.spec_from_file_location("sessions", Path(__file__).resolve().parents[1] / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)

FRAME = sessions.Group("mine.frame", {
    "rate": {"slow": (1_000, 99_999), "fast": (100_000, 1_000_000)},       # ranges, with both ends
    "length": [1, 2, 3],                                                   # values
    "turn": sessions.TURN, "part": sessions.PART,
}, crosses=[("rate", "length"), ("rate", "turn")])


async def session(dut, s):
    rate = round(s.spread(1_000, 1_000_000))            # every choice comes from s
    length = s.choice((1, 2, 3))
    s.note(f"rate {rate}, length {length}")             # printed if the session fails
    async with Chip(dut, {"uio0": 0}, ppm=s.choice((-100, 0, 100))) as chip:
        chip.spawn(s.watch(chip))                       # the digest
        ...                                             # load, talk, compare
        chip.report.clean()
    s.cover(FRAME, rate=rate, length=length, turn=int(s.phase), part=s.phase % 1)


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "mine", session)
```

Also in `common.py`: `busy_neighbours(board, assemble, threads)` gives the other threads a program that uses the bus in
every instruction, `host_reads(chip, s)` reads data memory at moments of its own, and `s.turn(chip)` gives the turn of
the threads and the part of the clock of this moment, to count where an edge of the outside really fell.
