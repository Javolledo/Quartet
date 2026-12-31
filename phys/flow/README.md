# RTL to GDS, locally

Tiny Tapeout 8x4 tile on IHP SG13CMOS5L with SRAM macros. No Docker and no root.

## Run

```bash
phys/flow/setup.sh                                  # once: 12 GB in phys/tools
phys/flow/harden.sh . my-run                        # the chip: flow, precheck, summary in phys/runs/my-run
OVERLAY=phys/flow/one_cluster phys/flow/harden.sh . one   # the chip with one cluster
phys/flow/harden.sh phys/flow/trial2 other-run      # a trial load
python3 phys/flow/summary.py phys/runs/my-run       # also while it runs
phys/flow/latch_check.sh phys/runs/my-run           # configuration latches, which STA does not time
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

- In the root, where the official action looks for them: `info.yaml`, `src/config.json`, `src/*.sdc` (a slew
  limit for placement and routing; library limits for sign-off) and the plugins.
- `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `src/pdn_cfg.tcl`: from ttihp-cmos5l-sram-example `15ac9bc`, unchanged.
- `librelane_plugin_sram_ir.py`, `odb_sram_obs.py`: IR drop check with the SRAM obstruction cut to
  the metal its GDS has. With the LEF alone OpenROAD reports a false short (PSM-0069) and stops.
- `trial1/`, `trial2/`: test loads of one and two clusters. `files.txt`: what `harden.sh` adds to them.

## Moving the memories

`MACROS` in `src/config.json`; the lower left corner is in µm.

- x = 3.36 + n × 11.24, or the power columns miss the stripes.
- Leave 32.96 µm between neighbours. With 21.72 µm the example shorts VPWR to VGND.
- `FS` puts the signal pins on the top edge.
- New instance names also go in `PDN_MACRO_CONNECTIONS`, as regular expressions.

## State

`trial1` passed everything with the settings of commit `f896e24`, except 7 SRAM inputs over the slew limit.
The settings here, and two clusters, are not proven yet.

## Waived or not run

- Magic DRC and KLayout XOR are off. The precheck runs the KLayout DRC, without the antenna deck.
- Illegal overlaps are waived: stripes over that same LEF obstruction. Check that `summary.py` lists no other kind.
- Only in the trials: Yosys driver conflicts, from loop variables shared by several `always`.
- LVS sees the SRAMs as black boxes.
