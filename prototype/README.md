# Feasibility models

Small models of each block, written to find out whether the [architecture](../docs/architecture.md) works and fits before
writing the chip. They do not follow the [coding rules](../docs/coding-rules.md), and none of this code goes to silicon.

```sh
./run.sh                      # every check, about twenty seconds. Needs yosys, iverilog and python3
LIB=<folder> ./run.sh         # the same, plus area and delay. tools/synth.sh says which files the folder needs
```

`run.sh` ends with an error if any check fails, or if any of the corrupted configurations passes.

| Folder | Content |
|---|---|
| `rtl/` | Sequencer, line unit, eFPGA (`fabric.v`), CRC, host port and pin matrix |
| `programs/` | Programs for the threads, in assembly |
| `fabric/` | Programs for the eFPGA, in Verilog |
| `tools/` | `asm.py`: assembler. `fabtool.py`: from Verilog to the 35 configuration words. `synth.sh`: area and delay |
| `tb/` | Testbenches |
| `formal/` | Proof that threads 1 to 3 cannot affect thread 0 |
