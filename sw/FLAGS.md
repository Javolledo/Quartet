# Old flags

```sh
python -m quartet.flags program.s        # options: -D NAME=value, --pin NAME=PIN
```

Exit code 0: nothing open. Exit code 1: open findings or invalid acceptances. From Python: `quartet.flags.analyse`,
`analyse_file` or `analyse_words`.

## What it finds

An event flag stays raised across thread restarts until cleared. If a thread is stopped and started again, the first
`waite`, `teste`, or `SYS.FLAGS` read can mistake a left-over flag for a new event.

The tool analyses the assembled words for `LU.RXF`, `LU.EV0`, `LU.EV1`, `LUX.RXF`, `LUX.EV0`, `LUX.EV1`, `MAIL0` and
`MAIL1` (`TXE` is excluded because it is normally raised at start):

- At the first instruction every tracked flag is *old*.
- `waite` and `teste` clear every flag in their mask; reading `LU.RXD` or `LUX.RXD` clears `RXF` of that unit.
- At a join of paths, a flag is old if it is old on any path.
- Any `waite` with an old flag in its mask is reported, even if its result is unused. A `teste` is reported only if
  `z`, `n`, or (with `get`) `r7` can be read before being overwritten; an unused `teste` drops old flags cleanly.
- A read of `SYS.FLAGS` (`0x604`, direct or via a register with a known base) exposes all tracked flags without
  clearing any; it is reported if the destination register is read before being overwritten.

Each finding gives file and line, flags, shortest path as line numbers, and a suggested `teste`.

## Accepting a finding

Add a comment with a reason on that line (`|` or spaces between multiple flags):

```asm
sleep:  waite LU.EV0 ;! old LU.EV0: the host clears it before the start
```

An acceptance without a reason, or one that no longer applies, is an error.

## What it cannot see

This tool knows nothing about the protocol, the host, or other threads. It cannot tell whether the host cleared `FLAGS`
before starting the thread, whether an early wake-up is harmless, or whether a mailbox signal was meant to wait for the
thread to start.

It resolves `call`/`ret`, constant `jr` targets, and constant bases of indirect `ld d, [rS+n]`. Unknown `jr` targets
follow every place after a `call` and add a note. Indirect `ld` with a `SYS`-space base and unknown offset adds a note;
data-page pointers (`own` or addresses loaded from data memory) are not flagged. Indirect `[rN]` reads of `RXD` are not
tracked.

The scan of all example programs is in [`verif/flags/examples.txt`](../verif/flags/examples.txt).
