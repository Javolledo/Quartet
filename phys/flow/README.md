# RTL to GDS, locally

Tiny Tapeout 8x4 tile on IHP SG13CMOS5L with SRAM macros. No Docker and no root.

## Run

```bash
phys/flow/setup.sh                                  # once: 12 GB in phys/tools
phys/flow/harden.sh phys/flow/trial2 my-run         # flow, precheck, summary: phys/runs/my-run
python3 phys/flow/summary.py phys/runs/my-run       # also while it runs
```

Host: Linux x86_64 with systemd, bubblewrap, curl, git, tar, xz. `CPUS=0-6 MEM=5G` limits a run,
`PREPARE=1` only assembles it, `PRECHECK=0` skips the precheck.

## Versions

| | |
|---|---|
| tt-gds-action | `ttihp27a` = `cb8b4224` |
| tt-support-tools | `c32fff6a` |
| LibreLane | 3.1.0, image `sha256:e2b603ee…` (OpenROAD 26.4.post5, Yosys 0.72, Magic 8.3.706, KLayout 0.30.14, Netgen 1.5.336) |
| IHP-Open-PDK | `e73adb40` |
| Precheck | KLayout 0.30.8, Magic 8.3.568, from Nix 2.31.2 |
| Python | 3.11.18 |

Complete hashes: `setup.sh`.

## Files

- `trial1/`: one cluster, two SRAMs, `CFG_FF`. `trial2/`: two clusters, four SRAMs, latches.
- `files.txt`: what `harden.sh` adds to the run, from `common/` and `prototype/`.
- `common/librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `pdn_cfg.tcl`: from ttihp-cmos5l-sram-example `15ac9bc`, unchanged.
- `common/librelane_plugin_sram_ir.py`, `odb_sram_obs.py`: IR drop check with the SRAM obstruction cut to
  the metal its GDS has. With the LEF alone OpenROAD reports a false short (PSM-0069) and stops.

## Moving the memories

`MACROS` in `config.json`; the lower left corner is in µm.

- x = 3.36 + n × 11.24, or the power columns miss the stripes.
- Leave 32.96 µm between neighbours. With 21.72 µm the example shorts VPWR to VGND.
- `FS` puts the signal pins on the top edge.
- New instance names also go in `PDN_MACRO_CONNECTIONS`, as regular expressions.

## State

`trial1` passes setup, hold, DRC, LVS, antenna and precheck; 7 SRAM inputs exceed the slew limit of the
library in the slow corner (0.80 ns against 0.595). The table of `summary.py` counts slews against 0.6 ns for all nets.
`trial2` is not proven yet.

## Waived or not run

- Magic DRC and KLayout XOR are off. The precheck runs the KLayout DRC, without the antenna deck.
- Illegal overlaps are waived: stripes over that same LEF obstruction. Check that `summary.py` lists no other kind.
- Yosys driver conflicts before optimisation are waived: loop variables shared by several `always`.
- LVS sees the SRAMs as black boxes.
- STA does not time the configuration latches: their gates have no clock.
