# First hour with the chip

For the demo board with the RP2350B and MicroPython. Set the input switches off and plug nothing into the PMOD connectors: the test drives and reads every pin.

Copy, from this folder:

```sh
mpremote mkdir :quartet
mpremote cp ../quartet/__init__.py ../quartet/isa.py ../quartet/link.py :quartet/
mpremote cp transport.py selftest.py programs.json :
mpremote
```

Then:

```python
import transport, selftest
link, pins = transport.start()      # selects the project, 60 MHz clock, reset
results = selftest.run(link, pins)
```

Read the first `FAIL`: later stages build on earlier ones. All errors are in `results[stage]["errors"]`.

| Stage | Shows | If it fails |
|---|---|---|
| host | ID, registers answer, number of clusters | `transport.start(soft=True, baudrate=1000000)`; is the project on this shuttle? |
| registers | every readable register | |
| memory, sum | stuck or swapped lines; write check sum | slower port, as above |
| threads, paths | every instruction on four threads; shared paths | |
| deadline | period of a wave | check the clock |
| pins | output, released, input | switches, PMODs |
| mail | mailboxes, flags, interrupt | |
| lines | line units in loopback: rates, CRC, start pattern | |
| efpga | LUTs, flip-flops, selectors | |
| groups | isolation and its error report | |

The `lines` and `efpga` stages write each of the 609 configuration bits of each eFPGA as 0 and as 1, and every value of every multiplexer: of the outputs, of the 4 inputs of the 16 LUTs (1,024) and of the controls of the counter (48). Measured on the C++ model, with errors planted in the configuration words, all are noticed: 1,218 stuck bits; 762, 15,360 and 720 cases of an output, LUT input or control taking a wrong source; 2,048 and 93 inputs of the LUT and control multiplexers stuck at 0 or 1. Not planted: the 3 that change nothing (the constant 0 of count, clear or CE stuck at 0).

One stage: `selftest.run(link, pins, stages=("host", "lines"))`.

Half speed: `transport.start(hz=30000000, baudrate=4000000)` and `selftest.run(link, pins, chip_hz=30000000)`. What passes only there is a timing problem.

After editing `programs/`, run `python build.py`. In simulation: `verif/bench/run.py sw/demo_board/tests`. The measure of the eFPGA, about 9 minutes with 4 processes: `python -B tests/cover.py`.
