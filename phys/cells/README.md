# Hand-drawn cells for the eFPGA block, IHP SG13CMOS5L

**Verdict: no go at three times.** With the two cells drawn here the block is 1.92 times smaller than the
latch version in cell area, and 1.5 to 1.6 times smaller once placed and routed. Three times is out of reach
with cells that live in standard-cell rows: the configuration bits and the multiplexers alone (13,572 um2) are
larger than the whole budget (10,857 um2) before a single wire is drawn.

What does work, and is cheap: **the configuration bit alone**. Replacing only the latch by `qf_cfgbit` and
leaving everything else to the library and to the unmodified flow gives a block 1.32 times smaller (die) at
80 % utilisation, routed clean, DRC clean with the three decks, LVS clean at transistor level.
The hand-drawn multiplexer is not worth its risk: it saves area on paper and gives most of it back in routing.

Main risk of using any of this: the Tiny Tapeout precheck runs no LVS and a DRC deck that misses real
violations (shown below), and the cells have no silicon behind them, only the models of the PDK.

## Results

### The two cells

| | `qf_cfgbit` | `qf_mux16` |
|---|---|---|
| Function | static configuration bit, written through a word line, no clock, no reset | 16:1 multiplexer, transmission gates, binary selects, unbuffered output |
| Transistors | 6 | 70 |
| Size | 2.40 x 3.78 = **9.07 um2** | 28.32 x 3.78 = **107.05 um2** |
| Library equivalent | `dlhrq_1` 27.22 um2 (x3.00), `dlhq_1` (x3.40) | 5 x `mux4_1` 190.51 um2 (x1.78; x1.67 counting the `buf_1` that restores its output) |
| DRC, precheck deck with the precheck options | 0 | 0 |
| DRC, same deck at the PDK commit the precheck installs | 0 | 0 |
| DRC, "maximal" deck | 0 | 0 |
| LVS, KLayout deck, transistor level | pass | pass |
| Abutment with library cells, two rows, both orientations | DRC 0 / 0 / 0 (both cells in the same test) | |
| Parasitic extraction (Magic, capacitance only) | 21 capacitors | 411 capacitors |
| Layers | up to Metal1 | up to Metal3 (6 of the 8 Metal3 tracks over the cell) |

### Configuration bit, simulated (ngspice, PSP models of the PDK)

| Check | Condition | Result |
|---|---|---|
| Write 1 / write 0, extracted | 1.08 V, ss, -40 C (worst) | 0.40 / 0.27 ns |
| | 1.08 V, ss, 125 C | 0.38 / 0.26 ns |
| Write, all ten corner and temperature points | 1.08 V | all write both values |
| Write margin without mismatch | 1.08 V, worst corner | 0.225 V (write 1, fs -40), 0.281 V (write 0, ss -40) |
| Write margin with mismatch, 400 cells | same | write 1: mean 0.224, sigma 0.009, worst 0.197, mean - 6 sigma 0.169 V; write 0: 0.280 / 0.016 / 0.234 / 0.182 V |
| Hold noise margin without mismatch | 1.08 V, worst corner | 0.478 V (storing 0), 0.258 V (storing 1, ff 125) |
| Hold noise margin with mismatch, 400 cells | 1.08 V, ff, 125 C, storing 1 (the weak side) | mean 0.260, sigma 0.008, worst 0.232, mean - 6 sigma 0.210 V |
| | 1.32 V, ff, 125 C | storing 0: 0.573 / 0.009, mean - 6 sigma 0.517 V; storing 1: 0.302 / 0.009, 0.250 V |
| Hold with leakage, word line closed, bit line at the opposite value | 1.32 V, ff, 125 C | nodes within 1 mV of the rails; supply 3.4 nA (0) and 46.5 nA (1); bit line 15.7 nA |
| Disturb by the bit line toggling rail to rail, 50 ps edges | four points, extracted | storage node moves at most 44 mV, state kept |
| Power-up, supply ramps of 1 us and 1 ms, with mismatch | tt 27, ss -40, ff 125 | every cell ends at a rail, supply current equals leakage (0.01 to 4 nA per cell) |

### Multiplexer, simulated

| Check | Condition | `qf_mux16` extracted | 5 x `mux4_1` |
|---|---|---|---|
| Data delay, input pin to the output of the restoring `buf_1`, rise / fall | 1.08 V, ss, 125 C, slowest input | 852 / 834 ps | 643 / 720 ps |
| | 1.08 V, ss, -40 C | 946 / 902 ps | 645 / 743 ps |
| | 1.20 V, tt, 27 C | 518 / 486 ps | 392 / 450 ps |
| Select delay, first-level select (the LUT read path) | 1.08 V, ss, 125 C | 975 / 955 ps | 696 / 735 ps |
| Select delay, last-level select | same | 444 / 408 ps | 284 / 303 ps |
| Slew at the unbuffered output | same | about 1.0 ns | 0.11 ns |
| Static: output level against the rail | all points | at most 0.31 mV | |
| Static: current of the buffer behind it | 1.32 V, ff, 125 C | 20.6 nA (leakage; no degraded level) | |
| Kickback into a bit that drives the first-level select, 16 inputs switching together | 1.32 V, ff, 125 C, `buf_4` drivers (worst) | storage node moves 146 mV, the bit output 446 mV, state kept in all 16 cases | no path |
| LUT read: 16 extracted bits into the extracted multiplexer, 16 addresses, 3 tables, 4 points | | 0 wrong outputs, 0 bits lost | |

NMOS-only pass gates were tried first and dropped: four in series reach 0.515 V at 1.08 V, ss, -40 C, the
inverter behind them does not switch even with a keeper, and without keeper it burns 5 uA at 125 C.

### Block: 16 logic elements, 552 bits, 64 + 16 multiplexers of 16 inputs

Cell area, no placement and no wires (the measure of `prototype/tools/synth.sh`):

| Version | Block um2 | Per logic element um2 | Against latches | Against flip-flops |
|---|---|---|---|---|
| Prototype, flip-flops (given) | 54,265 | 3,392 | | 1.00 |
| Prototype, latches (given) | 32,570 | 2,036 | 1.00 | 1.67 |
| `fabric_qf`: hand-drawn bits and multiplexers | 16,981 | 1,061 | **1.92** | 3.20 |
| Needed for three times | 10,857 | 679 | 3.00 | |

Placed and routed with LibreLane, same script and settings for the three versions, routing on Metal2 to Metal4
as Tiny Tapeout does (Metal1 is used inside the cells only):

| Version | Core utilisation | Die um2 | Core um2 | Cells without fill um2 | Router | DRC precheck / pinned / maximal | LVS transistor level |
|---|---|---|---|---|---|---|---|
| `ref`: library only, latches | 70 % | 67,312 | 56,811 | 43,346 | clean | 0 / n.r. / 0 | pass |
| | 80 % | 59,546 | 49,778 | 43,317 | clean | 0 / n.r. / 0 | pass |
| `hyb`: library, latch replaced by `qf_cfgbit` | 70 % | 50,835 | 41,739 | 32,607 | clean | 0 / 0 / 0 | pass |
| | 80 % | 45,041 | 36,197 | 32,612 | clean | 0 / 0 / 0 | pass |
| `qf`: bits and multiplexers hand-drawn | 55 % | 38,560 | 30,547 | 20,597 | 1 violation left | 0 / 0 / 0 | pass |
| | 62 % | 34,648 | 26,839 | 20,626 | 200 violations left | 131 / 131 / 0 | **fail** |
| | 70 % | 31,110 | 24,103 | 20,666 | 1,031 violations left | 676 / 676 / 0 | **fail** |

n.r. = not run: the GDS of `ref` is not kept, and the pinned deck was added after the place-and-route runs. Per logic element, best clean run of each: `ref` 3,722 um2 of die (3,111 of core),
`hyb` 2,815 (2,262), `qf` 2,410 (1,909).

| Factor against `ref` at 80 % | Die | Core | Cells |
|---|---|---|---|
| `hyb` at 80 % | 1.32 | 1.38 | 1.33 |
| `qf` at 55 % | 1.54 | 1.63 | 2.10 |

The flow adds about 850 buffers to `ref` and `hyb` alike (fan-out limit of 10, port buffers, timing), and its
synthesis is larger than the prototype script's, which is why `ref` has 43,317 um2 of cells and not 32,570.
The comparison above is therefore like for like, flow against flow; the factor against the given 32,570 um2
exists only for cell area (1.92).

## Measured, extracted, estimated

**Measured on layout**: cell sizes; DRC and LVS of the cells, of the abutment test and of the routed blocks;
die, core and cell areas and wire lengths of the routed blocks; the wiring between logic elements is the
routed block itself, not an estimate.

**Simulated on the extracted netlist** (Magic, capacitance to substrate and coupling, no threshold): write
times, leakage, disturb, power-up, multiplexer delays, static levels, kickback, LUT read, pin capacitances.

**Simulated on the schematic only**: the topology exploration, write trip points, hold noise margins and all
the Monte Carlo runs. The extraction adds capacitance only, which does not move a static margin.

**Estimated or placeholder**:
- The Liberty file `out/qf_cells.lib` carries real areas and extracted pin capacitances but scalar delays
  (0.55 ns data, 0.70 ns select, 0.60 ns slew) and no arcs at all for the bit. The static timing analysis of
  the routed blocks is therefore not evidence of anything. No timing closure is claimed.
- Wire resistance is not in the extracted netlists. Magic's resistance extraction was tried and returned
  resistors for one net of 43, so it was not used. The longest select rail of the multiplexer is 12 um of
  gate poly; with about 7 ohm per square (from memory, not looked up) that is under 1 kohm on 16 fF, a few
  picoseconds. Guess, not measurement.
- The comparison with the flip-flop version is cell area only; that version was not placed and routed here.
- Mean minus six sigma assumes a Gaussian tail from 400 samples of local mismatch.
- A full-custom array (shared word lines in poly, no rails per cell) would be denser than these row cells and
  is the only road I see towards three times. It is a hard macro, a different job, and nothing here measures it.

## Rules of the game

Read from `tt-support-tools` (branch main, commit c32fff6) and `tt-gds-action` at tag `ttihp27a` (cb8b422).

The precheck for this PDK runs: the KLayout deck `ihp-sg13cmos5l.drc` with
`-rd sg13cmos5l=true -rd thr=1` and default tables (density and antenna are not run), a pin label check,
zero-area shapes, top cell name, forbidden layers (TopMetal1), the `prBoundary` box, the pins against the
template DEF, a layer whitelist, the characters of the cell names, and a Verilog syntax check.

- **No LVS. No Magic DRC. Nothing that forbids or even detects cells of one's own.** The cell statistics only
  count names that start with `sg13cmos5l_`; other cells are ignored, not rejected.
- The precheck installs the PDK at commit `e73adb4` (10 Nov 2026). The decks used here are from the dev branch
  at `a1101c1` (23 Dec 2026), where the wide-metal spacing rules Mn.e and Mn.f were rewritten and the order in
  which rule values are merged was reversed. `check/drc.sh` therefore runs the deck of both commits.
- The "maximal" deck is not a superset of the main one. It holds the rules the main deck leaves out
  (enclosures, end caps, minimum areas: 271 rules; for Metal1 to Metal4 only Mn.c, Mn.c1 and Mn.d, no width and no spacing). On the badly
  routed `qf` block at 62 % the main deck finds 131 violations and the maximal deck none; on the negative
  test it is the other way round. **Both are needed and the precheck runs only one.**
- Negative test (`check/negative.py`): one transistor contact of the bit moved by 60 nm. The precheck deck
  reports nothing; the maximal deck reports four violations (Cnt.f, Cnt.h, M1.c, M1.c1). A cell can pass the
  precheck and be wrong.
- Template density is 60 %; routing is limited to Metal4, TopMetal1 belongs to the chip power grid.

How the hardening takes cells of one's own: the user's `src/config.json` is the base and Tiny Tapeout
overrides only the design name, the Verilog files, the die area, the DEF template, the power pin names and
the top routing layer. `EXTRA_LEFS`, `EXTRA_GDS`, `EXTRA_LIBS`, `EXTRA_CDLS` and `EXTRA_VERILOG_MODELS`
survive. Two ways follow:

| | Extra cells in the rows | Hard macro |
|---|---|---|
| What is drawn | cells of row height with LEF `CLASS CORE`, site `CoreSite` | the whole array, with its own power and pins |
| Who places and wires | the flow | by hand or by script |
| Density | limited by rails, ties and pin access in every cell | the best possible |
| Work and risk | small: what is in this folder | large: array layout, power connection to the grid, abstract, blockages, timing model |
| Proven here | yes, through LibreLane to a clean GDS | no |

**Chosen: extra cells in the rows.** It is the only way that was taken to the end here, it leaves placement,
clock, power and antenna repair to the flow, and a mistake stays inside one small cell that is checked alone.

## The cells

### `qf_cfgbit`

Transmission gate from the bit line to the storage node X, inverter X to Q, weak feedback inverter Q to X.
Six transistors, three gate columns, Metal1 only. Pins: `BL`, `WL`, `WLB`, `Q`, power. Q is the inverse of X.

Why this one (`out/results/explore_bit.txt`, 1.08 V, the four points that decide):

| Candidate | Write 1 / 0, worst ns | Hold margin 0 / 1, V | Verdict |
|---|---|---|---|
| Transmission gate, all minimum | fails at four points | | the feedback wins |
| Same, pass PMOS 0.9, feedback L 0.40 | 0.77 / 0.97 | 0.430 / 0.327 | works, slow |
| **Same, feedback W 0.15, L 0.40 (chosen)** | **0.37 / 0.25** | **0.481 / 0.258** | best write margin |
| Same with pass PMOS 0.6 | 0.42 / 0.29 | 0.461 / 0.270 | write-1 margin 0.167 V, too thin |
| One NMOS pass (5 transistors) | fails at four points | | cannot write a one at 1.08 V |
| Two NMOS pass, two bit lines (6 transistors, SRAM style) | 0.27 / 0.34 | 0.394 / 0.394 | works; two bit lines, storage node is the output |

The SRAM-style cell is as good electrically. The transmission-gate cell was chosen because it needs one bit
line, and because its output is a full inverter isolated from the storage node, which matters when the output
drives the gates of pass transistors (kickback, above).

The feedback transistors are 0.15 um wide and 0.40 um long, drawn as a neck in the Activ. The weak side is
"storing 1": the hold margin there is 0.26 V at 1.08 V against 0.48 V on the other side.

The bit lines are driven with the inverse of the data, so Q equals the data written and the bitstream of the
prototype loads unchanged.

### Power-up, no reset

The cell wakes up in an unknown state. In the simulations all 600 cells came up the same way (X = 0); that
is a property of this layout and of these models and must not be relied on. What keeps the block harmless:

1. **No configuration can hurt.** The multiplexers are binary trees of transmission gates, so every select
   code connects exactly one input; there is no code that shorts two drivers. The fabric has no
   combinational loop through the routing, so random bits cannot build an oscillator.
2. **The outputs are gated.** The 12 outputs of the block go through an AND with `cfg_ok`, a flip-flop with
   reset that the loader sets after the last word. Cost: 12 `and2_1`. Included in `fabric_qf`.
3. **The registers stay in reset until `cfg_ok`.** Found by simulation: with unknown bits the flip-flops load
   unknowns that survive the configuration through the feedback paths. `rst_n` of the block must be held low
   until the configuration is complete. The testbench does this.
4. Every cell ends at a rail whatever the ramp, and the supply current after power-up is leakage.

### `qf_mux16`

Fifteen pairs of transmission gates in four levels, an inverter per select, output unbuffered: the cell must
be followed by a library buffer, which restores the edge. Levels are full swing by construction, so nothing
burns static current. The first level has its own Metal3 links; level 1 is split in two halves around
level 0 (pins `S1A` and `S1B`, to be tied together outside) so that only six Metal3 tracks are used and the
two tracks next to the rails stay free for the via stacks of the power grid.

Weak points, all measured:
- Slower than five `mux4_1` at 1.08 V, ss, 125 C: 16 to 33 % on the data path, 30 to 56 % on the select path.
- The load a source sees depends on the configuration: 1.1 fF when the input is not selected, 21 fF when it
  is selected through to the output.
- Kickback: when the inputs switch, the select lines are pulled through the gate capacitance. The output of
  the bit that drives them moves up to 0.45 V for a moment and its storage node 146 mV. No bit lost its state
  in any case tried, but the margin is not large. In the hybrid version the bit drives library gates only,
  and this path does not exist.
- It carries Metal2 and Metal3 inside, and the router cannot get the block clean above 55 % utilisation.

### Second look at `qf_cfgbit`

Another model reviewed the cell from the extracted netlist and wrote [`timing/char_cfgbit.py`](timing/char_cfgbit.py), which makes the
Liberty files of the three corners. With the same method, the library latch `dlhq_1` comes out 4 to 6 % faster than in the file of the
PDK, because that netlist has no wires. Its verdict: fit for the chip. What it adds to the numbers above:

- **The write is slower in a real row.** With a `buf_1`, 200 um of wire, 16 bits and a late `WLB`, a 1 takes 0.71 ns and a 0 0.29 ns
  (1.08 V, ss, -40 C), not 0.40 and 0.27. The shortest pulse is 0.33 ns, and the chip gives 16.6.
- **One supply for the driver of the bit line and the cell.** A 1 is not written if the cell is 0.30 V above its driver. Up to 0.15 V is safe.
- The bit line alone moves the storage node 53 mV, not 44: the test above had 1 fF more on it.
- `X`, the storage node, is a port in the netlist and in the GDS, and is not in the LEF. It has to go before a standard LVS.
- Not modelled: the rounded corner of the 0.15 um neck, and the resistance of the wires inside the cell.

## Integration plan

Recommended: **`hyb`, the bit only.**

1. In `src/config.json` of the Tiny Tapeout project add `out/qf_cfgbit.lef`, `.gds`, `.cdl`, `out/qf_cells.lib`
   and `out/qf_cells.v` to the five `EXTRA_*` variables. Nothing else changes in the flow.
2. In the RTL replace the latch by the cell, one line (`fabric/hyb.py` does it):
   `qf_cfgbit u (.BL(blb[i%16]), .WL(wl[i/16]), .WLB(wlb[i/16]), .Q(c[i]));` with `blb = ~cfg_d`,
   `wl = cfg_we`, `wlb = ~cfg_we`. Add `cfg_ok` and hold `rst_n` as described above.
3. Keep `MAX_FANOUT_CONSTRAINT` and the output capacitance limit of Q (0.05 pF in the Liberty) so that the
   flow buffers Q.
4. Add to the project's own checks, because the precheck does not do them: `check/drc.sh` (three decks) and
   `check/lvs.sh` at transistor level on the final GDS, with the netlist from `check/v2cdl.py`. The LVS of
   LibreLane treats every cell as a black box and passes whatever is inside it.
5. Before tape-out: a real Liberty for the bit (word line pulse width, bit line set-up and hold against the
   falling word line), and the word line and bit line timing of the loader checked against the 0.40 ns write.

Not recommended as it is: `qf_mux16`. If the area is needed, the next step is not to tune this cell but to
draw the 16:1 with its 4 or 16 bits as one tile and place the tiles by script, with the routing tracks
planned. That is the hard-macro road.

### Risks

| Risk | Evidence | What to do |
|---|---|---|
| A cell error reaches silicon unseen | precheck has no LVS; its DRC missed the moved contact | run both decks and the transistor-level LVS in the project's own flow |
| Deck and PDK version drift | three PDK commits in play: precheck `e73adb4`, decks here `a1101c1`, place and route with the PDK inside the tools image (`141fa84`) | rerun `run.sh` with the commit of the shuttle when it is frozen |
| Bits without reset | registers loaded unknowns in simulation | `cfg_ok` and `rst_n` held, as above |
| Models, not silicon | margins come from the PSP models and their mismatch parameters; narrow transistors (0.15 um) are where models are weakest | keep the latch version buildable as a fallback until silicon exists |
| Multiplexer routability | not clean above 55 % | do not use it, or go to a tile |
| Multiplexer kickback | 146 mV on the storage node at the worst point | buffer between bit and select if it is ever used |
| Timing unknown | Liberty is a placeholder | characterise before trusting any timing report |

## Things that cost time, for whoever repeats this

- ngspice ignores `.temp` with these models; `.option temp=` works. Checked by comparing currents.
- A DC sweep with many bistable cells in one deck gives a false Monte Carlo: when the first cell flips, the
  solver moves all of them, and the spread comes out as 1 mV. The margins here use slow transient ramps
  (`write_ramp`, `snm_ramp` in `sim/bit_tests.py`), checked against single-cell DC sweeps to 2 mV.
- The same ramps once aborted with "timestep too small" and left 18 cells unmeasured; fixed with 1 fF on
  the internal nodes, which a slow ramp does not notice. `sim/bit_char.py` reports missing cells as a failure.
- The router needs room for its own via (0.29 x 0.21 um of Metal1) on every pin. Two pins that passed DRC
  had no legal access point until the cell was redrawn.
- The power grid drops via stacks on the Metal1 rails. Metal3 inside a cell on the track next to a rail ends
  0.10 um from them.
- LibreLane needs `/// sta-blackbox` at the top of a Verilog model that is not plain gates.

## How to repeat

```
./run.sh
```

Needs Docker and network. It clones the PDK at the fixed commits into a temporary folder, starts one container
of `hpretl/iic-osic-tools:2026.12` limited to 5 cores and 8 GB, and removes both at the end. Options are at
the top of the script. Everything in `out/` is written by it. `out/reports/` and `out/blocks/` (reports of the decks and routed
GDS, 11 MB) are not in Git.

| Folder | Content |
|---|---|
| `layout/` | `row.py` row template, `bit.py`, `mux.py`, `draw.py` (GDS, LEF, CDL, SPICE), `views.py` (Liberty, Verilog) |
| `check/` | `drc.sh`, `lvs.sh`, `pex.sh`, `abut.py`, `negative.py`, `cellgds.py`, `v2cdl.py` |
| `sim/` | `explore_bit.py` topologies, `bit_char.py` and `mux_char.py` characterisation, `pincap.py`, test decks |
| `fabric/` | `gen.py` block from the cells, `hyb.py` bit-only block, `tb.v` equivalence with the prototype RTL, `pnr.sh`, `area.py` |
| `out/` | the cells (`.gds`, `.lef`, `.cdl`, `.spice`, `.pex.spice`), `qf_cells.lib`, `qf_cells.v`, `reports/`, `results/`, `blocks/` (routed GDS) |

Equivalence: the prototype RTL, `fabric_hyb` and `fabric_qf` loaded with 40 random bitstreams and run for
200 cycles each give the same outputs (8,000 comparisons, 7,821 output changes, 0 differences).

Where the files in `out/` come from, exactly: one complete `./run.sh` from zero, place and route included,
then `SKIP_PNR=1 SKIP_EXPLORE=1 ./run.sh` after three corrections made during that first run: the Monte
Carlo ramps that aborted, a shell error that marked the bit step as failed after its checks had passed, and
the third DRC deck. `results/pnr.txt`, `results/explore_bit.txt` and `blocks/` are from the first run;
everything else, and `results/blocks_drc.txt` with the three decks on the stored blocks, from the second.
The corrected script has not been run once more from zero with place and route.

## Open points

1. Liberty characterisation of the bit and, if it is ever used, of the multiplexer.
2. Extraction with resistance.
3. The flip-flop version and the `qf` version at the utilisation Tiny Tapeout really uses, inside a full
   project with its pins and power grid, not as a free-standing block.
4. The LVS here runs with tap extraction disabled (`--disable_tap_extraction`), as the cells share ties with
   their neighbours; well and substrate ties are therefore checked by DRC and by eye only.
5. Latch-up and fill rules are not in the decks that were run (density is switched off in the precheck).
6. One router violation is left in `qf` at 55 % (Metal3 spacing between two block pins); the three DRC decks
   do not see it in the final GDS.
7. Global variation and mismatch were combined as corner plus local mismatch, not as one statistical run.
