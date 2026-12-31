# Devices at the other end of the wires

Independent models of the devices that the chip talks to. Whoever writes a program for the chip does not write the device
that tests it, and the devices are written from the public standard of each protocol, without looking at the chip.

- `common.py`: a pin, an oscillator with its own error and jitter, and the list of broken rules.
- `wires.v`: wires with several drivers, a pull-up or pull-down and a slow rise.
- One folder per protocol: `device.py` (models of both roles and a checker that only listens), `test_self.py` (the models
  against each other, and one negative control per rule), `README.md` (every limit with the section of its standard) and `run.py`.

```sh
../../.venv/bin/python example/run.py       # exit code 0 when everything passes
```
