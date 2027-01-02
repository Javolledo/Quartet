# Old-flag check

`sw/quartet/flags.py` reports where a restarted thread can mistake an old event flag for a new one.
This folder checks that claim against the C++ reference model (`verif/model/`).

**Property.** If `quartet.flags` reports no findings, no `unknown_jumps` and no `unknown_loads` for a program, then
starting with any subset of `LU.RXF`, `LU.EV0`, `LU.EV1`, `LUX.RXF`, `LUX.EV0`, `LUX.EV1`, `MAIL0` and `MAIL1` raised
must behave identically, clock by clock, to starting with none raised (same registers, memory, inputs and later events).
Observed state is `pc`, registers, `z` and `n`, driven pins, pending actions, `deadline`/`stale`, data stores,
line-unit writes, `hev`, thread `err` and other threads' mailbox flags. A `teste` may temporarily differ in `z`, `n`,
or (with `get`) `r7`, and a `SYS.FLAGS` load may temporarily differ in its destination register, until overwritten, as
long as nothing reads the differing value.

**How to run** (with `PYTHONPATH=sw`):

```sh
python -B verif/flags/check.py --seed 1 --programs 2000 --jobs 4
python -B verif/flags/check.py --seed 2001 --programs 10000 --jobs 4
python -B verif/flags/mutants.py --programs 2000 --seed 1 --jobs 4
python -B verif/flags/examples.py > verif/flags/examples.txt
```

The last one runs the tool on every program of the examples and fails if one has a finding that nobody has judged. [`examples.txt`](examples.txt) is its output, with the reason of each finding that was accepted.

**Numbers:**

- Seeds 1..2000: 2,000 programs, 1,169 clean (58.5%), 817 reported (40.9%), 14 with `unknown_jumps` (0.7%).
  Reported with a real difference on the model: 550 / 817 (67.3%). Clean with a real difference: **0 faults**.
- Seeds 2001..12000: 10,000 programs, 5,831 clean (58.3%), 4,111 reported (41.1%), 58 with `unknown_jumps` (0.6%).
  Reported with a real difference on the model: 2,784 / 4,111 (67.7%). Clean with a real difference: **0 faults**.
- `mutants.py` (21 single-line mutants): 21 / 21 caught (`test_flags.py` catches 21 / 21; `check.py` catches 18 / 21,
  including `SYS.FLAGS read ignored`). The 3 not caught by `check.py` are `ld does not clear RXF` (extra false alarms
  only), `jal does not record return address` (turns `ret` into `unknown_jumps`), and `join ignores new old flags`.

**Not covered:**

- RTL vs the C++ reference model.
- `TXE`, multi-cluster `signalx`, non-default group permissions, and host writes other than `SYS.MAIL`.
- Programs with `unknown_jumps` or `unknown_loads`, and executions longer than 250 clocks.
- Indirect `[rN]` reads of `RXD` and indirect `SYS.FLAGS` bases loaded from data memory without `SYS`-page arithmetic.
