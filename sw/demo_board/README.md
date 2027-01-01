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

The `lines` and `efpga` stages write each of the 609 configuration bits of each eFPGA as 0 and as 1, and every value of every output selector. Measured on the C++ model, with errors planted in the configuration words: all 1,218 stuck bits are noticed, and all 762 cases of an output selector taking a wrong input. The multiplexers at the inputs of the LUTs are covered only in part: of one random wrong input for each of the 633 values that the test writes (of 1,024), it notices 305.

One stage: `selftest.run(link, pins, stages=("host", "lines"))`.

Half speed: `transport.start(hz=30000000, baudrate=4000000)` and `selftest.run(link, pins, chip_hz=30000000)`. What passes only there is a timing problem.

After editing `programs/`, run `python build.py`. In simulation: `verif/bench/run.py sw/demo_board/tests`. The measure of the eFPGA, about a minute: `python -B tests/cover.py`.
