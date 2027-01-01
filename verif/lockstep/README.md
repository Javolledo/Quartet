# Lockstep

From the repository root, run one minute after the first build.

```sh
verif/lockstep/run.sh 1
```

The test drives SPI and input pins. It compares the RTL and C++ model every clock. It checks pins, IRQ, thread and line state, memory writes and final memory. A separate SPI monitor checks requests, grants, reply readiness, MISO, SUM and HERR.

Repeat a seed with the same executable. Use real1 for one cluster, fast2 for two or alt2 for replacement logic. The real fabric uses random words and functions from the software compiler.

```sh
cd verif/lockstep
build/fast2/Vcore 1000002
build/mut2/Vcore 1000002 1 238
```

The second command should fail. Set REDUCE=exact to find the shortest failing program subsequence. Set REPLAY=build/reduced.txt to repeat it.

A mutation run checks a clean control, then activates one RTL edit at a time in a copy. See build/changes.tsv and build/mutations.tsv. Extra unused SRAM reads can escape detection.
It takes up to 15 places of each file. SITES=999 before run.sh, or before mutate.py, takes them all.
CAMPAIGN_FROM=217 CAMPAIGN=432 build/mut2/Vcore runs a part.

The test deliberately abandons undefined_CFG seeds when the fabric is enabled during configuration. That happened in 2,041 of the 439,875 seeds of the longest run. Simulation cannot check physical timing or prove every input.
