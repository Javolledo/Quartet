# Old-flag check

`sw/quartet/flags.py` reports where a restarted thread can mistake an old event flag for a new one.
This folder checks that claim against the C++ reference model (`verif/model/`).

**Property.** If `quartet.flags` reports no findings and no `unknown_jumps` for a program, then starting with any
subset of `LU.RXF`, `LU.EV0`, `LU.EV1`, `LUX.RXF`, `LUX.EV0`, `LUX.EV1`, `MAIL0` and `MAIL1` raised must behave
identically, clock by clock, to starting with none raised (same registers, memory, inputs and later events).
Observed state is `pc`, registers, `z` and `n`, driven pins, pending actions, `deadline`/`stale`, data stores,
line-unit writes, `hev`, thread `err` and other threads' mailbox flags. A `teste` may temporarily differ in `z`,
`n`, or (with `get`) `r7` until overwritten, as long as nothing reads the differing value.

**How to run** (with `PYTHONPATH=sw`):

```sh
python -B verif/flags/check.py --seed 1 --programs 2000 --jobs 3
python -B verif/flags/mutants.py --programs 2000 --seed 1 --jobs 3
```

**Numbers** (`--seed 1 --programs 2000 --jobs 3`, 1.9 s):

- 2,000 programs: 1,170 clean (58.5%), 816 reported (40.8%), 14 with `unknown_jumps` (0.7%).
- Reported programs with a real difference on the model: 555 / 816 (68.0%); the rest are possible false alarms.
- Clean programs with a real difference: 7 known faults (seeds 47, 235, 1269, 1573, 1615, 1911, 1967), all caused
  by direct `ld rX, SYS.FLAGS` or indirect `li rY, 1536; ld rX, [rY+4]` reads, which `flags.py` does not track.
  0 unknown faults.
- `mutants.py` (20 single-line mutants, 13.9 s): 20 / 20 caught. `check.py` catches 17 / 20 and catches
  `djnz skips loop back target` alone (missed by `sw/tests/test_flags.py`).
  The 3 not caught by `check.py` are `ld does not clear RXF` (extra false alarms only),
  `jal does not record return address` (turns `ret` into `unknown_jumps`), and `join ignores new old flags`.

**Not covered:**

- RTL vs the C++ reference model.
- `TXE`, multi-cluster `signalx`, non-default group permissions, and host writes other than `SYS.MAIL`.
- Programs with `unknown_jumps` and executions longer than 250 clocks.
- Indirect `[rN]` reads of `RXD` and direct/indirect reads of `SYS.FLAGS` are not tracked by `flags.py`; the latter
  is left unfixed and listed in `KNOWN_FAULTS` in `verif/flags/check.py`.
