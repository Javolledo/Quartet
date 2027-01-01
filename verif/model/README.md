# Quartet reference model for specification 1.1

This is a two-state C++17 model with no RTL, SPI, pad delay, metastability, assembler or eFPGA compiler dependency.

## Reproduce

From this directory, a C++17 compiler and a POSIX shell suffice.

```sh
./build.sh 30000000
```

This builds the test executable and the C ABI shared library, runs the checks, then optionally measures that many clocks per chip size. Omit the argument to skip timing. For a Python smoke test and deterministic separate hex images, one word per line in ascending address order, use the standard library.

```sh
python3 -B smoke.py
python3 -B smoke.py 0x5eed 0 prog
python3 -B smoke.py 0x5eed 0 data
```

## Boundary

Compile [model.cpp](model.cpp) and [generate.cpp](generate.cpp) with the testbench or load the shared library. [quartet.h](quartet.h) is C-compatible. [smoke.py](smoke.py) provides ctypes signatures and a working example. [model.hpp](model.hpp) exposes typed state directly. One instance per DUT. Do not copy instances with mutable borrowed fabric contexts.

- Construct with 1 or 2 clusters, 0..255 LUTs and 0..192 CFG words per unit. The C++ defaults are 1, 16, 39. Invalid sizes return null via q_create. Use q_destroy to free a C handle.
- Call reset when reset is asserted. Start stepping at TIME=0 after release. SRAM is initially zero for reproducibility and retained on subsequent resets. q_scramble fills it with random words instead, as at power-up. Initialize every compared word in both machines. Never compare an unwritten SRAM location as though the contract specified zero.
- For step c give the already synchronized 13-bit input, a single pending request to cluster 0 or 1 or chip 7, and optional dropped pulse from the external host. The request address is local, 12 bits. Hold it until grant. No automatic replay. The dropped field accepts Q_HOST_ERROR (loss or read underrun), Q_NEW_COMMAND (present the previous request one last time, then withdraw it even without grant), or both. Cancellation of an unserved write sets HERR. Pending request storage and SPI serialization remain external.
- Compare grant and read data for clock c, and registered level, enable and IRQ after its ending edge. Read data is meaningful only on granted reads. If RTL returns a registered response, align that comparison separately. Output masks follow §11 including the six dedicated pins. The model does not feed driven values back into the input synchronizers.
- Read state after the step for clock c+1. Ignore invalid payloads, stale pipeline fields and uninitialized memory. Compare architectural flags before any later instruction clears them. There is no hidden host register mirror for write-only reads.
- For speed use direct C++ fields in a tight loop. The C interface is also usable from a Verilator bench. All pointers and buffer sizes must be valid. No exceptions may cross callbacks.

## Named state

q_read takes an ASCII path and a pointer to a uint32_t, and returns 1 for a match. Indices are decimal suffixes. Examples are `time`, `pin13`, `c1.t3.r6`, `c0.lu1.crc`, `c0.data1023`. Replace each N below by a zero-based index.

| Prefix | Fields |
|---|---|
| root | time, level, enable, irq, sum, herr, clusters, luts, cfg_words, pinN, highN |
| cN | run, group, memgrp, irqen, flags, hev, err, err2, progN, dataN |
| cN.tN | pc, rN, z, n, deadline, stale, pending.valid, pending.pin, pending.level, pending.enable |
| cN.luN | txc, ctrl, div, sync, psel, poly, seed, crc, tsh, tbuf, tctl, tc, rsh, rxd, rc, tfull, tact, hunt, tcnt, tag, rcnt, ev, line_late, mid, cap, tpos, tmore, ron, rnb, rlen, rfull, cfg_busy, cfg_unsafe, cfgN |
| cN.luN.pipeN | valid, index, data |
| cN.fetchedN | valid, word |

The flags word packs mailboxes at 7:0 and LU flags at 15:8. HEV, ERR and ERR2 have the register layouts of §7. highN holds the most recent high time half for slot N, ev the previous two fabric events, line_late the preceding lines 3:2. Commit order for the CFG pipe is 0,1,2. Fetch slot 0 executes next, subject to RUN. Pipeline state is diagnostic and may have a different physical realization.

## Fabric

q_attach or Model::attach binds a separate function and borrowed context to each unit. A null function means all zeros. Attachment and reset issue a reset callback with a valid zero-filled CFG array at initial attachment or reset. Reattaching during execution passes the current configuration. On each normal call, compute outputs from old private state, inputs, enable and the visible CFG words, then advance private state. While disabled, update pin_q, clear other private state and return zero. The model also forces disabled outputs to zero. Read cfg_unsafe to detect any enabled clock during the three clocks between an accepted CFG write and its visibility. This diagnostic sticks until reset. Never mutate the model or use a peer's newly updated private state. Only the first cfg_words entries are configured. The callback owns its internal observability. See [fabrics.hpp](fabrics.hpp) for a probe, serial wiring and a stateful example.

| Packed value | Bits from high to low |
|---|---|
| input | tag 16:13, rx_last 12, rx_hunt 11, crc_msb 10, rx_end 9, rx_mid 8, tx_act 7, tx_half 6, tx_end 5, tx_bit 4, pin 3:0 |
| output | rx_cut 12, crc_valid 11, crc_bit 10, ev 9:8, restart 7, tx_stall 6, rx_valid 5, rx_bit 4, line 3:0 |

## Programs and evidence

q_generate takes a 32-bit seed, cluster index and two caller-owned arrays of 1024 words each. It generates literal instructions and data using a fixed mt19937 stream. Load both memories while stopped, then configure the desired groups, pins and LUs and start RUN. It does not configure the DUT. Each page contains 16 blocks with timed outputs, bounded waits, page memory operations, cross-thread events, ALU operations and short branches. The last instruction returns to page start. Denials, lateness and replacement are intentional. The generator excludes illegal encodings. It uses a structured subset of the ISA to guarantee progress. Directed cases cover the rest.

[tests.cpp](tests.cpp) contains the literal-word programs, edge checks and the benchmark setup. Some corner cases preload state to isolate a transition. The clock benchmark uses both LUs of each active cluster, serial callbacks, all threads running, generated images, varying post-sync inputs, no host traffic, no trace or Python overhead. The benchmark includes neither build nor setup.

The serial CRC checks send ASCII 123456789, then observe complete CRC words at an output pin, including order and inversion. Parameters and expected checks come from the public CRC catalogue for [CRC-5/USB](https://reveng.sourceforge.io/crc-catalogue/1-15.htm#crc.cat.crc-5-usb), [CRC-15/CAN](https://reveng.sourceforge.io/crc-catalogue/1-15.htm#crc.cat.crc-15-can), [CRC-16/USB](https://reveng.sourceforge.io/crc-catalogue/16.htm#crc.cat.crc-16-usb) and [CRC-32/ISO-HDLC](https://reveng.sourceforge.io/crc-catalogue/17plus.htm#crc.cat.crc-32-iso-hdlc). These are CRC checks, not complete protocol frames. No RTL equivalence, physical timing or general isolation proof is implied.

## In-process checkpoints

Use `q_snapshot *s = q_save(m)`, then `q_restore(m, s)` to rewind, `q_resave(m, s)` to refresh
without allocating and `q_snapshot_destroy(s)` before destroying the instance. Save returns null
on failure. Restore and refresh return 1 on success. A snapshot belongs to that instance and
becomes invalid on any attachment change. Null contexts must be stateless. For a non-null
context use `q_attach_stateful` with clone, copy-into-existing and destroy callbacks. The original
context remains borrowed. An ordinary attachment with an opaque non-null context prevents
saving rather than silently sharing mutable state. Keep callback code loaded until destruction.
