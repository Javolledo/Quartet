# A protocol test from an empty folder

From the repository root, create a folder with one file called `protocol.py`. The runner adds
that folder, the bench, the device library and `sw` to the simulator's import path.

```python
import cocotb
from bench import Chip
from common import delay
from quartet.asm import assemble
from quartet.board import Board
from devices.uart.device import UartConfig, UartChecker, UartReceiver

@cocotb.test()
async def send_zero(dut):
    code = assemble("""
        hi uio0
        waite MAIL0
        ld r0, [0]
        lo uio0
        sync r0
        waitt r0
        hi uio0
        notify 1
    end: jmp end
    """)
    board = Board()
    board.thread(0, code, data={0: 4680})
    board.interrupts(events=1)
    async with Chip(dut, {"uio0": 0}) as chip:
        await chip.load(board, {0: code})
        wire, cfg = chip.wire("uio0"), UartConfig(baud=115200)
        chip.spawn(UartChecker(wire, chip.report, cfg).run())
        frame = chip.spawn(UartReceiver(wire, cfg).receive_frame(timeout_ns=150_000))
        await chip.write(0, 0x605, 1)
        await chip.wait_irq(200_000)
        assert (await frame).data == 0
        await delay(20_000)
        chip.report.clean()
```

```sh
.venv/bin/python -B verif/bench/run.py my_folder --waves
.venv/bin/python -B verif/bench/run.py -j 3
```

- One test alone: `COCOTB_TEST_FILTER=send_zero .venv/bin/python -B verif/bench/run.py my_folder`.
- The programs run from the moment in which `load` returns. Start a listener before the load if the first edge matters.
- `QUARTET_PHASE=2.4` moves everything outside by 2.4 clocks against the clock and the turns of the threads. Without it a test sees one phase only, and a fault of another one stays hidden. Try values from 0 to 4.
- The test folder comes first in the path. Write `from devices.spi.device import Target` for a device, so that a module of your own called `spi` does not hide it.
- A wire has these methods, for a device model and for a listener:

  | `w = chip.wire("uio1", 0)` | |
  |---|---|
  | `w.drive(0)`, `w.release()`, `w.open_drain(1)` | Only with a driver number. `open_drain(1)` releases |
  | `w.read()` | 0 or 1. Two drivers that fight are an error that names them |
  | `await w.rising()`, `w.falling()`, `w.change()` | The next edge |
  | `await w.wait_level(1, timeout_ns=500)` | False if the time passes first |
  | `await Timebase(ppm=100, jitter_ns=2).wait(325.5)` | Time of the clock of the device, which is never that of the chip |
  | `chip.report.add("T-LOW", "text")`, `.at_least("T-LOW", measured, limit)`, `.at_most(...)` | A broken rule. The test goes on |
  | `chip.report.clean()`, `.expect("T-LOW")` | At the end: no rule is broken, or exactly that one (for a test with an error on purpose) |

  `delay`, `Timebase` and `Report` come from [`common.py`](../devices/common.py).
- At the end of `async with Chip(...)` the chip and the devices let go of all wires, and the pulls of `chip.pull` go back to a fast pull-up.
- To compare the edges of two runs, measure them from the first edge. A period of the chip is 16.667 ns, so the edges of an outside
  clock are the same in both runs only if its period is a multiple of 50 ns, three periods of the chip, and the load takes the same time.
  Otherwise one clock of difference (16.7 ns) is normal. What the chip times alone has to be equal.
- Map physical names to wires 0–18. Reuse a number to connect two pins. Omitted pins get private
  wires. Use `chip.wire("ui3", 0)` for a device driver (0–3), omit the number for a listener.
  Its `.used` says who drives the wire now: bits 0–3 are those devices, and bits 4–17 the pins of the chip.
  Call `chip.pull("uio1", rise_ns=20)` before entering the context. Timeouts use ns. A wire that keeps its last level
  (a bus keeper) is a pull so slow that it never arrives: `rise_ns=1e9`.
- The chip defaults to 60 MHz. Set `hz`, `ppm`, `host_hz` or `clusters` in the constructor. Each word of the host takes 2 us at the default
  `host_hz` of 8 MHz, also on the model, where `host_hz=None` is a host without delay.
  Model-only `aperture_ps=100, seed=7` lets samples within 100 ps of an edge move by one clock.
- The memories of the model start with random words, as at power-up. `QUARTET_SEED=7` gives others, 0 gives zeros.
- Await `read(cluster, address)`, `read(cluster, address, count)`, `write(cluster, address, word_or_list)`,
  `stop(thread)`, `start(thread)` and `wait_irq(timeout_ns)` on the chip. For replacement, copy the board,
  drop and add threads, then call `load` again. Other tasks may use the chip meanwhile; `longest=16` cuts the
  writes, so they wait less. Pass assemblies keyed by thread or (cluster, thread) for source diagnostics. Model-only `await chip.until("c0.data256", 5)` sets a breakpoint.
- For a line unit write its Verilog in the folder and give it to the board, as in [SPI](examples/spi/spi.v):
  `board.line_unit(0, fabric=Path(__file__).with_name("spi.v"), ...)`. The [compiler](../../sw/FABRIC.md) makes the 39 words and
  the bench loads them through the host port, the same way in the model, the RTL and the netlist.
  For a test with an error on purpose, write a copy of the `.v` with one change in a temporary folder and give `fabric` that path.
- `await chip.host(function, *args)` runs blocking code of the host computer, `function(link, *args)`, exactly as with the real chip. Load, talk and
  check with it, so that the simulation also tests what the user will run.
- With no folders the runner executes [UART](examples/uart/protocol.py), [I²C](examples/i2c/protocol.py)
  and [SPI](examples/spi/protocol.py) in separate processes. `-j` caps simultaneous simulators at three
  or fewer. `--bad` makes all three examples fail deliberately. `--waves` prints each FST path.

For full RTL, set `CHIP=rtl`. `CLUSTERS=2` builds it with two clusters, as in `src/config.json`; it takes 1.7 times as long, 10 s for each millisecond at 60 MHz. A slow protocol needs a short test of its own for the RTL, or a chip with a slower clock, `Chip(dut, pins, hz=3_600_000)`, and programs with their times for that clock. The [hardware guide](VERIFY.md) explains the gate models and the SRAM lookahead.
The [Tiny Tapeout entry point](../../test/Makefile) runs all six protocol cases and merges their reports.

## What the first tests always forget

Two newcomers wrote a protocol from these documents, with every test green, and a reviewer then found 9 faults in each. Nearly all of them come from this list:

- One disturbance of any length, in any place: does it come back alone, in how many frames, and is no wrong word given as good? Try a pulse, a lost edge, a word too short, a pause just longer than your time limit.
- Every pattern that the standard does not name has to be refused. Send each one.
- Move each edge of the device over all places that the standard allows. Jitter with each edge early and late in turn is worse than random jitter.
- A full ring, while the host reads in that moment: whole frames are lost, never half a frame.
- `RUN` 0 and 1 in the middle of a frame. Registers, line unit and data stay as they were.
- Break each rule of your checker once on purpose: a rule that nothing has ever broken may not work.
- The limits in your README are measured, all at the same time: the highest rate, the clock off, the jitter and the busy neighbours.
