# RTL to GDS, locally

Tiny Tapeout 8x4 tile on IHP SG13CMOS5L with SRAM macros. No Docker, no root.

## Run

```bash
phys/flow/setup.sh                                  # once: 12 GB
phys/flow/harden.sh . my-run                        # the chip: flow, precheck, summary in phys/runs/my-run
OVERLAY=phys/flow/one_cluster phys/flow/harden.sh . one   # the chip with one cluster
phys/flow/harden.sh phys/flow/trial2 other-run      # a trial load
python3 phys/flow/summary.py phys/runs/my-run       # also earlier
phys/flow/latch_check.sh phys/runs/my-run           # the latches
phys/flow/gate_files.sh phys/runs/my-run            # netlists and SDF; PUBLISH=1 sends them to branch layout
```

Host: Linux x86_64, systemd, bubblewrap, curl, git, xz. `CPUS=0-6 MEM=5G` limits a run,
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

- In the root, for the official action: `info.yaml`, `src/config.json`, `src/*.sdc` and the plugins.
- `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `src/pdn_cfg.tcl`: from ttihp-cmos5l-sram-example `15ac9bc`, unchanged.
- `librelane_plugin_sram_ir.py`, `odb_sram_obs.py`: IR drop check with the SRAM obstruction cut to
  the metal its GDS has. With the LEF alone OpenROAD stops (PSM-0069).
- `librelane_plugin_sram_buf.py`, `odb_sram_buf.py`: buffers at the memory inputs.
- `trial1/`, `trial2/`: test loads of one and two clusters.

## Moving the memories

`MACROS` in `src/config.json`; the lower left corner is in µm.

- x = 3.36 + n × 11.24, or the power columns miss the stripes.
- Leave 32.96 µm between neighbours. With 21.72 µm the example shorts VPWR to VGND.
- `FS` puts the signal pins on the top edge.
- New instances also go in `PDN_MACRO_CONNECTIONS`, as regular expressions.

## State

Slow corner setup, routed, 60 MHz: one cluster +2.27 ns; two clusters +0.98 ns. What decides, in
`src/config.json`: `LAYERS_RC`, `GRT_ADJUSTMENT`, `PL_TIMING_DRIVEN`, the buffers at the memory
inputs, and no cells or signals between or over the memories.

## Waived or not run

- Magic DRC and KLayout XOR are off. The precheck runs the KLayout DRC, without the antenna deck.
- Illegal overlaps are waived: stripes over that LEF obstruction. `summary.py` must list no other kind.
- Only in the trials: Yosys driver conflicts, from shared loop variables.
- LVS sees the SRAMs as black boxes; `stripes.py` checks the stripes over them.
- `wires.sh`: wires ±15 %, for information.
