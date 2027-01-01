# A protocol cannot disturb its neighbours

Whatever the other groups do, the threads, line units, memory blocks and pins of group g are the same in every clock.

Two copies of `tt_um_javolledo_quartet` share clock, reset and protocol pins. The group, its cluster and the configuration are symbolic, and everything of the others
is free in each copy. `isolation.py` gives every flip-flop an owner and stops if one has none. If all of g is equal in one clock, SAT shows that it is
equal in the next. It is equal after reset. A chip loaded by its host and then copied is equal to itself, so any finished load is a valid start.

## Assumptions

Without any one of them the proof fails.

| Assumption | Sentence of the specification |
|---|---|
| `ld` of g reads no block, unit or readable system register of others | "reads nothing of the others" |
| `in`, `waitp` and `PSEL` of g use no line of others | "nor lines of their units" |
| The mailboxes of g are closed | "while its mailboxes are closed" |
| The words that g fetches are equal | "words [...] that group g does not fetch" |
| Its blocks return equal words (its writes are proved equal) | "differ only in" |
| The host is idle, **or** touches only the others | "the host does nothing" |

Not in the text: `GROUP`, `MEMGRP` and the pin words of g are equal and constant.
Stronger than the text: the host may reload the others meanwhile.

## Run

```
./run.sh             # 2 min: 1 and 2 clusters, latches and flip-flops
./run.sh --quick     # 35 s: 1 cluster, latches
./run.sh --broken    # 2 min: 22 broken copies
```

Needs Yosys, Icarus and Python. Installs CaDiCaL in `build/`. Three processes.

`witness.sv` is a run from reset, loaded through the host pins: the assumptions hold for 399 clocks while g executes `st`, `waite` and timed actions and
sends, and the others attack it.

## Broken copies

`broken.py` removes permission checks, disturbs the turns and shares registers. All 22 are caught.

## Not proved

- The netlist, timing, or a leak through the supply.
- The memory macro and the latch: `cells.sv` models them.
- That g is *correct*, only that it is the same.
- Accesses of the host to g: others can delay them.
