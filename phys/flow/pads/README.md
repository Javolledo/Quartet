# Delay from a pad to the tile and back

For the shuttle `ttihp27a` (IHP SG13CMOS5L). The result is in [docs/layout.md](../../../docs/layout.md#outside-the-tile). Nothing of it is measured on silicon.

```sh
phys/flow/pads/fetch.sh /tmp/pads          # 150 MB, into a new folder. Needs curl, unzip and a logged-in gh
docker run --rm --network none -v /tmp/pads:/data -v "$PWD/phys/flow/pads:/pads:ro" -w /tmp \
    --entrypoint bash hpretl/iic-osic-tools:2026.12 -lc 'python3 -I /pads/pads.py /data'
```

Without Docker: `python3 -I phys/flow/pads/pads.py /tmp/pads` with `sta` (OpenSTA) and `klayout` on the `PATH`. It takes less than a minute.
`--pins` adds a line for each pin: what counts between a clock and its data is the difference, and that is much less than the ranges.

**The files**, all public, none of them in this repository:

| From | Version | What |
|---|---|---|
| [IHP-Open-PDK](https://github.com/IHP-GmbH/IHP-Open-PDK) | `e73adb40` | Liberty of the pads and of the standard cells, LEF of the pads |
| [tinytapeout-ihp-27a](https://github.com/TinyTapeout/tinytapeout-ihp-27a), the build of 1 January 2027 | `665f008`, [run](https://github.com/TinyTapeout/tinytapeout-ihp-27a/actions/runs/53159469382) | netlists, parasitics and LEF of the controller and the multiplexer ([tt-multiplexer](https://github.com/TinyTapeout/tt-multiplexer/tree/ihp-sg13cmos5l) `3e49649`), layout of the whole chip |

GitHub drops the two build files on 1 April 2027. A later build of the shuttle has them too: change the two numbers in `fetch.sh`, and expect other wire lengths.

**What is guessed:**

- The wires that Tiny Tapeout draws at the top level: 0.175 fF and 0.8 ohm per µm (`--ff-um`, `--ohm-um`). Only their lengths are read from the layout, by `wires.py`.
- The edge at an input pin (1.2 ns) and the load of the gates on the spine.
- The wires load the pads more than their Liberty tables reach, so the tables are extrapolated.

The delay of our own flip-flops is not in the result: 1.7 to 2.5 ns in the slow corner ([verif/gates](../../../verif/gates)).
