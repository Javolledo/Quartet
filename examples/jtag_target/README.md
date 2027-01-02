# JTAG target

The chip as a device on a JTAG chain (IEEE 1149.1). A debugger finds it, reads its IDCODE, and reads and writes registers that the host sees and sets.

**Pins:** `tck` (`ui3`), `tdi` (`ui4`), `tms` (`ui5`), `tdo` (`uio0`, free outside Shift). `trst` is optional: `pins={"trst": "ui6"}` takes the partner thread too. TMS and TRST need the pull-up of the standard outside the chip.

**Settings:** instruction width 2 to 32 bits; IDCODE, its instruction, or `None`; the registers:

| Register | Bits | Capture gives | Update does |
|---|---|---|---|
| `Register(code, width, value)` | 1 to 32, one of up to 64 | the value of the host | the host can read the new value, whole |
| the same with `keep=True` | 1 to 32 | what was written last, by the controller or the host | the same |
| `Mailbox(code)`, at most one | 18 | the next word for the controller, bit 16 = there is room, bit 17 = there is a word | bit 16 = take my word, bit 17 = I have read yours |

All ones and any unknown instruction select BYPASS. There are 16 instructions at most with IDCODE and BYPASS. Two can have the same low four bits, or only one if the instruction has more than 16 bits. What does not fit is a `ValueError`.

```python
from quartet.board import Board
from jtag_target import JtagTarget, Mailbox, Register, Tap, add

tap = Tap(ir_width=4, idcode=0x1234_5001, idcode_code=1, registers={
    "status": Register(2, 8, value=0xA5),
    "control": Register(3, 20, keep=True),
    "box": Mailbox(4)})
board = Board()
add(board, tap, thread=0)
board.plan().apply(link)

t = JtagTarget(link, tap, thread=0)
t.write("status", 0x3C)             # the next Capture-DR gives it
number, value = t.read("control")   # number: which Update it was. 0: none yet
t.send([0x1234])                    # up to 32 words wait here for the controller
words = t.receive()                 # and up to 32 from it
```

**Resources:** 1 thread, 1 line unit, 16 LUTs, 151 program words (+71 with a mailbox, +105 with a register of more than 32 bits), 256 data words, and 128 of the partner's page with either of the two. TRST: the partner thread, 23 words. With a mailbox, a long register and TRST at once the program does not fit.

**What is where.** The LUTs have what cannot wait: the 16 states, the sampling, TDO with its enable, and the events. That fills all 16. The bits go through the CRC register of the line unit, with a polynomial that makes it a shift register of 1 to 32 bits. The thread has what comes once in a scan: it finds the instruction in a table, loads the value for the next Capture and gives each Update to the host. More than 32 bits go through the thread too, which is why they are slower.

## Limits

At 60 MHz, TCK high for 30 to 70 % of the time, no relation between the two clocks, two other threads busy and the host at work, any path through the states. The limit is in clocks of the chip: the same tests pass at 20 and at 66 MHz.

| | Clocks in one of TCK | Highest TCK at 60 MHz | Where it fails |
|---|---|---|---|
| registers of up to 32 bits | 34 | 1.76 MHz | 31 |
| one of more than 32 bits, or a mailbox | 52 | 1.15 MHz | 48 (long register), 40 (mailbox) |

What sets the first one: an Update of a `keep` register, at once an unknown instruction without one shift, and at once a reset. The thread needs 254 clocks for that, counted in the program, and it has eight of TCK: 31.8 clocks each. `test_new_values` goes that way on purpose.

There is no lowest rate: TCK can stand still, low or high, in all 16 states. TMS and TDI: 17 ns of set-up and 17 ns of hold. TDO: 67 ns after the falling edge. These are at the chip; the pads add up to 15.5 ns to TDO and 6.5 ns to an input ([slow corner, computed](../../docs/layout.md#outside-the-tile)). TRST frees TDO in 200 ns, and the TAP needs 9 µs after its end.

The host can read a new value half a clock early: from the rising edge of TCK that enters Update, and the standard gives it with the falling edge. It shows only while TCK stands high there.

**Too fast is not always noticed.** `check_errors()` raises when the thread came late, but above the limit there can be wrong bits on TDO, and wrong values for the host, without an error: at 26 clocks 4 of 10 random walks had wrong bits and the chip noticed 3, at 20 clocks 10 and 4. So choose TCK by the table. Back at a good rate, five ones in TMS repair everything.

**For the host:**
- `write` waits for the end of a scan. If TCK stands still inside of one it raises `JtagTargetError`.
- `read` needs Updates further apart than one reading, or it raises after 200 tries. It gives the last Update only: for each word to arrive, use the mailbox.
- After `RUN` 0 and 1 the controller has to reset the chain, and the host calls `clear_errors()`.

## Tests

```bash
.venv/bin/python -B verif/bench/run.py examples/jtag_target                 # CHIP=rtl for the RTL
OPENOCD=quartet-openocd:1 COCOTB_TEST_FILTER=openocd .venv/bin/python -B verif/bench/run.py examples/jtag_target
CLOCKS=31 LONG=0 SEED=61 WRITES=100 COCOTB_TEST_FILTER=new_values .venv/bin/python -B verif/bench/run.py examples/jtag_target    # fails
CLOCKS=48 LONG=1 SEED=61 WRITES=300 COCOTB_TEST_FILTER=new_values .venv/bin/python -B verif/bench/run.py examples/jtag_target    # fails
LONG=0 SEED=1000 WALKS=250 COCOTB_TEST_FILTER=test_walk .venv/bin/python -B verif/bench/run.py examples/jtag_target     # more seeds
.venv/bin/python -B examples/jtag_target/mutants.py                         # planted errors
PYTHONPATH=sw .venv/bin/python -B -m quartet.fabric examples/jtag_target/jtag_target.v --prove --spoil --report
```

The image for OpenOCD 0.12.0 comes from `docker build -t quartet-openocd:1 -f fpga/acorn/sim/Dockerfile.openocd fpga/acorn/sim`.

- Random walks with random TAPs compare TDO, and whether it is driven, in every clock with `soft_tap.py`, a TAP in software. They print their seed.
- The mailbox keeps its words when TRST comes or the thread is stopped between two scans. In the middle of one this was not tested.
- The controllers are that of `verif/devices/jtag`, the one of `examples/jtag` in the same cluster, and OpenOCD over `remote_bitbang` (`scan_chain`, `irscan`, `drscan`). OpenOCD runs at a slow TCK, 1 MHz at most.
- The RTL runs fewer and shorter walks, and not the tests of the rates, of a stopped TCK, of a TCK above the limit, and of a reading during an Update.

**What is missing:** boundary scan. There is no EXTEST, SAMPLE or PRELOAD, which the standard asks of a complete device. No second long register or mailbox. Not tested on a real chip or with a real debugger.
